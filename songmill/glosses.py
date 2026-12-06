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

import re
import unicodedata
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


#: The gloss rows whose words are counted in syllables, one per sung character (pinyin).
SYLLABIC_ROWS = ("pinyin",)
_VOWELS = "aeiouüvāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ"
_NUCLEUS = re.compile(f"[{_VOWELS}]+", re.IGNORECASE)


def syllables(word: str) -> int:
    """How many pinyin syllables ``word`` holds: one vowel cluster each.

    >>> [syllables(w) for w in ("Nǐ", "hǎo", "Lǎoshī", "xiǎo", "shénme", "Xī'ān", "·", "!")]
    [1, 1, 2, 1, 2, 2, 0, 0]
    """
    return len(_NUCLEUS.findall(word))


def _glyphs(text: str) -> int:
    """The sung characters of ``text``: neither space nor punctuation."""
    return sum(1 for c in text if not c.isspace() and not unicodedata.category(c).startswith("P"))


def _by_syllable(text: str, n: int) -> Optional[list[list]]:
    """``text`` cut after each word, each word covering its syllable count; None unless they add up to ``n``."""
    words = re.findall(r"\S+\s*", text)
    lead = text[: len(text) - len(text.lstrip())]
    out: list[list] = []
    for w in words:
        k = syllables(w)
        if out and k == 0:  # a separator or a stray mark rides with the word before
            out[-1][0] += w
        else:
            out.append([w, k])
    if out:
        out[0][0] = lead + out[0][0]
    return out if out and sum(k for _, k in out) == n else None


def row_segments(chunks: list[str], text: str, *, syllabic: bool = False) -> list[list]:
    """One gloss row as ``[[text, n glyphs], ...]``, for a lyric video that lights it as it is sung.

    The row is cut at :data:`JOIN` when it has one part per sung chunk (a unit, or a
    space-separated part of the line), and a syllabic row (pinyin) further at each word
    when its syllables match the chunk's characters. What cannot be matched stays whole.

    >>> row_segments(["你好", "你好"], "Nǐ hǎo · Nǐ hǎo", syllabic=True)
    [['Nǐ ', 1], ['hǎo · ', 1], ['Nǐ ', 1], ['hǎo', 1]]
    >>> row_segments(["你好", "你好"], "Bonjour ! · Bonjour !")
    [['Bonjour ! · ', 2], ['Bonjour !', 2]]
    >>> row_segments(["我叫李芳"], "Je m'appelle Li Fang")
    [["Je m'appelle Li Fang", 4]]
    """
    sizes = [_glyphs(c) for c in chunks]
    parts = text.split(JOIN)
    if len(parts) == len(chunks) > 1:
        segs = [[p + (JOIN if i < len(parts) - 1 else ""), k] for i, (p, k) in enumerate(zip(parts, sizes))]
    else:
        segs = [[text, sum(sizes)]]
    if not syllabic:
        return segs
    out = []
    for t, k in segs:
        out.extend(_by_syllable(t, k) or [[t, k]])
    return out


def synced_glosses(lines: Iterable[str], spec: Mapping, *, syllabic_rows: Iterable[str] = SYLLABIC_ROWS) -> dict:
    """``{sung line: {row: [[text, n], ...]}}``: :func:`line_glosses` cut into segments that light
    with the characters they gloss (muvid ``glyph_pages`` with ``gloss_sync``).

    >>> spec = {"unit_glosses": {"跑步": {"pinyin": "pǎobù", "fr": "courir"}, "游泳": {"pinyin": "yóuyǒng", "fr": "nager"}}}
    >>> synced_glosses(["跑步游泳"], spec)["跑步游泳"]["fr"]
    [['courir · ', 2], ['nager', 2]]
    """
    syllabic_rows = set(syllabic_rows)
    per_line = {_key(k) for k in (spec.get("glosses") or {})}
    per_unit = {_key(k) for k in (spec.get("unit_glosses") or {})}
    out = {}
    for line, rows in line_glosses(list(lines), spec).items():
        chunks = line.split() if _key(line) in per_line else (segment(line, per_unit) or [line])
        out[line] = {r: row_segments(chunks, t, syllabic=r in syllabic_rows) for r, t in rows.items()}
    return out
