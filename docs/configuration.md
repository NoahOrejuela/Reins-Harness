# Configuration reference

Reins reads one TOML file. If you don't give a path, it looks in this order:

1. `./agents.toml`
2. `~/.config/reins/agents.toml` on Linux and macOS, or `%APPDATA%\reins\agents.toml` on Windows

`reins --init` writes a starter file in the current folder, with programs suited to your OS. Use `/reload` in the chat box to re-read the file without restarting. Note that reloading clears agent memory.

## `[reins]`: harness-wide

| Key | Default | Meaning |
|---|---|---|
| `plugins` | `[]` | Plugin files (relative to this config) or installed module names to import |
| `color` | first free | This window's color: `cyan` `magenta` `yellow` `green` `blue` `red`. The `--color` flag overrides it. |
| `warm_up` | `true` | Load the model in the background at startup and when you switch agents |
| `quick_finish` | `true` | After simple actions that worked, show the result instead of asking the model for a "Done!" reply |
| `max_turns` | `20` | When history reaches this many of your messages, drop the oldest half. `0` = never. |
| `shortcuts` | `false` | Exact phrases like `open calculator` run instantly, with no model |
| `show_timing` | `true` | Show `2.1s · first token 0.8s · ~38 tok/s` in the status bar after each reply |

The speed settings are explained in [performance.md](performance.md).

## `[tools]`: tool behavior

| Key | Default | Meaning |
|---|---|---|
| `confirm` | `false` | Ask `y/N` before every tool call |
| `max_tool_rounds` | `4` | Stop a turn after this many tool rounds in a row |
| `input_timeout` | `120` | Seconds to wait while another window holds the mouse |
| `search_url` | DuckDuckGo | `{}` is replaced with the search terms |
| `fallback` | `true` | If an `[apps]` command fails, try template scripts ([fallback.md](fallback.md)) |
| `fallback_any` | `false` | Let the fallback open programs that aren't under `[apps]` |
| `rescue` | `true` | You said "open X" (X under `[apps]`) and the model didn't: open it anyway |
| `launch_check` | `0.25` | Seconds to watch a launch for an instant crash. Programs that keep running wait this long; `0` = off |
| `max_steps` | `30` | Unattended mode (experimental): steps before a run stops ([unattended.md](unattended.md)) |
| `context_steps` | `3` | Unattended mode: past steps sent in full; older ones only live in the memory block |
| `unattended_timeout` | `900` | Unattended mode: seconds before a run stops |
| `keep_runs` | `5` | Unattended mode: run logs kept, plus pinned ones |

Plugins read their own sub-table. For example, the desktop plugin reads `[tools.desktop]`:

| Key | Default | Meaning |
|---|---|---|
| `coords` | `"relative"` | `"relative"` means a 0–1000 grid (Qwen3-VL). `"pixels"` means pixels of the screenshot (Qwen2.5-VL). |
| `max_width` | `1024` | Screenshots are scaled down to this width |
| `marker` | `true` | Flash the colored `● agent · Reins N` label before clicks |
| `marker_seconds` | `0.6` | How long the marker shows |

## `[apps]`: what `open_app` may launch

```toml
[apps]
browser    = "firefox"
calculator = "gnome-calculator"
# macOS:   browser = "open -a Safari"
# Windows: browser = "cmd /c start msedge"
```

The model is given these names as a fixed list of choices, and anything else is refused. Short, obvious names work best with small models.

If a command here isn't installed or crashes at once, the [fallback launcher](fallback.md) looks for the same program another way (or an alternative, like `kcalc` for `calculator`). It never opens a name that isn't listed unless you set `fallback_any = true`.

## `[defaults]` and `[agents.<name>]`

`[defaults]` applies to every agent, and keys set on an agent override it. The table name (`helper` in `[agents.helper]`) is the agent's name.

| Key | Default | Meaning |
|---|---|---|
| `model` | **required** | Model name on your server, e.g. `qwen3:1.7b` |
| `endpoint` | `http://localhost:11434/v1` | Any OpenAI-compatible server |
| `api_key` | `"none"` | Sent as `Bearer` (local servers ignore it) |
| `system` | generic | System prompt. `{name}` becomes the agent's name. |
| `system_file` | – | Read the prompt from a file instead (relative to the config) |
| `think` | unset | Qwen3 only: `false` appends `/no_think` |
| `vision` | `false` | `true` means the model accepts screenshots |
| `tools` | all | List of tool names, or `[]` for chat only |
| `color` | window color | Text color for this agent's replies |
| *anything else* | – | Sent to the server unchanged: `temperature`, `top_p`, `top_k`, `max_tokens`, `seed`, … |

## Model servers

| Server | `endpoint` | Notes |
|---|---|---|
| Ollama | `http://localhost:11434/v1` | Tool calling works out of the box |
| llama.cpp | `http://localhost:8080/v1` | Start `llama-server` with `--jinja`. Vision also needs `--mmproj`. |
| vLLM | `http://localhost:8000/v1` | Start with `--enable-auto-tool-choice --tool-call-parser hermes` |
| LM Studio | `http://localhost:1234/v1` | Turn on the local server |

## Example: three windows, three jobs

```toml
[reins]
plugins = ["plugins/clock.py", "plugins/desktop.py"]

[agents.helper]
model = "qwen3:1.7b"
think = false
tools = ["open_app", "open_url", "web_search", "current_time"]

[agents.chat]
model = "qwen3:4b"
think = false
tools = []

[agents.pilot]
model  = "qwen3-vl:2b-instruct"
vision = true
tools  = ["look", "click", "type_text", "press_key", "scroll"]
```

```bash
reins --agent helper   # Reins 1
reins --agent chat     # Reins 2
reins --agent pilot    # Reins 3
```
