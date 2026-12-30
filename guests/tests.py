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

    def test_share_link_update_delete_and_watermarked_download(self):
        link = EventShareLink.objects.create(
            event=self.event,
            label="VIP Guests",
            is_all_photos_accessible=True,
        )
        patch_res = self.client.patch(
            f"/api/events/{self.event.id}/links/{link.id}/",
            {"label": "Family Link", "is_active": False},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data["label"], "Family Link")
        self.assertFalse(patch_res.data["is_active"])

        # Re-enable link and enable watermark on event
        self.client.patch(
            f"/api/events/{self.event.id}/links/{link.id}/",
            {"is_active": True},
            format="json",
        )
        self.event.watermark_enabled = True
        self.event.watermark_text = "Photona Studio"
        self.event.save()

        anon_client = APIClient()
        portal_res = anon_client.get(f"/api/public/events/{link.token}/?page=1&page_size=20")
        self.assertEqual(portal_res.status_code, status.HTTP_200_OK)
        self.assertTrue(portal_res.data["event"]["watermark_enabled"])
        self.assertIn("pagination", portal_res.data)

        wm_photo_res = anon_client.get(f"/api/public/events/{link.token}/download/{self.photo.id}/")
        self.assertEqual(wm_photo_res.status_code, status.HTTP_200_OK)
        self.assertGreater(len(wm_photo_res.content), 0)

        del_res = self.client.delete(f"/api/events/{self.event.id}/links/{link.id}/")
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(EventShareLink.objects.filter(id=link.id).exists())

    def test_guest_lead_capture_and_whatsapp_simulation(self):
        link = EventShareLink.objects.create(
            event=self.event,
            is_all_photos_accessible=False,
        )
        anon_client = APIClient()
        selfie_file = create_test_image("lead_selfie.jpg")

        search_res = anon_client.post(
            f"/api/public/events/{link.token}/selfie-search/",
            {
                "selfie": selfie_file,
                "guest_name": "Arjun",
                "guest_phone": "9876543210",
                "guest_age": "26",
                "guest_email": "arjun@example.com",
            },
            format="multipart",
        )
        self.assertEqual(search_res.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(search_res.data["lead_id"])
        self.assertTrue(search_res.data["whatsapp_simulated"])
        self.assertFalse(search_res.data["whatsapp_sent"])

        leads_res = self.client.get(f"/api/events/{self.event.id}/leads/")
        self.assertEqual(leads_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(leads_res.data), 1)
        self.assertEqual(leads_res.data[0]["name"], "Arjun")
        self.assertEqual(leads_res.data[0]["phone"], "9876543210")

    def test_format_whatsapp_phone_international_and_indian(self):
        from guests.whatsapp import format_whatsapp_phone

        self.assertEqual(format_whatsapp_phone("9876543210"), "919876543210")
        self.assertEqual(format_whatsapp_phone("09876543210"), "919876543210")
        self.assertEqual(format_whatsapp_phone("+919876543210"), "919876543210")
        self.assertEqual(format_whatsapp_phone("+971501234567"), "971501234567")
        # 10-digit total with explicit '+' country code (e.g. Singapore +65) must NOT prepend 91
        self.assertEqual(format_whatsapp_phone("+6581234567"), "6581234567")
        self.assertEqual(format_whatsapp_phone("+14155551234"), "14155551234")
