"""Database changes for the counter features (catalogue icons/order, credit invoices, house-driver commissions,
structured pickup address). Run once on every database **before** deploying the code that uses them.
Safe to run more than once.

    python manage.py add_counter_features
    python manage.py add_counter_features --drop-line-names   # also drop custom_orders_details.item_name/service_name

laundary_item            + show_order int NOT NULL DEFAULT 0 (existing items numbered 10, 20, … by name)
                         + icon text NULL                    (an emoji, or a small data:image/… picture)
                         + dynamic_price boolean NOT NULL DEFAULT false (rate typed on the sale; price list may be 0)
                         + dynamic_sized boolean NOT NULL DEFAULT false (quantity on the sale may have decimals)
service_types            + show_order int NOT NULL DEFAULT 0 (existing services numbered 10, 20, … by name)
admn_customers           + customer_nature text NOT NULL DEFAULT 'NORMAL'  (NORMAL / HOUSE_DRIVER)
                         + zone text NULL
customer_booking         + building_no, street, zone text NULL (pickup address = Building, Street, Zone, Landmark)
customer_collection      + discount_amount numeric(12,2) NOT NULL DEFAULT 0 (discount given with a payment; it
                         lowers the order balance like the amount collected, but is not money received)
custom_orders_delivery   + assigned_date date NULL, assigned_time time NULL (when the delivery was given to a driver)
custom_orders_details    item_name / service_name are no longer written: NOT NULL is dropped
                         (or, with --drop-line-names, the two columns are dropped – names come from the item and
                         service tables)
act_customer_invoices    new: one credit invoice per order sold on credit
act_driver_commissions   new: commission given to a house-driver customer, covering their orders up to an order
Screens                  /customer-collections "Customer collection" and /driver-commissions "House driver
                         commission" under the Collections module; rights copied from /collections
                         (customers and drivers get no access).
"""
from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from apps.accounts.models import Role
from apps.administration.models import Screen, ScreenRoleRight
from apps.common.permissions import CACHE_KEY, SCREENS_KEY

COLUMNS = [
    ("laundary_item", "show_order", "integer NOT NULL DEFAULT 0"),
    ("laundary_item", "icon", "text NULL"),
    ("laundary_item", "dynamic_price", "boolean NOT NULL DEFAULT false"),
    ("laundary_item", "dynamic_sized", "boolean NOT NULL DEFAULT false"),
    ("service_types", "show_order", "integer NOT NULL DEFAULT 0"),
    ("admn_customers", "customer_nature", "text NOT NULL DEFAULT 'NORMAL'"),
    ("admn_customers", "zone", "text NULL"),
    ("customer_booking", "building_no", "text NULL"),
    ("customer_booking", "street", "text NULL"),
    ("customer_booking", "zone", "text NULL"),
    ("customer_collection", "discount_amount", "numeric(12,2) NOT NULL DEFAULT 0"),
    ("custom_orders_delivery", "assigned_date", "date NULL"),
    ("custom_orders_delivery", "assigned_time", "time NULL"),
]

TABLES = [
    """CREATE TABLE IF NOT EXISTS act_customer_invoices (
        invoice_id      bigserial PRIMARY KEY,
        invoice_no      text NOT NULL UNIQUE,
        customer_id     bigint NOT NULL REFERENCES admn_customers(customer_id) ON DELETE RESTRICT,
        order_id        bigint NOT NULL UNIQUE REFERENCES customer_orders(order_id) ON DELETE RESTRICT,
        invoice_date    date NOT NULL,
        due_date        date NULL,
        invoice_amount  numeric(12,2) NOT NULL DEFAULT 0,
        paid_amount     numeric(12,2) NOT NULL DEFAULT 0,
        balance         numeric(12,2) NOT NULL DEFAULT 0,
        status          text NOT NULL DEFAULT 'OPEN',
        notes           text NULL,
        active          boolean NOT NULL DEFAULT true,
        inst_id         bigint NOT NULL,
        tenant_id       bigint NOT NULL,
        created_by      bigint NULL,
        created_at      timestamptz NOT NULL DEFAULT now(),
        updated_at      timestamptz NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_act_customer_invoices_customer ON act_customer_invoices (customer_id, status)",
    """CREATE TABLE IF NOT EXISTS act_driver_commissions (
        commission_id       bigserial PRIMARY KEY,
        voucher_no          text NOT NULL UNIQUE,
        customer_id         bigint NOT NULL REFERENCES admn_customers(customer_id) ON DELETE RESTRICT,
        from_order_id       bigint NOT NULL,
        upto_order_id       bigint NOT NULL,
        order_count         integer NOT NULL,
        order_amount        numeric(12,2) NOT NULL DEFAULT 0,
        commission_percent  numeric(5,2) NULL,
        commission_amount   numeric(12,2) NOT NULL,
        commission_date     date NOT NULL,
        tran_type           text NOT NULL DEFAULT 'CASH',
        tran_ref            text NULL,
        notes               text NULL,
        active              boolean NOT NULL DEFAULT true,
        inst_id             bigint NOT NULL,
        tenant_id           bigint NOT NULL,
        created_by          bigint NULL,
        created_at          timestamptz NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS ix_act_driver_commissions_customer ON act_driver_commissions (customer_id, active)",
]

# (screen name, path, screen whose rights are copied)
NEW_SCREENS = [("Customer collection", "/customer-collections", "/collections"),
               ("House driver commission", "/driver-commissions", "/collections")]
NO_ACCESS_ROLES = ("CUSTOMER", "DRIVER")


class Command(BaseCommand):
    help = "Add the columns, tables and screens of the counter features."

    def add_arguments(self, parser):
        parser.add_argument("--drop-line-names", action="store_true",
                            help="Drop custom_orders_details.item_name and service_name (cannot be undone).")

    @transaction.atomic
    def handle(self, *args, drop_line_names=False, **options):
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM information_schema.columns WHERE table_name='laundary_item' "
                        "AND column_name='show_order'")
            numbering = cur.fetchone() is None
            cur.execute("SELECT 1 FROM information_schema.columns WHERE table_name='service_types' "
                        "AND column_name='show_order'")
            numbering_services = cur.fetchone() is None
            for table, column, ddl in COLUMNS:
                cur.execute(f'ALTER TABLE "{table}" ADD COLUMN IF NOT EXISTS "{column}" {ddl}')
                self.stdout.write(f"Column {table}.{column} ready")
            # deliveries given to a driver before assigned_date/time existed: use when they were created (local time)
            cur.execute("""UPDATE custom_orders_delivery
                           SET assigned_date = (created_at AT TIME ZONE %s)::date,
                               assigned_time = date_trunc('second', (created_at AT TIME ZONE %s)::time)
                           WHERE driver_id IS NOT NULL AND assigned_date IS NULL""",
                        [settings.TIME_ZONE, settings.TIME_ZONE])
            if cur.rowcount:
                self.stdout.write(f"Assigned date/time filled for {cur.rowcount} earlier driver deliveries (from created_at)")
            if numbering:
                cur.execute("""UPDATE laundary_item i SET show_order = n.rn * 10 FROM (
                                 SELECT item_id, row_number() OVER (PARTITION BY tenant_id ORDER BY item_name) rn
                                 FROM laundary_item) n WHERE n.item_id = i.item_id""")
                self.stdout.write("Existing items numbered by name (show_order 10, 20, …)")
            if numbering_services:
                cur.execute("""UPDATE service_types s SET show_order = n.rn * 10 FROM (
                                 SELECT service_type_id, row_number() OVER (PARTITION BY tenant_id
                                                                            ORDER BY service_type_name) rn
                                 FROM service_types) n WHERE n.service_type_id = s.service_type_id""")
                self.stdout.write("Existing service types numbered by name (show_order 10, 20, …)")

            for column in ("item_name", "service_name"):
                cur.execute("SELECT 1 FROM information_schema.columns WHERE table_name='custom_orders_details' "
                            "AND column_name=%s", [column])
                if cur.fetchone() is None:
                    continue
                if drop_line_names:
                    cur.execute(f'ALTER TABLE custom_orders_details DROP COLUMN "{column}"')
                    self.stdout.write(f"Dropped custom_orders_details.{column}")
                else:
                    cur.execute(f'ALTER TABLE custom_orders_details ALTER COLUMN "{column}" DROP NOT NULL')
                    self.stdout.write(f"custom_orders_details.{column} is now optional (no longer written)")

            for sql in TABLES:
                cur.execute(sql)
            self.stdout.write("Tables act_customer_invoices and act_driver_commissions ready")

        self._screens()
        cache.delete(SCREENS_KEY)
        self.stdout.write(self.style.SUCCESS("Counter features ready."))

    def _screens(self):
        blocked = set(Role.objects.filter(role_code__in=NO_ACCESS_ROLES).values_list("role_id", flat=True))
        roles = set(blocked)
        for name, path, source_path in NEW_SCREENS:
            source = Screen.objects.filter(ui_path=source_path).first()
            if source is None:
                self.stdout.write(self.style.WARNING(f"Screen {source_path} not found – {path} not created"))
                continue
            screen, created = Screen.objects.get_or_create(
                ui_path=path, defaults={"screen_name": name, "mod_id": source.mod_id, "active": True})
            self.stdout.write(f"{'Created' if created else 'Exists '} screen {screen.screen_id} {path}")
            for r in ScreenRoleRight.objects.filter(screen=source):
                if r.role_id in blocked:
                    continue
                roles.add(r.role_id)
                _, made = ScreenRoleRight.objects.get_or_create(
                    role_id=r.role_id, screen=screen,
                    defaults={"can_view": r.can_view, "can_add": r.can_add, "can_edit": r.can_edit,
                              "can_delete": r.can_delete, "active": r.active})
                if made:
                    self.stdout.write(f"  role {r.role_id}: rights copied from {source_path}")
        for role_id in roles:
            cache.delete(CACHE_KEY.format(role_id=role_id))
