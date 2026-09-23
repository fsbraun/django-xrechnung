"""Register the host user in admin.

Not decoration: django-filer's admin declares ``autocomplete_fields`` pointing at
the user model, and an unregistered user model without ``search_fields`` fails
Django's admin checks (admin.E039). A real host project with a custom user hits
exactly this, so the test app behaves like one.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import HostUser


@admin.register(HostUser)
class HostUserAdmin(UserAdmin):
    search_fields = ["username", "email"]
