# Writing plugins

A plugin is a Python file of tool functions. Keep yours outside the `reins/` package, so upgrading Reins never touches them.

```toml
[reins]
plugins = ["plugins/mine.py"]   # relative to agents.toml; installed module names work too
```

## The smallest tool

```python
from reins import tool

@tool
def current_time():
    """Get the current local date and time."""
    from datetime import datetime
    return datetime.now().strftime("%A %d %B %Y, %H:%M")
```

- **Name:** the function name, which is also what you list in an agent's `tools = [...]`.
- **Description:** the docstring. Keep it to one short sentence that says *when* to use the tool. Small models pick tools by this line.
- **Return value:** a string, which goes straight back to the model.
- **Errors:** raise any exception and the model receives `error: <message>`, so it can try again.
- **Fire-and-forget actions:** use `@tool(quick=True)` for tools that just *do* something (launch, open, play). When every tool in a round is quick and succeeds, Reins shows the result and skips the model's follow-up reply, which roughly halves the wait (see [performance.md](performance.md)). Don't use it for tools whose output the model must read, like a screenshot or a file's contents.

## Parameters

```python
from typing import Annotated

@tool
def set_volume(level: Annotated[int, "volume from 0 to 100"], mute: bool = False):
    """Change the computer's volume."""
```

| You write | The model sees |
|---|---|
| `str`, `int`, `float`, `bool` | `string`, `integer`, `number`, `boolean` |
| `Annotated[T, "text"]` | a description of that parameter |
| `Annotated[T, "text", fn]` | `fn()` adds schema extras when the tool list is built, e.g. `{"enum": [...]}` |
| a default value | the parameter becomes optional |

Small models often send `"12"` instead of `12`, so Reins converts arguments to the types you declared.

## Returning images

```python
from reins import ToolResult

@tool
def look():
    """Take a screenshot."""
    png_bytes = ...
    return ToolResult("screenshot taken", [png_bytes])
```

Agents with `vision = true` receive the image. Other agents get the text plus a note that the image wasn't shown. Only the newest image is kept in history.

## Using the mouse or keyboard: always call `require_input()`

```python
from reins import tool, require_input

@tool
def click(x: int, y: int):
    """Click somewhere on the screen."""
    require_input()          # waits for other Reins windows to finish their turn
    ...
```

`require_input()` takes the shared mouse and keyboard lease for the rest of this agent's turn. The app releases it automatically when the turn ends. Call it at the top of any tool that reads the screen, moves the mouse or types. If you leave it out, two windows can end up controlling the mouse at the same time. See [architecture.md](architecture.md#running-several-windows) for why the lease covers a whole turn.

## Knowing who's acting: `CONTEXT`

```python
from reins import CONTEXT
CONTEXT["agent"]      # "pilot"
CONTEXT["instance"]   # 3, the window number
CONTEXT["color"]      # "yellow", the window color (reins.coord.hex_color() gives "#ffd600")
```

Use it to label anything you show on screen, so people can tell which agent did it.

## Plugin settings

Read your own sub-table of `[tools]`:

```python
from reins import SETTINGS
speed = SETTINGS.get("mine", {}).get("speed", 1.0)   # from [tools.mine] speed = 2.0
```

## Optional dependencies

If your plugin needs a package, raise a helpful `ImportError` at import time. Reins turns it into a clear startup message instead of a traceback:

```python
try:
    import pyautogui
except ImportError as e:
    raise ImportError('needs pyautogui:  pip install "reins[desktop]"') from e
```

## The desktop plugin (experimental)

`plugins/desktop.py` gives a vision model five tools: `look`, `click`, `type_text`, `press_key` and `scroll`.

```bash
pip install -e ".[desktop]"     # pyautogui + Pillow
ollama pull qwen3-vl:2b-instruct
```

```toml
[reins]
plugins = ["plugins/desktop.py"]

[tools]
confirm = true                  # recommended while you try it out

[agents.pilot]
model  = "qwen3-vl:2b-instruct"
vision = true
tools  = ["look", "click", "type_text", "press_key", "scroll"]
system = "You are Pilot. Call look to see the screen, then click and type to finish the task. Look again to check your work."
```

The README's [Requirements](../README.md#optional-only-for-the-desktop-plugin-mouse-and-screen) section lists everything this needs, including the macOS permissions and the Linux X11 session.

Things to know:

- **Realistic expectations.** Even GUI models trained for this finish fewer than half of real desktop tasks at 2–4B. Treat the plugin as a fun experiment, not an autopilot.
- **Emergency stop.** Push the mouse into any screen corner (pyautogui's fail-safe).
- **The marker.** Before each click, a label in the window's color (e.g. `● pilot · Reins 3`) flashes next to the target. It needs tkinter. On Linux, install `python3-tk`. Without it, the plugin still works but shows no marker.
- **Coordinates.** Qwen3-VL answers on a 0–1000 grid, which is the default (`coords = "relative"`). For Qwen2.5-VL, set `[tools.desktop] coords = "pixels"`.
