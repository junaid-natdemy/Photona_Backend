from django.urls import path

from .views import (
    EventShareLinkListCreateAPIView,
    PublicEventPortalAPIView,
    PublicSelfieSearchAPIView,
    PublicDownloadPhotosZipAPIView,
    PublicDownloadSinglePhotoAPIView,
)

app_name = "guests"

urlpatterns = [
    # Studio link management
    path("events/<int:event_id>/links/", EventShareLinkListCreateAPIView.as_view(), name="event_links_list_create"),

    # Public guest portal
    path("public/events/<uuid:token>/", PublicEventPortalAPIView.as_view(), name="public_event_portal"),
    path("public/events/<uuid:token>/selfie-search/", PublicSelfieSearchAPIView.as_view(), name="public_selfie_search"),
    path("public/events/<uuid:token>/download-zip/", PublicDownloadPhotosZipAPIView.as_view(), name="public_download_zip"),
    path("public/events/<uuid:token>/download/<int:photo_id>/", PublicDownloadSinglePhotoAPIView.as_view(), name="public_download_single"),
]
