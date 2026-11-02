import os
import threading
import logging
import cv2
import numpy as np
from typing import List, Dict, Any, Optional

from .config import (
    MODEL_NAME,
    DETECTION_SIZE,
    ALLOWED_MODULES,
    MAX_IMAGE_DIMENSION,
)

logger = logging.getLogger(__name__)

_app_lock = threading.Lock()
_face_app = None


def get_face_analysis_app():
    """
    Lazy-loaded thread-safe singleton for the InsightFace FaceAnalysis model.
    Loads RetinaFace detector and ArcFace recognizer without heavy 3D/genderage modules.
    """
    global _face_app
    if _face_app is None:
        with _app_lock:
            if _face_app is None:
                try:
                    from insightface.app import FaceAnalysis

                    logger.info("Initializing InsightFace FaceAnalysis (%s)...", MODEL_NAME)
                    app = FaceAnalysis(
                        name=MODEL_NAME,
                        allowed_modules=ALLOWED_MODULES,
                    )
                    # ctx_id=0 uses GPU if available; falls back automatically to CPU
                    app.prepare(ctx_id=0, det_size=DETECTION_SIZE)
                    _face_app = app
                    logger.info("InsightFace FaceAnalysis initialized successfully.")
                except Exception as e:
                    logger.error("Failed to initialize InsightFace model: %s", e)
                    raise
    return _face_app


def load_image_to_rgb(img_input: Any) -> Optional[np.ndarray]:
    """
    Safely load an image from a file path, raw bytes, or file-like object
    into an RGB numpy uint8 array.
    """
    img = None
    try:
        if isinstance(img_input, np.ndarray):
            img = img_input
        elif isinstance(img_input, (str, bytes)) and os.path.exists(str(img_input)):
            img = cv2.imread(str(img_input))
        elif isinstance(img_input, (bytes, bytearray)):
            arr = np.asarray(bytearray(img_input), dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        elif hasattr(img_input, "read"):
            # File-like object (e.g. Django UploadedFile or FieldFile)
            pos = img_input.tell() if hasattr(img_input, "tell") else 0
            raw_bytes = img_input.read()
            if hasattr(img_input, "seek"):
                img_input.seek(pos)
            arr = np.asarray(bytearray(raw_bytes), dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception as e:
        logger.error("Error reading image for face detection: %s", e)
        return None

    if img is None:
        return None

    # Handle channel layouts safely
    if len(img.shape) == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    elif img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2RGB)
    elif img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    return img


def extract_faces_from_image(img_input: Any) -> List[Dict[str, Any]]:
    """
    Detect all faces in an image and extract 512-d normalized face embeddings.

    Returns:
        List of dicts: [
            {
                "bbox": [x1, y1, x2, y2], # Scaled back to original image coordinates
                "embedding": list[float], # 512-d ArcFace vector
                "det_score": float
            },
            ...
        ]
    """
    img = load_image_to_rgb(img_input)
    if img is None:
        return []

    orig_h, orig_w = img.shape[:2]
    scale = 1.0

    # Downscale high-resolution images to MAX_IMAGE_DIMENSION for faster detection
    if max(orig_h, orig_w) > MAX_IMAGE_DIMENSION:
        scale = MAX_IMAGE_DIMENSION / float(max(orig_h, orig_w))
        target_w = max(1, int(orig_w * scale))
        target_h = max(1, int(orig_h * scale))
        process_img = cv2.resize(img, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
    else:
        process_img = img

    app = get_face_analysis_app()
    faces = app.get(process_img)

    results = []
    for face in faces:
        raw_box = face.bbox
        # Rescale bounding box to original photo dimensions
        box = [
            max(0, int(raw_box[0] / scale)),
            max(0, int(raw_box[1] / scale)),
            min(orig_w, int(raw_box[2] / scale)),
            min(orig_h, int(raw_box[3] / scale)),
        ]

        embedding = face.embedding.astype(float).tolist()
        det_score = float(getattr(face, "det_score", 1.0))

        results.append({
            "bbox": box,
            "embedding": embedding,
            "det_score": det_score,
        })

    return results

