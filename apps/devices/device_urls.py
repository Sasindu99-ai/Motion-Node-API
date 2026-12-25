from django.urls import path

from .views import DeviceConfigView, DeviceHeartbeatView

urlpatterns = [
    path("heartbeat/", DeviceHeartbeatView.as_view(), name="device-heartbeat"),
    path("config/", DeviceConfigView.as_view(), name="device-config"),
]
