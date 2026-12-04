import jwt
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from .tokens import decode_access_token


class JWTAuthentication(BaseAuthentication):
    """Bearer-token authentication backed by admn_user_master."""

    keyword = b"bearer"

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword:
            return None
        if len(parts) != 2:
            raise exceptions.AuthenticationFailed("Invalid authorization header.")
        try:
            payload = decode_access_token(parts[1].decode("utf-8"))
        except jwt.ExpiredSignatureError:
            raise exceptions.AuthenticationFailed("Access token expired.", code="token_expired")
        except jwt.InvalidTokenError:
            raise exceptions.AuthenticationFailed("Invalid access token.", code="token_invalid")

        from apps.accounts.models import User

        user = User.objects.select_related("role").filter(pk=payload["sub"]).first()
        if user is None or not user.can_login:
            raise exceptions.AuthenticationFailed("User is inactive or no longer exists.", code="user_inactive")
        request._request._api_user_id = user.user_id
        return user, payload

    def authenticate_header(self, request):
        return 'Bearer realm="api"'
