"""Centralised API error handling.

Every error response has the shape:
    {"success": false, "error": {"code": str, "message": str, "details": any}}
"""
import logging

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError
from django.db.models import ProtectedError, RestrictedError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.serializers import as_serializer_error
from rest_framework.views import exception_handler

logger = logging.getLogger("apps.errors")


class BusinessRuleError(exceptions.APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "The request violates a business rule."
    default_code = "business_rule"


class ConflictError(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with existing data."
    default_code = "conflict"


def _first_message(data):
    if isinstance(data, list) and data:
        return _first_message(data[0])
    if isinstance(data, dict) and data:
        if "detail" in data:
            return _first_message(data["detail"])
        key, value = next(iter(data.items()))
        msg = _first_message(value)
        return msg if key == "non_field_errors" else f"{key}: {msg}"
    return str(data)


def api_exception_handler(exc, context):
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(as_serializer_error(exc))
    elif isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()
    elif isinstance(exc, (ProtectedError, RestrictedError)):
        exc = ConflictError("This record is referenced by other records and cannot be removed.")
    elif isinstance(exc, IntegrityError):
        logger.warning("Integrity error: %s", exc)
        exc = ConflictError("The change conflicts with existing data (duplicate or missing reference).")

    response = exception_handler(exc, context)
    if response is None:
        view = context.get("view")
        logger.exception("Unhandled error in %s", view.__class__.__name__ if view else "?", exc_info=exc)
        message = "A database error occurred." if isinstance(exc, DatabaseError) else "An unexpected error occurred."
        return Response(
            {"success": False, "error": {"code": "server_error", "message": message, "details": None}},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    code = getattr(exc, "default_code", "error")
    if isinstance(exc, exceptions.APIException):
        codes = exc.get_codes()
        if isinstance(codes, str):
            code = codes
    details = response.data
    response.data = {
        "success": False,
        "error": {
            "code": code if isinstance(code, str) else "invalid",
            "message": _first_message(details),
            "details": details if isinstance(exc, exceptions.ValidationError) else None,
        },
    }
    return response
