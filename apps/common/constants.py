"""Domain constants observed in the existing data."""


class Roles:
    SUPER_ADMIN = "SUPER_ADMIN"
    TENANT_ADMIN = "TENANT_ADMIN"
    BRANCH_MANAGER = "BRANCH_MANAGER"
    COUNTER_STAFF = "COUNTER_STAFF"
    DRIVER = "DRIVER"
    CUSTOMER = "CUSTOMER"

    # Lower rank = more privilege. Users may only assign roles ranked below their own.
    RANK = {SUPER_ADMIN: 1, TENANT_ADMIN: 2, BRANCH_MANAGER: 3, COUNTER_STAFF: 4, DRIVER: 5, CUSTOMER: 6}


class OrderStatus:
    COLLECTED_TAGGED = "COLLECTED_TAGGED"
    RECEIVED = "RECEIVED"  # legacy initial state found in seed data
    WASHING = "WASHING"
    IRONING = "IRONING"
    READY_TO_DELIVER = "READY_TO_DELIVER"
    PAYMENTS_DONE = "PAYMENTS_DONE"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"

    FLOW = [COLLECTED_TAGGED, WASHING, IRONING, READY_TO_DELIVER, PAYMENTS_DONE, DELIVERED]
    CLOSED = {DELIVERED, CANCELLED}
    ALL = [COLLECTED_TAGGED, RECEIVED, WASHING, IRONING, READY_TO_DELIVER, PAYMENTS_DONE, DELIVERED, CANCELLED]

    @classmethod
    def position(cls, status):
        if status == cls.RECEIVED:
            return 0
        return cls.FLOW.index(status) if status in cls.FLOW else -1


class PaymentStatus:
    UNPAID = "UNPAID"
    PARTIAL = "PARTIAL"
    PAID = "PAID"


class BookingStatus:
    REQUESTED = "REQUESTED"
    CONFIRMED = "CONFIRMED"
    ASSIGNED = "ASSIGNED"
    PICKED_UP = "PICKED_UP"
    CANCELLED = "CANCELLED"

    ALL = [REQUESTED, CONFIRMED, ASSIGNED, PICKED_UP, CANCELLED]
    TRANSITIONS = {
        REQUESTED: {CONFIRMED, ASSIGNED, CANCELLED},
        CONFIRMED: {ASSIGNED, CANCELLED},
        ASSIGNED: {ASSIGNED, PICKED_UP, CANCELLED},
        PICKED_UP: set(),
        CANCELLED: set(),
    }


class DeliveryStatus:
    PENDING = "PENDING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    ALL = [PENDING, OUT_FOR_DELIVERY, DELIVERED, FAILED]


# Payment modes offered on every entry screen. CREDIT = not paid now (a credit sale, or an expense on account);
# it is never a mode for money actually received against an order (see PAYMENT_MODES).
TRAN_TYPES = ["CASH", "CARD", "FARWAN", "CHEQUE", "CREDIT"]
CREDIT = "CREDIT"
PAYMENT_MODES = [t for t in TRAN_TYPES if t != CREDIT]
# modes found in older data (no longer offered on entry screens), still filterable in reports
LEGACY_TRAN_TYPES = ["UPI", "BANK"]


class CustomerNature:
    NORMAL = "NORMAL"
    HOUSE_DRIVER = "HOUSE_DRIVER"
    ALL = [NORMAL, HOUSE_DRIVER]


class InvoiceStatus:
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    PAID = "PAID"
    CANCELLED = "CANCELLED"
    ALL = [OPEN, PARTIAL, PAID, CANCELLED]



SERVICE_MODES = ["WALK_IN", "PICKUP"]
USER_STATUSES = ["ACTIVE", "INACTIVE", "LOCKED"]
DEFAULT_BATCH = "DEFAULT"
