import os
import runpy
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction
from django.test import SimpleTestCase, TransactionTestCase


class SettingsTests(SimpleTestCase):
    def test_required_environment(self):
        for name in (
            "DJANGO_SECRET_KEY",
            "DB_NAME",
            "DB_USER",
            "DB_PASSWORD",
            "DB_HOST",
            "DB_PORT",
        ):
            with self.subTest(name=name), patch.dict(os.environ):
                os.environ.pop(name, None)
                with self.assertRaisesRegex(ImproperlyConfigured, name):
                    runpy.run_path(str(Path(__file__).with_name("settings.py")))


class PostgreSQLTests(TransactionTestCase):
    def test_server_and_rollback(self):
        self.assertEqual(connection.vendor, "postgresql")
        with connection.cursor() as cursor:
            cursor.execute("SELECT version(), current_setting('is_superuser')")
            version, superuser = cursor.fetchone()
            self.assertTrue(version.startswith("PostgreSQL "))
            self.assertEqual(superuser, "off")

            cursor.execute("CREATE TEMP TABLE rollback_probe (value integer)")
            try:
                with transaction.atomic():
                    cursor.execute("INSERT INTO rollback_probe VALUES (42)")
                    cursor.execute("SELECT value FROM rollback_probe")
                    self.assertEqual(cursor.fetchall(), [(42,)])
                    transaction.set_rollback(True)

                cursor.execute("SELECT count(*) FROM rollback_probe")
                self.assertEqual(cursor.fetchone(), (0,))
            finally:
                cursor.execute("DROP TABLE pg_temp.rollback_probe")
