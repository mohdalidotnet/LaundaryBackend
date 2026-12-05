"""Set up Expense / Payment / Receipt entries as sub-items of Accounts.

1. Adds the hand-typed number columns (nullable, so existing rows are untouched):
     daily_expense.receipt_no, daily_payments.receipt_no   – the supplier's bill / receipt number
     daily_receipts.voucher_no                            – the payer's voucher / reference number
   (the system numbers stay as they are: voucher_no on expenses/payments, receipt_no on receipts)
2. Registers the entries screens under Accounts (same module as /accounts):
     /accounts/expenses  "Expense entries"
     /accounts/payments  "Payment entries"
     /accounts/receipts  "Receipt entries"
   so Role screen rights can grant View / Add / Edit / Delete on each. Screens an earlier version
   created under the heads screens (/expense-heads/entries …) are moved here, keeping their rights.
3. Every role keeps the access it had: it gets the rights it already has on /accounts, where the
   entries were managed until now.
4. Registers the new PDF reports (entries and ledgers) through add_report_screens.

Safe to run more than once.

    python manage.py add_account_entries
"""
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.accounts.models import Role
from apps.administration.models import Screen, ScreenRoleRight
from apps.common.permissions import CACHE_KEY, SCREENS_KEY

COLUMNS = [("daily_expense", "receipt_no"), ("daily_payments", "receipt_no"), ("daily_receipts", "voucher_no")]
# (entries screen path, name, path used by an earlier version)
ENTRIES = [("/accounts/expenses", "Expense entries", "/expense-heads/entries"),
           ("/accounts/payments", "Payment entries", "/payment-heads/entries"),
           ("/accounts/receipts", "Receipt entries", "/receipt-heads/entries")]
SOURCE = "/accounts"
NO_ACCOUNTS = ("CUSTOMER", "DRIVER")


class Command(BaseCommand):
    help = "Add Expense/Payment/Receipt entries under Accounts (screens, rights, number columns)."

    @transaction.atomic
    def handle(self, *args, **options):
        with connection.cursor() as cur:
            for table, column in COLUMNS:
                cur.execute(f'ALTER TABLE "{table}" ADD COLUMN IF NOT EXISTS "{column}" text NULL')
                self.stdout.write(f"Column {table}.{column} ready")

        source = Screen.objects.filter(ui_path=SOURCE).first()
        if source is None:
            raise CommandError(f"Screen {SOURCE} not found – cannot tell which module Accounts is in.")
        excluded = set(Role.objects.filter(role_code__in=NO_ACCOUNTS).values_list("role_id", flat=True))
        source_rights = [r for r in ScreenRoleRight.objects.filter(screen=source, active=True)
                         if r.role_id not in excluded]
        for path, name, old_path in ENTRIES:
            screen = Screen.objects.filter(ui_path=path).first()
            old = Screen.objects.filter(ui_path=old_path).first()
            if screen is None and old is not None:
                old.ui_path, old.mod_id = path, source.mod_id
                old.save(update_fields=["ui_path", "mod"])
                screen = old
                self.stdout.write(f"Moved  screen {screen.screen_id} {old_path} -> {path}")
            elif screen is None:
                screen = Screen.objects.create(ui_path=path, screen_name=name, mod_id=source.mod_id, active=True)
                self.stdout.write(f"Created screen {screen.screen_id} {path}")
            else:
                self.stdout.write(f"Exists  screen {screen.screen_id} {path}")
            for r in source_rights:
                if not r.can_view:
                    continue
                _, made = ScreenRoleRight.objects.get_or_create(
                    role_id=r.role_id, screen=screen,
                    defaults={"can_view": True, "can_add": r.can_add, "can_edit": r.can_edit,
                              "can_delete": r.can_delete, "active": True})
                if made:
                    self.stdout.write(f"  role {r.role_id}: rights copied from {SOURCE}")

        cache.delete(SCREENS_KEY)
        for role_id in Role.objects.values_list("role_id", flat=True):
            cache.delete(CACHE_KEY.format(role_id=role_id))
        call_command("add_report_screens", stdout=self.stdout)
        self.stdout.write(self.style.SUCCESS("Done. Adjust entries rights per role under Role screen rights."))
