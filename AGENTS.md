# Project instructions: VoxLocal voice output and working state

This project runs VoxLocal: a Python desktop app (`VoxLocal.exe`) that turns speech into
text for AI chats and turns AI replies into speech, with a local HTTP bridge on
`127.0.0.1:8767`. `speak.cmd` sends text and state changes to the app. The app speaks the
text and shows an always-on-top overlay pill while an agent is working or speaking. The
app never guesses the agent state: only you (the agent) change it.

## App name (for several AI tools at once)

Add `--app "YourName"` to every command, for example `--app "Freebuff"` or
`--app "Antigravity"`. Each app then has its own working state and label, so two agents can
work at the same time. A final reply says which app finished: with `--app "Freebuff"` the
voice says "Freebuff finished." before the reply.

If `--app` is missing, `speak.cmd` tries to detect the app from the parent process and uses
`VOICE_APP` if it is set. Give the name explicitly to be sure.

## State rules (do these exactly, in this order)

1. **Start of work:** as the first command of a task, run
   `speak.cmd --app "YourName" work "Short label"`  (2 to 6 words, for example
   `speak.cmd --app "Freebuff" work "Reading the code"`).
   This turns the overlay pill to working with that label.
2. **During work:** you can update the label when a new big step starts:
   `speak.cmd --app "YourName" work "New step label"`.
   You can send short spoken progress updates: `speak.cmd --app "YourName" "One short sentence."`
   A normal message never changes the working state.
3. **End of work:** send the final reply to the user with
   `speak.cmd --app "YourName" --final "<reply text>"`  (plain words, no markdown or code,
   1 to 3 sentences). When the audio of that final reply ends, that app goes to Ready by
   itself. Other apps that are working keep their own state.
   This is the normal end of every task.
4. **End of work without speech:** if you are done and do not want to speak anything, run
   `speak.cmd --app "YourName" ready`. The overlay goes to Ready at once.
5. Never run `speak.cmd ready` before your final message. Never leave the state as working
   when you end your turn: every turn that started with `work` must end with `--final` or `ready`.

`speak.cmd` starts `VoxLocal.exe` by itself if the app is not running (it takes a few seconds).
