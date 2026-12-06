"""The runner, the settings and the treatment, without any component installed."""

import json
from pathlib import Path

import pytest

from songmill import STAGES, Settings, Song, run, treatment


def _song(tmp_path, **spec):
    (tmp_path / "spec.json").write_text(json.dumps({"id": "s", **spec}, ensure_ascii=False))
    (tmp_path / "lyrics.md").write_text("# t\n\n[Chorus]\n跑步 游泳\n")
    return Song.load(tmp_path)


def test_settings_come_from_the_spec_and_refuse_unknown_keys(tmp_path):
    s = _song(tmp_path, songmill={"tail_s": 3, "playlists": ["a"]})
    assert s.settings.tail_s == 3 and s.settings.playlists == ("a",)
    with pytest.raises(ValueError, match="tail"):
        Settings.from_spec({"songmill": {"tial_s": 3}})


def test_take_must_be_chosen_before_the_heavy_stages(tmp_path):
    with pytest.raises(ValueError, match="no take"):
        _song(tmp_path).take


def test_hanzi_songs_get_a_chinese_font_and_glosses_under_each_sung_line(tmp_path):
    s = _song(tmp_path, script="hanzi", video={"lines_on_screen": 1, "rows": ["pinyin", "fr"]},
              unit_glosses={"跑步": {"pinyin": "pǎobù", "fr": "courir"}, "游泳": {"pinyin": "yóuyǒng", "fr": "nager"}})
    (tmp_path / "timing_final.json").write_text(json.dumps(
        {"sections": [{"lines": [{"text": "跑步 游泳", "words": []}]}]}, ensure_ascii=False))
    t = treatment(s)
    p = t["scenes"][0]["params"]
    # rows in segments that light with the characters they gloss
    assert p["glosses"] == {"跑步 游泳": {"pinyin": [["pǎobù · ", 2], ["yóuyǒng", 2]], "fr": [["courir · ", 2], ["nager", 2]]}}
    assert p["gloss_sync"] is True
    assert p["gloss_rows"] == ["pinyin", "fr"] and p["fold_marks"] is False
    assert "SC" in t["direction"]["typography"]["family"]


def test_run_refuses_unknown_stages_and_runs_extra_ones_in_order(tmp_path):
    _song(tmp_path)
    with pytest.raises(ValueError, match="nope"):
        run(tmp_path, ["nope"])
    seen = []
    run(tmp_path, ["a", "check", "b"], extra={"a": lambda s, force: seen.append("a"), "b": lambda s, force: seen.append("b")})
    assert seen == ["a", "b"] and "publish" in STAGES


def test_a_relative_song_dir_renders_inside_the_song_folder(tmp_path, monkeypatch):
    from songmill import stages

    folder = tmp_path / "song"
    folder.mkdir()
    _song(folder)

    def fake_run(cmd, *, cwd, log=None, capped="", env=None):
        # like the real renderer: the output path is resolved against cwd
        out = Path(cwd) / cmd[5]
        out.write_bytes(b"mp4")
        Path(log).write_text(json.dumps({"meta": {"font": "f", "output": str(out)}}))

    monkeypatch.setattr(stages, "_run", fake_run)
    monkeypatch.setattr(stages, "libass_ffmpeg_dir", lambda *_: "")
    monkeypatch.chdir(tmp_path)
    run("song", ["render"])  # relative folder, as typed on the command line
    assert (folder / "render" / "lyrics.mp4").exists()
    assert not (folder / "song").exists()
    recorded = json.loads((folder / "render" / "render_result.json").read_text())["meta"]["output"]
    assert Path(recorded).exists() and Path(recorded).is_absolute()
