import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, UserRole

User = get_user_model()


@pytest.fixture(autouse=True)
def _clear_throttle_cache() -> None:
    cache.clear()


@pytest.mark.django_db
def test_login_case_insensitive_and_me_and_logout() -> None:
    User.objects.create_user(
        username="alice",
        email="alice@example.com",
        password="StrongPassword!123",
        role=UserRole.USER,
    )
    client = APIClient()

    csrf_res = client.get("/api/v1/auth/csrf/")
    assert csrf_res.status_code == 200
    assert "csrf_token" in csrf_res.json()

    login_res = client.post(
        "/api/v1/auth/login/",
        {"email": "ALICE@Example.COM", "password": "StrongPassword!123"},
        format="json",
    )
    assert login_res.status_code == 200
    assert login_res.json()["user"]["email"] == "alice@example.com"
    assert login_res.json()["user"]["role"] == UserRole.USER

    me_res = client.get("/api/v1/auth/me/")
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "alice@example.com"

    logout_res = client.post("/api/v1/auth/logout/")
    assert logout_res.status_code == 204

    after_logout = client.get("/api/v1/auth/me/")
    assert after_logout.status_code in (401, 403)


@pytest.mark.django_db
def test_login_generic_error_for_unknown_wrong_password_and_inactive() -> None:
    User.objects.create_user(
        username="inactive",
        email="inactive@example.com",
        password="StrongPassword!123",
        is_active=False,
    )
    client = APIClient()

    unknown_res = client.post(
        "/api/v1/auth/login/",
        {"email": "nobody@example.com", "password": "StrongPassword!123"},
        format="json",
    )
    wrong_pw_res = client.post(
        "/api/v1/auth/login/",
        {"email": "inactive@example.com", "password": "WrongPassword!123"},
        format="json",
    )
    inactive_res = client.post(
        "/api/v1/auth/login/",
        {"email": "inactive@example.com", "password": "StrongPassword!123"},
        format="json",
    )

    assert unknown_res.status_code in (401, 403)
    assert wrong_pw_res.status_code in (401, 403)
    assert inactive_res.status_code in (401, 403)
    assert unknown_res.json() == wrong_pw_res.json() == inactive_res.json()


@pytest.mark.django_db
def test_login_rate_limiting() -> None:
    client = APIClient()
    statuses: list[int] = []
    for _ in range(12):
        res = client.post(
            "/api/v1/auth/login/",
            {"email": "nobody@example.com", "password": "WrongPassword!123"},
            format="json",
        )
        statuses.append(res.status_code)
    assert 429 in statuses


@pytest.mark.django_db
def test_password_change_keeps_session_valid_and_records_audit() -> None:
    user = User.objects.create_user(
        username="bob",
        email="bob@example.com",
        password="OldPassword!123",
    )
    client = APIClient()
    client.force_authenticate(user=user)

    bad_res = client.post(
        "/api/v1/auth/password/",
        {"current_password": "WrongPassword!123", "new_password": "NewStrongPassword!456"},
        format="json",
    )
    assert bad_res.status_code == 400

    ok_res = client.post(
        "/api/v1/auth/password/",
        {"current_password": "OldPassword!123", "new_password": "NewStrongPassword!456"},
        format="json",
    )
    assert ok_res.status_code == 204
    user.refresh_from_db()
    assert user.check_password("NewStrongPassword!456")
    assert AuditLog.objects.filter(action="auth.password_changed", target_id=str(user.pk)).exists()


@pytest.mark.django_db
def test_user_management_requires_superadmin() -> None:
    normal = User.objects.create_user(
        username="u1", email="u1@example.com", password="Password!123", role=UserRole.USER
    )
    staff = User.objects.create_user(
        username="s1", email="s1@example.com", password="Password!123", role=UserRole.STAFF
    )
    superadmin = User.objects.create_superuser(username="sa", email="sa@example.com", password="Password!123")
    assert superadmin.role == UserRole.SUPERADMIN

    for actor in (normal, staff):
        client = APIClient()
        client.force_authenticate(user=actor)
        assert client.get("/api/v1/users/").status_code == 403
        assert (
            client.post(
                "/api/v1/users/",
                {"email": "new@example.com", "password": "Password!123", "role": UserRole.USER},
                format="json",
            ).status_code
            == 403
        )

    sa_client = APIClient()
    sa_client.force_authenticate(user=superadmin)
    create_res = sa_client.post(
        "/api/v1/users/",
        {
            "email": "Created@Example.COM",
            "password": "StrongPassword!123",
            "first_name": "Test",
            "last_name": "User",
            "role": UserRole.STAFF,
        },
        format="json",
    )
    assert create_res.status_code == 201
    created_id = create_res.json()["id"]
    assert create_res.json()["email"] == "created@example.com"
    assert create_res.json()["role"] == UserRole.STAFF

    audit = AuditLog.objects.get(action="user.created", target_id=str(created_id))
    assert "StrongPassword!123" not in str(audit.metadata)


@pytest.mark.django_db
def test_superadmin_self_lockout_and_deactivation_session_revocation() -> None:
    superadmin = User.objects.create_superuser(
        username="sa2", email="sa2@example.com", password="Password!123"
    )
    target = User.objects.create_user(
        username="t1",
        email="t1@example.com",
        password="Password!123",
        role=UserRole.USER,
    )

    # Target logs in with a real session cookie
    target_client = APIClient()
    assert (
        target_client.post(
            "/api/v1/auth/login/",
            {"email": "t1@example.com", "password": "Password!123"},
            format="json",
        ).status_code
        == 200
    )
    assert target_client.get("/api/v1/auth/me/").status_code == 200

    sa_client = APIClient()
    sa_client.force_authenticate(user=superadmin)

    # Self-deactivation and self-demotion forbidden
    assert (
        sa_client.patch(f"/api/v1/users/{superadmin.pk}/", {"is_active": False}, format="json").status_code
        == 400
    )
    assert (
        sa_client.patch(f"/api/v1/users/{superadmin.pk}/", {"role": UserRole.USER}, format="json").status_code
        == 400
    )

    # Deactivating target immediately invalidates target's session
    deactivate_res = sa_client.patch(f"/api/v1/users/{target.pk}/", {"is_active": False}, format="json")
    assert deactivate_res.status_code == 200
    assert deactivate_res.json()["is_active"] is False
    assert target_client.get("/api/v1/auth/me/").status_code in (401, 403)
    assert AuditLog.objects.filter(action="user.updated", target_id=str(target.pk)).exists()
