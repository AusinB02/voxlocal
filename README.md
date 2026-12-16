# VoxLocal

One local voice for your AI. VoxLocal is a native Windows app that turns your voice into
text in the AI chat you use, and speaks your AI agents' updates and replies out loud. All
speech stays on your own computer: no cloud, no API keys, no Electron.

VoxLocal merges the two older apps into one: **VoicePaste 2.0** (speech to text) and
**Local Voice** (text to speech). Their repositories stay online as legacy versions:
[FaZeBuns/voicepaste](https://github.com/FaZeBuns/voicepaste) and
[FaZeBuns/voicelocal](https://github.com/FaZeBuns/voicelocal).

Download the latest Windows build from the
[Releases](https://github.com/FaZeBuns/voxlocal/releases) page.

## What it does

**Talk to your AI (from VoicePaste 2.0)**
- Press a hotkey, speak, press again. VoxLocal transcribes your speech on your PC with
  Whisper and pastes the text into the open AI chat.
- Can send with Enter or Ctrl+Enter, add the app name and window title as context, and
  take pictures while you talk.
- Floating mic button and a phone remote on your local network. The iPhone app can send
  talk, stop, picture and phone microphone audio to the PC.

**Hear your AI answer (from Local Voice)**
- 54 Kokoro voices in 8 languages, with voice, speed and volume controls.
- Always-on-top overlay pill with a spinner and label: it shows when an agent works, when
  the voice speaks, and "Voice ready" when idle. When several AI apps work at once, the
  pill shows one row for each app and grows downward. When an app finishes, its row
  flashes green for a second, then retracts. It opens at the top center of the main
  screen. Drag it anywhere; change its size from 0.5x to 2.0x or hide it.
- Wide desktop window with three columns for talk and clips, AI voice and phone, and
  options and hotkeys. If the pill or the mic button is ever off screen, click
  **Center now** next to "Center floating overlay" in Options.
- Close pop-up: the X button and Alt+F4 ask first. **Close app** quits fully. **Go to
  taskbar** hides the window in the system tray (the icons at the bottom right near the
  clock) and keeps VoxLocal running, so hotkeys, the phone remote, agents and the
  overlay still work. Click the VoxLocal tray icon to open the window again. Right-click
  it for **Open VoxLocal** and **Quit VoxLocal**. Starting VoxLocal.exe again also opens
  the hidden window. Turn on **Open in the taskbar** in Options to open VoxLocal hidden
  in the system tray each time the app starts. Turn it off to show the full window at
  launch again.
- Two lists in the left column. **My recent clips** keeps your last 10 clips, and **AI
  replies** under it keeps the last 10 things your AI said out loud. Every row in both
  lists has a **▶** button that reads it aloud in the current AI voice (voice, speed and
  volume from the AI voice card); press **■** to stop. Click the row text to copy it. AI
  replies are saved in `replies.json` next to `history.json`.
- Message feed with what the agents said and its state.
- Multi-app bridge: Freebuff, Antigravity and other tools each keep their own working
  state and label. A final reply says which tool finished.
- **Live controls while it speaks:** the volume slider works in the middle of a sentence.
  Speed (and voice) changes start at the next sentence. Use the sliders in the window or
  `POST /settings` on the bridge.
- OpenAI-compatible `/v1/audio/speech` endpoint on the local speech API.

## Requirements

- Windows 10 or 11.
- Python 3.12 and [uv](https://docs.astral.sh/uv/) to run from source.
- A microphone and speakers.
- Internet access on the first run to download the local models (Whisper `base.en`, about
  141 MB, and the Kokoro voice model, about 330 MB).

## Run from source

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\pythonw.exe main.py
```

Or run `run.bat`.

The models download into `%APPDATA%\VoxLocal\models` on the first run. On that first run
VoxLocal also copies your VoicePaste 2.0 settings, history and Whisper model from
`%APPDATA%\VoicePaste2` when it finds them.

## Build the Windows app

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

The app is written to `dist\VoxLocal\VoxLocal.exe`. `VoxSpeak.exe` (built from `speak.py`)
and `speak.cmd` sit beside it, so agents can call the bridge without Python.

## Ports

| Port | Address | Use |
|------|---------|-----|
| 8765 | `0.0.0.0` | Phone remote page (same protocol as VoicePaste 2.0) |
| 8766 | UDP | Phone discovery broadcast (same as VoicePaste 2.0) |
| 8767 | `127.0.0.1` | Agent bridge (`speak.cmd` and the HTTP API below) |
| 8768 | `127.0.0.1` | Speech API (`/synth` and OpenAI-compatible `/v1/audio/speech`) |

## Connect an AI agent

Paste the text in `AGENT_SKILL.md` into the skill or rules settings of your AI tool, with
your real install path in place of `<VOX_FOLDER>` and your tool's name in place of
`<APP_NAME>`. Then the agent speaks its progress and final reply in every task.

Bridge commands:

```
speak.cmd --app Freebuff work "Reading the code"  this app started working (spinner + label)
speak.cmd --app Freebuff "One short update."      speak a message, state does not change
speak.cmd --app Freebuff --final "Short reply."   speak "Freebuff finished. Short reply.", then Ready
speak.cmd --app Freebuff ready                    this app is done, no speech
speak.cmd status                                  show state and working apps
speak.cmd whoami                                  show the detected app name
speak.cmd stop                                    stop speech
```

Flags: `--app NAME --voice af_bella --speed 1.1 --volume 0.8 --manual`.
`speak.cmd` starts `VoxLocal.exe` if it is not running.

If `--app` is missing, `speak.cmd` uses the `VOICE_APP` environment variable, then looks at
its parent processes (Freebuff, Antigravity, Cursor, Windsurf, Claude, Codex, Copilot, Kiro,
Zed, Warp, Trae, Cline, Gemini, VS Code), then uses `AI`. Give `--app` to be sure.

Each app name has its own working state and label. With several apps working, the pill
shows one row for each app, stacked downward. When one app sends `--final` or `ready`,
only that app is cleared: its row flashes green for a second, then retracts. `ready`
without `app` clears all apps.

## Agent bridge HTTP API (127.0.0.1:8767)

| Method | Path        | Body                                                    |
|--------|-------------|---------------------------------------------------------|
| GET    | `/health`   |                                                         |
| GET    | `/state`    | full app state                                          |
| POST   | `/work`     | `{"label": "Writing code", "app"?: "Freebuff"}`        |
| POST   | `/ready`    | `{"app"?: "Freebuff"}` (no `app` clears all)           |
| POST   | `/speak`    | `{"text": "...", "app"?, "voice"?, "speed"?, "volume"?, "final"?}` |
| POST   | `/stop`     | `{}`                                                    |
| POST   | `/settings` | `{"voice"?, "speed"?, "volume"?, "overlay_scale"?, "overlay_show"?}` |
| POST   | `/clear`    | `{}`                                                    |
| POST   | `/show`     | `{}` (opens the main window from the tray)              |

Volume changes take effect at once, even in the middle of a sentence. Speed and voice
changes take effect from the next sentence. Settings are saved to `settings.json`.

The speech API on `127.0.0.1:8768` has `/health`, `/synth` and the OpenAI-compatible
`/v1/audio/speech` endpoint (returns WAV audio).

## iPhone app

The Swift sources for the phone app are in `ios/VoicePaste`. Build them with the Theos
Makefile or with `swiftc` and an iPhoneOS SDK, then run `python tools\make_ios_ipa.py` to
make `dist\ios\VoicePaste-unsigned.ipa`. The phone app keeps the VoicePaste name and
protocol, so an iPhone with the VoicePaste app already installed works with VoxLocal with
no changes. The phone and PC must be on the same local network. To sideload it on a normal
iPhone:

1. Install the Microsoft Store-free iTunes and iCloud from apple.com, restart the PC, and
   install [Sideloadly](https://sideloadly.io/).
2. Connect the iPhone, trust the computer, and drag the IPA into Sideloadly. Sign in with
   your Apple ID and follow the prompts.
3. On the iPhone, trust the developer in Settings > General > VPN & Device Management, then
   turn on Developer Mode in Settings > Privacy & Security.
4. Open the app, allow Local Network and Microphone, and paste the private link from the
   PHONE REMOTE card if the phone cannot find the PC by itself.

## Privacy

Everything runs on your PC and your local network. Speech is transcribed locally with
Whisper and spoken locally with Kokoro. No audio or text is sent to a cloud service.
Settings, logs and history stay in `%APPDATA%\VoxLocal`. The phone link uses a random
local key and only works on your local network. The agent bridge and the speech API
listen on `127.0.0.1` only.

## Legacy versions

- **VoicePaste 2.0** (speech to text) - https://github.com/FaZeBuns/voicepaste
- **Local Voice** (text to speech) - https://github.com/FaZeBuns/voicelocal

Both are kept as legacy repos and are replaced by VoxLocal.

## License

MIT. See [LICENSE](LICENSE).
