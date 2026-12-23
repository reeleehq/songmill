"""Which take each output was made from, so that choosing the other take is followed.

The stages from ``stem`` to ``assemble`` each read what earlier ones wrote, and skip when their
own output exists. That is only right while the output still belongs to the spec's ``take`` and
to the outputs it was made from. ``made_from.json`` in the song folder notes, per stage, the
take its output was made from, or why it has to be made again:

- a stage whose output was made from another take makes it again;
- a stage that makes its output again marks all the later ones, so that they follow;
- a stage that only fills in a missing output marks nothing, since the later outputs already
  belong to it. The one exception: a new ``timing_final.json`` has the uncut length, so ``cut``
  runs again;
- a stage refuses to work from an input that is itself outdated;
- an output with no note (made before notes were kept, or restored from elsewhere) is left as
  it is, and the stage says that it cannot tell. What is made from it has no known take either.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from songmill.spec import Song

NOTE = "made_from.json"
#: The stages whose output depends on the take, in order, each with the stages whose outputs it reads.
INPUTS = {
    "stem": (),
    "timing": ("stem",),
    "cut": ("stem", "timing"),
    "render": ("timing", "cut"),
    "assemble": ("timing", "render"),
}
CHAIN = tuple(INPUTS)
UNFINISHED = "the last run did not finish"
FROM_THE_START = "run `stem --force` alone, then the other stages without --force"


def output(song: Song, stage: str) -> Path:
    """The file whose existence says that ``stage`` (one of :data:`CHAIN`) has run."""
    return {
        "stem": song.path("stems", "vocals.wav"),
        "timing": song.path("timing_final.json"),
        "cut": song.path("song_cut.mp3"),
        "render": song.path("render", "lyrics.mp4"),
        "assemble": song.path("final", song.spec.get("video_file") or "video.mp4"),
    }[stage]


def _take(song: Song) -> str | None:
    take = song.spec.get("take")
    return str(take) if take else None


def _read(song: Song) -> dict:
    p = song.path(NOTE)
    if not p.exists():
        return {}
    try:
        notes = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(notes, dict) or not all(isinstance(n, dict) for n in notes.values()):
            raise ValueError("it is not an object of notes")
        return notes
    except ValueError as e:
        raise ValueError(f"{p} cannot be read ({e}); move it away to go on without its notes") from e


def _write(song: Song, notes: dict) -> None:
    p = song.path(NOTE)
    partial = p.with_suffix(".tmp")
    partial.write_text(json.dumps(notes, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(partial, p)


def file_state(path: Path) -> list | None:
    """What tells whether a file was written since; None when it is not there."""
    if not path.exists():
        return None
    st = path.stat()
    return [st.st_mtime_ns, st.st_size]


def note_of(song: Song, stage: str) -> dict:
    """What is noted about the output of ``stage``; empty when nothing is."""
    return _read(song).get(stage, {})


def noted_take(song: Song, stage: str) -> str | None:
    """The take the output of ``stage`` was made from; None when that is not known."""
    return note_of(song, stage).get("take")


def _of_another_take(song: Song, note: dict) -> bool:
    return bool(_take(song) and note.get("take") and note["take"] != _take(song))


def outdated(song: Song, stage: str) -> str | None:
    """Why the output of ``stage`` no longer fits the spec; None if it does, or if that is not known."""
    note = note_of(song, stage)
    if note.get("redo"):
        return note["redo"]
    if _of_another_take(song, note):
        return f"it was made from take {note['take']} and the spec says {_take(song)}"
    return None


def require_current(song: Song, *stages: str) -> None:
    """Raise when the output of one of ``stages`` is outdated, naming the stage to run again."""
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
    unknown = "" if noted_take(song, stage) else f" (its take was not noted; if it is another one: {FROM_THE_START})"
    print(f"{stage}: exists{unknown}", flush=True)
    return True


@contextmanager
def making(song: Song, stage: str, *, force: bool = False) -> Iterator[dict]:
    """Around the work of ``stage`` (one of :data:`CHAIN`): note its take, and mark the outputs that depend on it.

    Notes are written before the work starts, so a run that stops halfway is not taken for done;
    when it fails without having written its output, they are put back as they were. The mapping
    given to the ``with`` block is kept in the note; it has ``filling_in`` when the output was only
    missing (and not forced), so that what was made from it still holds.
    """
    require_current(song, *INPUTS[stage])
    before, was = _read(song), file_state(output(song, stage))
    note = before.get(stage, {})
    if force:
        filling_in = False
    elif note.get("redo"):
        filling_in = bool(note.get("filling_in")) and not _of_another_take(song, note)
    else:
        filling_in = was is None and not _of_another_take(song, note)

    unknown = [i for i in INPUTS[stage] if not before.get(i, {}).get("take")]
    if unknown:
        names = ", ".join(output(song, i).name for i in unknown)
        print(f"{stage}: the take of {names} was not noted; if it is another one: {FROM_THE_START}", flush=True)
    done = {"take": None if unknown else _take(song)}
    if filling_in:
        done = {**note, **done, "filling_in": True}
        done.pop("redo", None)

    notes = {**before, stage: {**note, "take": _take(song), "redo": UNFINISHED, "filling_in": filling_in}}
    reason = f"`{stage}` was made again"
    if not filling_in:
        for later in CHAIN[CHAIN.index(stage) + 1 :]:
            notes[later] = {"take": before.get(later, {}).get("take"), "redo": reason}
    elif stage == "timing" and output(song, "cut").exists() and not before.get("cut", {}).get("redo"):
        notes["cut"] = {**before.get("cut", {}), "redo": f"{reason}, with the uncut length", "filling_in": True}
    _write(song, notes)
    try:
        yield done
    except BaseException:
        if file_state(output(song, stage)) == was:
            _write(song, before)
        raise
    _write(song, {**notes, stage: done})
