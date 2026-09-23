"""Documentation builds without importing the Django application."""

import ast
from pathlib import Path

import tomllib

ROOT = Path(__file__).parents[1]
metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
project = metadata["name"]
author = metadata["authors"][0]["name"]


def package_version():
    """Read ``__version__`` the way setuptools does, without importing Django."""
    module = ast.parse((ROOT / "django_xrechnung" / "__init__.py").read_text("utf-8"))
    for node in module.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__version__"
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise RuntimeError("django_xrechnung.__version__ is not a literal assignment")


release = package_version()
# A development build documents APIs that are not in any released wheel, so it has
# to say so on every page. Without this a reader can install the release from PyPI,
# land on a development page, and copy an example that does not exist in their
# version -- which is exactly the confusion the version in the title implies is
# impossible.
is_development = ".dev" in release

extensions = ["sphinx_design"]
root_doc = "index"
exclude_patterns = ["_build", ".venv"]
nitpicky = True
html_theme = "furo"
html_title = f"{project} {release}"
html_theme_options = {}
if is_development:
    html_theme_options["announcement"] = (
        "These pages document unreleased development work. "
        "For the version on PyPI, see "
        '<a href="https://django-xrechnung.readthedocs.io/en/stable/">stable</a>.'
    )
