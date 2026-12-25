from typing import Any

from django.db import migrations


def seed_sensor_types(apps: Any, schema_editor: Any) -> None:
    SensorType = apps.get_model("devices", "SensorType")
    defaults = [
        {
            "code": "imu",
            "name": "9-DOF IMU / Orientation",
            "category": "motion",
            "default_unit": "m/s^2,rad/s,uT,quat",
            "description": "Inertial measurement unit (accelerometer, gyroscope, magnetometer, quaternion).",
            "is_provisional": False,
        },
        {
            "code": "gnss",
            "name": "GNSS Positioning",
            "category": "gnss",
            "default_unit": "deg,m",
            "description": "Global Navigation Satellite System position and fix metadata.",
            "is_provisional": False,
        },
        {
            "code": "pressure",
            "name": "Barometric Pressure",
            "category": "environment",
            "default_unit": "Pa",
            "description": "Ambient barometric pressure sensor.",
            "is_provisional": False,
        },
        {
            "code": "temperature",
            "name": "Ambient Temperature",
            "category": "environment",
            "default_unit": "C",
            "description": "Ambient temperature sensor.",
            "is_provisional": False,
        },
        {
            "code": "humidity",
            "name": "Relative Humidity",
            "category": "environment",
            "default_unit": "%",
            "description": "Provisional relative humidity capability depending on environmental sensor variant.",
            "is_provisional": True,
        },
    ]
    for item in defaults:
        SensorType.objects.get_or_create(code=item["code"], defaults=item)


def unseed_sensor_types(apps: Any, schema_editor: Any) -> None:
    SensorType = apps.get_model("devices", "SensorType")
    SensorType.objects.filter(code__in=["imu", "gnss", "pressure", "temperature", "humidity"]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("devices", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_sensor_types, reverse_code=unseed_sensor_types),
    ]
