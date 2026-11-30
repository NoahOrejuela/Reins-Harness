"""EXPERIMENTAL: let a vision agent see the screen and use the mouse and keyboard.

Setup:
    pip install "reins[desktop]"              # pyautogui + Pillow
    # agents.toml
    [reins]
    plugins = ["plugins/desktop.py"]
    [agents.pilot]
    model  = "qwen3-vl:2b-instruct"
    vision = true

How it stays out of other windows' way:
    Every tool here calls require_input() first. The first call in a turn takes
    the shared mouse/keyboard lease, so other Reins windows wait until this
    agent's whole turn is over (see reins/coord.py). Before each click, a small
    marker in this window's color shows which agent is about to act.

Safety:
    pyautogui's fail-safe is on: slam your mouse into a screen corner to abort.
    Consider confirm = true under [tools] while you try this out.
"""
import importlib.util
import io
import sys
import time
import types
from typing import Annotated

from reins import CONTEXT, SETTINGS, ToolResult, require_input, tool
from reins.coord import hex_color

# pyautogui imports `mouseinfo`, which calls sys.exit() on Linux when tkinter
# is missing - that would close Reins. Give it a harmless stand-in instead.
if importlib.util.find_spec("tkinter") is None:
    sys.modules.setdefault("mouseinfo", types.ModuleType("mouseinfo"))

try:
    import pyautogui
except ImportError as e:
    raise ImportError('the desktop plugin needs pyautogui:  pip install "reins[desktop]"') from e
except Exception as e:                    # e.g. no display to connect to
    raise ImportError(f"the desktop plugin can't reach the screen: {e}") from e

pyautogui.FAILSAFE = True      # mouse into a corner = emergency stop
pyautogui.PAUSE = 0.05         # small gap between actions so apps can keep up


def opt(key, default):
    """Settings from [tools.desktop] in agents.toml."""
    # CUSTOMIZE: max_width, coords, marker, marker_seconds
    return SETTINGS.get("desktop", {}).get(key, default)


# Coordinates. Qwen3-VL answers in a 0-1000 grid over the image ("relative"),
# Qwen2.5-VL answers in pixels of the image it was shown ("pixels").
_shot = {"w": 0, "h": 0}       # size of the last screenshot sent to the model


def to_screen(x, y):
    sw, sh = pyautogui.size()
    if opt("coords", "relative") == "relative":
        return round(x / 1000 * sw), round(y / 1000 * sh)
    w, h = _shot["w"] or sw, _shot["h"] or sh
    return round(x * sw / w), round(y * sh / h)


def coord_help():
    if opt("coords", "relative") == "relative":
        return "Give positions on a 0-1000 grid: (0,0) is top-left, (1000,1000) is bottom-right."
    return "Give positions in pixels of this screenshot."


def show_marker(x, y):
    """Flash '● agent · Reins N' in this window's color next to (x, y)."""
    if not opt("marker", True):
        return
    try:
        import tkinter as tk
        root = tk.Tk()
        root.overrideredirect(True)                       # no title bar
        root.attributes("-topmost", True)
        label = f"● {CONTEXT['agent']} · Reins {CONTEXT['instance']}"
        tk.Label(root, text=label, bg=hex_color(CONTEXT["color"]), fg="black",
                 font=("TkDefaultFont", 10, "bold"), padx=6, pady=2).pack()
        root.geometry(f"+{x + 16}+{y + 16}")              # offset so it never covers the target
        root.update()
        time.sleep(opt("marker_seconds", 0.6))
        root.destroy()
    except Exception:
        pass                                              # no tkinter or no display: just skip it


# ── tools ───────────────────────────────────────────────────────────────────
@tool
def look():
    """Take a screenshot so you can see the screen. Do this before clicking."""
    require_input()
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()           # Windows, macOS, and Linux on X11
    except Exception:
        img = pyautogui.screenshot()     # fallback (Wayland needs gnome-screenshot)
    img = img.convert("RGB")
    max_w = opt("max_width", 1024)                        # smaller = fewer image tokens = faster
    if img.width > max_w:
        img = img.resize((max_w, round(img.height * max_w / img.width)))
    _shot.update(w=img.width, h=img.height)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return ToolResult(f"screenshot taken ({img.width}x{img.height}). {coord_help()}", [buf.getvalue()])


@tool
def click(x: Annotated[int, "horizontal position"], y: Annotated[int, "vertical position"],
          button: Annotated[str, "left, right, or double"] = "left"):
    """Click somewhere on the screen."""
    require_input()
    sx, sy = to_screen(x, y)
    show_marker(sx, sy)
    if button == "double":
        pyautogui.doubleClick(sx, sy)
    else:
        pyautogui.click(sx, sy, button="right" if button == "right" else "left")
    return f"{button}-clicked at screen ({sx}, {sy})"


@tool
def type_text(text: Annotated[str, "the text to type"]):
    """Type text into whatever is focused. Click the right box first."""
    require_input()
    pyautogui.write(text, interval=0.02)
    return f"typed {len(text)} characters"


@tool
def press_key(keys: Annotated[str, "a key or combo, e.g. enter, tab, ctrl+c, alt+tab"]):
    """Press a key or a key combination."""
    require_input()
    combo = [k.strip().lower() for k in keys.split("+") if k.strip()]
    if bad := [k for k in combo if k not in pyautogui.KEYBOARD_KEYS]:
        return f"error: unknown key(s) {bad}"
    pyautogui.hotkey(*combo)
    return f"pressed {keys}"


@tool
def scroll(amount: Annotated[int, "positive scrolls up, negative scrolls down"]):
    """Scroll the mouse wheel where the mouse is."""
    require_input()
    pyautogui.scroll(amount)
    return f"scrolled {amount}"
