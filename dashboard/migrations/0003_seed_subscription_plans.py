from django.db import migrations
from django.utils import timezone


def seed_plans(apps, schema_editor):
    SubscriptionPlan = apps.get_model("dashboard", "SubscriptionPlan")
    StudioSubscription = apps.get_model("dashboard", "StudioSubscription")
    Tenant = apps.get_model("authentication", "Tenant")

    plans_spec = [
        {
            "slug": "free",
            "name": "Free (7-Day Trial)",
            "description": "7-day full-feature trial to experience Photona AI face search, custom watermarks, WhatsApp delivery & presets.",
            "price_monthly": 0,
            "price_yearly": 0,
            "storage_limit_mb": 5 * 1024,  # 5 GB
            "album_limit": 5,
            "trial_days": 7,
            "allow_watermark": True,
            "allow_whatsapp": True,
            "allow_presets": True,
            "allow_custom_templates": True,
            "allow_pin_protection": True,
            "allow_gdrive_import": True,
            "is_popular": False,
            "is_active": True,
            "sort_order": 1,
        },
        {
            "slug": "basic",
            "name": "Basic",
            "description": "Ideal for solo photographers & freelancers getting started with AI face galleries.",
            "price_monthly": 999,
            "price_yearly": 9990,
            "storage_limit_mb": 50 * 1024,  # 50 GB
            "album_limit": 10,
            "trial_days": 0,
            "allow_watermark": False,
            "allow_whatsapp": False,
            "allow_presets": False,
            "allow_custom_templates": False,
            "allow_pin_protection": False,
            "allow_gdrive_import": True,
            "is_popular": False,
            "is_active": True,
            "sort_order": 2,
        },
        {
            "slug": "pro",
            "name": "Pro",
            "description": "Most popular for growing wedding & event studios with custom watermarks, WhatsApp & presets.",
            "price_monthly": 1999,
            "price_yearly": 19990,
            "storage_limit_mb": 250 * 1024,  # 250 GB
            "album_limit": 50,
            "trial_days": 0,
            "allow_watermark": True,
            "allow_whatsapp": True,
            "allow_presets": True,
            "allow_custom_templates": True,
            "allow_pin_protection": True,
            "allow_gdrive_import": True,
            "is_popular": True,
            "is_active": True,
            "sort_order": 3,
        },
        {
            "slug": "business",
            "name": "Business",
            "description": "Built for high-volume studios & agencies needing unlimited events and 1 TB storage.",
            "price_monthly": 3999,
            "price_yearly": 39990,
            "storage_limit_mb": 1024 * 1024,  # 1 TB
            "album_limit": 0,  # Unlimited
            "trial_days": 0,
            "allow_watermark": True,
            "allow_whatsapp": True,
            "allow_presets": True,
            "allow_custom_templates": True,
            "allow_pin_protection": True,
            "allow_gdrive_import": True,
            "is_popular": False,
            "is_active": True,
            "sort_order": 4,
        },
    ]

    free_plan = None
    for spec in plans_spec:
        plan, _ = SubscriptionPlan.objects.update_or_create(
            slug=spec["slug"],
            defaults=spec,
        )
        if spec["slug"] == "free":
            free_plan = plan

    if free_plan:
        now = timezone.now()
        for tenant in Tenant.objects.all():
            if not StudioSubscription.objects.filter(tenant=tenant).exists():
                StudioSubscription.objects.create(
                    tenant=tenant,
                    plan=free_plan,
                    status="trial",
                    billing_cycle="trial",
                    subscribed_price=0,
                    trial_start_date=tenant.created_at or now,
                    trial_duration_days=7,
                    is_paid=False,
                    updated_source="system",
                )


def unseed_plans(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("dashboard", "0002_subscriptionplan_studiosubscription_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_plans, unseed_plans),
    ]
