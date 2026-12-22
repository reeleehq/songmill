"""Run a heavy stage capped, on every platform: machine-wide slots, a memory cap, low priority.

The watchdog is :func:`ps.run_capped` (nice 19, the process tree killed past the cap); on Linux
the command also runs in a ``systemd-run`` scope with ``MemoryMax``, where that exists. Around
it, :func:`slot` limits how many heavy jobs run at once on this machine, across processes: flock
files in a per-user folder under ``/tmp`` (``$SONGMILL_SLOT_DIR``), freed by the kernel when the
process holding one dies. That process is songmill, not the job: if songmill is killed with
SIGKILL, its job runs on, uncapped and without a slot. On Windows the command runs uncapped.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Iterator, Optional

DFLT_SLOTS = 2
#: ``memory_cap`` of ``"none"`` turns the cap off (the slots and the priority stay).
NO_CAP = "none"
#: The systemd scope's ``MemoryMax`` sits above the watchdog's cap, so the watchdog, which
#: can name the cap in its error, normally acts first.
_SCOPE_HEADROOM = 1.25
#: The memory cap of a heavy stage when the spec gives none. Estimates: a Linux box is often a
#: shared server; elsewhere the figure also counts GPU memory (macOS physical footprint).
DFLT_MEMORY_CAP = {"linux": "2600M"}
OTHER_MEMORY_CAP = "8G"
#: Set on the job, so a machine-level memory guard can stop it first.
MARKER_ENV = {"MEM_GUARD_KILL_FIRST": "1"}
_POLL_S = 2.0
_UNITS = {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}
# ps.run_capped takes neither a cwd nor an env, so the child sets both and execs the command.
_EXEC_IN = (
    "import os,sys;os.chdir(sys.argv[1]);os.environ.update(%r);"
    "os.execvp(sys.argv[2],sys.argv[2:])" % MARKER_ENV
)


def parse_memory(text: str) -> int:
    """``"6G"``, ``"2600M"`` or a number of bytes, as bytes.

    >>> parse_memory("2600M") == 2600 * 2**20, parse_memory("1.5g") == 3 * 2**29
    (True, True)
    """
    t = str(text).strip().upper().removesuffix("B")
    unit = _UNITS.get(t[-1:], 1)
    try:
        number = int(float(t[:-1] if t[-1:] in _UNITS else t) * unit)
    except (ValueError, OverflowError):
        number = 0
    if number <= 0:
        raise ValueError(f"memory cap must look like '6G' or '2600M' (or {NO_CAP!r}), got {text!r}")
    return number


def default_memory_cap() -> str:
    return DFLT_MEMORY_CAP.get(sys.platform, OTHER_MEMORY_CAP)


def default_slot_dir() -> Path:
    # not tempfile.gettempdir(): that follows $TMPDIR, and the slots are for the whole machine
    return Path(os.environ.get("SONGMILL_SLOT_DIR") or f"/tmp/heavy-job-slots-{os.getuid()}")


@contextlib.contextmanager
def slot(*, slots: int = DFLT_SLOTS, wait: bool = True, lock_dir: Optional[Path] = None) -> Iterator[int]:
    """Hold one of ``slots`` machine-wide heavy-job slots; with ``wait`` queue, else raise."""
    import fcntl

    if slots < 1:
        raise ValueError(f"slots must be at least 1, got {slots}")
    lock_dir = Path(lock_dir or default_slot_dir())
    lock_dir.mkdir(parents=True, exist_ok=True)
    announced = False
    while True:
        for i in range(slots):
            f = open(lock_dir / f"slot-{i}", "a")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                f.close()
                continue
            try:
                yield i
            finally:
                f.close()  # closing releases the lock
            return
        if not wait:
            raise RuntimeError(f"all {slots} heavy-job slots are taken")
        if not announced:
            print(f"waiting for one of {slots} heavy-job slots ...", flush=True)
            announced = True
        time.sleep(_POLL_S)


def run_heavy(cmd, *, cwd, memory: str = "", slots: int = DFLT_SLOTS, wait: bool = True,
              stdout=None, stderr=None, every: float = _POLL_S) -> int:
    """Run ``cmd`` in ``cwd`` in a heavy-job slot, capped at ``memory``; return its returncode.

    Raises:
        RuntimeError: the job passed the cap and was stopped, or (``wait=False``) no slot is free.
    """
    if os.name == "nt":
        import subprocess

        return subprocess.run(cmd, cwd=cwd, stdout=stdout, stderr=stderr).returncode
    from ps import run_capped

    memory = str(memory or default_memory_cap())
    capped = memory.strip().lower() != NO_CAP
    max_bytes = parse_memory(memory) if capped else 2**62
    scoped = capped and sys.platform.startswith("linux") and shutil.which("systemd-run")
    if scoped:
        limit = f"MemoryMax={int(max_bytes * _SCOPE_HEADROOM)}"
        cmd = ["systemd-run", "--scope", "--quiet", "-p", limit, *cmd]
    cmd = [sys.executable, "-c", _EXEC_IN, str(cwd), *cmd]
    with slot(slots=slots, wait=wait):
        done = run_capped(cmd, max_bytes=max_bytes, stdout=stdout, stderr=stderr, every=every)
    if done.killed:
        raise RuntimeError(f"stopped: used {done.peak_bytes / 2**30:.1f} GiB, over its {memory} memory cap")
    if scoped and done in (-9, 137):
        raise RuntimeError(f"killed (signal 9), probably over its {memory} memory cap")
    return int(done)
