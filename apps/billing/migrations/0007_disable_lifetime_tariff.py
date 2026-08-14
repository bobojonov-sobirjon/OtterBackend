from decimal import Decimal

from django.db import migrations


def apply_tariff_changes(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code="monthly").update(price=Decimal("150.00"), promo_days=30)
    Tariff.objects.filter(code="yearly").update(price=Decimal("1500.00"), promo_days=30)
    # Soft-disable: do not hard-delete (FK from payments/subscriptions).
    Tariff.objects.filter(code="lifetime").update(is_active=False)


def revert_tariff_changes(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code="monthly").update(price=Decimal("299.00"))
    Tariff.objects.filter(code="yearly").update(price=Decimal("2490.00"))
    Tariff.objects.filter(code="lifetime").update(is_active=True)


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0006_tariff_prices_150_1500"),
    ]

    operations = [
        migrations.RunPython(apply_tariff_changes, revert_tariff_changes),
    ]
