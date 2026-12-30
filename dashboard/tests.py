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
        self.assertEqual(res.data["current_tier"]["slug"], "free")
        self.assertIn("usages", res.data)
        self.assertEqual(res.data["usages"]["total_events"], 1)
        self.assertIn("plans", res.data)
        self.assertEqual(len(res.data["plans"]), 4)
        self.assertIn("recent_invoices", res.data)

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


class SuperAdminTenantAPITests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Studio One", email="one@studio.com")
        self.tenant_user = User.objects.create_user(
            username="studioone",
            email="one@studio.com",
            password="StrongPassword123!",
            role="tenant_admin",
            tenant=self.tenant,
        )
        self.super_admin = User.objects.create_user(
            username="superadmin",
            email="admin@photona.io",
            password="SuperPassword123!",
            role="super_admin",
            is_superuser=True,
        )
        self.client = APIClient()

    def test_non_super_admin_forbidden(self):
        self.client.force_authenticate(user=self.tenant_user)
        res = self.client.get("/api/admin/tenants/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_super_admin_tenant_crud_and_s3_cleanup(self):
        from unittest.mock import patch

        Event.objects.create(tenant=self.tenant, name="Studio One Gala")
        self.client.force_authenticate(user=self.super_admin)

        # List
        list_res = self.client.get("/api/admin/tenants/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(list_res.data["kpis"]["total_tenants"], 1)
        self.assertEqual(list_res.data["results"][0]["plan"], "Free")
        self.assertEqual(list_res.data["results"][0]["events_count"], 1)

        # Create
        create_res = self.client.post(
            "/api/admin/tenants/",
            {
                "studio_name": "Luxe Frames",
                "username": "luxeframes",
                "email": "luxe@frames.com",
                "password": "StrongPassword123!",
                "phone": "9876543210",
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_res.data["name"], "Luxe Frames")
        self.assertEqual(create_res.data["plan"], "Free")
        new_id = create_res.data["id"]

        # Suspend + Edit
        patch_res = self.client.patch(
            f"/api/admin/tenants/{new_id}/",
            {"studio_name": "Luxe Frames Pro", "is_active": False},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertFalse(patch_res.data["is_active"])
        self.assertFalse(User.objects.get(username="luxeframes").is_active)

        # Delete (with photo to trigger storage cleanup)
        new_tenant = Tenant.objects.get(pk=new_id)
        ev = Event.objects.create(tenant=new_tenant, name="Luxe Event")
        EventPhoto.objects.create(
            event=ev,
            image=create_test_image("luxe.jpg"),
            file_hash="hash_luxe_1",
            file_size=2048,
        )
        with patch("dashboard.admin_views.delete_storage_keys_async") as mock_clean:
            del_res = self.client.delete(f"/api/admin/tenants/{new_id}/")
            self.assertEqual(del_res.status_code, status.HTTP_200_OK)
            self.assertGreaterEqual(del_res.data["cleaned_keys"], 1)
            mock_clean.assert_called_once()
        self.assertFalse(Tenant.objects.filter(pk=new_id).exists())

    def test_super_admin_events_list_update_and_delete(self):
        from unittest.mock import patch

        ev = Event.objects.create(
            tenant=self.tenant,
            name="Admin Visible Gala",
            event_type="Wedding",
            location="Kochi",
        )
        EventPhoto.objects.create(
            event=ev,
            image=create_test_image("gala.jpg"),
            file_hash="hash_gala_1",
            file_size=4096,
        )

        # Non-super-admin blocked
        self.client.force_authenticate(user=self.tenant_user)
        self.assertEqual(self.client.get("/api/admin/events/").status_code, status.HTTP_403_FORBIDDEN)

        # Super-admin list
        self.client.force_authenticate(user=self.super_admin)
        list_res = self.client.get("/api/admin/events/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(list_res.data["kpis"]["total_events"], 1)
        self.assertEqual(list_res.data["kpis"]["total_photos"], 1)
        self.assertEqual(list_res.data["results"][0]["name"], "Admin Visible Gala")
        self.assertEqual(list_res.data["results"][0]["tenant_name"], "Studio One")

        # Update + toggle inactive
        patch_res = self.client.patch(
            f"/api/admin/events/{ev.id}/",
            {"name": "Admin Updated Gala", "location": "Calicut", "is_active": False},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data["name"], "Admin Updated Gala")
        self.assertEqual(patch_res.data["status"], "Completed")
        self.assertFalse(patch_res.data["is_active"])

        # Delete + S3 cleanup
        with patch("dashboard.admin_views.delete_storage_keys_async") as mock_clean:
            del_res = self.client.delete(f"/api/admin/events/{ev.id}/")
            self.assertEqual(del_res.status_code, status.HTTP_200_OK)
            self.assertGreaterEqual(del_res.data["cleaned_keys"], 1)
            mock_clean.assert_called_once()
        self.assertFalse(Event.objects.filter(pk=ev.id).exists())

    def test_super_admin_photos_list_filter_and_bulk_delete(self):
        from datetime import date, timedelta
        from unittest.mock import patch

        other_tenant = Tenant.objects.create(name="Studio Two", email="two@studio.com")
        ev1 = Event.objects.create(tenant=self.tenant, name="Wedding One")
        ev2 = Event.objects.create(tenant=other_tenant, name="Corporate Two")

        p1 = EventPhoto.objects.create(
            event=ev1,
            image=create_test_image("alpha.jpg"),
            file_name="alpha.jpg",
            file_hash="hash_alpha",
            file_size=1024,
            processing_status="completed",
            face_count=2,
        )
        p1.file_size = 1024
        p1.save(update_fields=["file_size"])

        p2 = EventPhoto.objects.create(
            event=ev1,
            image=create_test_image("beta.jpg"),
            file_name="beta.jpg",
            file_hash="hash_beta",
            file_size=50000,
            processing_status="pending",
        )
        p2.file_size = 50000
        p2.save(update_fields=["file_size"])

        p3 = EventPhoto.objects.create(
            event=ev2,
            image=create_test_image("gamma.jpg"),
            file_name="gamma.jpg",
            file_hash="hash_gamma",
            file_size=2048,
            processing_status="failed",
        )
        p3.file_size = 2048
        p3.save(update_fields=["file_size"])

        # Non-super-admin forbidden on both endpoints
        self.client.force_authenticate(user=self.tenant_user)
        self.assertEqual(self.client.get("/api/admin/photos/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.post("/api/admin/photos/bulk-delete/", {"photo_ids": [p1.id]}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Super-admin list all
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/api/admin/photos/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["kpis"]["total_photos"], 3)
        self.assertEqual(res.data["kpis"]["indexed_photos"], 1)
        self.assertEqual(res.data["kpis"]["pending_photos"], 1)
        self.assertEqual(res.data["kpis"]["failed_photos"], 1)
        self.assertEqual(len(res.data["filter_options"]["tenants"]), 2)
        self.assertEqual(len(res.data["filter_options"]["events"]), 2)
        self.assertEqual(res.data["count"], 3)
        self.assertFalse(res.data["has_more"])

        # Filter by tenant_id
        r_tenant = self.client.get(f"/api/admin/photos/?tenant_id={other_tenant.id}")
        self.assertEqual(r_tenant.data["count"], 1)
        self.assertEqual(r_tenant.data["results"][0]["file_name"], "gamma.jpg")
        # KPIs reflect active filter
        self.assertEqual(r_tenant.data["kpis"]["total_photos"], 1)
        self.assertEqual(r_tenant.data["kpis"]["failed_photos"], 1)
        self.assertEqual(r_tenant.data["kpis"]["indexed_photos"], 0)
        self.assertEqual(r_tenant.data["kpis"]["total_storage_bytes"], 2048)

        # Filter by event_id
        r_event = self.client.get(f"/api/admin/photos/?event_id={ev1.id}")
        self.assertEqual(r_event.data["count"], 2)

        # Filter by ai_status
        r_status = self.client.get("/api/admin/photos/?ai_status=completed")
        self.assertEqual(r_status.data["count"], 1)
        self.assertEqual(r_status.data["results"][0]["file_name"], "alpha.jpg")

        # Filter by search
        r_search = self.client.get("/api/admin/photos/?search=Corporate")
        self.assertEqual(r_search.data["count"], 1)
        self.assertEqual(r_search.data["results"][0]["event_name"], "Corporate Two")

        # Filter by date_from / date_to
        today = date.today().isoformat()
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        r_date = self.client.get(f"/api/admin/photos/?date_from={today}&date_to={today}")
        self.assertEqual(r_date.data["count"], 3)
        r_future = self.client.get(f"/api/admin/photos/?date_from={tomorrow}")
        self.assertEqual(r_future.data["count"], 0)

        # Sort largest & name
        r_largest = self.client.get("/api/admin/photos/?sort=largest")
        self.assertEqual(r_largest.data["results"][0]["file_name"], "beta.jpg")
        r_name = self.client.get("/api/admin/photos/?sort=name")
        self.assertEqual(r_name.data["results"][0]["file_name"], "alpha.jpg")

        # Pagination
        r_page1 = self.client.get("/api/admin/photos/?limit=2&offset=0")
        self.assertEqual(len(r_page1.data["results"]), 2)
        self.assertTrue(r_page1.data["has_more"])
        r_page2 = self.client.get("/api/admin/photos/?limit=2&offset=2")
        self.assertEqual(len(r_page2.data["results"]), 1)
        self.assertFalse(r_page2.data["has_more"])

        # Bulk delete with S3 cleanup
        with patch("dashboard.admin_views.delete_storage_keys_async") as mock_clean:
            del_res = self.client.post(
                "/api/admin/photos/bulk-delete/",
                {"photo_ids": [p1.id, p2.id]},
                format="json",
            )
            self.assertEqual(del_res.status_code, status.HTTP_200_OK)
            self.assertEqual(del_res.data["deleted_count"], 2)
            self.assertGreaterEqual(del_res.data["cleaned_keys"], 2)
            mock_clean.assert_called_once()
        self.assertEqual(EventPhoto.objects.count(), 1)
        self.assertTrue(EventPhoto.objects.filter(pk=p3.id).exists())

    def test_super_admin_person_albums_and_person_filter(self):
        from people.models import EventPerson

        ev = Event.objects.create(tenant=self.tenant, name="Person Test Wedding")
        p1 = EventPhoto.objects.create(
            event=ev,
            image=create_test_image("bride1.jpg"),
            file_name="bride1.jpg",
            file_hash="hash_bride1",
            processing_status="completed",
        )
        p2 = EventPhoto.objects.create(
            event=ev,
            image=create_test_image("group.jpg"),
            file_name="group.jpg",
            file_hash="hash_group",
            processing_status="completed",
        )
        person = EventPerson.objects.create(
            event=ev,
            name="Ananya",
            is_named=True,
            face_count=2,
        )
        person.photos.add(p1)

        # Non-super-admin forbidden
        self.client.force_authenticate(user=self.tenant_user)
        self.assertEqual(
            self.client.get("/api/admin/photos/albums/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Super-admin list person albums
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get(f"/api/admin/photos/albums/?event_id={ev.id}")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["count"], 1)
        self.assertEqual(res.data["results"][0]["name"], "Ananya")
        self.assertEqual(res.data["results"][0]["photos_count"], 1)
        self.assertTrue(res.data["results"][0]["is_named"])

        # Filter /api/admin/photos/ by person_id
        photos_res = self.client.get(f"/api/admin/photos/?person_id={person.id}")
        self.assertEqual(photos_res.status_code, status.HTTP_200_OK)
        self.assertEqual(photos_res.data["count"], 1)
        self.assertEqual(photos_res.data["results"][0]["file_name"], "bride1.jpg")

    def test_super_admin_leads_list_edit_delete_and_export(self):
        from unittest.mock import patch
        from guests.models import GuestLead

        other_tenant = Tenant.objects.create(name="Studio Two", email="two_leads@studio.com")
        ev1 = Event.objects.create(tenant=self.tenant, name="Wedding Leads")
        ev2 = Event.objects.create(tenant=other_tenant, name="Corp Leads")

        l1 = GuestLead.objects.create(
            event=ev1,
            name="Rahul Nair",
            phone="+919876543210",
            email="rahul@example.com",
            age=28,
            matched_count=14,
            whatsapp_sent=True,
        )
        l2 = GuestLead.objects.create(
            event=ev2,
            name="Meera Menon",
            phone="+919111222333",
            email="",
            matched_count=6,
            whatsapp_sent=False,
            selfie=create_test_image("meera_selfie.jpg"),
        )

        # Non-super-admin forbidden on all 3 endpoints
        self.client.force_authenticate(user=self.tenant_user)
        self.assertEqual(self.client.get("/api/admin/leads/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/admin/leads/export/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.patch(f"/api/admin/leads/{l1.id}/", {"name": "Hack"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Super-admin list & dynamic KPIs
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/api/admin/leads/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["kpis"]["total_leads"], 2)
        self.assertEqual(res.data["kpis"]["whatsapp_sent_count"], 1)
        self.assertEqual(res.data["kpis"]["whatsapp_pending_count"], 1)
        self.assertEqual(res.data["kpis"]["total_matched_photos"], 20)

        # Filter by whatsapp_sent=false & verify KPIs update
        res_pending = self.client.get("/api/admin/leads/?whatsapp_sent=false")
        self.assertEqual(res_pending.data["count"], 1)
        self.assertEqual(res_pending.data["results"][0]["name"], "Meera Menon")
        self.assertEqual(res_pending.data["kpis"]["total_leads"], 1)
        self.assertEqual(res_pending.data["kpis"]["total_matched_photos"], 6)

        # Edit lead
        patch_res = self.client.patch(
            f"/api/admin/leads/{l2.id}/",
            {"name": "Meera K", "email": "meera@example.com", "whatsapp_sent": True},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data["name"], "Meera K")
        self.assertTrue(patch_res.data["whatsapp_sent"])

        # CSV Export with UTF-8 BOM
        csv_res = self.client.get(f"/api/admin/leads/export/?event_id={ev1.id}")
        self.assertEqual(csv_res.status_code, status.HTTP_200_OK)
        content = csv_res.content.decode("utf-8")
        self.assertTrue(content.startswith("\ufeff"))
        self.assertIn("Rahul Nair", content)
        self.assertNotIn("Meera K", content)

        # Delete lead + selfie storage cleanup
        with patch("dashboard.admin_views.delete_storage_keys_async") as mock_clean:
            del_res = self.client.delete(f"/api/admin/leads/{l2.id}/")
            self.assertEqual(del_res.status_code, status.HTTP_200_OK)
            self.assertEqual(del_res.data["cleaned_keys"], 1)
            mock_clean.assert_called_once()
        self.assertFalse(GuestLead.objects.filter(pk=l2.id).exists())

    def test_super_admin_storage_overview(self):
        other_tenant = Tenant.objects.create(name="Studio Storage Two", email="st2@studio.com", is_active=False)
        ev1 = Event.objects.create(tenant=self.tenant, name="Wedding St", event_type="Wedding")
        ev2 = Event.objects.create(tenant=other_tenant, name="Corp St", event_type="Corporate")

        p1 = EventPhoto.objects.create(
            event=ev1,
            image=create_test_image("s1.jpg"),
            file_hash="hs1",
            file_size=10000,
        )
        p1.file_size = 10000
        p1.save(update_fields=["file_size"])

        p2 = EventPhoto.objects.create(
            event=ev2,
            image=create_test_image("s2.jpg"),
            file_hash="hs2",
            file_size=5000,
        )
        p2.file_size = 5000
        p2.save(update_fields=["file_size"])

        # Non-super-admin forbidden
        self.client.force_authenticate(user=self.tenant_user)
        self.assertEqual(self.client.get("/api/admin/storage/").status_code, status.HTTP_403_FORBIDDEN)

        # Super-admin overview
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/api/admin/storage/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["kpis"]["platform_capacity"], "Unlimited")
        self.assertEqual(res.data["kpis"]["total_storage_bytes"], 15000)
        self.assertEqual(res.data["kpis"]["total_files"], 2)
        self.assertEqual(res.data["kpis"]["total_tenants"], 2)
        self.assertEqual(res.data["kpis"]["active_tenants"], 1)
        self.assertEqual(res.data["top_tenants"][0]["name"], "Studio One")
        self.assertEqual(res.data["top_tenants"][0]["limit"], "Unlimited")

        # Filter by status=active
        res_active = self.client.get("/api/admin/storage/?status=active")
        self.assertEqual(res_active.data["count"], 1)
        self.assertEqual(res_active.data["tenants"][0]["name"], "Studio One")


class BillingQuotaAndPlanTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tenant = Tenant.objects.create(name="Quota Studio", email="quota@studio.com")
        self.admin = User.objects.create_user(
            username="billingadmin",
            email="badmin@photona.io",
            password="StrongPassword123!",
            role="super_admin",
            is_superuser=True,
        )

    def test_seeded_plans_and_trial_defaults(self):
        from dashboard.models import SubscriptionPlan
        from dashboard.billing_service import (
            get_or_create_studio_subscription,
            check_feature_allowed,
        )

        self.assertEqual(SubscriptionPlan.objects.count(), 4)
        free = SubscriptionPlan.objects.get(slug="free")
        basic = SubscriptionPlan.objects.get(slug="basic")
        pro = SubscriptionPlan.objects.get(slug="pro")
        biz = SubscriptionPlan.objects.get(slug="business")

        self.assertEqual(free.album_limit, 5)
        self.assertEqual(free.trial_days, 7)
        self.assertTrue(free.allow_watermark)

        self.assertEqual(basic.album_limit, 10)
        self.assertFalse(basic.allow_watermark)
        self.assertFalse(basic.allow_whatsapp)
        self.assertFalse(basic.allow_presets)

        self.assertEqual(pro.album_limit, 50)
        self.assertTrue(pro.allow_watermark)

        self.assertEqual(biz.album_limit, 0)  # Unlimited

        sub = get_or_create_studio_subscription(self.tenant)
        self.assertEqual(sub.status, "trial")
        self.assertTrue(sub.is_active_access)
        allowed, _ = check_feature_allowed(self.tenant, "allow_watermark")
        self.assertTrue(allowed)

    def test_downgrade_preserves_data_and_blocks_new_uploads_and_events(self):
        from dashboard.models import SubscriptionPlan
        from dashboard.billing_service import (
            activate_studio_subscription,
            check_can_create_event,
            check_can_upload_photos,
            check_feature_allowed,
        )

        pro = SubscriptionPlan.objects.get(slug="pro")
        basic = SubscriptionPlan.objects.get(slug="basic")

        # Activate Pro (250 GB)
        activate_studio_subscription(self.tenant, pro, billing_cycle="monthly", source="user")
        ev = Event.objects.create(tenant=self.tenant, name="Big Wedding")
        p = EventPhoto.objects.create(
            event=ev,
            image=create_test_image("big.jpg"),
            file_hash="hash_big",
            file_size=60 * 1024 * 1024 * 1024,  # 60 GB simulated
        )
        p.file_size = 60 * 1024 * 1024 * 1024
        p.save(update_fields=["file_size"])

        # Downgrade to Basic (50 GB limit, no watermark) via Admin
        sub = activate_studio_subscription(
            self.tenant,
            basic,
            billing_cycle="monthly",
            source="admin",
            actor=self.admin,
            admin_note="Manual downgrade",
        )
        self.assertEqual(sub.updated_source, "admin")
        self.assertEqual(sub.updated_by, self.admin)

        # Existing photo still preserved, but new upload is blocked
        self.assertTrue(EventPhoto.objects.filter(pk=p.id).exists())
        can_upload, reason = check_can_upload_photos(self.tenant, incoming_bytes=1024)
        self.assertFalse(can_upload)
        self.assertIn("Storage limit reached", reason)

        # Basic plan blocks watermark
        can_wm, wm_reason = check_feature_allowed(self.tenant, "allow_watermark")
        self.assertFalse(can_wm)
        self.assertIn("Custom Watermark", wm_reason)

        # Event creation still allowed (1 < 10)
        can_ev, _ = check_can_create_event(self.tenant)
        self.assertTrue(can_ev)

    def test_razorpay_checkout_verify_and_admin_subscriptions_payments(self):
        from django.test import override_settings
        from dashboard.models import PaymentTransaction, SubscriptionPlan

        pro = SubscriptionPlan.objects.get(slug="pro")
        basic = SubscriptionPlan.objects.get(slug="basic")

        studio_user = User.objects.create_user(
            username="rzp_studio",
            email="rzp@studio.com",
            password="StrongPassword123!",
            role="tenant_admin",
            tenant=self.tenant,
        )

        # Studio Razorpay simulated checkout + verify in DEBUG=True
        self.client.force_authenticate(user=studio_user)
        with override_settings(DEBUG=True, RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET=""):
            chk = self.client.post(
                "/api/dashboard/billing/checkout/",
                {"plan_id": pro.id, "billing_cycle": "monthly"},
                format="json",
            )
            self.assertEqual(chk.status_code, status.HTTP_200_OK)
            sub_id = chk.data["order"]["id"]
            self.assertTrue(chk.data["order"]["simulated"])
            self.assertEqual(chk.data["order"]["mode"], "subscription")

            ver = self.client.post(
                "/api/dashboard/billing/verify/",
                {"plan_id": pro.id, "billing_cycle": "monthly", "razorpay_subscription_id": sub_id},
                format="json",
            )
            self.assertEqual(ver.status_code, status.HTTP_200_OK)
            self.assertEqual(ver.data["status"], "activated")

            # Studio cancels autopay -> keeps access until current_period_end
            cancel_res = self.client.post("/api/dashboard/billing/cancel/")
            self.assertEqual(cancel_res.status_code, status.HTTP_200_OK)
            self.assertEqual(cancel_res.data["status"], "cancelled")
            self.tenant.subscription.refresh_from_db()
            self.assertTrue(self.tenant.subscription.is_active_access)

        # Super Admin views subscriptions -> updated_source == "user"
        self.client.force_authenticate(user=self.admin)
        subs_res = self.client.get("/api/admin/subscriptions/")
        self.assertEqual(subs_res.status_code, status.HTTP_200_OK)
        row = next(r for r in subs_res.data["results"] if r["tenant_id"] == self.tenant.id)
        self.assertEqual(row["plan_slug"], "pro")
        self.assertEqual(row["updated_source"], "user")
        self.assertEqual(row["subscribed_price"], 1999.0)

        # Super Admin manually switches studio to Basic -> updated_source == "admin"
        patch_res = self.client.patch(
            f"/api/admin/subscriptions/{self.tenant.id}/",
            {
                "plan_id": basic.id,
                "billing_cycle": "monthly",
                "admin_note": "Offline UPI approval",
                "record_payment": True,
                "payment_method": "UPI Offline",
            },
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data["plan_slug"], "basic")
        self.assertEqual(patch_res.data["updated_source"], "admin")
        self.assertEqual(patch_res.data["updated_by_name"], "billingadmin")

        # Payments ledger has both Razorpay & Manual records
        pay_res = self.client.get("/api/admin/payments/")
        self.assertEqual(pay_res.status_code, status.HTTP_200_OK)
        self.assertEqual(PaymentTransaction.objects.filter(tenant=self.tenant).count(), 2)
        self.assertEqual(pay_res.data["kpis"]["paid_count"], 2)


