# Photona REST API Specification & Integration Guide

> **API Version:** `1.0.0`  
> **Base URL:** `http://localhost:8000/api`  
> **Interactive Swagger UI:** `http://localhost:8000/api/docs/`  
> **Interactive Redoc:** `http://localhost:8000/api/redoc/`  
> **Authentication:** JWT Bearer Token (`Authorization: Bearer <access_token>`)  

---

## 1. Overview & Developer Guidelines

This specification defines the complete REST API contract for the **Photona Luxe Studio & Event Gallery** platform. It is designed specifically for frontend developers (React, Next.js, Vue, mobile apps) to integrate seamlessly.

### 1.1 Authentication & Headers
All protected endpoints require an `Authorization` header containing a valid JSON Web Token (JWT):
```http
Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...
Content-Type: application/json
```
- **Access Token Lifetime:** 24 hours
- **Refresh Token Lifetime:** 7 days
- When an access token expires, the client receives HTTP `401 Unauthorized`. Use `POST /api/auth/token/refresh/` to obtain a fresh access token without prompting the user to log in again.

### 1.2 Standard Response Structure
Successful responses return standard JSON. Single resources return an object, list endpoints return paginated collections:
```json
{
  "count": 42,
  "next": "http://localhost:8000/api/events/?page=2",
  "previous": null,
  "results": [ ... ]
}
```

### 1.3 Standard Error Responses
Validation and client errors return standard HTTP status codes:
- **`400 Bad Request`**: Validation error. Returns an object mapping field names to error arrays:
  ```json
  {
    "email": ["Enter a valid email address."],
    "password": ["This password is too short. It must contain at least 8 characters."]
  }
  ```
- **`401 Unauthorized`**: Missing or expired token:
  ```json
  {
    "detail": "Given token not valid for any token type",
    "code": "token_not_valid"
  }
  ```
- **`403 Forbidden`**: Insufficient permissions or accessing another tenant's resource:
  ```json
  {
    "detail": "You do not have permission to perform this action."
  }
  ```
- **`404 Not Found`**:
  ```json
  {
    "detail": "Not found."
  }
  ```

---

## 2. Authentication App (`/api/auth/`)

### 2.1 Register Studio (`POST /api/auth/register/`)
- **Permissions:** Public (`AllowAny`)
- **Description:** Provisions a new studio tenant and administrator user account atomically, returning active JWT access and refresh tokens.

#### Request Body (`application/json`):
```json
{
  "username": "luxestudio",
  "email": "contact@luxestudio.com",
  "password": "StrongPassword123!",
  "password_confirm": "StrongPassword123!",
  "tenant_name": "Luxe Photography Studio"
}
```

#### Response (`201 Created`):
```json
{
  "message": "Studio registered successfully.",
  "user": {
    "id": 1,
    "username": "luxestudio",
    "email": "contact@luxestudio.com",
    "role": "tenant_admin",
    "tenant": {
      "id": 1,
      "name": "Luxe Photography Studio",
      "email": "contact@luxestudio.com",
      "created_at": "2026-10-29T10:00:00Z"
    }
  },
  "tokens": {
    "access": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
    "refresh": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
  }
}
```

---

### 2.2 Login Studio (`POST /api/auth/login/`)
- **Permissions:** Public (`AllowAny`)
- **Description:** Authenticates studio user credentials and issues fresh JWT access and refresh tokens.

#### Request Body (`application/json`):
```json
{
  "username": "luxestudio",
  "password": "StrongPassword123!"
}
```

#### Response (`200 OK`):
```json
{
  "message": "Login successful.",
  "user": {
    "id": 1,
    "username": "luxestudio",
    "email": "contact@luxestudio.com",
    "role": "tenant_admin",
    "tenant": {
      "id": 1,
      "name": "Luxe Photography Studio",
      "email": "contact@luxestudio.com",
      "created_at": "2026-10-29T10:00:00Z"
    }
  },
  "tokens": {
    "access": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
    "refresh": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
  }
}
```

---

### 2.3 User Profile (`GET /api/auth/profile/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Fetches authenticated studio user profile and associated studio tenant info.

#### Response (`200 OK`):
```json
{
  "id": 1,
  "username": "luxestudio",
  "email": "contact@luxestudio.com",
  "role": "tenant_admin",
  "tenant": {
    "id": 1,
    "name": "Luxe Photography Studio",
    "email": "contact@luxestudio.com",
    "phone": "+1 555-0199",
    "created_at": "2026-10-29T10:00:00Z"
  }
}
```

---

### 2.4 Token Refresh (`POST /api/auth/token/refresh/`)
- **Permissions:** Public (`AllowAny`)
- **Description:** Takes a valid refresh token and issues a new access token.

#### Request Body (`application/json`):
```json
{
  "refresh": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

#### Response (`200 OK`):
```json
{
  "access": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

---

### 2.5 Logout (`POST /api/auth/logout/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Blacklists the provided refresh token and terminates the session.

#### Request Body (`application/json`, optional):
```json
{
  "refresh": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

#### Response (`200 OK`):
```json
{
  "message": "Logged out successfully."
}
```

---

## 3. Dashboard App (`/api/dashboard/`)

### 3.1 Live Studio Stats (`GET /api/dashboard/stats/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Aggregates real-time statistics for the studio tenant.

#### Response (`200 OK`):
```json
{
  "total_events": 8,
  "active_events": 6,
  "total_photos": 1240,
  "processing_photos": 15,
  "completed_photos": 1225,
  "total_storage_bytes": 4194304000,
  "total_storage_mb": 4000.0,
  "tenant": {
    "id": 1,
    "name": "Luxe Photography Studio"
  }
}
```

---

### 3.2 Studio Overview (`GET /api/dashboard/overview/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Provides full studio dashboard payload: aggregate metrics, recent events list (with cover photo & photo counts), and tenant status.

#### Response (`200 OK`):
```json
{
  "stats": {
    "total_events": 8,
    "active_events": 6,
    "total_photos": 1240,
    "total_storage_mb": 4000.0
  },
  "recent_events": [
    {
      "id": 14,
      "name": "Sarah & Michael Royal Wedding",
      "description": "Grand reception at The Beverly Hills Hotel",
      "event_date": "2026-11-15",
      "is_active": true,
      "ai_status": "ready",
      "cover_url": "http://localhost:8000/media/events/thumbnails/cover_14.jpg",
      "photo_count": 482,
      "created_at": "2026-10-25T14:30:00Z"
    }
  ]
}
```

---

### 3.3 Plans & Recharge (`GET /api/dashboard/plans/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Retrieves current subscription tier limits, AI search quotas, resource usages, and billing invoices.

#### Response (`200 OK`):
```json
{
  "current_tier": {
    "name": "Studio Pro Tier",
    "badge": "Active Subscription",
    "billing_cycle": "Monthly",
    "price": "$49",
    "renewal_date": "November 24, 2026",
    "max_events": 25,
    "max_photos": 50000,
    "max_ai_searches": 10000,
    "ai_accuracy": "512-D High Accuracy"
  },
  "usages": {
    "total_events": 8,
    "active_events": 6,
    "event_usage_pct": 24,
    "total_photos": 1240,
    "photo_usage_pct": 2,
    "ai_searches_used": 2660,
    "ai_usage_pct": 26
  },
  "recent_invoices": [
    {
      "id": "INV-2026-091",
      "date": "Sep 24, 2026",
      "item": "Photona Studio Pro (Monthly)",
      "amount": "$49.00",
      "status": "Paid"
    }
  ]
}
```

---

### 3.4 Contact Concierge Support (`POST /api/dashboard/contact/`)
- **Permissions:** Public (`AllowAny`)
- **Description:** Submit inquiries, demo requests, or concierge studio support requests.

#### Request Body (`application/json`):
```json
{
  "name": "Alex Mercer",
  "email": "alex@mercerfilms.com",
  "subject": "Enterprise Storage Upgrade",
  "message": "We need custom pricing for 500,000 photos per month."
}
```

#### Response (`200 OK`):
```json
{
  "status": "success",
  "message": "Thank you, Alex Mercer! Our studio concierge has received your request and will reach out to alex@mercerfilms.com within 24 hours."
}
```

---

## 4. Events & Gallery App (`/api/events/`)

### 4.1 List & Create Events (`GET` & `POST` `/api/events/`)
- **Permissions:** Authenticated (`IsAuthenticated`)

#### `GET /api/events/` (List Events):
- **Query Parameters:**
  - `search` (string, optional): Search by event name or description.
  - `is_active` (boolean, optional): Filter active/archived events (`true` or `false`).
  - `page` (integer, default 1)
  - `page_size` (integer, default 20)

#### Response (`200 OK`):
```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 14,
      "name": "Sarah & Michael Royal Wedding",
      "description": "Grand reception at The Beverly Hills Hotel",
      "event_date": "2026-11-15",
      "public_token": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
      "is_active": true,
      "ai_status": "ready",
      "cover_url": "http://localhost:8000/media/events/thumbnails/cover_14.jpg",
      "photo_count": 482,
      "created_at": "2026-10-25T14:30:00Z",
      "updated_at": "2026-10-29T08:12:00Z"
    }
  ]
}
```

#### `POST /api/events/` (Create Event):
- **Content-Type:** `multipart/form-data`
- **Fields:**
  - `name` (string, required): Event title
  - `description` (string, optional): Event description
  - `event_date` (date string `YYYY-MM-DD`, optional)
  - `thumbnail` (file, optional): Cover photo image

#### Response (`201 Created`):
```json
{
  "id": 15,
  "name": "Tech Annual Gala 2026",
  "description": "Annual awards night",
  "event_date": "2026-12-05",
  "public_token": "7f8a9b0c-1d2e-3f4a-5b6c-7d8e9f0a1b2c",
  "is_active": true,
  "ai_status": "pending",
  "cover_url": "http://localhost:8000/media/events/thumbnails/gala.jpg",
  "photo_count": 0,
  "created_at": "2026-10-29T11:00:00Z"
}
```

---

### 4.2 Event Details, Update & Delete (`/api/events/<id>/`)
- **Permissions:** Authenticated (`IsAuthenticated`)

#### `GET /api/events/<id>/`:
Retrieves event details, stats summary, and photo gallery pagination.
```json
{
  "id": 14,
  "name": "Sarah & Michael Royal Wedding",
  "description": "Grand reception at The Beverly Hills Hotel",
  "event_date": "2026-11-15",
  "public_token": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "is_active": true,
  "ai_status": "ready",
  "cover_url": "http://localhost:8000/media/events/thumbnails/cover_14.jpg",
  "stats": {
    "total_photos": 482,
    "completed_photos": 482,
    "processing_photos": 0,
    "unique_people_count": 34
  },
  "created_at": "2026-10-25T14:30:00Z"
}
```

#### `PATCH /api/events/<id>/`:
Update metadata or status.
```json
{
  "name": "Sarah & Michael Royal Wedding (Updated)",
  "is_active": false
}
```

#### `DELETE /api/events/<id>/`:
Deletes the event, database records, and all stored photos. Returns `204 No Content`.

---

### 4.3 Photo Upload Pipeline

#### A. Direct Batch Upload (`POST /api/events/<id>/upload/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Content-Type:** `multipart/form-data`
- **Fields:**
  - `photos` (array of image files, up to 100 images per request)

#### Response (`201 Created`):
```json
{
  "message": "15 photos uploaded successfully and queued for AI face processing.",
  "uploaded_count": 15,
  "photos": [
    {
      "id": 101,
      "file_name": "DSC0192.jpg",
      "thumbnail_url": "http://localhost:8000/media/events/14/thumbnails/DSC0192.jpg",
      "original_url": "http://localhost:8000/media/events/14/DSC0192.jpg",
      "file_size": 4194304,
      "width": 4000,
      "height": 3000,
      "processing_status": "processing"
    }
  ]
}
```

#### B. Chunked Resumable Upload (`POST /api/events/<id>/upload/chunk/`)
Used for high-volume gigabyte uploads.
- **Fields:**
  - `upload_id` (UUID): Unique session ID
  - `chunk_index` (integer): 0, 1, 2...
  - `total_chunks` (integer): e.g. 10
  - `file` (binary chunk blob)

#### C. Finalize Upload & Trigger AI (`POST /api/events/<id>/upload/complete/`)
Notifies backend that upload batch is complete. Triggers Celery background face detection and clustering.
```json
{
  "upload_id": "b3c4d5e6-f7a8-9b0c-1d2e-3f4a5b6c7d8e"
}
```

---

### 4.4 Bulk Delete Photos (`POST /api/events/<id>/photos/bulk-delete/`)
- **Permissions:** Authenticated (`IsAuthenticated`)

#### Request Body (`application/json`):
```json
{
  "photo_ids": [101, 102, 105, 108]
}
```

#### Response (`200 OK`):
```json
{
  "message": "4 photos deleted successfully.",
  "deleted_count": 4
}
```

---

### 4.5 Download All Event Photos ZIP (`GET /api/events/<id>/download-zip/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Response:** Streaming `application/zip` file download containing all original high-resolution photos.

---

### 4.6 AI Processing Status (`GET /api/events/<id>/ai-status/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Real-time polling endpoint for frontend progress bars during photo indexing.

#### Response (`200 OK`):
```json
{
  "event_id": 14,
  "ai_status": "processing",
  "total_photos": 482,
  "processed_photos": 360,
  "progress_percentage": 74.6,
  "faces_detected": 1420,
  "unique_people_clustered": 34
}
```

---

## 5. People & Face Clustering App (`/api/events/<id>/people/`)

### 5.1 List Identified People Clusters (`GET /api/events/<id>/people/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Returns all unique guests / face clusters identified by the AI in this event.

#### Response (`200 OK`):
```json
[
  {
    "id": 1,
    "name": "Person #1",
    "is_named": false,
    "face_thumbnail_url": "http://localhost:8000/media/events/14/faces/person_1.jpg",
    "photo_count": 38
  },
  {
    "id": 2,
    "name": "Sarah (Bride)",
    "is_named": true,
    "face_thumbnail_url": "http://localhost:8000/media/events/14/faces/person_2.jpg",
    "photo_count": 142
  }
]
```

---

### 5.2 Photos of a Specific Person (`GET /api/events/<id>/people/<pid>/photos/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Retrieves all photos containing the selected person.

#### Response (`200 OK`):
```json
{
  "person": {
    "id": 2,
    "name": "Sarah (Bride)",
    "photo_count": 142
  },
  "photos": [
    {
      "id": 101,
      "thumbnail_url": "http://localhost:8000/media/events/14/thumbnails/DSC0192.jpg",
      "original_url": "http://localhost:8000/media/events/14/DSC0192.jpg",
      "uploaded_at": "2026-10-25T14:40:00Z"
    }
  ]
}
```

---

### 5.3 Rename Person Label (`POST /api/events/<id>/people/<pid>/rename/`)
- **Permissions:** Authenticated (`IsAuthenticated`)

#### Request Body (`application/json`):
```json
{
  "name": "Michael (Groom)"
}
```

#### Response (`200 OK`):
```json
{
  "message": "Person renamed successfully.",
  "person": {
    "id": 3,
    "name": "Michael (Groom)",
    "is_named": true
  }
}
```

---

### 5.4 Download Person's Photos ZIP (`GET /api/events/<id>/people/<pid>/download/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Response:** Streaming `application/zip` containing only the photos featuring this specific person.

---

### 5.5 Re-cluster Face Embeddings (`POST /api/events/<id>/people/recluster/`)
- **Permissions:** Authenticated (`IsAuthenticated`)
- **Description:** Triggers background re-clustering of all face vectors using updated thresholds.

#### Response (`200 OK`):
```json
{
  "message": "Face re-clustering queued in background.",
  "event_id": 14
}
```

---

## 6. Guest Share Links & Public Portal (`/api/public/` & `/api/events/<id>/links/`)

### 6.1 Studio: List Guest Share Links (`GET /api/events/<id>/links/`)
- **Permissions:** Authenticated (`IsAuthenticated`)

#### Response (`200 OK`):
```json
[
  {
    "id": 1,
    "token": "e8a9c2d1-5f6b-4e3a-9c8d-7a1b2c3d4e5f",
    "access_url": "https://photona.app/e/e8a9c2d1-5f6b-4e3a-9c8d-7a1b2c3d4e5f/",
    "qr_code_url": "http://localhost:8000/media/events/14/qr/link_1.png",
    "pin_code": "4821",
    "has_pin": true,
    "expires_at": "2026-12-31T23:59:59Z",
    "is_active": true,
    "created_at": "2026-10-25T15:00:00Z"
  }
]
```

---

### 6.2 Studio: Create Guest Share Link (`POST /api/events/<id>/links/`)
- **Permissions:** Authenticated (`IsAuthenticated`)

#### Request Body (`application/json`):
```json
{
  "pin_code": "4821",
  "expires_at": "2026-12-31T23:59:59Z"
}
```

#### Response (`201 Created`):
```json
{
  "id": 2,
  "token": "7b8c9d0e-1f2a-3b4c-5d6e-7f8a9b0c1d2e",
  "access_url": "https://photona.app/e/7b8c9d0e-1f2a-3b4c-5d6e-7f8a9b0c1d2e/",
  "qr_code_url": "http://localhost:8000/media/events/14/qr/link_2.png",
  "pin_code": "4821",
  "has_pin": true,
  "expires_at": "2026-12-31T23:59:59Z",
  "is_active": true
}
```

---

### 6.3 Public Guest: Portal View (`GET /api/public/events/<token>/`)
- **Permissions:** Public (`AllowAny`)
- **Query Parameters:** `pin` (string, required only if event has PIN protection)

#### Response (`200 OK`):
```json
{
  "event": {
    "name": "Sarah & Michael Royal Wedding",
    "description": "Grand reception at The Beverly Hills Hotel",
    "event_date": "2026-11-15",
    "cover_url": "http://localhost:8000/media/events/thumbnails/cover_14.jpg",
    "studio_name": "Luxe Photography Studio",
    "total_photos": 482
  },
  "photos": [
    {
      "id": 101,
      "thumbnail_url": "http://localhost:8000/media/events/14/thumbnails/DSC0192.jpg",
      "uploaded_at": "2026-10-25T14:40:00Z"
    }
  ]
}
```

---

### 6.4 Public Guest: AI Selfie Search (`POST /api/public/events/<token>/selfie-search/`)
- **Permissions:** Public (`AllowAny`)
- **Content-Type:** `multipart/form-data`
- **Fields:**
  - `selfie` (image file, required): Guest's selfie image
  - `pin` (string, optional)

#### Response (`200 OK`):
```json
{
  "matched_count": 18,
  "similarity_threshold": 0.40,
  "photos": [
    {
      "id": 101,
      "thumbnail_url": "http://localhost:8000/media/events/14/thumbnails/DSC0192.jpg",
      "original_url": "http://localhost:8000/media/events/14/DSC0192.jpg",
      "similarity_score": 0.78
    },
    {
      "id": 114,
      "thumbnail_url": "http://localhost:8000/media/events/14/thumbnails/DSC0205.jpg",
      "original_url": "http://localhost:8000/media/events/14/DSC0205.jpg",
      "similarity_score": 0.65
    }
  ]
}
```

---

### 6.5 Public Guest: Download All Photos ZIP (`GET /api/public/events/<token>/download-zip/`)
- **Permissions:** Public (`AllowAny`)
- **Response:** Streaming `application/zip` file containing high-resolution event photos.

---

### 6.6 Public Guest: Download Single Original Photo (`GET /api/public/events/<token>/download/<photo_id>/`)
- **Permissions:** Public (`AllowAny`)
- **Response:** Direct high-resolution image file stream with `Content-Disposition: attachment`.

---

## 7. Complete Endpoints Quick Reference Table

| App | Method | Endpoint | Auth | Description |
|---|---|---|---|---|
| **Auth** | `POST` | `/api/auth/register/` | Public | Studio sign-up & issue JWT |
| **Auth** | `POST` | `/api/auth/login/` | Public | Studio login & issue JWT |
| **Auth** | `GET` | `/api/auth/profile/` | JWT | Get current user & tenant |
| **Auth** | `POST` | `/api/auth/token/refresh/` | Public | Refresh JWT access token |
| **Auth** | `POST` | `/api/auth/logout/` | JWT | Invalidate token session |
| **Dashboard** | `GET` | `/api/dashboard/stats/` | JWT | Studio metrics (counts, storage) |
| **Dashboard** | `GET` | `/api/dashboard/overview/` | JWT | Studio overview + recent events |
| **Dashboard** | `GET` | `/api/dashboard/plans/` | JWT | Plans, limits, AI quota, invoices |
| **Dashboard** | `POST` | `/api/dashboard/contact/` | Public | Support & concierge inquiries |
| **Events** | `GET` | `/api/events/` | JWT | List studio events (paginated) |
| **Events** | `POST` | `/api/events/` | JWT | Create new studio event |
| **Events** | `GET` | `/api/events/<id>/` | JWT | Event details & stats |
| **Events** | `PATCH` | `/api/events/<id>/` | JWT | Edit event metadata/status |
| **Events** | `DELETE`| `/api/events/<id>/` | JWT | Delete event & all assets |
| **Events** | `POST` | `/api/events/<id>/upload/` | JWT | Batch photo upload |
| **Events** | `POST` | `/api/events/<id>/upload/chunk/` | JWT | Resumable chunked upload |
| **Events** | `POST` | `/api/events/<id>/upload/complete/` | JWT | Finalize upload & run AI |
| **Events** | `POST` | `/api/events/<id>/photos/bulk-delete/` | JWT | Bulk delete selected photos |
| **Events** | `GET` | `/api/events/<id>/download-zip/` | JWT | Studio download full event ZIP |
| **Events** | `GET` | `/api/events/<id>/ai-status/` | JWT | Live AI face detection progress |
| **People** | `GET` | `/api/events/<id>/people/` | JWT | List identified face clusters |
| **People** | `GET` | `/api/events/<id>/people/<pid>/photos/` | JWT | Photos featuring one person |
| **People** | `POST` | `/api/events/<id>/people/<pid>/rename/` | JWT | Rename/label person cluster |
| **People** | `GET` | `/api/events/<id>/people/<pid>/download/` | JWT | Download person photos ZIP |
| **People** | `POST` | `/api/events/<id>/people/recluster/` | JWT | Re-run face clustering |
| **Guests** | `GET` | `/api/events/<id>/links/` | JWT | Studio list guest share links |
| **Guests** | `POST` | `/api/events/<id>/links/` | JWT | Studio create guest link & QR |
| **Guests** | `GET` | `/api/public/events/<token>/` | Public | Guest portal view & gallery |
| **Guests** | `POST` | `/api/public/events/<token>/selfie-search/` | Public | AI selfie face search |
| **Guests** | `GET` | `/api/public/events/<token>/download-zip/` | Public | Guest event ZIP download |
| **Guests** | `GET` | `/api/public/events/<token>/download/<pid>/` | Public | Single high-res download |

