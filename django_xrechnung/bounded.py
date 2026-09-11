"""Run an external command under time and output bounds, on POSIX hosts.

The lowest layer of the processing stack: it knows how to start, bound and kill a
subprocess and nothing about invoices, validators or Django.
"""

import os
import signal
import subprocess
import threading
import time


class ProcessingFailure(Exception):
    """A bounded command hit a limit or could not be started."""


def _exited(pid):
    """Report child exit without reaping it, so its pid cannot be reused yet."""
    try:
        options = os.WEXITED | os.WNOHANG | os.WNOWAIT
        return os.waitid(os.P_PID, pid, options) is not None
    except ChildProcessError:
        return True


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
        # _exited() instead of poll(): reaping here would free the pid that killpg
        # below targets, so a recycled pid could receive the kill instead.
        while not _exited(process.pid) or any(thread.is_alive() for thread in threads):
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
        process.wait()
        for thread in threads:
            thread.join(timeout=1)
    if reason or exceeded.is_set():
        raise ProcessingFailure(
            reason or "Processor output exceeds the configured limit."
        )
    return process.returncode, bytes(buffers[0]), bytes(buffers[1])
