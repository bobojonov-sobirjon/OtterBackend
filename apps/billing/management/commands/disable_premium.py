from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from apps.billing.services import revoke_premium


class Command(BaseCommand):
    help = "Hard-disable Premium for one or more users by email (clears dates + free bottom_tabs)."

    def add_arguments(self, parser):
        parser.add_argument(
            "emails",
            nargs="+",
            help="User emails, e.g. nab1985@mail.ru",
        )

    def handle(self, *args, **options):
        User = get_user_model()
        for email in options["emails"]:
            user = User.objects.filter(email__iexact=email).first()
            if not user:
                self.stderr.write(self.style.ERROR(f"MISSING {email}"))
                continue
            sub = revoke_premium(user)
            self.stdout.write(
                self.style.SUCCESS(
                    f"{email}: status={sub.status} is_premium_now={sub.is_premium_now} "
                    f"premium_until={sub.premium_until}"
                )
            )
