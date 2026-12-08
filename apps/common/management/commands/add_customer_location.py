"""Add the map location of a customer's address.

Adds two nullable columns to admn_customers (existing rows are untouched):
    latitude   numeric(10,7)
    longitude  numeric(10,7)
The POS fills them from the device GPS ("Use my location") or a pasted Google Maps link, and drivers
open the pin in Maps for pickups and deliveries.

Run once on every database before deploying the code that reads these columns. Safe to run more than once.

    python manage.py add_customer_location
"""
from django.core.management.base import BaseCommand
from django.db import connection, transaction

COLUMNS = ("latitude", "longitude")


class Command(BaseCommand):
    help = "Add latitude/longitude columns to admn_customers."

    @transaction.atomic
    def handle(self, *args, **options):
        with connection.cursor() as cur:
            for column in COLUMNS:
                cur.execute(f'ALTER TABLE "admn_customers" ADD COLUMN IF NOT EXISTS "{column}" numeric(10,7) NULL')
                self.stdout.write(f"Column admn_customers.{column} ready")
        self.stdout.write(self.style.SUCCESS("Customer location columns ready."))
