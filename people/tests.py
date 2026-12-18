import io
from PIL import Image
from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from authentication.models import User, Tenant
from events.models import Event, EventPhoto
from people.models import EventPerson


def create_test_image(filename="face.jpg", size=(100, 100), color=(120, 180, 240)):
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="JPEG")
    return SimpleUploadedFile(filename, buf.getvalue(), content_type="image/jpeg")


class PeopleAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tenant = Tenant.objects.create(name="People Studio", email="people@studio.com")
        self.user = User.objects.create_user(
            username="peopleowner",
            email="people@studio.com",
            password="StrongPassword123!",
            role="tenant_admin",
            tenant=self.tenant,
        )

        # Login and obtain JWT
        login_res = self.client.post(
            "/api/auth/login/",
            {"username": "peopleowner", "password": "StrongPassword123!", "skip_otp": True},
            format="json",
        )
        self.access_token = login_res.data["tokens"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access_token}")

        self.event = Event.objects.create(tenant=self.tenant, name="Grand Wedding")
        self.photo1 = EventPhoto.objects.create(
            event=self.event,
            image=create_test_image("p1.jpg"),
            file_hash="hash_p1",
            file_name="p1.jpg",
        )
        self.photo2 = EventPhoto.objects.create(
            event=self.event,
            image=create_test_image("p2.jpg"),
            file_hash="hash_p2",
            file_name="p2.jpg",
        )

        self.person = EventPerson.objects.create(
            event=self.event,
            name="Person 1",
            face_count=8,
        )
        self.person.photos.add(self.photo1, self.photo2)

    def test_list_event_people(self):
        res = self.client.get(f"/api/events/{self.event.id}/people/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.data), 1)
        self.assertEqual(res.data[0]["name"], "Person 1")
        self.assertEqual(res.data[0]["photo_count"], 2)
        self.assertEqual(res.data[0]["face_count"], 8)

    def test_get_person_photos(self):
        res = self.client.get(f"/api/events/{self.event.id}/people/{self.person.id}/photos/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("person", res.data)
        self.assertIn("photos", res.data)
        self.assertEqual(len(res.data["photos"]), 2)
        self.assertEqual(res.data["person"]["name"], "Person 1")

    def test_rename_person(self):
        rename_payload = {"name": "Groom (David)"}
        res = self.client.post(
            f"/api/events/{self.event.id}/people/{self.person.id}/rename/",
            rename_payload,
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["person"]["name"], "Groom (David)")
        self.assertTrue(res.data["person"]["is_named"])

        # Check in DB
        self.person.refresh_from_db()
        self.assertEqual(self.person.name, "Groom (David)")
        self.assertTrue(self.person.is_named)

    def test_rename_person_empty_name_fails(self):
        bad_payload = {"name": "   "}
        res = self.client.post(
            f"/api/events/{self.event.id}/people/{self.person.id}/rename/",
            bad_payload,
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("name", res.data)

    def test_download_person_photos_zip(self):
        res = self.client.get(f"/api/events/{self.event.id}/people/{self.person.id}/download/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res["Content-Type"], "application/zip")
        self.assertIn("attachment", res["Content-Disposition"])

    def test_recluster_people_api(self):
        res = self.client.post(f"/api/events/{self.event.id}/people/recluster/", format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["event_id"], self.event.id)
        self.assertIn("queued successfully", res.data["message"])

        # Check AI status updated
        self.event.refresh_from_db()
        self.assertEqual(self.event.ai_status, "processing")

    def test_face_embedding_model_and_clustering(self):
        import numpy as np
        from people.models import FaceEmbedding
        from ai_engine.clustering import run_clustering_for_event

        # Create 2 photos
        p1 = EventPhoto.objects.create(event=self.event, file_name="p1.jpg")
        p2 = EventPhoto.objects.create(event=self.event, file_name="p2.jpg")

        vec1 = np.random.randn(512).astype(np.float32)
        vec1 /= np.linalg.norm(vec1)

        fe = FaceEmbedding.objects.create(
            photo=p1,
            embedding_data=vec1.tolist(),
            bbox=[10, 10, 50, 50],
            detection_score=0.98,
        )
        self.assertEqual(fe.get_numpy_embedding().shape, (512,))
        self.assertIn("FaceEmbedding", str(fe))

        # Clustering test
        clusters_count = run_clustering_for_event(self.event.id)
        self.assertGreaterEqual(clusters_count, 1)

        self.event.refresh_from_db()
        self.assertEqual(self.event.ai_status, "ready")

    def test_named_person_preserved_on_recluster(self):
        import numpy as np
        from people.models import FaceEmbedding
        from ai_engine.clustering import run_clustering_for_event

        p_new = EventPhoto.objects.create(event=self.event, file_name="new_p.jpg")
        vec = np.ones(512, dtype=np.float32)
        vec /= np.linalg.norm(vec)

        self.person.name = "Bride"
        self.person.is_named = True
        self.person.save()

        FaceEmbedding.objects.create(
            photo=self.photo1,
            person=self.person,
            embedding_data=vec.tolist(),
            bbox=[10, 10, 50, 50],
            detection_score=0.95,
        )
        FaceEmbedding.objects.create(
            photo=p_new,
            embedding_data=vec.tolist(),
            bbox=[15, 15, 55, 55],
            detection_score=0.96,
        )

        run_clustering_for_event(self.event.id)
        self.person.refresh_from_db()
        self.assertEqual(self.person.name, "Bride")
        self.assertTrue(self.person.is_named)
        self.assertEqual(self.person.face_count, 2)
        self.assertTrue(self.person.photos.filter(id=p_new.id).exists())

    def test_merge_people_api(self):
        person2 = EventPerson.objects.create(
            event=self.event,
            name="Person 2",
            face_count=2,
        )
        person2.photos.add(self.photo2)

        res = self.client.post(
            f"/api/events/{self.event.id}/people/merge/",
            {
                "target_person_id": self.person.id,
                "source_person_ids": [person2.id],
                "new_name": "Groom & Friend",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["name"], "Groom & Friend")
        self.assertTrue(res.data["is_named"])
        self.assertEqual(res.data["face_count"], self.person.face_count + 2)
        self.assertFalse(EventPerson.objects.filter(id=person2.id).exists())



