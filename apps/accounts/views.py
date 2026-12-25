from typing import cast

from django.contrib.auth import logout
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import IsSuperAdmin
from apps.accounts.serializers import (
    CsrfSerializer,
    LoginResponseSerializer,
    LoginSerializer,
    ManagedUserCreateSerializer,
    ManagedUserUpdateSerializer,
    PasswordChangeSerializer,
    UserSerializer,
)
from apps.accounts.services.auth import authenticate_by_email, change_user_password
from apps.accounts.services.users import create_managed_user, update_managed_user


class CsrfTokenView(APIView):
    """Ensure a CSRF cookie is set and return the token for browser clients."""

    permission_classes = [AllowAny]

    @extend_schema(responses={200: CsrfSerializer}, tags=["Auth"])
    def get(self, request: Request) -> Response:
        return Response({"csrf_token": get_token(request)}, status=status.HTTP_200_OK)


class LoginView(APIView):
    """Authenticate an active human user by email and password."""

    permission_classes = [AllowAny]
    throttle_scope = "login"

    @extend_schema(
        request=LoginSerializer,
        responses={
            200: LoginResponseSerializer,
            401: OpenApiResponse(description="Invalid email or password"),
            429: OpenApiResponse(description="Too many login attempts"),
        },
        tags=["Auth"],
    )
    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate_by_email(
            request=request,
            email=serializer.validated_data["email"],
            password=serializer.validated_data["password"],
        )
        return Response(
            {
                "user": UserSerializer(user).data,
                "csrf_token": get_token(request),
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    """Terminate the current authenticated browser session."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={204: None}, tags=["Auth"])
    def post(self, request: Request) -> Response:
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """Return the currently authenticated user's profile and role."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: UserSerializer}, tags=["Auth"])
    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        return Response(UserSerializer(user).data, status=status.HTTP_200_OK)


class PasswordChangeView(APIView):
    """Allow an authenticated user to change their own password."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=PasswordChangeSerializer, responses={204: None}, tags=["Auth"])
    def post(self, request: Request) -> Response:
        serializer = PasswordChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = cast(User, request.user)
        change_user_password(
            request=request,
            user=user,
            current_password=serializer.validated_data["current_password"],
            new_password=serializer.validated_data["new_password"],
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class ManagedUserListCreateView(APIView):
    """Superadmin endpoint to list and provision user accounts."""

    permission_classes = [IsSuperAdmin]

    @extend_schema(responses={200: UserSerializer(many=True)}, tags=["Users"])
    def get(self, request: Request) -> Response:
        users = User.objects.all().order_by("id")
        return Response(UserSerializer(users, many=True).data, status=status.HTTP_200_OK)

    @extend_schema(request=ManagedUserCreateSerializer, responses={201: UserSerializer}, tags=["Users"])
    def post(self, request: Request) -> Response:
        serializer = ManagedUserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        actor = cast(User, request.user)
        created = create_managed_user(
            actor=actor,
            email=serializer.validated_data["email"],
            password=serializer.validated_data["password"],
            first_name=serializer.validated_data["first_name"],
            last_name=serializer.validated_data["last_name"],
            role=serializer.validated_data["role"],
            request=request,
        )
        return Response(UserSerializer(created).data, status=status.HTTP_201_CREATED)


class ManagedUserDetailView(APIView):
    """Superadmin endpoint to retrieve or update a managed user account."""

    permission_classes = [IsSuperAdmin]

    @extend_schema(responses={200: UserSerializer}, tags=["Users"])
    def get(self, request: Request, user_id: int) -> Response:
        target = get_object_or_404(User, pk=user_id)
        return Response(UserSerializer(target).data, status=status.HTTP_200_OK)

    @extend_schema(request=ManagedUserUpdateSerializer, responses={200: UserSerializer}, tags=["Users"])
    def patch(self, request: Request, user_id: int) -> Response:
        target = get_object_or_404(User, pk=user_id)
        serializer = ManagedUserUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        actor = cast(User, request.user)
        updated = update_managed_user(
            actor=actor,
            target_user=target,
            data=serializer.validated_data,
            request=request,
        )
        return Response(UserSerializer(updated).data, status=status.HTTP_200_OK)
