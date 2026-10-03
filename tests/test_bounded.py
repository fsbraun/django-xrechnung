"""The bounded runner on the host it actually runs on, with real child processes."""

import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

from django_xrechnung import bounded
from django_xrechnung.bounded import ProcessingFailure, run_bounded


def python(code):
    return [sys.executable, "-c", code]


def running(pid):
    """Whether pid is a live process. A zombie is dead: it was killed, just not
    reaped, which is all an orphan gets when PID 1 does not reap, as in CI
    containers. os.kill(pid, 0) cannot tell the two apart."""
    if Path("/proc/self/stat").exists():
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
        except FileNotFoundError:
            return False
        return state not in ("Z", "X")
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


def test_returns_exit_code_and_both_streams():
    code, out, err = run_bounded(
        python("import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"),
        seconds=30,
        output_bytes=1000,
    )
    assert (code, out, err) == (3, b"out\n", b"err\n")


def test_a_leader_that_exits_alone_is_not_an_error():
    # macOS answers EPERM to killpg when the group holds only the unreaped leader.
    # That used to fail every validation on a Mac.
    for _ in range(20):
        assert run_bounded(python("pass"), seconds=30, output_bytes=10)[0] == 0


def test_permission_error_from_killpg_is_tolerated(monkeypatch):
    def refuse(pgid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(bounded.os, "killpg", refuse)
    assert run_bounded(python("print(1)"), seconds=30, output_bytes=10) == (
        0,
        b"1\n",
        b"",
    )


def test_time_limit_kills_the_command():
    started = time.monotonic()
    with pytest.raises(ProcessingFailure, match="time limit"):
        run_bounded(python("import time; time.sleep(60)"), seconds=1, output_bytes=10)
    assert time.monotonic() - started < 30


def test_output_limit_stops_the_command():
    with pytest.raises(ProcessingFailure, match="output exceeds"):
        run_bounded(
            python("import sys\nwhile True: sys.stdout.write('x' * 4096)"),
            seconds=30,
            output_bytes=1000,
        )


def test_descendants_holding_the_pipes_are_killed(tmp_path):
    pid_file = tmp_path / "grandchild.pid"
    leader = (
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
    )
    with pytest.raises(ProcessingFailure, match="time limit"):
        run_bounded(python(leader), seconds=2, output_bytes=10)
    grandchild = int(pid_file.read_text())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not running(grandchild):
            break
        time.sleep(0.05)
    else:
        pytest.fail("grandchild survived the process-group kill")


@pytest.mark.skipif(not hasattr(select, "kqueue"), reason="kqueue is BSD/macOS only")
def test_kqueue_watch_replaces_missing_waitid(monkeypatch):
    # The path macOS takes on Python 3.10-3.12, which have no os.waitid.
    monkeypatch.delattr(bounded.os, "waitid", raising=False)
    assert run_bounded(python("print(1)"), seconds=30, output_bytes=10)[0] == 0
    with pytest.raises(ProcessingFailure, match="time limit"):
        run_bounded(python("import time; time.sleep(60)"), seconds=1, output_bytes=10)


def test_host_without_a_watch_fails_cleanly(monkeypatch):
    monkeypatch.delattr(bounded.os, "waitid", raising=False)
    monkeypatch.delattr(bounded.select, "kqueue", raising=False)
    with pytest.raises(ProcessingFailure, match="POSIX"):
        run_bounded(python("import time; time.sleep(60)"), seconds=30, output_bytes=10)
