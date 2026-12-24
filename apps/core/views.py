from django.db import DatabaseError, connection
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView


class HealthResponseSerializer(serializers.Serializer[dict[str, str]]):
    status = serializers.CharField()
    database = serializers.CharField()


class HealthCheckView(APIView):
    """Public liveness/readiness endpoint verifying database connectivity."""

    permission_classes = [AllowAny]

    @extend_schema(
        responses={
            200: HealthResponseSerializer,
            503: OpenApiResponse(response=HealthResponseSerializer, description="Database unavailable"),
        },
        tags=["Health"],
    )
    def get(self, request: Request) -> Response:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except DatabaseError:
            return Response(
                {"status": "degraded", "database": "unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"status": "ok", "database": "ok"}, status=status.HTTP_200_OK)
