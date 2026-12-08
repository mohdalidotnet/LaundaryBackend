"""Stock postings: purchases (IN), distributions (OUT), and their reversals.

Stock is kept per (tenant, branch, material, batch 'DEFAULT') in laundary_material_stock and every
movement is journaled in stock_transactions, exactly as the existing application does.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.common.audit import write_audit
from apps.common.constants import DEFAULT_BATCH
from apps.common.exceptions import BusinessRuleError

from ..models import MaterialDistribution, MaterialStock, Purchase, PurchaseDetail, StockTransaction, SupplierPayment
from . import numbering
from .pricing import money

QTY = Decimal("0.001")


def _qty(v):
    return Decimal(v).quantize(QTY)


def _stock_row(tenant_id, inst_id, material, unit_id, user):
    stock = (MaterialStock.objects.select_for_update()
             .filter(tenant_id=tenant_id, inst_id=inst_id, material=material, batch_no=DEFAULT_BATCH).first())
    if stock is None:
        stock = MaterialStock.objects.create(tenant_id=tenant_id, inst_id=inst_id, material=material,
                                             batch_no=DEFAULT_BATCH, unit_id=unit_id, quantity=0, distributed=0,
                                             balance=0, active=True, created_by=user.user_id,
                                             created_at=timezone.now())
    return stock


def _journal(user, material_id, txn_type, qty, ref_type, ref_id, tenant_id, inst_id):
    StockTransaction.objects.create(material_id=material_id, batch_no=DEFAULT_BATCH, txn_type=txn_type,
                                    quantity=qty, reference_type=ref_type, reference_id=ref_id, inst_id=inst_id,
                                    tenant_id=tenant_id, user_id=user.user_id, created_at=timezone.now())


def stock_in(user, tenant_id, inst_id, material, unit_id, qty, ref_type, ref_id):
    stock = _stock_row(tenant_id, inst_id, material, unit_id, user)
    stock.quantity = _qty(stock.quantity + qty)
    stock.balance = _qty(stock.balance + qty)
    stock.save(update_fields=["quantity", "balance"])
    _journal(user, material.material_id, "IN", qty, ref_type, ref_id, tenant_id, inst_id)


def stock_out(user, tenant_id, inst_id, material, unit_id, qty, ref_type, ref_id, *, distribution=False):
    stock = _stock_row(tenant_id, inst_id, material, unit_id, user)
    if stock.balance < qty:
        raise BusinessRuleError(f"Insufficient stock for {material.material_name}: balance {stock.balance}.")
    if distribution:
        stock.distributed = _qty(stock.distributed + qty)
    else:
        stock.quantity = _qty(stock.quantity - qty)
    stock.balance = _qty(stock.balance - qty)
    stock.save(update_fields=["quantity", "distributed", "balance"])
    _journal(user, material.material_id, "OUT", qty, ref_type, ref_id, tenant_id, inst_id)


@transaction.atomic
def create_purchase(user, *, tenant_id, inst_id, supplier, purchase_date, supplier_reference_no, lines):
    if not lines:
        raise BusinessRuleError("Add at least one material line.")
    if supplier.tenant_id != tenant_id or not supplier.active:
        raise BusinessRuleError("Supplier is not available.")
    total = money(sum(_qty(l["quantity"]) * Decimal(l["rate"]) for l in lines))
    purchase = Purchase.objects.create(supplier=supplier, purchase_date=purchase_date,
                                       supplier_reference_no=supplier_reference_no, total_amount=total,
                                       paid_amount=0, balance=total, active=True, inst_id=inst_id,
                                       tenant_id=tenant_id, created_by=user.user_id, created_at=timezone.now())
    for l in lines:
        material = l["material"]
        if material.tenant_id != tenant_id:
            raise BusinessRuleError("Material belongs to another tenant.")
        qty = _qty(l["quantity"])
        PurchaseDetail.objects.create(purchase=purchase, material=material, unit=l["unit"], quantity=qty,
                                      rate=money(l["rate"]), price=money(qty * Decimal(l["rate"])), active=True,
                                      inst_id=inst_id, tenant_id=tenant_id)
        stock_in(user, tenant_id, inst_id, material, l["unit"].unit_id, qty, "purchase", purchase.purchase_id)
    write_audit(user, "CREATE", "purchase", purchase.purchase_id, total, tenant_id=tenant_id, inst_id=inst_id)
    return purchase


@transaction.atomic
def delete_purchase(user, purchase):
    purchase = Purchase.objects.select_for_update().get(pk=purchase.pk)
    if not purchase.active:
        raise BusinessRuleError("Purchase is already deleted.")
    if purchase.paid_amount > 0:
        raise BusinessRuleError("A purchase with supplier payments cannot be deleted.")
    for d in purchase.details.filter(active=True).select_related("material"):
        stock_out(user, purchase.tenant_id, purchase.inst_id, d.material, d.unit_id, d.quantity, "purchase",
                  purchase.purchase_id)
    purchase.details.update(active=False)
    purchase.active, purchase.balance = False, 0
    purchase.save(update_fields=["active", "balance"])
    write_audit(user, "DELETE", "purchase", purchase.purchase_id, purchase.total_amount,
                tenant_id=purchase.tenant_id, inst_id=purchase.inst_id)


@transaction.atomic
def create_distribution(user, *, tenant_id, inst_id, material, unit, quantity, distributed_date):
    if material.tenant_id != tenant_id:
        raise BusinessRuleError("Material belongs to another tenant.")
    qty = _qty(quantity)
    if qty <= 0:
        raise BusinessRuleError("Quantity must be greater than zero.")
    dist = MaterialDistribution.objects.create(material=material, unit=unit, quantity=qty,
                                               distributed_date=distributed_date, active=True, inst_id=inst_id,
                                               tenant_id=tenant_id, created_by=user.user_id, created_at=timezone.now())
    stock_out(user, tenant_id, inst_id, material, unit.unit_id, qty, "distribution", dist.dist_id, distribution=True)
    write_audit(user, "CREATE", "distribution", material.material_id, qty, tenant_id=tenant_id, inst_id=inst_id)
    return dist


@transaction.atomic
def delete_distribution(user, dist):
    dist = MaterialDistribution.objects.select_for_update().get(pk=dist.pk)
    if not dist.active:
        raise BusinessRuleError("Distribution is already deleted.")
    stock = _stock_row(dist.tenant_id, dist.inst_id, dist.material, dist.unit_id, user)
    stock.distributed = _qty(stock.distributed - dist.quantity)
    stock.balance = _qty(stock.balance + dist.quantity)
    stock.save(update_fields=["distributed", "balance"])
    _journal(user, dist.material_id, "IN", dist.quantity, "distribution", dist.dist_id, dist.tenant_id, dist.inst_id)
    dist.active = False
    dist.save(update_fields=["active"])
    write_audit(user, "DELETE", "distribution", dist.dist_id, dist.quantity, tenant_id=dist.tenant_id,
                inst_id=dist.inst_id)


@transaction.atomic
def pay_supplier(user, *, tenant_id, inst_id, supplier, purchase, amount, tran_type, tran_reference, payment_date):
    amount = money(amount)
    if amount <= 0:
        raise BusinessRuleError("Amount must be greater than zero.")
    if supplier.tenant_id != tenant_id:
        raise BusinessRuleError("Supplier belongs to another tenant.")
    if purchase is not None:
        purchase = Purchase.objects.select_for_update().get(pk=purchase.pk)
        if purchase.supplier_id != supplier.supplier_id or not purchase.active:
            raise BusinessRuleError("Purchase does not belong to this supplier.")
        if amount > purchase.balance:
            raise BusinessRuleError(f"Amount exceeds the purchase balance ({purchase.balance}).")
        purchase.paid_amount = money(purchase.paid_amount + amount)
        purchase.balance = money(purchase.total_amount - purchase.paid_amount)
        purchase.save(update_fields=["paid_amount", "balance"])
        inst_id = purchase.inst_id
    payment = SupplierPayment.objects.create(
        supplier=supplier, purchase=purchase, amount=amount, tran_type=tran_type, tran_reference=tran_reference,
        voucher_no=numbering.timestamp_voucher("SP"), payment_date=payment_date or timezone.localdate(),
        business_date=timezone.localdate(), active=True, inst_id=inst_id, tenant_id=tenant_id,
        created_by=user.user_id, created_at=timezone.now())
    write_audit(user, "PAY", "purchase", purchase.purchase_id if purchase else supplier.supplier_id, amount,
                tenant_id=tenant_id, inst_id=inst_id)
    return payment


@transaction.atomic
def pay_supplier_bills(user, *, tenant_id, supplier, allocations, tran_type, tran_reference, payment_date):
    """One payment to a supplier settling several bills (purchases). `allocations` is [(purchase_id, amount)];
    one supplier_payments row is written per bill, all with the same voucher number."""
    if supplier.tenant_id != tenant_id:
        raise BusinessRuleError("Supplier belongs to another tenant.")
    wanted = {}
    for purchase_id, amount in allocations:
        amount = money(amount)
        if amount <= 0:
            continue
        wanted[int(purchase_id)] = money(wanted.get(int(purchase_id), Decimal("0")) + amount)
    if not wanted:
        raise BusinessRuleError("Choose at least one bill and enter the amount to pay.")
    bills = {p.purchase_id: p for p in Purchase.objects.select_for_update().filter(pk__in=wanted)}
    voucher = numbering.timestamp_voucher("SP")
    paid_on = payment_date or timezone.localdate()
    payments = []
    for purchase_id in sorted(wanted):
        purchase, amount = bills.get(purchase_id), wanted[purchase_id]
        if purchase is None or purchase.supplier_id != supplier.supplier_id or not purchase.active:
            raise BusinessRuleError(f"Purchase #{purchase_id} is not an open bill of this supplier.")
        if amount > purchase.balance:
            raise BusinessRuleError(f"Purchase #{purchase_id}: {amount} is more than its balance ({purchase.balance}).")
        purchase.paid_amount = money(purchase.paid_amount + amount)
        purchase.balance = money(purchase.total_amount - purchase.paid_amount)
        purchase.save(update_fields=["paid_amount", "balance"])
        payments.append(SupplierPayment.objects.create(
            supplier=supplier, purchase=purchase, amount=amount, tran_type=tran_type, tran_reference=tran_reference,
            voucher_no=voucher, payment_date=paid_on, business_date=timezone.localdate(), active=True,
            inst_id=purchase.inst_id, tenant_id=tenant_id, created_by=user.user_id, created_at=timezone.now()))
    total = money(sum((p.amount for p in payments), Decimal("0")))
    write_audit(user, "PAY", "supplier", supplier.supplier_id,
                f"{voucher}: {total} against {len(payments)} bills", tenant_id=tenant_id)
    return voucher, payments
