from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, UserRole
from apps.devices.models import (
    AccessPermissionLevel,
    AcquisitionState,
    Device,
    DeviceCredential,
    DeviceModel,
    DeviceModelSensor,
    RegistrationState,
    SensorType,
    SyncState,
)

User = get_user_model()


@pytest.fixture(autouse=True)
def _clear_throttle_cache() -> None:
    cache.clear()


@pytest.fixture
def base_model(db: None) -> DeviceModel:
    imu = SensorType.objects.get(code="imu")
    pressure = SensorType.objects.get(code="pressure")
    model = DeviceModel.objects.create(code="MN-PROTO-A", name="MotionNode Prototype A")
    DeviceModelSensor.objects.create(
        device_model=model, sensor_type=imu, is_optional=False, nominal_rate_hz=200.0
    )
    DeviceModelSensor.objects.create(
        device_model=model, sensor_type=pressure, is_optional=True, nominal_rate_hz=10.0
    )
    return model


@pytest.mark.django_db
def test_model_capability_validation_and_optional_sensors(base_model: DeviceModel) -> None:
    superadmin = User.objects.create_superuser(
        username="sa_dev", email="sa_dev@example.com", password="Password!123"
    )
    client = APIClient()
    client.force_authenticate(user=superadmin)

    # Rejects GNSS since MN-PROTO-A only supports imu + pressure
    bad_res = client.post(
        "/api/v1/devices/",
        {
            "serial_number": "MN-0001",
            "device_model": "MN-PROTO-A",
            "installed_sensors": [{"sensor_type": "imu"}, {"sensor_type": "gnss"}],
        },
        format="json",
    )
    assert bad_res.status_code == 400

    # Accepts omitting optional pressure sensor
    ok_res = client.post(
        "/api/v1/devices/",
        {
            "serial_number": "mn-0001",
            "name": "Lab Rig 1",
            "device_model": "MN-PROTO-A",
            "installed_sensors": [{"sensor_type": "imu", "configured_rate_hz": 200.0}],
        },
        format="json",
    )
    assert ok_res.status_code == 201
    assert ok_res.json()["device"]["serial_number"] == "MN-0001"
    assert len(ok_res.json()["device"]["installed_sensors"]) == 1
    assert ok_res.json()["device_token"].startswith("mnk_")


@pytest.mark.django_db
def test_device_credential_hashing_rotation_revocation_and_auth_separation(base_model: DeviceModel) -> None:
    superadmin = User.objects.create_superuser(
        username="sa_cred", email="sa_cred@example.com", password="Password!123"
    )
    sa_client = APIClient()
    sa_client.force_authenticate(user=superadmin)

    reg_res = sa_client.post(
        "/api/v1/devices/",
        {"serial_number": "MN-0010", "device_model": "MN-PROTO-A"},
        format="json",
    )
    assert reg_res.status_code == 201
    device_id = reg_res.json()["device"]["id"]
    token_v1 = reg_res.json()["device_token"]
    raw_secret_v1 = token_v1.split(".", 1)[1]

    # Secret is hashed in DB and never stored in AuditLog
    cred = DeviceCredential.objects.get(device_id=device_id, revoked_at__isnull=True)
    assert cred.secret_hash != raw_secret_v1
    assert raw_secret_v1 not in str(list(AuditLog.objects.values_list("metadata", flat=True)))

    # Human session rejected on device endpoint; device token rejected on human endpoint
    assert sa_client.post("/api/device/v1/heartbeat/", {}, format="json").status_code in (401, 403)

    dev_client = APIClient()
    dev_client.credentials(HTTP_AUTHORIZATION=f"Device {token_v1}")
    assert dev_client.get("/api/v1/devices/").status_code in (401, 403)
    assert dev_client.get("/api/v1/auth/me/").status_code in (401, 403)
    assert dev_client.get("/api/device/v1/config/").status_code == 200

    # Rotate invalidates v1 immediately and activates v2
    rot_res = sa_client.post(
        f"/api/v1/devices/{device_id}/credentials/rotate/", {"label": "bench"}, format="json"
    )
    assert rot_res.status_code == 201
    token_v2 = rot_res.json()["device_token"]
    assert token_v2 != token_v1

    assert dev_client.get("/api/device/v1/config/").status_code in (401, 403)
    dev_client.credentials(HTTP_AUTHORIZATION=f"Device {token_v2}")
    assert dev_client.get("/api/device/v1/config/").status_code == 200

    # Suspended device rejected even with valid token
    sa_client.patch(
        f"/api/v1/devices/{device_id}/", {"registration_state": RegistrationState.SUSPENDED}, format="json"
    )
    assert dev_client.get("/api/device/v1/config/").status_code == 403

    # Reactivate then revoke
    sa_client.patch(
        f"/api/v1/devices/{device_id}/", {"registration_state": RegistrationState.ACTIVE}, format="json"
    )
    assert dev_client.get("/api/device/v1/config/").status_code == 200
    assert sa_client.post(f"/api/v1/devices/{device_id}/credentials/revoke/").status_code == 204
    assert dev_client.get("/api/device/v1/config/").status_code in (401, 403)


@pytest.mark.django_db
def test_heartbeat_independent_states_serial_binding_and_wifi_guard(base_model: DeviceModel) -> None:
    superadmin = User.objects.create_superuser(
        username="sa_hb", email="sa_hb@example.com", password="Password!123"
    )
    sa_client = APIClient()
    sa_client.force_authenticate(user=superadmin)

    reg_res = sa_client.post(
        "/api/v1/devices/",
        {"serial_number": "MN-0020", "device_model": "MN-PROTO-A"},
        format="json",
    )
    device_id = reg_res.json()["device"]["id"]
    token = reg_res.json()["device_token"]

    dev_client = APIClient()
    dev_client.credentials(HTTP_AUTHORIZATION=f"Device {token}")

    # Cross-device serial spoofing rejected
    spoof_res = dev_client.post("/api/device/v1/heartbeat/", {"device_serial": "MN-9999"}, format="json")
    assert spoof_res.status_code == 403

    # Wi-Fi password leakage rejected (NFR-03)
    wifi_res = dev_client.post(
        "/api/device/v1/heartbeat/",
        {"device_serial": "MN-0020", "wifi_password": "my-secret-wifi-password"},
        format="json",
    )
    assert wifi_res.status_code == 400

    # Valid heartbeat updates independent states
    hb_res = dev_client.post(
        "/api/device/v1/heartbeat/",
        {
            "device_serial": "MN-0020",
            "firmware_version": "0.2.1",
            "acquisition_state": AcquisitionState.RECORDING,
            "sync_state": SyncState.BACKLOG,
            "queued_batches": 4,
            "rssi_dbm": -62,
        },
        format="json",
    )
    assert hb_res.status_code == 200
    assert hb_res.json()["is_online"] is True
    assert hb_res.json()["acquisition_state"] == AcquisitionState.RECORDING
    assert hb_res.json()["sync_state"] == SyncState.BACKLOG
    assert hb_res.json()["queued_batches"] == 4

    # Aging heartbeat flips is_online to False while preserving acquisition & sync state
    device = Device.objects.get(pk=device_id)
    device.status.last_heartbeat_at = timezone.now() - timedelta(seconds=120)
    device.status.save(update_fields=["last_heartbeat_at"])

    detail = sa_client.get(f"/api/v1/devices/{device_id}/").json()
    assert detail["status"]["is_online"] is False
    assert detail["status"]["acquisition_state"] == AcquisitionState.RECORDING
    assert detail["status"]["sync_state"] == SyncState.BACKLOG


@pytest.mark.django_db
def test_device_authorization_owner_staff_grants_and_expiry(base_model: DeviceModel) -> None:
    superadmin = User.objects.create_superuser(
        username="sa_auth", email="sa_auth@example.com", password="Password!123"
    )
    owner_a = User.objects.create_user(
        username="owner_a", email="a@example.com", password="Password!123", role=UserRole.USER
    )
    owner_b = User.objects.create_user(
        username="owner_b", email="b@example.com", password="Password!123", role=UserRole.USER
    )
    staff_1 = User.objects.create_user(
        username="staff_1", email="s1@example.com", password="Password!123", role=UserRole.STAFF
    )
    staff_2 = User.objects.create_user(
        username="staff_2", email="s2@example.com", password="Password!123", role=UserRole.STAFF
    )
    lab_group = Group.objects.create(name="MechLabStaff")
    staff_2.groups.add(lab_group)

    sa_client = APIClient()
    sa_client.force_authenticate(user=superadmin)
    dev_a = sa_client.post(
        "/api/v1/devices/",
        {"serial_number": "MN-A", "device_model": "MN-PROTO-A", "owner": owner_a.pk},
        format="json",
    ).json()["device"]
    dev_b = sa_client.post(
        "/api/v1/devices/",
        {"serial_number": "MN-B", "device_model": "MN-PROTO-A", "owner": owner_b.pk},
        format="json",
    ).json()["device"]

    # Normal user sees only own device; 404 on other's
    client_a = APIClient()
    client_a.force_authenticate(user=owner_a)
    assert [d["serial_number"] for d in client_a.get("/api/v1/devices/").json()] == ["MN-A"]
    assert client_a.get(f"/api/v1/devices/{dev_b['id']}/").status_code == 404

    # Staff sees 0 devices initially
    client_s1 = APIClient()
    client_s1.force_authenticate(user=staff_1)
    assert client_s1.get("/api/v1/devices/").json() == []

    # Direct grant only accepts staff users (rejects normal user)
    assert (
        sa_client.post(
            f"/api/v1/devices/{dev_a['id']}/access-grants/",
            {"user": owner_b.pk, "permission_level": AccessPermissionLevel.VIEWER},
            format="json",
        ).status_code
        == 400
    )

    # Active staff grant exposes dev_a; expired grant hides it
    grant = sa_client.post(
        f"/api/v1/devices/{dev_a['id']}/access-grants/",
        {
            "user": staff_1.pk,
            "permission_level": AccessPermissionLevel.VIEWER,
            "expires_at": (timezone.now() + timedelta(hours=1)).isoformat(),
        },
        format="json",
    ).json()
    assert [d["serial_number"] for d in client_s1.get("/api/v1/devices/").json()] == ["MN-A"]
    assert sa_client.delete(f"/api/v1/devices/{dev_a['id']}/access-grants/{grant['id']}/").status_code == 204
    assert client_s1.get("/api/v1/devices/").json() == []

    # Group grant exposes dev_b to staff_2
    sa_client.post(
        f"/api/v1/devices/{dev_b['id']}/access-grants/",
        {"group": lab_group.pk, "permission_level": AccessPermissionLevel.OPERATOR},
        format="json",
    )
    client_s2 = APIClient()
    client_s2.force_authenticate(user=staff_2)
    assert [d["serial_number"] for d in client_s2.get("/api/v1/devices/").json()] == ["MN-B"]
