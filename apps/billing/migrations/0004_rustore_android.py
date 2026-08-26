from django.db import migrations, models


def seed_rustore_product_ids(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    mapping = {
        "monthly": "otter_month",
        "yearly": "otter_year",
    }
    for code, product_id in mapping.items():
        Tariff.objects.filter(code=code).update(rustore_product_id=product_id)


def unseed_rustore_product_ids(apps, schema_editor):
    Tariff = apps.get_model("billing", "Tariff")
    Tariff.objects.filter(code__in=["monthly", "yearly"]).update(rustore_product_id="")


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0003_payment_channel"),
    ]

    operations = [
        migrations.AddField(
            model_name="tariff",
            name="rustore_product_id",
            field=models.SlugField(
                blank=True,
                default="",
                help_text="Код подписки в RuStore Console (например otter_month). Пусто = не продаётся в RuStore.",
                max_length=80,
                verbose_name="RuStore productId",
            ),
        ),
        migrations.AddField(
            model_name="subscription",
            name="provider",
            field=models.CharField(
                blank=True,
                choices=[("", "—"), ("robokassa", "Robokassa"), ("rustore", "RuStore")],
                default="",
                help_text="Откуда активирован текущий платный премиум. Промо может быть без провайдера.",
                max_length=20,
                verbose_name="Провайдер оплаты",
            ),
        ),
        migrations.AddField(
            model_name="subscription",
            name="rustore_order_id",
            field=models.CharField(
                blank=True, default="", max_length=128, verbose_name="RuStore orderId"
            ),
        ),
        migrations.AddField(
            model_name="subscription",
            name="rustore_package_name",
            field=models.CharField(
                blank=True, default="", max_length=255, verbose_name="RuStore packageName"
            ),
        ),
        migrations.AddField(
            model_name="subscription",
            name="rustore_purchase_id",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                help_text="UUID покупки RuStore Pay SDK.",
                max_length=64,
                verbose_name="RuStore purchaseId",
            ),
        ),
        migrations.AddField(
            model_name="payment",
            name="provider",
            field=models.CharField(
                choices=[("robokassa", "Robokassa"), ("rustore", "RuStore")],
                db_index=True,
                default="robokassa",
                max_length=20,
                verbose_name="Провайдер",
            ),
        ),
        migrations.AddField(
            model_name="payment",
            name="rustore_order_id",
            field=models.CharField(
                blank=True, default="", max_length=128, verbose_name="RuStore orderId"
            ),
        ),
        migrations.AddField(
            model_name="payment",
            name="rustore_purchase_id",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                max_length=64,
                verbose_name="RuStore purchaseId",
            ),
        ),
        migrations.AlterField(
            model_name="payment",
            name="channel",
            field=models.CharField(
                choices=[
                    ("web", "Web / Desktop"),
                    ("mobile_sdk", "Mobile SDK (Robokassa)"),
                    ("rustore", "RuStore (Android)"),
                ],
                default="web",
                max_length=20,
                verbose_name="Канал",
            ),
        ),
        migrations.AlterField(
            model_name="payment",
            name="raw_result",
            field=models.JSONField(blank=True, default=dict, verbose_name="Ответ провайдера"),
        ),
        migrations.RunPython(seed_rustore_product_ids, unseed_rustore_product_ids),
    ]
