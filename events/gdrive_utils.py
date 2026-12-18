import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import requests
from django.conf import settings
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import connection
from PIL import Image

from .image_utils import compress_image_bytes
from .models import Event, EventPhoto

logger = logging.getLogger(__name__)

VALID_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
_ALLOWED_MIME_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "image/bmp",
}
_JOB_CACHE_TIMEOUT = 86400
_job_lock = threading.Lock()
_thread_local = threading.local()


def _job_cache_key(event_id: int) -> str:
    return f"gdrive_import_job_{event_id}"


def get_import_job(event_id: int) -> dict:
    return cache.get(_job_cache_key(event_id)) or {"active": False}


def reset_import_job(event_id: int) -> dict:
    job = {
        "active": True,
        "current": 0,
        "total": 0,
        "percent": 2,
        "message": "Connecting to Google Drive...",
        "cancelled": False,
        "error": None,
    }
    cache.set(_job_cache_key(event_id), job, _JOB_CACHE_TIMEOUT)
    return job


def update_import_job(event_id: int, updates: dict) -> dict:
    with _job_lock:
        job = get_import_job(event_id).copy()
        job.update(updates)
        cache.set(_job_cache_key(event_id), job, _JOB_CACHE_TIMEOUT)
        return job


def cancel_import_job(event_id: int) -> bool:
    job = get_import_job(event_id)
    if not job or not job.get("active"):
        return False
    update_import_job(
        event_id,
        {
            "cancelled": True,
            "active": False,
            "message": "Import cancelled by user.",
        },
    )
    return True


def extract_gdrive_id(url: str):
    if not url:
        return None
    match = re.search(r"(?:id=|(?:/d/|/folders/|e/))([a-zA-Z0-9-_]{20,})", url)
    return match.group(1) if match else None


def _is_allowed_gdrive_file(filename: str, mime_type: str = "") -> bool:
    ext = os.path.splitext(filename or "")[1].lower()
    mime = (mime_type or "").lower().split(";")[0].strip()
    if ext:
        return ext in VALID_IMAGE_EXTENSIONS or ext == ".zip"
    return mime in _ALLOWED_MIME_TYPES or mime == "application/zip"


def _is_valid_downloaded_payload(file_path: str) -> bool:
    if not os.path.exists(file_path) or os.path.getsize(file_path) <= 100:
        return False
    if zipfile.is_zipfile(file_path):
        return True
    try:
        with Image.open(file_path) as probe_img:
            probe_img.verify()
        return True
    except Exception:
        return False


def _get_session() -> requests.Session:
    if not hasattr(_thread_local, "session"):
        s = requests.Session()
        s.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                )
            }
        )
        _thread_local.session = s
    return _thread_local.session


def _save_stream(response, output_path: str):
    with open(output_path, "wb") as f:
        for chunk in response.iter_content(65536):
            if chunk:
                f.write(chunk)


def download_gdrive_file(file_id: str, output_path: str, api_key: str = None) -> bool:
    session = _get_session()

    # 1. Google Global CDN (<0.5s for public images)
    for cdn_url in [
        f"https://lh3.googleusercontent.com/d/{file_id}=s0",
        f"https://lh3.googleusercontent.com/d/{file_id}",
    ]:
        try:
            with session.get(cdn_url, stream=True, timeout=15) as r:
                content_type = r.headers.get("Content-Type", "").lower()
                if r.status_code == 200 and "image" in content_type:
                    _save_stream(r, output_path)
                    if _is_valid_downloaded_payload(output_path):
                        return True
        except Exception as e:
            logger.debug("GDrive CDN error for %s: %s", file_id, e)

    # 2. Official Drive API v3 media endpoint
    if api_key:
        api_dl_url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&key={api_key}"
        for attempt in range(2):
            try:
                with session.get(api_dl_url, stream=True, timeout=25) as r:
                    content_type = r.headers.get("Content-Type", "").lower()
                    if (
                        r.status_code == 200
                        and "text/html" not in content_type
                        and "application/json" not in content_type
                    ):
                        _save_stream(r, output_path)
                        if _is_valid_downloaded_payload(output_path):
                            return True
                    elif r.status_code in (429, 500, 502, 503, 504) and attempt < 1:
                        time.sleep(0.5)
                        continue
                    break
            except Exception:
                if attempt < 1:
                    time.sleep(0.5)

    # 3. Direct gdown fallback
    try:
        import gdown

        gdown.download(id=file_id, output=output_path, quiet=True)
        if _is_valid_downloaded_payload(output_path):
            return True
    except Exception as e:
        logger.debug("GDrive gdown fallback failed for %s: %s", file_id, e)

    return False


def _save_image_to_event(file_path: str, filename: str, event: Event) -> EventPhoto:
    with open(file_path, "rb") as f:
        raw_bytes = f.read()

    if event.compression_percentage and event.compression_percentage < 100:
        raw_bytes = compress_image_bytes(raw_bytes, filename, event.compression_percentage)

    photo = EventPhoto(
        event=event,
        image=ContentFile(raw_bytes, name=filename),
        file_name=filename,
        processing_status="processing",
        preset_name=event.default_preset or "original",
        preset_settings=event.default_preset_settings or {},
    )
    photo.save()
    return photo


def run_gdrive_import(event_id: int, url: str):
    """
    Ported from Photona-Trail/gallery/utils.py::download_and_index_gdrive_link.
    Downloads public Google Drive folder/file/ZIP, applies event compression,
    creates EventPhoto + thumbnails, and queues AI face detection.
    """
    from ai_engine.worker import queue_photo_for_processing

    temp_dir = tempfile.mkdtemp(prefix=f"photona_gdrive_{event_id}_")
    api_key = getattr(settings, "GDRIVE_API_KEY", None) or os.environ.get("GDRIVE_API_KEY")

    try:
        event = Event.objects.get(id=event_id)
        extracted_id = extract_gdrive_id(url)
        if not extracted_id:
            raise ValueError("Could not extract a valid Google Drive file or folder ID from URL.")

        is_folder = (
            "/folders/" in url
            or "/drive/folders/" in url
            or ("id=" in url and "folder" in url.lower())
        )
        single_file_meta = None

        if not is_folder and api_key:
            try:
                meta_url = (
                    f"https://www.googleapis.com/drive/v3/files/{extracted_id}"
                    f"?fields=id,name,mimeType&key={api_key}"
                )
                meta_res = requests.get(meta_url, timeout=15).json()
                if meta_res.get("mimeType") == "application/vnd.google-apps.folder":
                    is_folder = True
                elif "mimeType" in meta_res:
                    single_file_meta = meta_res
            except Exception as meta_err:
                logger.warning("GDrive metadata probe warning: %s", meta_err)

        items_to_process = []

        if is_folder:
            folder_id = extracted_id
            if api_key:
                try:
                    folder_queue = deque([folder_id])
                    visited_folders = set()
                    while folder_queue and len(visited_folders) < 100:
                        curr_folder = folder_queue.popleft()
                        if curr_folder in visited_folders:
                            continue
                        visited_folders.add(curr_folder)
                        page_token = ""
                        while True:
                            api_url = (
                                f"https://www.googleapis.com/drive/v3/files"
                                f"?q='{curr_folder}'+in+parents+and+trashed=false"
                                f"&key={api_key}&pageToken={page_token}&pageSize=1000"
                                f"&fields=nextPageToken,files(id,name,mimeType)"
                            )
                            res = requests.get(api_url, timeout=25).json()
                            for f in res.get("files", []):
                                fname = f.get("name", "")
                                mime = f.get("mimeType", "").lower()
                                if mime == "application/vnd.google-apps.folder":
                                    if f["id"] not in visited_folders:
                                        folder_queue.append(f["id"])
                                elif _is_allowed_gdrive_file(fname, mime):
                                    items_to_process.append(
                                        {"id": f["id"], "name": fname or f"{f['id']}.jpg"}
                                    )
                            if "error" in res or not res.get("nextPageToken"):
                                break
                            page_token = res.get("nextPageToken")
                except Exception as api_err:
                    logger.warning("GDrive API listing failed: %s", api_err)

            if not items_to_process:
                folder_url = f"https://drive.google.com/drive/folders/{folder_id}"
                try:
                    import gdown

                    discovered = gdown.download_folder(
                        url=folder_url,
                        output=temp_dir,
                        skip_download=True,
                        quiet=True,
                        use_cookies=False,
                    )
                    if discovered:
                        for d_file in discovered:
                            if hasattr(d_file, "id") and d_file.id:
                                d_path = getattr(d_file, "path", "") or ""
                                d_name = os.path.basename(d_path)
                                if d_name and _is_allowed_gdrive_file(d_name):
                                    items_to_process.append({"id": d_file.id, "name": d_name})
                except Exception as gd_err:
                    logger.warning("GDrive gdown discovery failed: %s", gd_err)
        else:
            if single_file_meta:
                sname = single_file_meta.get("name", f"{extracted_id}.jpg")
                smime = single_file_meta.get("mimeType", "")
                if not _is_allowed_gdrive_file(sname, smime):
                    raise ValueError(
                        f"Unsupported file '{sname}'. Only JPG, PNG, WEBP, BMP, or ZIP files are supported."
                    )
                items_to_process.append({"id": extracted_id, "name": sname})
            else:
                items_to_process.append({"id": extracted_id, "name": f"{extracted_id}.jpg"})

        imported_count = 0

        if items_to_process:
            total_files = len(items_to_process)
            update_import_job(
                event_id,
                {
                    "total": total_files,
                    "current": 0,
                    "percent": 5,
                    "message": f"Found {total_files} photo(s). Importing...",
                },
            )

            processed_counter = [0]
            imported_counter = [0]
            lock = threading.Lock()

            def _record():
                pct = 5 + int((processed_counter[0] / total_files) * 94) if total_files > 0 else 5
                update_import_job(
                    event_id,
                    {
                        "current": imported_counter[0],
                        "percent": min(99, max(5, pct)),
                        "message": f"Imported {imported_counter[0]} of {total_files} photos",
                    },
                )

            def _process_item(item):
                tmp_path = None
                try:
                    if get_import_job(event_id).get("cancelled"):
                        return
                    fid = item["id"]
                    fname = item.get("name") or f"{fid}.jpg"
                    tmp_path = os.path.join(temp_dir, f"{fid}_{uuid.uuid4().hex[:4]}.tmp")

                    if not download_gdrive_file(fid, tmp_path, api_key=api_key):
                        with lock:
                            processed_counter[0] += 1
                            _record()
                        return

                    if zipfile.is_zipfile(tmp_path):
                        with zipfile.ZipFile(tmp_path, "r") as zf:
                            for info in zf.infolist():
                                if get_import_job(event_id).get("cancelled"):
                                    break
                                if info.is_dir():
                                    continue
                                zname = os.path.basename(info.filename)
                                if not zname or zname.startswith(".") or "__MACOSX" in info.filename:
                                    continue
                                zext = os.path.splitext(zname)[1].lower()
                                if zext not in VALID_IMAGE_EXTENSIONS:
                                    continue
                                ztmp = os.path.join(temp_dir, f"z_{uuid.uuid4().hex[:6]}{zext}")
                                try:
                                    with zf.open(info, "r") as src, open(ztmp, "wb") as dst:
                                        shutil.copyfileobj(src, dst, length=65536)
                                    photo = _save_image_to_event(ztmp, zname, event)
                                    queue_photo_for_processing(photo.id, auto_cluster=True)
                                    with lock:
                                        imported_counter[0] += 1
                                        _record()
                                finally:
                                    if os.path.exists(ztmp):
                                        os.remove(ztmp)
                        with lock:
                            processed_counter[0] += 1
                            _record()
                    else:
                        photo = _save_image_to_event(tmp_path, fname, event)
                        queue_photo_for_processing(photo.id, auto_cluster=True)
                        with lock:
                            imported_counter[0] += 1
                            processed_counter[0] += 1
                            _record()
                except Exception as item_err:
                    logger.warning("Skipping Drive item %s: %s", item.get("name"), item_err)
                    with lock:
                        processed_counter[0] += 1
                        _record()
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)
                        except Exception:
                            pass
                    connection.close()

            needs_comp = bool(event.compression_percentage and event.compression_percentage < 100)
            max_workers = 4 if needs_comp else 6
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                list(executor.map(_process_item, items_to_process))

            imported_count = imported_counter[0]
        else:
            # Fallback full folder download via gdown
            import gdown

            folder_url = f"https://drive.google.com/drive/folders/{extracted_id}" if is_folder else url
            update_import_job(event_id, {"message": "Downloading files from Google Drive..."})
            if is_folder:
                gdown.download_folder(url=folder_url, output=temp_dir, quiet=True, use_cookies=False)
            else:
                gdown.download(url=url, output=os.path.join(temp_dir, "download.jpg"), quiet=True)

            candidates = []
            for root, _, files in os.walk(temp_dir):
                for fname in sorted(files):
                    if fname.startswith("."):
                        continue
                    fpath = os.path.join(root, fname)
                    if os.path.splitext(fname)[1].lower() in VALID_IMAGE_EXTENSIONS:
                        candidates.append((fpath, fname))

            if not candidates:
                raise ValueError(
                    "No photos found. Please verify the Google Drive link is shared as 'Anyone with the link can view'."
                )

            update_import_job(
                event_id,
                {"total": len(candidates), "message": f"Importing {len(candidates)} photo(s)..."},
            )
            for idx, (fpath, fname) in enumerate(candidates, 1):
                if get_import_job(event_id).get("cancelled"):
                    break
                photo = _save_image_to_event(fpath, fname, event)
                queue_photo_for_processing(photo.id, auto_cluster=True)
                imported_count += 1
                update_import_job(
                    event_id,
                    {
                        "current": imported_count,
                        "percent": min(99, 5 + int((idx / len(candidates)) * 94)),
                        "message": f"Imported {imported_count} of {len(candidates)} photos",
                    },
                )

        if imported_count > 0:
            event.ai_status = "processing"
            event.save(update_fields=["ai_status"])

        if not get_import_job(event_id).get("cancelled"):
            update_import_job(
                event_id,
                {
                    "active": False,
                    "percent": 100 if imported_count > 0 else 0,
                    "message": (
                        f"Imported {imported_count} photo(s) from Google Drive!"
                        if imported_count > 0
                        else "No photos could be downloaded. Check link sharing permissions."
                    ),
                },
            )
    except Exception as e:
        logger.exception("Google Drive import error for event %s: %s", event_id, e)
        update_import_job(
            event_id,
            {
                "active": False,
                "percent": 0,
                "error": str(e),
                "message": f"Import error: {e}",
            },
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
        connection.close()
