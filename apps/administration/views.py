from django.db import transaction
from django.db.models import Count, Q
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from django.conf import settings
from django.http import HttpResponse
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.accounts.models import Role
from apps.accounts.services import role_rank
from apps.common.audit import write_audit
from apps.common.permissions import IsSuperAdmin, invalidate_role_rights
from apps.common.tenancy import scope_queryset
from apps.common.viewsets import ScopedModelViewSet

from . import serializers as s
from .models import (
    AuditLog, ExpenseHead, Institution, Module, NotificationLog, PaymentHead, ReceiptHead, Screen, ScreenRoleRight,
    Tenant, Unit,
)

# report logos: settings may override the 1 MB limit
LOGO_MAX_BYTES = int(getattr(settings, "REPORT_LOGO_MAX_BYTES", 1024 * 1024))

SAFE = ("GET", "HEAD", "OPTIONS")


class SuperAdminWriteMixin:
    """Global/platform tables: readable per screen rights, writable only by SUPER_ADMIN."""

    def get_permissions(self):
        perms = super().get_permissions()
        if self.request.method not in SAFE:
            perms.append(IsSuperAdmin())
        return perms


class TenantViewSet(ScopedModelViewSet):
    queryset = Tenant.objects.select_related("settings").annotate(branch_count=Count("branches"))
    serializer_class = s.TenantSerializer
    screen_path = "/tenants"
    tenant_field = "tenant_id"
    audit_entity = "tenant"
    audit_label_field = "tenant_name"
    search_fields = ["tenant_name", "legal_name", "email", "phone", "place"]
    filter_columns = ["active"]
    ordering_fields = ["tenant_id", "tenant_name", "expiry_date"]

    # logo upload/removal only needs the Edit right on /tenants (tenant admins manage their own logo)
    screen_actions = {"upload_logo": "edit", "delete_logo": "edit"}

    def get_permissions(self):
        perms = super().get_permissions()
        if self.action in ("create", "destroy"):
            perms.append(IsSuperAdmin())
        return perms

    # ---- report logo: stored as a file (MEDIA_ROOT/logos/tenant_<id>.png); the tenant table has no logo column
    @staticmethod
    def _logo_file(tenant_id):
        from apps.operations.reports.pdf import tenant_logo_file
        return tenant_logo_file(tenant_id)

    @extend_schema(responses={(200, "image/png"): bytes}, tags=["tenants"])
    @action(detail=True, methods=["get"], url_path="logo", parser_classes=[MultiPartParser])
    def logo(self, request, pk=None):
        tenant = self.get_object()
        path = self._logo_file(tenant.tenant_id)
        if not path.exists():
            raise NotFound("No logo uploaded.")
        resp = HttpResponse(path.read_bytes(), content_type="image/png")
        resp["Cache-Control"] = "no-store"
        return resp

    @extend_schema(request={"multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}},
                   responses={204: None}, tags=["tenants"])
    @logo.mapping.post
    def upload_logo(self, request, pk=None):
        from PIL import Image, UnidentifiedImageError

        tenant = self.get_object()
        upload = request.FILES.get("file")
        if upload is None:
            raise ValidationError({"file": "Choose an image file."})
        if upload.size > LOGO_MAX_BYTES:
            raise ValidationError({"file": f"The logo must be under {LOGO_MAX_BYTES // 1024} KB."})
        try:
            img = Image.open(upload)
            if img.format not in ("PNG", "JPEG", "WEBP"):
                raise ValidationError({"file": "Use a PNG, JPG or WEBP image."})
            if img.width * img.height > 25_000_000:
                raise ValidationError({"file": "The image is too large."})
            img.load()
        except (UnidentifiedImageError, OSError):
            raise ValidationError({"file": "This file is not a valid image."})
        # re-encode as PNG: normalises the format and drops any embedded metadata
        img = img.convert("RGBA")
        img.thumbnail((800, 800))
        path = self._logo_file(tenant.tenant_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, "PNG", optimize=True)
        write_audit(request.user, "UPDATE", "tenant-logo", tenant.tenant_id, "Logo uploaded", tenant_id=tenant.tenant_id)
        return Response(status=204)

    @logo.mapping.delete
    def delete_logo(self, request, pk=None):
        tenant = self.get_object()
        self._logo_file(tenant.tenant_id).unlink(missing_ok=True)
        write_audit(request.user, "DELETE", "tenant-logo", tenant.tenant_id, "Logo removed", tenant_id=tenant.tenant_id)
        return Response(status=204)


class InstitutionViewSet(ScopedModelViewSet):
    queryset = Institution.objects.select_related("tenant")
    serializer_class = s.InstitutionSerializer
    screen_path = "/institutions"
    tenant_field = "tenant_id"
    inst_field = "inst_id"
    audit_entity = "institution"
    audit_label_field = "inst_name"
    search_fields = ["inst_name", "address", "contact_person", "mobile"]
    filter_columns = ["active", "tenant_id"]
    ordering_fields = ["inst_id", "inst_name"]


class ModuleViewSet(SuperAdminWriteMixin, ScopedModelViewSet):
    queryset = Module.objects.all()
    serializer_class = s.ModuleSerializer
    screen_path = ("/admin", "/role-rights")
    tenant_field = None
    audit_entity = "module"
    audit_label_field = "mod_name"
    search_fields = ["mod_name"]
    filter_columns = ["active"]


class ScreenViewSet(SuperAdminWriteMixin, ScopedModelViewSet):
    queryset = Screen.objects.select_related("mod")
    serializer_class = s.ScreenSerializer
    screen_path = ("/admin", "/role-rights")
    tenant_field = None
    audit_entity = "screen"
    audit_label_field = "ui_path"
    search_fields = ["screen_name", "ui_path"]
    filter_columns = ["active", "mod_id"]
    pagination_class = None


def screen_parents(screens):
    """{screen_id: parent screen_id or None}. A sub-item's ui_path extends its parent's, e.g. /reports/orders -> /reports."""
    by_path = {sc.ui_path: sc.screen_id for sc in screens}
    parents = {}
    for sc in screens:
        path, parent = sc.ui_path, None
        while "/" in path.rstrip("/")[1:] and parent is None:
            path = path.rstrip("/").rsplit("/", 1)[0]
            parent = by_path.get(path)
        parents[sc.screen_id] = parent
    return parents


class RoleRightsViewSet(ScopedModelViewSet):
    """admn_screen_role_rights. Non-super users may only edit roles ranked below their own."""

    queryset = ScreenRoleRight.objects.select_related("role", "screen")
    serializer_class = s.ScreenRoleRightSerializer
    screen_path = "/role-rights"
    tenant_field = None
    audit_entity = "role-rights"
    soft_delete = True
    filter_columns = ["role_id", "screen_id", "active"]
    pagination_class = None
    screen_actions = {"matrix": "view", "save_matrix": "edit"}

    def _check_role(self, role):
        user = self.request.user
        if not user.is_super_admin and role_rank(role.role_code) <= role_rank(user.role_code):
            raise PermissionDenied("You can only change rights of roles below your own.")

    def perform_create(self, serializer):
        self._check_role(serializer.validated_data["role"])
        super().perform_create(serializer)
        invalidate_role_rights(serializer.instance.role_id)

    def perform_update(self, serializer):
        self._check_role(serializer.instance.role)
        super().perform_update(serializer)
        invalidate_role_rights(serializer.instance.role_id)

    def perform_destroy(self, instance):
        self._check_role(instance.role)
        super().perform_destroy(instance)
        invalidate_role_rights(instance.role_id)

    @extend_schema(responses=s.RightsMatrixSerializer)
    @action(detail=False, methods=["get"], url_path=r"matrix/(?P<role_id>\d+)")
    def matrix(self, request, role_id=None):
        """Every active screen with the role's rights (missing rows = no rights).

        Sub-items (e.g. Analytics -> /reports/<code>) carry parent_id and follow their parent's row.
        """
        existing = {r.screen_id: r for r in ScreenRoleRight.objects.filter(role_id=role_id, active=True)}
        screens = list(Screen.objects.filter(active=True).select_related("mod").order_by("mod_id", "screen_id"))
        parents = screen_parents(screens)
        children = {}
        for sc in screens:
            children.setdefault(parents[sc.screen_id], []).append(sc)
        ordered = []

        def walk(sc):
            ordered.append(sc)
            for child in children.get(sc.screen_id, []):
                walk(child)
        for sc in children.get(None, []):
            walk(sc)
        rows = []
        for screen in ordered:
            r = existing.get(screen.screen_id)
            rows.append({"screen_id": screen.screen_id, "screen_name": screen.screen_name, "ui_path": screen.ui_path,
                         "mod_id": screen.mod_id, "mod_name": screen.mod.mod_name,
                         "parent_id": parents[screen.screen_id],
                         "can_view": bool(r and r.can_view), "can_add": bool(r and r.can_add),
                         "can_edit": bool(r and r.can_edit), "can_delete": bool(r and r.can_delete)})
        return Response({"role_id": int(role_id), "rights": rows})

    @extend_schema(request=s.RightsMatrixSerializer, responses=s.RightsMatrixSerializer)
    @matrix.mapping.put
    @transaction.atomic
    def save_matrix(self, request, role_id=None):
        role = Role.objects.filter(pk=role_id).first()
        if role is None:
            raise ValidationError({"role_id": "Unknown role."})
        self._check_role(role)
        payload = s.RightsMatrixSerializer(data={**request.data, "role_id": role_id})
        payload.is_valid(raise_exception=True)
        all_screens = list(Screen.objects.all())
        valid_screens = {sc.screen_id for sc in all_screens}
        parents = screen_parents(all_screens)
        # a sub-item can only be viewed when its parent is viewable (sent in this save, else as stored)
        sent_view = {row["screen_id"]: bool(row["can_view"]) for row in payload.validated_data["rights"]}
        stored_view = dict(ScreenRoleRight.objects.filter(role_id=role.role_id, active=True)
                           .values_list("screen_id", "can_view"))

        def viewable(screen_id):
            while screen_id is not None:
                if not sent_view.get(screen_id, stored_view.get(screen_id, False)):
                    return False
                screen_id = parents.get(screen_id)
            return True

        changed = 0
        for row in payload.validated_data["rights"]:
            if row["screen_id"] not in valid_screens:
                continue
            flags = {k: row[k] for k in ("can_view", "can_add", "can_edit", "can_delete")}
            if not viewable(row["screen_id"]):
                flags = {k: False for k in flags}
            obj = ScreenRoleRight.objects.filter(role_id=role.role_id, screen_id=row["screen_id"]).first()
            if obj is None:
                if not any(flags.values()):
                    continue
                ScreenRoleRight.objects.create(role_id=role.role_id, screen_id=row["screen_id"], active=True, **flags)
                changed += 1
            elif any(getattr(obj, k) != v for k, v in flags.items()) or not obj.active:
                for k, v in flags.items():
                    setattr(obj, k, v)
                obj.active = True
                obj.save()
                changed += 1
        invalidate_role_rights(role.role_id)
        write_audit(request.user, "UPDATE", "role-rights", role.role_id, f"{role.role_code}: {changed} screen(s)")
        return self.matrix(request, role_id=role_id)


class AuditLogViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = AuditLog.objects.select_related("user")
    serializer_class = s.AuditLogSerializer
    screen_path = "/admin"
    search_fields = ["entity_name", "entity_id", "details", "action", "user__username"]
    filter_columns = ["action", "entity_name", "user_id", "inst_id"]
    date_range_columns = ["created_at__date"]
    ordering_fields = ["audit_id", "created_at"]

    def get_queryset(self):
        qs = scope_queryset(super().get_queryset(), self.request.user, inst_field="inst_id")
        if self.request.user.is_super_admin and self.request.query_params.get("tenant_id"):
            qs = qs.filter(tenant_id=self.request.query_params["tenant_id"])
        return qs


class NotificationLogViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = NotificationLog.objects.all()
    serializer_class = s.NotificationLogSerializer
    screen_path = "/admin"
    search_fields = ["recipient", "message", "event_name"]
    filter_columns = ["channel", "event_name", "status"]

    def get_queryset(self):
        return scope_queryset(super().get_queryset(), self.request.user, inst_field=None)


class GlobalMasterViewSet(ScopedModelViewSet):
    tenant_field = None


class UnitViewSet(GlobalMasterViewSet):
    queryset = Unit.objects.all()
    serializer_class = s.UnitSerializer
    screen_path = "/inventory"
    audit_entity = "unit"
    audit_label_field = "unit_name"
    search_fields = ["unit_name"]
    filter_columns = ["active"]


class ExpenseHeadViewSet(GlobalMasterViewSet):
    queryset = ExpenseHead.objects.all()
    serializer_class = s.ExpenseHeadSerializer
    screen_path = "/expense-heads"
    audit_entity = "expense_head"
    audit_label_field = "expense_code"
    search_fields = ["expense_code", "expense_desc"]
    filter_columns = ["active"]


class PaymentHeadViewSet(GlobalMasterViewSet):
    queryset = PaymentHead.objects.all()
    serializer_class = s.PaymentHeadSerializer
    screen_path = "/payment-heads"
    audit_entity = "payment_head"
    audit_label_field = "payment_code"
    search_fields = ["payment_code", "payment_desc"]
    filter_columns = ["active"]


class ReceiptHeadViewSet(GlobalMasterViewSet):
    queryset = ReceiptHead.objects.all()
    serializer_class = s.ReceiptHeadSerializer
    screen_path = "/receipt-heads"
    audit_entity = "receipt_head"
    audit_label_field = "receipt_code"
    search_fields = ["receipt_code", "receipt_desc"]
    filter_columns = ["active"]
