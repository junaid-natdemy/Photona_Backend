from django.urls import path

from .views import (
    EventListCreateAPIView,
    EventDetailAPIView,
    EventPhotosListAPIView,
    PhotoUploadAPIView,
    SinglePhotoDeleteAPIView,
    BulkDeletePhotosAPIView,
    DownloadPhotosZipAPIView,
    AIStatusAPIView,
    ChunkUploadAPIView,
    CompleteUploadAPIView,
)

app_name = "events"

urlpatterns = [
    # Event CRUD
    path("", EventListCreateAPIView.as_view(), name="event_list_create"),
    path("<int:pk>/", EventDetailAPIView.as_view(), name="event_detail"),
    path("<int:pk>/photos/", EventPhotosListAPIView.as_view(), name="event_photos_list"),

    # Photo Upload Pipeline
    path("<int:pk>/upload/", PhotoUploadAPIView.as_view(), name="photo_upload"),
    path("<int:pk>/upload/chunk/", ChunkUploadAPIView.as_view(), name="upload_photo_chunk"),
    path("<int:pk>/upload/complete/", CompleteUploadAPIView.as_view(), name="upload_complete"),

    # Photo Deletions
    path("<int:pk>/photos/<int:photo_id>/", SinglePhotoDeleteAPIView.as_view(), name="single_photo_delete"),
    path("<int:pk>/photos/bulk-delete/", BulkDeletePhotosAPIView.as_view(), name="bulk_delete_photos"),

    # Full Event ZIP Download & AI Status
    path("<int:pk>/download-zip/", DownloadPhotosZipAPIView.as_view(), name="download_zip"),
    path("<int:pk>/ai-status/", AIStatusAPIView.as_view(), name="ai_status"),
]

