from django.db import migrations, models


def backfill_promo_used(apps, schema_editor):
    """Кто уже брал trial (promo_until был) — повторно нельзя."""
    Subscription = apps.get_model("billing", "Subscription")
    Subscription.objects.filter(promo_until__isnull=False).update(promo_used=True)
    Subscription.objects.filter(status="trial").update(promo_used=True)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0007_disable_lifetime_tariff"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscription",
            name="promo_used",
            field=models.BooleanField(
                default=False,
                help_text="Один раз за аккаунт. После пробного периода повторно не выдаётся.",
                verbose_name="Промо уже использовано",
            ),
        ),
        migrations.RunPython(backfill_promo_used, noop_reverse),
    ]
