import io
from PIL import Image
from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from authentication.models import User, Tenant
from events.models import Event, EventPhoto
from dashboard.models import ContactInquiry


def create_test_image(filename="test.jpg", size=(100, 100), color=(0, 255, 0)):
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="JPEG")
    return SimpleUploadedFile(filename, buf.getvalue(), content_type="image/jpeg")


class DashboardAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tenant = Tenant.objects.create(name="Apex Photography", email="apex@studios.com")
        self.user = User.objects.create_user(
            username="apexowner",
            email="apex@studios.com",
            password="StrongPassword123!",
            role="tenant_admin",
            tenant=self.tenant,
        )

        # Login and obtain JWT
        login_res = self.client.post(
            "/api/auth/login/",
            {"username": "apexowner", "password": "StrongPassword123!", "skip_otp": True},
            format="json",
        )
        self.access_token = login_res.data["tokens"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

    def test_dashboard_stats(self):
        event1 = Event.objects.create(tenant=self.tenant, name="Event 1", is_active=True)
        event2 = Event.objects.create(tenant=self.tenant, name="Event 2", is_active=False)

        EventPhoto.objects.create(
            event=event1,
            image=create_test_image("p1.jpg"),
            file_hash="h1",
            file_size=1048576,  # 1 MB
            processing_status="completed",
        )
        EventPhoto.objects.create(
            event=event1,
            image=create_test_image("p2.jpg"),
            file_hash="h2",
            file_size=2097152,  # 2 MB
            processing_status="processing",
        )

        res = self.client.get("/api/dashboard/stats/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["total_events"], 2)
        self.assertEqual(res.data["active_events"], 1)
        self.assertEqual(res.data["total_photos"], 2)
        self.assertEqual(res.data["completed_photos"], 1)
        self.assertEqual(res.data["processing_photos"], 1)
        self.assertEqual(res.data["total_storage_mb"], 3.0)
        self.assertEqual(res.data["tenant"]["name"], "Apex Photography")

    def test_dashboard_overview(self):
        Event.objects.create(tenant=self.tenant, name="Recent Event 1")
        Event.objects.create(tenant=self.tenant, name="Recent Event 2")

        res = self.client.get("/api/dashboard/overview/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("stats", res.data)
        self.assertIn("recent_events", res.data)
        self.assertEqual(len(res.data["recent_events"]), 2)
        self.assertEqual(res.data["stats"]["total_events"], 2)

    def test_plans_and_usage(self):
        Event.objects.create(tenant=self.tenant, name="Wedding Gala")

        res = self.client.get("/api/dashboard/plans/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("current_tier", res.data)
        self.assertEqual(res.data["current_tier"]["name"], "Studio Pro Tier")
        self.assertIn("usages", res.data)
        self.assertEqual(res.data["usages"]["total_events"], 1)
        self.assertIn("recent_invoices", res.data)
        self.assertGreaterEqual(len(res.data["recent_invoices"]), 1)

    def test_contact_inquiry_submission(self):
        payload = {
            "name": "Jane Doe",
            "email": "jane@studio.com",
            "subject": "Storage Upgrade Question",
            "message": "We have 500k wedding photos to import. What is your custom pricing?",
        }
        res = self.client.post("/api/dashboard/contact/", payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["status"], "success")
        self.assertIn("Jane Doe", res.data["message"])

        # Check DB
        self.assertTrue(ContactInquiry.objects.filter(email="jane@studio.com").exists())

    def test_contact_inquiry_validation(self):
        # Empty message
        bad_payload = {"name": "", "email": "invalid-email", "message": ""}
        res = self.client.post("/api/dashboard/contact/", bad_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("name", res.data)
        self.assertIn("email", res.data)
        self.assertIn("message", res.data)

