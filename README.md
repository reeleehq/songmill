# songmill

A song folder in, a published sing-along lyric video out.

```bash
pip install 'songmill[all]'
python -m songmill path/to/song song takes          # one Suno call (two takes): spends credits
# choose a take: "take": "1" in spec.json, then
python -m songmill path/to/song stem timing cut render cards assemble
python -m songmill path/to/song publish
```

Each song is a folder holding `spec.json` (every decision about the song) and `lyrics.md` (the lyric in Suno's `[Section]` format). The stages read the spec, write their outputs into the folder, and skip what already exists, so a run can stop anywhere and resume. From `stem` to `assemble`, when `take` changes or a stage is made again, the stages after it make their outputs again too (`made_from.json` notes what each was made from); filling in a file that was only missing does not count (except that `cut` follows `timing`), and `cards` is not followed: after `cards --force`, run `assemble --force`; an output whose take was not noted, from before notes were kept, is left alone, and the stage says so. Nothing about one song lives in code.

## Stages

| stage | does | with |
|---|---|---|
| `check` | the lyric uses only the spec's `glyphs`, when it names a set | |
| `song` | one Suno generation, two takes, with timestamped lyrics; the task id is saved before waiting, so a crash never pays twice | arioso |
| `takes` | per take: sung lines against the lyric, vocal span, long gaps, intelligibility | |
| `stem` | the chosen take's vocal stem | muvid (Demucs) |
| `timing` | per-glyph times, reconciled against the stem; `script` picks the romanizer (`kana`, `hanzi`) | muvid |
| `cut` | trims after the last vocal, with a fade | mixing |
| `render` | every character grey until it is sung, with gloss rows (a transliteration, a translation) under each line | muvid `glyph_pages` |
| `cards` | the title page and the end card | tituli |
| `assemble` | title over a padded intro, end card, caption tracks per language | tituli, mixing, muvid |
| `publish` | upload, captions, thumbnail, playlists, each recorded so a re-run finishes a partial publish | yb |

A consumer adds its own stages (picking a take, storing the files, feeding an app) with `--extra module:mapping`, or `run(song_dir, stages, extra={...})` in Python. A stage is `stage(song, *, force=False)`.

## The spec

The keys each stage reads are listed in `songmill.spec`. Production settings that are not about one song (pads, fades, the end card's length, memory cap, playlists every upload joins) are `Settings` fields, overridable from the spec's `songmill` section.

The heavy stages (`stem`, `timing`) run at low priority on every platform, under a memory cap (`memory_cap`), and at most `heavy_slots` (2) at once on the machine; a third waits.

Glosses come per sung line (`glosses`) or per sung unit (`unit_glosses`, joined over a line's units); they are resolved against the lines the singer actually sang, and a sung line with no gloss, or without a row that `video.rows` or `captions` asks for, is an error, not a silent hole in the captions. To leave a row out on purpose, write it as an empty string.

## Notes

The Demucs and MMS_FA weights used for the stem and the timing are licensed CC-BY-NC.
