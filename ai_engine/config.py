from pathlib import Path
from django.conf import settings

# =====================================================
# InsightFace Configuration
# =====================================================
MODEL_NAME = "buffalo_l"
DETECTION_SIZE = (640, 640)

# Only load detection (RetinaFace) & recognition (ArcFace ResNet-50)
# Disables 3D landmarks and genderage for 2x faster inference and minimal RAM usage.
ALLOWED_MODULES = ["detection", "recognition"]

# Max dimension to scale large DSLR photos before face detection
MAX_IMAGE_DIMENSION = 800

# =====================================================
# Vector Similarity & Clustering Configuration
# =====================================================
EMBEDDING_DIMENSION = 512

# Cosine similarity cutoff for guest selfie face search
SIMILARITY_THRESHOLD = 0.45

# Cosine similarity cutoff for clustering faces into EventPerson
CLUSTERING_THRESHOLD = 0.48

# Supported image file extensions
VALID_IMAGE_EXTENSIONS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
)

