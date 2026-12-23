"""Which take each output was made from, so that choosing the other take is followed.

The stages from ``stem`` to ``assemble`` each read what the ones before them wrote, and skip
when their own output exists. That is only right while the output still belongs to the spec's
``take`` and to the outputs before it. ``made_from.json`` in the song folder notes, per stage,
the take its output was made from, or why it has to be made again:

- a stage whose output was made from another take makes it again;
- a stage that makes its output again marks the later outputs that exist, so that they follow;
- a stage refuses to work from an earlier output that is itself outdated;
- an output with no note (made before notes were kept, or restored from elsewhere) is left
  as it is, and the stage says that it cannot tell.

A consumer's own stage that replaces one of these keeps the notes right by working inside
:func:`making`.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from songmill.spec import Song

NOTE = "made_from.json"
#: The stages whose output depends on the take, each on all those before it.
CHAIN = ("stem", "timing", "cut", "render", "assemble")
UNFINISHED = "the last run did not finish"


def output(song: Song, stage: str) -> Path:
    """The file whose existence says that ``stage`` (one of :data:`CHAIN`) has run."""
    return {
        "stem": song.path("stems", "vocals.wav"),
        "timing": song.path("timing_final.json"),
        "cut": song.path("song_cut.mp3"),
        "render": song.path("render", "lyrics.mp4"),
        "assemble": song.path("final", song.spec.get("video_file") or "video.mp4"),
    }[stage]


def _take(song: Song) -> Optional[str]:
    take = song.spec.get("take")
    return str(take) if take else None


def _read(song: Song) -> dict:
    p = song.path(NOTE)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _write(song: Song, notes: dict) -> None:
    song.path(NOTE).write_text(json.dumps(notes, ensure_ascii=False, indent=1), encoding="utf-8")


def noted_take(song: Song, stage: str) -> Optional[str]:
    """The take the output of ``stage`` was made from; None when that was not noted."""
    return _read(song).get(stage, {}).get("take")


def outdated(song: Song, stage: str) -> Optional[str]:
    """Why the output of ``stage`` no longer fits the spec; None if it does, or if nothing was noted."""
    note, take = _read(song).get(stage, {}), _take(song)
    if note.get("redo"):
        return note["redo"]
    if take and note.get("take") and note["take"] != take:
        return f"it was made from take {note['take']} and the spec says {take}"
    return None


def require_current(song: Song, stages) -> None:
    """Raise when the output of one of ``stages`` is outdated, naming the first one to run again."""
    for stage in stages:
        why = outdated(song, stage)
        if why:
            raise ValueError(f"{output(song, stage).name} is outdated ({why}): run `{stage}` and the stages after it")


def is_made(song: Song, stage: str, *, force: bool = False) -> bool:
    """Whether ``stage`` can be skipped: its output is there and nothing says it is outdated. Says why."""
    if force or not output(song, stage).exists():
        return False
    why = outdated(song, stage)
    if why:
        print(f"{stage}: making it again: {why}", flush=True)
        return False
    unknown = "" if noted_take(song, stage) else " (its take was not noted; --force makes it again if it is from another one)"
    print(f"{stage}: exists{unknown}", flush=True)
    return True


@contextmanager
def making(song: Song, stage: str) -> Iterator[None]:
    """Around the work of ``stage``: note its take once done, and mark the outputs that depend on it.

    The marks are written before the work starts, so a run that stops halfway is not taken for done.
    A stem that was only missing marks nothing: the same take gives the same stem.
    """
    at = CHAIN.index(stage)
    require_current(song, CHAIN[:at])
    notes = _read(song)
    if stage != "stem" or output(song, stage).exists():
        for later in CHAIN[at + 1 :]:
            if output(song, later).exists():
                notes[later] = {**notes.get(later, {}), "redo": f"`{stage}` was made again"}
    notes[stage] = {"take": _take(song), "redo": UNFINISHED}
    _write(song, notes)
    yield
    notes[stage] = {"take": _take(song)}
    _write(song, notes)
