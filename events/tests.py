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
        # 1. Create Event (with Photona-Trail compatible fields + UI metadata)
        payload = {
            "name": "Sarah & Michael Royal Wedding",
            "event_type": "Wedding",
            "location": "Kochi, Kerala",
            "description": "Grand reception at The Beverly Hills Hotel",
            "event_date": "2026-11-15",
            "thumbnail": create_test_image("cover.jpg"),
        }
        res = self.client.post("/api/events/", payload, format="multipart")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["name"], "Sarah & Michael Royal Wedding")
        self.assertEqual(res.data["event_type"], "Wedding")
        self.assertEqual(res.data["location"], "Kochi, Kerala")
        self.assertEqual(res.data["compression_percentage"], 100)
        self.assertTrue(res.data["slug"].startswith("sarah-michael-royal-wedding-"))
        self.assertIn("/covers/luxe-studios/", res.data["cover_url"])
        self.assertIn("stats", res.data)
        event_id = res.data["id"]

        # 2. List Events
        list_res = self.client.get("/api/events/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(list_res.data["count"], 1)
        self.assertEqual(list_res.data["results"][0]["id"], event_id)
        self.assertEqual(list_res.data["results"][0]["location"], "Kochi, Kerala")
        self.assertEqual(list_res.data["results"][0]["people_count"], 0)
        self.assertEqual(list_res.data["results"][0]["total_storage_bytes"], 0)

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

    def test_upload_with_compression_and_photona_trail_paths(self):
        event = Event.objects.create(tenant=self.tenant, name="Compression Test")
        img = create_test_image("bride.jpg", size=(400, 200))

        res = self.client.post(
            f"/api/events/{event.id}/upload/",
            {"photos": [img], "compression_percentage": 50},
            format="multipart",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        photo_data = res.data["photos"][0]
        self.assertEqual(photo_data["width"], 200)
        self.assertEqual(photo_data["height"], 100)
        self.assertIn(f"/events/luxe-studios/{event.slug}/", photo_data["original_url"])
        self.assertIn(f"/thumbnails/luxe-studios/{event.slug}/", photo_data["thumbnail_url"])

        event.refresh_from_db()
        self.assertEqual(event.compression_percentage, 50)

    def test_non_destructive_preset_update_and_bulk_apply(self):
        event = Event.objects.create(tenant=self.tenant, name="Preset Test")
        photo = EventPhoto.objects.create(
            event=event,
            image=create_test_image("raw.jpg"),
            file_name="raw.jpg",
            file_hash="hash_preset_1",
        )

        # Single photo non-destructive preset + crop update
        patch_res = self.client.patch(
            f"/api/events/{event.id}/photos/{photo.id}/",
            {
                "preset_name": "wedding_warm",
                "preset_settings": {"exposure": 10, "crop": {"aspectRatio": "16:9"}},
            },
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data["preset_name"], "wedding_warm")
        self.assertEqual(patch_res.data["preset_settings"]["exposure"], 10)

        # Bulk apply preset across event
        bulk_res = self.client.post(
            f"/api/events/{event.id}/photos/apply-preset/",
            {"preset_name": "bw", "preset_settings": {"bw": True}, "apply_as_event_default": True},
            format="json",
        )
        self.assertEqual(bulk_res.status_code, status.HTTP_200_OK)
        self.assertEqual(bulk_res.data["updated_count"], 1)
        photo.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(photo.preset_name, "bw")
        self.assertEqual(event.default_preset, "bw")

    def test_gdrive_import_validation_status_and_cancel(self):
        from unittest.mock import patch
        from events.gdrive_utils import extract_gdrive_id

        self.assertEqual(
            extract_gdrive_id("https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz1234"),
            "1AbCdEfGhIjKlMnOpQrStUvWxYz1234",
        )
        self.assertIsNone(extract_gdrive_id("https://example.com/not-drive"))

        event = Event.objects.create(tenant=self.tenant, name="Drive Event")

        bad_res = self.client.post(
            f"/api/events/{event.id}/gdrive-import/",
            {"gdrive_url": "https://example.com/bad"},
            format="json",
        )
        self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)

        with patch("threading.Thread.start") as mock_start:
            start_res = self.client.post(
                f"/api/events/{event.id}/gdrive-import/",
                {
                    "gdrive_url": "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz1234",
                    "compression_percentage": 75,
                },
                format="json",
            )
            self.assertEqual(start_res.status_code, status.HTTP_202_ACCEPTED)
            mock_start.assert_called_once()

        event.refresh_from_db()
        self.assertEqual(event.compression_percentage, 75)

        status_res = self.client.get(f"/api/events/{event.id}/gdrive-import/status/")
        self.assertEqual(status_res.status_code, status.HTTP_200_OK)
        self.assertTrue(status_res.data["active"])

        cancel_res = self.client.post(f"/api/events/{event.id}/gdrive-import/cancel/")
        self.assertEqual(cancel_res.status_code, status.HTTP_200_OK)
        self.assertTrue(cancel_res.data["cancelled"])

        status_after = self.client.get(f"/api/events/{event.id}/gdrive-import/status/")
        self.assertFalse(status_after.data["active"])

    def test_watermark_update_and_organizer_ai_search(self):
        from unittest.mock import patch

        event = Event.objects.create(tenant=self.tenant, name="WM & Search Event")
        photo = EventPhoto.objects.create(
            event=event,
            image=create_test_image("wm.jpg", size=(400, 400)),
            file_name="wm.jpg",
            file_hash="hash_wm_1",
        )

        wm_res = self.client.patch(
            f"/api/events/{event.id}/watermark/",
            {
                "watermark_enabled": "true",
                "watermark_type": "text",
                "watermark_text": "Studio Photona",
                "watermark_position": "bottom-right",
                "watermark_opacity": "80",
                "watermark_size": "30",
            },
            format="multipart",
        )
        self.assertEqual(wm_res.status_code, status.HTTP_200_OK)
        self.assertTrue(wm_res.data["watermark_enabled"])
        self.assertEqual(wm_res.data["watermark_config"]["text"], "Studio Photona")

        with patch(
            "ai_engine.search.search_event_photos_by_selfie",
            return_value=[{"photo_id": photo.id, "similarity_score": 0.87, "photo": photo}],
        ):
            search_res = self.client.post(
                f"/api/events/{event.id}/ai-search/",
                {"selfie": create_test_image("selfie.jpg")},
                format="multipart",
            )
            self.assertEqual(search_res.status_code, status.HTTP_200_OK)
            self.assertEqual(search_res.data["matched_count"], 1)
            self.assertEqual(search_res.data["matches"][0]["similarity_score"], 0.87)

    def test_presigned_s3_upload_and_confirm(self):
        from unittest.mock import MagicMock, patch
        from django.test import override_settings

        event = Event.objects.create(tenant=self.tenant, name="S3 Direct Event")

        # 1. Local dev (USE_S3=False) -> returns direct_s3: false cleanly
        local_res = self.client.post(
            f"/api/events/{event.id}/upload/presign/",
            {"files": [{"filename": "a.jpg", "content_type": "image/jpeg", "file_size": 1024}]},
            format="json",
        )
        self.assertEqual(local_res.status_code, status.HTTP_200_OK)
        self.assertFalse(local_res.data["direct_s3"])

        # 2. Production S3 (USE_S3=True) -> returns presigned URLs and confirms records
        mock_s3 = MagicMock()
        mock_s3.generate_presigned_url.side_effect = [
            "https://s3.example.com/put-main",
            "https://s3.example.com/put-thumb",
        ]
        with override_settings(
            USE_S3=True,
            AWS_STORAGE_BUCKET_NAME="test-bucket",
            AWS_S3_REGION_NAME="ap-south-1",
            AWS_ACCESS_KEY_ID="AKIA_TEST",
            AWS_SECRET_ACCESS_KEY="SECRET_TEST",
        ), patch("boto3.client", return_value=mock_s3):
            presign_res = self.client.post(
                f"/api/events/{event.id}/upload/presign/",
                {"files": [{"filename": "wedding.jpg", "content_type": "image/jpeg", "file_size": 500000}]},
                format="json",
            )
            self.assertEqual(presign_res.status_code, status.HTTP_200_OK)
            self.assertTrue(presign_res.data["direct_s3"])
            item = presign_res.data["items"][0]
            self.assertEqual(item["image_put_url"], "https://s3.example.com/put-main")
            self.assertEqual(item["thumb_put_url"], "https://s3.example.com/put-thumb")

        # 3. Cross-tenant / invalid key guard on confirm
        bad_confirm = self.client.post(
            f"/api/events/{event.id}/upload/confirm/",
            {"items": [{"image_key": "events/other-studio/other/hack.jpg", "file_name": "hack.jpg"}]},
            format="json",
        )
        self.assertEqual(bad_confirm.status_code, status.HTTP_400_BAD_REQUEST)

        # 4. Valid confirm creates EventPhoto without re-downloading from S3
        ok_confirm = self.client.post(
            f"/api/events/{event.id}/upload/confirm/",
            {
                "compression_percentage": 85,
                "items": [
                    {
                        "image_key": item["image_key"],
                        "thumb_key": item["thumb_key"],
                        "file_name": "wedding.jpg",
                        "file_size": 420000,
                        "width": 4000,
                        "height": 2667,
                        "preset_name": "wedding_warm",
                        "preset_settings": {"exposure": 5},
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(ok_confirm.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ok_confirm.data["uploaded_count"], 1)
        photo = EventPhoto.objects.get(event=event, file_name="wedding.jpg")
        self.assertEqual(photo.image.name, item["image_key"])
        self.assertEqual(photo.thumbnail.name, item["thumb_key"])
        self.assertEqual(photo.preset_name, "wedding_warm")
        self.assertEqual(photo.processing_status, "pending")




