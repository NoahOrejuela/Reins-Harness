# Architecture

Reins is small on purpose. Each module has one job, and you can replace any of them without touching the rest.

## Module map

| File | Job | You'd change it to… |
|---|---|---|
| `reins/agent.py` | the `Agent` dataclass and output cleanup | add a per-agent setting |
| `reins/tools.py` | tool registry, schema building, built-in tools | change a built-in tool |
| `reins/backend.py` | one streaming HTTP call to the model server | support a non-OpenAI API |
| `reins/config.py` | read `agents.toml`, load plugins, `--init` | add a config section |
| `reins/coord.py` | coordination between Reins windows | change locking or colors |
| `reins/ui.py` | draw the chat box | build a different UI |
| `reins/commands.py` | `/slash` commands | add a command |
| `reins/fallback.py` | open a program another way when `open_app`'s command fails ([fallback.md](docs/fallback.md)) | add a launch strategy or app alias |
| `reins/scripts/` | the bash / PowerShell templates `fallback.py` runs | change how a strategy finds programs |
| `reins/unattended.py` | experimental: one task with nobody to answer, a compact memory and run logs ([unattended.md](docs/unattended.md)) | change how memory is kept or runs are logged |
| `reins/shortcuts.py` | exact phrases that skip the model (opt-in) | add a shortcut phrase |
| `reins/app.py` | main loop, tool-calling loop, CLI | change how a turn works |
| `plugins/*.py` | optional tools | add abilities |

Search the code for `# CUSTOMIZE:` to find the lines people most often edit.

## One turn

```mermaid
sequenceDiagram
    actor You
    participant App as app.py
    participant Model as model server
    participant Tool as tool / plugin
    You->>App: "open the calculator"
    App->>Model: messages + tool schemas (streamed)
    Model-->>App: tool call: open_app(calculator)
    App->>Tool: run_tool()
    Tool-->>App: "opened calculator"
    App->>Model: history + tool result
    Model-->>App: "Done! The calculator is open."
    App->>You: shown in the chat box
    Note over App: release the mouse lease, status → idle
```

A few rules keep small models on track:

- **Quick finish.** If every tool in a round is a simple action (`@tool(quick=True)`) and it worked, the results become the reply, and the second model call in the diagram above is skipped. See [performance.md](performance.md).
- **Round limit.** After `max_tool_rounds` tool rounds in a row, the turn stops. Without it, a 0.6B model can loop forever.
- **Two ways to read tool calls.** Tool calls come from the server's `tool_calls` field. If the server leaves Qwen's raw `<tool_call>{…}</tool_call>` text in the reply, Reins parses that instead.
- **Arguments get coerced.** If a tool expects `12` and gets `"12"`, Reins converts it. Unknown arguments are dropped. Tool errors go back to the model as text, so it can try again.
- **Failed turns roll back.** If the server fails or you press Ctrl-C, the half-finished turn is removed from history, so the model never sees a broken conversation.
- **Only the newest screenshot is kept.** Older ones are replaced with a short note, because small models have small context windows.

## Running several windows

Each Reins window is a separate process with its own agents and memory. The windows coordinate only through a **shared state folder**:

| OS | Folder |
|---|---|
| Linux | `~/.local/state/reins/` (or `$XDG_STATE_HOME/reins`) |
| macOS | `~/.local/state/reins/` |
| Windows | `%LOCALAPPDATA%\reins\` |
| any | `$REINS_HOME` if set (tests use this) |

```
reins/
├── instances/
│   ├── 1.json      {"n": 1, "color": "cyan", "agent": "helper", "status": "idle", ...}
│   ├── 1.lock      held by window 1 for as long as it runs
│   ├── 2.json
│   └── 2.lock
├── registry.lock   held for a moment while a new window picks its number
├── input.lock      the mouse and keyboard
├── fallback.json   what the fallback launcher learned worked, per app
├── runs/          unattended run logs, newest keep_runs kept (unattended.md)
├── input.owner     who holds input.lock (for the "waiting for …" message)
└── activity.log    one line per action, from every window
```

### The rules

**1. Every lock is an OS file lock.** Reins uses `flock` on Linux and macOS and `msvcrt.locking` on Windows. The OS drops these locks when a process exits, crashes or gets killed. There's no "stale lock" problem and nothing to clean up by hand. The test suite checks this by crashing a real process while it holds the mouse.

**2. Is a window alive? Try its lock.** To find out whether window *N* is running, Reins tries to lock `N.lock`. If that works, nobody holds it, so window *N* is gone and its files are stale. This avoids checking process IDs, which is unreliable across OSes. (On Windows, `os.kill(pid, 0)` would actually kill the process.) Stale files are only deleted while holding `registry.lock`, so a window that's just starting up can't be deleted by mistake.

**3. Numbers and colors.** A new window takes the lowest free number and the first color no live window is using: cyan, magenta, yellow, green, blue, red. After that the colors repeat. Pass `--color` or set `[reins] color` to choose one yourself. The color is used for:
- the chat box frame,
- the default color of that window's agents (unless an agent sets `color`),
- the `● agent · Reins N` marker the desktop plugin flashes before each click,
- `/peers` output.

**4. The mouse and keyboard are leased per turn, not per click.** The first input tool in a turn (`look`, `click`, `type_text` and so on) calls `require_input()`, which takes `input.lock`. The app releases it when the turn ends, whether it succeeded, failed or was interrupted. A whole turn is needed because:
- "click the search box, then type" breaks if another agent clicks in between and steals focus,
- a screenshot is only accurate until someone else moves something.

Other windows wait. Their status bar shows `waiting: Reins 1 (helper) is using them`. If they wait longer than `input_timeout` seconds (default 120), the tool returns an error to their model instead of hanging forever.

**5. Opening programs and websites needs no lock.** Each launch is its own process and doesn't depend on focus. Only tools that call `require_input()` queue up. The fallback launcher's cache (`fallback.json`) is replaced atomically, so windows can share it without a lock.

**6. One shared activity log.** Every tool call is appended as one line: `time · window · agent · call → result`. Small appends are atomic on every OS, so the windows can share the file safely. Chat text is never logged there. (Experimental unattended runs keep their own short-lived logs, which do hold the prompts; see [unattended.md](docs/unattended.md).)

### What is *not* shared

- **Conversations.** Each window's agents have their own memory, and nothing is shared between windows.
- **The model server.** All windows send requests to the same server, which handles the queue. With Ollama:
  - `OLLAMA_NUM_PARALLEL` controls how many requests run at the same time.
  - Each *different* model uses its own RAM, which is the real limit when you run many windows. Two windows using `qwen3:1.7b` share one copy of the model.

### Known limits

- **You and the agents share one physical mouse.** If you move it while an agent is working, you'll throw it off. Leave the mouse alone while it works. Pushing it into a screen corner triggers pyautogui's emergency stop.
- **Wayland.** On Wayland Linux, screenshots and synthetic input are restricted. The desktop plugin works best on X11, Windows and macOS.
- **The activity log grows forever.** Delete it whenever you like. Reins recreates it.
- **Real multi-cursor setups are out of scope.** Linux on X11 can show several cursors at once, but most apps handle it badly. Reins takes turns instead.
