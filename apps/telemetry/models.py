import uuid

from django.conf import settings
from django.db import models


class SessionState(models.TextChoices):
    OPEN = "open", "Open"
    CLOSED = "closed", "Closed"
    FAULT_CLOSED = "fault_closed", "Fault Closed"


class RecordingSession(models.Model):
    """One continuous acquisition run grouping telemetry batches and typed samples."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device = models.ForeignKey("devices.Device", on_delete=models.PROTECT, related_name="sessions")
    state = models.CharField(
        max_length=20,
        choices=SessionState.choices,
        default=SessionState.OPEN,
        db_index=True,
    )
    title = models.CharField(max_length=160, blank=True)
    notes = models.TextField(blank=True)
    started_at_utc = models.DateTimeField(null=True, blank=True)
    stopped_at_utc = models.DateTimeField(null=True, blank=True)
    started_monotonic_us = models.BigIntegerField(null=True, blank=True)
    stopped_monotonic_us = models.BigIntegerField(null=True, blank=True)
    firmware_version = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    batch_count = models.PositiveIntegerField(default=0)
    imu_sample_count = models.PositiveIntegerField(default=0)
    gnss_sample_count = models.PositiveIntegerField(default=0)
    environment_sample_count = models.PositiveIntegerField(default=0)
    first_monotonic_us = models.BigIntegerField(null=True, blank=True)
    last_monotonic_us = models.BigIntegerField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True, db_index=True)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="archived_sessions",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["device", "created_at"], name="idx_session_device_created"),
        ]

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None

    @property
    def effective_imu_rate_hz(self) -> float | None:
        if (
            self.imu_sample_count >= 2
            and self.first_monotonic_us is not None
            and self.last_monotonic_us is not None
            and self.last_monotonic_us > self.first_monotonic_us
        ):
            duration_s = (self.last_monotonic_us - self.first_monotonic_us) / 1_000_000.0
            return round((self.imu_sample_count - 1) / duration_s, 3)
        return None

    def __str__(self) -> str:
        return f"{self.device_id}:{self.id}"


class TelemetryBatch(models.Model):
    """Idempotent uploaded telemetry batch preserving original raw JSON payload."""

    device = models.ForeignKey("devices.Device", on_delete=models.PROTECT, related_name="telemetry_batches")
    session = models.ForeignKey(RecordingSession, on_delete=models.CASCADE, related_name="batches")
    batch_id = models.UUIDField(db_index=True)
    schema_version = models.PositiveSmallIntegerField()
    batch_sequence = models.PositiveIntegerField()
    first_sample_sequence = models.BigIntegerField(null=True, blank=True)
    last_sample_sequence = models.BigIntegerField(null=True, blank=True)
    created_at_device_utc = models.DateTimeField(null=True, blank=True)
    imu_count = models.PositiveIntegerField(default=0)
    gnss_count = models.PositiveIntegerField(default=0)
    environment_count = models.PositiveIntegerField(default=0)
    accepted_sequences = models.JSONField(default=dict)
    raw_payload = models.JSONField()
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["session", "batch_sequence", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["device", "batch_id"],
                name="uniq_telemetry_batch_per_device",
            ),
        ]
        indexes = [
            models.Index(fields=["session", "batch_sequence"], name="idx_batch_session_seq"),
            models.Index(fields=["device", "received_at"], name="idx_batch_device_received"),
        ]

    def __str__(self) -> str:
        return f"{self.device_id}:{self.batch_id}"


class QuarantinedBatch(models.Model):
    """Diagnostic record for rejected device batches (excluding forbidden secret payloads)."""

    device = models.ForeignKey(
        "devices.Device",
        on_delete=models.CASCADE,
        related_name="quarantined_batches",
    )
    batch_id = models.UUIDField(null=True, blank=True)
    session_id = models.UUIDField(null=True, blank=True)
    schema_version = models.IntegerField(null=True, blank=True)
    reason_code = models.CharField(max_length=64, db_index=True)
    error_detail = models.JSONField(default=dict)
    raw_payload = models.JSONField(default=dict, blank=True)
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-received_at", "-id"]

    def __str__(self) -> str:
        return f"{self.device_id}:{self.reason_code}:{self.pk}"


class ImuSample(models.Model):
    """Typed IMU/orientation sample belonging to a device recording session."""

    device = models.ForeignKey("devices.Device", on_delete=models.PROTECT, related_name="imu_samples")
    session = models.ForeignKey(RecordingSession, on_delete=models.CASCADE, related_name="imu_samples")
    batch = models.ForeignKey(TelemetryBatch, on_delete=models.CASCADE, related_name="imu_samples")
    sequence = models.BigIntegerField()
    time_monotonic_us = models.BigIntegerField()
    time_utc = models.DateTimeField(null=True, blank=True)
    accel_x_m_s2 = models.FloatField()
    accel_y_m_s2 = models.FloatField()
    accel_z_m_s2 = models.FloatField()
    gyro_x_rad_s = models.FloatField()
    gyro_y_rad_s = models.FloatField()
    gyro_z_rad_s = models.FloatField()
    mag_x_ut = models.FloatField(null=True, blank=True)
    mag_y_ut = models.FloatField(null=True, blank=True)
    mag_z_ut = models.FloatField(null=True, blank=True)
    quat_w = models.FloatField(null=True, blank=True)
    quat_x = models.FloatField(null=True, blank=True)
    quat_y = models.FloatField(null=True, blank=True)
    quat_z = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["session", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "sequence"],
                name="uniq_imu_session_sequence",
            ),
        ]
        indexes = [
            models.Index(fields=["session", "time_monotonic_us"], name="idx_imu_session_mono"),
            models.Index(fields=["device", "session", "sequence"], name="idx_imu_dev_sess_seq"),
        ]


class GnssFix(models.Model):
    """Typed GNSS fix sample belonging to a device recording session."""

    device = models.ForeignKey("devices.Device", on_delete=models.PROTECT, related_name="gnss_fixes")
    session = models.ForeignKey(RecordingSession, on_delete=models.CASCADE, related_name="gnss_fixes")
    batch = models.ForeignKey(TelemetryBatch, on_delete=models.CASCADE, related_name="gnss_fixes")
    sequence = models.BigIntegerField()
    time_monotonic_us = models.BigIntegerField()
    time_utc = models.DateTimeField(null=True, blank=True)
    lat_deg = models.FloatField(null=True, blank=True)
    lon_deg = models.FloatField(null=True, blank=True)
    alt_m = models.FloatField(null=True, blank=True)
    speed_m_s = models.FloatField(null=True, blank=True)
    fix_quality = models.PositiveSmallIntegerField(default=0)
    satellites = models.PositiveSmallIntegerField(null=True, blank=True)
    hdop = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["session", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "sequence"],
                name="uniq_gnss_session_sequence",
            ),
        ]
        indexes = [
            models.Index(fields=["session", "time_monotonic_us"], name="idx_gnss_session_mono"),
        ]


class EnvironmentalSample(models.Model):
    """Typed environmental sample belonging to a device recording session."""

    device = models.ForeignKey(
        "devices.Device",
        on_delete=models.PROTECT,
        related_name="environmental_samples",
    )
    session = models.ForeignKey(
        RecordingSession,
        on_delete=models.CASCADE,
        related_name="environmental_samples",
    )
    batch = models.ForeignKey(
        TelemetryBatch,
        on_delete=models.CASCADE,
        related_name="environmental_samples",
    )
    sequence = models.BigIntegerField()
    time_monotonic_us = models.BigIntegerField()
    time_utc = models.DateTimeField(null=True, blank=True)
    pressure_pa = models.FloatField(null=True, blank=True)
    temperature_c = models.FloatField(null=True, blank=True)
    relative_humidity_pct = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["session", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "sequence"],
                name="uniq_env_session_sequence",
            ),
        ]
        indexes = [
            models.Index(fields=["session", "time_monotonic_us"], name="idx_env_session_mono"),
        ]
