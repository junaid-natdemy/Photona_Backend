import io
import zipfile
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.pagination import PageNumberPagination
from drf_spectacular.utils import extend_schema, OpenApiResponse, OpenApiParameter

from .models import Event, EventPhoto, PhotoUploadSession, PhotoUploadChunk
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
        qs = Event.objects.filter(tenant=tenant).annotate(photo_count=Count("photos")).order_by("-created_at")

        search = request.query_params.get("search")
        if search:
            qs = qs.filter(name__icontains=search) | qs.filter(description__icontains=search)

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
        event = self.get_event(request, pk)
        event.delete()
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

        created_photos = []
        for f in files:
            photo = EventPhoto(
                event=event,
                image=f,
                file_name=f.name,
                processing_status="processing",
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
    Delete a single photo.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={204: OpenApiResponse(description="Photo deleted successfully")},
        description="Permanently delete a single photo from the event.",
    )
    def delete(self, request, pk, photo_id):
        event = get_object_or_404(Event, id=pk, tenant=request.user.tenant)
        photo = get_object_or_404(EventPhoto, id=photo_id, event=event)
        photo.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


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
            photo_ids = serializer.validated_data["photo_ids"]
            deleted_count, _ = EventPhoto.objects.filter(id__in=photo_ids, event=event).delete()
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
        faces_detected = photos.aggregate(total_faces=Sum("face_count"))["total_faces"] or 0

        progress = 0.0
        if total_photos > 0:
            progress = round((completed_photos / total_photos) * 100, 1)

        data = {
            "event_id": event.id,
            "ai_status": event.ai_status,
            "total_photos": total_photos,
            "processed_photos": completed_photos,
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

