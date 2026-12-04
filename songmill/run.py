"""Run stages over a song folder, in the order given; and the command line.

    python -m songmill <song dir> <stage> [<stage> ...] [--force] [--extra module:mapping]

``--extra`` names a ``{name: stage}`` mapping a consumer ships (for example a picker or an
app ingest), so its stages run in the same command as songmill's own.
"""

from __future__ import annotations

import argparse
from importlib import import_module
from pathlib import Path
from typing import Mapping, Optional, Sequence

from songmill.spec import Song
from songmill.stages import STAGES, Stage


def run(song_dir, stages: Sequence[str], *, force: bool = False, extra: Optional[Mapping[str, Stage]] = None) -> Song:
    """Run ``stages`` (names) over ``song_dir`` in order; the spec is re-read before each one,
    so a stage that records a decision (a picker setting ``take``) is seen by the next."""
    table = {**STAGES, **(extra or {})}
    unknown = [s for s in stages if s not in table]
    if unknown:
        raise ValueError(f"unknown stage(s) {unknown}; known: {list(table)}")
    song = Song.load(song_dir)
    for name in stages:
        print(f"== {name}", flush=True)
        song = Song.load(song_dir)
        table[name](song, force=force)
    return song


def _load_extra(ref: str) -> Mapping[str, Stage]:
    mod, _, attr = ref.partition(":")
    return getattr(import_module(mod), attr or "STAGES")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="songmill", description="Run lyric-video production stages over a song folder.")
    ap.add_argument("song_dir", type=Path)
    ap.add_argument("stages", nargs="+")
    ap.add_argument("--force", action="store_true", help="redo a stage whose output exists")
    ap.add_argument("--extra", action="append", default=[], help="module:mapping of extra stages")
    a = ap.parse_args(argv)
    extra = {}
    for ref in a.extra:
        extra.update(_load_extra(ref))
    run(a.song_dir, a.stages, force=a.force, extra=extra)
