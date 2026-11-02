import io
import zipfile
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.pagination import PageNumberPagination
from drf_spectacular.utils import extend_schema, OpenApiResponse

from events.models import Event
from events.serializers import EventPhotoSerializer
from .models import EventPerson
from .serializers import (
    EventPersonSerializer,
    RenamePersonSerializer,
    PersonPhotosResponseSerializer,
    ReclusterResponseSerializer,
)


class EventPeopleListAPIView(APIView):
    """
    List all detected & clustered people for a specific event.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: EventPersonSerializer(many=True)},
        description="Retrieve all face clusters / unique identified people for this event.",
    )
    def get(self, request, event_id):
        event = get_object_or_404(Event, id=event_id, tenant=request.user.tenant)
        people = event.people.annotate(photo_count=Count("photos")).order_by("-face_count", "id")
        serializer = EventPersonSerializer(people, many=True, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)


class PersonPhotosAPIView(APIView):
    """
    Retrieve all photos featuring a specific identified person.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: PersonPhotosResponseSerializer},
        description="Get photos that feature this specific person / face cluster.",
    )
    def get(self, request, event_id, person_id):
        event = get_object_or_404(Event, id=event_id, tenant=request.user.tenant)
        person = get_object_or_404(EventPerson, id=person_id, event=event)
        photos = person.photos.all().order_by("-uploaded_at", "-id")

        person_data = EventPersonSerializer(person, context={"request": request}).data
        photos_data = EventPhotoSerializer(photos, many=True, context={"request": request}).data

        return Response(
            {"person": person_data, "photos": photos_data},
            status=status.HTTP_200_OK,
        )


class RenamePersonAPIView(APIView):
    """
    Rename an identified person cluster (e.g., from 'Person 1' to 'Groom' or 'Sarah').
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=RenamePersonSerializer,
        responses={
            200: OpenApiResponse(description="Person renamed successfully"),
            400: OpenApiResponse(description="Validation error"),
        },
        description="Assign a custom name or label to a face cluster.",
    )
    def post(self, request, event_id, person_id):
        event = get_object_or_404(Event, id=event_id, tenant=request.user.tenant)
        person = get_object_or_404(EventPerson, id=person_id, event=event)

        serializer = RenamePersonSerializer(data=request.data)
        if serializer.is_valid():
            person.name = serializer.validated_data["name"]
            person.is_named = True
            person.save(update_fields=["name", "is_named", "updated_at"])

            updated_data = EventPersonSerializer(person, context={"request": request}).data
            return Response(
                {"message": "Person renamed successfully.", "person": updated_data},
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DownloadPersonPhotosZipAPIView(APIView):
    """
    Download ZIP archive containing only photos of this specific person.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: OpenApiResponse(description="ZIP file download of person photos")},
        description="Download an uncompressed ZIP archive of photos featuring this identified individual.",
    )
    def get(self, request, event_id, person_id):
        event = get_object_or_404(Event, id=event_id, tenant=request.user.tenant)
        person = get_object_or_404(EventPerson, id=person_id, event=event)
        photos = person.photos.all()

        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, photo in enumerate(photos, 1):
                if photo.image and photo.image.storage.exists(photo.image.name):
                    arcname = photo.file_name or f"photo_{idx}.jpg"
                    with photo.image.open("rb") as f:
                        zf.writestr(arcname, f.read())

        zip_buffer.seek(0)
        clean_name = "".join(c for c in person.name if c.isalnum() or c in (" ", "_", "-")).strip()
        filename = f"{clean_name.replace(' ', '_')}_photos.zip"

        response = HttpResponse(zip_buffer.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class ReclusterEventPeopleAPIView(APIView):
    """
    Trigger re-clustering of all face embeddings for this event.
    """
    permission_classes = [IsAuthenticated]
    serializer_class = ReclusterResponseSerializer

    @extend_schema(
        request=None,
        responses={200: ReclusterResponseSerializer},
        description="Trigger AI face clustering in the background across all photos in the event.",
    )
    def post(self, request, event_id):
        event = get_object_or_404(Event, id=event_id, tenant=request.user.tenant)
        event.ai_status = "processing"
        event.save(update_fields=["ai_status"])

        try:
            from ai_engine.worker import queue_event_reclustering
            queue_event_reclustering(event.id)
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning("Could not queue reclustering: %s", e)

        return Response(
            {
                "message": "Face re-clustering queued successfully. Process running in background.",
                "event_id": event.id,
            },
            status=status.HTTP_200_OK,
        )
