from django.test import TestCase
from django.core.cache import cache
from rest_framework.test import APIClient
from rest_framework import status
from .models import User, Tenant


class AuthenticationAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.register_data = {
            "username": "luxestudio",
            "email": "contact@luxestudio.com",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "businessName": "Luxe Photography Studio",
            "phone": "+1 555-0199",
        }

    def test_registration_otp_flow_and_db_persistence(self):
        # Step 1: Initiate Registration
        response = self.client.post("/api/auth/register/", self.register_data, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "otp_required")
        self.assertIn("temp_token", response.data)
        temp_token = response.data["temp_token"]

        # Crucial Check: User & Tenant must NOT yet exist in DB before OTP verification!
        self.assertFalse(User.objects.filter(username="luxestudio").exists())
        self.assertFalse(Tenant.objects.filter(name="Luxe Photography Studio").exists())

        # Step 2: Read cached OTP
        cached_data = cache.get(f"otp_reg_{temp_token}")
        self.assertIsNotNone(cached_data)
        otp_code = cached_data["otp"]

        # Step 3: Verify OTP
        verify_payload = {"temp_token": temp_token, "otp": otp_code}
        res_verify = self.client.post("/api/auth/verify-otp/", verify_payload, format="json")
        self.assertEqual(res_verify.status_code, status.HTTP_201_CREATED)
        self.assertIn("tokens", res_verify.data)
        self.assertIn("access", res_verify.data["tokens"])
        self.assertEqual(res_verify.data["user"]["username"], "luxestudio")

        # Now verify records exist in DB!
        self.assertTrue(User.objects.filter(username="luxestudio").exists())
        self.assertTrue(Tenant.objects.filter(name="Luxe Photography Studio").exists())

        # Cache key must be deleted (no replay)
        self.assertIsNone(cache.get(f"otp_reg_{temp_token}"))

    def test_registration_invalid_otp(self):
        res = self.client.post("/api/auth/register/", self.register_data, format="json")
        temp_token = res.data["temp_token"]

        # Submit wrong OTP
        verify_res = self.client.post(
            "/api/auth/verify-otp/",
            {"temp_token": temp_token, "otp": "000000"},
            format="json",
        )
        self.assertEqual(verify_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", verify_res.data)
        self.assertFalse(User.objects.filter(username="luxestudio").exists())

    def test_registration_password_mismatch(self):
        data = self.register_data.copy()
        data["confirmPassword"] = "DifferentPassword123!"
        response = self.client.post("/api/auth/register/", data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("confirmPassword", response.data)

    def test_registration_duplicate_username(self):
        # Create user directly
        reg_data = self.register_data.copy()
        reg_data["skip_otp"] = True
        self.client.post("/api/auth/register/", reg_data, format="json")

        # Try registering same username
        dup_data = self.register_data.copy()
        dup_data["email"] = "other@studio.com"
        response = self.client.post("/api/auth/register/", dup_data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("username", response.data)

    def test_registration_duplicate_email(self):
        reg_data = self.register_data.copy()
        reg_data["skip_otp"] = True
        self.client.post("/api/auth/register/", reg_data, format="json")

        dup_data = self.register_data.copy()
        dup_data["username"] = "otherstudio"
        response = self.client.post("/api/auth/register/", dup_data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_login_flow_with_otp(self):
        # Register user directly
        reg_data = self.register_data.copy()
        reg_data["skip_otp"] = True
        self.client.post("/api/auth/register/", reg_data, format="json")

        # Login initiation (via email)
        login_payload = {
            "email": "contact@luxestudio.com",
            "password": "StrongPassword123!",
        }
        res = self.client.post("/api/auth/login/", login_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["status"], "otp_required")
        temp_token = res.data["temp_token"]

        # Read OTP from cache and verify
        cached_login = cache.get(f"otp_login_{temp_token}")
        self.assertIsNotNone(cached_login)
        otp_code = cached_login["otp"]

        res_verify = self.client.post(
            "/api/auth/verify-otp/",
            {"temp_token": temp_token, "otp": otp_code},
            format="json",
        )
        self.assertEqual(res_verify.status_code, status.HTTP_200_OK)
        self.assertIn("tokens", res_verify.data)
        access_token = res_verify.data["tokens"]["access"]

        # Authenticated Profile GET
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")
        profile_res = self.client.get("/api/auth/profile/")
        self.assertEqual(profile_res.status_code, status.HTTP_200_OK)
        self.assertEqual(profile_res.data["username"], "luxestudio")

    def test_login_invalid_credentials(self):
        reg_data = self.register_data.copy()
        reg_data["skip_otp"] = True
        self.client.post("/api/auth/register/", reg_data, format="json")

        bad_login = {"username": "luxestudio", "password": "WrongPassword!"}
        res = self.client.post("/api/auth/login/", bad_login, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_resend_otp(self):
        res = self.client.post("/api/auth/register/", self.register_data, format="json")
        temp_token = res.data["temp_token"]

        resend_res = self.client.post("/api/auth/resend-otp/", {"temp_token": temp_token}, format="json")
        self.assertEqual(resend_res.status_code, status.HTTP_200_OK)
        self.assertIn("message", resend_res.data)

    def test_profile_unauthorized_without_token(self):
        res = self.client.get("/api/auth/profile/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_profile_patch_update(self):
        reg_data = self.register_data.copy()
        reg_data["skip_otp"] = True
        reg = self.client.post("/api/auth/register/", reg_data, format="json")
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
        reg_data = self.register_data.copy()
        reg_data["skip_otp"] = True
        reg = self.client.post("/api/auth/register/", reg_data, format="json")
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
        good_login = {"username": "luxestudio", "password": "NewUltraPassword2026!", "skip_otp": True}
        res_new = self.client.post("/api/auth/login/", good_login, format="json")
        self.assertEqual(res_new.status_code, status.HTTP_200_OK)

    def test_token_refresh(self):
        reg_data = self.register_data.copy()
        reg_data["skip_otp"] = True
        reg = self.client.post("/api/auth/register/", reg_data, format="json")
        refresh_token = reg.data["tokens"]["refresh"]

        refresh_payload = {"refresh": refresh_token}
        res = self.client.post("/api/auth/token/refresh/", refresh_payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("access", res.data)
