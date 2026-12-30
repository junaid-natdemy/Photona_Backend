import io
import json
import os
import uuid
import zipfile
from django.conf import settings
from django.core.files.base import ContentFile
from django.db.models import Count, Sum, Q, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.pagination import PageNumberPagination
from drf_spectacular.utils import extend_schema, OpenApiResponse, OpenApiParameter

from dashboard.billing_service import (
    check_can_create_event,
    check_can_upload_photos,
    check_feature_allowed,
)
from .models import Event, EventPhoto, PhotoUploadSession, PhotoUploadChunk, _event_organizer_and_slug
from people.models import EventPerson
from .image_utils import compress_image_bytes
from .serializers import (
    EventListSerializer,
    EventDetailSerializer,
    EventCreateUpdateSerializer,
    EventPhotoSerializer,
    PhotoUploadResponseSerializer,
    BulkDeletePhotosSerializer,
    AIProcessingStatusSerializer,
    ChunkUploadSerializer,
    CompleteUploadSerializer,
    PhotoPresetUpdateSerializer,
    BulkApplyPresetSerializer,
)


class EventListCreateAPIView(APIView):
    """
    List all studio events or create a new event.
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @extend_schema(
        parameters=[
            OpenApiParameter(name="search", description="Search by name or description", required=False, type=str),
            OpenApiParameter(name="is_active", description="Filter active/inactive events", required=False, type=bool),
            OpenApiParameter(name="page", description="Page number", required=False, type=int),
        ],
        responses={200: EventListSerializer(many=True)},
        description="Retrieve all events belonging to the authenticated studio tenant.",
    )
    def get(self, request):
        tenant = request.user.tenant
        photo_count_subquery = (
            EventPhoto.objects.filter(event=OuterRef("pk"))
            .values("event")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        people_count_subquery = (
            EventPerson.objects.filter(event=OuterRef("pk"))
            .values("event")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        storage_subquery = (
            EventPhoto.objects.filter(event=OuterRef("pk"))
            .values("event")
            .annotate(total=Sum("file_size"))
            .values("total")[:1]
        )
        qs = (
            Event.objects.filter(tenant=tenant)
            .annotate(
                photo_count=Coalesce(Subquery(photo_count_subquery), Value(0)),
                people_count=Coalesce(Subquery(people_count_subquery), Value(0)),
                total_storage_bytes=Coalesce(Subquery(storage_subquery), Value(0)),
            )
            .order_by("-created_at")
        )

        search = request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(description__icontains=search)
                | Q(location__icontains=search)
                | Q(event_type__icontains=search)
            )

        is_active = request.query_params.get("is_active")
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() in ["true", "1"])

        paginator = PageNumberPagination()
        paginator.page_size = 20
        page = paginator.paginate_queryset(qs, request)
        serializer = EventListSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(serializer.data)

    @extend_schema(
        request=EventCreateUpdateSerializer,
        responses={201: EventDetailSerializer, 400: OpenApiResponse(description="Validation error")},
        description="Create a new event under the authenticated studio tenant.",
    )
    def post(self, request):
        allowed, reason = check_can_create_event(request.user.tenant)
        if not allowed:
            return Response({"detail": reason, "code": "QUOTA_EXCEEDED"}, status=status.HTTP_403_FORBIDDEN)

        serializer = EventCreateUpdateSerializer(data=request.data, context={"request": request})
        if serializer.is_valid():
            event = serializer.save()
            return Response(
                EventDetailSerializer(event, context={"request": request}).data,
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class EventDetailAPIView(APIView):
    """
    Retrieve, update or delete a specific event.
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_event(self, request, pk):
        return get_object_or_404(Event, id=pk, tenant=request.user.tenant)

    @extend_schema(
        responses={200: EventDetailSerializer, 404: OpenApiResponse(description="Event not found")},
        description="Get detailed event metadata, cover image, and photo stats.",
    )
    def get(self, request, pk):
        event = self.get_event(request, pk)
        serializer = EventDetailSerializer(event, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        request=EventCreateUpdateSerializer,
        responses={200: EventDetailSerializer, 400: OpenApiResponse(description="Validation error")},
        description="Update event metadata (title, date, cover thumbnail, active status).",
    )
    def patch(self, request, pk):
        event = self.get_event(request, pk)
        serializer = EventCreateUpdateSerializer(
            event, data=request.data, partial=True, context={"request": request}
        )
        if serializer.is_valid():
            updated_event = serializer.save()
            return Response(
                EventDetailSerializer(updated_event, context={"request": request}).data,
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @extend_schema(
        responses={204: OpenApiResponse(description="Event deleted successfully")},
        description="Delete event and all associated photos from storage.",
    )
    def delete(self, request, pk):
        from .storage_cleanup import collect_event_storage_keys, delete_storage_keys_async

        event = self.get_event(request, pk)
        keys = collect_event_storage_keys(event)
        event.delete()
        delete_storage_keys_async(keys)
        return Response(status=status.HTTP_204_NO_CONTENT)


class EventPhotosListAPIView(APIView):
    """
    Paginated gallery photos for an event.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter(name="page", description="Page number", required=False, type=int),
            OpenApiParameter(name="page_size", description="Number of photos per page", required=False, type=int),
        ],
        responses={200: EventPhotoSerializer(many=True)},
        description="Retrieve paginated photos belonging to this event.",
    )
    def get(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        photos_qs = event.photos.all().order_by("-uploaded_at")

        paginator = PageNumberPagination()
        page_size = request.query_params.get("page_size", 30)
        paginator.page_size = min(int(page_size), 100)
        page = paginator.paginate_queryset(photos_qs, request)
        serializer = EventPhotoSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(serializer.data)


class PhotoUploadAPIView(APIView):
    """
    Batch multipart photo upload API.
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request={"multipart/form-data": {"type": "object", "properties": {"photos": {"type": "array", "items": {"type": "string", "format": "binary"}}}}},
        responses={201: PhotoUploadResponseSerializer, 400: OpenApiResponse(description="No photos provided")},
        description="Upload batch of photos (up to 100 images per request).",
    )
    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        files = request.FILES.getlist("photos")

        if not files:
            # Check single file upload fallback
            if "photo" in request.FILES:
                files = [request.FILES["photo"]]
            elif "image" in request.FILES:
                files = [request.FILES["image"]]

        if not files:
            return Response(
                {"error": "No photo files provided. Send photos in 'photos' field."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        incoming_bytes = sum(getattr(f, "size", 0) or 0 for f in files)
        allowed, reason = check_can_upload_photos(request.user.tenant, incoming_bytes=incoming_bytes)
        if not allowed:
            return Response({"detail": reason, "error": reason, "code": "STORAGE_EXCEEDED"}, status=status.HTTP_403_FORBIDDEN)

        # Resolve compression_percentage (1-100) from request or event default
        raw_comp = request.data.get("compression_percentage")
        compression_pct = event.compression_percentage or 100
        if raw_comp is not None and str(raw_comp).strip() != "":
            try:
                compression_pct = max(1, min(100, int(raw_comp)))
                if compression_pct != event.compression_percentage:
                    event.compression_percentage = compression_pct
                    event.save(update_fields=["compression_percentage"])
            except (TypeError, ValueError):
                pass

        # Optional per-photo non-destructive preset metadata JSON array
        per_photo_presets = []
        raw_presets = request.data.get("presets")
        if raw_presets:
            try:
                parsed = json.loads(raw_presets) if isinstance(raw_presets, str) else raw_presets
                if isinstance(parsed, list):
                    per_photo_presets = parsed
            except (ValueError, TypeError):
                pass

        default_preset_name = (request.data.get("preset_name") or event.default_preset or "original").strip() or "original"
        default_preset_settings = event.default_preset_settings or {}
        if request.data.get("preset_settings"):
            try:
                raw_ps = request.data.get("preset_settings")
                default_preset_settings = json.loads(raw_ps) if isinstance(raw_ps, str) else raw_ps
            except (ValueError, TypeError):
                pass

        created_photos = []
        for idx, f in enumerate(files):
            photo_file = f
            if compression_pct < 100:
                f.seek(0)
                compressed = compress_image_bytes(f.read(), f.name, compression_pct)
                photo_file = ContentFile(compressed, name=f.name)

            meta = per_photo_presets[idx] if idx < len(per_photo_presets) and isinstance(per_photo_presets[idx], dict) else {}
            p_name = (meta.get("preset_name") or default_preset_name).strip() or "original"
            p_settings = meta.get("preset_settings") if isinstance(meta.get("preset_settings"), dict) else default_preset_settings

            photo = EventPhoto(
                event=event,
                image=photo_file,
                file_name=f.name,
                processing_status="processing",
                preset_name=p_name,
                preset_settings=p_settings,
            )
            photo.save()
            created_photos.append(photo)

        # Trigger AI status to processing and queue photos for face detection
        if created_photos:
            event.ai_status = "processing"
            event.save(update_fields=["ai_status"])

            try:
                from ai_engine.worker import queue_photo_for_processing
                for p in created_photos:
                    queue_photo_for_processing(p.id, auto_cluster=True)
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning("Could not queue photos for AI: %s", e)

        serializer = EventPhotoSerializer(created_photos, many=True, context={"request": request})
        return Response(
            {
                "message": f"{len(created_photos)} photos uploaded successfully and queued for processing.",
                "uploaded_count": len(created_photos),
                "photos": serializer.data,
            },
            status=status.HTTP_201_CREATED,
        )


class SinglePhotoDeleteAPIView(APIView):
    """
    Update non-destructive preset/crop metadata or delete a single photo.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=PhotoPresetUpdateSerializer,
        responses={200: EventPhotoSerializer},
        description="Non-destructively update preset_name / preset_settings (including crop) for a photo.",
    )
    def patch(self, request, pk, photo_id):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        photo = get_object_or_404(EventPhoto, id=photo_id, event=event)
        serializer = PhotoPresetUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        update_fields = []
        if "preset_name" in serializer.validated_data:
            photo.preset_name = (serializer.validated_data["preset_name"] or "original").strip() or "original"
            update_fields.append("preset_name")
        if "preset_settings" in serializer.validated_data:
            photo.preset_settings = serializer.validated_data["preset_settings"] or {}
            update_fields.append("preset_settings")

        if update_fields:
            photo.save(update_fields=update_fields)

        return Response(EventPhotoSerializer(photo, context={"request": request}).data, status=status.HTTP_200_OK)

    @extend_schema(
        responses={204: OpenApiResponse(description="Photo deleted successfully")},
        description="Permanently delete a single photo from the event.",
    )
    def delete(self, request, pk, photo_id):
        from .storage_cleanup import delete_storage_keys_async

        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        photo = get_object_or_404(EventPhoto, id=photo_id, event=event)
        keys = [k for k in (photo.image.name if photo.image else None, photo.thumbnail.name if photo.thumbnail else None) if k]
        photo.delete()
        delete_storage_keys_async(keys)
        _cleanup_empty_people(event)
        return Response(status=status.HTTP_204_NO_CONTENT)


class BulkApplyPresetAPIView(APIView):
    """
    Non-destructively apply a preset across selected or all photos in an event.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=BulkApplyPresetSerializer,
        responses={200: OpenApiResponse(description="Preset applied across photos")},
        description="Apply preset_name and preset_settings across event photos without modifying original files.",
    )
    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        serializer = BulkApplyPresetSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        preset_name = (serializer.validated_data.get("preset_name") or "original").strip() or "original"
        preset_settings = serializer.validated_data.get("preset_settings") or {}
        if preset_name != "original" or preset_settings:
            allowed, reason = check_feature_allowed(request.user.tenant, "allow_presets")
            if not allowed:
                return Response({"detail": reason, "code": "FEATURE_LOCKED"}, status=status.HTTP_403_FORBIDDEN)
        photo_ids = serializer.validated_data.get("photo_ids")
        apply_default = serializer.validated_data.get("apply_as_event_default", True)

        qs = event.photos.all()
        if photo_ids:
            qs = qs.filter(id__in=photo_ids)

        updated_count = qs.update(preset_name=preset_name, preset_settings=preset_settings)
        if apply_default:
            event.default_preset = preset_name
            event.default_preset_settings = preset_settings
            event.save(update_fields=["default_preset", "default_preset_settings"])

        return Response(
            {
                "message": f"Preset '{preset_name}' applied to {updated_count} photo(s).",
                "updated_count": updated_count,
                "preset_name": preset_name,
            },
            status=status.HTTP_200_OK,
        )


def _cleanup_empty_people(event):
    """Remove EventPerson clusters that have 0 remaining photos and sync face_count."""
    from people.models import EventPerson

    EventPerson.objects.filter(event=event).annotate(
        pc=Count("photos")
    ).filter(pc=0).delete()
    for person in EventPerson.objects.filter(event=event):
        actual_faces = person.embeddings.count()
        if person.face_count != actual_faces:
            person.face_count = actual_faces
            person.save(update_fields=["face_count"])


class BulkDeletePhotosAPIView(APIView):
    """
    Bulk delete photos by ID array.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=BulkDeletePhotosSerializer,
        responses={200: OpenApiResponse(description="Photos deleted successfully")},
        description="Delete multiple photos simultaneously by IDs.",
    )
    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        serializer = BulkDeletePhotosSerializer(data=request.data)
        if serializer.is_valid():
            from .storage_cleanup import collect_photos_storage_keys, delete_storage_keys_async

            delete_all = serializer.validated_data.get("delete_all", False)
            photo_ids = serializer.validated_data.get("photo_ids") or []
            qs = event.photos.all() if delete_all else EventPhoto.objects.filter(id__in=photo_ids, event=event)
            keys = collect_photos_storage_keys(qs)
            deleted_count, _ = qs.delete()
            delete_storage_keys_async(keys)
            _cleanup_empty_people(event)
            return Response(
                {"message": f"{deleted_count} photos deleted successfully.", "deleted_count": deleted_count},
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DownloadPhotosZipAPIView(APIView):
    """
    Stream full ZIP archive of all high-resolution photos.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: OpenApiResponse(description="ZIP file download stream")},
        description="Download all original high-resolution photos in a single ZIP file.",
    )
    def get(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        photos = event.photos.all()

        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, photo in enumerate(photos, 1):
                if photo.image and photo.image.storage.exists(photo.image.name):
                    arcname = photo.file_name or f"photo_{idx}.jpg"
                    with photo.image.open("rb") as f:
                        zf.writestr(arcname, f.read())

        zip_buffer.seek(0)
        filename = f"{event.name.replace(' ', '_')}_photos.zip"
        response = HttpResponse(zip_buffer.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class AIStatusAPIView(APIView):
    """
    Check AI face recognition & indexing progress for the event.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: AIProcessingStatusSerializer},
        description="Get real-time AI indexing and face detection progress for the event.",
    )
    def get(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        photos = event.photos.all()
        total_photos = photos.count()
        completed_photos = photos.filter(processing_status="completed").count()
        failed_photos = photos.filter(processing_status="failed").count()
        pending_qs = photos.filter(processing_status__in=["pending", "processing"])
        pending_photos = pending_qs.count()
        faces_detected = photos.aggregate(total_faces=Sum("face_count"))["total_faces"] or 0

        # Auto-recover orphaned pending/processing photos if worker restarted (matching Photona-Trail)
        if pending_photos > 0:
            try:
                from ai_engine.worker import is_photo_queued, queue_photo_for_processing

                for p in pending_qs.only("id"):
                    if not is_photo_queued(p.id):
                        queue_photo_for_processing(p.id, auto_cluster=True)
            except Exception:
                pass
        elif event.ai_status == "processing" and total_photos > 0:
            try:
                from ai_engine.worker import queue_event_reclustering

                queue_event_reclustering(event.id)
            except Exception:
                pass

        progress = 100.0 if total_photos == 0 else round(((completed_photos + failed_photos) / total_photos) * 100, 1)

        data = {
            "event_id": event.id,
            "ai_status": event.ai_status,
            "total_photos": total_photos,
            "processed_photos": completed_photos,
            "pending_photos": pending_photos,
            "failed_photos": failed_photos,
            "progress_percentage": progress,
            "faces_detected": faces_detected,
        }
        return Response(data, status=status.HTTP_200_OK)


class ChunkUploadAPIView(APIView):
    """
    Resumable chunked file upload API.
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request=ChunkUploadSerializer,
        responses={200: OpenApiResponse(description="Chunk uploaded successfully")},
        description="Upload a single chunk for a large file upload session.",
    )
    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        serializer = ChunkUploadSerializer(data=request.data)
        if serializer.is_valid():
            session_id = serializer.validated_data["upload_id"]
            session, _ = PhotoUploadSession.objects.get_or_create(id=session_id, event=event)

            chunk_idx = serializer.validated_data["chunk_index"]
            total_chunks = serializer.validated_data["total_chunks"]
            chunk_file = serializer.validated_data["file"]

            PhotoUploadChunk.objects.update_or_create(
                session=session,
                chunk_index=chunk_idx,
                defaults={"total_chunks": total_chunks, "file": chunk_file},
            )

            received = session.chunks.count()
            return Response(
                {
                    "message": f"Chunk {chunk_idx + 1}/{total_chunks} uploaded.",
                    "chunks_received": received,
                    "total_chunks": total_chunks,
                    "complete": received >= total_chunks,
                },
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class CompleteUploadAPIView(APIView):
    """
    Finalize upload session, assemble chunks, and trigger background AI processing.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=CompleteUploadSerializer,
        responses={200: OpenApiResponse(description="Upload finalized and queued")},
        description="Notify server that upload session is finished.",
    )
    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        serializer = CompleteUploadSerializer(data=request.data)
        if serializer.is_valid():
            session_id = serializer.validated_data["upload_id"]
            session = get_object_or_404(PhotoUploadSession, id=session_id, event=event)
            session.status = "completed"
            session.save()

            event.ai_status = "processing"
            event.save(update_fields=["ai_status"])

            return Response(
                {
                    "message": "Upload session finalized successfully. AI face detection running in background.",
                    "event_id": event.id,
                    "session_id": str(session.id),
                },
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class GDriveImportStartAPIView(APIView):
    """
    Start background Google Drive folder/file/ZIP import for an event.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        import threading
        from .gdrive_utils import (
            extract_gdrive_id,
            reset_import_job,
            run_gdrive_import,
        )

        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        allowed_gd, reason_gd = check_feature_allowed(request.user.tenant, "allow_gdrive_import")
        if not allowed_gd:
            return Response({"detail": reason_gd, "code": "FEATURE_LOCKED"}, status=status.HTTP_403_FORBIDDEN)
        allowed_up, reason_up = check_can_upload_photos(request.user.tenant, incoming_bytes=0)
        if not allowed_up:
            return Response({"detail": reason_up, "code": "STORAGE_EXCEEDED"}, status=status.HTTP_403_FORBIDDEN)
        url = (request.data.get("gdrive_url") or "").strip()
        if not url or not extract_gdrive_id(url):
            return Response(
                {"detail": "Please enter a valid public Google Drive folder or file link."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        comp = request.data.get("compression_percentage")
        if comp is not None:
            try:
                comp_int = max(30, min(100, int(comp)))
                if comp_int != event.compression_percentage:
                    event.compression_percentage = comp_int
                    event.save(update_fields=["compression_percentage"])
            except (TypeError, ValueError):
                pass

        job = reset_import_job(event.id)
        t = threading.Thread(
            target=run_gdrive_import,
            args=(event.id, url),
            daemon=True,
            name=f"Photona_GDrive_{event.id}",
        )
        t.start()

        return Response(
            {
                "message": f"Google Drive import started for '{event.name}'.",
                "event_id": event.id,
                "job": job,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class GDriveImportStatusAPIView(APIView):
    """
    Poll live Google Drive import progress for an event.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from .gdrive_utils import get_import_job

        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        return Response(get_import_job(event.id), status=status.HTTP_200_OK)


class GDriveImportCancelAPIView(APIView):
    """
    Cancel an active Google Drive import for an event.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from .gdrive_utils import cancel_import_job

        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        cancelled = cancel_import_job(event.id)
        return Response(
            {
                "cancelled": cancelled,
                "message": "Import cancelled." if cancelled else "No active import found.",
            },
            status=status.HTTP_200_OK,
        )


class EventWatermarkAPIView(APIView):
    """
    Update event watermark protection settings (matching Photona-Trail).
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def patch(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)

        if "watermark_enabled" in request.data:
            raw_enabled = request.data.get("watermark_enabled")
            if isinstance(raw_enabled, bool):
                event.watermark_enabled = raw_enabled
            else:
                event.watermark_enabled = str(raw_enabled).lower() in ("true", "1", "on", "yes")
            if event.watermark_enabled:
                allowed_wm, reason_wm = check_feature_allowed(request.user.tenant, "allow_watermark")
                if not allowed_wm:
                    return Response({"detail": reason_wm, "code": "FEATURE_LOCKED"}, status=status.HTTP_403_FORBIDDEN)

        wm_type = (request.data.get("watermark_type") or "").strip()
        if wm_type in ("text", "image"):
            event.watermark_type = wm_type

        if "watermark_text" in request.data:
            event.watermark_text = (request.data.get("watermark_text") or "").strip()

        wm_pos = (request.data.get("watermark_position") or "").strip()
        valid_positions = {
            "top-left", "top-center", "top-right",
            "center-left", "center", "center-right",
            "bottom-left", "bottom-center", "bottom-right",
        }
        if wm_pos in valid_positions:
            event.watermark_position = wm_pos

        if "watermark_opacity" in request.data:
            try:
                event.watermark_opacity = max(10, min(100, int(request.data.get("watermark_opacity"))))
            except (TypeError, ValueError):
                pass

        if "watermark_size" in request.data:
            try:
                event.watermark_size = max(10, min(60, int(request.data.get("watermark_size"))))
            except (TypeError, ValueError):
                pass

        if "watermark_image" in request.FILES:
            event.watermark_image = request.FILES["watermark_image"]

        event.save()
        return Response(
            {
                "message": "Watermark settings saved successfully.",
                "watermark_enabled": event.watermark_enabled,
                "watermark_config": event.get_watermark_config(),
            },
            status=status.HTTP_200_OK,
        )


class OrganizerAISearchAPIView(APIView):
    """
    Organizer AI Face Search: Upload a selfie/face photo to test & find matching
    photos in this event using InsightFace + FAISS (0.45 threshold).
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        selfie_file = request.FILES.get("selfie")
        if not selfie_file:
            return Response(
                {"detail": "Please provide a photo in the 'selfie' field."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            threshold = float(request.data.get("threshold", 0.45))
        except (TypeError, ValueError):
            threshold = 0.45

        try:
            from ai_engine.search import search_event_photos_by_selfie

            matches = search_event_photos_by_selfie(
                selfie_file,
                event_id=event.id,
                similarity_threshold=threshold,
            )
            results = []
            for m in matches:
                p = m["photo"]
                thumb = p.thumbnail_url
                orig = p.image.url if p.image else None
                results.append(
                    {
                        "id": p.id,
                        "file_name": p.file_name or f"photo_{p.id}.jpg",
                        "thumbnail_url": request.build_absolute_uri(thumb) if thumb else None,
                        "original_url": request.build_absolute_uri(orig) if orig else None,
                        "similarity_score": m["similarity_score"],
                        "preset_name": p.preset_name,
                        "preset_settings": p.preset_settings or {},
                    }
                )
            return Response(
                {
                    "matched_count": len(results),
                    "threshold": threshold,
                    "matches": results,
                },
                status=status.HTTP_200_OK,
            )
        except ValueError as ve:
            return Response({"detail": str(ve)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"detail": f"AI search failed: {e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class PresignedPhotoUploadAPIView(APIView):
    """
    Generate AWS S3 presigned PUT URLs for direct browser -> S3 uploads.
    Returns {direct_s3: false} when USE_S3=False so clients fall back to /upload/.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        use_s3 = getattr(settings, "USE_S3", False) and getattr(settings, "AWS_STORAGE_BUCKET_NAME", None)
        if not use_s3:
            return Response({"direct_s3": False, "items": []}, status=status.HTTP_200_OK)

        files = request.data.get("files") or []
        if not isinstance(files, list) or len(files) == 0:
            return Response({"error": "No files specified."}, status=status.HTTP_400_BAD_REQUEST)
        if len(files) > 100:
            return Response({"error": "Maximum 100 files per presign batch."}, status=status.HTTP_400_BAD_REQUEST)

        incoming_bytes = sum(int(f.get("file_size") or f.get("size") or 0) for f in files if isinstance(f, dict))
        allowed_up, reason_up = check_can_upload_photos(request.user.tenant, incoming_bytes=incoming_bytes)
        if not allowed_up:
            return Response({"detail": reason_up, "error": reason_up, "code": "STORAGE_EXCEEDED"}, status=status.HTTP_403_FORBIDDEN)

        import boto3
        from botocore.config import Config

        region = getattr(settings, "AWS_S3_REGION_NAME", "us-east-1")
        bucket = settings.AWS_STORAGE_BUCKET_NAME
        location = (getattr(settings, "AWS_LOCATION", "") or "").strip("/")
        s3_client = boto3.client(
            "s3",
            aws_access_key_id=getattr(settings, "AWS_ACCESS_KEY_ID", None),
            aws_secret_access_key=getattr(settings, "AWS_SECRET_ACCESS_KEY", None),
            region_name=region,
            config=Config(signature_version="s3v4"),
        )

        organizer, event_slug = _event_organizer_and_slug(event)
        items = []
        for idx, f in enumerate(files):
            orig_name = os.path.basename(str(f.get("file_name") or f.get("filename") or f"photo_{idx}.jpg"))
            content_type = str(f.get("content_type") or "image/jpeg")
            unique_name = f"{uuid.uuid4().hex[:10]}_{orig_name}"
            key = f"events/{organizer}/{event_slug}/{unique_name}"
            thumb_key = f"thumbnails/{organizer}/{event_slug}/thumb_{unique_name}"
            s3_key = f"{location}/{key}" if location else key
            s3_thumb_key = f"{location}/{thumb_key}" if location else thumb_key

            upload_url = s3_client.generate_presigned_url(
                "put_object",
                Params={"Bucket": bucket, "Key": s3_key, "ContentType": content_type},
                ExpiresIn=900,
            )
            thumb_upload_url = s3_client.generate_presigned_url(
                "put_object",
                Params={"Bucket": bucket, "Key": s3_thumb_key, "ContentType": "image/jpeg"},
                ExpiresIn=900,
            )
            items.append(
                {
                    "index": idx,
                    "file_name": orig_name,
                    "image_key": key,
                    "thumb_key": thumb_key,
                    "image_put_url": upload_url,
                    "thumb_put_url": thumb_upload_url,
                }
            )
        return Response({"direct_s3": True, "items": items}, status=status.HTTP_200_OK)


class ConfirmPresignedUploadAPIView(APIView):
    """
    Confirm direct-to-S3 uploads, register EventPhoto rows, and enqueue AI processing.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        items = request.data.get("items") or []
        if not isinstance(items, list) or len(items) == 0:
            return Response({"error": "No uploaded items provided."}, status=status.HTTP_400_BAD_REQUEST)

        incoming_bytes = sum(int(it.get("file_size", 0) or 0) for it in items if isinstance(it, dict))
        allowed_up, reason_up = check_can_upload_photos(request.user.tenant, incoming_bytes=incoming_bytes)
        if not allowed_up:
            return Response({"detail": reason_up, "error": reason_up, "code": "STORAGE_EXCEEDED"}, status=status.HTTP_403_FORBIDDEN)

        organizer, event_slug = _event_organizer_and_slug(event)
        expected_prefix = f"events/{organizer}/{event_slug}/"

        comp = request.data.get("compression_percentage")
        if comp is not None:
            try:
                comp_int = max(30, min(100, int(comp)))
                if comp_int != event.compression_percentage:
                    event.compression_percentage = comp_int
                    event.save(update_fields=["compression_percentage"])
            except (TypeError, ValueError):
                pass

        created = []
        for it in items:
            key = str(it.get("image_key") or it.get("key") or "").strip()
            if not key or not key.startswith(expected_prefix) or ".." in key:
                return Response(
                    {"error": f"Invalid or unauthorized image_key: {key}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            photo = EventPhoto(
                event=event,
                file_name=str(it.get("file_name") or os.path.basename(key))[:255],
                file_hash=str(it.get("file_hash") or uuid.uuid4().hex),
                file_size=int(it.get("file_size") or 0),
                width=it.get("width"),
                height=it.get("height"),
                preset_name=str(it.get("preset_name") or "original")[:100],
                preset_settings=it.get("preset_settings") or {},
            )
            photo.image.name = key
            thumb_key = str(it.get("thumb_key") or "").strip()
            if thumb_key:
                photo.thumbnail.name = thumb_key
            photo.save()
            created.append(photo)

        if created:
            try:
                from people.tasks import process_event_faces_task
                process_event_faces_task(event.id)
            except Exception:
                pass

        return Response(
            {
                "uploaded_count": len(created),
                "photos": EventPhotoSerializer(created, many=True, context={"request": request}).data,
            },
            status=status.HTTP_201_CREATED,
        )


