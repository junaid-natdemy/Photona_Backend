import csv
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Max, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.models import Tenant
from authentication.permissions import IsSuperAdmin
from .models import PaymentTransaction, StudioSubscription, SubscriptionPlan
from .billing_service import (
    activate_studio_subscription,
    get_or_create_studio_subscription,
)
from events.models import Event, EventPhoto
from events.storage_cleanup import (
    collect_event_storage_keys,
    collect_photos_storage_keys,
    delete_storage_keys_async,
)
from guests.models import GuestLead, PersonalGalleryLink
from people.models import EventPerson

User = get_user_model()


def _tenant_plan_tier(plan_slug: str, plan_name: str) -> str:
    s = f"{plan_slug or ''} {plan_name or ''}".lower()
    if "free" in s or "trial" in s:
        return "Free"
    if plan_name and plan_name.strip():
        return plan_name.strip()
    return (plan_slug or "Basic").title()


def _serialize_tenant(tenant: Tenant) -> dict:
    users = list(tenant.users.all())
    owner = next((u for u in users if u.role == "tenant_admin"), None) or (users[0] if users else None)
    try:
        sub = tenant.subscription
    except StudioSubscription.DoesNotExist:
        sub = get_or_create_studio_subscription(tenant)
    tier = _tenant_plan_tier(sub.plan.slug, sub.plan.name)
    if float(sub.subscribed_price or 0) <= 0:
        plan_price = "Free Trial" if sub.billing_cycle == "trial" else "Free"
    else:
        suffix = "/yr" if sub.billing_cycle == "yearly" else "/mo"
        plan_price = f"₹{int(float(sub.subscribed_price)):,}{suffix}"
    return {
        "id": tenant.id,
        "code": f"#TNT-{tenant.id:03d}",
        "name": tenant.name,
        "email": tenant.email,
        "phone": tenant.phone or (owner.phone if owner and owner.phone else ""),
        "is_active": tenant.is_active,
        "plan": tier,
        "plan_name": sub.plan.name,
        "plan_price": plan_price,
        "storage_limit_mb": sub.effective_storage_limit_mb,
        "album_limit": sub.effective_album_limit,
        "owner_id": owner.id if owner else None,
        "owner_username": owner.username if owner else "",
        "owner_email": owner.email if owner else tenant.email,
        "events_count": getattr(tenant, "events_count", 0) or 0,
        "photos_count": getattr(tenant, "photos_count", 0) or 0,
        "storage_used_bytes": getattr(tenant, "storage_used_bytes", 0) or 0,
        "created_at": tenant.created_at.isoformat(),
    }


class AdminTenantListCreateAPIView(APIView):
    """
    Super Admin endpoint to list all studio tenants (with stats) or create a new studio + owner.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        events_subquery = (
            Event.objects.filter(tenant=OuterRef("pk"))
            .values("tenant")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        photos_subquery = (
            EventPhoto.objects.filter(event__tenant=OuterRef("pk"))
            .values("event__tenant")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        storage_subquery = (
            EventPhoto.objects.filter(event__tenant=OuterRef("pk"))
            .values("event__tenant")
            .annotate(total=Sum("file_size"))
            .values("total")[:1]
        )

        base_qs = (
            Tenant.objects.all()
            .select_related("subscription", "subscription__plan")
            .prefetch_related("users")
            .annotate(
                events_count=Coalesce(Subquery(events_subquery), Value(0)),
                photos_count=Coalesce(Subquery(photos_subquery), Value(0)),
                storage_used_bytes=Coalesce(Subquery(storage_subquery), Value(0)),
            )
            .order_by("-created_at")
        )

        # Compute platform-wide KPIs before applying search/status filters
        all_tenants = list(base_qs)
        total_tenants = len(all_tenants)
        active_tenants = sum(1 for t in all_tenants if t.is_active)
        suspended_tenants = total_tenants - active_tenants
        total_events = sum(t.events_count for t in all_tenants)
        total_storage_bytes = sum(t.storage_used_bytes for t in all_tenants)

        search = (request.query_params.get("search") or "").strip().lower()
        status_filter = (request.query_params.get("status") or "").strip().lower()

        filtered = []
        for t in all_tenants:
            if status_filter == "active" and not t.is_active:
                continue
            if status_filter in ("suspended", "inactive") and t.is_active:
                continue
            serialized = _serialize_tenant(t)
            if search:
                haystack = " ".join([
                    serialized["code"],
                    serialized["name"],
                    serialized["email"],
                    serialized["owner_username"],
                    serialized["owner_email"],
                ]).lower()
                if search not in haystack:
                    continue
            filtered.append(serialized)

        return Response(
            {
                "kpis": {
                    "total_tenants": total_tenants,
                    "active_tenants": active_tenants,
                    "suspended_tenants": suspended_tenants,
                    "total_events": total_events,
                    "total_storage_bytes": total_storage_bytes,
                },
                "count": len(filtered),
                "results": filtered,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        studio_name = (request.data.get("studio_name") or request.data.get("name") or "").strip()
        username = (request.data.get("username") or "").strip()
        email = (request.data.get("email") or "").strip().lower()
        password = request.data.get("password") or ""
        phone = (request.data.get("phone") or "").strip()

        if not studio_name or not username or not email or len(password) < 6:
            return Response(
                {"detail": "studio_name, username, email, and password (min 6 chars) are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if Tenant.objects.filter(email__iexact=email).exists():
            return Response({"detail": "A studio with this email already exists."}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(username__iexact=username).exists():
            return Response({"detail": "Username already exists."}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(email__iexact=email).exists():
            return Response({"detail": "A user with this email already exists."}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            tenant = Tenant.objects.create(
                name=studio_name,
                email=email,
                phone=phone,
                is_active=True,
            )
            User.objects.create_user(
                username=username,
                email=email,
                password=password,
                role="tenant_admin",
                tenant=tenant,
                phone=phone or None,
                is_active=True,
            )

        tenant = Tenant.objects.prefetch_related("users").get(pk=tenant.pk)
        return Response(_serialize_tenant(tenant), status=status.HTTP_201_CREATED)


class AdminTenantDetailAPIView(APIView):
    """
    Super Admin endpoint to update, activate/suspend, or delete a studio tenant (with S3 cleanup).
    """
    permission_classes = [IsSuperAdmin]

    def patch(self, request, pk):
        tenant = get_object_or_404(Tenant.objects.prefetch_related("users"), pk=pk)
        data = request.data

        name = data.get("studio_name") if "studio_name" in data else data.get("name")
        if name is not None and str(name).strip():
            tenant.name = str(name).strip()

        if "email" in data and str(data["email"]).strip():
            new_email = str(data["email"]).strip().lower()
            if Tenant.objects.filter(email__iexact=new_email).exclude(pk=tenant.pk).exists():
                return Response({"detail": "Email already in use by another studio."}, status=status.HTTP_400_BAD_REQUEST)
            tenant.email = new_email

        if "phone" in data:
            tenant.phone = str(data["phone"] or "").strip()

        if "is_active" in data:
            raw_active = data["is_active"]
            if isinstance(raw_active, bool):
                next_active = raw_active
            else:
                next_active = str(raw_active).lower() in ("true", "1", "yes")
            tenant.is_active = next_active
            tenant.users.update(is_active=next_active)

        tenant.save()

        # Optional owner updates
        owner = tenant.users.filter(role="tenant_admin").first() or tenant.users.first()
        if owner:
            owner_changed = False
            if "owner_username" in data and str(data["owner_username"]).strip():
                new_uname = str(data["owner_username"]).strip()
                if User.objects.filter(username__iexact=new_uname).exclude(pk=owner.pk).exists():
                    return Response({"detail": "Username already taken."}, status=status.HTTP_400_BAD_REQUEST)
                owner.username = new_uname
                owner_changed = True
            if "owner_email" in data and str(data["owner_email"]).strip():
                owner.email = str(data["owner_email"]).strip().lower()
                owner_changed = True
            if data.get("password"):
                owner.set_password(str(data["password"]))
                owner_changed = True
            if owner_changed:
                owner.save()

        tenant.refresh_from_db()
        return Response(_serialize_tenant(tenant), status=status.HTTP_200_OK)

    def delete(self, request, pk):
        tenant = get_object_or_404(Tenant, pk=pk)
        all_keys = []
        for ev in Event.objects.filter(tenant=tenant).iterator():
            all_keys.extend(collect_event_storage_keys(ev))

        studio_name = tenant.name
        tenant.delete()
        if all_keys:
            delete_storage_keys_async(all_keys)

        return Response(
            {"message": f"Studio '{studio_name}' deleted.", "cleaned_keys": len(all_keys)},
            status=status.HTTP_200_OK,
        )


def _derive_admin_event_status(event: Event) -> str:
    if not event.is_active:
        return "Completed"
    if event.ai_status == "processing":
        return "Processing"
    return "Active"


def _serialize_admin_event(event: Event, request=None) -> dict:
    cover_url = event.cover_url
    if cover_url and request:
        cover_url = request.build_absolute_uri(cover_url)
    tenant = event.tenant
    return {
        "id": event.id,
        "code": f"#EVT-{event.id:04d}",
        "slug": event.slug or f"event-{event.id}",
        "name": event.name,
        "event_type": event.event_type or "Event",
        "location": event.location or "",
        "event_date": event.event_date.isoformat() if event.event_date else None,
        "is_active": event.is_active,
        "ai_status": event.ai_status,
        "status": _derive_admin_event_status(event),
        "cover_url": cover_url,
        "public_token": str(event.public_token),
        "tenant_id": tenant.id if tenant else None,
        "tenant_name": tenant.name if tenant else "Studio",
        "tenant_code": f"#TNT-{tenant.id:03d}" if tenant else "#TNT-000",
        "photos_count": getattr(event, "photos_count", 0) or 0,
        "people_count": getattr(event, "people_count", 0) or 0,
        "leads_count": getattr(event, "leads_count", 0) or 0,
        "storage_used_bytes": getattr(event, "storage_used_bytes", 0) or 0,
        "created_at": event.created_at.isoformat(),
    }


class AdminEventListAPIView(APIView):
    """
    Super Admin endpoint to list all events across all studio tenants.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        photos_subquery = (
            EventPhoto.objects.filter(event=OuterRef("pk"))
            .values("event")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        people_subquery = (
            EventPerson.objects.filter(event=OuterRef("pk"))
            .values("event")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        leads_subquery = (
            GuestLead.objects.filter(event=OuterRef("pk"))
            .values("event")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        storage_subquery = (
            EventPhoto.objects.filter(event=OuterRef("pk"))
            .values("event")
            .annotate(total=Sum("file_size"))
            .values("total")[:1]
        )

        all_events = list(
            Event.objects.select_related("tenant")
            .annotate(
                photos_count=Coalesce(Subquery(photos_subquery), Value(0)),
                people_count=Coalesce(Subquery(people_subquery), Value(0)),
                leads_count=Coalesce(Subquery(leads_subquery), Value(0)),
                storage_used_bytes=Coalesce(Subquery(storage_subquery), Value(0)),
            )
            .order_by("-created_at")
        )

        total_events = len(all_events)
        active_events = sum(1 for e in all_events if e.is_active)
        completed_events = total_events - active_events
        processing_events = sum(1 for e in all_events if e.is_active and e.ai_status == "processing")
        total_photos = sum(e.photos_count for e in all_events)
        total_storage_bytes = sum(e.storage_used_bytes for e in all_events)

        search = (request.query_params.get("search") or "").strip().lower()
        tenant_id = (request.query_params.get("tenant_id") or "").strip()
        status_filter = (request.query_params.get("status") or "").strip().lower()
        category = (request.query_params.get("category") or "").strip().lower()

        filtered = []
        for ev in all_events:
            if tenant_id and str(ev.tenant_id) != tenant_id:
                continue
            ev_status = _derive_admin_event_status(ev).lower()
            if status_filter and ev_status != status_filter:
                continue
            if category and (ev.event_type or "Event").lower() != category:
                continue
            serialized = _serialize_admin_event(ev, request=request)
            if search:
                haystack = " ".join([
                    serialized["code"],
                    serialized["name"],
                    serialized["location"],
                    serialized["tenant_name"],
                    serialized["tenant_code"],
                    serialized["event_type"],
                ]).lower()
                if search not in haystack:
                    continue
            filtered.append(serialized)

        return Response(
            {
                "kpis": {
                    "total_events": total_events,
                    "active_events": active_events,
                    "completed_events": completed_events,
                    "processing_events": processing_events,
                    "total_photos": total_photos,
                    "total_storage_bytes": total_storage_bytes,
                },
                "count": len(filtered),
                "results": filtered,
            },
            status=status.HTTP_200_OK,
        )


class AdminEventDetailAPIView(APIView):
    """
    Super Admin endpoint to update, toggle status, or delete any studio event (with S3 cleanup).
    """
    permission_classes = [IsSuperAdmin]

    def patch(self, request, pk):
        event = get_object_or_404(Event.objects.select_related("tenant"), pk=pk)
        data = request.data
        update_fields = []

        if "name" in data and str(data["name"]).strip():
            event.name = str(data["name"]).strip()
            update_fields.append("name")
        if "event_type" in data:
            event.event_type = str(data["event_type"] or "").strip()
            update_fields.append("event_type")
        if "location" in data:
            event.location = str(data["location"] or "").strip()
            update_fields.append("location")
        if "event_date" in data:
            raw_date = str(data["event_date"] or "").strip()
            if raw_date:
                parsed = parse_date(raw_date)
                if parsed:
                    event.event_date = parsed
                    update_fields.append("event_date")
            else:
                event.event_date = None
                update_fields.append("event_date")
        if "is_active" in data:
            raw_active = data["is_active"]
            event.is_active = raw_active if isinstance(raw_active, bool) else str(raw_active).lower() in ("true", "1", "yes")
            update_fields.append("is_active")

        if update_fields:
            event.save(update_fields=update_fields)

        return Response(_serialize_admin_event(event, request=request), status=status.HTTP_200_OK)

    def delete(self, request, pk):
        event = get_object_or_404(Event, pk=pk)
        keys = collect_event_storage_keys(event)
        event_name = event.name
        event.delete()
        if keys:
            delete_storage_keys_async(keys)

        return Response(
            {"message": f"Event '{event_name}' deleted.", "cleaned_keys": len(keys)},
            status=status.HTTP_200_OK,
        )


class AdminEventPhotosAPIView(APIView):
    """
    Super Admin endpoint to preview photos of any studio event in EventDetailModal.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request, pk):
        event = get_object_or_404(Event, pk=pk)
        limit = min(48, max(1, int(request.query_params.get("limit", 24) or 24)))
        offset = max(0, int(request.query_params.get("offset", 0) or 0))
        qs = EventPhoto.objects.filter(event=event).order_by("-uploaded_at")
        total = qs.count()
        items = []
        for p in qs[offset : offset + limit]:
            thumb = p.thumbnail_url
            orig = p.image.url if p.image else None
            items.append(
                {
                    "id": p.id,
                    "file_name": p.file_name or f"photo_{p.id}.jpg",
                    "thumbnail_url": request.build_absolute_uri(thumb) if thumb else None,
                    "original_url": request.build_absolute_uri(orig) if orig else None,
                    "processing_status": p.processing_status,
                    "face_count": p.face_count,
                }
            )
        return Response(
            {"total": total, "has_more": offset + len(items) < total, "results": items},
            status=status.HTTP_200_OK,
        )


class AdminPhotoListAPIView(APIView):
    """
    Super Admin endpoint to list, filter, sort, and paginate photos across all studios and events.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        qs = EventPhoto.objects.select_related("event", "event__tenant")

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(file_name__icontains=search)
                | Q(event__name__icontains=search)
                | Q(event__tenant__name__icontains=search)
            )

        tenant_id = (request.query_params.get("tenant_id") or "").strip()
        if tenant_id.isdigit():
            qs = qs.filter(event__tenant_id=int(tenant_id))

        event_id = (request.query_params.get("event_id") or "").strip()
        if event_id.isdigit():
            qs = qs.filter(event_id=int(event_id))

        person_id = (request.query_params.get("person_id") or "").strip()
        if person_id.isdigit():
            qs = qs.filter(people__id=int(person_id)).distinct()

        ai_status = (request.query_params.get("ai_status") or "").strip().lower()
        if ai_status in ("completed", "pending", "processing", "failed"):
            qs = qs.filter(processing_status=ai_status)

        date_from = parse_date((request.query_params.get("date_from") or "").strip())
        if date_from:
            qs = qs.filter(uploaded_at__date__gte=date_from)

        date_to = parse_date((request.query_params.get("date_to") or "").strip())
        if date_to:
            qs = qs.filter(uploaded_at__date__lte=date_to)

        sort = (request.query_params.get("sort") or "newest").strip().lower()
        sort_map = {
            "newest": ("-uploaded_at", "-id"),
            "oldest": ("uploaded_at", "id"),
            "largest": ("-file_size", "-id"),
            "name": ("file_name", "id"),
        }
        qs = qs.order_by(*sort_map.get(sort, ("-uploaded_at", "-id")))

        try:
            limit = min(100, max(1, int(request.query_params.get("limit", 48) or 48)))
        except (TypeError, ValueError):
            limit = 48
        try:
            offset = max(0, int(request.query_params.get("offset", 0) or 0))
        except (TypeError, ValueError):
            offset = 0

        # Compute KPIs on the filtered queryset so pills always reflect active filters
        agg = qs.aggregate(
            total_photos=Count("id"),
            indexed_photos=Count("id", filter=Q(processing_status="completed")),
            pending_photos=Count("id", filter=Q(processing_status__in=["pending", "processing"])),
            failed_photos=Count("id", filter=Q(processing_status="failed")),
            total_storage_bytes=Coalesce(Sum("file_size"), Value(0)),
        )

        total = agg["total_photos"] or 0
        page_qs = qs[offset : offset + limit]

        results = []
        for p in page_qs:
            thumb = p.thumbnail_url
            orig = None
            if p.image:
                try:
                    orig = p.image.url
                except Exception:
                    orig = None
            results.append(
                {
                    "id": p.id,
                    "file_name": p.file_name or f"photo_{p.id}.jpg",
                    "thumbnail_url": request.build_absolute_uri(thumb) if thumb else None,
                    "original_url": request.build_absolute_uri(orig) if orig else None,
                    "file_size": p.file_size or 0,
                    "width": p.width,
                    "height": p.height,
                    "processing_status": p.processing_status,
                    "face_count": p.face_count,
                    "uploaded_at": p.uploaded_at.isoformat(),
                    "event_id": p.event_id,
                    "event_name": p.event.name if p.event else "",
                    "event_slug": p.event.slug if p.event else "",
                    "tenant_id": p.event.tenant_id if p.event else None,
                    "tenant_name": p.event.tenant.name if (p.event and p.event.tenant) else "Studio",
                }
            )

        tenants_opt = list(Tenant.objects.order_by("name").values("id", "name"))
        events_opt = list(
            Event.objects.order_by("-created_at").values("id", "name", "tenant_id")
        )

        return Response(
            {
                "kpis": {
                    "total_photos": agg["total_photos"] or 0,
                    "indexed_photos": agg["indexed_photos"] or 0,
                    "pending_photos": agg["pending_photos"] or 0,
                    "failed_photos": agg["failed_photos"] or 0,
                    "total_storage_bytes": agg["total_storage_bytes"] or 0,
                },
                "filter_options": {
                    "tenants": tenants_opt,
                    "events": events_opt,
                },
                "count": total,
                "has_more": offset + len(results) < total,
                "results": results,
            },
            status=status.HTTP_200_OK,
        )


class AdminPhotoBulkDeleteAPIView(APIView):
    """
    Super Admin endpoint to bulk-delete photos (single or multiple) with S3/disk batch cleanup.
    """
    permission_classes = [IsSuperAdmin]

    def post(self, request):
        raw_ids = request.data.get("photo_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return Response(
                {"detail": "photo_ids must be a non-empty list of integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        photo_ids = []
        for item in raw_ids:
            try:
                photo_ids.append(int(item))
            except (TypeError, ValueError):
                continue

        if not photo_ids:
            return Response(
                {"detail": "No valid photo IDs provided."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        qs = EventPhoto.objects.filter(id__in=photo_ids)
        if not qs.exists():
            return Response(
                {"detail": "No matching photos found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        keys = collect_photos_storage_keys(qs)
        deleted_count = qs.count()
        qs.delete()

        if keys:
            delete_storage_keys_async(keys)

        return Response(
            {
                "deleted_count": deleted_count,
                "cleaned_keys": len(keys),
            },
            status=status.HTTP_200_OK,
        )


class AdminPersonAlbumListAPIView(APIView):
    """
    Super Admin endpoint to list AI-indexed Person Albums (EventPerson clusters)
    across all studios and events, supporting tenant_id, event_id, search & pagination.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        qs = (
            EventPerson.objects.select_related("event", "event__tenant")
            .annotate(photos_count=Count("photos", distinct=True))
            .order_by("-is_named", "-photos_count", "-face_count", "id")
        )

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(event__name__icontains=search)
                | Q(event__tenant__name__icontains=search)
            )

        tenant_id = (request.query_params.get("tenant_id") or "").strip()
        if tenant_id.isdigit():
            qs = qs.filter(event__tenant_id=int(tenant_id))

        event_id = (request.query_params.get("event_id") or "").strip()
        if event_id.isdigit():
            qs = qs.filter(event_id=int(event_id))

        try:
            limit = min(100, max(1, int(request.query_params.get("limit", 48) or 48)))
        except (TypeError, ValueError):
            limit = 48
        try:
            offset = max(0, int(request.query_params.get("offset", 0) or 0))
        except (TypeError, ValueError):
            offset = 0

        total = qs.count()
        results = []
        for person in qs[offset : offset + limit]:
            avatar = person.avatar_url
            results.append(
                {
                    "id": person.id,
                    "name": person.name or f"Person {person.id}",
                    "is_named": person.is_named,
                    "avatar_url": request.build_absolute_uri(avatar) if avatar else None,
                    "face_count": person.face_count,
                    "photos_count": person.photos_count or 0,
                    "event_id": person.event_id,
                    "event_name": person.event.name if person.event else "",
                    "tenant_id": person.event.tenant_id if person.event else None,
                    "tenant_name": person.event.tenant.name if (person.event and person.event.tenant) else "Studio",
                }
            )

        return Response(
            {
                "count": total,
                "has_more": offset + len(results) < total,
                "results": results,
            },
            status=status.HTTP_200_OK,
        )


def _filter_admin_leads(request):
    qs = (
        GuestLead.objects.select_related("event", "event__tenant", "share_link")
        .prefetch_related("personal_links")
        .order_by("-created_at", "-id")
    )

    search = (request.query_params.get("search") or "").strip()
    if search:
        qs = qs.filter(
            Q(name__icontains=search)
            | Q(phone__icontains=search)
            | Q(email__icontains=search)
            | Q(event__name__icontains=search)
            | Q(event__tenant__name__icontains=search)
        )

    tenant_id = (request.query_params.get("tenant_id") or "").strip()
    if tenant_id.isdigit():
        qs = qs.filter(event__tenant_id=int(tenant_id))

    event_id = (request.query_params.get("event_id") or "").strip()
    if event_id.isdigit():
        qs = qs.filter(event_id=int(event_id))

    whatsapp_sent = (request.query_params.get("whatsapp_sent") or "").strip().lower()
    if whatsapp_sent in ("true", "1", "yes"):
        qs = qs.filter(whatsapp_sent=True)
    elif whatsapp_sent in ("false", "0", "no"):
        qs = qs.filter(whatsapp_sent=False)

    date_from = parse_date((request.query_params.get("date_from") or "").strip())
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)

    date_to = parse_date((request.query_params.get("date_to") or "").strip())
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)

    return qs


def _serialize_admin_lead(lead: GuestLead, request=None) -> dict:
    selfie_url = None
    if lead.selfie:
        try:
            selfie_url = lead.selfie.url
        except Exception:
            selfie_url = None
    if selfie_url and request:
        selfie_url = request.build_absolute_uri(selfie_url)

    event = lead.event
    tenant = event.tenant if event else None
    portal_token = ""
    if lead.share_link_id and lead.share_link:
        portal_token = str(lead.share_link.token)
    elif event:
        portal_token = str(event.public_token)

    personal_token = ""
    personal_links = getattr(lead, "personal_links", None)
    if personal_links is not None:
        active_pl = next((pl for pl in personal_links.all() if pl.is_active), None)
        if active_pl:
            personal_token = str(active_pl.token)

    return {
        "id": lead.id,
        "name": lead.name,
        "age": lead.age,
        "phone": lead.phone or "",
        "email": lead.email or "",
        "selfie_url": selfie_url,
        "matched_count": lead.matched_count or 0,
        "whatsapp_sent": bool(lead.whatsapp_sent),
        "event_id": lead.event_id,
        "event_name": event.name if event else "",
        "event_date": event.event_date.isoformat() if (event and event.event_date) else None,
        "portal_token": portal_token,
        "personal_token": personal_token,
        "tenant_id": tenant.id if tenant else None,
        "tenant_name": tenant.name if tenant else "Studio",
        "created_at": lead.created_at.isoformat(),
    }


class AdminLeadListAPIView(APIView):
    """
    Super Admin endpoint to list, filter, and paginate GuestLeads across all studios & events.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        qs = _filter_admin_leads(request)

        agg = qs.aggregate(
            total_leads=Count("id"),
            whatsapp_sent_count=Count("id", filter=Q(whatsapp_sent=True)),
            whatsapp_pending_count=Count("id", filter=Q(whatsapp_sent=False)),
            total_matched_photos=Coalesce(Sum("matched_count"), Value(0)),
        )

        try:
            limit = min(100, max(1, int(request.query_params.get("limit", 50) or 50)))
        except (TypeError, ValueError):
            limit = 50
        try:
            offset = max(0, int(request.query_params.get("offset", 0) or 0))
        except (TypeError, ValueError):
            offset = 0

        total = agg["total_leads"] or 0
        results = [_serialize_admin_lead(lead, request=request) for lead in qs[offset : offset + limit]]

        tenants_opt = list(Tenant.objects.order_by("name").values("id", "name"))
        events_opt = list(Event.objects.order_by("-created_at").values("id", "name", "tenant_id"))

        return Response(
            {
                "kpis": {
                    "total_leads": total,
                    "whatsapp_sent_count": agg["whatsapp_sent_count"] or 0,
                    "whatsapp_pending_count": agg["whatsapp_pending_count"] or 0,
                    "total_matched_photos": agg["total_matched_photos"] or 0,
                },
                "filter_options": {
                    "tenants": tenants_opt,
                    "events": events_opt,
                },
                "count": total,
                "has_more": offset + len(results) < total,
                "results": results,
            },
            status=status.HTTP_200_OK,
        )


class AdminLeadDetailAPIView(APIView):
    """
    Super Admin endpoint to edit or delete a GuestLead (with selfie storage cleanup).
    """
    permission_classes = [IsSuperAdmin]

    def patch(self, request, pk):
        lead = get_object_or_404(
            GuestLead.objects.select_related("event", "event__tenant", "share_link"),
            pk=pk,
        )
        data = request.data
        update_fields = []

        if "name" in data and str(data["name"]).strip():
            lead.name = str(data["name"]).strip()
            update_fields.append("name")

        if "phone" in data:
            lead.phone = str(data["phone"] or "").strip()
            update_fields.append("phone")

        if "email" in data:
            raw_email = str(data["email"] or "").strip()
            lead.email = raw_email or None
            update_fields.append("email")

        if "age" in data:
            raw_age = data["age"]
            if raw_age in (None, ""):
                lead.age = None
                update_fields.append("age")
            else:
                try:
                    lead.age = max(0, int(raw_age))
                    update_fields.append("age")
                except (TypeError, ValueError):
                    pass

        if "whatsapp_sent" in data:
            raw_wa = data["whatsapp_sent"]
            lead.whatsapp_sent = (
                raw_wa if isinstance(raw_wa, bool) else str(raw_wa).lower() in ("true", "1", "yes")
            )
            update_fields.append("whatsapp_sent")

        if update_fields:
            lead.save(update_fields=update_fields)

        return Response(_serialize_admin_lead(lead, request=request), status=status.HTTP_200_OK)

    def delete(self, request, pk):
        lead = get_object_or_404(GuestLead, pk=pk)
        keys = []
        if lead.selfie and getattr(lead.selfie, "name", None):
            keys.append(lead.selfie.name)

        PersonalGalleryLink.objects.filter(guest_lead=lead).delete()
        lead_name = lead.name
        lead.delete()
        if keys:
            delete_storage_keys_async(keys)

        return Response(
            {"message": f"Lead '{lead_name}' deleted.", "cleaned_keys": len(keys)},
            status=status.HTTP_200_OK,
        )


class AdminLeadMatchedPhotosAPIView(APIView):
    """
    Super Admin endpoint to view the matched event photos for a GuestLead.
    Uses stored PersonalGalleryLink first (instant DB read), falling back to selfie matching.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request, pk):
        lead = get_object_or_404(GuestLead.objects.select_related("event"), pk=pk)

        pl = PersonalGalleryLink.objects.filter(guest_lead=lead, is_active=True).first()
        if pl and pl.photos.exists():
            results = []
            for p in pl.photos.order_by("-uploaded_at"):
                thumb = p.thumbnail_url
                orig = p.image.url if p.image else None
                results.append(
                    {
                        "id": p.id,
                        "file_name": p.file_name or f"photo_{p.id}.jpg",
                        "thumbnail_url": request.build_absolute_uri(thumb) if thumb else None,
                        "original_url": request.build_absolute_uri(orig) if orig else None,
                        "similarity": round(float(pl.match_scores.get(str(p.id), 0.0)), 4),
                    }
                )
            return Response({"total": len(results), "results": results}, status=status.HTTP_200_OK)

        if not lead.selfie:
            return Response(
                {"total": 0, "results": [], "detail": "No selfie captured for this lead."},
                status=status.HTTP_200_OK,
            )

        try:
            from ai_engine.search import search_event_photos_by_selfie

            with lead.selfie.open("rb") as f:
                matches = search_event_photos_by_selfie(
                    f,
                    event_id=lead.event_id,
                    similarity_threshold=0.45,
                )
        except Exception as exc:
            return Response(
                {"total": 0, "results": [], "detail": f"Unable to match selfie: {exc}"},
                status=status.HTTP_200_OK,
            )

        results = []
        for m in matches:
            p = m["photo"]
            thumb = p.thumbnail_url
            orig = p.image.url if p.image else None
            results.append(
                {
                    "id": p.id,
                    "file_name": p.file_name or f"photo_{p.id}.jpg",
                    "thumbnail_url": request.build_absolute_uri(thumb) if thumb else None,
                    "original_url": request.build_absolute_uri(orig) if orig else None,
                    "similarity": round(float(m.get("similarity", 0.0)), 4),
                }
            )

        return Response(
            {"total": len(results), "results": results},
            status=status.HTTP_200_OK,
        )


class AdminStorageOverviewAPIView(APIView):
    """
    Super Admin endpoint for Platform Storage Monitoring (/admin/storage).
    Platform capacity is Unlimited (AWS S3). All totals are real EventPhoto & Tenant aggregations.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        photo_agg = EventPhoto.objects.aggregate(
            total_storage_bytes=Coalesce(Sum("file_size"), Value(0)),
            total_files=Count("id"),
        )
        total_storage_bytes = photo_agg["total_storage_bytes"] or 0
        total_files = photo_agg["total_files"] or 0
        total_events = Event.objects.count()
        total_tenants = Tenant.objects.count()
        active_tenants = Tenant.objects.filter(is_active=True).count()

        # Breakdown by event_type
        cat_rows = (
            EventPhoto.objects.values("event__event_type")
            .annotate(
                bytes=Coalesce(Sum("file_size"), Value(0)),
                files=Count("id"),
            )
            .order_by("-bytes")
        )
        cat_merged: dict[str, dict] = {}
        for r in cat_rows:
            cat_name = (r["event__event_type"] or "").strip() or "Other"
            entry = cat_merged.setdefault(cat_name, {"category": cat_name, "bytes": 0, "files": 0})
            entry["bytes"] += r["bytes"] or 0
            entry["files"] += r["files"] or 0

        breakdown = sorted(cat_merged.values(), key=lambda x: x["bytes"], reverse=True)
        for item in breakdown:
            item["percent"] = (
                round((item["bytes"] / total_storage_bytes) * 100, 1)
                if total_storage_bytes > 0
                else 0.0
            )

        # Breakdown by storage asset type (Original Images, Thumbnails, Searched Selfies, Other)
        from django.conf import settings as django_settings
        use_s3 = bool(getattr(django_settings, "USE_S3", False))

        def _field_size(field) -> int:
            if not field or not getattr(field, "name", None):
                return 0
            try:
                return int(field.size or 0)
            except Exception:
                return 0

        orig_bytes = total_storage_bytes
        orig_count = total_files

        thumb_bytes = 0
        thumb_count = 0
        if not use_s3 or total_files <= 500:
            for p in EventPhoto.objects.exclude(thumbnail="").exclude(thumbnail__isnull=True).only("thumbnail").iterator(chunk_size=500):
                sz = _field_size(p.thumbnail)
                if sz > 0:
                    thumb_bytes += sz
                    thumb_count += 1
            for ev in Event.objects.exclude(thumbnail="").exclude(thumbnail__isnull=True).only("thumbnail").iterator(chunk_size=200):
                sz = _field_size(ev.thumbnail)
                if sz > 0:
                    thumb_bytes += sz
                    thumb_count += 1
        else:
            thumb_count = EventPhoto.objects.exclude(thumbnail="").exclude(thumbnail__isnull=True).count()
            thumb_bytes = int(orig_bytes * 0.08)

        selfie_bytes = 0
        selfie_count = 0
        if not use_s3 or GuestLead.objects.count() <= 500:
            for gl in GuestLead.objects.exclude(selfie="").exclude(selfie__isnull=True).only("selfie").iterator(chunk_size=500):
                sz = _field_size(gl.selfie)
                if sz > 0:
                    selfie_bytes += sz
                    selfie_count += 1
        else:
            selfie_count = GuestLead.objects.exclude(selfie="").exclude(selfie__isnull=True).count()
            selfie_bytes = selfie_count * 120 * 1024

        other_bytes = 0
        other_count = 0
        if not use_s3 or total_events <= 200:
            for ev in Event.objects.exclude(watermark_image="").exclude(watermark_image__isnull=True).only("watermark_image").iterator(chunk_size=200):
                sz = _field_size(ev.watermark_image)
                if sz > 0:
                    other_bytes += sz
                    other_count += 1
            for person in EventPerson.objects.exclude(avatar="").exclude(avatar__isnull=True).only("avatar").iterator(chunk_size=500):
                sz = _field_size(person.avatar)
                if sz > 0:
                    other_bytes += sz
                    other_count += 1

        combined_bytes = orig_bytes + thumb_bytes + selfie_bytes + other_bytes
        file_type_breakdown = [
            {
                "file_type": "Original Images",
                "bytes": orig_bytes,
                "files": orig_count,
                "percent": round((orig_bytes / combined_bytes) * 100, 1) if combined_bytes > 0 else 0.0,
            },
            {
                "file_type": "Thumbnails",
                "bytes": thumb_bytes,
                "files": thumb_count,
                "percent": round((thumb_bytes / combined_bytes) * 100, 1) if combined_bytes > 0 else 0.0,
            },
            {
                "file_type": "Searched Selfies",
                "bytes": selfie_bytes,
                "files": selfie_count,
                "percent": round((selfie_bytes / combined_bytes) * 100, 1) if combined_bytes > 0 else 0.0,
            },
            {
                "file_type": "Watermarks & Avatars",
                "bytes": other_bytes,
                "files": other_count,
                "percent": round((other_bytes / combined_bytes) * 100, 1) if combined_bytes > 0 else 0.0,
            },
        ]

        # Monthly upload trend (last 12 calendar months, zero-filled)
        now = timezone.localtime(timezone.now())
        month_keys = []
        y, m = now.year, now.month
        for _ in range(12):
            month_keys.append((y, m))
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        month_keys.reverse()

        first_y, first_m = month_keys[0]
        twelve_months_start = now.replace(year=first_y, month=first_m, day=1, hour=0, minute=0, second=0, microsecond=0)
        trend_rows = (
            EventPhoto.objects.filter(uploaded_at__gte=twelve_months_start)
            .annotate(month=TruncMonth("uploaded_at"))
            .values("month")
            .annotate(
                bytes=Coalesce(Sum("file_size"), Value(0)),
                files=Count("id"),
            )
        )
        trend_map = {
            (r["month"].year, r["month"].month): (r["bytes"] or 0, r["files"] or 0)
            for r in trend_rows
            if r["month"] is not None
        }
        from datetime import date as _date
        monthly_trend = []
        for yr, mo in month_keys:
            b, f = trend_map.get((yr, mo), (0, 0))
            monthly_trend.append(
                {
                    "month": _date(yr, mo, 1).strftime("%b %Y"),
                    "bytes": b,
                    "files": f,
                }
            )

        # Per-tenant storage aggregation
        events_sq = (
            Event.objects.filter(tenant=OuterRef("pk"))
            .values("tenant")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        photos_sq = (
            EventPhoto.objects.filter(event__tenant=OuterRef("pk"))
            .values("event__tenant")
            .annotate(total=Count("id"))
            .values("total")[:1]
        )
        storage_sq = (
            EventPhoto.objects.filter(event__tenant=OuterRef("pk"))
            .values("event__tenant")
            .annotate(total=Sum("file_size"))
            .values("total")[:1]
        )
        last_upload_sq = (
            EventPhoto.objects.filter(event__tenant=OuterRef("pk"))
            .values("event__tenant")
            .annotate(latest=Max("uploaded_at"))
            .values("latest")[:1]
        )

        all_tenants = list(
            Tenant.objects.annotate(
                events_count=Coalesce(Subquery(events_sq), Value(0)),
                photos_count=Coalesce(Subquery(photos_sq), Value(0)),
                storage_used_bytes=Coalesce(Subquery(storage_sq), Value(0)),
                last_upload_at=Subquery(last_upload_sq),
            ).order_by("-storage_used_bytes", "-photos_count", "name")
        )

        def _serialize_storage_tenant(t: Tenant) -> dict:
            return {
                "id": t.id,
                "code": f"#TNT-{t.id:03d}",
                "name": t.name,
                "email": t.email,
                "is_active": t.is_active,
                "plan": "Free",
                "limit": "Unlimited",
                "events_count": t.events_count or 0,
                "photos_count": t.photos_count or 0,
                "storage_used_bytes": t.storage_used_bytes or 0,
                "last_upload_at": t.last_upload_at.isoformat() if t.last_upload_at else None,
            }

        top_tenants = [_serialize_storage_tenant(t) for t in all_tenants[:5]]

        search = (request.query_params.get("search") or "").strip().lower()
        status_filter = (request.query_params.get("status") or "").strip().lower()

        tenants_list = []
        for t in all_tenants:
            if status_filter == "active" and not t.is_active:
                continue
            if status_filter in ("suspended", "inactive") and t.is_active:
                continue
            serialized = _serialize_storage_tenant(t)
            if search:
                haystack = f"{serialized['code']} {serialized['name']} {serialized['email']}".lower()
                if search not in haystack:
                    continue
            tenants_list.append(serialized)

        return Response(
            {
                "kpis": {
                    "platform_capacity": "Unlimited",
                    "total_storage_bytes": total_storage_bytes,
                    "total_files": total_files,
                    "total_events": total_events,
                    "total_tenants": total_tenants,
                    "active_tenants": active_tenants,
                },
                "breakdown": breakdown,
                "file_type_breakdown": file_type_breakdown,
                "monthly_trend": monthly_trend,
                "top_tenants": top_tenants,
                "count": len(tenants_list),
                "tenants": tenants_list,
            },
            status=status.HTTP_200_OK,
        )


def _serialize_plan(plan: SubscriptionPlan, subscribers_count: int = 0) -> dict:
    return {
        "id": plan.id,
        "slug": plan.slug,
        "name": plan.name,
        "description": plan.description,
        "price_monthly": float(plan.price_monthly),
        "price_yearly": float(plan.price_yearly),
        "currency": plan.currency,
        "storage_limit_mb": plan.storage_limit_mb,
        "album_limit": plan.album_limit,
        "trial_days": plan.trial_days,
        "allow_watermark": plan.allow_watermark,
        "allow_whatsapp": plan.allow_whatsapp,
        "allow_presets": plan.allow_presets,
        "allow_custom_templates": plan.allow_custom_templates,
        "allow_pin_protection": plan.allow_pin_protection,
        "allow_gdrive_import": plan.allow_gdrive_import,
        "is_popular": plan.is_popular,
        "is_active": plan.is_active,
        "sort_order": plan.sort_order,
        "subscribers_count": subscribers_count,
    }


class AdminPlanListCreateAPIView(APIView):
    """
    Super Admin endpoint to list or create dynamic SubscriptionPlans.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        counts = dict(
            StudioSubscription.objects.values("plan_id")
            .annotate(c=Count("id"))
            .values_list("plan_id", "c")
        )
        plans = [
            _serialize_plan(p, counts.get(p.id, 0))
            for p in SubscriptionPlan.objects.all().order_by("sort_order", "id")
        ]
        return Response({"results": plans}, status=status.HTTP_200_OK)

    def post(self, request):
        from django.utils.text import slugify
        data = request.data
        name = (data.get("name") or "").strip()
        if not name:
            return Response({"detail": "Plan name is required."}, status=status.HTTP_400_BAD_REQUEST)

        slug = slugify(data.get("slug") or name)
        if SubscriptionPlan.objects.filter(slug=slug).exists():
            return Response({"detail": f"Plan slug '{slug}' already exists."}, status=status.HTTP_400_BAD_REQUEST)

        plan = SubscriptionPlan.objects.create(
            name=name,
            slug=slug,
            description=(data.get("description") or "").strip(),
            price_monthly=data.get("price_monthly", 0),
            price_yearly=data.get("price_yearly", 0),
            storage_limit_mb=int(data.get("storage_limit_mb", 5120)),
            album_limit=int(data.get("album_limit", 5)),
            trial_days=int(data.get("trial_days", 0)),
            allow_watermark=bool(data.get("allow_watermark", False)),
            allow_whatsapp=bool(data.get("allow_whatsapp", False)),
            allow_presets=bool(data.get("allow_presets", False)),
            allow_custom_templates=bool(data.get("allow_custom_templates", False)),
            allow_pin_protection=bool(data.get("allow_pin_protection", False)),
            allow_gdrive_import=bool(data.get("allow_gdrive_import", True)),
            is_popular=bool(data.get("is_popular", False)),
            is_active=bool(data.get("is_active", True)),
            sort_order=int(data.get("sort_order", 10)),
        )
        return Response(_serialize_plan(plan, 0), status=status.HTTP_201_CREATED)


class AdminPlanDetailAPIView(APIView):
    """
    Super Admin endpoint to update or delete a dynamic SubscriptionPlan.
    """
    permission_classes = [IsSuperAdmin]

    def patch(self, request, pk):
        plan = get_object_or_404(SubscriptionPlan, pk=pk)
        data = request.data
        for field in ("name", "description"):
            if field in data:
                setattr(plan, field, str(data[field] or "").strip())
        for field in ("price_monthly", "price_yearly"):
            if field in data:
                old_val = getattr(plan, field)
                new_val = data[field]
                if str(old_val) != str(new_val):
                    if field == "price_monthly":
                        plan.razorpay_monthly_plan_id = ""
                    else:
                        plan.razorpay_yearly_plan_id = ""
                setattr(plan, field, new_val)
        for field in ("storage_limit_mb", "album_limit", "trial_days", "sort_order"):
            if field in data:
                setattr(plan, field, int(data[field]))
        for field in (
            "allow_watermark",
            "allow_whatsapp",
            "allow_presets",
            "allow_custom_templates",
            "allow_pin_protection",
            "allow_gdrive_import",
            "is_popular",
            "is_active",
        ):
            if field in data:
                raw = data[field]
                setattr(plan, field, raw if isinstance(raw, bool) else str(raw).lower() in ("true", "1", "yes"))
        plan.save()
        count = StudioSubscription.objects.filter(plan=plan).count()
        return Response(_serialize_plan(plan, count), status=status.HTTP_200_OK)

    def delete(self, request, pk):
        plan = get_object_or_404(SubscriptionPlan, pk=pk)
        if StudioSubscription.objects.filter(plan=plan).exists():
            return Response(
                {"detail": "Cannot delete a plan that still has assigned studios. Deactivate it instead."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        plan.delete()
        return Response({"deleted": True}, status=status.HTTP_200_OK)


def _effective_sub_status(sub: StudioSubscription) -> str:
    if sub.status not in ("expired", "cancelled") and not sub.is_active_access:
        return "expired"
    return sub.status


def _serialize_subscription(sub: StudioSubscription, events_count=0, storage_bytes=0) -> dict:
    tenant = sub.tenant
    users = list(tenant.users.all())
    owner = next((u for u in users if u.role == "tenant_admin"), None) or (users[0] if users else None)
    renewal_dt = sub.current_period_end if sub.is_paid else sub.trial_expire_date
    return {
        "id": sub.id,
        "tenant_id": tenant.id,
        "code": f"#TNT-{tenant.id:03d}",
        "studio_name": tenant.name,
        "owner_name": owner.username if owner else tenant.name,
        "owner_email": owner.email if owner else tenant.email,
        "plan_id": sub.plan_id,
        "plan_name": sub.plan.name,
        "plan_slug": sub.plan.slug,
        "status": _effective_sub_status(sub),
        "is_active_access": sub.is_active_access,
        "billing_cycle": sub.billing_cycle,
        "subscribed_price": float(sub.subscribed_price),
        "effective_storage_limit_mb": sub.effective_storage_limit_mb,
        "effective_album_limit": sub.effective_album_limit,
        "custom_storage_limit_mb": sub.custom_storage_limit_mb,
        "custom_album_limit": sub.custom_album_limit,
        "trial_days_remaining": sub.trial_days_remaining,
        "next_renewal": renewal_dt.isoformat() if renewal_dt else None,
        "updated_source": sub.updated_source,
        "updated_by_name": sub.updated_by.username if sub.updated_by else ("System" if sub.updated_source == "system" else "User"),
        "admin_note": sub.admin_note,
        "payment_method_label": sub.payment_method_label,
        "events_count": events_count,
        "storage_used_bytes": storage_bytes,
        "updated_at": sub.updated_at.isoformat(),
    }


class AdminSubscriptionListAPIView(APIView):
    """
    Super Admin endpoint to list all studio subscriptions with audit source (Admin vs User vs System).
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        # Ensure every tenant has a StudioSubscription row
        for t in Tenant.objects.all():
            get_or_create_studio_subscription(t)

        events_map = dict(
            Event.objects.values("tenant_id").annotate(c=Count("id")).values_list("tenant_id", "c")
        )
        storage_map = dict(
            EventPhoto.objects.values("event__tenant_id")
            .annotate(s=Coalesce(Sum("file_size"), Value(0)))
            .values_list("event__tenant_id", "s")
        )

        all_subs = list(
            StudioSubscription.objects.select_related("tenant", "plan", "updated_by")
            .prefetch_related("tenant__users")
            .order_by("-updated_at")
        )

        total_studios = len(all_subs)
        active_paid = sum(1 for s in all_subs if s.is_paid and s.is_active_access and s.status != "cancelled")
        trialing = sum(1 for s in all_subs if not s.is_paid and s.is_active_access and s.status != "cancelled")
        expired_cancelled = sum(1 for s in all_subs if not s.is_active_access or s.status == "cancelled")
        mrr = sum(
            float(s.subscribed_price) / 12.0 if s.billing_cycle == "yearly" else float(s.subscribed_price)
            for s in all_subs
            if s.is_paid and s.is_active_access
        )

        search = (request.query_params.get("search") or "").strip().lower()
        plan_slug = (request.query_params.get("plan") or "").strip().lower()
        status_filter = (request.query_params.get("status") or "").strip().lower()
        source_filter = (request.query_params.get("updated_source") or "").strip().lower()

        filtered = []
        for s in all_subs:
            if plan_slug and s.plan.slug.lower() != plan_slug:
                continue
            if status_filter and _effective_sub_status(s).lower() != status_filter:
                continue
            if source_filter and s.updated_source.lower() != source_filter:
                continue
            item = _serialize_subscription(
                s,
                events_count=events_map.get(s.tenant_id, 0),
                storage_bytes=storage_map.get(s.tenant_id, 0),
            )
            if search:
                haystack = f"{item['code']} {item['studio_name']} {item['owner_name']} {item['owner_email']} {item['plan_name']}".lower()
                if search not in haystack:
                    continue
            filtered.append(item)

        return Response(
            {
                "kpis": {
                    "total_studios": total_studios,
                    "active_paid": active_paid,
                    "trialing": trialing,
                    "expired_cancelled": expired_cancelled,
                    "mrr": round(mrr, 2),
                },
                "count": len(filtered),
                "results": filtered,
            },
            status=status.HTTP_200_OK,
        )


class AdminSubscriptionDetailAPIView(APIView):
    """
    Super Admin endpoint to manually change plan, approve offline payment, extend trial, or cancel.
    Always records updated_source='admin' and updated_by=request.user.
    """
    permission_classes = [IsSuperAdmin]

    def patch(self, request, tenant_id):
        import uuid as _uuid
        tenant = get_object_or_404(Tenant, pk=tenant_id)
        data = request.data
        sub = get_or_create_studio_subscription(tenant)

        if "plan_id" in data and data["plan_id"]:
            plan = get_object_or_404(SubscriptionPlan, pk=data["plan_id"])
            cycle = (data.get("billing_cycle") or "monthly").strip().lower()
            custom_price = data.get("subscribed_price")
            note = (data.get("admin_note") or "Updated by Super Admin").strip()
            sub = activate_studio_subscription(
                tenant=tenant,
                plan=plan,
                billing_cycle=cycle,
                source="admin",
                actor=request.user,
                subscribed_price=custom_price,
                admin_note=note,
                payment_method_label="Admin Assigned",
            )
            if data.get("record_payment") and float(sub.subscribed_price) > 0:
                PaymentTransaction.objects.create(
                    invoice_number=f"INV-ADM-{timezone.now().strftime('%Y%m%d')}-{_uuid.uuid4().hex[:5].upper()}",
                    tenant=tenant,
                    subscription=sub,
                    plan=plan,
                    amount=sub.subscribed_price,
                    currency=plan.currency,
                    billing_cycle=cycle,
                    gateway="manual",
                    method=(data.get("payment_method") or "Manual / Offline").strip(),
                    status="paid",
                    recorded_by=request.user,
                    notes=note,
                )

        update_fields = []
        if "custom_storage_limit_mb" in data:
            val = data["custom_storage_limit_mb"]
            sub.custom_storage_limit_mb = int(val) if val not in (None, "") else None
            update_fields.append("custom_storage_limit_mb")
        if "custom_album_limit" in data:
            val = data["custom_album_limit"]
            sub.custom_album_limit = int(val) if val not in (None, "") else None
            update_fields.append("custom_album_limit")
        if "extend_trial_days" in data and data["extend_trial_days"]:
            extra = int(data["extend_trial_days"])
            sub.trial_duration_days = (sub.trial_duration_days or 7) + extra
            if sub.status == "expired":
                sub.status = "trial"
                update_fields.append("status")
            update_fields.append("trial_duration_days")
        if "status" in data and data["status"] in ("trial", "active", "expiring", "expired", "cancelled"):
            sub.status = data["status"]
            update_fields.append("status")
        if "admin_note" in data and "plan_id" not in data:
            sub.admin_note = str(data["admin_note"] or "")[:255]
            update_fields.append("admin_note")

        if update_fields:
            sub.updated_source = "admin"
            sub.updated_by = request.user
            update_fields.extend(["updated_source", "updated_by", "updated_at"])
            sub.save(update_fields=update_fields)

        sub = StudioSubscription.objects.select_related("tenant", "plan", "updated_by").prefetch_related("tenant__users").get(pk=sub.pk)
        return Response(_serialize_subscription(sub), status=status.HTTP_200_OK)


class AdminPaymentListCreateAPIView(APIView):
    """
    Super Admin endpoint to list all PaymentTransactions (Razorpay + Manual) or record an offline payment.
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        qs = (
            PaymentTransaction.objects.select_related("tenant", "plan", "subscription", "recorded_by")
            .prefetch_related("tenant__users")
            .order_by("-created_at")
        )

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(invoice_number__icontains=search)
                | Q(tenant__name__icontains=search)
                | Q(razorpay_payment_id__icontains=search)
            )
        status_f = (request.query_params.get("status") or "").strip().lower()
        if status_f:
            qs = qs.filter(status=status_f)
        gateway_f = (request.query_params.get("gateway") or "").strip().lower()
        if gateway_f:
            qs = qs.filter(gateway=gateway_f)

        all_txs = list(qs)
        now = timezone.localtime(timezone.now())
        total_revenue = sum(float(t.amount) for t in all_txs if t.status == "paid")
        this_month_revenue = sum(
            float(t.amount)
            for t in all_txs
            if t.status == "paid"
            and timezone.localtime(t.created_at).year == now.year
            and timezone.localtime(t.created_at).month == now.month
        )
        paid_count = sum(1 for t in all_txs if t.status == "paid")
        pending_count = sum(1 for t in all_txs if t.status == "pending")
        failed_count = sum(1 for t in all_txs if t.status == "failed")
        refunded_count = sum(1 for t in all_txs if t.status == "refunded")

        # 6-month revenue chart
        month_keys = []
        y, m = now.year, now.month
        for _ in range(6):
            month_keys.append((y, m))
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        month_keys.reverse()
        from datetime import date as _date
        rev_map = {}
        for t in all_txs:
            if t.status == "paid":
                local_dt = timezone.localtime(t.created_at)
                rev_map[(local_dt.year, local_dt.month)] = rev_map.get((local_dt.year, local_dt.month), 0.0) + float(t.amount)
        revenue_chart = [
            {"month": _date(yr, mo, 1).strftime("%b %Y"), "revenue": round(rev_map.get((yr, mo), 0.0), 2)}
            for yr, mo in month_keys
        ]

        results = []
        for t in all_txs[:200]:
            users = list(t.tenant.users.all())
            owner = next((u for u in users if u.role == "tenant_admin"), None) or (users[0] if users else None)
            sub = t.subscription
            sub_start = sub.current_period_start.isoformat() if (sub and sub.current_period_start) else t.created_at.isoformat()
            sub_end = sub.current_period_end.isoformat() if (sub and sub.current_period_end) else None
            results.append(
                {
                    "id": t.id,
                    "invoice_number": t.invoice_number,
                    "tenant_id": t.tenant_id,
                    "tenant_code": f"#TNT-{t.tenant_id:03d}",
                    "studio_name": t.tenant.name,
                    "owner_name": owner.username if owner else t.tenant.name,
                    "owner_email": owner.email if owner else t.tenant.email,
                    "plan_name": t.plan.name if t.plan else "Custom",
                    "amount": float(t.amount),
                    "currency": t.currency,
                    "billing_cycle": t.billing_cycle,
                    "gateway": t.gateway,
                    "method": t.method or t.gateway.title(),
                    "status": t.status,
                    "razorpay_payment_id": t.razorpay_payment_id,
                    "razorpay_order_id": t.razorpay_order_id,
                    "recorded_by": t.recorded_by.username if t.recorded_by else "System",
                    "notes": t.notes,
                    "subscription_start": sub_start,
                    "next_renewal": sub_end,
                    "created_at": t.created_at.isoformat(),
                }
            )

        return Response(
            {
                "kpis": {
                    "total_revenue": round(total_revenue, 2),
                    "this_month_revenue": round(this_month_revenue, 2),
                    "paid_count": paid_count,
                    "pending_count": pending_count,
                    "failed_count": failed_count,
                    "refunded_count": refunded_count,
                },
                "revenue_chart": revenue_chart,
                "count": len(all_txs),
                "results": results,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        import uuid as _uuid
        data = request.data
        tenant = get_object_or_404(Tenant, pk=data.get("tenant_id"))
        plan = get_object_or_404(SubscriptionPlan, pk=data.get("plan_id"))
        cycle = (data.get("billing_cycle") or "monthly").strip().lower()
        amount = data.get("amount") or (plan.price_yearly if cycle == "yearly" else plan.price_monthly)
        method = (data.get("method") or "Manual / Offline").strip()
        notes = (data.get("notes") or "Recorded by Super Admin").strip()

        sub = activate_studio_subscription(
            tenant=tenant,
            plan=plan,
            billing_cycle=cycle,
            source="admin",
            actor=request.user,
            subscribed_price=amount,
            admin_note=notes,
            payment_method_label=method,
        )
        tx = PaymentTransaction.objects.create(
            invoice_number=f"INV-MAN-{timezone.now().strftime('%Y%m%d')}-{_uuid.uuid4().hex[:5].upper()}",
            tenant=tenant,
            subscription=sub,
            plan=plan,
            amount=amount,
            currency=plan.currency,
            billing_cycle=cycle,
            gateway="manual",
            method=method,
            status="paid",
            recorded_by=request.user,
            notes=notes,
        )
        return Response({"id": tx.id, "invoice_number": tx.invoice_number, "status": "paid"}, status=status.HTTP_201_CREATED)


class AdminPaymentRefundAPIView(APIView):
    """
    Super Admin endpoint to refund a paid transaction (calling Razorpay Refund API if applicable).
    """
    permission_classes = [IsSuperAdmin]

    def post(self, request, pk):
        from .razorpay_provider import refund_razorpay_payment

        tx = get_object_or_404(PaymentTransaction, pk=pk)
        if tx.status != "paid":
            return Response(
                {"detail": f"Cannot refund transaction in '{tx.status}' status."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        reason = (request.data.get("reason") or "Refunded by Super Admin").strip()
        if tx.gateway == "razorpay" and tx.razorpay_payment_id:
            try:
                refund_razorpay_payment(tx.razorpay_payment_id, notes={"reason": reason})
            except Exception as exc:
                return Response(
                    {"detail": f"Razorpay refund failed: {exc}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        tx.status = "refunded"
        tx.notes = f"{tx.notes} | Refunded: {reason}".strip(" |")[:255]
        tx.save(update_fields=["status", "notes"])
        return Response(
            {"id": tx.id, "invoice_number": tx.invoice_number, "status": "refunded"},
            status=status.HTTP_200_OK,
        )


class AdminLeadExportCSVAPIView(APIView):
    """
    Super Admin endpoint to export filtered GuestLeads to UTF-8 BOM CSV (Excel-safe).
    """
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        qs = _filter_admin_leads(request)
        timestamp_str = timezone.localtime(timezone.now()).strftime("%Y%m%d_%H%M")
        event_id = (request.query_params.get("event_id") or "").strip()
        scope = f"event_{event_id}" if event_id.isdigit() else "all"

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="guest_leads_{scope}_{timestamp_str}.csv"'
        response.write("\ufeff")

        writer = csv.writer(response)
        writer.writerow([
            "Event Name",
            "Studio",
            "Name",
            "Phone Number",
            "Email",
            "Age",
            "Matched Photos",
            "WhatsApp Sent",
            "Captured At",
        ])

        for lead in qs.iterator(chunk_size=1000):
            writer.writerow([
                lead.event.name if lead.event else "",
                lead.event.tenant.name if (lead.event and lead.event.tenant) else "",
                lead.name or "",
                lead.phone or "",
                lead.email or "",
                lead.age if lead.age is not None else "",
                lead.matched_count or 0,
                "Yes" if lead.whatsapp_sent else "No",
                timezone.localtime(lead.created_at).strftime("%Y-%m-%d %H:%M"),
            ])

        return response
