# Photona_API

Official REST API backend for the **Photona Luxe Studio & Event Gallery** platform.

Built with **Django**, **Django REST Framework (DRF)**, **SimpleJWT**, and **drf-spectacular**.

---

## Features Implemented So Far

### 1. Authentication & Accounts API (`/api/accounts/`)
- `POST /api/accounts/register/` - Register new studio tenant and tenant-admin user atomically, returns JWT tokens.
- `POST /api/accounts/login/` - Authenticate studio user credentials and receive JWT tokens.
- `GET /api/accounts/profile/` - Fetch authenticated user profile & tenant studio details.
- `POST /api/accounts/logout/` - Invalidate session & blacklist refresh token.
- `POST /api/accounts/token/refresh/` - Refresh JWT access token.
- `GET /api/accounts/dashboard/stats/` - Aggregate metrics (events, storage, photos) for tenant dashboard.

### 2. Interactive API Documentation
- **Swagger UI**: `/api/docs/`
- **Redoc**: `/api/redoc/`
- **OpenAPI Schema**: `/api/schema/`

---

## Getting Started

### Prerequisites
- Python 3.10+
- Access to the core Photona domain models (configured via `PHOTONA_ROOT` in `settings.py`)

### Setup & Installation
```bash
# Clone the repository
git clone https://github.com/ak-natdemy/Photona_API.git
cd Photona_API

# Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Run migrations & tests
python manage.py migrate
python manage.py test photona_api

# Start development server
python manage.py runserver 8000
```

