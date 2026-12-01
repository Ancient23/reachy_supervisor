---
title: Reachy Supervisor
emoji: 🤖
colorFrom: blue
colorTo: gray
sdk: static
pinned: false
license: mit
tags:
  - reachy_mini
  - reachy_mini_python_app
---

# Reachy Supervisor

Reachy Mini watches your Claude Code sessions. It tells you when a session needs you or completes a long task, in one or two short sentences, by voice and in a Telegram chat. You can also ask it for the status, or tell it to start a coding task.

It is built on the Reachy Mini conversation app from Pollen Robotics. It does not copy that app. It depends on it and adds a profile, two voice tools and a hook receiver.

## What it does

- **Status by voice:** ask "what is going on" and Reachy gives the state of all sessions.
- **Alerts:** when a session waits for a permission or an answer, Reachy says so and sends a chat message.
- **Start a task:** say "start a task in shop-api: add a refund endpoint". Reachy reads the task back and waits for you to agree. Say "make it so" to start with no readback.
- **Details:** ask "what did shop-api do" and Reachy tells you the important facts from the session's last report.
- **Follow-up:** tell Reachy to give a session a new instruction or a question. This works for sessions that Reachy started.
- **Notes:** tell Reachy to send a note to a session that you run in a terminal. The session reads it as a message relayed by Reachy, not as text that you typed.
- **Three modes:** one agent, a swarm (orchestrator, a maximum of five implementors, then a reviewer), or a plan-only run that writes waves and rows.
- **Status language:** status lines use ASD-STE100 Simplified Technical English.

## Dashboard

Open the app from Reachy Mini Control, or go to `http://127.0.0.1:7860/supervisor/` on the machine that runs it.

- **Overview:** a 3D map of your machines and sessions, the sessions that need you, the status feed, and a table of all sessions. You can start a task from here.
- **Session page:** the task, the full last report, the event history, and a box to continue the session or send it a note.
- **Settings and machines:** each machine's last hook event and relay state, the command that adds a machine, and the app's settings. A change is saved to the `.env` file and used at once.
- **Persona and prompts:** Reachy's system prompt, its voice tools, and the three task prompts. A persona change needs an app restart, and the page has a button for that. A prompt change applies to the next task.

You can change settings, the persona and the prompts only in a browser on the machine that runs the app. Your edits are kept in the app's data folder, not in the installed package, so an update of the app does not remove them. A persona that you never edited follows the app's updates.

A browser on another device needs the token. Enter it on the Settings page. The Reachy voice page of the conversation app stays at `http://127.0.0.1:7860/`.

The dashboard uses Vue and three.js. Both are in `src/reachy_supervisor/dashboard/assets/vendor` with their MIT licences, so the page works with no internet connection and has no build step.

## What it does not do yet

- It cannot answer a permission prompt for you. Open the session with `claude attach`.
- A session stays in "needs you" until its turn ends, also after you answer the prompt.

## Setup

1. Install the app from the Reachy Mini Control app store, or from this folder.
2. Copy `.env.example` to `.env` in the app's instance folder and fill it in.
3. On each machine that runs Claude Code, merge `hooks/claude-settings-hooks.json` into `~/.claude/settings.json`. On another machine, replace `127.0.0.1` with the address of the machine that runs this app.
4. Start "Reachy Supervisor" in Reachy Mini Control.

Reachy can only start a task in a project folder that Claude Code trusts. Run `claude` in the folder once and accept the trust prompt.

Sessions that Reachy starts use the `claude` command that you installed and signed in to. This app never reads your Claude credentials.

## Other machines

Reachy can watch Claude Code sessions on other machines on the same network.

1. On the machine that runs this app, allow inbound TCP port 7860 from the local network. On Windows, in an administrator PowerShell:

   ```
   New-NetFirewallRule -DisplayName "Reachy Supervisor" -Direction Inbound -Protocol TCP -LocalPort 7860 -Action Allow -RemoteAddress LocalSubnet
   ```

2. Set `SUPERVISOR_HOOK_TOKEN` in the app's `.env` file to a long random text, then restart the app. Without it, any device on your network can send events and read session reports.
3. On each other machine, download `hooks/install_hooks.py` and run it. It needs only Python.

   ```
   python install_hooks.py --host <address of the app's machine> --machine laptop --token <your token>
   ```

4. Start a new Claude Code session on that machine. Ask Reachy for the status.

To undo it, run `python install_hooks.py --remove`. The script keeps a backup of `settings.json`.

### Notes to sessions on other machines

Add `--relay` to the command in step 3:

```
python install_hooks.py --host <address of the app's machine> --machine laptop --token <your token> --relay
```

This starts a small relay on that machine and sets it to start at login (on Windows; on macOS and Linux the script prints the command to add to your login items). Then you can say "send a note to the webshop session on the laptop".

How the relay works, and its limits:

- The relay asks the app for waiting notes every few seconds. The app never connects to the other machine.
- For each note, the relay runs one fixed `claude` command that sends the note text to a session. It cannot run any other command.
- The relay needs the app's token. The app refuses a relay when no token is set.
- Anyone on your network who has the token can send notes to your sessions. Keep the token private.
- Each note uses a little of your Claude plan on the machine that delivers it.

Reachy can watch sessions on other machines, report on them and send them notes. It can start tasks and continue sessions only on its own machine.

## Telegram

1. In Telegram, talk to `@BotFather` and create a bot. Put its token in `TELEGRAM_BOT_TOKEN`.
2. Send your bot one message. Put your chat id in `TELEGRAM_CHAT_ID`.
3. Send `status` to the bot at any time to get the state of all sessions.
4. Send `details <project>` for the task and the last report of a session.
5. Send `<project>: <message>` to give a new instruction to a session that Reachy started.

## Development

```
uv run --no-project --with pytest --with fastapi --with httpx python -m pytest tests -q
```

Set `PYTHONPATH=src` first. The tests need no robot and no network.

## Licence

MIT. See `LICENSE`. The Reachy Mini conversation app that this app depends on is Apache-2.0, from Pollen Robotics.
