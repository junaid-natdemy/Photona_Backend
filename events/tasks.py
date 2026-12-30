import logging
from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=5)
def process_event_fair_chunk_task(self, event_id: int, chunk_size: int = 30):
    """
    Fair Round-Robin AI Indexing Task (matches Photona-Trail).
    Processes up to `chunk_size` pending/processing photos for one event,
    then re-enqueues itself at the back of the `ai` queue if more remain,
    preventing large events from starving smaller studios.
    """
    from ai_engine.clustering import run_clustering_for_event
    from ai_engine.worker import process_photo_embeddings
    from events.models import Event, EventPhoto

    lock_key = f"ai_indexing_active_{event_id}"
    event = Event.objects.filter(id=event_id).first()
    if not event:
        cache.delete(lock_key)
        return {"processed": 0, "remaining": False}

    pending_ids = list(
        EventPhoto.objects.filter(
            event_id=event_id,
            processing_status__in=["pending", "processing"],
        )
        .order_by("id")
        .values_list("id", flat=True)[:chunk_size]
    )

    if not pending_ids:
        cache.delete(lock_key)
        run_clustering_for_event(event_id)
        return {"processed": 0, "remaining": False}

    for photo_id in pending_ids:
        process_photo_embeddings(photo_id)

    has_more = EventPhoto.objects.filter(
        event_id=event_id,
        processing_status__in=["pending", "processing"],
    ).exists()

    if has_more:
        cache.set(lock_key, True, timeout=180)
        process_event_fair_chunk_task.apply_async(args=[event_id, chunk_size], countdown=0)
    else:
        cache.delete(lock_key)
        run_clustering_for_event(event_id)

    return {"processed": len(pending_ids), "remaining": has_more}


@shared_task
def run_event_clustering_task(event_id: int):
    from ai_engine.clustering import run_clustering_for_event

    return run_clustering_for_event(event_id)


@shared_task
def run_gdrive_import_task(event_id: int, url: str):
    from events.gdrive_utils import run_gdrive_import

    return run_gdrive_import(event_id, url)


@shared_task
def delete_storage_keys_task(keys: list[str]):
    from events.storage_cleanup import _delete_keys_sync

    _delete_keys_sync(keys)
    return len(keys or [])


@shared_task
def send_whatsapp_template_task(phone: str, name: str, link_url: str):
    from guests.whatsapp import send_whatsapp_template_message

    ok, info = send_whatsapp_template_message(phone, name, link_url)
    return {"ok": ok, "info": info}
