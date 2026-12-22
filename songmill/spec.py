"""The song spec: one ``spec.json`` per song folder, and the settings songmill reads from it.

A song folder holds everything about one song: ``spec.json`` (the decisions, written by a
person or a consumer's own front end), ``lyrics.md`` (Suno's ``[Section]`` format), and
every file the stages write. The spec is data; nothing about a particular song lives in code.

Keys a stage reads (all optional unless the stage says otherwise):

``suno_title``, ``style``, ``suno`` (``model``, ``vocal_gender``, ``poll_timeout_s``)
    the ``song`` stage.
``take``
    which Suno take (``"1"``, ``"2"``) the video is made from; set by a person or a
    consumer's picker before ``stem``.
``script``
    ``"kana"`` (default), ``"hanzi"`` or ``"devanagari"`` (Hindi, timed per akshara):
    muvid's alignment romanizer, and the font family for render.
``emphasis``, ``palette``, ``video`` (``lines_on_screen``, ``size``, ``font``, ``rows``)
    the ``render`` stage.
``glosses`` / ``unit_glosses``
    rows shown under each sung line and the source of caption tracks: per line
    (``{line text: {row: text}}``) or per sung unit (``{unit: {row: text}}``,
    joined with " · " over a line's units). See :mod:`songmill.glosses`.
``captions``
    ``{language tag: source}``; a source is a gloss row name, a muvid transform name
    (``"hepburn"``, ``"original"``) or a ``{line text: caption}`` mapping.
``card``, ``endcard``
    the title page and the end card (``cards``).
``video_file``, ``yt_title``, ``yt_description``, ``youtube``
    ``assemble`` and ``publish``.
``timing_overrides``
    a person's recorded judgements about one song's timing (muvid#155); ``null``: none.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Mapping

DEFAULT_PALETTE = {"bg": "#14161f", "fg": "#f2efe6", "accent": "#ffd23f", "dim": "#5a5d6b"}
#: CJK-capable fonts by platform and script; ``video.font`` in the spec wins.
FONTS = {
    ("darwin", "kana"): "Hiragino Sans",
    ("linux", "kana"): "Noto Sans CJK JP",
    ("darwin", "hanzi"): "Heiti SC",
    ("linux", "hanzi"): "Noto Sans CJK SC",
    ("darwin", "devanagari"): "Kohinoor Devanagari",
    ("linux", "devanagari"): "Noto Sans Devanagari",
}


@dataclass(frozen=True)
class Settings:
    """How songmill produces, apart from what one song decides. Every field is overridable
    from the spec's ``songmill`` section, so a consumer tunes them without code."""

    pad_s: float = 0.8  # minimum head pad (first frame held, audio delayed)
    title_s: float = 3.0  # title card on screen
    title_clear_s: float = 0.6  # gap between the title fading and the first sung glyph
    endcard_s: float = 3.0
    tail_s: float = 5.7  # kept after the last vocal
    fade_s: float = 4.0
    suno_model: str = "V5"
    poll_timeout_s: int = 1500
    allow_download: bool = True  # Demucs / MMS_FA weights (CC-BY-NC) may be fetched
    repair_spills: bool = True
    memory_cap: str = ""  # of a heavy stage, like "6G"; "": songmill.heavy's default for the platform; "none": no cap
    heavy_slots: int = 2  # heavy stages at once on this machine; keep it the same across songs
    ffmpeg_dir: str = ""  # a directory whose ffmpeg has libass, put first on PATH for render
    playlists: tuple = ()  # YouTube playlists every upload joins (plus the spec's own)

    @classmethod
    def from_spec(cls, spec: Mapping[str, Any]) -> "Settings":
        own = dict(spec.get("songmill") or {})
        names = {f.name for f in fields(cls)}
        unknown = sorted(set(own) - names)
        if unknown:
            raise ValueError(f"unknown songmill settings {unknown}; known: {sorted(names)}")
        if "playlists" in own:
            own["playlists"] = tuple(own["playlists"])
        return cls(**own)


@dataclass
class Song:
    """One song folder and its spec."""

    dir: Path
    spec: dict = field(default_factory=dict)

    @classmethod
    def load(cls, d: "str | Path") -> "Song":
        d = Path(d).resolve()  # absolute once, so a stage that runs with cwd=d never re-joins a relative d
        p = d / "spec.json"
        if not p.exists():
            raise FileNotFoundError(f"no spec.json in {d}")
        return cls(d, json.loads(p.read_text(encoding="utf-8")))

    def save(self) -> None:
        (self.dir / "spec.json").write_text(json.dumps(self.spec, ensure_ascii=False, indent=1), encoding="utf-8")

    @property
    def settings(self) -> Settings:
        return Settings.from_spec(self.spec)

    @property
    def script(self) -> str:
        return self.spec.get("script", "kana")

    @property
    def palette(self) -> dict:
        return {**DEFAULT_PALETTE, **(self.spec.get("palette") or (self.spec.get("video") or {}).get("palette") or {})}

    @property
    def font(self) -> str:
        v = self.spec.get("video") or {}
        f = v.get("font")
        if isinstance(f, Mapping):
            f = f.get(sys.platform)
        return f or FONTS.get(("linux" if sys.platform.startswith("linux") else sys.platform, self.script), "Noto Sans CJK JP")

    @property
    def take(self) -> str:
        t = self.spec.get("take")
        if not t:
            raise ValueError(f"{self.dir.name}: no take chosen yet (spec 'take'); run `takes` and choose one")
        return str(t)

    def path(self, *parts: str) -> Path:
        return self.dir.joinpath(*parts)

    def lyric_lines(self) -> list[str]:
        return [l.strip() for l in self.path("lyrics.md").read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.startswith(("#", "["))]
