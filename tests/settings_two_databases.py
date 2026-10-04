"""Settings with this app's tables in two databases and no router.

The case a host has when it keeps, say, one database per tenant and selects one
with ``using()``: the same primary key can exist in both. An access check has to
look where the operation works, or it may approve one invoice while another,
with the same key, is changed.
"""

from tests.settings import *  # noqa: F403

SECOND_DATABASE = "second"

DATABASES = {  # noqa: F405
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
    SECOND_DATABASE: {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
}
