from datetime import datetime

from django.db import transaction
from django.utils import timezone

from apps.common.audit import write_audit
from apps.common.constants import BookingStatus
from apps.common.exceptions import BusinessRuleError

from .models import BookingStatusHistory


def add_booking_history(booking, status, user, note=None):
    BookingStatusHistory.objects.create(booking=booking, status=status, changed_by=user.user_id,
                                        changed_at=timezone.now(), note=note)


GIVEN_BY = "Given by: "


def pickup_note(given_by, notes):
    """History note of a pickup: first line names who handed over the clothes, then the notes."""
    lines = [f"{GIVEN_BY}{given_by.strip()}"] if given_by and given_by.strip() else []
    if notes and notes.strip():
        lines.append(notes.strip())
    return "\n".join(lines) or None


def parse_pickup_note(note):
    """(given_by, notes) from a pickup history note."""
    if not note:
        return None, None
    first, _, rest = note.partition("\n")
    if first.startswith(GIVEN_BY):
        return first[len(GIVEN_BY):] or None, rest or None
    return None, note


@transaction.atomic
def change_booking_status(booking, user, status, note=None, driver=None, vehicle=None,
                          assigned_date=None, assigned_time=None, collected_on=None, collected_time=None,
                          given_by=None):
    """REQUESTED -> CONFIRMED -> ASSIGNED -> PICKED_UP, or CANCELLED from any open state."""
    allowed = BookingStatus.TRANSITIONS.get(booking.status, set())
    if status not in allowed:
        raise BusinessRuleError(f"Cannot change booking from {booking.status} to {status}.")
    if user.is_customer and status != BookingStatus.CANCELLED:
        raise BusinessRuleError("Customers can only cancel their bookings.")
    if user.is_driver and status not in (BookingStatus.PICKED_UP,):
        raise BusinessRuleError("Drivers can only mark bookings as picked up.")

    now = timezone.localtime()
    if status == BookingStatus.ASSIGNED:
        if driver is None:
            raise BusinessRuleError("Select a driver to assign the pickup.")
        if driver.tenant_id != booking.tenant_id or (vehicle and vehicle.tenant_id != booking.tenant_id):
            raise BusinessRuleError("Driver/vehicle belongs to another tenant.")
        booking.assigned_driver = driver
        booking.assigned_vehicle = vehicle
        booking.assigned_date = assigned_date or now.date()
        booking.assigned_time = assigned_time or now.time().replace(microsecond=0)
        note = note or driver.driver_name
    elif status == BookingStatus.PICKED_UP:
        on = collected_on or now.date()
        at = (collected_time or now.time()).replace(microsecond=0)
        # date/time are as the user entered them (their own clock), so no "future" check against the
        # server clock, whose time zone can differ; the pickup just cannot be before the booking date
        when = timezone.make_aware(datetime.combine(on, at), timezone.get_current_timezone())
        if on < booking.booking_date:
            raise BusinessRuleError(
                f"Pickup date cannot be before the booking date ({booking.booking_date.strftime('%d/%m/%Y')}).")
        booking.collected_by = user.user_id
        booking.collected_date = when
        booking.collected_on = on
        booking.collected_time = at
        note = pickup_note(given_by, note)

    booking.status = status
    booking.updated_at = now
    booking.save()
    add_booking_history(booking, status, user, note)
    write_audit(user, "STATUS", "booking", booking.booking_id, status, tenant_id=booking.tenant_id,
                inst_id=booking.inst_id)
    return booking
