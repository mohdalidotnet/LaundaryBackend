from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.audit import write_audit
from apps.common.constants import Roles
from apps.common.permissions import IsSuperAdmin, user_has_right
from apps.common.viewsets import ScopedModelViewSet

from . import services
from .models import Role, User
from .serializers import (
    ChangePasswordSerializer, LoginSerializer, ProfileSerializer, RefreshSerializer, RoleSerializer,
    SetPasswordSerializer, TokenResponseSerializer, UserSerializer,
)


class PublicAuthView(APIView):
    """Unauthenticated endpoint that still answers bad credentials with 401 (not 403)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


def _session_payload(user, tokens):
    return {**tokens, "user": ProfileSerializer(user).data, "menu": services.build_menu(user)}


class LoginView(PublicAuthView):
    throttle_scope = "login"

    def get_throttles(self):
        from rest_framework.throttling import ScopedRateThrottle
        return [ScopedRateThrottle()]

    @extend_schema(request=LoginSerializer, responses=TokenResponseSerializer, tags=["auth"])
    def post(self, request):
        s = LoginSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = services.authenticate_user(s.validated_data["username"], s.validated_data["password"])
        tokens = services.issue_tokens(user)
        write_audit(user, "LOGIN", "user", user.user_id, user.username)
        return Response(_session_payload(user, tokens))


class RefreshView(PublicAuthView):

    @extend_schema(request=RefreshSerializer, responses=TokenResponseSerializer, tags=["auth"])
    def post(self, request):
        s = RefreshSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        _user, tokens = services.rotate_refresh_token(s.validated_data["refresh"])
        return Response(tokens)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=RefreshSerializer, responses={204: None}, tags=["auth"])
    def post(self, request):
        token = request.data.get("refresh")
        if token:
            services.revoke_refresh_token(token, request.user)
        if request.data.get("all_devices"):
            services.revoke_all_tokens(request.user.user_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=ProfileSerializer, tags=["auth"])
    def get(self, request):
        return Response({"user": ProfileSerializer(request.user).data, "menu": services.build_menu(request.user)})

    @extend_schema(request=ProfileSerializer, responses=ProfileSerializer, tags=["auth"])
    def patch(self, request):
        allowed = {k: v for k, v in request.data.items() if k in ("user_full_name", "email", "mobile", "address")}
        s = ProfileSerializer(request.user, data=allowed, partial=True)
        s.is_valid(raise_exception=True)
        s.save(updated_at=timezone.now())
        return Response(s.data)


class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=ChangePasswordSerializer, responses={204: None}, tags=["auth"])
    def post(self, request):
        s = ChangePasswordSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        services.change_password(request.user, s.validated_data["current_password"], s.validated_data["new_password"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class RoleViewSet(ScopedModelViewSet):
    """admn_roles – global. Everyone with /roles view can read; only the super admin can change roles."""

    queryset = Role.objects.all()
    serializer_class = RoleSerializer
    screen_path = "/roles"
    tenant_field = None
    audit_entity = "role"
    audit_label_field = "role_code"
    search_fields = ["role_code", "role_description"]
    filter_columns = ["active"]

    def get_permissions(self):
        perms = super().get_permissions()
        if self.request.method not in ("GET", "HEAD", "OPTIONS"):
            perms.append(IsSuperAdmin())
        return perms


class UserViewSet(ScopedModelViewSet):
    queryset = User.objects.select_related("role", "tenant", "customer", "driver")
    serializer_class = UserSerializer
    screen_path = "/users"
    tenant_field = "tenant_id"
    inst_field = "inst_id"
    audit_entity = "user"
    audit_label_field = "username"
    search_fields = ["username", "user_full_name", "email", "mobile"]
    filter_columns = ["role_id", "status", "active", "customer_id", "driver_id"]
    ordering_fields = ["user_id", "username", "user_full_name", "created_at"]
    screen_actions = {"set_password": "edit", "unlock": "edit"}

    def scope_values(self):
        return {}  # tenant / branch are validated inside UserSerializer

    def _check_manageable(self, target):
        actor = self.request.user
        if actor.is_super_admin or target.user_id == actor.user_id:
            return
        if services.role_rank(target.role_code) <= services.role_rank(actor.role_code):
            raise PermissionDenied("You cannot manage a user with an equal or higher role.")

    def perform_update(self, serializer):
        self._check_manageable(serializer.instance)
        if serializer.instance.user_id == self.request.user.user_id and "role" in serializer.validated_data \
                and serializer.validated_data["role"].role_id != self.request.user.role_id:
            raise PermissionDenied("You cannot change your own role.")
        serializer.save(updated_at=timezone.now())
        self.audit("UPDATE", serializer.instance)

    @transaction.atomic
    def perform_destroy(self, instance):
        if instance.user_id == self.request.user.user_id:
            raise PermissionDenied("You cannot deactivate your own account.")
        self._check_manageable(instance)
        instance.active = False
        instance.status = "INACTIVE"
        instance.updated_at = timezone.now()
        instance.save(update_fields=["active", "status", "updated_at"])
        services.revoke_all_tokens(instance.user_id)
        self.audit("DELETE", instance)

    @extend_schema(request=SetPasswordSerializer, responses={204: None})
    @action(detail=True, methods=["post"], url_path="set-password")
    def set_password(self, request, pk=None):
        target = self.get_object()
        self._check_manageable(target)
        s = SetPasswordSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        services.set_password(target, s.validated_data["password"])
        write_audit(request.user, "UPDATE", "user", target.user_id, "Password reset by admin")
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=None, responses=UserSerializer)
    @action(detail=True, methods=["post"])
    def unlock(self, request, pk=None):
        target = self.get_object()
        self._check_manageable(target)
        target.failed_attempts = 0
        target.lockout_until = None
        if target.status == "LOCKED":
            target.status = "ACTIVE"
        target.save(update_fields=["failed_attempts", "lockout_until", "status"])
        write_audit(request.user, "UPDATE", "user", target.user_id, "Unlocked")
        return Response(self.get_serializer(target).data)

    @extend_schema(responses=inline_serializer("AssignableRoles", {"role_id": serializers.IntegerField(),
                                                                   "role_code": serializers.CharField()}, many=True))
    @action(detail=False, methods=["get"], url_path="assignable-roles")
    def assignable_roles(self, request):
        actor = request.user
        roles = Role.objects.filter(active=True)
        data = [{"role_id": r.role_id, "role_code": r.role_code, "role_description": r.role_description}
                for r in roles if actor.is_super_admin or services.role_rank(r.role_code) > services.role_rank(actor.role_code)]
        return Response(data)
