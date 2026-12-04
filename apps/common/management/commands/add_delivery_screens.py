"""Set up the Booking and PICKUP & DELIVERY menus.

- Orders module: the Bookings screen (/bookings) is listed here as "Booking"
  (create, confirm, cancel pickup bookings)
- the Delivery module is renamed "PICKUP & DELIVERY" and holds:
  Deliveries, Vehicles, Drivers, Assign drivers and Pickup (assigned bookings to collect)

Safe to run more than once. Every role keeps the access it had: a new screen gets the
view/add/edit/delete rights the role already has on the screen it was split from
(Deliveries for vehicles/drivers/assign drivers, Booking for pickup).

    python manage.py add_delivery_screens
"""
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Role
from apps.administration.models import Module, Screen, ScreenRoleRight
from apps.common.permissions import CACHE_KEY

MODULE_NAME = "PICKUP & DELIVERY"
BOOKING = ("/bookings", "Booking", "/orders")  # path, screen name, screen whose module it belongs to
# (screen name, path, screen whose rights are copied)
NEW_SCREENS = [("Vehicles", "/vehicles", "/deliveries"), ("Drivers", "/drivers", "/deliveries"),
               ("Assign drivers", "/assign-drivers", "/deliveries"), ("Pickup", "/pickups", "/bookings")]
# customers book their own pickups on Booking, but the staff screens are not for them
STAFF_ONLY = {"/pickups", "/assign-drivers", "/vehicles", "/drivers"}


class Command(BaseCommand):
    help = "Set up the Booking (under Orders) and PICKUP & DELIVERY menus."

    @transaction.atomic
    def handle(self, *args, **options):
        deliveries = Screen.objects.filter(ui_path="/deliveries").first()
        if deliveries is None:
            raise CommandError("Screen /deliveries not found – cannot tell which module is Delivery.")
        module = Module.objects.get(pk=deliveries.mod_id)
        if module.mod_name != MODULE_NAME:
            self.stdout.write(f"Renamed module {module.mod_id}: {module.mod_name!r} -> {MODULE_NAME!r}")
            module.mod_name = MODULE_NAME
            module.save(update_fields=["mod_name"])

        path, name, sibling = BOOKING
        booking = Screen.objects.filter(ui_path=path).first()
        orders = Screen.objects.filter(ui_path=sibling).first()
        if booking and orders and (booking.mod_id != orders.mod_id or booking.screen_name != name):
            self.stdout.write(f"Screen {booking.screen_id} {path} is now {name!r} under module {orders.mod_id}")
            booking.mod_id, booking.screen_name = orders.mod_id, name
            booking.save(update_fields=["mod", "screen_name"])

        roles = set()
        customer_roles = set(Role.objects.filter(role_code="CUSTOMER").values_list("role_id", flat=True))
        for name, path, source_path in NEW_SCREENS:
            source = Screen.objects.filter(ui_path=source_path).first()
            screen, created = Screen.objects.get_or_create(
                ui_path=path, defaults={"screen_name": name, "mod_id": module.mod_id, "active": True})
            self.stdout.write(f"{'Created' if created else 'Exists '} screen {screen.screen_id} {path}")
            if path in STAFF_ONLY:
                removed, _ = ScreenRoleRight.objects.filter(screen=screen, role_id__in=customer_roles).delete()
                if removed:
                    self.stdout.write(f"  customer role: no access to {path}")
            for r in ScreenRoleRight.objects.filter(screen=source) if source else []:
                if path in STAFF_ONLY and r.role_id in customer_roles:
                    continue
                roles.add(r.role_id)
                _, made = ScreenRoleRight.objects.get_or_create(
                    role_id=r.role_id, screen=screen,
                    defaults={"can_view": r.can_view, "can_add": r.can_add, "can_edit": r.can_edit,
                              "can_delete": r.can_delete, "active": r.active})
                if made:
                    self.stdout.write(f"  role {r.role_id}: rights copied from {source_path}")
        for role_id in roles | customer_roles:
            cache.delete(CACHE_KEY.format(role_id=role_id))
        self.stdout.write(self.style.SUCCESS("Done. Adjust rights per role under Role screen rights if needed."))
