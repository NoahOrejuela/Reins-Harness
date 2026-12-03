# Fallback launcher

Small models fail to open programs in a few predictable ways:

- they send a name that's close but not listed (`calc` instead of `calculator`),
- the command under `[apps]` isn't installed on this machine (a shared config, a distro without `gnome-calculator`),
- or they never call `open_app` at all and explain how to open it instead.

`reins/fallback.py` handles all three **without asking the model to choose anything**. It's on by default and has no dependencies.

```mermaid
flowchart LR
    A["open_app: command missing,<br>crashed, or name not listed"] --> D
    B["turn ended, you said 'open X',<br>the model never called open_app"] -->|rescue| A
    D["decide: resolve the name,<br>pick candidates, last winner first"] --> R[run template scripts in order]
    R -->|exit 0| V[check the process] --> C[remember what worked] --> OK[opened X]
    R -->|10 / 20| R
    R -->|all tried, or 25 s| F["error text goes back to the model"]
```

## What it tries

**Which `[apps]` entry.** A name that isn't listed is matched in this order: a synonym (`notepad` → `editor`), the program an entry runs (`firefox` → `browser`, a common small-model mistake), a program from that entry's alias list (`kcalc` → `calculator`), then a close spelling (`calculater`). Close spellings must be very close: `terminator` is a different program and does **not** become `terminal`. If the match is listed, its own command runs first, with its arguments.

**Names to try** if that command fails: the program from your `[apps]` command (`gedit --new-window` → `gedit`, `open -a Safari` → `Safari`, `cmd /c start "" msedge` → `msedge`), then the alternatives in `ALIASES` (for `calculator` on Linux: `gnome-calculator`, `kcalc`, `galculator`, …), then the name itself. The exact program that just failed isn't run again by the same name.

**Strategies.** Each one is a template script in `reins/scripts/`:

| OS | Order |
|---|---|
| Linux | `path` (including `/snap/bin`) → `desktop` (`.desktop` entries by file name or `Name=`) → `flatpak` |
| macOS | `mac_open` (`open -a`) → `path` |
| Windows | `path` → `apppaths` (the registry key Win+R uses) → `appsfolder` (`shell:AppsFolder`, the only way to reach Store apps like Calculator) → `shortcut` (Start menu `.lnk`) |

Whatever works is saved per name in `fallback.json` in the shared state folder, so next time it's tried first. Every window shares it, and it's written atomically.

**Rescue.** When a turn ends, the model never called `open_app`, and your message was a plain "open/launch/start X" (polite forms like "could you please launch the browser for me" count), Reins calls `open_app(X)` for the model. If the model did call it and it failed, the fallback has already run, so there's no second attempt. That goes through the normal tool path, so `confirm = true`, the `⚙` transcript line and the activity log all still apply. Requests with several steps ("open the browser and go to github") or that look like websites ("open youtube.com") are left to the model. So are agents without `open_app` in their tools.

## Safety

- **Only `[apps]` names by default.** The fallback widens *how* a listed program is found, not *which* programs can be opened. Set `fallback_any = true` to let it open other installed apps by name.
- **Unlisted names only reach registered apps.** Even with `fallback_any = true`, a name that isn't under `[apps]` skips the `path` strategy and is only looked up among `.desktop` entries, Flatpaks, App Paths, the Start menu and `open -a`. A bare executable is never run by a name the model made up, because `reboot`, `shutdown` or `logoff` with no arguments do exactly what they say.
- **Names never become code.** Every candidate must match `SAFE_NAME` (letters, digits, space and `._+-`, up to 64 characters) and goes to the script as an argument, never pasted into script text. Shell metacharacters and paths are dropped before any process starts.
- Scripts are fixed files shipped with Reins; nothing is generated at run time.

## Settings (`[tools]`)

| Key | Default | Meaning |
|---|---|---|
| `fallback` | `true` | When an `[apps]` command fails, try the template scripts |
| `fallback_any` | `false` | Let the fallback open programs that aren't under `[apps]` |
| `rescue` | `true` | Open a listed program when you asked and the model didn't |
| `launch_check` | `0.25` | Seconds to watch a launch for an instant crash (a non-zero exit). `0` turns it off |

`launch_check` is a speed trade-off. A program that keeps running (most GUI apps) makes `open_app` wait the full 0.25 s before it answers; a launcher that hands off and exits 0 returns sooner. Either counts as opened. Set it to `0` if you'd rather have the speed than the crash check.

## Adding a strategy or a name

- **A strategy:** drop `name.sh` into `scripts/posix/` or `name.ps1` into `scripts/windows/`, source `_common`, take one argument, and exit `0` launched, `10` not found, `20` failed. Add `name` to `STRATEGIES`.
- **A name:** add an entry to `ALIASES` (alternatives per OS, plus an optional `proc` regex used to check that it started) and any extra words to `SYNONYMS`.

## Windows: which shell, which terminal

These are two different layers.

**The scripts run in PowerShell, not cmd.** Reins calls `pwsh` (7.x) if it's installed and Windows PowerShell 5.1 otherwise, which every Windows 10/11 has, with `-NoProfile -NonInteractive -ExecutionPolicy Bypass` and no console window. The scripts work in both. cmd can't reach `shell:AppsFolder` or the registry cleanly, has no real error handling, and its `%`, `^` and `&` rules make a model-supplied name an injection risk.

**Windows Terminal is recommended for the chat box but not required.** The fallback never opens a terminal, so this only affects how Reins looks. Windows Terminal draws the colored frame and box characters properly, and it's the default on Windows 11. The older console host (the Windows 10 default) works but looks rougher. With several windows, give each tab its window's color:

```powershell
wt -w 0 new-tab --title "Reins 1" --tabColor "#00b8d4" reins --color cyan
```

## Known limits

- The process check matches process names, which don't always match app names. The aliases carry a `proc` pattern for that, and names without one skip the check and trust the script's exit code.
- `cmd /c start <program>` (the Windows `--init` preset for the browser) exits 0 even when `start` can't find the program, and Windows shows its own error box, so the fallback never sees that failure. A plain name like `browser = "msedge"` is better: it isn't on PATH, so the direct launch fails cleanly and the `apppaths` strategy finds it.
- A full run of the ladder can take a few seconds on Windows, because each PowerShell start costs about half a second. The cache makes the second time fast.
