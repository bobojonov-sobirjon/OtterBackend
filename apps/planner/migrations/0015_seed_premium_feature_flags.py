from django.db import migrations


FEATURES = [
    {
        "key": "calendar",
        "title": "Календарь",
        "is_premium": True,
        "is_enabled": True,
    },
    {
        "key": "matrix",
        "title": "Матрица Эйзенхауэра",
        "is_premium": True,
        "is_enabled": True,
    },
    {
        "key": "pomodoro",
        "title": "Помодоро",
        "is_premium": True,
        "is_enabled": True,
    },
]


def seed_features(apps, schema_editor):
    PremiumFeatureFlag = apps.get_model("planner", "PremiumFeatureFlag")
    for item in FEATURES:
        PremiumFeatureFlag.objects.update_or_create(
            key=item["key"],
            defaults={
                "title": item["title"],
                "is_premium": item["is_premium"],
                "is_enabled": item["is_enabled"],
            },
        )


def unseed_features(apps, schema_editor):
    PremiumFeatureFlag = apps.get_model("planner", "PremiumFeatureFlag")
    PremiumFeatureFlag.objects.filter(key__in=[f["key"] for f in FEATURES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("planner", "0014_application_settings"),
    ]

    operations = [
        migrations.RunPython(seed_features, unseed_features),
    ]
