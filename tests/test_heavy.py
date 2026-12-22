"""Heavy jobs: slots, the memory cap, cwd and environment."""

import os
import subprocess
import sys
import threading
import time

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


def test_run_heavy_holds_a_slot(tmp_path):
    with slot(slots=1):
        with pytest.raises(RuntimeError, match="slots are taken"):
            run_heavy([sys.executable, "-c", "pass"], cwd=tmp_path, slots=1, wait=False)


def test_a_second_process_waits_for_the_slot(tmp_path, monkeypatch):
    monkeypatch.setattr("songmill.heavy._POLL_S", 0.05)
    code = f"from songmill.heavy import slot\nwith slot(slots=1, lock_dir={str(tmp_path)!r}): print('got')"
    env = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))}
    with slot(slots=1, lock_dir=tmp_path):
        other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=env)
        time.sleep(1)
        assert other.poll() is None
    assert "got" in other.communicate(timeout=30)[0]


@pytest.mark.parametrize("text", ["0", "-1", "infinity", "50%"])
def test_a_cap_that_is_not_an_amount_is_refused(tmp_path, text):
    with pytest.raises(ValueError, match="memory cap"):
        run_heavy(["true"], cwd=tmp_path, memory=text)


def test_none_turns_the_cap_off(tmp_path):
    assert run_heavy([sys.executable, "-c", "pass"], cwd=tmp_path, memory="none") == 0


def test_linux_scope_gets_bytes_above_the_watchdog_cap(tmp_path, monkeypatch):
    seen = {}

    class Done(int):
        killed, peak_bytes = False, 0

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr("ps.run_capped", lambda cmd, **kw: (seen.update(cmd=cmd, **kw), Done(-9))[1])
    with pytest.raises(RuntimeError, match="1.5g memory cap"):
        run_heavy(["job"], cwd=tmp_path, memory="1.5g")
    i = seen["cmd"].index("systemd-run")
    assert seen["cmd"][i:] == ["systemd-run", "--scope", "--quiet", "-p", f"MemoryMax={int(1.5 * 2**30 * 1.25)}", "job"]
    assert seen["max_bytes"] == int(1.5 * 2**30)


@pytest.mark.parametrize("stage", ["stem", "timing"])
def test_the_heavy_stages_go_through_the_cap(monkeypatch, tmp_path, stage):
    from types import SimpleNamespace

    from songmill import stages

    class Reached(Exception):
        pass

    def fake(cmd, *, memory, slots, **kw):
        assert (memory, slots) == ("3G", 5)
        raise Reached

    monkeypatch.setattr(stages, "run_heavy", fake)
    (tmp_path / "suno_words_v1.json").write_text('{"aligned_words": []}')
    (tmp_path / "song_meta.json").write_text('[{"duration": 1}]')
    monkeypatch.setitem(
        sys.modules,
        "muvid.lyricvid.timed_text",
        SimpleNamespace(from_word_records=lambda *a, **k: SimpleNamespace(to_dict=dict)),
    )
    settings = SimpleNamespace(
        memory_cap="3G", heavy_slots=5, allow_download=False, repair_spills=False
    )
    song = SimpleNamespace(
        take=1, settings=settings, dir=tmp_path, script="latin", spec={},
        path=lambda *parts: tmp_path.joinpath(*parts),
    )
    with pytest.raises(Reached):
        getattr(stages, stage)(song)
