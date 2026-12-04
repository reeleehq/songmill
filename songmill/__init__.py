"""songmill: a song folder in, a published sing-along lyric video out.

A resumable, spec-driven production runner for lyric videos. One folder per song holds a
``spec.json`` (the decisions) and ``lyrics.md``; ordered stages compose the fleet's
components into the song (arioso, Suno), the per-glyph timing (muvid), the render (muvid),
the cards (tituli), the assembly (tituli, mixing), the caption tracks (muvid) and the
YouTube upload (yb). Nothing about one song lives in code.

    >>> from songmill import STAGES
    >>> list(STAGES)[:3]
    ['check', 'song', 'takes']

    python -m songmill <song dir> song takes          # spends: one Suno call, two takes
    # ... choose the take (spec "take"), then
    python -m songmill <song dir> stem timing cut render cards assemble
    python -m songmill <song dir> publish

A consumer adds its own stages (picking a take, storing, ingesting into an app) by passing
them to :func:`run`; they share the same ``(song, *, force)`` signature.
"""

from songmill.glosses import caption_sources, line_glosses, segment
from songmill.run import run
from songmill.spec import Settings, Song
from songmill.stages import STAGES, treatment

__all__ = ["STAGES", "Settings", "Song", "caption_sources", "line_glosses", "run", "segment", "treatment"]
