"""Settings for the custom-user-model run.

Django fixes AUTH_USER_MODEL at startup, so this cannot be an override inside a
test; it needs its own settings module and its own pytest invocation. See
CONTRIBUTING.md for the command.
"""

from tests.settings import *  # noqa: F403

INSTALLED_APPS = [*INSTALLED_APPS, "tests.hostapp"]  # noqa: F405
AUTH_USER_MODEL = "hostapp.HostUser"
