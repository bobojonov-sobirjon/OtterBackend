from django.db import migrations


def set_promo_30(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code__in=["monthly", "yearly"]).update(promo_days=30)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0008_subscription_promo_used"),
    ]

    operations = [
        migrations.RunPython(set_promo_30, noop_reverse),
    ]
