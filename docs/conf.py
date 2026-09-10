"""Documentation builds without importing the Django application."""

from pathlib import Path

import tomllib

metadata = tomllib.loads(
    (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
)["project"]
project = metadata["name"]
author = metadata["authors"][0]["name"]
release = metadata["version"]
extensions = []
root_doc = "index"
exclude_patterns = ["_build", ".venv"]
nitpicky = True
html_theme = "furo"
html_title = f"{project} {release}"
