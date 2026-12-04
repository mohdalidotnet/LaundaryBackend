from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError
from rest_framework.filters import BaseFilterBackend


class ColumnFilterBackend(BaseFilterBackend):
    """Exact-match filters on real column names, plus date ranges.

    view.filter_columns      e.g. ["status", "customer_id", "active"]  -> ?status=PAID&customer_id=4
                             comma separated values become IN filters  -> ?status=WASHING,IRONING
    view.date_range_columns  e.g. ["order_date"] -> ?order_date_from=2026-11-01&order_date_to=2026-11-30
    """

    def filter_queryset(self, request, queryset, view):
        params = request.query_params
        try:
            for col in getattr(view, "filter_columns", []):
                value = params.get(col)
                if value in (None, ""):
                    continue
                if value in ("true", "false"):
                    queryset = queryset.filter(**{col: value == "true"})
                elif "," in value:
                    queryset = queryset.filter(**{f"{col}__in": [v for v in value.split(",") if v]})
                else:
                    queryset = queryset.filter(**{col: value})
            for col in getattr(view, "date_range_columns", []):
                name = col.replace("__date", "")  # created_at__date -> ?created_at_from=
                if params.get(f"{name}_from"):
                    queryset = queryset.filter(**{f"{col}__gte": params[f"{name}_from"]})
                if params.get(f"{name}_to"):
                    queryset = queryset.filter(**{f"{col}__lte": params[f"{name}_to"]})
        except (ValueError, TypeError, DjangoValidationError) as exc:
            raise ValidationError({"filter": str(exc)})
        return queryset

    def get_schema_operation_parameters(self, view):
        params = []
        for col in getattr(view, "filter_columns", []):
            params.append({"name": col, "required": False, "in": "query", "schema": {"type": "string"},
                           "description": f"Filter by {col} (comma separated for multiple)"})
        for col in getattr(view, "date_range_columns", []):
            for suffix in ("from", "to"):
                params.append({"name": f"{col.replace('__date', '')}_{suffix}", "required": False, "in": "query",
                               "schema": {"type": "string", "format": "date"}})
        return params
