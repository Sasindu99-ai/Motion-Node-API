from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.devices.authentication import DevicePrincipal


class IsDevicePrincipal(BasePermission):
    """Allow access only to requests authenticated as a DevicePrincipal."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return isinstance(request.user, DevicePrincipal) and request.user.is_active
