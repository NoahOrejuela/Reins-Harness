"""Reading agents.toml: settings, plugins, and the agents themselves."""
import importlib
import importlib.util
import os
import sys
import tomllib
from dataclasses import fields
from importlib import resources
from pathlib import Path

from .agent import Agent
from .tools import DEFAULT_SETTINGS, SETTINGS, TOOLS


class ConfigError(Exception):
    """A problem in the config file, explained for humans."""


def default_config_paths():
    """Where `reins` looks when no config path is given, in order."""
    if os.name == "nt":
        user = Path(os.environ.get("APPDATA", Path.home())) / "reins" / "agents.toml"
    else:
        user = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "reins" / "agents.toml"
    return [Path("agents.toml"), user]


def find_config(path=None):
    if path:
        return Path(path)
    for candidate in default_config_paths():
        if candidate.exists():
            return candidate
    raise ConfigError("no agents.toml found. Create one with:  reins --init")


# CUSTOMIZE: starter programs written by `reins --init`, per operating system.
APP_PRESETS = {
    "linux": {"browser": "firefox", "terminal": "gnome-terminal", "files": "nautilus",
              "calculator": "gnome-calculator", "editor": "gedit"},
    "darwin": {"browser": "open -a Safari", "terminal": "open -a Terminal", "files": "open -a Finder",
               "calculator": "open -a Calculator", "editor": "open -a TextEdit"},
    "win32": {"browser": "cmd /c start msedge", "terminal": "cmd /c start cmd", "files": "explorer",
              "calculator": "calc", "editor": "notepad"},
}


def init_config(dest="agents.toml"):
    """Write a starter config with programs that exist on this OS."""
    dest = Path(dest)
    if dest.exists():
        raise ConfigError(f"{dest} already exists; not overwriting it")
    apps = APP_PRESETS.get(sys.platform, APP_PRESETS["linux"])
    block = "\n".join(f'{name:<10} = "{cmd}"' for name, cmd in apps.items())
    text = (resources.files("reins") / "default_config.toml").read_text(encoding="utf-8")
    dest.write_text(text.replace("# @apps", block), encoding="utf-8")
    return dest


def load_plugins(names, base):
    """Import plugin files (paths relative to the config) or installed modules."""
    for name in names:
        try:
            if name.endswith(".py"):
                path = (base / name).resolve()
                spec = importlib.util.spec_from_file_location(f"reins_plugin_{path.stem}", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            elif name in sys.modules:
                importlib.reload(sys.modules[name])
            else:
                importlib.import_module(name)
        except Exception as e:
            raise ConfigError(f"plugin {name!r} failed to load: {e}") from e


def load_config(path):
    """Read the config into SETTINGS and return {name: Agent}."""
    path = Path(path)
    try:
        with open(path, "rb") as f:
            cfg = tomllib.load(f)
    except OSError as e:
        raise ConfigError(f"can't read {path}: {e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from e

    SETTINGS.clear()                         # start fresh so /reload forgets removed settings
    SETTINGS.update(DEFAULT_SETTINGS)
    SETTINGS.update(cfg.get("reins", {}))
    SETTINGS.update(cfg.get("tools", {}))
    SETTINGS["apps"] = {k.lower(): v for k, v in cfg.get("apps", {}).items()}
    load_plugins(SETTINGS.get("plugins", []), path.parent)

    known = {f.name for f in fields(Agent)} - {"params", "history"}
    agents = {}
    for key, spec in cfg.get("agents", {}).items():
        merged = {**cfg.get("defaults", {}), "name": key, **spec}
        if "system_file" in merged:          # long prompts can live in their own file
            try:
                merged["system"] = (path.parent / merged.pop("system_file")).read_text(encoding="utf-8").strip()
            except OSError as e:
                raise ConfigError(f"agent '{key}': {e}") from e
        if "system" in merged:               # {name} in a prompt becomes the agent's name
            merged["system"] = merged["system"].replace("{name}", merged["name"].capitalize())
        args = {k: v for k, v in merged.items() if k in known}
        args["params"] = {k: v for k, v in merged.items() if k not in known}
        if "model" not in args:
            raise ConfigError(f"agent '{key}' has no model")
        agent = Agent(**args)
        if bad := set(agent.tools or []) - set(TOOLS):
            raise ConfigError(f"agent '{key}': unknown tools {sorted(bad)}. Known: {sorted(TOOLS)}")
        agents[agent.name] = agent
    if not agents:
        raise ConfigError(f"no [agents.*] tables found in {path}")
    return agents
