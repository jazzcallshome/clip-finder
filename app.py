"""
Jazz's Clip Finder: the engine's local server and the Windows / Linux app.
Everything runs on this computer (127.0.0.1); nothing is uploaded anywhere.

How it runs
  Mac app       the app starts this with CLIP_FINDER_PORT / CLIP_FINDER_DATA set and shows the page in
                its own window (mac/ClipFinder.swift); file choosers, Show and Trash are the Mac's own.
  Windows       its own window (pywebview, using the Edge WebView2 that Windows ships with).
  Linux, or     opens in your web browser. The page has a Quit button.
  python app.py
  Self-test     CLIP_FINDER_SELFTEST=<folder> makes a test video, finds clips in it, writes result.json
                there and exits (used by the GitHub builds to check every installer works).
"""

import json
import mimetypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote
from urllib.request import urlopen

import engine

APP_NAME = "Jazz's Clip Finder"
FROZEN = getattr(sys, "frozen", False)  # packaged with PyInstaller (Windows / Linux)
HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
IN_MAC_APP = bool(os.environ.get("CLIP_FINDER_PORT"))
IS_MAC, IS_WIN = sys.platform == "darwin", os.name == "nt"


def data_dir():
    if os.environ.get("CLIP_FINDER_DATA"):
        return os.environ["CLIP_FINDER_DATA"]
    if IS_MAC:
        return os.path.join(os.path.expanduser("~/Library/Application Support"), APP_NAME)
    if IS_WIN:
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "jazzs-clip-finder")


DATA = data_dir()
SETTINGS_FILE = os.path.join(DATA, "settings.json")
DEFAULTS = {"min_len": 4.0, "max_len": 6.0, "variety": 0.55, "max_clips": 0, "quality": "high",
            "audio": False, "allow_cross_cuts": True, "out_root": None}

state_lock = threading.Lock()
jobs = []              # list of dicts, in queue order
allowed_files = set()  # only files we produced may be served
work_event = threading.Event()
mode = {"window": False, "can_quit": False}  # how this copy is being shown
server = None


# --- settings ------------------------------------------------------------------------------------

def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    os.makedirs(DATA, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, SETTINGS_FILE)


settings = load_settings()


def clean_settings(raw):
    s = dict(settings)
    for k, v in (raw or {}).items():
        if k not in DEFAULTS:
            continue
        try:
            if k in ("min_len", "max_len"):
                v = min(30.0, max(1.0, float(v)))
            elif k == "variety":
                v = min(1.0, max(0.0, float(v)))
            elif k == "max_clips":
                v = max(0, int(v or 0))
        except (TypeError, ValueError):
            continue
        if k == "quality":
            v = v if v in ("high", "medium", "small") else "high"
        elif k in ("audio", "allow_cross_cuts"):
            v = bool(v)
        elif k == "out_root":
            v = v if (v and os.path.isdir(v)) else None
        s[k] = v
    if s["max_len"] < s["min_len"]:
        s["min_len"], s["max_len"] = s["max_len"], s["min_len"]
    return s


# --- the queue -----------------------------------------------------------------------------------

def is_video(p):
    return os.path.isfile(p) and os.path.splitext(p)[1].lower() in engine.VIDEO_EXTS and not os.path.basename(p).startswith(".")


def new_job(path):
    return {"id": uuid.uuid4().hex[:8], "path": path, "name": os.path.basename(path),
            "status": "queued", "progress": 0.0, "message": "Waiting its turn", "clips": [],
            "out_dir": None, "error": None, "settings": dict(settings), "cancel": False}


def queue(paths):
    added = 0
    with state_lock:
        busy = {j["path"] for j in jobs if j["status"] in ("queued", "running")}
        for p in paths:
            if is_video(p) and p not in busy:
                jobs.append(new_job(p))
                busy.add(p)
                added += 1
    if added:
        work_event.set()
    return added


def videos_in(folder):
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.endswith(" clips") and not d.startswith("."))
        for f in sorted(files):
            p = os.path.join(root, f)
            if is_video(p):
                found.append(p)
    return found


def expand(paths):
    out = []
    for p in paths:
        out += videos_in(p) if os.path.isdir(p) else [p]
    return out


def public(job):
    return {k: v for k, v in job.items() if k not in ("settings", "cancel")}


def busy():
    return any(j["status"] in ("queued", "running") for j in jobs)


def keep_awake(on):
    # the Mac app does this itself; on Windows ask the system not to sleep mid-video
    if IS_WIN:
        try:
            import ctypes
            ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
        except Exception:
            pass


def worker():
    while True:
        work_event.wait()
        with state_lock:
            job = next((j for j in jobs if j["status"] == "queued"), None)
            if not job:
                work_event.clear()
                continue
            job["status"] = "running"
            job["message"] = "Starting"
        keep_awake(True)

        def progress(p, msg):
            job["progress"] = p
            job["message"] = msg

        def on_clip(c):
            allowed_files.update([c["path"], c["thumb"]])
            with state_lock:
                job["clips"].append({k: c[k] for k in ("name", "path", "thumb", "start", "end", "score", "duration")})

        try:
            s = job["settings"]
            out_dir, _ = engine.process_video(job["path"], s.get("out_root"), s, progress,
                                              lambda: job["cancel"], on_clip)
            job["out_dir"] = out_dir
            job["status"] = "done"
            n = len(job["clips"])
            job["message"] = f"{n} clip{'' if n == 1 else 's'} saved" if n else "No usable clips found"
        except engine.Cancelled:
            job["status"] = "cancelled"
            job["message"] = "Stopped"
        except Exception as e:
            traceback.print_exc()
            job["status"] = "error"
            job["error"] = str(e)
            job["message"] = "Couldn't finish this one"
        finally:
            with state_lock:
                if not busy():
                    keep_awake(False)
        sys.stdout and sys.stdout.flush()


# --- this computer's file choosers, Show and Trash (the Mac app uses its own) ------------------

VIDEO_PATTERNS = " ".join("*" + e for e in sorted(engine.VIDEO_EXTS))


def run_quiet(cmd):
    kw = {"creationflags": 0x08000000} if IS_WIN else {}
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
        return r.stdout.strip() if r.returncode == 0 else None
    except OSError:
        return None


def osascript(script):
    return run_quiet(["osascript", "-e", script])


def tk_pick(kind, prompt):
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if kind == "videos":
            r = filedialog.askopenfilenames(parent=root, title=prompt,
                                            filetypes=[("Videos", VIDEO_PATTERNS), ("All files", "*")])
            r = list(r)
        else:
            d = filedialog.askdirectory(parent=root, title=prompt, mustexist=True)
            r = [d] if d else []
        root.destroy()
        return r
    except Exception:
        traceback.print_exc()
        return []


def pick(kind):
    """Show this computer's file chooser; returns a list of paths (empty if cancelled)."""
    prompt = {"videos": "Choose videos to find clips in",
              "folder": "Choose a folder: every video inside it is scanned",
              "output": "Where should the clips be saved?"}.get(kind, "Choose")
    if IS_MAC:
        if kind == "videos":
            out = osascript(f'''
set fs to choose file with prompt "{prompt}" with multiple selections allowed
set out to ""
repeat with f in fs
  set out to out & POSIX path of f & linefeed
end repeat
return out''')
        else:
            out = osascript(f'return POSIX path of (choose folder with prompt "{prompt}")')
        return [p for p in (out or "").splitlines() if p]
    if not IS_WIN:
        # Linux: the desktop's own chooser when there is one
        if shutil.which("zenity"):
            cmd = ["zenity", "--file-selection", f"--title={prompt}"]
            cmd += ["--multiple", "--separator=\n", f"--file-filter=Videos | {VIDEO_PATTERNS}", "--file-filter=All files | *"] \
                if kind == "videos" else ["--directory"]
            out = run_quiet(cmd)
            return [p for p in (out or "").splitlines() if p]
        if shutil.which("kdialog"):
            home = os.path.expanduser("~")
            cmd = ["kdialog", "--title", prompt]
            cmd += ["--getopenfilename", home, f"{VIDEO_PATTERNS}|Videos", "--multiple", "--separate-output"] \
                if kind == "videos" else ["--getexistingdirectory", home]
            out = run_quiet(cmd)
            return [p for p in (out or "").splitlines() if p]
    return tk_pick(kind, prompt)


def reveal(p):
    if IS_MAC:
        subprocess.run(["open", "-R", p] if os.path.isfile(p) else ["open", p])
    elif IS_WIN:
        if os.path.isfile(p):
            subprocess.run(["explorer", "/select,", os.path.normpath(p)])
        else:
            os.startfile(os.path.normpath(p))
    else:
        subprocess.Popen(["xdg-open", p if os.path.isdir(p) else os.path.dirname(p)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def to_trash(p):
    try:
        from send2trash import send2trash
        send2trash(p)
        return True
    except ImportError:
        if IS_MAC:
            esc = p.replace("\\", "\\\\").replace('"', '\\"')
            return osascript(f'tell application "Finder" to delete (POSIX file "{esc}" as alias)') is not None
    except Exception:
        traceback.print_exc()
    return False


def forget(p):
    with state_lock:
        for j in jobs:
            j["clips"] = [c for c in j["clips"] if c["path"] != p]
    allowed_files.discard(p)


# --- server ---------------------------------------------------------------------------------------

last_seen = [time.time()]  # when the page last checked in (browser mode quits after a long silence)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            self.serve_file(os.path.join(HERE, "ui.html"), "text/html; charset=utf-8")
        elif u.path == "/assets/DotGothic16-Regular.ttf":
            self.serve_file(os.path.join(HERE, "assets", "DotGothic16-Regular.ttf"), "font/ttf")
        elif u.path == "/api/status":
            last_seen[0] = time.time()
            with state_lock:
                self.send_json({"app": "clipfinder", "jobs": [public(j) for j in jobs], "busy": busy(),
                                "settings": settings, "in_app": IN_MAC_APP or mode["window"],
                                "can_quit": mode["can_quit"],
                                "platform": "mac" if IS_MAC else "windows" if IS_WIN else "linux"})
        elif u.path == "/file":
            p = unquote(parse_qs(u.query).get("p", [""])[0])
            if p not in allowed_files or not os.path.isfile(p):
                return self.send_error(404)
            self.serve_file(p)
        else:
            self.send_error(404)

    def serve_file(self, p, ctype=None):
        size = os.path.getsize(p)
        ctype = ctype or mimetypes.guess_type(p)[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                start = int(a) if a else max(0, size - int(b))
                end = min(size - 1, int(b)) if (a and b) else size - 1
            except ValueError:
                start, end = 0, size - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with open(p, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def do_POST(self):
        global settings
        u = urlparse(self.path)
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://{self.headers.get('Host')}", "null"):
            return self.send_error(403)  # only our own page may control the app
        b = self.body()
        if u.path == "/api/settings":
            with state_lock:
                settings = clean_settings(b)
            save_settings(settings)
            self.send_json({"settings": settings})
        elif u.path == "/api/add":
            # paths picked in the app's own file chooser
            paths = expand([p for p in b.get("paths", []) if isinstance(p, str)])
            n = queue(paths)
            self.send_json({"added": n, "error": None if n or not paths else "No videos found there."})
        elif u.path == "/api/pick":
            # this computer's file chooser, shown by the engine (browser mode)
            kind = b.get("kind", "videos")
            paths = pick(kind)
            if kind == "output":
                self.send_json({"path": paths[0] if paths else None})
            else:
                found = expand(paths)
                n = queue(found)
                self.send_json({"added": n, "error": "No videos found there." if paths and not n else None})
        elif u.path == "/api/cancel":
            with state_lock:
                for j in jobs:
                    if j["id"] == b.get("id") and j["status"] in ("queued", "running"):
                        j["cancel"] = True
                        if j["status"] == "queued":
                            j["status"], j["message"] = "cancelled", "Removed from the queue"
            self.send_json({"ok": True})
        elif u.path == "/api/clear":
            with state_lock:
                jobs[:] = [j for j in jobs if j["status"] in ("queued", "running")]
            self.send_json({"ok": True})
        elif u.path == "/api/reveal":
            p = b.get("path", "")
            if p in allowed_files or any(j["out_dir"] == p for j in jobs):
                reveal(p)
            self.send_json({"ok": True})
        elif u.path == "/api/forget":
            # the Mac app moved this clip to the Trash itself
            forget(b.get("path", ""))
            self.send_json({"ok": True})
        elif u.path == "/api/trash":
            p = b.get("path", "")
            ok = p in allowed_files and p.endswith(".mp4") and os.path.isfile(p) and to_trash(p)
            if ok:
                forget(p)
            self.send_json({"ok": bool(ok), "error": None if ok else "Couldn't move that clip to the Trash."})
        elif u.path == "/api/quit" and mode["can_quit"]:
            self.send_json({"ok": True})
            threading.Thread(target=shutdown, daemon=True).start()
        else:
            self.send_error(404)


def shutdown():
    time.sleep(0.3)
    with state_lock:
        for j in jobs:
            j["cancel"] = True
    if server:
        server.shutdown()


def free_port(preferred=8642):
    for port in [preferred] + list(range(8643, 8680)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def already_running(port=8642):
    """Another copy already open (browser mode)? Then just show it."""
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1) as r:
            return json.load(r).get("app") == "clipfinder"
    except Exception:
        return False


def start_server(port):
    global server
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


# --- Windows window (pywebview) --------------------------------------------------------------------

class WindowApi:
    """Called from the page as window.pywebview.api.*"""

    def pick(self, kind):
        import webview
        w = webview.windows[0]
        FD = getattr(webview, "FileDialog", None)
        open_d = FD.OPEN if FD else webview.OPEN_DIALOG
        folder_d = FD.FOLDER if FD else webview.FOLDER_DIALOG
        if kind == "videos":
            exts = ";".join("*" + e for e in sorted(engine.VIDEO_EXTS))
            r = w.create_file_dialog(open_d, allow_multiple=True, file_types=(f"Videos ({exts})", "All files (*.*)"))
        else:
            r = w.create_file_dialog(folder_d)
        if isinstance(r, str):
            r = [r]
        return list(r or [])


def run_window(url):
    """Show the page in its own window. Returns False if this computer can't (then use the browser)."""
    try:
        import webview
    except Exception:
        return False
    try:
        win = webview.create_window(APP_NAME, url, js_api=WindowApi(), width=1120, height=820,
                                    min_size=(720, 520), background_color="#0c0c0d")

        def closing():
            if not busy():
                return True
            try:
                return bool(win.create_confirmation_dialog(
                    "Clip Finder is still working",
                    "Quitting stops the video it's on. Clips it already saved stay saved. Quit anyway?"))
            except Exception:
                return True

        win.events.closing += closing
        mode["window"] = True
        webview.start(private_mode=True)
        return True
    except Exception:
        traceback.print_exc()
        mode["window"] = False
        return False


# --- self-test (used by the GitHub builds) -------------------------------------------------------

def selftest(folder):
    os.makedirs(folder, exist_ok=True)
    result = {"ok": False, "ffmpeg": engine.FFMPEG}
    try:
        import cv2
        import numpy
        result.update(opencv=cv2.__version__, numpy=numpy.__version__)
        video = os.path.join(folder, "selftest.mp4")
        s = "s=640x360:r=30"
        r = engine.run([engine.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", f"mandelbrot={s}:end_scale=0.01,trim=duration=9",
                        "-f", "lavfi", "-i", f"color=black:{s}:d=3",
                        "-f", "lavfi", "-i", f"testsrc2={s}:d=9",
                        "-filter_complex", "[0:v]format=yuv420p,setsar=1[a];[1:v]format=yuv420p,setsar=1[b];"
                                           "[2:v]format=yuv420p,setsar=1[c];[a][b][c]concat=n=3:v=1:a=0[out]",
                        "-map", "[out]", "-c:v", "libx264", "-preset", "veryfast", video])
        if r.returncode != 0:
            raise RuntimeError("making the test video failed: " + r.stderr[-300:])
        out_dir, clips = engine.process_video(video, folder, dict(DEFAULTS))
        result["clips"] = [{"name": c["name"], "start": c["start"], "duration": c["duration"],
                            "bytes": os.path.getsize(c["path"])} for c in clips]
        result["ok"] = len(clips) >= 2 and all(c["bytes"] > 10000 for c in result["clips"])
    except Exception as e:
        result["error"] = traceback.format_exc()
    with open(os.path.join(folder, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    return result["ok"]


# --- start ---------------------------------------------------------------------------------------

def log_to_file():
    # packaged Windows / Linux copies have no console: keep a log next to the settings
    try:
        os.makedirs(DATA, exist_ok=True)
        log = os.path.join(DATA, "app.log")
        if os.path.exists(log) and os.path.getsize(log) > 5_000_000:
            os.remove(log)
        sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", buffering=1)
    except OSError:
        pass


def main():
    if FROZEN and not os.environ.get("CLIP_FINDER_SELFTEST"):
        log_to_file()
    if os.environ.get("CLIP_FINDER_SELFTEST"):
        sys.exit(0 if selftest(os.environ["CLIP_FINDER_SELFTEST"]) else 1)

    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if IN_MAC_APP:
        port = int(os.environ["CLIP_FINDER_PORT"])
    else:
        if already_running() and "--no-browser" not in sys.argv:
            webbrowser.open("http://127.0.0.1:8642/")
            return
        port = free_port()
    start_server(port)
    threading.Thread(target=worker, daemon=True).start()
    queue([os.path.abspath(p) for p in args])
    url = f"http://127.0.0.1:{port}/"
    print(f"{APP_NAME} engine on {url}", flush=True)

    if IN_MAC_APP or "--no-browser" in sys.argv:
        server.serve_forever()
        return
    if IS_WIN and "--browser" not in sys.argv:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        if run_window(url):
            return  # window closed: quit
        server.shutdown()
        start_server(port)  # couldn't make a window: fall through to the browser
    mode["can_quit"] = True
    print("Opening it in your browser. Use Quit on the page (or Ctrl+C here) to stop it.", flush=True)
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    def idle_quit():
        # browser mode: stop if the page has been closed for an hour and nothing is being worked on
        while True:
            time.sleep(60)
            if not busy() and time.time() - last_seen[0] > 3600:
                server.shutdown()
                return
    threading.Thread(target=idle_quit, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
