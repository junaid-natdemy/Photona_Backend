import io
import logging
from typing import List, Dict, Any, Optional
import numpy as np
from PIL import Image
from django.core.files.base import ContentFile
from django.db import transaction

from .config import CLUSTERING_THRESHOLD
from events.models import Event, EventPhoto
from people.models import EventPerson, FaceEmbedding

logger = logging.getLogger(__name__)


def crop_face_avatar(photo: EventPhoto, bbox: Optional[List[int]]) -> Optional[ContentFile]:
    """
    Crop the face bounding box from a photo to use as a crisp avatar for EventPerson.
    Adds 20% margin around face if possible.
    """
    source_field = photo.thumbnail if photo.thumbnail else photo.image
    if not source_field or not bbox or len(bbox) < 4:
        return None

    try:
        source_field.seek(0)
        with Image.open(source_field) as img:
            img_w, img_h = img.size
            x1, y1, x2, y2 = bbox
            fw, fh = x2 - x1, y2 - y1

            # 20% padding
            pad_x = int(fw * 0.20)
            pad_y = int(fh * 0.20)

            crop_x1 = max(0, x1 - pad_x)
            crop_y1 = max(0, y1 - pad_y)
            crop_x2 = min(img_w, x2 + pad_x)
            crop_y2 = min(img_h, y2 + pad_y)

            face_img = img.crop((crop_x1, crop_y1, crop_x2, crop_y2))
            face_img = face_img.resize((240, 240), Image.Resampling.LANCZOS)

            if face_img.mode != "RGB":
                face_img = face_img.convert("RGB")

            buffer = io.BytesIO()
            face_img.save(buffer, format="JPEG", quality=90)
            return ContentFile(buffer.getvalue(), name=f"avatar_{photo.id}.jpg")
    except Exception as e:
        logger.warning("Could not crop face avatar for photo %s: %s", photo.id, e)
        return None


def run_clustering_for_event(event_id: int) -> int:
    """
    Cluster all face embeddings in an event into EventPerson groups using
    greedy centroid-based incremental clustering.

    Updates:
        - Creates/updates EventPerson records for the event
        - Assigns photos ManyToMany to each EventPerson
        - Assigns FaceEmbedding.person foreign keys
        - Updates Event.ai_status to 'ready'

    Returns:
        Number of person clusters created.
    """
    try:
        event = Event.objects.get(id=event_id)
    except Event.DoesNotExist:
        logger.error("Event %s does not exist for clustering.", event_id)
        return 0

    face_records = list(
        FaceEmbedding.objects.filter(photo__event=event).select_related("photo")
    )

    if not face_records:
        event.ai_status = "ready"
        event.save(update_fields=["ai_status"])
        return 0

    clusters: List[Dict[str, Any]] = []

    for record in face_records:
        vec = record.get_numpy_embedding()
        norm = np.linalg.norm(vec)
        if norm == 0:
            continue
        vec = vec / norm

        best_cluster = None
        best_sim = -1.0

        for cluster in clusters:
            sim = float(np.dot(vec, cluster["centroid"]))
            if sim > best_sim:
                best_sim = sim
                best_cluster = cluster

        if best_cluster is not None and best_sim >= CLUSTERING_THRESHOLD:
            best_cluster["faces"].append(record)
            best_cluster["photo_ids"].add(record.photo_id)
            # Re-normalize centroid using mean vector
            all_vecs = np.array([r.get_numpy_embedding() for r in best_cluster["faces"]])
            mean_vec = np.mean(all_vecs, axis=0)
            mean_norm = np.linalg.norm(mean_vec)
            if mean_norm > 0:
                best_cluster["centroid"] = mean_vec / mean_norm
        else:
            clusters.append({
                "centroid": vec,
                "faces": [record],
                "photo_ids": {record.photo_id},
            })

    # Sort clusters by number of unique photos descending
    clusters.sort(key=lambda c: len(c["photo_ids"]), reverse=True)

    with transaction.atomic():
        # Compute centroids for existing custom-named people so names & avatars are preserved
        named_centroids: List[Dict[str, Any]] = []
        for named_person in EventPerson.objects.filter(event=event, is_named=True).prefetch_related("embeddings"):
            vecs = []
            for emb in named_person.embeddings.all():
                v = emb.get_numpy_embedding()
                n = np.linalg.norm(v)
                if n > 0:
                    vecs.append(v / n)
            if vecs:
                mean_v = np.mean(np.array(vecs), axis=0)
                mean_n = np.linalg.norm(mean_v)
                if mean_n > 0:
                    named_centroids.append({
                        "person": named_person,
                        "centroid": mean_v / mean_n,
                        "matched": False,
                    })

        # Clear existing un-named clusters before rebuilding
        EventPerson.objects.filter(event=event, is_named=False).delete()

        used_names = {nc["person"].name for nc in named_centroids}
        created_people = []
        unnamed_idx = 1
        for cluster in clusters:
            faces = cluster["faces"]
            photo_ids = list(cluster["photo_ids"])
            primary_face = max(faces, key=lambda f: f.detection_score)
            primary_photo = primary_face.photo

            # Match against preserved named people first
            matched_named = None
            best_named_sim = -1.0
            for nc in named_centroids:
                if nc["matched"]:
                    continue
                sim = float(np.dot(cluster["centroid"], nc["centroid"]))
                if sim >= CLUSTERING_THRESHOLD and sim > best_named_sim:
                    best_named_sim = sim
                    matched_named = nc

            if matched_named is not None:
                matched_named["matched"] = True
                person = matched_named["person"]
                person.face_count = len(faces)
                person.save(update_fields=["face_count", "updated_at"])
                if not person.avatar:
                    avatar_file = crop_face_avatar(primary_photo, primary_face.bbox)
                    if avatar_file:
                        person.avatar.save(f"person_{person.id}.jpg", avatar_file, save=True)
            else:
                while f"Person {unnamed_idx}" in used_names:
                    unnamed_idx += 1
                next_name = f"Person {unnamed_idx}"
                used_names.add(next_name)
                person = EventPerson.objects.create(
                    event=event,
                    name=next_name,
                    face_count=len(faces),
                )
                unnamed_idx += 1

                avatar_file = crop_face_avatar(primary_photo, primary_face.bbox)
                if avatar_file:
                    person.avatar.save(f"person_{person.id}.jpg", avatar_file, save=True)

            # Associate photos
            photos_to_add = EventPhoto.objects.filter(id__in=photo_ids)
            person.photos.set(photos_to_add)

            # Link face embedding records to this person
            face_ids = [f.id for f in faces]
            FaceEmbedding.objects.filter(id__in=face_ids).update(person=person)

            created_people.append(person)

        event.ai_status = "ready"
        event.save(update_fields=["ai_status"])

    logger.info("Successfully clustered %d people for event %s", len(created_people), event.id)
    return len(created_people)

