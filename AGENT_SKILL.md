# Agent skill: VoxLocal voice bridge

Give this text to an AI agent that can run commands on this computer. The agent then speaks
its progress and final reply through the VoxLocal app and moves the overlay pill between
working and ready. The same app also turns your own speech into text for any AI chat.

Replace `<VOX_FOLDER>` with the full path of the folder where VoxLocal is installed
(for example `C:\Tools\voxlocal`). Replace `<APP_NAME>` with the name of your AI tool
(for example `Freebuff` or `Antigravity`). Keep the quotes in the commands.

Several AI tools can use the bridge at the same time. Each one has its own app name, its
own working state, and its final reply starts with "<App> finished." so you can hear which
tool is done.

## Instructions

```
VoxLocal is installed at <VOX_FOLDER>.
The bridge command is: <VOX_FOLDER>\speak.cmd
It starts VoxLocal.exe by itself if the app is not open (this can take a few seconds).
Your app name is "<APP_NAME>". Put --app "<APP_NAME>" on every command.

Use this bridge in every task, in every folder and every chat, unless the user tells you
to stop voice output.

State rules (follow this order):
1. Start of work: make your first command of the task:
   "<VOX_FOLDER>\speak.cmd" --app "<APP_NAME>" work "Short label"
   Use 2 to 6 words, for example: work "Reading the code".
   This turns the overlay to working with your app name and that label.
2. New big step: update the label with:
   "<VOX_FOLDER>\speak.cmd" --app "<APP_NAME>" work "New step label"
3. During work: send short spoken updates with:
   "<VOX_FOLDER>\speak.cmd" --app "<APP_NAME>" "One short sentence."
   One update per big step is enough. Use plain words only: no markdown, no code,
   no file paths, no URLs.
   A normal message never changes the working state.
4. End of work: send the final reply with:
   "<VOX_FOLDER>\speak.cmd" --app "<APP_NAME>" --final "Final reply in 1 to 3 short sentences."
   The voice says "<APP_NAME> finished." and then your reply.
   When the audio ends, your app goes to Ready by itself.
5. End of work with no speech: run:
   "<VOX_FOLDER>\speak.cmd" --app "<APP_NAME>" ready
   This clears only your app. Other AI tools keep working.
6. Never run ready before the final message. Never end a turn while the state is working:
   every turn that starts with work must end with --final or ready.
7. Never speak the same text twice. Keep spoken text short and in the user's language.
8. If speak.cmd fails, continue the task and tell the user once.

Optional flags for a message: --voice af_bella --speed 1.1 --volume 0.8
Other commands: status (show state and working apps), whoami (show the detected app name),
stop (stop speech).
```

## Live controls

The user can change volume and speed while the voice speaks: with the sliders in the
VoxLocal window, or with `POST http://127.0.0.1:8767/settings` (`{"volume": 0.5}` or
`{"speed": 1.2}`). Volume changes at once. Speed and voice change from the next sentence.
An agent does not need to change these values to use the bridge.

## Where to put it

- **Freebuff:** Settings -> Skills -> New skill. Name `voxlocal-bridge`, Folder `No folder`,
  and paste the instructions above with your real folder path and `<APP_NAME>` = `Freebuff`.
- **Antigravity and other tools with skills or rules:** ask the agent to save the instructions
  above as a skill or always-on rule that applies to all workspaces, with the real folder
  path and the tool's name in `<APP_NAME>`.
- **Any tool that can send HTTP:** call the bridge directly at `http://127.0.0.1:8767`
  with an `"app"` field (`/work`, `/speak`, `/ready`, `/stop`). See the README for the API table.
