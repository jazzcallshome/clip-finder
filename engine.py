"""
Clip Finder engine: scans a video, scores every moment for visual interest,
and cuts the best non-repetitive 4-6 second clips.

Pipeline
  1. Decode the whole video at a low analysis rate (4 frames/sec, 320px wide).
  2. Measure each sampled frame: colour, contrast, sharpness, detail,
     exposure, motion, camera shake, and detect hard cuts / fades.
  3. Score every possible 4-6 s window (ranked relative to the rest of the
     same video, so it works for dark moody footage and flat-colour
     animation alike).
  4. Greedily pick the best windows, skipping any that overlap in time or
     look too much like a clip already picked.
  5. Export each pick with ffmpeg as its own .mp4.
"""

import json
import math
import os
import re
import subprocess

import cv2
import numpy as np


def _find_ffmpeg():
    # the Mac app ships its own ffmpeg; the dev setup uses the one from imageio-ffmpeg
    if os.environ.get("CLIP_FINDER_FFMPEG"):
        return os.environ["CLIP_FINDER_FFMPEG"]
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        return "ffmpeg"


FFMPEG = _find_ffmpeg()

# on Windows, keep ffmpeg from flashing a console window for every step
_NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **_NO_WINDOW)
ANALYSIS_FPS = 4.0
ANALYSIS_W = 320

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".m2ts", ".mpg", ".mpeg", ".wmv", ".flv", ".3gp"}


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- #
# Probing / decoding
# --------------------------------------------------------------------------- #

def probe(path):
    """Return width, height (display orientation), fps, duration in seconds."""
    out = run([FFMPEG, "-hide_banner", "-i", path]).stderr
    m = re.search(r"Stream #.*?Video:.*?(\d{2,5})x(\d{2,5})", out)
    if not m:
        raise RuntimeError("Couldn't find a video stream in this file.")
    w, h = int(m.group(1)), int(m.group(2))
    rot = re.search(r"rotat(?:e|ion of)\s*:?\s*(-?\d+(?:\.\d+)?)", out)
    if rot and abs(round(float(rot.group(1)))) % 180 == 90:
        w, h = h, w
    fps_m = re.search(r"(\d+(?:\.\d+)?) fps", out)
    fps = float(fps_m.group(1)) if fps_m else 30.0
    d = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", out)
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else 0.0
    has_audio = "Audio:" in out
    return {"width": w, "height": h, "fps": fps, "duration": dur, "has_audio": has_audio}


def iter_frames(path, meta, cancel=None):
    """Yield (time_sec, bgr_small_frame) at ANALYSIS_FPS."""
    w = ANALYSIS_W
    h = int(round(meta["height"] * w / meta["width"] / 2.0)) * 2
    h = max(h, 2)
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin",
           "-i", path, "-an", "-sn",
           "-vf", f"fps={ANALYSIS_FPS},scale={w}:{h}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=10 ** 7, **_NO_WINDOW)
    size = w * h * 3
    i = 0
    try:
        while True:
            if cancel and cancel():
                raise Cancelled()
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield i / ANALYSIS_FPS, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            i += 1
    finally:
        proc.kill()
        proc.wait()


# --------------------------------------------------------------------------- #
# Per-frame measurements
# --------------------------------------------------------------------------- #

def frame_features(bgr):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    b, g, r = [c.astype(np.float32) for c in cv2.split(bgr)]

    # Hasler & Suesstrunk colourfulness
    rg = r - g
    yb = 0.5 * (r + g) - b
    colorful = math.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * math.sqrt(rg.mean() ** 2 + yb.mean() ** 2)

    brightness = float(gray.mean())
    contrast = float(gray.std())
    sharp = float(np.log1p(cv2.Laplacian(gray, cv2.CV_32F).var()))
    edges = cv2.Canny(gray, 60, 160)
    detail = float((edges > 0).mean())

    hist = cv2.calcHist([gray], [0], None, [64], [0, 256]).ravel()
    p = hist / max(hist.sum(), 1)
    entropy = float(-(p[p > 0] * np.log2(p[p > 0])).sum())

    clipped = float(((gray < 8) | (gray > 248)).mean())
    # exposure: 1 = usable, 0 = black / blown out / washed flat.
    # Dark frames with real contrast (night skies, moody animation) are fine.
    dark = max(0.0, (22 - brightness) / 18.0) * max(0.0, 1.0 - contrast / 35.0) if brightness < 22 else 0.0
    if brightness < 10:
        dark = max(dark, (10 - brightness) / 10.0)
    blown = max(0.0, (brightness - 232) / 20.0)
    exposure = max(0.0, (1.0 - min(1.0, dark + blown)) * (1.0 - min(1.0, max(0.0, clipped - 0.35) * 2.0)))

    # descriptor for "does this look like that?" comparisons
    chist = cv2.calcHist([hsv], [0, 1, 2], None, [12, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
    chist /= max(chist.sum(), 1)
    thumb = cv2.resize(gray, (16, 9), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    thumb = (thumb - thumb.mean()) / (thumb.std() + 1e-6)

    small = cv2.GaussianBlur(cv2.resize(gray, (160, int(160 * gray.shape[0] / gray.shape[1]))), (5, 5), 0)
    hue_hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256]).ravel()
    hue_hist /= max(hue_hist.sum(), 1)

    return {
        "colorful": colorful, "brightness": brightness, "contrast": contrast,
        "sharp": sharp, "detail": detail, "entropy": entropy, "exposure": exposure,
        "chist": chist, "thumb": thumb, "small": small, "cuthist": hue_hist,
    }


def rank01(x):
    """Percentile rank of each value within the array (0..1)."""
    x = np.asarray(x, dtype=np.float64)
    if len(x) < 2:
        return np.full(len(x), 0.5)
    order = x.argsort(kind="mergesort")
    r = np.empty(len(x))
    r[order] = np.arange(len(x))
    return r / (len(x) - 1)


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def analyze(path, progress=None, cancel=None):
    meta = probe(path)
    dur = meta["duration"] or 1.0
    feats = []
    prev_small = None
    prev_hist = None
    win = None
    for t, frame in iter_frames(path, meta, cancel):
        f = frame_features(frame)
        f["t"] = t
        if prev_small is not None and prev_small.shape == f["small"].shape:
            a = prev_small.astype(np.float32)
            b = f["small"].astype(np.float32)
            if win is None or win.shape[::-1] != a.shape[::-1]:
                win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
            (dx, dy), resp = cv2.phaseCorrelate(a, b, win)
            M = np.float32([[1, 0, dx], [0, 1, dy]])
            aligned = cv2.warpAffine(a, M, (a.shape[1], a.shape[0]), borderMode=cv2.BORDER_REPLICATE)
            m = 6
            f["subject_motion"] = float(np.abs(aligned[m:-m, m:-m] - b[m:-m, m:-m]).mean())
            f["raw_diff"] = float(np.abs(a - b).mean())
            f["shift"] = (float(dx), float(dy)) if resp > 0.05 else (0.0, 0.0)
            f["cut_dist"] = float(cv2.compareHist(prev_hist.astype(np.float32), f["cuthist"].astype(np.float32), cv2.HISTCMP_BHATTACHARYYA))
        else:
            f["subject_motion"] = 0.0
            f["raw_diff"] = 0.0
            f["shift"] = (0.0, 0.0)
            f["cut_dist"] = 0.0
        prev_small = f["small"]
        prev_hist = f["cuthist"]
        del f["small"]
        feats.append(f)
        if progress and len(feats) % 8 == 0:
            progress(min(0.99, t / dur), f"Scanning {fmt_time(t)} / {fmt_time(dur)}")
    if not feats:
        raise RuntimeError("Couldn't decode any frames from this video.")
    return meta, feats


def detect_cuts(feats):
    """Indices i where a new shot starts at frame i."""
    d = np.array([f["cut_dist"] for f in feats])
    raw = np.array([f["raw_diff"] for f in feats])
    cuts = []
    for i in range(1, len(feats)):
        # adaptive: a cut stands out against its neighbourhood
        lo, hi = max(1, i - 8), min(len(feats), i + 9)
        local = np.median(d[lo:hi])
        local_raw = np.median(raw[lo:hi])
        if d[i] > 0.35 and d[i] > local * 2.5 + 0.08 and raw[i] > 12:
            cuts.append(i)
        elif raw[i] > 20 and raw[i] > local_raw * 3 + 15 and d[i] > local * 1.5:
            cuts.append(i)  # same colours, different picture
        elif d[i] > 0.6 and raw[i] > 20:
            cuts.append(i)
    return sorted(set(cuts))


# --------------------------------------------------------------------------- #
# Window scoring + selection
# --------------------------------------------------------------------------- #

def build_scores(feats):
    n = len(feats)
    get = lambda k: np.array([f[k] for f in feats])
    exposure = get("exposure")
    q = (0.24 * rank01(get("colorful"))
         + 0.16 * rank01(get("contrast"))
         + 0.20 * rank01(get("sharp"))
         + 0.12 * rank01(get("detail"))
         + 0.10 * rank01(get("entropy")))
    q = q / 0.82                     # 0..1 relative quality
    q = q * (0.35 + 0.65 * exposure)  # dark / blown frames are heavily penalised
    # absolute "unusable" frames: near-black, flat (fade, blank slate)
    unusable = (get("brightness") < 8) | (get("contrast") < 4) | (exposure < 0.15)

    motion = rank01(get("subject_motion"))
    shifts = np.array([f["shift"] for f in feats])
    return {"q": q, "unusable": unusable, "motion": motion, "shifts": shifts, "n": n}


def window_desc(feats, a, b):
    idx = np.linspace(a, b - 1, num=min(5, b - a)).astype(int)
    hist = np.mean([feats[i]["chist"] for i in idx], axis=0)
    thumbs = [feats[i]["thumb"] for i in (idx[0], idx[len(idx) // 2], idx[-1])]
    return hist, thumbs


def similarity(d1, d2):
    h1, t1 = d1
    h2, t2 = d2
    color = float(np.minimum(h1, h2).sum())  # histogram intersection 0..1
    # best layout match among start/mid/end keyframes
    lay = max(float(np.dot(x, y) / len(x)) for x in t1 for y in t2)
    lay = (lay + 1) / 2  # -1..1 -> 0..1
    return 0.55 * color + 0.45 * lay


def find_clips(meta, feats, min_len=4.0, max_len=6.0, variety=0.5, max_clips=0,
               allow_cross_cuts=True, min_quality=0.25):
    """
    variety: 0 = allow fairly similar clips, 1 = only very different clips.
    Returns list of dicts (start, end, score) sorted by start time.
    """
    S = build_scores(feats)
    n = S["n"]
    fps = ANALYSIS_FPS
    cuts = detect_cuts(feats)
    is_cut = np.zeros(n + 2, bool)
    for c in cuts:
        is_cut[c] = True
    cut_cum = np.concatenate([[0], np.cumsum(is_cut)])
    cuts_in = lambda i, j: int(cut_cum[j + 1] - cut_cum[i])  # cuts at indices i..j
    q_cum = np.concatenate([[0], np.cumsum(S["q"])])
    m_cum = np.concatenate([[0], np.cumsum(S["motion"])])
    bad_cum = np.concatenate([[0], np.cumsum(S["unusable"])])

    sh = S["shifts"]
    jerk = np.zeros(n)
    if n > 2:
        acc = np.linalg.norm(sh[2:] - 2 * sh[1:-1] + sh[:-2], axis=1)
        jerk[1:-1] = acc
    jerk_cum = np.concatenate([[0], np.cumsum(jerk)])
    pan = np.linalg.norm(sh, axis=1)
    pan_cum = np.concatenate([[0], np.cumsum(pan)])

    # shots long enough to host a clip? if most aren't (fast-cut animation,
    # music video), allow windows that span a couple of cuts.
    bounds = [0] + cuts + [n]
    long_shots = sum(1 for a, b in zip(bounds, bounds[1:]) if (b - a) / fps >= min_len)
    max_cuts_in_clip = 0
    if allow_cross_cuts and long_shots < max(3, len(bounds) * 0.25):
        max_cuts_in_clip = 3

    lengths = sorted(set(int(round(L * fps)) for L in np.arange(min_len, max_len + 0.01, 0.5)))
    step = 2  # candidate start every 0.5 s
    edge = 2  # no cut allowed in the first / last 0.5 s of a clip
    cands = []
    for a in range(0, n, step):
        best = None
        for L in lengths:
            b = a + L
            if b > n:
                break
            if bad_cum[b] - bad_cum[a] > L * 0.1:
                continue
            # a cut at index i means the shot changed between samples i-1 and i,
            # so a cut at b would leak a flash of the next shot into the clip.
            ncut = cuts_in(a + 1, b)
            if ncut > max_cuts_in_clip:
                continue
            if ncut and (cuts_in(a + 1, a + edge) or cuts_in(b - edge + 1, b)):
                continue
            qual = (q_cum[b] - q_cum[a]) / L
            mot = (m_cum[b] - m_cum[a]) / L
            shake = (jerk_cum[b] - jerk_cum[a]) / L
            panning = (pan_cum[b] - pan_cum[a]) / L
            score = qual
            score += 0.12 * mot                              # something is happening
            score += 0.05 * min(1.0, panning / 3.0) if shake < 1.5 else 0  # smooth camera move
            score -= 0.08 * min(1.0, max(0.0, shake - 1.0) / 3.0) * 3     # handheld jitter
            score -= 0.07 * ncut
            score += 0.015 * (L / fps - min_len)                # mild preference for longer
            # quality consistency: penalise windows that end in a dud
            tail = (q_cum[b] - q_cum[b - edge * 2]) / (edge * 2)
            score -= 0.15 * max(0.0, qual - tail - 0.15)
            if best is None or score > best[0]:
                best = (score, a, b, ncut)
        if best:
            cands.append(best)

    if not cands:
        return [], cuts

    cands.sort(key=lambda c: -c[0])
    top = cands[0][0]
    # similarity threshold: higher variety -> stricter
    sim_thresh = 0.95 - 0.35 * variety
    gap = int(0.5 * fps)
    chosen = []
    occupied = np.zeros(n + gap * 2 + 1, bool)
    for score, a, b, ncut in cands:
        if score < min_quality * top:
            break
        if occupied[a:b + gap].any():
            continue
        d = window_desc(feats, a, b)
        if any(similarity(d, c["desc"]) > sim_thresh for c in chosen):
            continue
        chosen.append({"start": a / fps, "end": b / fps, "score": float(score), "desc": d, "cuts": int(ncut)})
        occupied[max(0, a - gap):b + gap] = True
        if max_clips and len(chosen) >= max_clips:
            break

    for c in chosen:
        del c["desc"]
        c["score"] = round(100 * c["score"] / top)
    chosen.sort(key=lambda c: c["start"])
    return chosen, cuts


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

def fmt_time(t):
    t = max(0, t)
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def stamp(t):
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m:02d}m{s:02d}s"


def export_clip(src, start, end, out_path, audio=False, quality="high"):
    crf = {"high": "17", "medium": "21", "small": "25"}[quality]
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-ss", f"{start:.3f}", "-i", src, "-t", f"{end - start:.3f}",
           "-map", "0:v:0", "-c:v", "libx264", "-preset", "medium", "-crf", crf,
           "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    if audio:
        cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-an"]
    cmd += ["-sn", "-dn", out_path]
    r = run(cmd)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[-400:] or "ffmpeg failed")


def export_thumb(clip_path, thumb_path):
    run([FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-ss", "1", "-i", clip_path, "-frames:v", "1",
                    "-vf", "scale=480:-2", "-q:v", "4", thumb_path])


def process_video(src, out_root=None, settings=None, progress=None, cancel=None, on_clip=None):
    s = {"min_len": 4.0, "max_len": 6.0, "variety": 0.5, "max_clips": 0,
         "audio": False, "quality": "high", "allow_cross_cuts": True}
    s.update(settings or {})
    base = os.path.splitext(os.path.basename(src))[0]
    out_dir = os.path.join(out_root or os.path.dirname(src), f"{base} clips")

    meta, feats = analyze(src, lambda p, msg: progress and progress(p * 0.6, msg), cancel)
    if progress:
        progress(0.6, "Choosing the best shots")
    clips, cuts = find_clips(meta, feats, s["min_len"], s["max_len"], s["variety"],
                             int(s["max_clips"] or 0), s["allow_cross_cuts"])
    os.makedirs(out_dir, exist_ok=True)
    thumbs = os.path.join(out_dir, ".thumbs")
    os.makedirs(thumbs, exist_ok=True)
    results = []
    for i, c in enumerate(clips, 1):
        if cancel and cancel():
            raise Cancelled()
        name = f"{base} - clip {i:02d} at {stamp(c['start'])}.mp4"
        out = os.path.join(out_dir, name)
        if progress:
            progress(0.6 + 0.4 * (i - 1) / max(1, len(clips)), f"Saving clip {i} of {len(clips)}")
        export_clip(src, c["start"], c["end"], out, audio=s["audio"] and meta["has_audio"], quality=s["quality"])
        th = os.path.join(thumbs, os.path.splitext(name)[0] + ".jpg")
        export_thumb(out, th)
        c.update({"path": out, "thumb": th, "name": name, "duration": round(c["end"] - c["start"], 2)})
        results.append(c)
        if on_clip:
            on_clip(c)
    with open(os.path.join(out_dir, ".clipfinder.json"), "w") as fh:
        json.dump({"source": src, "settings": s, "shots_detected": len(cuts) + 1, "clips": results}, fh, indent=1)
    if progress:
        progress(1.0, f"Done: {len(results)} clips")
    return out_dir, results
