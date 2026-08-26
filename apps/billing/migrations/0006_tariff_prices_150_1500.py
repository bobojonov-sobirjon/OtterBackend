from decimal import Decimal

from django.db import migrations


def set_prices(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code="monthly").update(price=Decimal("150.00"))
    Tariff.objects.filter(code="yearly").update(price=Decimal("1500.00"))


def revert_prices(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code="monthly").update(price=Decimal("299.00"))
    Tariff.objects.filter(code="yearly").update(price=Decimal("2490.00"))


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0005_promo_days_30"),
    ]

    operations = [
        migrations.RunPython(set_prices, revert_prices),
    ]
