"""Tenant / branch / ownership scoping derived from the logged-in user.

* SUPER_ADMIN   -> every tenant (may narrow with ?tenant_id=)
* TENANT_ADMIN  -> own tenant, every branch (may narrow with ?inst_id=)
* branch roles  -> own tenant + own branch (inst_id)
* DRIVER        -> additionally only rows assigned to their driver_id (where the model supports it)
* CUSTOMER      -> own tenant and only rows of their customer_id
"""
from rest_framework.exceptions import PermissionDenied, ValidationError


def scope_queryset(qs, user, *, tenant_field="tenant_id", inst_field="inst_id",
                   customer_field=None, driver_field=None):
    if user is None:
        return qs.none()
    if user.is_super_admin:
        return qs
    if tenant_field:
        qs = qs.filter(**{tenant_field: user.tenant_id})
    if user.is_customer:
        if customer_field:
            return qs.filter(**{customer_field: user.customer_id})
        return qs
    if inst_field and user.branch_id:
        qs = qs.filter(**{inst_field: user.branch_id})
    if user.is_driver and driver_field and user.driver_id:
        qs = qs.filter(**{driver_field: user.driver_id})
    return qs


def resolve_tenant_id(user, requested=None):
    """Tenant for a new record. Only the super admin may choose (and must)."""
    if user.is_super_admin:
        if not requested:
            raise ValidationError({"tenant_id": "tenant_id is required."})
        return int(requested)
    if requested and int(requested) != user.tenant_id:
        raise PermissionDenied("You cannot create records for another tenant.")
    return user.tenant_id


def resolve_inst_id(user, tenant_id, requested=None):
    """Branch for a new record. Branch-level users are pinned to their own branch."""
    from apps.administration.models import Institution

    if user.branch_id:
        if requested and int(requested) != user.branch_id:
            raise PermissionDenied("You cannot create records for another branch.")
        return user.branch_id
    if not requested:
        raise ValidationError({"inst_id": "Branch (inst_id) is required."})
    if not Institution.objects.filter(pk=requested, tenant_id=tenant_id).exists():
        raise ValidationError({"inst_id": "Branch does not belong to the tenant."})
    return int(requested)
