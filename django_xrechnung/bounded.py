"""Run an external command under time and output bounds, on POSIX hosts.

The lowest layer of the processing stack: it knows how to start, bound and kill a
subprocess and nothing about invoices, validators or Django.
"""

import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path


class ProcessingFailure(Exception):
    """A bounded command hit a limit or could not be started."""


def python_executable():
    """The interpreter to start this package's own child processes with.

    ``sys.executable`` is that interpreter under ``manage.py`` and gunicorn, but an
    embedding server such as uWSGI reports its own binary there, which cannot run
    ``-m``. The environment's interpreter is used instead where that happens.
    """
    executable = sys.executable or ""
    if Path(executable).name.lower().startswith(("python", "pypy")):
        return executable
    for name in ("python3", "python"):
        candidate = Path(sys.prefix) / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return executable or "python3"


class _ExitWatch:
    """Report child exit without reaping it, so its pid cannot be reused yet.

    ``os.waitid`` does that directly. macOS lacks it before Python 3.13, but its
    kqueue reports a process exit without reaping too.
    """

    def __init__(self, pid):
        self.pid = pid
        self.done = False
        self.queue = None
        if hasattr(os, "waitid"):
            return
        if not hasattr(select, "kqueue"):
            raise ProcessingFailure("Bounded processing requires a POSIX host.")
        self.queue = select.kqueue()
        event = select.kevent(
            pid,
            filter=select.KQ_FILTER_PROC,
            flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
            fflags=select.KQ_NOTE_EXIT,
        )
        try:
            self.queue.control([event], 0, 0)
        except ProcessLookupError:
            # Already a zombie: there is nothing left to watch.
            self.done = True

    def exited(self):
        if self.done:
            return True
        if self.queue is None:
            try:
                options = os.WEXITED | os.WNOHANG | os.WNOWAIT
                self.done = os.waitid(os.P_PID, self.pid, options) is not None
            except ChildProcessError:
                self.done = True
        else:
            self.done = bool(self.queue.control(None, 1, 0))
        return self.done

    def close(self):
        if self.queue is not None:
            self.queue.close()


def run_bounded(command, *, seconds, output_bytes):
    """Drain both pipes with bounded buffers and terminate the whole process group."""
    buffers = [bytearray(), bytearray()]
    exceeded = threading.Event()
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as exc:
        raise ProcessingFailure("Processor executable is unavailable.") from exc
    try:
        watch = _ExitWatch(process.pid)
    except BaseException:
        process.kill()
        process.communicate()
        raise

    def drain(stream, buffer):
        try:
            while chunk := stream.read(4096):
                remaining = output_bytes - len(buffer)
                buffer.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    exceeded.set()
        finally:
            stream.close()

    threads = [
        threading.Thread(target=drain, args=(stream, buffer), daemon=True)
        for stream, buffer in zip(
            (process.stdout, process.stderr), buffers, strict=True
        )
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + seconds
    reason = None
    try:
        # The watch instead of poll(): reaping here would free the pid that killpg
        # below targets, so a recycled pid could receive the kill instead.
        while not watch.exited() or any(thread.is_alive() for thread in threads):
            if exceeded.is_set():
                reason = "Processor output exceeds the configured limit."
                break
            if time.monotonic() >= deadline:
                reason = "Processing exceeded the configured time limit."
                break
            time.sleep(0.01)
    finally:
        # Also terminate descendants that retained pipes after the direct child exited.
        # The child is still unreaped here, so its group id is still its own.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            # macOS answers EPERM, not success, when the group's only member is
            # the unreaped leader itself. Nothing is left running to kill.
            pass
        watch.close()
        process.wait()
        for thread in threads:
            thread.join(timeout=1)
    if reason or exceeded.is_set():
        raise ProcessingFailure(
            reason or "Processor output exceeds the configured limit."
        )
    return process.returncode, bytes(buffers[0]), bytes(buffers[1])
