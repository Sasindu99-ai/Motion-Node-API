from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.services.authorization import is_staff_or_superadmin, is_superadmin


class IsSuperAdmin(BasePermission):
    """Allow access only to active users with the superadmin role."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return is_superadmin(request.user)


class IsStaffOrSuperAdmin(BasePermission):
    """Allow access only to active staff or superadmin users."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return is_staff_or_superadmin(request.user)
