import csv
import io
import json
import uuid
from collections.abc import Iterator
from typing import Any, cast

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.http import StreamingHttpResponse
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, UserRole
from apps.devices.models import (
    AccessPermissionLevel,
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
    RecordingSession,
    SessionState,
    TelemetryBatch,
)

User = get_user_model()


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    cache.clear()


@pytest.fixture
def lifecycle_setup(db: None) -> dict[str, Any]:
    superadmin = User.objects.create_superuser(
        username="sa_life", email="sa_life@example.com", password="Password!123"
    )
    owner_a = User.objects.create_user(
        username="own_la", email="own_la@example.com", password="Password!123", role=UserRole.USER
    )
    owner_b = User.objects.create_user(
        username="own_lb", email="own_lb@example.com", password="Password!123", role=UserRole.USER
    )
    staff_viewer = User.objects.create_user(
        username="sv_la", email="sv_la@example.com", password="Password!123", role=UserRole.STAFF
    )
    staff_manager = User.objects.create_user(
        username="sm_la", email="sm_la@example.com", password="Password!123", role=UserRole.STAFF
    )

    imu = SensorType.objects.get(code="imu")
    gnss = SensorType.objects.get(code="gnss")
    pressure = SensorType.objects.get(code="pressure")
    temperature = SensorType.objects.get(code="temperature")
    humidity = SensorType.objects.get(code="humidity")

    model = DeviceModel.objects.create(code="MN-LIFE", name="MotionNode Lifecycle")
    for st in (imu, gnss, pressure, temperature, humidity):
        DeviceModelSensor.objects.create(device_model=model, sensor_type=st, is_optional=False)

    dev_a = Device.objects.create(
        serial_number="MN-LA1",
        name="Bridge Rig Alpha",
        device_model=model,
        owner=owner_a,
    )
    dev_b = Device.objects.create(
        serial_number="MN-LB1",
        name="Track Rig Beta",
        device_model=model,
        owner=owner_b,
    )
    for dev in (dev_a, dev_b):
        for st in (imu, gnss, pressure, temperature, humidity):
            DeviceSensor.objects.create(device=dev, sensor_type=st)

    _, token_a = issue_device_credential(device=dev_a, actor=superadmin, label="life-a")
    _, token_b = issue_device_credential(device=dev_b, actor=superadmin, label="life-b")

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

    def seed_session(
        token: str,
        serial: str,
        title: str,
        *,
        with_samples: bool = True,
        close: bool = True,
    ) -> uuid.UUID:
        sid = uuid.uuid4()
        dev_client = APIClient()
        dev_client.credentials(HTTP_AUTHORIZATION=f"Device {token}")
        start_resp = dev_client.post(
            "/api/device/v1/sessions/",
            {"session_id": str(sid), "device_serial": serial, "title": title},
            format="json",
        )
        assert start_resp.status_code in (200, 201)
        if with_samples:
            batch_resp = dev_client.post(
                "/api/device/v1/telemetry/batches/",
                {
                    "schema_version": 1,
                    "device_serial": serial,
                    "session_id": str(sid),
                    "batch_id": str(uuid.uuid4()),
                    "batch_sequence": 1,
                    "first_sample_sequence": 0,
                    "last_sample_sequence": 1,
                    "samples": {
                        "imu": [
                            {
                                "sequence": 0,
                                "time_monotonic_us": 1000,
                                "time_utc": None,
                                "accel_m_s2": [0.1, -0.2, 9.81],
                                "gyro_rad_s": [0.01, 0.02, -0.01],
                                "mag_uT": [20.0, 3.0, -40.0],
                                "quat_wxyz": [1.0, 0.0, 0.0, 0.0],
                            },
                            {
                                "sequence": 1,
                                "time_monotonic_us": 6000,
                                "time_utc": None,
                                "accel_m_s2": [0.3, -0.1, 9.79],
                                "gyro_rad_s": [0.0, 0.01, 0.0],
                                "mag_uT": None,
                                "quat_wxyz": [1.0, 0.0, 0.0, 0.0],
                            },
                        ],
                        "gnss": [
                            {
                                "sequence": 0,
                                "time_monotonic_us": 1000,
                                "time_utc": None,
                                "lat_deg": 7.2549,
                                "lon_deg": 80.5974,
                                "alt_m": 495.5,
                                "speed_m_s": 0.4,
                                "fix_quality": 1,
                                "satellites": 9,
                                "hdop": 1.1,
                            }
                        ],
                        "environment": [
                            {
                                "sequence": 0,
                                "time_monotonic_us": 1000,
                                "time_utc": None,
                                "pressure_pa": 95420.5,
                                "temperature_c": 26.4,
                                "relative_humidity_pct": 68.0,
                            }
                        ],
                    },
                },
                format="json",
            )
            assert batch_resp.status_code == 201
        if close:
            stop_resp = dev_client.post(
                f"/api/device/v1/sessions/{sid}/stop/",
                {"device_serial": serial, "fault_closed": False},
                format="json",
            )
            assert stop_resp.status_code == 200
        return sid

    s_a1 = seed_session(token_a, "MN-LA1", "Bridge Drop Test")
    s_a2 = seed_session(token_a, "MN-LA1", "Wind Sweep", close=False)
    s_b1 = seed_session(token_b, "MN-LB1", "Rail Calibration")

    return {
        "superadmin": superadmin,
        "owner_a": owner_a,
        "owner_b": owner_b,
        "staff_viewer": staff_viewer,
        "staff_manager": staff_manager,
        "dev_a": dev_a,
        "dev_b": dev_b,
        "s_a1": s_a1,
        "s_a2": s_a2,
        "s_b1": s_b1,
    }


def test_cross_device_session_list_scoping_and_filters(lifecycle_setup: dict[str, Any]) -> None:
    s_a1 = str(lifecycle_setup["s_a1"])
    s_a2 = str(lifecycle_setup["s_a2"])
    s_b1 = str(lifecycle_setup["s_b1"])

    owner_client = APIClient()
    owner_client.force_authenticate(user=lifecycle_setup["owner_a"])
    resp = owner_client.get("/api/v1/sessions/")
    assert resp.status_code == 200
    assert {item["id"] for item in resp.data} == {s_a1, s_a2}

    staff_client = APIClient()
    staff_client.force_authenticate(user=lifecycle_setup["staff_viewer"])
    resp = staff_client.get("/api/v1/sessions/")
    assert resp.status_code == 200
    assert {item["id"] for item in resp.data} == {s_a1, s_a2}

    sa_client = APIClient()
    sa_client.force_authenticate(user=lifecycle_setup["superadmin"])
    resp = sa_client.get("/api/v1/sessions/")
    assert resp.status_code == 200
    assert {item["id"] for item in resp.data} == {s_a1, s_a2, s_b1}

    resp = sa_client.get("/api/v1/sessions/", {"search": "Rail"})
    assert [item["id"] for item in resp.data] == [s_b1]

    resp = sa_client.get("/api/v1/sessions/", {"search": "Bridge Rig"})
    assert {item["id"] for item in resp.data} == {s_a1, s_a2}

    resp = sa_client.get("/api/v1/sessions/", {"state": SessionState.OPEN})
    assert [item["id"] for item in resp.data] == [s_a2]

    resp = sa_client.get("/api/v1/sessions/", {"device_id": lifecycle_setup["dev_b"].pk})
    assert [item["id"] for item in resp.data] == [s_b1]

    assert sa_client.post(f"/api/v1/sessions/{s_a1}/archive/").status_code == 200
    assert {item["id"] for item in sa_client.get("/api/v1/sessions/").data} == {s_a2, s_b1}
    assert {item["id"] for item in sa_client.get("/api/v1/sessions/", {"include_archived": "true"}).data} == {
        s_a1,
        s_a2,
        s_b1,
    }
    assert [item["id"] for item in sa_client.get("/api/v1/sessions/", {"archived_only": "true"}).data] == [
        s_a1
    ]


def _read_streaming_body(response: Any) -> str:
    stream_resp = cast(StreamingHttpResponse, response)
    chunks = cast(Iterator[bytes], stream_resp.streaming_content)
    return b"".join(bytes(chunk) for chunk in chunks).decode("utf-8")


def test_streaming_csv_and_json_export(lifecycle_setup: dict[str, Any]) -> None:
    s_a1 = str(lifecycle_setup["s_a1"])
    owner_client = APIClient()
    owner_client.force_authenticate(user=lifecycle_setup["owner_a"])

    csv_resp = owner_client.get(f"/api/v1/sessions/{s_a1}/export/", {"export_format": "csv", "stream": "imu"})
    assert csv_resp.status_code == 200
    assert csv_resp["Content-Type"].startswith("text/csv")
    assert f"motionnode_MN-LA1_{s_a1[:8]}_imu.csv" in csv_resp["Content-Disposition"]
    csv_text = _read_streaming_body(csv_resp)
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 2
    assert rows[0]["accel_z_m_s2"] == "9.81"
    assert rows[1]["sequence"] == "1"
    assert rows[1]["mag_x_ut"] == ""

    sliced_resp = owner_client.get(
        f"/api/v1/sessions/{s_a1}/export/",
        {
            "export_format": "csv",
            "stream": "imu",
            "start_monotonic_us": "5000",
            "end_monotonic_us": "7000",
        },
    )
    assert sliced_resp.status_code == 200
    sliced_rows = list(csv.DictReader(io.StringIO(_read_streaming_body(sliced_resp))))
    assert len(sliced_rows) == 1
    assert sliced_rows[0]["sequence"] == "1"

    gnss_resp = owner_client.get(
        f"/api/v1/sessions/{s_a1}/export/", {"export_format": "csv", "stream": "gnss"}
    )
    assert gnss_resp.status_code == 200
    gnss_rows = list(csv.DictReader(io.StringIO(_read_streaming_body(gnss_resp))))
    assert len(gnss_rows) == 1
    assert gnss_rows[0]["lat_deg"] == "7.2549"

    env_resp = owner_client.get(
        f"/api/v1/sessions/{s_a1}/export/", {"export_format": "csv", "stream": "environment"}
    )
    assert env_resp.status_code == 200
    env_rows = list(csv.DictReader(io.StringIO(_read_streaming_body(env_resp))))
    assert len(env_rows) == 1
    assert env_rows[0]["pressure_pa"] == "95420.5"

    json_resp = owner_client.get(f"/api/v1/sessions/{s_a1}/export/", {"export_format": "json"})
    assert json_resp.status_code == 200
    assert json_resp["Content-Type"].startswith("application/json")
    assert f"motionnode_MN-LA1_{s_a1[:8]}.json" in json_resp["Content-Disposition"]
    parsed = json.loads(_read_streaming_body(json_resp))
    assert parsed["session"]["id"] == s_a1
    assert parsed["session"]["device_serial"] == "MN-LA1"
    assert len(parsed["imu"]) == 2
    assert len(parsed["gnss"]) == 1
    assert len(parsed["environment"]) == 1

    # Unauthorized user gets 404
    other_client = APIClient()
    other_client.force_authenticate(user=lifecycle_setup["owner_b"])
    assert other_client.get(f"/api/v1/sessions/{s_a1}/export/").status_code == 404


def test_bulk_archive_and_unarchive_atomicity(lifecycle_setup: dict[str, Any]) -> None:
    s_a1 = str(lifecycle_setup["s_a1"])
    s_a2 = str(lifecycle_setup["s_a2"])
    s_b1 = str(lifecycle_setup["s_b1"])

    viewer_client = APIClient()
    viewer_client.force_authenticate(user=lifecycle_setup["staff_viewer"])
    denied = viewer_client.post(
        "/api/v1/sessions/bulk-action/",
        {"session_ids": [s_a1, s_a2], "action": "archive"},
        format="json",
    )
    assert denied.status_code == 403
    assert RecordingSession.objects.filter(archived_at__isnull=False).count() == 0

    # Mixed visible + invisible ID returns 404 with zero writes
    manager_client = APIClient()
    manager_client.force_authenticate(user=lifecycle_setup["staff_manager"])
    missing = manager_client.post(
        "/api/v1/sessions/bulk-action/",
        {"session_ids": [s_a1, s_b1], "action": "archive"},
        format="json",
    )
    assert missing.status_code == 404
    assert RecordingSession.objects.filter(archived_at__isnull=False).count() == 0

    # Authorized bulk archive succeeds and writes AuditLog
    ok_archive = manager_client.post(
        "/api/v1/sessions/bulk-action/",
        {"session_ids": [s_a1, s_a2], "action": "archive"},
        format="json",
    )
    assert ok_archive.status_code == 200
    assert ok_archive.data["updated_count"] == 2
    assert RecordingSession.objects.filter(pk__in=[s_a1, s_a2], archived_at__isnull=False).count() == 2
    assert AuditLog.objects.filter(action="session.bulk_archived").exists()

    # Restore via bulk unarchive
    ok_restore = manager_client.post(
        "/api/v1/sessions/bulk-action/",
        {"session_ids": [s_a1, s_a2], "action": "unarchive"},
        format="json",
    )
    assert ok_restore.status_code == 200
    assert RecordingSession.objects.filter(pk__in=[s_a1, s_a2], archived_at__isnull=True).count() == 2
    assert AuditLog.objects.filter(action="session.bulk_unarchived").exists()


def test_two_step_permanent_delete_requires_superadmin_and_archive(lifecycle_setup: dict[str, Any]) -> None:
    s_a1 = lifecycle_setup["s_a1"]

    owner_client = APIClient()
    owner_client.force_authenticate(user=lifecycle_setup["owner_a"])
    assert owner_client.delete(f"/api/v1/sessions/{s_a1}/").status_code == 403

    manager_client = APIClient()
    manager_client.force_authenticate(user=lifecycle_setup["staff_manager"])
    assert manager_client.delete(f"/api/v1/sessions/{s_a1}/").status_code == 403

    sa_client = APIClient()
    sa_client.force_authenticate(user=lifecycle_setup["superadmin"])
    conflict = sa_client.delete(f"/api/v1/sessions/{s_a1}/")
    assert conflict.status_code == 409
    assert RecordingSession.objects.filter(pk=s_a1).exists()

    assert sa_client.post(f"/api/v1/sessions/{s_a1}/archive/").status_code == 200
    deleted = sa_client.delete(f"/api/v1/sessions/{s_a1}/")
    assert deleted.status_code == 204
    assert not RecordingSession.objects.filter(pk=s_a1).exists()
    assert TelemetryBatch.objects.filter(session_id=s_a1).count() == 0
    assert ImuSample.objects.filter(session_id=s_a1).count() == 0
    assert GnssFix.objects.filter(session_id=s_a1).count() == 0
    assert EnvironmentalSample.objects.filter(session_id=s_a1).count() == 0

    audit = AuditLog.objects.filter(action="session.deleted", target_id=str(s_a1)).first()
    assert audit is not None
    assert audit.metadata["device_serial"] == "MN-LA1"
    assert audit.metadata["imu_sample_count"] == 2
