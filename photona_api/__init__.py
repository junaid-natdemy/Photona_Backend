try:
    from .celery import app as celery_app
except ImportError:  # Allow management commands even if celery isn't installed in a minimal env
    celery_app = None

__all__ = ("celery_app",)
