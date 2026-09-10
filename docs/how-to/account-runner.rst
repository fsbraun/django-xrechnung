Run Codeberg Actions on your own machine
============================================

The workflows in ``.forgejo/workflows/`` run tests and documentation checks on
pushes and pull requests using a runner labelled ``codeberg-local``. Results
and logs appear in Codeberg Actions. These workflows do not publish to PyPI;
the Woodpecker release workflow remains separate.

Register at account scope
-------------------------

Open your Codeberg **account settings**, then **Actions → Runners → Create new
Runner**. An account runner serves repositories owned by that account. Save
the UUID and token configuration privately on the runner machine, outside any
repository. Follow `Forgejo's registration instructions
<https://forgejo.org/docs/latest/admin/actions/registration/>`_ for the installed
runner version.

Install the runner on a machine with Docker. Configure the ``codeberg-local``
label to use a Docker image with Node available for JavaScript actions, such as
``codeberg-local:docker://catthehacker/ubuntu:act-latest``. Use a capacity of one
to limit contention between the JVM validation jobs, leave privileged mode
disabled, and do not mount the Docker socket or host directories into jobs.

Enable Actions under the repository's **Settings → Units → Overview** and push
the workflow files. The runner must be online to execute jobs. See the
`Codeberg self-hosted Actions guide <https://docs.codeberg.org/ci/actions/>`_.

Local user service
------------------

For a runner installed as a systemd user service, keep the binary under
``~/.local/bin/forgejo-runner``, configuration under
``~/.config/forgejo-runner/config.yaml``, and state under
``~/.local/share/forgejo-runner/``. Restrict configuration and credential files
to the owning user. After registration:

.. code-block:: console

   systemctl --user enable --now forgejo-runner
   systemctl --user status forgejo-runner
   journalctl --user -u forgejo-runner -f

A user service normally runs while the user's session is active. If the runner
must also run after logout, configure systemd user lingering on the host.
