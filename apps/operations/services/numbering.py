"""Document numbers in the formats already used by the existing data."""
from django.utils import timezone


def order_no(prefix: str, inst_id: int, order_id: int) -> str:
    return f"{prefix}{inst_id}-{order_id:05d}"      # BF1-00005


def tag_code(order_id: int) -> str:
    return f"T{order_id:04d}"                      # T0005


def receipt_no(collection_id: int) -> str:
    return f"RC{collection_id:05d}"                # RC00005


def expense_voucher(expense_id: int) -> str:
    return f"EX{expense_id:05d}"                   # EX00001


def daily_receipt_no(rec_id: int) -> str:
    return f"DR{rec_id:05d}"


def timestamp_voucher(prefix: str) -> str:
    return f"{prefix}{timezone.localtime():%y%m%d%H%M%S}"   # PY261104152428 / SP261104143456
