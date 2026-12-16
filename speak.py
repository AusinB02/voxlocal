"""Bridge from a terminal or AI agent to the VoxLocal app.

Usage:
  speak.cmd "message"                   speak a message now
  speak.cmd --final "reply"             speak the final reply ("<App> finished. ..."), then ready
  speak.cmd --manual "message"          mark the message as sent by you
  speak.cmd --voice af_bella --speed 1.1 --volume 0.8 "message"
  speak.cmd --app "Freebuff" "message"  set the AI app name (also VOICE_APP env var)
  speak.cmd work "Writing the server"   tell the app you started working (spinner + label)
  speak.cmd ready                       tell the app you are done (spinner off)
  speak.cmd idle                        same as ready
  speak.cmd stop                        stop speech and clear the queue
  speak.cmd status                      print bridge and engine state
  speak.cmd whoami                      print the detected app name
  speak.cmd < reply.txt                 read the text from stdin

Several AI apps can use the bridge at the same time. Each app keeps its own
working state and label, and a final reply says which app finished, for example
"Freebuff finished. The tests pass."
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8767"
if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.abspath(__file__))

# Process name keyword -> app name shown in the app and spoken on --final.
KNOWN_APPS = [
    ("freebuff", "Freebuff"),
    ("codebuff", "Freebuff"),
    ("antigravity", "Antigravity"),
    ("cursor", "Cursor"),
    ("windsurf", "Windsurf"),
    ("claude", "Claude"),
    ("codex", "Codex"),
    ("copilot", "Copilot"),
    ("kiro", "Kiro"),
    ("zed", "Zed"),
    ("warp", "Warp"),
    ("trae", "Trae"),
    ("cline", "Cline"),
    ("gemini", "Gemini"),
    ("vscodium", "VSCodium"),
    ("code.exe", "VS Code"),
]


def parent_chain():
    """Names of this process and its parents, nearest first (Windows only)."""
    names = []
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        k = ctypes.windll.kernel32
        snap = k.CreateToolhelp32Snapshot(0x2, 0)
        if snap in (0, -1, None):
            return names
        procs = {}
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            procs[e.th32ProcessID] = (e.szExeFile, e.th32ParentProcessID)
            ok = k.Process32NextW(snap, ctypes.byref(e))
        k.CloseHandle(snap)
        pid = os.getpid()
        for _ in range(14):
            info = procs.get(pid)
            if not info or info[1] in (0, pid):
                break
            names.append(info[0].lower())
            pid = info[1]
    except Exception:
        pass
    return names


def detect_app():
    """App name: --app, then VOICE_APP, then the parent process chain, then 'AI'."""
    env = os.environ.get("VOICE_APP", "").strip()
    if env:
        return env
    chain = parent_chain()
    for name in chain:
        for key, label in KNOWN_APPS:
            if key in name:
                return label
    return "AI"


def get(path, timeout=3):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def post(path, payload, timeout=20):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        BASE + path, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"error": e.read().decode(errors="replace")}
    except Exception as e:
        return {"error": str(e)}


def ensure_app():
    if get("/health", 1):
        return True
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    exe = os.path.join(ROOT, "VoxLocal.exe")
    pythonw = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
    main_py = os.path.join(ROOT, "main.py")
    try:
        if os.path.exists(exe):
            subprocess.Popen([exe], cwd=ROOT, creationflags=flags, close_fds=True)
        elif os.path.exists(pythonw) and os.path.exists(main_py):
            subprocess.Popen([pythonw, main_py], cwd=ROOT, creationflags=flags, close_fds=True)
        else:
            return False
    except OSError:
        return False
    for _ in range(120):
        time.sleep(0.5)
        if get("/health", 1):
            return True
    return False


def main():
    args = sys.argv[1:]
    opts = {"final": False, "manual": False, "voice": None, "speed": None, "volume": None, "app": None}
    words = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--final":
            opts["final"] = True
        elif a == "--manual":
            opts["manual"] = True
        elif a in ("--voice", "--speed", "--volume", "--app") and i + 1 < len(args):
            opts[a[2:]] = args[i + 1]
            i += 1
        else:
            words.append(a)
        i += 1

    app = (opts["app"] or "").strip() or detect_app()

    cmd = words[0] if words else ""
    if cmd in ("work", "ready", "idle", "stop", "status", "whoami"):
        if cmd == "whoami":
            print(app)
            return
        if not ensure_app():
            sys.exit("VoxLocal is not running and could not be started.")
        if cmd == "work":
            label = " ".join(words[1:]).strip()
            res = post("/work", {"app": app, "label": label})
        elif cmd in ("ready", "idle"):
            res = post("/ready", {"app": app})
        elif cmd == "stop":
            res = post("/stop", {})
        else:
            st = get("/state") or {}
            s = st.get("settings", {})
            print("bridge:  http://127.0.0.1:8767")
            engine = "ready" if st.get("ready") else (st.get("engine_state") or "starting")
            print("engine: ", engine, "|", ", ".join(st.get("providers", [])))
            if st.get("engine_detail") and not st.get("ready"):
                print("detail: ", st.get("engine_detail"))
            print("voice:  ", s.get("voice"), "| speed", s.get("speed"), "| volume", s.get("volume"))
            workers = st.get("workers", [])
            print("working:", st.get("working"), "| speaking:", st.get("now_playing"))
            for w in workers:
                print("  -", w.get("app", ""), "|", w.get("label", ""))
            return
        print(json.dumps(res))
        sys.exit(0 if "error" not in res else 1)

    text = " ".join(words).strip() if words else sys.stdin.read().strip()
    if not text:
        sys.exit("No text to speak.")

    if not ensure_app():
        sys.exit("VoxLocal is not running and could not be started.")
    payload = {
        "text": text,
        "source": "you" if opts["manual"] else "agent",
        "app": "" if opts["manual"] else app,
        "final": opts["final"],
    }
    for key in ("voice", "speed", "volume"):
        if opts[key] is not None:
            try:
                payload[key] = float(opts[key]) if key != "voice" else opts[key]
            except ValueError:
                sys.exit(f"Bad value for --{key}: {opts[key]}")
    res = post("/speak", payload)
    print(json.dumps(res))
    sys.exit(0 if "error" not in res else 1)


if __name__ == "__main__":
    main()
