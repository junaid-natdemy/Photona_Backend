import gc
import queue
import sys
import threading
import logging
from typing import Optional
from django.db import connection

from .detector import extract_faces_from_image
from .clustering import run_clustering_for_event
from events.models import EventPhoto, Event
from people.models import FaceEmbedding

logger = logging.getLogger(__name__)

_photo_queue = queue.Queue()
_worker_thread = None
_worker_lock = threading.Lock()
_queued_photo_ids = set()
_queued_lock = threading.Lock()


def process_photo_embeddings(photo_id: int) -> int:
    """
    Process a single photo synchronously:
    Extract faces, save FaceEmbedding records, and mark photo completed.
    Returns number of faces detected.
    """
    try:
        photo = EventPhoto.objects.select_related("event").get(id=photo_id)
    except EventPhoto.DoesNotExist:
        logger.error("EventPhoto %s not found for AI processing.", photo_id)
        return 0

    photo.processing_status = "processing"
    photo.save(update_fields=["processing_status"])

    try:
        # Prefer 600px thumbnail (saves ~95% RAM & S3 I/O, matching Photona-Trail)
        source_field = photo.thumbnail if photo.thumbnail else photo.image
        faces = extract_faces_from_image(source_field)
        if not faces and photo.thumbnail and photo.image:
            faces = extract_faces_from_image(photo.image)

        embeddings_to_create = []
        for face in faces:
            embeddings_to_create.append(
                FaceEmbedding(
                    photo=photo,
                    embedding_data=face["embedding"],
                    bbox=face["bbox"],
                    detection_score=face["det_score"],
                )
            )

        if embeddings_to_create:
            FaceEmbedding.objects.bulk_create(embeddings_to_create)

        photo.face_count = len(faces)
        photo.processing_status = "completed"
        photo.save(update_fields=["face_count", "processing_status"])

        logger.info("Processed photo %s: %d faces detected.", photo_id, len(faces))
        return len(faces)

    except Exception as e:
        logger.exception("AI face extraction failed for photo %s: %s", photo_id, e)
        photo.processing_status = "failed"
        photo.save(update_fields=["processing_status"])
        return 0
    finally:
        gc.collect()


def _worker_loop():
    """Background worker loop processing photos in queue."""
    logger.info("Photona AI background worker thread started.")
    while True:
        try:
            item = _photo_queue.get()
            if item is None:
                break

            connection.close()
            action, payload = item
            if action == "process_photo":
                photo_id, auto_cluster = payload
                process_photo_embeddings(photo_id)
                if auto_cluster:
                    try:
                        photo = EventPhoto.objects.get(id=photo_id)
                        remaining = EventPhoto.objects.filter(
                            event_id=photo.event_id,
                            processing_status__in=["pending", "processing"],
                        ).exists()
                        if not remaining:
                            run_clustering_for_event(photo.event_id)
                    except Exception as e:
                        logger.error("Auto-clustering error: %s", e)

            elif action == "recluster_event":
                event_id = payload
                run_clustering_for_event(event_id)

        except Exception as e:
            logger.error("Error in AI worker loop: %s", e)
        finally:
            try:
                if "item" in locals() and item and item[0] == "process_photo":
                    with _queued_lock:
                        _queued_photo_ids.discard(item[1][0])
            except Exception:
                pass
            connection.close()
            _photo_queue.task_done()


def start_ai_worker():
    """Ensure background AI worker thread is running."""
    global _worker_thread
    with _worker_lock:
        if _worker_thread is None or not _worker_thread.is_alive():
            _worker_thread = threading.Thread(
                target=_worker_loop,
                daemon=True,
                name="Photona_AI_BackgroundWorker",
            )
            _worker_thread.start()


def is_photo_queued(photo_id: int) -> bool:
    with _queued_lock:
        return photo_id in _queued_photo_ids


def queue_photo_for_processing(photo_id: int, auto_cluster: bool = True):
    """Enqueue a photo for asynchronous face detection."""
    if "test" in sys.argv:
        # In unit tests, don't spawn async workers on in-memory SQLite to avoid table locks
        return
    from django.conf import settings
    if getattr(settings, "USE_CELERY", False):
        event_id = EventPhoto.objects.filter(id=photo_id).values_list("event_id", flat=True).first()
        if event_id:
            from django.core.cache import cache
            lock_key = f"ai_indexing_active_{event_id}"
            if cache.add(lock_key, True, timeout=180):
                try:
                    from events.tasks import process_event_fair_chunk_task
                    process_event_fair_chunk_task.delay(event_id)
                except Exception as exc:
                    cache.delete(lock_key)
                    logger.warning("Celery AI dispatch failed, falling back to thread: %s", exc)
                else:
                    return
            else:
                return
    with _queued_lock:
        if photo_id in _queued_photo_ids:
            return
        _queued_photo_ids.add(photo_id)
    start_ai_worker()
    _photo_queue.put(("process_photo", (photo_id, auto_cluster)))


def queue_event_reclustering(event_id: int):
    """Enqueue an event for asynchronous face reclustering."""
    if "test" in sys.argv:
        return
    from django.conf import settings
    if getattr(settings, "USE_CELERY", False):
        try:
            from events.tasks import run_event_clustering_task
            run_event_clustering_task.delay(event_id)
            return
        except Exception as exc:
            logger.warning("Celery clustering dispatch failed, falling back to thread: %s", exc)
    start_ai_worker()
    _photo_queue.put(("recluster_event", event_id))

