Build and publish the documentation
===================================

Build locally
-------------

From the repository root, run:

.. code-block:: console

   make -C docs html

The Makefile creates ``docs/.venv`` using ``python3``, installs the pinned docs
requirements, and reuses the environment on subsequent builds. It reinstalls
dependencies when ``requirements.txt`` changes. No environment activation is
needed. To select Python 3.12 when first creating the environment, use
``make -C docs html PYTHON=python3.12``. From inside ``docs/``, ``make`` is enough.

Open ``docs/_build/html/index.html``. The build treats warnings as errors and
requires no Django settings, database, Java, or PDF libraries. Sphinx reads the
package version from ``pyproject.toml`` without importing the application.

To check external links separately (this requires network access):

.. code-block:: console

   make -C docs linkcheck

Use ``make -C docs clean`` to remove generated documentation while keeping the
virtual environment.

Publish on Read the Docs
------------------------

Push the documentation and root ``.readthedocs.yaml`` to your repository. In
`Read the Docs <https://readthedocs.org/>`_, import the repository, select its
default branch, and trigger a build. The checked-in configuration selects Ubuntu
24.04, Python 3.12, the docs requirements, and ``docs/conf.py``. Warnings fail the
hosted build, just as they do locally. Enable additional branches or tags in the
project's version settings when needed.

Repository configuration prepares the build; creating the hosted project and
its repository connection is a separate account setup step. Consult the
`Read the Docs configuration reference
<https://docs.readthedocs.com/platform/stable/config-file/v2.html>`_ for hosting options.

Choose where new content belongs
--------------------------------

* Tutorials walk a learner through a complete working example with an expected result.
* How-to guides solve a specific task for a reader who already knows the basics.
* Reference pages describe exact interfaces, values, and constraints.
* Explanation pages discuss the reasoning behind behavior and design choices.

Add new pages to the appropriate toctree in ``docs/index.rst``. Keep the shared
first-invoice fixture in ``example/demo/first_invoice.py`` and include it with
``literalinclude`` so the published instructions and downloadable file stay together.
