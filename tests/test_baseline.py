from unittest.mock import patch

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, IntegrityError
from rest_framework.test import APIClient

User = get_user_model()


@pytest.mark.django_db
def test_health_check_ok() -> None:
    client = APIClient()
    response = client.get("/api/v1/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


@pytest.mark.django_db
def test_health_check_db_unavailable() -> None:
    client = APIClient()
    with patch("apps.core.views.connection.cursor", side_effect=DatabaseError("db down")):
        response = client.get("/api/v1/health/")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "unavailable"}


@pytest.mark.django_db
def test_user_email_is_unique() -> None:
    User.objects.create_user(username="u1", email="same@example.com", password="password123")
    with pytest.raises(IntegrityError):
        User.objects.create_user(username="u2", email="same@example.com", password="password123")


def test_settings_sanity() -> None:
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert settings.TIME_ZONE == "UTC"
    assert settings.USE_TZ is True
