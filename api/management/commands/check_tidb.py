from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from api.models import Cart, Category, Order, User


class Command(BaseCommand):
    help = "Verifies Django connection, SSL/TLS status, active database, tables, and ORM queries on TiDB Cloud."

    def handle(self, *args, **options):
        db_cfg = settings.DATABASES.get("default", {})
        if db_cfg.get("ENGINE") != "django.db.backends.mysql":
            raise CommandError(
                f"Expected django.db.backends.mysql for TiDB, got {db_cfg.get('ENGINE')}"
            )

        with connection.cursor() as cursor:
            cursor.execute("SELECT VERSION()")
            version = cursor.fetchone()[0]

            cursor.execute("SELECT DATABASE()")
            active_db = cursor.fetchone()[0]

            cursor.execute("SELECT CURRENT_USER()")
            current_user = cursor.fetchone()[0]

            cursor.execute("SHOW STATUS LIKE 'Ssl_cipher'")
            ssl_cipher_row = cursor.fetchone()
            ssl_cipher = ssl_cipher_row[1] if ssl_cipher_row else ""

            cursor.execute("SHOW STATUS LIKE 'Ssl_version'")
            ssl_version_row = cursor.fetchone()
            ssl_version = ssl_version_row[1] if ssl_version_row else ""

            cursor.execute("SHOW TABLES")
            tables = [row[0] for row in cursor.fetchall()]

        expected_db = db_cfg.get("NAME")
        if active_db != expected_db:
            raise CommandError(
                f"Connected database '{active_db}' does not match configured '{expected_db}'."
            )

        if not ssl_cipher:
            raise CommandError("SSL/TLS is NOT active on the TiDB connection.")

        # Verify Django ORM queries
        user_count = User.objects.count()
        category_count = Category.objects.count()
        order_count = Order.objects.count()
        cart_count = Cart.objects.count()

        self.stdout.write(self.style.SUCCESS("TiDB Connection: SUCCESS"))
        self.stdout.write(f"Database: {active_db}")
        self.stdout.write("Database Engine: MySQL-compatible TiDB")
        self.stdout.write(f"Server Version: {version}")
        self.stdout.write(f"Authenticated User: {current_user}")
        self.stdout.write(f"SSL/TLS: VERIFIED ({ssl_version}, {ssl_cipher})")
        self.stdout.write(f"Tables Count: {len(tables)}")
        self.stdout.write(
            f"ORM Query: SUCCESS (Users={user_count}, Categories={category_count}, Orders={order_count}, Carts={cart_count})"
        )
