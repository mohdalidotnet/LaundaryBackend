"""Role-based access control driven by admn_screen_role_rights.

Each view declares `screen_path` (an admn_screen_path_settings.ui_path, or a tuple of them).
HTTP methods map to rights: GET/HEAD/OPTIONS -> can_view, POST -> can_add,
PUT/PATCH -> can_edit, DELETE -> can_delete. Views can override per action via
`screen_actions = {"collect": "add"}`. SUPER_ADMIN bypasses screen checks.
"""
from django.core.cache import cache
from rest_framework.permissions import BasePermission

METHOD_RIGHT = {"GET": "view", "HEAD": "view", "OPTIONS": "view", "POST": "add",
                "PUT": "edit", "PATCH": "edit", "DELETE": "delete"}
CACHE_KEY = "rbac:rights:{role_id}"
CACHE_TTL = 120


def get_role_rights(role_id):
    """Return {ui_path: {"view","add","edit","delete" -> bool}} for a role (cached)."""
    key = CACHE_KEY.format(role_id=role_id)
    rights = cache.get(key)
    if rights is None:
        from apps.administration.models import ScreenRoleRight

        rights = {}
        qs = (ScreenRoleRight.objects.filter(role_id=role_id, active=True, screen__active=True)
              .select_related("screen"))
        for r in qs:
            rights[r.screen.ui_path] = {"view": r.can_view, "add": r.can_add, "edit": r.can_edit,
                                        "delete": r.can_delete}
        cache.set(key, rights, CACHE_TTL)
    return rights


SCREENS_KEY = "rbac:screen-paths"


def registered_screen(path, fallback):
    """`path` when that screen is registered in admn_screen_path_settings, else `fallback`.

    Lets a new sub-screen (e.g. /accounts/expenses) take over from the screen that guarded the
    data before (e.g. /accounts) only once its setup command has been run.
    """
    paths = cache.get(SCREENS_KEY)
    if paths is None:
        from apps.administration.models import Screen

        paths = set(Screen.objects.values_list("ui_path", flat=True))
        cache.set(SCREENS_KEY, paths, CACHE_TTL)
    return path if path in paths else fallback


def invalidate_role_rights(role_id=None):
    cache.delete(SCREENS_KEY)
    if role_id is None:
        cache.clear()
    else:
        cache.delete(CACHE_KEY.format(role_id=role_id))


def user_has_right(user, paths, right):
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if user.is_super_admin:
        return True
    if isinstance(paths, str):
        paths = (paths,)
    rights = get_role_rights(user.role_id)
    for path in paths:
        r = rights.get(path)
        # Every right requires view access to the screen as well.
        if r and r["view"] and r.get(right):
            return True
    return False


class HasScreenRight(BasePermission):
    message = "You do not have permission for this screen/action."

    def has_permission(self, request, view):
        paths = getattr(view, "screen_path", None)
        if not paths:
            return True
        action = getattr(view, "action", None)
        right = getattr(view, "screen_actions", {}).get(action) or METHOD_RIGHT.get(request.method, "view")
        return user_has_right(request.user, paths, right)


class IsSuperAdmin(BasePermission):
    message = "Only the platform super admin can do this."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_super_admin)
