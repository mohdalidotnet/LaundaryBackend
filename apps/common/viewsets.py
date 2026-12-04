from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets

from .audit import write_audit
from .tenancy import resolve_inst_id, resolve_tenant_id, scope_queryset


def model_columns(model):
    return {f.attname for f in model._meta.concrete_fields}


class ScopedModelViewSet(viewsets.ModelViewSet):
    """CRUD viewset with tenant/branch scoping, RBAC, auditing and soft delete.

    Attributes to set on subclasses:
        screen_path     ui_path(s) from admn_screen_path_settings guarding this resource
        tenant_field    column used for tenant scoping (None for global master tables)
        inst_field      column used for branch scoping (None if the table has no branch)
        customer_field  column restricting CUSTOMER users to their own rows
        driver_field    column restricting DRIVER users to their assigned rows
        audit_entity    entity_name written to audit_logs (None disables auditing)
        soft_delete     DELETE sets active=false instead of removing the row
    """

    screen_path = None
    tenant_field = "tenant_id"
    inst_field = None
    customer_field = None
    driver_field = None
    audit_entity = None
    audit_label_field = None
    soft_delete = True

    # ------------------------------------------------------------------ scoping
    @property
    def model(self):
        return self.queryset.model

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = scope_queryset(qs, user, tenant_field=self.tenant_field, inst_field=self.inst_field,
                            customer_field=self.customer_field, driver_field=self.driver_field)
        params = self.request.query_params
        cols = model_columns(self.model)
        if self.tenant_field and params.get("tenant_id") and user.is_super_admin:
            qs = qs.filter(**{self.tenant_field: params["tenant_id"]})
        if self.inst_field and params.get("inst_id") and "inst_id" in cols:
            qs = qs.filter(**{self.inst_field: params["inst_id"]})
        if "active" in cols and params.get("active") in ("true", "false"):
            qs = qs.filter(active=params["active"] == "true")
        return qs

    def scope_values(self):
        user = self.request.user
        cols = model_columns(self.model)
        values = {}
        pk = self.model._meta.pk.attname
        if self.tenant_field and "tenant_id" in cols and pk != "tenant_id":
            values["tenant_id"] = resolve_tenant_id(user, self.request.data.get("tenant_id"))
        if self.inst_field and "inst_id" in cols and pk != "inst_id":
            values["inst_id"] = resolve_inst_id(user, values.get("tenant_id"), self.request.data.get("inst_id"))
        return values

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        user = getattr(self.request, "user", None)
        if user is not None and self.request.method == "POST" and self.tenant_field:
            requested = self.request.data.get("tenant_id") if hasattr(self.request, "data") else None
            ctx["tenant_id"] = int(requested) if user.is_super_admin and requested else user.tenant_id
        return ctx

    # ------------------------------------------------------------------ audit helpers
    def audit(self, action, instance, details=None):
        if not self.audit_entity:
            return
        if details is None and self.audit_label_field:
            details = getattr(instance, self.audit_label_field, None)
        write_audit(self.request.user, action, self.audit_entity, instance.pk, details,
                    tenant_id=getattr(instance, "tenant_id", None), inst_id=getattr(instance, "inst_id", None))

    # ------------------------------------------------------------------ write hooks
    @transaction.atomic
    def perform_create(self, serializer):
        cols = model_columns(self.model)
        values = self.scope_values()
        now = timezone.now()
        if "created_by" in cols:
            values["created_by"] = self.request.user.user_id
        if "created_at" in cols:
            values["created_at"] = now
        if "updated_by" in cols:
            values["updated_by"] = self.request.user.user_id
        if "updated_at" in cols:
            values["updated_at"] = now
        instance = serializer.save(**values)
        self.audit("CREATE", instance)

    @transaction.atomic
    def perform_update(self, serializer):
        cols = model_columns(self.model)
        values = {}
        if "updated_by" in cols:
            values["updated_by"] = self.request.user.user_id
        if "updated_at" in cols:
            values["updated_at"] = timezone.now()
        instance = serializer.save(**values)
        self.audit("UPDATE", instance)

    @transaction.atomic
    def perform_destroy(self, instance):
        if self.soft_delete and "active" in model_columns(self.model):
            instance.active = False
            instance.save(update_fields=["active"])
        else:
            instance.delete()
        self.audit("DELETE", instance)
