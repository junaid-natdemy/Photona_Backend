from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from .models import User, Tenant


class AuthenticationAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.register_data = {
            "username": "luxestudio",
            "email": "contact@luxestudio.com",
            "password": "StrongPassword123!",
            "password_confirm": "StrongPassword123!",
            "tenant_name": "Luxe Photography Studio",
            "phone": "+1 555-0199",
        }

    def test_registration_success(self):
        response = self.client.post("/api/auth/register/", self.register_data, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("tokens", response.data)
        self.assertIn("access", response.data["tokens"])
        self.assertIn("refresh", response.data["tokens"])
        self.assertEqual(response.data["user"]["username"], "luxestudio")
        self.assertEqual(response.data["user"]["tenant"]["name"], "Luxe Photography Studio")

        # Verify DB records
        self.assertTrue(User.objects.filter(username="luxestudio").exists())
        self.assertTrue(Tenant.objects.filter(name="Luxe Photography Studio").exists())

    def test_registration_password_mismatch(self):
        data = self.register_data.copy()
        data["password_confirm"] = "DifferentPassword123!"
        response = self.client.post("/api/auth/register/", data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password_confirm", response.data)

    def test_registration_duplicate_username(self):
        self.client.post("/api/auth/register/", self.register_data, format="json")
        # Try again with same username
        data = self.register_data.copy()
        data["email"] = "other@studio.com"
        response = self.client.post("/api/auth/register/", data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("username", response.data)

    def test_registration_duplicate_email(self):
        self.client.post("/api/auth/register/", self.register_data, format="json")
        data = self.register_data.copy()
        data["username"] = "otherstudio"
        response = self.client.post("/api/auth/register/", data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_login_flow(self):
        # Register user
        self.client.post("/api/auth/register/", self.register_data, format="json")

        # Login
        login_payload = {
            "username": "luxestudio",
            "password": "StrongPassword123!",
        }
        res = self.client.post("/api/auth/login/", login_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("tokens", res.data)
        access_token = res.data["tokens"]["access"]

        # Authenticated Profile GET
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")
        profile_res = self.client.get("/api/auth/profile/")
        self.assertEqual(profile_res.status_code, status.HTTP_200_OK)
        self.assertEqual(profile_res.data["username"], "luxestudio")
        self.assertEqual(profile_res.data["tenant"]["name"], "Luxe Photography Studio")

    def test_login_invalid_credentials(self):
        self.client.post("/api/auth/register/", self.register_data, format="json")

        bad_login = {"username": "luxestudio", "password": "WrongPassword!"}
        res = self.client.post("/api/auth/login/", bad_login, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_profile_unauthorized_without_token(self):
        res = self.client.get("/api/auth/profile/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_profile_patch_update(self):
        reg = self.client.post("/api/auth/register/", self.register_data, format="json")
        access_token = reg.data["tokens"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        update_payload = {
            "first_name": "Alexander",
            "phone": "+1 555-9999",
            "tenant_name": "Luxe Studios Global",
        }
        res = self.client.patch("/api/auth/profile/", update_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["first_name"], "Alexander")
        self.assertEqual(res.data["phone"], "+1 555-9999")
        self.assertEqual(res.data["tenant"]["name"], "Luxe Studios Global")

    def test_password_change_flow(self):
        reg = self.client.post("/api/auth/register/", self.register_data, format="json")
        access_token = reg.data["tokens"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        pwd_payload = {
            "old_password": "StrongPassword123!",
            "new_password": "NewUltraPassword2026!",
            "new_password_confirm": "NewUltraPassword2026!",
        }
        res = self.client.post("/api/auth/password/change/", pwd_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        # Login with old password must fail
        bad_login = {"username": "luxestudio", "password": "StrongPassword123!"}
        res_old = self.client.post("/api/auth/login/", bad_login, format="json")
        self.assertEqual(res_old.status_code, status.HTTP_400_BAD_REQUEST)

        # Login with new password must succeed
        good_login = {"username": "luxestudio", "password": "NewUltraPassword2026!"}
        res_new = self.client.post("/api/auth/login/", good_login, format="json")
        self.assertEqual(res_new.status_code, status.HTTP_200_OK)

    def test_token_refresh(self):
        reg = self.client.post("/api/auth/register/", self.register_data, format="json")
        refresh_token = reg.data["tokens"]["refresh"]

        refresh_payload = {"refresh": refresh_token}
        res = self.client.post("/api/auth/token/refresh/", refresh_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("access", res.data)

