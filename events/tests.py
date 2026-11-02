import io
from PIL import Image
from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from authentication.models import User, Tenant
from events.models import Event, EventPhoto


def create_test_image(filename="test.jpg", size=(200, 200), color=(255, 0, 0)):
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="JPEG")
    return SimpleUploadedFile(filename, buf.getvalue(), content_type="image/jpeg")


class EventsAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tenant = Tenant.objects.create(name="Luxe Studios", email="luxe@studios.com")
        self.user = User.objects.create_user(
            username="luxeowner",
            email="luxe@studios.com",
            password="StrongPassword123!",
            role="tenant_admin",
            tenant=self.tenant,
        )

        # Login and obtain JWT
        login_res = self.client.post(
            "/api/auth/login/",
            {"username": "luxeowner", "password": "StrongPassword123!", "skip_otp": True},
            format="json",
        )
        self.access_token = login_res.data["tokens"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def test_create_and_list_event(self):
        # 1. Create Event
        payload = {
            "name": "Sarah & Michael Royal Wedding",
            "description": "Grand reception at The Beverly Hills Hotel",
            "event_date": "2026-11-15",
            "thumbnail": create_test_image("cover.jpg"),
        }
        res = self.client.post("/api/events/", payload, format="multipart")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["name"], "Sarah & Michael Royal Wedding")
        self.assertIn("stats", res.data)
        event_id = res.data["id"]

        # 2. List Events
        list_res = self.client.get("/api/events/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(list_res.data["count"], 1)
        self.assertEqual(list_res.data["results"][0]["id"], event_id)

    def test_retrieve_and_patch_event(self):
        event = Event.objects.create(
            tenant=self.tenant,
            name="Original Title",
            description="Original description",
        )

        # Retrieve
        get_res = self.client.get(f"/api/events/{event.id}/")
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        self.assertEqual(get_res.data["name"], "Original Title")

        # Patch
        patch_res = self.client.patch(
            f"/api/events/{event.id}/",
            {"name": "Updated Title", "is_active": False},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data["name"], "Updated Title")
        self.assertFalse(patch_res.data["is_active"])

    def test_delete_event(self):
        event = Event.objects.create(tenant=self.tenant, name="To Be Deleted")
        res = self.client.delete(f"/api/events/{event.id}/")
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Event.objects.filter(id=event.id).exists())

    def test_batch_photo_upload_and_list(self):
        event = Event.objects.create(tenant=self.tenant, name="Gala Night")

        img1 = create_test_image("photo1.jpg", color=(100, 150, 200))
        img2 = create_test_image("photo2.jpg", color=(200, 100, 50))

        upload_res = self.client.post(
            f"/api/events/{event.id}/upload/",
            {"photos": [img1, img2]},
            format="multipart",
        )
        self.assertEqual(upload_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(upload_res.data["uploaded_count"], 2)
        self.assertEqual(len(upload_res.data["photos"]), 2)

        # List photos
        photos_res = self.client.get(f"/api/events/{event.id}/photos/")
        self.assertEqual(photos_res.status_code, status.HTTP_200_OK)
        self.assertEqual(photos_res.data["count"], 2)

    def test_single_and_bulk_photo_delete(self):
        event = Event.objects.create(tenant=self.tenant, name="Photo Delete Event")
        photo1 = EventPhoto.objects.create(
            event=event, image=create_test_image("p1.jpg"), file_hash="hash1"
        )
        photo2 = EventPhoto.objects.create(
            event=event, image=create_test_image("p2.jpg"), file_hash="hash2"
        )
        photo3 = EventPhoto.objects.create(
            event=event, image=create_test_image("p3.jpg"), file_hash="hash3"
        )

        # Delete single photo
        del_single = self.client.delete(f"/api/events/{event.id}/photos/{photo1.id}/")
        self.assertEqual(del_single.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(EventPhoto.objects.filter(id=photo1.id).exists())

        # Bulk delete remaining photos
        del_bulk = self.client.post(
            f"/api/events/{event.id}/photos/bulk-delete/",
            {"photo_ids": [photo2.id, photo3.id]},
            format="json",
        )
        self.assertEqual(del_bulk.status_code, status.HTTP_200_OK)
        self.assertEqual(del_bulk.data["deleted_count"], 2)
        self.assertEqual(event.photos.count(), 0)

    def test_ai_status_endpoint(self):
        event = Event.objects.create(tenant=self.tenant, name="AI Status Test", ai_status="ready")
        EventPhoto.objects.create(
            event=event,
            image=create_test_image("p.jpg"),
            file_hash="h1",
            processing_status="completed",
            face_count=3,
        )

        res = self.client.get(f"/api/events/{event.id}/ai-status/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["ai_status"], "ready")
        self.assertEqual(res.data["total_photos"], 1)
        self.assertEqual(res.data["processed_photos"], 1)
        self.assertEqual(res.data["progress_percentage"], 100.0)
        self.assertEqual(res.data["faces_detected"], 3)

    def test_download_photos_zip(self):
        event = Event.objects.create(tenant=self.tenant, name="Zip Test Event")
        EventPhoto.objects.create(
            event=event,
            image=create_test_image("p_zip.jpg"),
            file_name="p_zip.jpg",
            file_hash="h_zip",
        )

        res = self.client.get(f"/api/events/{event.id}/download-zip/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res["Content-Type"], "application/zip")
        self.assertIn("attachment", res["Content-Disposition"])

