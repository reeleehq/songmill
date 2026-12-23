"""Choosing the other take is followed by every stage; the tools the stages call are fakes that name what they read."""

import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from songmill import Song, run, stages
from songmill.made import NOTE

CHAIN = ["stem", "timing", "cut", "render", "assemble"]
OUTPUTS = ["stems/vocals.wav", "timing_final.json", "song_cut.mp3", "render/lyrics.mp4", "final/v.mp4"]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A song folder with two takes; each output's text holds the take (``take1``) it came from."""

    def module(name, **attrs):
        m = ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)

    def write(path, text):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(text)
        return path

    def crop_audio(src, start, end, *, output):
        return write(output, Path(src).read_text())

    class Words(dict):
        to_dict = dict

    class Rms(list):  # what `cut` asks of a loudness curve
        max = lambda self: 1.0
        __gt__ = lambda self, x: self

    ran = []

    def fake_run(cmd, *, cwd, log=None, **kw):
        cwd = Path(cwd)
        if cmd[1] == "-c":
            ran.append("stem")
            write(cwd / "stems/vocals.wav", (cwd / cmd[2].split("vocal_stem('")[1].split("'")[0]).read_text())
        elif cmd[3] == "glyphs":
            ran.append("timing")
            mix, stem = (cwd / cmd[4]).read_text(), (cwd / "stems/vocals.wav").read_text()
            glyph = {"start": 9.0, "from": [mix, stem]}
            line = {"text": "a", "words": [{"glyphs": [glyph]}]}
            write(cwd / "timing_final.json", json.dumps({"duration": 100, "sections": [{"lines": [line]}]}))
        elif cmd[3] == "render":
            ran.append("render")
            write(cwd / "render/lyrics.mp4", (cwd / "song_cut.mp3").read_text())
            write(log, json.dumps({"meta": {}}))

    module("muvid", __path__=[])
    module("muvid.lyricvid", __path__=[])
    module("muvid.lyricvid.timed_text", from_word_records=lambda words, **kw: Words(words=words))
    librosa_feature = type("F", (), {"rms": staticmethod(lambda **kw: [Rms()])})
    module("librosa", load=lambda *a, **kw: ([0] * 16000, 16000), feature=librosa_feature)
    module("numpy", where=lambda cond: [type("V", (), {"size": 0})()])
    for name in ("mixing", "mixing.video", "mixing.audio"):
        module(name, __path__=[])
    module("mixing.audio.audio_ops", crop_audio=crop_audio, find_audio_offset=lambda *_: 0.0,
           fade_out=lambda src, s, *, output: (ran.append("cut"), write(output, Path(src).read_text())))
    module("mixing.video.video_concat",
           concatenate_videos=lambda parts, *, output, **kw: (ran.append("assemble"), write(output, Path(parts[0]).read_text())))
    module("tituli", TimedOverlay=lambda *a, **kw: None, __path__=[])
    module("tituli.video", overlay=lambda src, _, out, **kw: write(out, Path(src).read_text()), still=None)
    monkeypatch.setattr(stages, "_run", fake_run)
    monkeypatch.setattr(stages, "libass_ffmpeg_dir", lambda *_: "")

    (tmp_path / "spec.json").write_text(json.dumps({"id": "s", "take": "1", "video_file": "v.mp4"}))
    (tmp_path / "song_meta.json").write_text(json.dumps([{"duration": 100}, {"duration": 90}]))
    (tmp_path / "final").mkdir()
    for v in "12":
        (tmp_path / f"song_v{v}.mp3").write_text(f"take{v}")
        (tmp_path / f"suno_words_v{v}.json").write_text('{"aligned_words": []}')

    class Folder:
        path = tmp_path

        def run(self, *names, **kw):
            """The stages that did some work."""
            ran.clear()
            run(tmp_path, names or CHAIN, **kw)
            return list(ran)

        def choose(self, take):
            song = Song.load(tmp_path)
            song.spec["take"] = take
            song.save()

        def takes(self):
            return {t for o in OUTPUTS for t in ("take1", "take2") if t in (tmp_path / o).read_text()}

        def duration(self):
            return json.loads((tmp_path / "timing_final.json").read_text())["duration"]

        def forget(self):
            """As a folder made before notes were kept."""
            (tmp_path / NOTE).rename(tmp_path / "forgotten.json")

    return Folder()


def test_a_second_run_does_nothing(folder):
    assert folder.run() == CHAIN and folder.takes() == {"take1"}
    assert folder.run() == []


def test_every_stage_follows_the_other_take(folder, capsys):
    folder.run()
    folder.choose("2")
    capsys.readouterr()
    assert folder.run() == CHAIN and folder.takes() == {"take2"}
    assert "stem: making it again: it was made from take 1 and the spec says 2" in capsys.readouterr().out
    assert folder.run() == []


def test_redoing_the_timing_brings_the_cut_and_the_rest_along(folder):
    folder.run()
    cut_length = folder.duration()
    assert cut_length < 100
    assert folder.run("timing", force=True) == ["timing"] and folder.duration() == 100
    assert folder.run() == ["cut", "render", "assemble"] and folder.duration() == cut_length


def test_a_stage_refuses_an_outdated_input(folder):
    folder.run()
    folder.choose("2")
    with pytest.raises(ValueError, match="vocals.wav is outdated .*take 1.*run `stem`"):
        folder.run("timing")
    assert folder.takes() == {"take1"}


def test_a_run_that_stopped_halfway_is_not_taken_for_done(folder, monkeypatch):
    folder.run("stem", "timing", "cut")
    real = stages._run

    def stops(cmd, **kw):
        real(cmd, **kw)
        raise KeyboardInterrupt

    monkeypatch.setattr(stages, "_run", stops)
    with pytest.raises(KeyboardInterrupt):
        folder.run("render")
    monkeypatch.setattr(stages, "_run", real)
    assert folder.run() == ["render", "assemble"]


def test_a_song_made_before_the_notes_is_left_alone_and_told(folder, capsys):
    folder.run()
    folder.forget()
    folder.choose("2")
    capsys.readouterr()
    assert folder.run() == [] and folder.takes() == {"take1"}
    out = capsys.readouterr().out
    assert all(f"{s}: exists (its take was not noted; --force" in out for s in CHAIN)
    assert folder.run("stem", force=True) == ["stem"]
    assert folder.run() == CHAIN[1:] and folder.takes() == {"take2"}


def test_a_stem_that_was_only_missing_changes_nothing_after_it(folder):
    folder.run()
    folder.forget()
    (folder.path / "stems/vocals.wav").rename(folder.path / "moved.wav")
    assert folder.run() == ["stem"]


def test_a_mosaic_of_an_earlier_render_is_refused(folder):
    import os

    folder.run()
    mosaic = folder.path / "render/lyrics_mosaic.mp4"
    mosaic.write_text("take1")
    os.utime(mosaic, (1, 1))
    folder.choose("2")
    with pytest.raises(ValueError, match="earlier render"):
        folder.run()
    mosaic.write_text("take2 mosaic")
    os.utime(mosaic, (4e9, 4e9))
    assert folder.run() == ["assemble"]
    assert (folder.path / "final/v.mp4").read_text() == "take2 mosaic"


@pytest.fixture
def uploads(monkeypatch):
    done = []

    def publish_video(path, meta, **kw):
        done.append(Path(path).read_text())
        return {"video_id": f"id{len(done)}", "url": f"u{len(done)}"}

    m = ModuleType("yb.youtube")
    m.__dict__.update(CaptionTrack=None, VideoMetadata=lambda **kw: None, add_video_to_playlist=None,
                      publish_video=publish_video, set_thumbnail=None, upsert_caption=None)
    monkeypatch.setitem(sys.modules, "yb", ModuleType("yb"))
    monkeypatch.setitem(sys.modules, "yb.youtube", m)
    return done


def test_publish_refuses_a_video_of_the_other_take_and_never_uploads_twice_unasked(folder, uploads):
    song = Song.load(folder.path)
    song.spec |= {"yt_title": "t", "yt_description": "d"}
    song.save()
    folder.run()
    folder.run("publish")
    folder.run("publish")
    assert uploads == ["take1"]
    folder.choose("2")
    with pytest.raises(ValueError, match="outdated"):
        folder.run("publish")
    folder.run()
    with pytest.raises(ValueError, match="u1 was made from take 1.*--force"):
        folder.run("publish")
    assert uploads == ["take1"]
    folder.run("publish", force=True)
    assert uploads == ["take1", "take2"]


def test_a_song_published_before_the_notes_publishes_as_before(folder, uploads):
    folder.run()
    folder.forget()
    (folder.path / "final/publish_result_unlisted.json").write_text('{"video_id": "old", "url": "u"}')
    folder.run("publish")
    assert uploads == []
