# VoxLocal

One local voice for your AI. VoxLocal is a free and open-source Windows app that turns
your voice into text in the AI chat you use, and speaks your AI agents' updates and replies
out loud. All speech stays on your own computer: no cloud, no API keys, no Electron.

VoxLocal is licensed under the [MIT License](LICENSE). It combines two older apps,
VoicePaste 2.0 (speech to text) and Local Voice (text to speech), into one app.

Download the latest Windows build from the
[Releases](https://codeberg.org/FazeBuns/voxlocal/releases) page.

## What's new in 1.3.7

- **Crash fix at the end of a recording:** the app could crash right after you
  stopped talking. Windows event logs show 3 crashes in 2 weeks inside the audio
  library (`libportaudio64bit.dll`), all within a second of "Recorded ...s".
  The cause: one thread closed or aborted an audio stream while another thread
  was still writing to it. Now each audio stream has one owner that closes it.
  The voice "Stop" no longer aborts the playback stream from another thread.
  The audio device list is only refreshed when no stream is open.
- **Deep logging for crashes:** VoxLocal now keeps three files in
  `%APPDATA%\VoxLocal`:
  - `voxlocal.log` has every detail at DEBUG level, with thread names, audio
    stream open/close events, HTTP bridge requests and a heartbeat every minute
    (memory use, thread list, recording and speech state). It rotates at 8 MB
    and keeps 6 old files.
  - `voxlocal-crash.log` gets the stack of every thread when the app crashes,
    including native crashes in the audio library.
  - `voxlocal-stacks.log` gets a stack of every thread every 5 minutes, so you
    can see what the app was doing before a crash.
- **Unhandled errors are logged:** errors in the main thread, in worker threads
  and in background callbacks now go to the log and the crash file instead of
  disappearing.

## What's new in 1.3.6

- **No cursor marker when a game locks the mouse:** when a game hides or
  locks your mouse cursor, the picture no longer draws the pointer and orange
  ring. When your cursor is visible on screen, the picture marks it as before.
  The context text only says the mouse is marked when it really is.

## What's new in 1.3.5

- **The screen under your mouse:** screenshots now show only the monitor where
  your mouse is, not all monitors together. The picture keeps the full size of that
  monitor, so text is easier to read. The mouse is still marked with a white
  pointer and an orange ring.

## What's new in 1.3.4

- **Whole screen screenshots:** every picture now shows the whole desktop across all
  monitors, with all open windows, not only the app in front. VoxLocal hides its own
  pill, mic button and front window while it takes the picture.
- **Mouse cursor in the picture:** the picture marks where your mouse is with a white
  arrow and an orange ring.

## What's new in 1.3.3

- **Hide the agent work status:** a new **Agent work status** switch in the AI voice card
  turns off the working rows in the pill (for example "Freebuff: Reading the source").
  Voice states ("Speaking...", "Voice ready") still show. The **Voice overlay pill**
  switch still hides the whole pill.

## What's new in 1.3.2

- **ChatGPT app:** VoxLocal now sends your prompt in the ChatGPT desktop app. It
  presses Enter there, because ChatGPT sends with Enter even when **Send with
  Ctrl+Enter** is on for FreeBuff and Antigravity. Other Chromium-based AI apps
  are now detected as focused, so they send too.
- **More screenshots:** you can now add up to 100 screenshots to one recording
  (was 20). VoxLocal keeps the latest 100 pictures.

## What's new in 1.3.1

- **Emotion tags, tuned on real speech:** a line now breaks at long pauses too, not only
  at `.`, `!` and `?`, so each part gets its own tag. Each line is compared with your
  own voice in the same recording. The tag `[questioning]` now needs a clear rise at the
  end (or a `?`), so normal sentences stay neutral.
- The log at `%APPDATA%\VoxLocal\voxlocal.log` now shows the numbers for each line:
  level, pitch, pitch range, end rise, speed and the score for every emotion.

## What's new in 1.3.0

- **Emotion tags:** each line that VoxLocal pastes into your AI chat starts with a tag
  that shows how you said it: `[neutral]`, `[calm]`, `[happy]`, `[sad]`, `[angry]` or
  `[questioning]`. Your AI can tell a normal sentence from a yelled sentence. Turn the
  tags off with the **Emotion tags** switch in Options.

## What's new in 1.2.5

- **AirPods and Bluetooth headsets:** long recordings with nothing else playing no longer
  lose words or cut off. While you record, VoxLocal plays silence to the default output.
  This keeps the Windows hands-free link to the headset open, so the microphone does not
  stall after 2 to 3 seconds.
- A microphone stream that takes a long time to send its first audio is now accepted
  instead of reopened.
- Recovery is limited to two reopen attempts, so the headset stops switching back and
  forth between high quality stereo and low quality hands-free mode.

See the [Releases](https://codeberg.org/FazeBuns/voxlocal/releases) page for all versions.

## What it does

**Talk to your AI (from VoicePaste 2.0)**
- Press a hotkey, speak, press again. The default talk hotkey is `Ctrl+Alt+Space`.
  VoxLocal transcribes your speech on your PC with Whisper and pastes the text into the
  open AI chat.
- Can send with Enter or Ctrl+Enter, add the app name and window title as context, and
  take a picture of the screen while you talk (`Ctrl+Alt+S` by default). The
  picture shows the monitor where your mouse is and marks the mouse position when
  your cursor is visible on screen (games that lock the mouse get no marker). You
  can add up to 100 pictures to one recording. The ChatGPT app always sends with
  Enter. Hotkeys can be changed in the app.
- **Emotion tags (since 1.3.0):** each line of the pasted text starts with a tag such as
  `[calm]`, `[angry]` or `[questioning]`, so your AI can tell how you said it.
- Floating mic button and a phone remote on your local network. The iPhone app can send
  talk, stop, picture and phone microphone audio to the PC. Any phone with a browser can
  use the web remote.

**Hear your AI answer (from Local Voice)**
- 54 Kokoro voices in 8 languages, with voice, speed and volume controls.
- Always-on-top overlay pill with a spinner and label: it shows when an agent works, when
  the voice speaks, and "Voice ready" when idle. When several AI apps work at once, the
  pill shows one row for each app and grows downward. When an app finishes, its row
  flashes green for a second, then retracts. It opens at the top center of the main
  screen. Drag it anywhere; change its size from 0.5x to 2.0x. Turn off **Voice overlay
  pill** to hide the whole pill, or turn off **Agent work status** to hide only the
  working rows.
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

## Emotion tags (voice mood)

Since 1.3.0, VoxLocal adds a tag to each spoken line before it pastes the text:

```
[neutral] Please open the log file for me.
[angry] Stop deleting my whole project right now.
[questioning] Did it work?
```

- `[neutral]`: normal talking.
- `[calm]`: soft, steady voice.
- `[happy]`: fast, lively voice with a wide pitch range.
- `[sad]`: soft, slow voice with flat or falling pitch.
- `[angry]`: loud, forceful voice, such as yelling.
- `[questioning]`: a question, or a clear rise in pitch at the end of the line.

How it works: Whisper gives the time of each word, so VoxLocal splits the text into
lines at `.`, `!` and `?`, and at pauses of 0.7 seconds or longer. For each line it
measures the recording itself: loudness, pitch, pitch changes (range, and the rise or
fall at the end) and how fast you speak. It also compares each line with your own
voice in the same recording. It runs on your PC with numpy only. There is no extra
model to download, and nothing is sent anywhere.

The **Emotion tags** switch in Options turns the tags on or off (default: on). Tags
also show in the transcript box and in **My recent clips**, so you can see what was
sent.

Limits: this is a simple reader of your voice, not a trained emotion model. Loudness
depends on your microphone gain, so a very hot microphone can make normal speech look
loud. After each recording the log at `%APPDATA%\VoxLocal\voxlocal.log` shows the speech
level and the tags for each line, for example:

```
Speech level -21.0 dBFS
Voice mood: neutral (0.70), angry (1.22)
Mood: angry 1.22 | level -12.0 std 7.1 span 15.0 f0 150 pstd 4.5 ... | neutral 0.70 calm 0.10 happy 0.60 sad -0.20 angry 1.22 questioning 0.00
```

## Requirements

- Windows 10 or 11.
- Python 3.12 and [uv](https://docs.astral.sh/uv/) to run from source.
- A microphone and speakers.
- Internet access on the first run to download the local models (Whisper `base.en`, about
  141 MB, and the Kokoro voice model, about 330 MB).

## Install on Windows

1. Open the [Releases](https://codeberg.org/FazeBuns/voxlocal/releases) page and download
   `VoxLocal-<version>-win64.zip`.
2. Extract the zip to a folder of your choice, for example `C:\Tools\VoxLocal`.
3. Run `VoxLocal.exe`. The app is not code-signed, so Windows SmartScreen may show a
   warning: click **More info**, then **Run anyway**.
4. On the first run, VoxLocal downloads the two speech models into
   `%APPDATA%\VoxLocal\models`. This needs internet access once.
5. Click into the chat you want to talk to, press `Ctrl+Alt+Space`, speak, then press
   `Ctrl+Alt+Space` again. The text is pasted into the chat.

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

## AirPods, Bluetooth and other headsets

VoxLocal works with any microphone that Windows can record from. The microphone is open
only while you record, and it closes as soon as you stop.

- **USB and 2.4 GHz wireless headsets** (for example the Logitech G733) work as they are.
  Windows sees them only as a microphone.
- **Bluetooth headsets** (AirPods, Jabra, Sony, Bose and others) have two modes: high
  quality stereo for listening, and hands-free mode for the microphone. Windows switches
  the headset to hands-free while an app has the microphone open, and back to stereo when
  it closes. Sound is lower quality during hands-free mode. This is normal Windows
  behavior, and the taskbar may show two entries for the headset because of it.

For Bluetooth headsets, VoxLocal does this while you record (since 1.2.5):

- It opens one microphone stream: the Windows WASAPI copy of the default microphone when
  one exists, with the Windows MME default as fallback.
- It plays silence to the default output. A Bluetooth hands-free link stalls after 2 to
  3 seconds when nothing is playing to the headset; the silent stream keeps the link
  open, so long recordings keep all of your words.
- It closes the microphone and the silent stream as soon as you stop, so the headset
  returns to high quality stereo.
- If audio still stops in the middle of a recording, it reopens the mic at most two
  times, and keeps the audio it already has.

Tips for Bluetooth headsets:

- Make the headset both the **default input** and the **default output** device in
  Windows sound settings.
- Do not use the headset microphone in another app at the same time (game chat, calls,
  browser tabs, another dictation tool).
- If words still drop, open the log at `%APPDATA%\VoxLocal\voxlocal.log`. After each
  recording it shows lines like:

  ```
  Microphone open 1 [Windows WASAPI: Headset (AirPods), 16000 Hz]: first audio 0.84s after start, 100% real time.
  Silent playback on [Headphones (AirPods), 44100 Hz] to keep the mic link open.
  Recorded 18.5s from Headset (AirPods)
  ```

  Reopen and stall messages appear there too, so you can see what happened.

## Phone remote (iPhone and Android)

VoxLocal has a phone remote on your local Wi-Fi. In the main window, turn on **Phone
controls** in the PHONE REMOTE card. The card shows a private link like
`http://192.168.1.50:8765/?key=...`. The key is random, is created on your PC, and stays
on your local network. Use the **Copy** button to copy the link.

The phone and the PC must be on the same Wi-Fi network. If Windows Firewall asks, allow
VoxLocal on private networks.

**Option 1: web remote (nothing to install).** Open the private link in the browser of
any phone (Safari on iPhone, Chrome on Android). On the iPhone you can tap **Share > Add
to Home Screen** to keep it as an icon. The page has two buttons:

- **Start talking / Stop talking:** starts and stops recording on the PC, the same as the
  hotkey.
- **Take picture:** takes a picture of the PC screen while you talk.

**Option 2: VoicePaste iPhone app.** The app finds your PC on the same Wi-Fi by itself
(no link to type), shows the same buttons, and adds **Hold to talk on your phone**, which
records with the iPhone microphone and sends the audio to your PC. The app keeps the
VoicePaste name and protocol, so an iPhone that already has the VoicePaste app works with
VoxLocal with no changes. An Android phone can use the web remote above.

### Build and install the iPhone app

The Swift sources are in `ios/VoicePaste` (SwiftUI, iOS 16.5 or later, app id
`com.fazebuns.voicepaste`). No jailbreak is needed.

1. Build the app binary on a Mac. Use the Theos Makefile in `ios/VoicePaste`, or build the
   Swift files with `swiftc` and an iPhoneOS SDK.
2. Run `python tools/make_ios_ipa.py` to make `dist\ios\VoicePaste-unsigned.ipa`.
3. On the Windows PC, install the Microsoft Store-free iTunes and iCloud from apple.com,
   restart the PC, and install [Sideloadly](https://sideloadly.io/).
4. Connect the iPhone, trust the computer, and drag the IPA into Sideloadly. Sign in with
   your Apple ID and follow the prompts.
5. On the iPhone, trust the developer in Settings > General > VPN & Device Management,
   then turn on Developer Mode in Settings > Privacy & Security.
6. Open the app and allow Local Network and Microphone access. If the app cannot find
   the PC, tap the gear icon and paste the private link from the PHONE REMOTE card.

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
| POST   | `/settings` | `{"voice"?, "speed"?, "volume"?, "overlay_scale"?, "overlay_show"?, "work_status_show"?}` |
| POST   | `/clear`    | `{}`                                                    |
| POST   | `/show`     | `{}` (opens the main window from the tray)              |

Volume changes take effect at once, even in the middle of a sentence. Speed and voice
changes take effect from the next sentence. Settings are saved to `settings.json`.

The speech API on `127.0.0.1:8768` has `/health`, `/synth` and the OpenAI-compatible
`/v1/audio/speech` endpoint (returns WAV audio).

## Ports

| Port | Address | Use |
|------|---------|-----|
| 8765 | `0.0.0.0` | Phone remote page (same protocol as VoicePaste 2.0) |
| 8766 | UDP | Phone discovery broadcast (same as VoicePaste 2.0) |
| 8767 | `127.0.0.1` | Agent bridge (`speak.cmd` and the HTTP API below) |
| 8768 | `127.0.0.1` | Speech API (`/synth` and OpenAI-compatible `/v1/audio/speech`) |

## Privacy

Everything runs on your PC and your local network. Speech is transcribed locally with
Whisper and spoken locally with Kokoro. Emotion tags are measured on your PC from the
recording. VoxLocal has no analytics and no telemetry, and it
does not need an account or API keys. It uses the internet only to download the Whisper
model (from Hugging Face) and the Kokoro voice model (from GitHub) on the first run.

Settings, logs and history stay in `%APPDATA%\VoxLocal`. The phone link uses a random
local key and only works on your local network. The agent bridge and the speech API
listen on `127.0.0.1` only. Delete `%APPDATA%\VoxLocal\settings.json` to reset all
settings.

## Credits

VoxLocal is built on open-source work: [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
and [CTranslate2](https://github.com/OpenNMT/CTranslate2) for speech recognition,
[kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) for the voice,
[PortAudio](https://www.portaudio.com/) through
[python-sounddevice](https://github.com/spatialaudio/python-sounddevice) for audio,
[CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) for the window, and
[PyInstaller](https://pyinstaller.org/) for the Windows build.

## Contributing

Issues and pull requests are welcome. Keep changes small and test them with the steps in
this README. Do not change the phone or bridge protocol without a good reason: the
VoicePaste iPhone app and existing agents depend on it.

## License

MIT. See [LICENSE](LICENSE).
