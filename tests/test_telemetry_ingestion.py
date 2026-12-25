import uuid
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, UserRole
from apps.devices.models import (
    AccessPermissionLevel,
    AcquisitionState,
    Device,
    DeviceModel,
    DeviceModelSensor,
    DeviceSensor,
    SensorType,
)
from apps.devices.services.credentials import issue_device_credential
from apps.telemetry.models import (
    EnvironmentalSample,
    GnssFix,
    ImuSample,
    QuarantinedBatch,
    RecordingSession,
    SessionState,
    TelemetryBatch,
)

User = get_user_model()


@pytest.fixture(autouse=True)
def _clear_throttle_cache() -> None:
    cache.clear()


@pytest.fixture
def telemetry_setup(db: None) -> dict[str, Any]:
    superadmin = User.objects.create_superuser(
        username="sa_tel", email="sa_tel@example.com", password="Password!123"
    )
    owner_a = User.objects.create_user(
        username="own_a", email="own_a@example.com", password="Password!123", role=UserRole.USER
    )
    owner_b = User.objects.create_user(
        username="own_b", email="own_b@example.com", password="Password!123", role=UserRole.USER
    )
    staff_viewer = User.objects.create_user(
        username="sv_1", email="sv_1@example.com", password="Password!123", role=UserRole.STAFF
    )
    staff_manager = User.objects.create_user(
        username="sm_1", email="sm_1@example.com", password="Password!123", role=UserRole.STAFF
    )

    imu = SensorType.objects.get(code="imu")
    gnss = SensorType.objects.get(code="gnss")
    pressure = SensorType.objects.get(code="pressure")
    temperature = SensorType.objects.get(code="temperature")

    full_model = DeviceModel.objects.create(code="MN-FULL", name="MotionNode Full")
    for st in (imu, gnss, pressure, temperature):
        DeviceModelSensor.objects.create(device_model=full_model, sensor_type=st, is_optional=False)

    imu_model = DeviceModel.objects.create(code="MN-IMU-ONLY", name="MotionNode IMU Only")
    DeviceModelSensor.objects.create(device_model=imu_model, sensor_type=imu, is_optional=False)

    dev_a = Device.objects.create(serial_number="MN-A1", device_model=full_model, owner=owner_a)
    for st in (imu, gnss, pressure, temperature):
        DeviceSensor.objects.create(device=dev_a, sensor_type=st)
    _, token_a = issue_device_credential(device=dev_a, actor=superadmin, label="test-a")

    dev_b = Device.objects.create(serial_number="MN-B1", device_model=imu_model, owner=owner_b)
    DeviceSensor.objects.create(device=dev_b, sensor_type=imu)
    _, token_b = issue_device_credential(device=dev_b, actor=superadmin, label="test-b")

    sa_client = APIClient()
    sa_client.force_authenticate(user=superadmin)
    sa_client.post(
        f"/api/v1/devices/{dev_a.pk}/access-grants/",
        {"user": staff_viewer.pk, "permission_level": AccessPermissionLevel.VIEWER},
        format="json",
    )
    sa_client.post(
        f"/api/v1/devices/{dev_a.pk}/access-grants/",
        {"user": staff_manager.pk, "permission_level": AccessPermissionLevel.MANAGER},
        format="json",
    )

    return {
        "superadmin": superadmin,
        "owner_a": owner_a,
        "owner_b": owner_b,
        "staff_viewer": staff_viewer,
        "staff_manager": staff_manager,
        "dev_a": dev_a,
        "token_a": token_a,
        "dev_b": dev_b,
        "token_b": token_b,
    }


def _make_imu_sample(seq: int, mono_us: int) -> dict[str, Any]:
    return {
        "sequence": seq,
        "time_monotonic_us": mono_us,
        "time_utc": None,
        "accel_m_s2": [0.02, -0.01, 9.80],
        "gyro_rad_s": [0.001, 0.0, -0.002],
        "mag_uT": [21.1, 3.4, -41.2],
        "quat_wxyz": [1.0, 0.0, 0.0, 0.0],
    }


def _make_batch(
    *,
    serial: str,
    session_id: uuid.UUID,
    batch_id: uuid.UUID,
    batch_sequence: int = 1,
    imu: list[dict[str, Any]] | None = None,
    gnss: list[dict[str, Any]] | None = None,
    environment: list[dict[str, Any]] | None = None,
    schema_version: int = 1,
) -> dict[str, Any]:
    return {
        "schema_version": schema_version,
        "device_serial": serial,
        "session_id": str(session_id),
        "batch_id": str(batch_id),
        "batch_sequence": batch_sequence,
        "samples": {
            "imu": imu if imu is not None else [],
            "gnss": gnss if gnss is not None else [],
            "environment": environment if environment is not None else [],
        },
    }


@pytest.mark.django_db
def test_session_lifecycle_ingestion_and_rate_calculation(telemetry_setup: dict[str, Any]) -> None:
    dev_a: Device = telemetry_setup["dev_a"]
    dev_client = APIClient()
    dev_client.credentials(HTTP_AUTHORIZATION=f"Device {telemetry_setup['token_a']}")
    session_id = uuid.uuid4()

    start_res = dev_client.post(
        "/api/device/v1/sessions/",
        {"session_id": str(session_id), "device_serial": "MN-A1", "title": "Motor Rig Run 1"},
        format="json",
    )
    assert start_res.status_code == 201
    dev_a.status.refresh_from_db()
    assert dev_a.status.acquisition_state == AcquisitionState.RECORDING
    assert dev_a.status.active_session_id == session_id

    batch_id = uuid.uuid4()
    payload = _make_batch(
        serial="MN-A1",
        session_id=session_id,
        batch_id=batch_id,
        batch_sequence=1,
        imu=[_make_imu_sample(i, i * 5000) for i in range(6)],
        gnss=[
            {
                "sequence": 0,
                "time_monotonic_us": 1000,
                "lat_deg": 7.25,
                "lon_deg": 80.59,
                "alt_m": 500.0,
                "fix_quality": 3,
                "satellites": 9,
            }
        ],
        environment=[
            {
                "sequence": 0,
                "time_monotonic_us": 1000,
                "pressure_pa": 100800.0,
                "temperature_c": 27.5,
            }
        ],
    )
    ingest_res = dev_client.post("/api/device/v1/telemetry/batches/", payload, format="json")
    assert ingest_res.status_code == 201
    body = ingest_res.json()
    assert body["duplicate"] is False
    assert body["accepted_sequences"]["imu"] == {"first": 0, "last": 5, "inserted": 6, "deduplicated": 0}
    assert body["accepted_sequences"]["gnss"] == {"first": 0, "last": 0, "inserted": 1, "deduplicated": 0}
    assert body["accepted_sequences"]["environment"] == {
        "first": 0,
        "last": 0,
        "inserted": 1,
        "deduplicated": 0,
    }

    stored_batch = TelemetryBatch.objects.get(device=dev_a, batch_id=batch_id)
    assert stored_batch.raw_payload["batch_id"] == str(batch_id)
    assert ImuSample.objects.filter(session_id=session_id).count() == 6
    assert GnssFix.objects.filter(session_id=session_id).count() == 1
    assert EnvironmentalSample.objects.filter(session_id=session_id).count() == 1

    stop_res = dev_client.post(f"/api/device/v1/sessions/{session_id}/stop/", {}, format="json")
    assert stop_res.status_code == 200
    assert stop_res.json()["state"] == SessionState.CLOSED
    # 6 samples spaced 5000 us apart => 200.0 Hz effective rate
    assert stop_res.json()["effective_imu_rate_hz"] == 200.0
    dev_a.status.refresh_from_db()
    assert dev_a.status.acquisition_state == AcquisitionState.IDLE
    assert dev_a.status.active_session_id is None


@pytest.mark.django_db
def test_idempotency_conflict_and_partial_sequence_overlap(telemetry_setup: dict[str, Any]) -> None:
    dev_client = APIClient()
    dev_client.credentials(HTTP_AUTHORIZATION=f"Device {telemetry_setup['token_a']}")
    session_id = uuid.uuid4()
    batch_1_id = uuid.uuid4()

    batch_1 = _make_batch(
        serial="MN-A1",
        session_id=session_id,
        batch_id=batch_1_id,
        batch_sequence=1,
        imu=[_make_imu_sample(i, i * 5000) for i in range(0, 10)],
    )
    res1 = dev_client.post("/api/device/v1/telemetry/batches/", batch_1, format="json")
    assert res1.status_code == 201

    # Exact retry returns 200 OK with duplicate=True and inserts 0 new rows
    retry_res = dev_client.post("/api/device/v1/telemetry/batches/", batch_1, format="json")
    assert retry_res.status_code == 200
    assert retry_res.json()["duplicate"] is True
    assert ImuSample.objects.filter(session_id=session_id).count() == 10

    # Reusing batch_id with a different session_id yields 409 Conflict
    conflict_payload = _make_batch(
        serial="MN-A1",
        session_id=uuid.uuid4(),
        batch_id=batch_1_id,
        batch_sequence=1,
        imu=[_make_imu_sample(0, 0)],
    )
    conflict_res = dev_client.post("/api/device/v1/telemetry/batches/", conflict_payload, format="json")
    assert conflict_res.status_code == 409

    # Overlapping sequences across a distinct batch_id deduplicate without double-counting
    batch_2 = _make_batch(
        serial="MN-A1",
        session_id=session_id,
        batch_id=uuid.uuid4(),
        batch_sequence=2,
        imu=[_make_imu_sample(i, i * 5000) for i in range(5, 15)],
    )
    res2 = dev_client.post("/api/device/v1/telemetry/batches/", batch_2, format="json")
    assert res2.status_code == 201
    assert res2.json()["accepted_sequences"]["imu"] == {
        "first": 5,
        "last": 14,
        "inserted": 5,
        "deduplicated": 5,
    }
    session = RecordingSession.objects.get(pk=session_id)
    assert session.imu_sample_count == 15
    assert ImuSample.objects.filter(session_id=session_id).count() == 15


@pytest.mark.django_db
def test_quarantine_capability_schema_ranges_and_wifi_guard(telemetry_setup: dict[str, Any]) -> None:
    dev_a: Device = telemetry_setup["dev_a"]
    dev_b: Device = telemetry_setup["dev_b"]
    client_a = APIClient()
    client_a.credentials(HTTP_AUTHORIZATION=f"Device {telemetry_setup['token_a']}")
    client_b = APIClient()
    client_b.credentials(HTTP_AUTHORIZATION=f"Device {telemetry_setup['token_b']}")
    session_a = uuid.uuid4()
    session_b = uuid.uuid4()

    # Unsupported GNSS capability on IMU-only device -> 400 + quarantined
    cap_payload = _make_batch(
        serial="MN-B1",
        session_id=session_b,
        batch_id=uuid.uuid4(),
        gnss=[{"sequence": 0, "time_monotonic_us": 1000, "lat_deg": 7.25, "lon_deg": 80.59}],
    )
    assert client_b.post("/api/device/v1/telemetry/batches/", cap_payload, format="json").status_code == 400
    assert QuarantinedBatch.objects.filter(device=dev_b, reason_code="unsupported_sensor_capability").exists()

    # Unsupported schema_version -> 400 + quarantined
    schema_payload = _make_batch(
        serial="MN-A1",
        session_id=session_a,
        batch_id=uuid.uuid4(),
        schema_version=99,
        imu=[_make_imu_sample(0, 0)],
    )
    assert (
        client_a.post("/api/device/v1/telemetry/batches/", schema_payload, format="json").status_code == 400
    )
    assert QuarantinedBatch.objects.filter(device=dev_a, reason_code="unsupported_schema_version").exists()

    # Out-of-range pressure (hPa instead of Pa) and non-unit quaternion -> 400 + quarantined + rollback
    bad_range = _make_batch(
        serial="MN-A1",
        session_id=session_a,
        batch_id=uuid.uuid4(),
        imu=[{**_make_imu_sample(0, 0), "quat_wxyz": [2.0, 0.0, 0.0, 0.0]}],
        environment=[{"sequence": 0, "time_monotonic_us": 1000, "pressure_pa": 1013.25}],
    )
    assert client_a.post("/api/device/v1/telemetry/batches/", bad_range, format="json").status_code == 400
    assert ImuSample.objects.filter(session_id=session_a).count() == 0
    assert QuarantinedBatch.objects.filter(device=dev_a, reason_code="validation_error").exists()

    # Forbidden Wi-Fi password -> 400 and NEVER persisted in QuarantinedBatch
    wifi_payload = {
        **_make_batch(
            serial="MN-A1", session_id=session_a, batch_id=uuid.uuid4(), imu=[_make_imu_sample(0, 0)]
        ),
        "wifi_password": "top-secret-password",
    }
    count_before = QuarantinedBatch.objects.count()
    assert client_a.post("/api/device/v1/telemetry/batches/", wifi_payload, format="json").status_code == 400
    assert QuarantinedBatch.objects.count() == count_before


@pytest.mark.django_db
def test_cross_device_post_close_archive_and_human_authorization(telemetry_setup: dict[str, Any]) -> None:
    dev_a: Device = telemetry_setup["dev_a"]
    owner_a = telemetry_setup["owner_a"]
    owner_b = telemetry_setup["owner_b"]
    staff_viewer = telemetry_setup["staff_viewer"]
    staff_manager = telemetry_setup["staff_manager"]

    client_a = APIClient()
    client_a.credentials(HTTP_AUTHORIZATION=f"Device {telemetry_setup['token_a']}")
    client_b = APIClient()
    client_b.credentials(HTTP_AUTHORIZATION=f"Device {telemetry_setup['token_b']}")

    # Out-of-order batch auto-creates session, then stop, then delayed tail batch accepted
    session_id = uuid.uuid4()
    b1 = _make_batch(
        serial="MN-A1",
        session_id=session_id,
        batch_id=uuid.uuid4(),
        batch_sequence=1,
        imu=[_make_imu_sample(i, i * 5000) for i in range(0, 10)],
    )
    assert client_a.post("/api/device/v1/telemetry/batches/", b1, format="json").status_code == 201
    assert client_a.post(f"/api/device/v1/sessions/{session_id}/stop/", {}, format="json").status_code == 200
    b2 = _make_batch(
        serial="MN-A1",
        session_id=session_id,
        batch_id=uuid.uuid4(),
        batch_sequence=2,
        imu=[_make_imu_sample(i, i * 5000) for i in range(10, 12)],
    )
    assert client_a.post("/api/device/v1/telemetry/batches/", b2, format="json").status_code == 201

    # Device B cannot write to Device A's session
    b_spoof = _make_batch(
        serial="MN-B1",
        session_id=session_id,
        batch_id=uuid.uuid4(),
        imu=[_make_imu_sample(20, 100000)],
    )
    assert client_b.post("/api/device/v1/telemetry/batches/", b_spoof, format="json").status_code == 403

    # Auth separation: human rejected on device endpoint, device rejected on human endpoint
    owner_a_client = APIClient()
    owner_a_client.force_authenticate(user=owner_a)
    assert owner_a_client.post("/api/device/v1/telemetry/batches/", b2, format="json").status_code in (
        401,
        403,
    )
    assert client_a.get(f"/api/v1/sessions/{session_id}/").status_code in (401, 403)

    # Unrelated user gets 404
    owner_b_client = APIClient()
    owner_b_client.force_authenticate(user=owner_b)
    assert owner_b_client.get(f"/api/v1/sessions/{session_id}/").status_code == 404

    # VIEWER staff can read sessions and readings (since_sequence + stride) but cannot edit or archive
    viewer_client = APIClient()
    viewer_client.force_authenticate(user=staff_viewer)
    readings = viewer_client.get(
        f"/api/v1/sessions/{session_id}/readings/?stream=imu&since_sequence=3&downsample_stride=2"
    )
    assert readings.status_code == 200
    assert [row["sequence"] for row in readings.json()["imu"]] == [4, 6, 8, 10]
    assert (
        viewer_client.patch(f"/api/v1/sessions/{session_id}/", {"title": "No"}, format="json").status_code
        == 403
    )
    assert viewer_client.post(f"/api/v1/sessions/{session_id}/archive/").status_code == 403
    assert viewer_client.get(f"/api/v1/devices/{dev_a.pk}/quarantined-batches/").status_code == 403

    # MANAGER staff can archive (blocks subsequent device uploads with 409) and unarchive
    manager_client = APIClient()
    manager_client.force_authenticate(user=staff_manager)
    assert manager_client.post(f"/api/v1/sessions/{session_id}/archive/").status_code == 200
    assert AuditLog.objects.filter(action="session.archived", target_id=str(session_id)).exists()

    b3 = _make_batch(
        serial="MN-A1",
        session_id=session_id,
        batch_id=uuid.uuid4(),
        batch_sequence=3,
        imu=[_make_imu_sample(30, 150000)],
    )
    assert client_a.post("/api/device/v1/telemetry/batches/", b3, format="json").status_code == 409

    assert owner_a_client.post(f"/api/v1/sessions/{session_id}/unarchive/").status_code == 200
    assert AuditLog.objects.filter(action="session.unarchived", target_id=str(session_id)).exists()
