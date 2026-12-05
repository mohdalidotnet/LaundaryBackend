"""GET /api/reports/catalog/ and GET /api/reports/<code>/pdf/.

Each PDF report is guarded by its own Analytics sub-screen /reports/<code> (see the
add_report_screens command); until that screen exists the /reports right applies.
"""
import logging
from datetime import date, timedelta

from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.administration.models import Institution, Screen, Tenant
from apps.common.permissions import user_has_right

from .definitions import CHOICES, REPORTS, Params, dmy
from .pdf import Party, ReportMeta, Styles, frame_width_mm, logo_path, render

log = logging.getLogger("apps.reports")
MAX_DAYS = 366


def _party_lines(obj, phone_fields) -> list[str]:
    lines = []
    if obj.address:
        lines.append(obj.address.replace("\n", ", "))
    contact = []
    if getattr(obj, "pobox", None):
        contact.append(f"P.O. Box {obj.pobox}")
    phones = " / ".join(p for p in (getattr(obj, f, None) for f in phone_fields) if p)
    if phones:
        contact.append(f"Tel: {phones}")
    if obj.email:
        contact.append(f"Email: {obj.email}")
    if contact:
        lines.append("   ·   ".join(contact))
    ids = []
    if obj.tax_no:
        ids.append(f"Tax No: {obj.tax_no}")
    if obj.cr_no:
        ids.append(f"CR No: {obj.cr_no}")
    if ids:
        lines.append("   ·   ".join(ids))
    return lines


def _int(request, name):
    v = request.query_params.get(name)
    if v in (None, "", "0"):
        return None
    if not str(v).isdigit():
        raise ValidationError({name: "Must be a number."})
    return int(v)


def _date(request, name, default):
    v = request.query_params.get(name)
    if not v:
        return default
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise ValidationError({name: "Use the format YYYY-MM-DD."})


def resolve_scope(request):
    """Tenant + optional branch the user may report on."""
    user = request.user
    if user.is_customer or user.is_driver:
        raise PermissionDenied("Reports are not available for this role.")
    tenant_id = _int(request, "tenant_id") if user.is_super_admin else user.tenant_id
    if not tenant_id:
        raise ValidationError({"tenant_id": "Select a tenant."})
    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if tenant is None:
        raise ValidationError({"tenant_id": "Unknown tenant."})
    inst_id = user.branch_id or _int(request, "inst_id")
    branch = None
    if inst_id:
        branch = Institution.objects.filter(pk=inst_id, tenant_id=tenant.tenant_id).first()
        if branch is None:
            raise ValidationError({"inst_id": "This branch does not belong to the selected tenant."})
    return tenant, branch


def report_screen_paths(codes):
    """{code: ui_path guarding it}: the sub-screen /reports/<code> when registered, else /reports."""
    registered = set(Screen.objects.filter(ui_path__in=[f"/reports/{c}" for c in codes]).values_list("ui_path", flat=True))
    return {c: f"/reports/{c}" if f"/reports/{c}" in registered else "/reports" for c in codes}


class ReportCatalogView(APIView):
    screen_path = "/reports"

    @extend_schema(responses=OpenApiTypes.OBJECT, tags=["reports"])
    def get(self, request):
        paths = report_screen_paths(list(REPORTS))
        allowed = [r for r in REPORTS.values() if user_has_right(request.user, paths[r.code], "view")]
        return Response({
            "reports": [{"code": r.code, "title": r.title, "description": r.description, "uses_dates": r.uses_dates,
                         "status_options": r.status_options or [], "extra": r.extra or [],
                         "lookups": [{"param": param, "lookup": lookup, "label": lbl, "required": req}
                                     for param, lookup, lbl, req in r.lookups or []]} for r in allowed],
            "choices": CHOICES,
            "max_days": MAX_DAYS,
        })


class ReportPdfView(APIView):
    @property
    def screen_path(self):
        code = self.kwargs.get("code")
        return report_screen_paths([code])[code] if code in REPORTS else "/reports"

    @extend_schema(tags=["reports"], responses={(200, "application/pdf"): OpenApiResponse(OpenApiTypes.BINARY)},
                   parameters=[OpenApiParameter("date_from", OpenApiTypes.DATE), OpenApiParameter("date_to", OpenApiTypes.DATE),
                               OpenApiParameter("tenant_id", int), OpenApiParameter("inst_id", int),
                               OpenApiParameter("status", str), OpenApiParameter("tran_type", str),
                               OpenApiParameter("payment_status", str), OpenApiParameter("supplier_id", int),
                               OpenApiParameter("download", bool)])
    def get(self, request, code):
        report = REPORTS.get(code)
        if report is None:
            raise NotFound("Unknown report.")
        tenant, branch = resolve_scope(request)
        today = timezone.localdate()
        date_from = date_to = None
        if report.uses_dates:
            date_from = _date(request, "date_from", today)
            date_to = _date(request, "date_to", today)
            if date_from > date_to:
                raise ValidationError({"date_to": "'To' date must be on or after the 'From' date."})
            if (date_to - date_from) > timedelta(days=MAX_DAYS):
                raise ValidationError({"date_from": f"The period can be at most {MAX_DAYS} days."})

        q = request.query_params
        status = q.get("status") or None
        if status and status not in (report.status_options or []):
            raise ValidationError({"status": "Invalid status for this report."})
        extra = {}
        for name in report.extra or []:
            v = q.get(name) or None
            if v and v not in CHOICES[name]:
                raise ValidationError({name: "Invalid value."})
            extra[name] = v
        picks = {param: _int(request, param) for param, *_ in report.lookups or []}
        params = Params(tenant_id=tenant.tenant_id, inst_id=branch.inst_id if branch else None,
                        date_from=date_from, date_to=date_to, status=status, **picks, **extra)
        if report.validate:
            report.validate(params)

        now = timezone.localtime()
        meta = ReportMeta(
            title=report.title,
            period=(f"From {dmy(date_from)} to {dmy(date_to)}" if date_from != date_to else f"Date: {dmy(date_from)}")
            if report.uses_dates else f"As of {now.strftime('%d/%m/%Y %H:%M')}",
            tenant=Party(tenant.legal_name or tenant.tenant_name, _party_lines(tenant, ["phone"])),
            branch=Party(branch.inst_name, _party_lines(branch, ["phone1", "mobile"])) if branch else None,
            printed_by=request.user.user_full_name or request.user.username,
            printed_at=now.strftime("%d/%m/%Y %H:%M"),
            filters=report.filters_text(params),
            logo=logo_path(tenant.tenant_id),
            landscape=report.landscape,
        )
        story = report.build(params, Styles(), frame_width_mm(meta))
        pdf = render(meta, story)
        log.info("report %s printed by user %s (tenant %s, branch %s)", code, request.user.user_id,
                 tenant.tenant_id, branch.inst_id if branch else "all")

        name = f"{code}_{(date_from or today).isoformat()}" + (f"_{date_to.isoformat()}" if date_to and date_to != date_from else "")
        disposition = "attachment" if q.get("download") in ("1", "true") else "inline"
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = f'{disposition}; filename="{name}.pdf"'
        resp["Cache-Control"] = "no-store"
        return resp
