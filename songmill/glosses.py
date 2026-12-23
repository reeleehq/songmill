"""What each sung line means: the rows under it on screen, and its caption tracks.

The timing says which lines were SUNG (a vendor transcript can repeat, merge or split the
lyric's lines), so glosses are resolved against the timing's lines, not the lyric's:

- ``spec["glosses"]``: per line, ``{line text: {row: text}}``; keys compared without spaces.
- ``spec["unit_glosses"]``: per sung unit (a word, a phrase), ``{unit: {row: text}}``; a
  line's row is its units' rows joined with :data:`JOIN`. A line whose text is not split
  into known units by spaces is segmented greedily, longest unit first (a transcript that
  lists Chinese one character at a time still finds 打羽毛球).

A sung line no source covers is an error naming every such line, and so is a line without
a row that the screen or a caption track asks for: silent holes there make a plausible
artifact nobody re-checks. To leave a row out on purpose, write it as an empty string.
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


def gloss_rows(spec: Mapping) -> set[str]:
    """Every row name the spec's glosses use, in any line or unit.

    >>> sorted(gloss_rows({"glosses": {"a": {"fr": "x"}}, "unit_glosses": {"b": {"en": "y"}}}))
    ['en', 'fr']
    """
    return {r for kind in ("glosses", "unit_glosses") for g in (spec.get(kind) or {}).values() for r in g or {}}


def line_glosses(lines: Iterable[str], spec: Mapping, *, rows: Iterable[str] = ()) -> dict[str, dict[str, str]]:
    """``{sung line: {row: text}}`` for every line, from the spec's per-line or per-unit glosses.

    ``rows`` are the rows somebody will show: a line without one of them is an error. A line made
    of units has a row only when every one of its units has it (``""`` counts, and adds nothing),
    so a row never comes out with a unit silently dropped.

    >>> spec = {"unit_glosses": {"跑步": {"fr": "courir"}, "游泳": {"fr": "nager"}}}
    >>> line_glosses(["跑步 游泳"], spec)
    {'跑步 游泳': {'fr': 'courir · nager'}}
    >>> line_glosses(["跑步 游泳"], {"unit_glosses": {"跑步": {"fr": "courir"}, "游泳": {}}}, rows=["fr"])
    Traceback (most recent call last):
    ...
    ValueError: no 'fr' gloss for 1 sung line(s): 跑步 游泳 (游泳); write "" to leave one out on purpose
    """
    return {
        line: {r: JOIN.join(filter(None, parts)) for r, parts in texts.items()}
        for line, (_, texts) in _line_parts(lines, spec, rows=rows).items()
    }


def _line_parts(lines: Iterable[str], spec: Mapping, *, rows: Iterable[str]) -> dict[str, tuple[Optional[list[str]], dict[str, list[str]]]]:
    """``{sung line: (its units, {row: [the text of each unit]})}``; for a line with a gloss of its own, ``(None, {row: [text]})``."""
    rows = list(rows)
    # a null entry has no rows: it is missing like any other
    per_line = {_key(k): v or {} for k, v in (spec.get("glosses") or {}).items()}
    per_unit = {_key(k): v or {} for k, v in (spec.get("unit_glosses") or {}).items()}
    out, missing, lacking = {}, [], {r: [] for r in rows}
    for line in lines:
        if _key(line) in per_line:
            units, given = None, [per_line[_key(line)]]
        else:
            units = segment(line, per_unit) if per_unit else None
            if not units:
                missing.append(line)
                continue
            given = [per_unit[u] for u in units]
        texts = {}
        for r in dict.fromkeys(r for g in given for r in g):
            if wrong := [g[r] for g in given if g.get(r) is not None and not isinstance(g[r], str)]:
                raise ValueError(f"the {r!r} gloss of {line} is not a text: {wrong[0]!r}")
            if all(g.get(r) is not None for g in given):
                texts[r] = [g[r] for g in given]
        out[line] = units, texts
        for r in rows:
            if r not in texts:
                without = [u for u in dict.fromkeys(units or ()) if per_unit[u].get(r) is None]
                lacking[r].append(f"{line} ({', '.join(without)})" if without else line)
    if missing:
        raise ValueError(f"no gloss for {len(missing)} sung line(s): {missing}")
    holes = {r: list(dict.fromkeys(ls)) for r, ls in lacking.items() if ls}
    if holes:
        said = "; ".join(f"no {r!r} gloss for {len(ls)} sung line(s): {', '.join(ls)}" for r, ls in holes.items())
        raise ValueError(f'{said}; write "" to leave one out on purpose')
    return out


def caption_sources(captions: Mapping, glosses: Mapping[str, Mapping[str, str]]) -> dict:
    """muvid's caption map, with gloss row names resolved to ``{line: caption}`` mappings.

    A line without the row is left out of the mapping, not mapped to ``""``: muvid reads ``""`` as
    "no caption here, on purpose" and refuses a line the mapping does not cover.

    >>> caption_sources({"fr": "fr", "ja-Latn": "hepburn"}, {"跑步": {"fr": "courir"}})
    {'fr': {'跑步': 'courir'}, 'ja-Latn': 'hepburn'}
    """
    rows = {r for g in glosses.values() for r in g}
    out = {}
    for lang, src in captions.items():
        if isinstance(src, str) and src in rows:
            out[lang] = {line: g[src] for line, g in glosses.items() if g.get(src) is not None}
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


def row_segments(chunks: list[str], text: str | list[str], *, syllabic: bool = False) -> list[list]:
    """One gloss row as ``[[text, n glyphs], ...]``, for a lyric video that lights it as it is sung.

    ``text`` is the row, cut at :data:`JOIN` when that gives one part per sung chunk (a unit, or a
    space-separated part of the line), or the list of those parts. A syllabic row (pinyin) is cut
    further at each word when its syllables match the chunk's characters. What cannot be matched
    stays whole. An empty part of a list shows nothing: the text before it stays the last one lit.

    >>> row_segments(["你好", "你好"], "Nǐ hǎo · Nǐ hǎo", syllabic=True)
    [['Nǐ ', 1], ['hǎo · ', 1], ['Nǐ ', 1], ['hǎo', 1]]
    >>> row_segments(["你好", "你好"], "Bonjour ! · Bonjour !")
    [['Bonjour ! · ', 2], ['Bonjour !', 2]]
    >>> row_segments(["我叫李芳"], "Je m'appelle Li Fang")
    [["Je m'appelle Li Fang", 4]]
    >>> row_segments(["跑步", "游泳", "唱歌"], ["courir", "", "chanter"])
    [['courir · ', 4], ['chanter', 2]]
    """
    if isinstance(text, str):
        parts, shown = text.split(JOIN), None
    else:
        parts, text = list(text), JOIN.join(filter(None, text))
        shown = [i for i, part in enumerate(parts) if part]
    if len(parts) != len(chunks):
        chunks, parts, shown = ["".join(chunks)], [text], None
    followed = shown[:-1] if shown is not None else range(len(parts) - 1)  # the parts a separator comes after
    out: list[list] = []
    for i, (chunk, part) in enumerate(zip(chunks, parts)):
        n = _glyphs(chunk)
        part += JOIN if i in followed else ""
        if part or not out:
            out.extend((syllabic and _by_syllable(part, n)) or [[part, n]])
        else:
            out[-1][1] += n
    return out


def synced_glosses(lines: Iterable[str], spec: Mapping, *, rows: Iterable[str] = (), syllabic_rows: Iterable[str] = SYLLABIC_ROWS) -> dict:
    """``{sung line: {row: [[text, n], ...]}}``: :func:`line_glosses` cut into segments that light
    with the characters they gloss (muvid ``glyph_pages`` with ``gloss_sync``). ``rows`` must be there, as in it.

    >>> spec = {"unit_glosses": {"跑步": {"pinyin": "pǎobù", "fr": "courir"}, "游泳": {"pinyin": "yóuyǒng", "fr": "nager"}}}
    >>> synced_glosses(["跑步游泳"], spec)["跑步游泳"]["fr"]
    [['courir · ', 2], ['nager', 2]]
    """
    syllabic_rows = set(syllabic_rows)
    out = {}
    for line, (units, texts) in _line_parts(lines, spec, rows=rows).items():
        out[line] = {}
        for r, parts in texts.items():
            # a unit's text goes with that unit; a line's own gloss is one text, cut where it can be
            chunks, text = (units, parts) if units else (line.split(), parts[0])
            out[line][r] = row_segments(chunks, text, syllabic=r in syllabic_rows) if any(parts) else ""
    return out
