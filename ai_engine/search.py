import logging
from typing import List, Dict, Any, Optional
import numpy as np
import faiss

from .config import SIMILARITY_THRESHOLD, EMBEDDING_DIMENSION
from .detector import extract_faces_from_image

logger = logging.getLogger(__name__)


def search_event_photos_by_selfie(
    selfie_input: Any,
    event_id: int,
    similarity_threshold: float = SIMILARITY_THRESHOLD,
    max_results: int = 100,
) -> List[Dict[str, Any]]:
    """
    Search event photos matching a guest's query selfie using FAISS cosine similarity.

    Args:
        selfie_input: Uploaded selfie file, path, or raw bytes.
        event_id: The ID of the event to search within.
        similarity_threshold: Minimum cosine similarity score (default 0.45).
        max_results: Max number of unique matching photos to return.

    Returns:
        List of dicts: [
            {
                "photo_id": int,
                "similarity_score": float (0.0 to 1.0),
                "photo": EventPhoto instance
            },
            ...
        ] sorted by similarity_score descending.
    """
    # 1. Extract face from selfie
    selfie_faces = extract_faces_from_image(selfie_input)

    if len(selfie_faces) == 0:
        raise ValueError("No face detected in the uploaded selfie. Please upload a clear front-facing photo.")
    if len(selfie_faces) > 1:
        raise ValueError("Multiple faces detected in selfie. Please upload a photo with only yourself.")

    query_embedding = np.array(selfie_faces[0]["embedding"], dtype=np.float32).reshape(1, -1)
    faiss.normalize_L2(query_embedding)

    # 2. Query event face embeddings from database
    from people.models import FaceEmbedding

    face_records = list(
        FaceEmbedding.objects.filter(photo__event_id=event_id).select_related("photo")
    )
    if not face_records:
        return []

    # 3. Build FAISS index for event
    embeddings_matrix = np.array(
        [r.get_numpy_embedding() for r in face_records],
        dtype=np.float32,
    )
    faiss.normalize_L2(embeddings_matrix)

    dimension = embeddings_matrix.shape[1]
    index = faiss.IndexFlatIP(dimension)
    index.add(embeddings_matrix)

    # 4. Search entire index
    distances, indices = index.search(query_embedding, index.ntotal)

    # 5. Collect and deduplicate photo matches (highest score per photo wins)
    best_photo_scores: Dict[int, Dict[str, Any]] = {}

    for dist, row_idx in zip(distances[0], indices[0]):
        if row_idx == -1:
            continue
        score = float(dist)
        if score < similarity_threshold:
            continue

        record = face_records[row_idx]
        photo_id = record.photo_id

        if photo_id not in best_photo_scores or score > best_photo_scores[photo_id]["similarity_score"]:
            best_photo_scores[photo_id] = {
                "photo_id": photo_id,
                "similarity_score": round(score, 4),
                "photo": record.photo,
            }

    # 6. Sort by similarity score descending
    sorted_matches = sorted(
        best_photo_scores.values(),
        key=lambda item: item["similarity_score"],
        reverse=True,
    )

    return sorted_matches[:max_results]

