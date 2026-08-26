from django.db import migrations


def set_promo_30(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code__in=["monthly", "yearly"]).update(promo_days=30)


def revert_promo_7(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code__in=["monthly", "yearly"]).update(promo_days=7)


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0004_rustore_android"),
    ]

    operations = [
        migrations.RunPython(set_promo_30, revert_promo_7),
    ]
