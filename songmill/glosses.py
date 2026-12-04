"""What each sung line means: the rows under it on screen, and its caption tracks.

The timing says which lines were SUNG (a vendor transcript can repeat, merge or split the
lyric's lines), so glosses are resolved against the timing's lines, not the lyric's:

- ``spec["glosses"]``: per line, ``{line text: {row: text}}``; keys compared without spaces.
- ``spec["unit_glosses"]``: per sung unit (a word, a phrase), ``{unit: {row: text}}``; a
  line's row is its units' rows joined with :data:`JOIN`. A line whose text is not split
  into known units by spaces is segmented greedily, longest unit first (a transcript that
  lists Chinese one character at a time still finds 打羽毛球).

A sung line no source covers is an error naming every such line: a caption track or an
on-screen row with silent holes is a plausible artifact nobody re-checks.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional

JOIN = " · "


def _key(text: str) -> str:
    return "".join(str(text).split())


def segment(text: str, units: Iterable[str]) -> Optional[list[str]]:
    """``text`` (spaces ignored) cut into known units, longest first; None if it cannot be.

    >>> segment("打羽毛球 打网球", ["打网球", "打羽毛球", "打"])
    ['打羽毛球', '打网球']
    >>> segment("打 羽 毛 球", ["打羽毛球"])
    ['打羽毛球']
    >>> segment("打排球", ["打网球"]) is None
    True
    """
    units = sorted({_key(u) for u in units if _key(u)}, key=len, reverse=True)
    s, out, i = _key(text), [], 0
    while i < len(s):
        hit = next((u for u in units if s.startswith(u, i)), None)
        if hit is None:
            return None
        out.append(hit)
        i += len(hit)
    return out


def line_glosses(lines: Iterable[str], spec: Mapping) -> dict[str, dict[str, str]]:
    """``{sung line: {row: text}}`` for every line, from the spec's per-line or per-unit glosses.

    >>> spec = {"unit_glosses": {"跑步": {"fr": "courir"}, "游泳": {"fr": "nager"}}}
    >>> line_glosses(["跑步 游泳"], spec)
    {'跑步 游泳': {'fr': 'courir · nager'}}
    """
    per_line = {_key(k): v for k, v in (spec.get("glosses") or {}).items()}
    per_unit = {_key(k): v for k, v in (spec.get("unit_glosses") or {}).items()}
    out, missing = {}, []
    for line in lines:
        if _key(line) in per_line:
            out[line] = dict(per_line[_key(line)])
            continue
        units = segment(line, per_unit) if per_unit else None
        if not units:
            missing.append(line)
            continue
        rows = {}
        for r in {r for u in units for r in per_unit[u]}:
            rows[r] = JOIN.join(per_unit[u][r] for u in units if per_unit[u].get(r))
        out[line] = rows
    if missing:
        raise ValueError(f"no gloss for {len(missing)} sung line(s): {missing}")
    return out


def caption_sources(captions: Mapping, glosses: Mapping[str, Mapping[str, str]]) -> dict:
    """muvid's caption map, with gloss row names resolved to ``{line: caption}`` mappings.

    >>> caption_sources({"fr": "fr", "ja-Latn": "hepburn"}, {"跑步": {"fr": "courir"}})
    {'fr': {'跑步': 'courir'}, 'ja-Latn': 'hepburn'}
    """
    rows = {r for g in glosses.values() for r in g}
    out = {}
    for lang, src in captions.items():
        if isinstance(src, str) and src in rows:
            out[lang] = {line: g.get(src, "") for line, g in glosses.items()}
        else:
            out[lang] = src
    return out
