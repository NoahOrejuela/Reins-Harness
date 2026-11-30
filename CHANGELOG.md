# Changelog

## Unreleased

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
