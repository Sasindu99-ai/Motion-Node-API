from .base import *  # noqa: F403

DEBUG = False
SECRET_KEY = env("SECRET_KEY", default="test-only-secret-key-not-for-prod")  # noqa: F405
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
