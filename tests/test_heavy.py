"""Heavy jobs: slots, the memory cap, cwd and environment."""

import os
import sys

import pytest

from songmill.heavy import run_heavy, slot

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX only")


@pytest.fixture(autouse=True)
def _own_slot_dir(monkeypatch, tmp_path):
    monkeypatch.setattr("songmill.heavy.default_slot_dir", lambda: tmp_path / "slots")


def test_the_third_job_waits_or_is_refused():
    with slot(slots=2), slot(slots=2):
        with pytest.raises(RuntimeError, match="slots are taken"):
            with slot(slots=2, wait=False):
                pass
    with slot(slots=2, wait=False):
        pass


def test_runs_in_cwd_with_the_marker(tmp_path):
    code = "import os;open('out','w').write(os.environ['MEM_GUARD_KILL_FIRST'])"
    assert run_heavy([sys.executable, "-c", code], cwd=tmp_path, memory="1G") == 0
    assert (tmp_path / "out").read_text() == "1"


def test_a_failure_is_returned(tmp_path):
    assert run_heavy([sys.executable, "-c", "raise SystemExit(3)"], cwd=tmp_path, memory="1G") == 3


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="systemd-run needs a session")
def test_a_job_past_its_cap_is_stopped(tmp_path):
    code = "import time;x=bytearray(300*2**20);time.sleep(30)"
    with pytest.raises(RuntimeError, match="over its 100M memory cap"):
        run_heavy([sys.executable, "-c", code], cwd=tmp_path, memory="100M", every=0.1)
