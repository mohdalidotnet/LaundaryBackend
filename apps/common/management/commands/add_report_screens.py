"""Register Analytics (/reports) and each PDF report as its own screen, so role rights can
grant them one by one under Role screen rights.

- /reports is shown as "Analytics" (the on-screen charts)
- each PDF report gets a sub-screen /reports/<code> in the same module, e.g. /reports/collections

Safe to run more than once. Every role keeps the access it had: a new sub-screen gets the
view right the role already has on /reports (add/edit/delete do not apply to reports).
Customers and drivers get no report sub-screens.

    python manage.py add_report_screens
"""
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Role
from apps.administration.models import Screen, ScreenRoleRight
from apps.common.permissions import CACHE_KEY
from apps.operations.reports.definitions import REPORTS

PARENT_PATH = "/reports"
PARENT_NAME = "Analytics"
# menu titles, same as the frontend's PDF_REPORTS
TITLES = {"summary": "Daily summary", "collections": "Collection report", "purchases": "Purchase report",
          "orders": "Orders report", "bookings": "Bookings report", "order-status": "Order status",
          "expenses": "Expense report", "payments": "Payment report", "receipts": "Receipt report",
          "supplier-ledger": "Supplier ledger", "customer-ledger": "Customer ledger"}
NO_REPORTS = ("CUSTOMER", "DRIVER")


class Command(BaseCommand):
    help = "Add Analytics sub-screens (one per PDF report) so their rights can be set per role."

    @transaction.atomic
    def handle(self, *args, **options):
        parent = Screen.objects.filter(ui_path=PARENT_PATH).first()
        if parent is None:
            raise CommandError(f"Screen {PARENT_PATH} not found – cannot tell which module Analytics is in.")
        if parent.screen_name != PARENT_NAME:
            self.stdout.write(f"Screen {parent.screen_id} {PARENT_PATH}: {parent.screen_name!r} -> {PARENT_NAME!r}")
            parent.screen_name = PARENT_NAME
            parent.save(update_fields=["screen_name"])

        excluded = set(Role.objects.filter(role_code__in=NO_REPORTS).values_list("role_id", flat=True))
        parent_rights = [r for r in ScreenRoleRight.objects.filter(screen=parent) if r.role_id not in excluded]
        for code, report in REPORTS.items():
            path = f"{PARENT_PATH}/{code}"
            screen, created = Screen.objects.get_or_create(
                ui_path=path, defaults={"screen_name": TITLES.get(code, report.title), "mod_id": parent.mod_id,
                                        "active": True})
            self.stdout.write(f"{'Created' if created else 'Exists '} screen {screen.screen_id} {path}")
            for r in parent_rights:
                _, made = ScreenRoleRight.objects.get_or_create(
                    role_id=r.role_id, screen=screen,
                    defaults={"can_view": r.can_view, "can_add": False, "can_edit": False, "can_delete": False,
                              "active": r.active})
                if made:
                    self.stdout.write(f"  role {r.role_id}: view right copied from {PARENT_PATH}")
        for role_id in Role.objects.values_list("role_id", flat=True):
            cache.delete(CACHE_KEY.format(role_id=role_id))
        self.stdout.write(self.style.SUCCESS("Done. Adjust Analytics sub-items per role under Role screen rights."))
