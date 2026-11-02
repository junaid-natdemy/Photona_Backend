import io
from PIL import Image
from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from authentication.models import User, Tenant
from events.models import Event, EventPhoto
from guests.models import EventShareLink


def create_test_image(filename="guest_photo.jpg", size=(100, 100), color=(180, 200, 100)):
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="JPEG")
    return SimpleUploadedFile(filename, buf.getvalue(), content_type="image/jpeg")


class GuestsAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tenant = Tenant.objects.create(name="Luxe VIP Studio", email="vip@studio.com")
        self.user = User.objects.create_user(
            username="vipowner",
            email="vip@studio.com",
            password="StrongPassword123!",
            role="tenant_admin",
            tenant=self.tenant,
        )

        login_res = self.client.post(
            "/api/auth/login/",
            {"username": "vipowner", "password": "StrongPassword123!", "skip_otp": True},
            format="json",
        )
        self.access_token = login_res.data["tokens"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

        self.event = Event.objects.create(tenant=self.tenant, name="VIP Awards Gala")
        self.photo = EventPhoto.objects.create(
            event=self.event,
            image=create_test_image("gala.jpg"),
            file_name="gala.jpg",
            file_hash="vip_hash",
        )

    def test_create_and_list_share_links(self):
        # 1. Create Share Link
        link_payload = {
            "pin_code": "4821",
            "is_all_photos_accessible": True,
        }
        create_res = self.client.post(
            f"/api/events/{self.event.id}/links/",
            link_payload,
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_res.data["pin_code"], "4821")
        self.assertTrue(create_res.data["has_pin"])
        self.assertIn("qr_code_data_uri", create_res.data)
        self.assertTrue(create_res.data["qr_code_data_uri"].startswith("data:image/png;base64,"))

        # 2. List Share Links
        list_res = self.client.get(f"/api/events/{self.event.id}/links/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.data), 1)

    def test_public_guest_portal_without_pin(self):
        link = EventShareLink.objects.create(
            event=self.event,
            is_all_photos_accessible=True,
        )

        # Public client (no Authorization header)
        anon_client = APIClient()
        res = anon_client.get(f"/api/public/events/{link.token}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["event"]["name"], "VIP Awards Gala")
        self.assertEqual(res.data["event"]["studio_name"], "Luxe VIP Studio")
        self.assertEqual(len(res.data["photos"]), 1)

    def test_public_guest_portal_with_pin_protection(self):
        link = EventShareLink.objects.create(
            event=self.event,
            pin_code="9988",
            is_all_photos_accessible=True,
        )

        anon_client = APIClient()

        # Missing PIN -> 401
        res_fail = anon_client.get(f"/api/public/events/{link.token}/")
        self.assertEqual(res_fail.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertTrue(res_fail.data.get("requires_pin"))

        # Wrong PIN -> 401
        res_wrong = anon_client.get(f"/api/public/events/{link.token}/?pin=1111")
        self.assertEqual(res_wrong.status_code, status.HTTP_401_UNAUTHORIZED)

        # Correct PIN -> 200
        res_ok = anon_client.get(f"/api/public/events/{link.token}/?pin=9988")
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_ok.data["photos"]), 1)

    def test_public_selfie_search(self):
        link = EventShareLink.objects.create(
            event=self.event,
            is_all_photos_accessible=False,
        )

        anon_client = APIClient()
        selfie_file = create_test_image("my_selfie.jpg", color=(250, 150, 100))

        res = anon_client.post(
            f"/api/public/events/{link.token}/selfie-search/",
            {"selfie": selfie_file},
            format="multipart",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("matched_count", res.data)
        self.assertIn("similarity_threshold", res.data)
        self.assertIn("photos", res.data)
        self.assertGreaterEqual(res.data["matched_count"], 1)

    def test_public_download_zip_and_single(self):
        link = EventShareLink.objects.create(
            event=self.event,
            is_all_photos_accessible=True,
        )

        anon_client = APIClient()

        # 1. Download ZIP
        zip_res = anon_client.get(f"/api/public/events/{link.token}/download-zip/")
        self.assertEqual(zip_res.status_code, status.HTTP_200_OK)
        self.assertEqual(zip_res["Content-Type"], "application/zip")

        # 2. Download Single Photo
        photo_res = anon_client.get(f"/api/public/events/{link.token}/download/{self.photo.id}/")
        self.assertEqual(photo_res.status_code, status.HTTP_200_OK)
        self.assertIn("attachment", photo_res["Content-Disposition"])
