from typing import TYPE_CHECKING

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import AuditLog, User

if TYPE_CHECKING:
    _UserAdminBase = BaseUserAdmin[User]
    _AuditLogAdminBase = admin.ModelAdmin[AuditLog]
else:
    _UserAdminBase = BaseUserAdmin
    _AuditLogAdminBase = admin.ModelAdmin


@admin.register(User)
class UserAdmin(_UserAdminBase):
    list_display = ("email", "username", "first_name", "last_name", "role", "is_active")
    list_filter = ("role", "is_active", "is_staff")
    fieldsets = (*(BaseUserAdmin.fieldsets or ()), ("MotionNode Role", {"fields": ("role",)}))
    add_fieldsets = (*BaseUserAdmin.add_fieldsets, ("MotionNode Role", {"fields": ("role",)}))


@admin.register(AuditLog)
class AuditLogAdmin(_AuditLogAdminBase):
    list_display = ("created_at", "action", "actor", "target_type", "target_id", "ip_address")
    list_filter = ("action", "target_type")
    readonly_fields = ("actor", "action", "target_type", "target_id", "metadata", "ip_address", "created_at")
