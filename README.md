<div align="center">

# [🐴] Reins

**A tiny harness that turns small local models into desktop assistants.**

Chat with Qwen3 0.6B–4B in your terminal. Ask it to open programs, open websites and search the web.
Run several windows at once and they take turns with the mouse instead of fighting over it.

<!-- Replace YOUR-USERNAME after you push the repo -->
[![CI](https://github.com/NoahOrejuela/reins/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR-USERNAME/reins/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)

</div>

```
┌─ Reins 1 · helper (qwen3:1.7b) ───────────────────────────────────────────┐
│ you: open the calculator and look up the weather in new brunswick         │
│                                                                           │
│ ⚙: open_app(calculator) → opened calculator                              ]|
│ ⚙: web_search(weather new brunswick) → searched the web for weather ...  ]|
│ helper: Opened calculator. Searched the web for weather new brunswick.    │
│                                                                           │
└───────────────────── 1.4s · first token 0.9s · ~41 tok/s · 1 other window ┘
› _
```

## Why Reins

- **Tiny.** About 1,000 lines of plain Python, standard library only. You can read it in one sitting.
- **Built for small models.** Hides Qwen3's reasoning blocks, fixes common tool-call mistakes, stops runaway tool loops and keeps prompts short.
- **Fast where it counts.** Simple actions finish in one model call, the model loads while you type your first message, history stays short, and exact commands like `open calculator` can skip the model entirely. A live `2.1s · ~38 tok/s` readout shows the speed. → [Making it faster](docs/performance.md)
- **Safe by default.** The model can only launch programs you list. Websites must be `http` or `https`. You can turn on "ask before every action".
- **Several windows at once.** Each Reins window gets its own number and color. They share a mouse/keyboard lock, a list of who's running and an activity log. → [How windows coordinate](docs/architecture.md#running-several-windows)
- **Easy to extend.** A new tool is one Python function in a plugin file. Look for `# CUSTOMIZE:` comments in the code for the usual places to change.

## Requirements

### Required

| What | Version | Get it | Check it |
|---|---|---|---|
| **Python** | 3.11 or newer | [python.org](https://www.python.org/downloads/), or your package manager | `python --version` |
| **pip** | comes with Python | – | `pip --version` |
| **git** | any | [git-scm.com](https://git-scm.com/downloads) | `git --version` |
| **A model server** | Ollama is the easiest | [ollama.com/download](https://ollama.com/download) | `ollama --version` |
| **A model** | ~1.4 GB of disk for the default | `ollama pull qwen3:1.7b` | `ollama list` |
| **A terminal with ANSI colors** | – | Linux and macOS terminals work. On Windows, use [Windows Terminal](https://aka.ms/terminal) rather than the old `cmd` window. | – |

Hardware: any 64-bit computer with **8 GB of RAM** runs `qwen3:1.7b` on the CPU, and you don't need a GPU. Every *different* model you run at the same time needs its own RAM. See [Picking a model](#picking-a-model).

The Reins core has **no Python dependencies**: `pip install -e .` installs nothing else.

> **"externally-managed-environment" error from pip?** Newer Debian, Ubuntu and Fedora block system-wide installs. Install into a virtual environment instead:
> `python3 -m venv .venv && source .venv/bin/activate` (Windows: `.venv\Scripts\activate`), then `pip install -e .`

<details>
<summary><b>Using llama.cpp, vLLM or LM Studio instead of Ollama</b></summary>

Any server with an OpenAI-compatible `/v1/chat/completions` endpoint and tool calling works. Set `endpoint` in `agents.toml`:

| Server | Start it with | `endpoint` |
|---|---|---|
| llama.cpp | `llama-server -m model.gguf --jinja` (`--jinja` is needed for tool calls) | `http://localhost:8080/v1` |
| vLLM | `vllm serve <model> --enable-auto-tool-choice --tool-call-parser hermes` | `http://localhost:8000/v1` |
| LM Studio | turn on the local server in the app | `http://localhost:1234/v1` |

</details>

### Platform support

| | Chat + tools | Several windows | Desktop plugin |
|---|---|---|---|
| **Linux** | ✅ | ✅ | ✅ on X11 (Wayland blocks it) |
| **Windows 10/11** | ✅ | ✅ | ✅ |
| **macOS** | ✅ | ✅ | ✅ after granting permissions (below) |

CI runs the full test suite on all three on every push. Windows-specific notes:
- Use **Windows Terminal** (preinstalled on Windows 11) for colors and the box frame.
- `[apps]` commands look like `calculator = "calc"` or `browser = "cmd /c start msedge"`. `reins --init` fills these in for you.
- Shared state lives in `%LOCALAPPDATA%\reins\`.

### Optional: only for the desktop plugin (mouse and screen)

| What | Why | Install |
|---|---|---|
| **pyautogui + Pillow** | screenshots, clicking, typing | `pip install -e ".[desktop]"` |
| **A vision model** | to see the screen | `ollama pull qwen3-vl:2b-instruct` (needs **Ollama 0.12.7+**) |
| **tkinter** | the colored "which agent is clicking" label | Comes with Python on Windows and macOS. Linux: `sudo apt install python3-tk` (Debian/Ubuntu) or `sudo dnf install python3-tkinter` (Fedora). Without it, the plugin still works but shows no label. |
| **macOS permissions** | allow mouse control and screenshots | System Settings → Privacy & Security → **Accessibility** and **Screen Recording** → turn on your terminal app |
| **Linux on X11** | Wayland blocks screenshots and simulated input | Choose an "Xorg" / "X11" session at the login screen. Check with `echo $XDG_SESSION_TYPE`. |

### Optional: for contributing

`pip install -e ".[dev]"` installs **ruff** for linting. The tests use only the standard library.

## Quick start

```bash
# 1. Get a model server and a model (see Requirements above)
ollama pull qwen3:1.7b

# 2. Install Reins
git clone https://github.com/YOUR-USERNAME/reins && cd reins
pip install -e .

# 3. Make a config with programs for your OS, then go
reins --init        # writes ./agents.toml; check the [apps] section
reins
```

No install? `python -m reins` works from the repo folder.

## Using it

| Type this | What happens |
|---|---|
| `open the browser` | the agent calls `open_app` |
| `go to github.com` | `open_url` |
| `search for qwen3 benchmarks` | `web_search` |
| `@mini what's 12 × 9?` | sends one message to another agent |
| `@mini` | switches to that agent |
| `/peers` | lists every Reins window on this computer |
| `/log` | shows recent actions from all windows |
| `/help` | lists all commands: `/use` `/agents` `/tools` `/system` `/reset` `/clear` `/reload` `/quit` |
| `Ctrl-C` | stops a reply mid-stream |

## Several windows at once

Open as many terminals as you like:

```bash
reins --agent helper     # Reins 1, cyan
reins --agent mini       # Reins 2, magenta
reins --agent pilot      # Reins 3, yellow (sees the screen, uses the mouse)
```

```mermaid
flowchart LR
    subgraph W1["Reins 1 · cyan"]
        A1[helper]
    end
    subgraph W2["Reins 2 · magenta"]
        A2[mini]
    end
    subgraph W3["Reins 3 · yellow"]
        A3[pilot]
    end
    S[("shared state folder<br/>who's running · mouse lock · activity log")]
    M["model server<br/>(Ollama / llama.cpp)"]
    W1 & W2 & W3 <--> S
    W1 & W2 & W3 --> M
```

What keeps them from clashing:

| Shared thing | Rule |
|---|---|
| **Mouse and keyboard** | One window at a time, for a **whole turn**. "Click the box, then type" can't get split up by another agent. The others show `waiting: Reins 1 (helper) is using them`. |
| **Window identity** | Each window takes the lowest free number and the first unused color. Its frame and its on-screen mouse marker use that color. |
| **Crashes** | Every lock is an OS file lock that's dropped automatically when a process dies. A crashed window can't freeze the mouse. |
| **Who did what** | Every tool call from every window goes to one shared activity log (`/log`). Only actions are logged, never chat. |
| **Opening apps and websites** | No lock needed. Each launch is independent. |

The full design, edge cases and limits are in [docs/architecture.md](docs/architecture.md).

## Configuration

Everything lives in `agents.toml`. Here's the short version:

```toml
[reins]
plugins = ["plugins/clock.py"]   # extra tools

[apps]                            # the ONLY programs open_app may launch
browser    = "firefox"
calculator = "gnome-calculator"

[agents.helper]                   # the table name is the agent's name
model  = "qwen3:1.7b"
think  = false                    # Qwen3: skip reasoning (faster at this size)
system = "You are {name}, a desktop assistant..."
top_k  = 20                       # unknown keys go straight to the model server
```

The full reference is in [docs/configuration.md](docs/configuration.md).

## Picking a model

| Model | Good for | Notes |
|---|---|---|
| `qwen3:0.6b` | quick chat on very weak hardware | often misses or garbles tool calls |
| **`qwen3:1.7b`** | **the default: chat plus tools** | best balance on a laptop CPU |
| `qwen3:4b` / `qwen2.5:3b` | more reliable tool use | slower |
| `qwen3-vl:2b-instruct` / `4b-instruct` | the desktop plugin (sees the screen) | experimental; needs Ollama 0.12.7+ |

## Plugins

```python
# plugins/hello.py
from typing import Annotated
from reins import tool

@tool
def greet(name: Annotated[str, "who to greet"]):
    """Say hello to someone."""
    return f"hello {name}!"
```

Add it to `plugins = [...]` and the model can call it. The docstring and type hints become the tool description the model reads. Two plugins come in the box:

- **`plugins/clock.py`**: tells the model the date and time. Small models don't know it.
- **`plugins/desktop.py`** *(experimental)*: lets a vision model take screenshots, click, type, press keys and scroll. It holds the shared mouse lock for each turn and flashes a colored `● pilot · Reins 3` marker before every click. Needs `pip install -e ".[desktop]"`. Your emergency stop is pushing the mouse into a screen corner.

More is in [docs/plugins.md](docs/plugins.md).

## Docs

- [Architecture and multi-window design](docs/architecture.md)
- [Making it faster](docs/performance.md)
- [Configuration reference](docs/configuration.md)
- [Writing plugins](docs/plugins.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## License

MIT. See [LICENSE](LICENSE).
