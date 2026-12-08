"""Read-only check that every Django model matches the live PostgreSQL schema.

    python manage.py verify_schema

Reports missing tables/columns, nullability and type mismatches. Never writes anything.
"""
from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import connection

LOCAL_APPS = ("accounts", "administration", "customers", "operations")

TYPE_MAP = {
    "BigAutoField": "bigint", "BigIntegerField": "bigint", "IntegerField": "integer",
    "TextField": "text", "BooleanField": "boolean", "DateField": "date", "TimeField": "time without time zone",
    "DateTimeField": "timestamp with time zone", "DecimalField": "numeric",
    "ForeignKey": "bigint", "OneToOneField": "bigint",
}


# columns kept in the database but no longer used (add_counter_features --drop-line-names removes them)
RETIRED = {"custom_orders_details": {"item_name", "service_name"}}


class Command(BaseCommand):
    help = "Compare Django models with the live database schema (read-only)."

    def handle(self, *args, **options):
        with connection.cursor() as cur:
            cur.execute("""SELECT table_name, column_name, data_type, is_nullable, numeric_precision, numeric_scale
                           FROM information_schema.columns WHERE table_schema = 'public'""")
            live = {}
            for table, col, dtype, nullable, prec, scale in cur.fetchall():
                live.setdefault(table, {})[col] = (dtype, nullable == "YES", prec, scale)

        problems, checked = [], 0
        mapped_tables = set()
        for label in LOCAL_APPS:
            for model in apps.get_app_config(label).get_models():
                table = model._meta.db_table
                mapped_tables.add(table)
                if table not in live:
                    problems.append(f"{table}: table missing in database")
                    continue
                model_cols = set()
                for f in model._meta.concrete_fields:
                    col = f.column
                    model_cols.add(col)
                    checked += 1
                    if col not in live[table]:
                        problems.append(f"{table}.{col}: column missing in database")
                        continue
                    dtype, nullable, prec, scale = live[table][col]
                    expected = TYPE_MAP.get(f.get_internal_type())
                    if expected and expected != dtype:
                        problems.append(f"{table}.{col}: model {f.get_internal_type()} vs db {dtype}")
                    if f.get_internal_type() == "DecimalField" and (f.max_digits, f.decimal_places) != (prec, scale):
                        problems.append(f"{table}.{col}: numeric({f.max_digits},{f.decimal_places}) vs ({prec},{scale})")
                    if nullable != f.null and not f.primary_key:
                        problems.append(f"{table}.{col}: null={f.null} but db nullable={nullable}")
                for col in set(live[table]) - model_cols - RETIRED.get(table, set()):
                    problems.append(f"{table}.{col}: column not mapped in model")
        unmapped = sorted(set(live) - mapped_tables - {"__EFMigrationsHistory", "django_migrations"})
        for t in unmapped:
            problems.append(f"{t}: table has no Django model")

        self.stdout.write(f"Checked {len(mapped_tables)} tables / {checked} columns.")
        if problems:
            for p in problems:
                self.stdout.write(self.style.WARNING("  - " + p))
            self.stdout.write(self.style.ERROR(f"{len(problems)} mismatch(es)."))
        else:
            self.stdout.write(self.style.SUCCESS("All models match the database schema."))
