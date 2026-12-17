# Changelog

## Unreleased

### Experimental (see docs/unattended.md)
- **Unattended mode:** `reins --unattended "task"` works with nobody to answer. Each step sends the system prompt, a compact memory block (the model's `note()`s and one line per past action) and only the last `context_steps` steps, so tasks can outrun a small context window. Stops on `done`/`give_up`, stalls, loops, `max_steps` or `unattended_timeout`; refuses to start with `confirm = true`.
- **Run logs:** every unattended run writes the exact prompts, replies, tool results and memory per step to `runs/` in the state folder. Only the newest `keep_runs` (5) are kept, plus pinned ones. `reins --runs`, `--runs show ID [--full]`, `--runs pin ID`.

### Added
- **CI** (`.github/workflows/ci.yml`): tests and ruff on Linux, macOS and Windows with Python 3.11 and 3.13, on every push to `main` and every pull request.

### Fixed (found by running real Qwen3 models through the evals)
- `open_app` offers `"other"`: asked for an unlisted program (steam, vlc), models picked the closest listed one and opened it. `"other"` opens nothing and tells the model to say so; if the message names a listed program another way ("start notepad"), that one opens.
- Tool calls that llama.cpp returns in `reasoning_content` (Qwen3 writing the call inside `<think>`) were dropped; they're now used.
- Quick finish no longer ends the turn after the first simple action when the message asks for more ("open the browser and go to github.com").

### Added (see docs/fallback.md)
- **Fallback launcher** (`fallback`, on): when an `[apps]` command isn't installed, crashes at once, or the model sends a near-miss name like `calc`, Reins tries bash/PowerShell template scripts (PATH, `.desktop`, Flatpak, App Paths, `shell:AppsFolder`, Start menu) and remembers what worked. Only `[apps]` names unless `fallback_any = true`, and unlisted names only ever reach registered apps, never a bare executable on PATH.
- **Rescue** (`rescue`, on): "open X" for a listed program, and the model chatted instead of calling `open_app`: Reins calls it.
- **`launch_check`** (0.25 s): a launch that exits non-zero right away now counts as a failure instead of "opened". Programs that keep running now take 0.25 s longer to report; `0` turns it off.
- `open_app` accepts near-miss names (`calc`, `firefox`, `calculater`) and maps them to the `[apps]` entry when `fallback` is on.
- **`evals/`** (see docs/evals.md): `python -m evals.fallback_eval --model qwen3:0.6b` runs a real model through 24 cases in baseline / fallback / full modes with paired seeds, on a simulated machine (nothing launches), and reports who gets the credit, false launches and saved/broke counts. `--check` gates on false launches and regressions.

## 0.4.0: speed

### Added (see docs/performance.md)
- **`quick_finish`** (on): after simple actions that worked, show the result instead of making a second model call. Plugins opt in with `@tool(quick=True)`.
- **`warm_up`** (on): load the model and cache the system prompt and tools in the background at startup and on agent switch.
- **`max_turns`** (on, 20): drop the oldest half of history at once, which keeps the server's prompt cache working.
- **`shortcuts`** (opt-in): exact phrases like `open calculator` run with no model. The patterns are in `reins/shortcuts.py`.
- **`show_timing`** (on): status bar readout, e.g. `2.1s · first token 0.8s · ~38 tok/s`.
- Desktop plugin: screenshots default to 1024 px wide (was 1280).

## 0.3.0: several windows, plugins and a proper package

### Added
- **Multi-window coordination.** Windows share a state folder that tracks who's running, with crash-safe OS file locks.
- **A shared mouse/keyboard lease.** One window at a time, held for a whole agent turn (`require_input()`).
- **Window numbers and colors.** Each window gets a unique number and color, used for the frame, agent text and the desktop plugin's marker.
- **`/peers` and `/log`.** List running windows and see recent actions from all of them.
- **Plugins.** `[reins] plugins = [...]` loads tool files or modules.
- **Images in tool results.** `ToolResult` carries images; agents with `vision = true` get them, and only the newest is kept.
- **`plugins/desktop.py`** (experimental): screenshots, click, type, keys and scroll, with an on-screen agent marker.
- **`plugins/clock.py`**: the current date and time.
- **CLI.** `reins --init`, `--agent`, `--color`, `--version`, and `python -m reins`.
- **Typed tool parameters.** `int`, `float` and `bool` are supported, optional parameters work, and arguments are converted to the declared type.
- Tests, CI (Linux/macOS/Windows) and docs.

### Changed
- Split the single file into the `reins/` package.
- `/reload` now resets settings that were removed from the config.
- A broken config or plugin gives a one-line error instead of a traceback.

## 0.2.0: tools
- `open_app` (programs from an allowed list only), `open_url` and `web_search`.
- Streams tool calls and falls back to Qwen's `<tool_call>` text format.
- Optional `confirm` before each action, and a limit on tool rounds.

## 0.1.0: first version (as "tinyharness")
- A chat box in the terminal, several agents set up in TOML, streaming and Qwen3 `/no_think`.
