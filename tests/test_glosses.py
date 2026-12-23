"""A gloss row that is asked for and not written is an error; an empty string is a choice."""

import json
from pathlib import Path

import pytest

from songmill import Song, stages, treatment
from songmill.glosses import caption_sources, gloss_rows, line_glosses, synced_glosses

UNITS = {"跑步": {"pinyin": "pǎobù", "fr": "courir"}, "游泳": {"pinyin": "yóuyǒng"}}


def _timed_song(tmp_path, *lines, **spec):
    (tmp_path / "spec.json").write_text(json.dumps({"id": "s", "script": "hanzi", "video_file": "v.mp4", **spec}))
    glyph = {"start": 9.0}
    timing = {"sections": [{"lines": [{"text": t, "words": [{"glyphs": [glyph]}]} for t in lines]}]}
    (tmp_path / "timing_final.json").write_text(json.dumps(timing))
    return Song.load(tmp_path)


@pytest.mark.parametrize("sync", [True, False])
def test_the_screen_refuses_a_line_whose_unit_lacks_an_asked_row(tmp_path, sync):
    s = _timed_song(tmp_path, "跑步 游泳", unit_glosses=UNITS, video={"rows": ["pinyin", "fr"], "gloss_sync": sync})
    with pytest.raises(ValueError, match="no 'fr' gloss for 1 sung line.*跑步 游泳 .游泳"):
        treatment(s)
    s.spec["video"]["rows"] = ["pinyin"]  # a row nobody asks for may have gaps
    assert "fr" not in treatment(s)["scenes"][0]["params"]["glosses"]["跑步 游泳"]


def test_the_screen_refuses_a_line_gloss_without_an_asked_row(tmp_path):
    s = _timed_song(tmp_path, "a", "b", glosses={"a": {"fr": "x"}, "b": {"en": "y"}}, video={"rows": ["fr"]})
    with pytest.raises(ValueError, match="no 'fr' gloss for 1 sung line.*: b;"):
        treatment(s)


def test_an_empty_string_leaves_a_row_out_on_purpose():
    units = {**UNITS, "游泳": {"fr": ""}}
    assert line_glosses(["跑步 游泳", "游泳"], {"unit_glosses": units}, rows=["fr"]) == {
        "跑步 游泳": {"fr": "courir"}, "游泳": {"fr": ""}}
    assert caption_sources({"fr": "fr"}, {"a": {"fr": "x"}, "b": {"fr": ""}}) == {"fr": {"a": "x", "b": ""}}


def test_an_empty_row_is_left_out_of_a_synced_screen_too():
    # muvid drops a row whose value is empty; a segment of no text would keep its height
    units = {"跑步": {"fr": "courir"}, "游泳": {"fr": ""}}
    assert synced_glosses(["跑步", "游泳"], {"unit_glosses": units}, rows=["fr"]) == {
        "跑步": {"fr": [["courir", 2]]}, "游泳": {"fr": ""}}


def _synced(line, texts, row="fr", **more):
    return synced_glosses([line], {"unit_glosses": {u: {row: t} for u, t in texts.items()}, **more}, rows=[row])[line][row]


@pytest.mark.parametrize("texts, segments", [
    ({"跑步": "courir", "游泳": "", "唱歌": "chanter"}, [["courir · ", 4], ["chanter", 2]]),
    ({"跑步": "courir", "游泳": "nager", "唱歌": ""}, [["courir · ", 2], ["nager", 4]]),
    ({"跑步": "courir", "游泳": "", "唱歌": ""}, [["courir", 6]]),
    ({"跑步": "", "游泳": "nager", "唱歌": "chanter"}, [["", 2], ["nager · ", 2], ["chanter", 2]]),
    ({"跑步": "", "游泳": "", "唱歌": "chanter"}, [["", 4], ["chanter", 2]]),
    ({"跑步": "courir · vite", "游泳": "nager", "唱歌": "chanter"}, [["courir · vite · ", 2], ["nager · ", 2], ["chanter", 2]]),
])
@pytest.mark.parametrize("line", ["跑步 游泳 唱歌", "跑步游泳唱歌"])
def test_a_unit_without_a_text_leaves_the_others_lit_in_their_time(line, texts, segments):
    assert _synced(line, texts) == segments
    # what is shown is the row of a still screen, and every sung character is counted
    spec = {"unit_glosses": {u: {"fr": t} for u, t in texts.items()}}
    assert "".join(t for t, _ in segments) == line_glosses([line], spec)[line]["fr"] and sum(n for _, n in segments) == 6


def test_a_syllabic_row_with_an_empty_unit_is_still_cut_at_its_words():
    assert _synced("你好 跑步 你好", {"你好": "Nǐ hǎo", "跑步": ""}, "pinyin") == [["Nǐ ", 1], ["hǎo · ", 3], ["Nǐ ", 1], ["hǎo", 1]]


@pytest.mark.parametrize("spec, said", [
    ({"glosses": {"a": None, "b": {"fr": "x"}}}, "no 'fr' gloss for 1 sung line.*: a;"),
    ({"unit_glosses": {"a": None, "b": {"fr": "x"}}}, "no 'fr' gloss for 1 sung line.*: a .a.;"),
])
def test_a_null_entry_of_a_sung_line_is_a_missing_gloss(spec, said):
    for made in (line_glosses, synced_glosses):
        with pytest.raises(ValueError, match=said):
            made(["a", "b"], spec, rows=["fr"])
        assert made(["a"], spec) == {"a": {}}  # nobody asks for a row


@pytest.mark.parametrize("value", [["courir", "vite"], True, 5, {"x": "y"}, [], {}, 0, False])
@pytest.mark.parametrize("line, kind", [("跑步 游泳", "unit_glosses"), ("游泳 跑步", "unit_glosses"), ("跑步", "glosses")])
def test_a_gloss_that_is_not_a_text_is_refused_by_name(value, line, kind):
    spec = {kind: {"跑步": {"fr": value}, "游泳": {"fr": "nager"}}}
    before = json.dumps(spec)
    for made in (line_glosses, synced_glosses):
        with pytest.raises(ValueError, match=f"the 'fr' gloss of {line} is not a text"):
            made([line], spec)
    assert json.dumps(spec) == before


@pytest.mark.parametrize("text", ["courir ·  · chanter", " · nager · chanter", "courir · nager · ", "courir", " · "])
def test_a_line_with_a_gloss_of_its_own_shows_it_as_it_is_written(text):
    line = "跑步 游泳 唱歌"
    segments = synced_glosses([line], {"glosses": {line: {"fr": text}}})[line]["fr"]
    assert "".join(t for t, _ in segments) == text and sum(n for _, n in segments) == 6


def test_every_lacking_row_is_named_at_once():
    with pytest.raises(ValueError, match="no 'en' gloss.*: a; no 'fr' gloss.*: b;"):
        line_glosses(["a", "b"], {"glosses": {"a": {"fr": "x"}, "b": {"en": "y"}}}, rows=["en", "fr"])


def test_a_null_entry_for_something_never_sung_is_ignored():
    assert gloss_rows({"unit_glosses": {"x": None, "y": {"fr": "z"}}}) == {"fr"}


def test_caption_sources_leaves_an_uncovered_line_for_muvid_to_refuse():
    assert caption_sources({"fr": "fr"}, {"a": {"fr": "x"}, "b": {"en": "y"}}) == {"fr": {"a": "x"}}


@pytest.fixture
def assembled(monkeypatch):
    """``assemble`` with its video tools stubbed; the caption command's sources are what it returns."""
    import sys
    from types import ModuleType

    def module(name, **attrs):
        m = ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)

    for name in ("mixing", "mixing.video", "mixing.audio"):
        module(name, __path__=[])
    module("mixing.video.video_concat", concatenate_videos=None)
    module("mixing.audio.audio_ops", find_audio_offset=lambda *_: 0.0)
    module("tituli", TimedOverlay=None, __path__=[])
    module("tituli.video", overlay=None, still=None)
    calls = []
    monkeypatch.setattr(stages, "_run", lambda cmd, **kw: calls.append(json.loads(cmd[6])))

    def run(song):
        song.path("final").mkdir(exist_ok=True)
        song.path("final", "v.mp4").write_bytes(b"")  # the video is there: only the captions are made
        stages.assemble(song)
        return {lang: json.loads(song.path(f).read_text()) for lang, f in calls[-1].items() if f.endswith(".json")}

    return run


def test_a_caption_track_refuses_a_line_without_its_row(tmp_path, assembled):
    song = _timed_song(tmp_path, "a", "b", glosses={"a": {"fr": "x"}, "b": {"en": "y"}}, captions={"fr": "fr"})
    with pytest.raises(ValueError, match="no 'fr' gloss for 1 sung line.*: b;"):
        assembled(song)
    assert not Path(tmp_path, "captions_fr.json").exists()
    song.spec["glosses"]["b"]["fr"] = ""
    assert assembled(song) == {"fr": {"a": "x", "b": ""}}
