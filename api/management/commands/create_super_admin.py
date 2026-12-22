import secrets
import string
from django.core.management.base import BaseCommand
from api.models import User


def _generate_strong_password(length: int = 16) -> str:
    upper = string.ascii_uppercase
    lower = string.ascii_lowercase
    digits = string.digits
    symbols = "!@#$%^&*-_"
    pool = upper + lower + digits + symbols
    chars = [
        secrets.choice(upper),
        secrets.choice(lower),
        secrets.choice(digits),
        secrets.choice(symbols),
    ] + [secrets.choice(pool) for _ in range(length - 4)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


class Command(BaseCommand):
    help = "Idempotently creates the Super Admin account (admin@bookmyorder.com) in TiDB."

    def add_arguments(self, parser):
        parser.add_argument(
            "--email",
            default="admin@bookmyorder.com",
            help="Super admin email address.",
        )

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        existing = User.objects.filter(email__iexact=email).first()
        if existing is not None:
            self.stdout.write(
                self.style.WARNING(
                    f"ALREADY_EXISTS: email={existing.email}, id={existing.id}, "
                    f"is_staff={existing.is_staff}, is_superuser={existing.is_superuser}, is_active={existing.is_active}"
                )
            )
            return

        password = _generate_strong_password(16)
        admin_user = User.objects.create_superuser(
            email=email,
            full_name="BookMyOrder Super Admin",
            contact="9999999999",
            password=password,
        )
        admin_user.is_active = True
        admin_user.is_staff = True
        admin_user.is_superuser = True
        admin_user.save()

        self.stdout.write(
            self.style.SUCCESS(
                f"CREATED: email={admin_user.email}, id={admin_user.id}, "
                f"is_staff={admin_user.is_staff}, is_superuser={admin_user.is_superuser}, is_active={admin_user.is_active}"
            )
        )
        self.stdout.write(f"GENERATED_PASSWORD: {password}")
