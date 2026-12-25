from django.urls import path

from .views import (
    CsrfTokenView,
    LoginView,
    LogoutView,
    ManagedUserDetailView,
    ManagedUserListCreateView,
    MeView,
    PasswordChangeView,
)

urlpatterns = [
    path("auth/csrf/", CsrfTokenView.as_view(), name="auth-csrf"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/me/", MeView.as_view(), name="auth-me"),
    path("auth/password/", PasswordChangeView.as_view(), name="auth-password"),
    path("users/", ManagedUserListCreateView.as_view(), name="user-list-create"),
    path("users/<int:user_id>/", ManagedUserDetailView.as_view(), name="user-detail"),
]
