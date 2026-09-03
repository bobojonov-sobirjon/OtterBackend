from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("planner", "0015_seed_premium_feature_flags"),
    ]

    operations = [
        migrations.AddField(
            model_name="task",
            name="repeat_weekdays",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text="Пусто / null = обычное еженедельное повторение. Пример Пн–Пт: [1,2,3,4,5].",
                null=True,
                verbose_name="Дни недели повтора (ISO 1=Пн … 7=Вс)",
            ),
        ),
    ]
