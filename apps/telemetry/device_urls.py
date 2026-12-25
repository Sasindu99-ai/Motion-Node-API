from django.urls import path

from .views import DeviceSessionStartView, DeviceSessionStopView, DeviceTelemetryBatchView

urlpatterns = [
    path("sessions/", DeviceSessionStartView.as_view(), name="device-session-start"),
    path("sessions/<uuid:session_id>/stop/", DeviceSessionStopView.as_view(), name="device-session-stop"),
    path("telemetry/batches/", DeviceTelemetryBatchView.as_view(), name="device-telemetry-batch"),
]
