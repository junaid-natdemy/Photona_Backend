from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from django.core.files.uploadedfile import SimpleUploadedFile
from accounts.models import User
from tenants.models import Tenant
from events.models import Event, EventPhoto


class AccountsAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_register_and_login_flow(self):
        # 1. Test Registration
        reg_payload = {
            "username": "teststudio",
            "email": "studio@example.com",
            "password": "SecurePassword123!",
            "password_confirm": "SecurePassword123!",
            "tenant_name": "Test Photo Studio",
        }
        res = self.client.post("/api/accounts/register/", reg_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertIn("tokens", res.data)
        self.assertIn("access", res.data["tokens"])
        self.assertEqual(res.data["user"]["username"], "teststudio")
        self.assertEqual(res.data["user"]["tenant"]["name"], "Test Photo Studio")

        # 2. Test Login
        login_payload = {
            "username": "teststudio",
            "password": "SecurePassword123!",
        }
        res = self.client.post("/api/accounts/login/", login_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        access_token = res.data["tokens"]["access"]

        # 3. Test Profile retrieval with Bearer token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")
        res = self.client.get("/api/accounts/profile/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["username"], "teststudio")
        self.assertEqual(res.data["tenant"]["name"], "Test Photo Studio")

    def test_register_duplicate_username_fails(self):
        reg_payload = {
            "username": "duplicatestudio",
            "email": "studio1@example.com",
            "password": "SecurePassword123!",
            "password_confirm": "SecurePassword123!",
            "tenant_name": "Studio 1",
        }
        res = self.client.post("/api/accounts/register/", reg_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        # Attempt to register again with same username
        reg_payload["email"] = "studio2@example.com"
        reg_payload["tenant_name"] = "Studio 2"
        res = self.client.post("/api/accounts/register/", reg_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("username", res.data)

    def test_login_invalid_password_fails(self):
        # Create user
        tenant = Tenant.objects.create(name="My Studio", email="mystudio@example.com")
        User.objects.create_user(
            username="validuser",
            email="mystudio@example.com",
            password="CorrectPassword123!",
            tenant=tenant,
        )

        res = self.client.post(
            "/api/accounts/login/",
            {"username": "validuser", "password": "WrongPassword"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_dashboard_stats_unauthorized(self):
        res = self.client.get("/api/accounts/dashboard/stats/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_dashboard_stats_authenticated_with_tenant_isolation(self):
        # Create primary tenant and user
        tenant_a = Tenant.objects.create(name="Studio Alpha", email="alpha@example.com")
        user_a = User.objects.create_user(
            username="alphastudio",
            email="alpha@example.com",
            password="Password123!",
            tenant=tenant_a,
        )

        # Create secondary tenant to verify isolation
        tenant_b = Tenant.objects.create(name="Studio Beta", email="beta@example.com")

        # Create events for tenant A
        event_a1 = Event.objects.create(tenant=tenant_a, name="Alpha Wedding", is_active=True)
        event_a2 = Event.objects.create(tenant=tenant_a, name="Alpha Birthday", is_active=False)

        # Create dummy photos for tenant A
        dummy_file = SimpleUploadedFile("test.jpg", b"dummy image bytes", content_type="image/jpeg")
        EventPhoto.objects.create(
            event=event_a1,
            image=dummy_file,
            file_size=1024 * 1024 * 2,  # 2 MB
            processing_status="completed"
        )
        EventPhoto.objects.create(
            event=event_a2,
            image=dummy_file,
            file_size=1024 * 1024 * 3,  # 3 MB
            processing_status="processing"
        )

        # Create event and photo for tenant B (should NOT be counted for tenant A)
        event_b = Event.objects.create(tenant=tenant_b, name="Beta Gala", is_active=True)
        EventPhoto.objects.create(
            event=event_b,
            image=dummy_file,
            file_size=1024 * 1024 * 10,
            processing_status="completed"
        )

        # Authenticate as user A
        self.client.force_authenticate(user=user_a)

        res = self.client.get("/api/accounts/dashboard/stats/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        data = res.data
        self.assertEqual(data["total_events"], 2)
        self.assertEqual(data["active_events"], 1)
        self.assertEqual(data["total_photos"], 2)
        self.assertEqual(data["processing_photos"], 1)
        self.assertEqual(data["completed_photos"], 1)
        self.assertEqual(data["total_storage_bytes"], 5242880)
        self.assertEqual(data["total_storage_mb"], 5.0)
        self.assertEqual(data["tenant"]["name"], "Studio Alpha")
