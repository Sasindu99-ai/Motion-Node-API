from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom user model established before initial migrations."""

    email = models.EmailField("email address", unique=True)

    class Meta:
        ordering = ["id"]
