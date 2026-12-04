"""Authentication workflows on admn_user_master / refresh_tokens."""
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed

from apps.common.audit import write_audit
from apps.common.constants import Roles
from apps.common.hashers import check_password, make_password
from apps.common.permissions import get_role_rights
from apps.common.tokens import create_access_token, hash_token, new_refresh_token

from .models import RefreshToken, User

logger = logging.getLogger("apps.auth")
GENERIC_LOGIN_ERROR = "Invalid username or password."


def authenticate_user(username: str, password: str) -> User:
    user = User.objects.select_related("role").filter(username=username).first()
    if user is None:
        user = User.objects.select_related("role").filter(username__iexact=username).first()
    if user is None:
        logger.info("Login failed: unknown user %s", username)
        raise AuthenticationFailed(GENERIC_LOGIN_ERROR, code="invalid_credentials")
    if user.is_locked:
        raise AuthenticationFailed("Account is temporarily locked. Try again later.", code="account_locked")
    if not check_password(password, user.password_hash):
        user.failed_attempts = (user.failed_attempts or 0) + 1
        fields = ["failed_attempts"]
        if user.failed_attempts >= settings.AUTH_MAX_FAILED_ATTEMPTS:
            user.lockout_until = timezone.now() + timedelta(minutes=settings.AUTH_LOCKOUT_MINUTES)
            user.failed_attempts = 0
            fields.append("lockout_until")
            logger.warning("User %s locked out after repeated failures", user.username)
        user.save(update_fields=fields)
        raise AuthenticationFailed(GENERIC_LOGIN_ERROR, code="invalid_credentials")
    if not user.can_login:
        raise AuthenticationFailed("Account is inactive.", code="user_inactive")
    if user.failed_attempts or user.lockout_until:
        user.failed_attempts = 0
        user.lockout_until = None
        user.save(update_fields=["failed_attempts", "lockout_until"])
    return user


@transaction.atomic
def issue_tokens(user: User) -> dict:
    access, expires_in = create_access_token(user)
    refresh = new_refresh_token()
    now = timezone.now()
    RefreshToken.objects.create(user=user, token_hash=hash_token(refresh),
                                expires_at=now + settings.JWT["REFRESH_TTL"], created_at=now)
    return {"access": access, "refresh": refresh, "token_type": "Bearer", "expires_in": expires_in}


@transaction.atomic
def rotate_refresh_token(raw_token: str) -> tuple[User, dict]:
    now = timezone.now()
    token = (RefreshToken.objects.select_for_update().select_related("user", "user__role")
             .filter(token_hash=hash_token(raw_token)).first())
    if token is None:
        raise AuthenticationFailed("Invalid refresh token.", code="token_invalid")
    if token.revoked_at is not None:
        # Reuse of a rotated token: revoke the whole family for safety.
        RefreshToken.objects.filter(user_id=token.user_id, revoked_at__isnull=True).update(revoked_at=now)
        logger.warning("Refresh token reuse detected for user %s", token.user_id)
        raise AuthenticationFailed("Refresh token has been revoked.", code="token_revoked")
    if token.expires_at <= now:
        raise AuthenticationFailed("Refresh token expired.", code="token_expired")
    user = token.user
    if not user.can_login:
        raise AuthenticationFailed("Account is inactive.", code="user_inactive")
    token.revoked_at = now
    token.save(update_fields=["revoked_at"])
    return user, issue_tokens(user)


def revoke_refresh_token(raw_token: str, user: User):
    RefreshToken.objects.filter(token_hash=hash_token(raw_token), user=user, revoked_at__isnull=True) \
        .update(revoked_at=timezone.now())


def revoke_all_tokens(user_id: int):
    RefreshToken.objects.filter(user_id=user_id, revoked_at__isnull=True).update(revoked_at=timezone.now())


def change_password(user: User, current: str, new: str):
    if not check_password(current, user.password_hash):
        raise AuthenticationFailed("Current password is incorrect.", code="invalid_credentials")
    set_password(user, new)
    write_audit(user, "UPDATE", "password", user.user_id, "Password changed")


def set_password(user: User, new: str):
    user.password_hash = make_password(new)
    user.updated_at = timezone.now()
    user.failed_attempts = 0
    user.lockout_until = None
    user.save(update_fields=["password_hash", "updated_at", "failed_attempts", "lockout_until"])
    revoke_all_tokens(user.user_id)


def build_menu(user: User) -> list[dict]:
    """Modules -> screens the user may view, with add/edit/delete flags (from admn_screen_role_rights)."""
    from apps.administration.models import Module, Screen

    screens = Screen.objects.filter(active=True, mod__active=True).select_related("mod").order_by("mod_id", "screen_id")
    rights = None if user.is_super_admin else get_role_rights(user.role_id)
    modules: dict[int, dict] = {}
    for s in screens:
        if rights is None:
            r = {"view": True, "add": True, "edit": True, "delete": True}
        else:
            r = rights.get(s.ui_path)
            if not r or not r["view"]:
                continue
        mod = modules.setdefault(s.mod_id, {"mod_id": s.mod_id, "mod_name": s.mod.mod_name, "screens": []})
        mod["screens"].append({
            "screen_id": s.screen_id, "screen_name": s.screen_name, "ui_path": s.ui_path,
            "can_view": r["view"], "can_add": r["add"], "can_edit": r["edit"], "can_delete": r["delete"],
        })
    order = {m.mod_id: i for i, m in enumerate(Module.objects.order_by("mod_id"))}
    return sorted(modules.values(), key=lambda m: order.get(m["mod_id"], 0))


def role_rank(code):
    return Roles.RANK.get(code, 99)
