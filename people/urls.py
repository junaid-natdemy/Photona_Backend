from django.urls import path

from .views import (
    EventPeopleListAPIView,
    PersonPhotosAPIView,
    RenamePersonAPIView,
    DownloadPersonPhotosZipAPIView,
    ReclusterEventPeopleAPIView,
    MergePeopleAPIView,
)

app_name = "people"

urlpatterns = [
    path("<int:event_id>/people/", EventPeopleListAPIView.as_view(), name="event_people_list"),
    path("<int:event_id>/people/<int:person_id>/photos/", PersonPhotosAPIView.as_view(), name="person_photos"),
    path("<int:event_id>/people/<int:person_id>/rename/", RenamePersonAPIView.as_view(), name="rename_person"),
    path("<int:event_id>/people/<int:person_id>/download/", DownloadPersonPhotosZipAPIView.as_view(), name="download_person_photos"),
    path("<int:event_id>/people/recluster/", ReclusterEventPeopleAPIView.as_view(), name="recluster_people"),
    path("<int:event_id>/people/merge/", MergePeopleAPIView.as_view(), name="merge_people"),
]

