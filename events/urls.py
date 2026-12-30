from django.urls import path

from .views import (
    EventListCreateAPIView,
    EventDetailAPIView,
    EventPhotosListAPIView,
    PhotoUploadAPIView,
    SinglePhotoDeleteAPIView,
    BulkDeletePhotosAPIView,
    BulkApplyPresetAPIView,
    DownloadPhotosZipAPIView,
    AIStatusAPIView,
    ChunkUploadAPIView,
    CompleteUploadAPIView,
    GDriveImportStartAPIView,
    GDriveImportStatusAPIView,
    GDriveImportCancelAPIView,
    EventWatermarkAPIView,
    OrganizerAISearchAPIView,
    PresignedPhotoUploadAPIView,
    ConfirmPresignedUploadAPIView,
)

app_name = "events"

urlpatterns = [
    # Event CRUD
    path("", EventListCreateAPIView.as_view(), name="event_list_create"),
    path("<int:pk>/", EventDetailAPIView.as_view(), name="event_detail"),
    path("<int:pk>/photos/", EventPhotosListAPIView.as_view(), name="event_photos_list"),

    # Photo Upload Pipeline
    path("<int:pk>/upload/", PhotoUploadAPIView.as_view(), name="photo_upload"),
    path("<int:pk>/upload/presign/", PresignedPhotoUploadAPIView.as_view(), name="photo_upload_presign"),
    path("<int:pk>/upload/confirm/", ConfirmPresignedUploadAPIView.as_view(), name="photo_upload_confirm"),
    path("<int:pk>/upload/chunk/", ChunkUploadAPIView.as_view(), name="upload_photo_chunk"),
    path("<int:pk>/upload/complete/", CompleteUploadAPIView.as_view(), name="upload_complete"),

    # Photo Deletions & Presets
    path("<int:pk>/photos/<int:photo_id>/", SinglePhotoDeleteAPIView.as_view(), name="single_photo_delete"),
    path("<int:pk>/photos/bulk-delete/", BulkDeletePhotosAPIView.as_view(), name="bulk_delete_photos"),
    path("<int:pk>/photos/apply-preset/", BulkApplyPresetAPIView.as_view(), name="bulk_apply_preset"),

    # Full Event ZIP Download & AI Status
    path("<int:pk>/download-zip/", DownloadPhotosZipAPIView.as_view(), name="download_zip"),
    path("<int:pk>/ai-status/", AIStatusAPIView.as_view(), name="ai_status"),

    # Google Drive Import
    path("<int:pk>/gdrive-import/", GDriveImportStartAPIView.as_view(), name="gdrive_import_start"),
    path("<int:pk>/gdrive-import/status/", GDriveImportStatusAPIView.as_view(), name="gdrive_import_status"),
    path("<int:pk>/gdrive-import/cancel/", GDriveImportCancelAPIView.as_view(), name="gdrive_import_cancel"),
    # Watermark & Organizer AI Search
    path("<int:pk>/watermark/", EventWatermarkAPIView.as_view(), name="event_watermark"),
    path("<int:pk>/ai-search/", OrganizerAISearchAPIView.as_view(), name="organizer_ai_search"),
]

