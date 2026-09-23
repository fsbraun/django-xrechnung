"""A host project's own models, used to prove the app does not assume ours.

Deliberately not a copy of django.contrib.auth.User: a custom user with a
different primary key type is what actually catches an assumption about integer
user ids or about the ``auth.User`` table being there.
"""

import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models


class HostUser(AbstractUser):
    """A custom user whose primary key is a UUID, not an integer."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.CharField(max_length=100, blank=True)

    class Meta:
        db_table = "hostapp_user"
