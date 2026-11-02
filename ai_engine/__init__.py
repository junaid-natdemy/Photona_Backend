"""
Photona AI Engine
Core package for InsightFace face detection, FAISS similarity search,
and greedy centroid face clustering.
"""

from .config import (
    MODEL_NAME,
    DETECTION_SIZE,
    SIMILARITY_THRESHOLD,
    CLUSTERING_THRESHOLD,
    MAX_IMAGE_DIMENSION,
)
from .detector import get_face_analysis_app, extract_faces_from_image
from .search import search_event_photos_by_selfie
from .clustering import run_clustering_for_event
from .worker import (
    process_photo_embeddings,
    queue_photo_for_processing,
    queue_event_reclustering,
)

__all__ = [
    "MODEL_NAME",
    "DETECTION_SIZE",
    "SIMILARITY_THRESHOLD",
    "CLUSTERING_THRESHOLD",
    "MAX_IMAGE_DIMENSION",
    "get_face_analysis_app",
    "extract_faces_from_image",
    "search_event_photos_by_selfie",
    "run_clustering_for_event",
    "process_photo_embeddings",
    "queue_photo_for_processing",
    "queue_event_reclustering",
]
