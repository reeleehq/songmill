"""The production stages: each reads the song folder's spec and writes into the folder.

Every stage is ``stage(song: Song, *, force: bool = False)`` and is resumable: a stage whose
output exists is skipped unless ``force``, or unless the output was made from another take or
from outputs that have been made again since (:mod:`songmill.made`). Stages that spend money
(``song``) persist the external id BEFORE they wait, so a crash never pays twice. The heavy
ones (``stem``, ``timing``) run in a child process through :mod:`songmill.heavy` (slots,
memory cap, low priority).

Components, never re-implemented here: arioso (Suno, timestamped lyrics), muvid (vocal stem,
per-glyph timing and its reconcile, the lyric render, caption tracks), mixing (crop, fade,
concat, offset check), tituli (title page, end card, overlay, still) and yb (YouTube).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from songmill.glosses import caption_sources, gloss_rows, line_glosses, synced_glosses
from songmill.heavy import DFLT_SLOTS, run_heavy
from songmill.made import is_made, making, note_of, noted_take, require_current
from songmill.spec import Song

Stage = Callable[..., None]


def _say(*a):
    print(*a, flush=True)


def _run(cmd, *, cwd, log=None, capped: str | None = None, slots: int = DFLT_SLOTS, env=None) -> None:
    """Run a command; ``capped`` (a memory cap, ``""`` for the default) makes it a heavy job."""
    cmd = [str(c) for c in cmd]
    out = open(log, "w") if log else None
    how = dict(cwd=cwd, stdout=out or None, stderr=subprocess.STDOUT if out else None)
    try:
        if capped is None:
            code = subprocess.run(cmd, env=env, **how).returncode
        else:
            code = run_heavy(cmd, memory=capped, slots=slots, **how)
    finally:
        if out:
            out.close()
    if code:
        raise RuntimeError(f"failed ({code}): {' '.join(cmd)}" + (f"  (see {log})" if log else ""))


def _json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _write_json(p: Path, data) -> None:
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _timed_lines(song: Song) -> list[str]:
    t = _json(song.path("timing_final.json"))
    return [l["text"] for sec in t["sections"] for l in sec["lines"]]


# -- check ----------------------------------------------------------------------------


def check(song: Song, *, force: bool = False) -> None:
    """The lyric uses only the spec's ``glyphs`` (a syllabary song's target set), when it names one."""
    glyphs = song.spec.get("glyphs")
    if not glyphs:
        return _say("check: no glyph set in the spec; the consumer checks its own lyric")
    allowed = set(glyphs) | {" "}
    bad = [l for l in song.lyric_lines() if not set(l) <= allowed]
    if bad:
        raise ValueError(f"glyphs outside the set: {bad}")
    used = {g for l in song.lyric_lines() for g in l} - {" "}
    _say("check ok; unused glyphs:", sorted(set(glyphs) - used) or "none")


# -- song (spends money) ------------------------------------------------------------------


def song(song: Song, *, force: bool = False) -> None:
    """arioso -> Suno: ONE generate call per song (two takes), the task id persisted first."""
    if song.path("song_meta.json").exists() and not force:
        return _say("song: exists")
    import arioso
    from arioso.tools import ensure_adapter, poll_status

    s, st = song.spec, song.settings
    suno = dict(s.get("suno") or {})
    task_file = song.path("suno_task.json")
    if task_file.exists():  # resume: never generate twice for one song
        task_id = _json(task_file)["task_id"]
    else:
        lyr = "\n".join(l for l in song.path("lyrics.md").read_text(encoding="utf-8").splitlines() if not l.startswith("# ")).strip()
        kw = {k: suno[k] for k in ("vocal_gender", "style_weight", "weirdness") if suno.get(k) is not None}
        pending = arioso.generate_many(s["style"], platform="sunoapi", lyrics=lyr, title=s["suno_title"],
                                       genre=s["style"], model=suno.get("model") or st.suno_model, **kw)
        task_id = pending[0].id
        _write_json(task_file, {"task_id": task_id, "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _say("song: task", task_id)
    done = poll_status(task_id, adapter="sunoapi", poll_interval=15, timeout=suno.get("poll_timeout_s") or st.poll_timeout_s)
    ad, meta = ensure_adapter("sunoapi"), []
    for i, x in enumerate(done, 1):
        x = arioso.fetch_audio(x)
        p = song.path(f"song_v{i}.mp3")
        p.write_bytes(x.audio_bytes)
        _write_json(song.path(f"suno_words_v{i}.json"), ad.get_timestamped_lyrics(x))
        md = getattr(x, "metadata", None) or {}
        meta.append({"file": p.name, "id": x.id, "task_id": task_id, "duration": md.get("duration"),
                     "tags": md.get("tags"), "model": md.get("model_name") or md.get("modelName")})
    _write_json(song.path("song_meta.json"), meta)
    _say("song:", json.dumps(meta, ensure_ascii=False))


def takes(song: Song, *, force: bool = False) -> None:
    """Each take: sung lines vs the lyric, the vocal span, long gaps; written to takes.json."""
    lyric = song.lyric_lines()
    report = {}
    for m in _json(song.path("song_meta.json")):
        v = m["file"][len("song_v"):-4]
        ts = _json(song.path(f"suno_words_v{v}.json"))
        ws = ts.get("aligned_words") or []
        lines, cur = [], []
        for w in ws:
            cur.append(w)
            if w.get("line_end"):
                lines.append(cur)
                cur = []
        if cur:
            lines.append(cur)
        texts = [" ".join((w.get("text") or w.get("word") or "").strip() for w in l) for l in lines]
        key = lambda t: "".join(t.split())
        extra = [t for t in texts if key(t) not in {key(x) for x in lyric}]
        gaps = [(round(a[-1]["end"], 1), round(b[0]["start"], 1)) for a, b in zip(lines, lines[1:]) if b[0]["start"] - a[-1]["end"] > 6]
        report[v] = {"duration": m.get("duration"), "sung_lines": len(lines), "lyric_lines": len(lyric),
                     "vocals": [round(ws[0]["start"], 1), round(ws[-1]["end"], 1)] if ws else None,
                     "gaps_over_6s": gaps, "lines_not_in_lyric": extra, "hoot_cer": ts.get("hoot_cer"),
                     "lines": [[round(l[0]["start"], 1), t] for t, l in zip(texts, lines)]}
        _say(f"take {v}: {m.get('duration')} s, {len(lines)} sung lines vs {len(lyric)} in the lyric; "
             f"cer {ts.get('hoot_cer')}; gaps>6s {gaps}; not in lyric {extra}")
    _write_json(song.path("takes.json"), report)


# -- stem, timing (heavy) -----------------------------------------------------------------


def stem(song: Song, *, force: bool = False) -> None:
    """Demucs vocal stem of the chosen take -> stems/vocals.wav."""
    out = song.path("stems", "vocals.wav")
    if is_made(song, "stem", force=force):
        return
    v, st = song.take, song.settings
    code = ("import shutil;from muvid.lyricvid.glyph_align import vocal_stem;"
            f"p=vocal_stem('song_v{v}.mp3', out_dir='stems', allow_download={st.allow_download!r});"
            "import os;os.path.samefile(p, 'stems/vocals.wav') or shutil.copyfile(p, 'stems/vocals.wav');print(p)")
    with making(song, "stem"):
        _run([sys.executable, "-c", code], cwd=song.dir, log=song.path("demucs.log"), capped=st.memory_cap,
             slots=st.heavy_slots)
    _say("stem:", out)


def timing(song: Song, *, force: bool = False) -> None:
    """Suno's word times -> muvid per-glyph timing, reconciled against the stem -> timing_final.json."""
    out = song.path("timing_final.json")
    if is_made(song, "timing", force=force):
        return
    from muvid.lyricvid.timed_text import from_word_records

    v, st = song.take, song.settings
    vendor = _json(song.path(f"suno_words_v{v}.json"))
    dur = _json(song.path("song_meta.json"))[int(v) - 1]["duration"]
    coarse = from_word_records(vendor["aligned_words"], duration=dur, source="suno-timestamped-lyrics")
    with making(song, "timing"):
        _write_json(song.path("timing_words.json"), coarse.to_dict())
        cmd = [sys.executable, "-m", "muvid.lyricvid", "glyphs", f"song_v{v}.mp3", "timing_words.json", "timing_final.json",
               "--vocals", "stems/vocals.wav", "--romanize", song.script]
        if st.allow_download:
            cmd.append("--allow-download")
        if st.repair_spills:
            cmd.append("--repair-spills")
        if song.spec.get("timing_overrides") is not None:
            cmd += ["--timing-overrides", "spec.json"]
        _run(cmd, cwd=song.dir, log=song.path("timing_report.json"), capped=st.memory_cap, slots=st.heavy_slots)
    t = _json(out)
    gl = [g for sec in t["sections"] for l in sec["lines"] for w in l["words"] for g in w["glyphs"]]
    _say(f"timing: {sum(g.get('measured', False) for g in gl)}/{len(gl)} glyphs measured; report timing_report.json")


# -- cut, render ---------------------------------------------------------------------------


def cut(song: Song, *, force: bool = False) -> None:
    """Trim the mix and the stem a little after the last vocal, with a fade -> song_cut.mp3."""
    if is_made(song, "cut", force=force):
        return
    import librosa
    import numpy as np
    from mixing.audio.audio_ops import crop_audio, fade_out

    st, v = song.settings, song.take
    y, sr = librosa.load(str(song.path("stems", "vocals.wav")), sr=16000)
    rms = librosa.feature.rms(y=y, hop_length=1600)[0]
    voiced = np.where(rms > 0.1 * rms.max())[0]
    t_end = float(voiced[-1] * 0.1 + 0.2) if voiced.size else len(y) / sr
    tt = _json(song.path("timing_final.json"))
    last = max(g["start"] for sec in tt["sections"] for l in sec["lines"] for w in l["words"] for g in w["glyphs"])
    end = round(max(t_end, last + 0.8) + st.tail_s, 1)
    end = min(end, _json(song.path("song_meta.json"))[int(v) - 1]["duration"])
    with making(song, "cut"):
        raw = crop_audio(str(song.path(f"song_v{v}.mp3")), 0, end, output=str(song.path("song_cut_raw.mp3")))
        fade_out(str(raw), st.fade_s, output=str(song.path("song_cut.mp3")))
        crop_audio(str(song.path("stems", "vocals.wav")), 0, end, output=str(song.path("vocals_cut.wav")))
        Path(raw).unlink()
        tt["duration"] = end
        _write_json(song.path("timing_final.json"), tt)
    _say(f"cut: vocals end {t_end:.1f} s, last glyph {last:.1f} s -> cut at {end} s ({st.fade_s} s fade)")


def treatment(song: Song) -> dict:
    """The muvid treatment for this song: glyph_pages, the spec's palette, emphasis and glosses."""
    s, v = song.spec, dict(song.spec.get("video") or {})
    params = {"lines_on_screen": v.get("lines_on_screen", 2), "size": v.get("size", 0.13 if v.get("lines_on_screen", 2) > 1 else 0.15),
              "emphasis": s.get("emphasis", ""), "fold_marks": song.script == "kana", "preroll_s": 0.8,
              "word_gap": v.get("word_gap", 0.9), "min_preview_s": 0.12}
    rows = v.get("rows")
    if rows:
        # rows lit with the characters as they are sung; video.gloss_sync: false keeps them still
        sync = v.get("gloss_sync", True)
        params["glosses"] = (synced_glosses if sync else line_glosses)(_timed_lines(song), s, rows=rows)
        params["gloss_rows"] = list(rows)
        params["gloss_sync"] = bool(sync)
    return {
        "spec_version": "1.0",
        "title": s.get("suno_title", s.get("id", "")),
        "direction": {"mood": "playful, calm, legible",
                      "rationale": "Learning a script by singing: every character grey until it is sung.",
                      "palette": song.palette, "typography": {"family": song.font, "weight": "bold", "case": "as_written"},
                      "motion_vocabulary": ["fade"]},
        "scenes": [{"applies_to": ["*"], "archetype": "glyph_pages", "motion": "fade", "persistence": "hold",
                    "timing": {"quantize_to": "word", "lead_s": 0.0, "attack_s": 0.04}, "params": params}],
    }


#: Where an ffmpeg with libass (the ``subtitles`` filter) is often found when the default one lacks it.
LIBASS_FFMPEG_DIRS = ("/opt/homebrew/opt/ffmpeg-full/bin", "/opt/homebrew/opt/ffmpeg@6/bin", "/opt/homebrew/opt/ffmpeg@7/bin",
                      "/usr/local/opt/ffmpeg@6/bin", "/usr/bin")


def _has_libass(ffmpeg: str) -> bool:
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return any(l.split()[1:2] == ["subtitles"] for l in r.stdout.splitlines() if len(l.split()) > 1)


def libass_ffmpeg_dir(preferred: str = "") -> str:
    """A directory to put first on PATH so ``ffmpeg`` has libass: ``preferred``, else '' when the
    default one has it, else the first of :data:`LIBASS_FFMPEG_DIRS` that does. Raises if none."""
    import shutil

    if preferred:
        return preferred
    default = shutil.which("ffmpeg")
    if default and _has_libass(default):
        return ""
    for d in LIBASS_FFMPEG_DIRS:
        f = Path(d) / "ffmpeg"
        if f.exists() and _has_libass(str(f)):
            return d
    raise RuntimeError("no ffmpeg with libass (the subtitles filter) found; install one (e.g. brew install ffmpeg-full) "
                       "or set songmill.ffmpeg_dir in the spec")


def render(song: Song, *, force: bool = False) -> None:
    """muvid glyph_pages render of the cut song -> render/lyrics.mp4."""
    out = song.path("render", "lyrics.mp4")
    if is_made(song, "render", force=force):
        return
    mosaic = song.path("render", MOSAIC)
    with making(song, "render") as note:
        if mosaic.exists() and not note.get("filling_in"):
            note["earlier_mosaic"] = _digest(mosaic)
        song.path("render").mkdir(exist_ok=True)
        _write_json(song.path("treatment.json"), treatment(song))
        env = dict(os.environ)
        ff = libass_ffmpeg_dir(song.settings.ffmpeg_dir)
        if ff:
            env["PATH"] = ff + os.pathsep + env.get("PATH", "")
        _run([sys.executable, "-m", "muvid.lyricvid", "render", "song_cut.mp3", out, "--timed-text", "timing_final.json",
              "--treatment", "treatment.json"], cwd=song.dir, log=song.path("render", "render_result.json"), env=env)
    res = _json(song.path("render", "render_result.json"))
    _say("render:", {k: res["meta"].get(k) for k in ("font", "n_cues", "verify_failures", "timing_measured")})


# -- cards, assemble -----------------------------------------------------------------------


def _rgb(h: str) -> tuple:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a: str, b: str, t: float) -> tuple:
    a, b = _rgb(a), _rgb(b)
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def cards(song: Song, *, force: bool = False) -> None:
    """The title page (heading, glyph/gloss pairs, words, footnote) and the end card -> final/."""
    import dataclasses as dc

    from tituli import Frame, TextStyle, block, glossed, render as trender, stack
    from tituli.arrange import GLOSS, GLOSS_GLYPH

    if song.path("final", "title.png").exists() and not force:
        return _say("cards: exist")
    W, H = 1920, 1080
    pal = song.palette
    FG, ACC = _rgb(pal["fg"]), _rgb(pal["accent"])
    DIM, SOFT = _mix(pal["fg"], pal["bg"], 0.42), _mix(pal["fg"], pal["bg"], 0.15)
    fam = (song.font, "Noto Sans CJK SC", "Noto Sans CJK JP", "PingFang SC", "Hiragino Sans")
    f = Frame.blank((W, H), color=pal["bg"])
    T = lambda size, color=FG, weight=400: TextStyle(family=fam, size=size, weight=weight, color=color, align="center")
    c = song.spec["card"]
    rows = c.get("rows") or ([{"pairs": c["pairs"]}] if c.get("pairs") else [])

    def compose(scale: float, max_cols: int):
        """The title page at ``scale`` of the spec's sizes, with at most ``max_cols`` pair columns."""
        G = dc.replace(GLOSS_GLYPH, family=fam, color=ACC, weight=700, size=c.get("glyph_size", 0.12) * scale)
        R = dc.replace(GLOSS, family=fam, color=FG, size=c.get("gloss_size", 0.04) * scale)
        items = [(block(c["heading"], T(0.05, weight=700), f, max_width=0.9 * W), 0)]
        for row in rows:
            if row.get("caption"):
                items.append((block(row["caption"], T(0.03, DIM), f, max_width=0.86 * W), 0.03))
            cols = row.get("columns") or c.get("columns") or 6
            cols = min(cols, max_cols) if len(row["pairs"]) > min(cols, max_cols) else None
            items.append((glossed([tuple(p) for p in row["pairs"]], frame=f, glyph=G, gloss=R, anchor=None, columns=cols),
                          0.01 if row.get("caption") else 0.035))
        if c.get("known"):
            items.append((block(c["known"], T(0.028 * scale, DIM), f, max_width=0.86 * W), 0.03))
        if c.get("words"):
            items.append((block(c["words"], T(c.get("words_size", 0.026) * scale, SOFT), f, max_width=0.86 * W, break_at=" · "), 0.035 * scale))
        if c.get("footnote"):
            items.append((block(c["footnote"], T(0.024 * scale, DIM), f, max_width=0.82 * W), 0.025 * scale))
        return stack([x for x, _ in items], frame=f, gap=[g for _, g in items[1:]])

    # long items (phrases, not words) do not fit the spec's sizes: fewer columns, then smaller, until it fits
    tries = [(sc, mc) for sc in (1.0, 0.85, 0.72, 0.6, 0.5) for mc in (6, 4, 3, 2)]
    page, last = None, None
    for sc, mc in tries:
        try:
            page = compose(sc, mc)
            break
        except ValueError as e:  # tituli refuses a page that runs off the title-safe area
            last = e
    if page is None:
        raise ValueError(f"the title page does not fit even at half size: {last}")
    if (sc, mc) != tries[0]:
        _say(f"cards: title page fitted at {sc:.0%} size, at most {mc} columns")
    song.path("final").mkdir(exist_ok=True)
    img = trender(page, f).convert("RGB")
    img.save(song.path("final", "title.png"))
    img.resize((1280, 720)).save(song.path("final", "thumb.jpg"), quality=90)
    end = song.spec.get("endcard") or {}
    lines = end.get("lines") or []
    if lines:
        sizes = end.get("sizes") or [0.09, 0.045, 0.06][: len(lines)] + [0.045] * max(0, len(lines) - 3)
        accent = set(end.get("accent", [len(lines) - 1]))
        blocks = [block(t, T(sz, ACC if i in accent else FG, 700 if i in accent or i == 0 else 400), f, max_width=0.9 * W)
                  for i, (t, sz) in enumerate(zip(lines, sizes))]
        trender(stack(blocks, frame=f, gap=[0.06] * (len(blocks) - 1)), f).convert("RGB").save(song.path("final", "endcard.png"))
    _say("cards: title" + (" + end card" if lines else ""))


def _head_pad(song: Song) -> float:
    """So the title is gone ``title_clear_s`` before the first glyph lights."""
    st = song.settings
    t = _json(song.path("timing_final.json"))
    first = min(g["start"] for sec in t["sections"] for l in sec["lines"] for w in l["words"] for g in w["glyphs"])
    return round(max(st.pad_s, st.title_s + st.title_clear_s - first), 2)


#: A consumer's own version of the render, used in its place when it is there.
MOSAIC = "lyrics_mosaic.mp4"


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _rendered(song: Song) -> Path:
    """The render to put the title on."""
    mosaic = song.path("render", MOSAIC)
    if not mosaic.exists():
        return song.path("render", "lyrics.mp4")
    if note_of(song, "render").get("earlier_mosaic") == _digest(mosaic):
        raise ValueError(f"{mosaic} was made from an earlier render: make it again, or move it away")
    return mosaic


def assemble(song: Song, *, force: bool = False) -> None:
    """Title over a padded intro, then the end card -> final/<video_file>; caption tracks -> final/song.<lang>.srt."""
    from mixing.video.video_concat import concatenate_videos
    from tituli import TimedOverlay
    from tituli.video import overlay, still

    st, s = song.settings, song.spec
    out = song.path("final", s["video_file"])
    pad = _head_pad(song)
    if not is_made(song, "assemble", force=force):
        src = _rendered(song)
        with making(song, "assemble"):
            overlay(str(src), [TimedOverlay(None, 0, st.title_s, image=str(song.path("final", "title.png")), fade_in=0, fade_out=0.25)],
                    str(song.path("render", "with_title.mp4")), pad_start=pad)
            parts = [str(song.path("render", "with_title.mp4"))]
            if song.path("final", "endcard.png").exists():
                still(str(song.path("final", "endcard.png")), str(song.path("render", "endcard.mp4")), duration=st.endcard_s, fade_out=0)
                parts.append(str(song.path("render", "endcard.mp4")))
            concatenate_videos(parts, normalize_dimensions=False, output=str(out))
    caps = s.get("captions") or {}
    if caps:
        lines = _timed_lines(song)
        needs_glosses = any(isinstance(v, str) and v not in ("hepburn", "original") for v in caps.values())
        asked = sorted({v for v in caps.values() if isinstance(v, str)} & gloss_rows(s))
        sources = caption_sources(caps, line_glosses(lines, s, rows=asked)) if needs_glosses else dict(caps)
        files = {}
        for lang, src in sources.items():
            if isinstance(src, dict):
                p = song.path(f"captions_{lang}.json")
                _write_json(p, src)
                files[lang] = p.name
            else:
                files[lang] = src
        _run([sys.executable, "-m", "muvid.lyricvid", "captions", "timing_final.json", "final", json.dumps(files),
              "--offset-s", str(pad), "--stem", "song"], cwd=song.dir, log=song.path("captions.log"))
    from mixing.audio.audio_ops import find_audio_offset

    _say("assemble:", out, "audio offset vs the cut mix:", round(find_audio_offset(str(song.path("song_cut.mp3")), str(out)), 3))


# -- publish -------------------------------------------------------------------------------


def publish(song: Song, *, force: bool = False) -> None:
    """Upload, then each follow-up as its own recorded step (captions, thumbnail, playlists), so a
    failure after the upload (YouTube's daily quota) never loses the video id; a re-run finishes."""
    from yb.youtube import CaptionTrack, VideoMetadata, add_video_to_playlist, publish_video, set_thumbnail, upsert_caption

    s, st = song.spec, song.settings
    yt = dict(s.get("youtube") or {})
    privacy = yt.get("privacy_status", "unlisted")
    res_file = song.path("final", f"publish_result_{privacy}.json")
    require_current(song, "assemble")
    res = _json(res_file) if res_file.exists() and not force else {}
    online, here = res.get("take"), noted_take(song, "assemble")
    if res.get("video_id") and online != here:
        url = res.get("url") or res["video_id"]
        if online and here:
            raise ValueError(f"{url} was made from take {online} and the video here from take {here}; "
                             "`publish --force` uploads it as a new video")
        _say(f"publish: {url} stays as it is: whether it and the video here are from the same take was not noted")
    save = lambda: _write_json(res_file, res)
    if not res.get("video_id"):
        desc = s["yt_description"]
        if len(desc) >= 5000:
            raise ValueError(f"description too long ({len(desc)})")
        meta = VideoMetadata(title=s["yt_title"], description=desc, tags=list(yt.get("tags", [])),
                             category_id=str(yt.get("category_id", "27")), default_language=yt.get("default_language", "en"),
                             default_audio_language=yt.get("default_audio_language"),
                             contains_synthetic_media=bool(yt.get("contains_synthetic_media", False)))
        res = publish_video(str(song.path("final", s["video_file"])), meta, privacy_status=privacy, playlist=None,
                            captions=None, thumbnail=None, progress=False)
        res["take"] = noted_take(song, "assemble")
        save()
    vid = res["video_id"]
    names = yt.get("caption_names") or {}
    for p in sorted(song.path("final").glob("song.*.srt")):
        lang = p.name[len("song."):-len(".srt")]
        if lang not in res.get("captions", []):
            upsert_caption(vid, CaptionTrack(str(p), lang, name=names.get(lang, lang)))
            res["captions"] = [*res.get("captions", []), lang]
            save()
    if not res.get("thumbnail") and song.path("final", "thumb.jpg").exists():
        set_thumbnail(vid, str(song.path("final", "thumb.jpg")))
        res["thumbnail"] = True
        save()
    want = [*st.playlists, *([yt["playlist"]] if yt.get("playlist") else [])]
    done = {p["playlist_title"] for p in res.get("playlists", []) if p.get("added") is not None and "error" not in p}
    for name in want:
        if name in done:
            continue
        for attempt in range(8):  # a fresh upload is invisible to playlistItems for a while
            try:
                res["playlists"] = [*[p for p in res.get("playlists", []) if p.get("playlist_title") != name],
                                    add_video_to_playlist(vid, name)]
                save()
                break
            except Exception as e:  # noqa: BLE001
                if "quota" in str(e).lower() or attempt == 7:
                    raise
                time.sleep(20)
    _say("publish:", res.get("url"), res.get("privacy_status"), res.get("captions"), res.get("thumbnail"),
         [p.get("playlist_title") for p in res.get("playlists", [])])


#: The stages in production order. ``song`` spends money; ``publish`` publishes.
STAGES: dict[str, Stage] = dict(check=check, song=song, takes=takes, stem=stem, timing=timing, cut=cut,
                                render=render, cards=cards, assemble=assemble, publish=publish)
