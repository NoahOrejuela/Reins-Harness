# Making it faster

With small local models, most of the waiting isn't the model being slow. It's:

1. **Loading** the model into memory (seconds, the first time or after it's been idle),
2. **Reading** the prompt: system prompt, tool list, history and screenshots. On a CPU this is often the slowest part,
3. **Writing** the reply.

The harness controls how often it asks the model and how much new text the model has to read, so that's where Reins saves time. Watch the status bar after each reply to measure it on your own machine:

```
└──────────────────────────────── 2.1s · first token 0.8s · ~38 tok/s ┘
```

| Part | Meaning |
|---|---|
| `2.1s` | the whole turn, tools included |
| `first token 0.8s` | how long before anything came back: mostly loading plus reading |
| `~38 tok/s` | writing speed. Counted as streamed pieces, which is one token per piece on Ollama and llama.cpp, hence the `~`. |

Turn it off with `show_timing = false`.

## Built in

All of these live under `[reins]` in `agents.toml`.

### `quick_finish = true` (on by default)

"Open the calculator" used to take two model calls: one to choose the tool, and one to write "Done!". Now, when **every** tool in a round is a simple action that worked (`open_app`, `open_url`, `web_search`), Reins shows the result itself:

```
⚙: open_app(calculator) → opened calculator
helper: Opened calculator.
```

**Gain:** roughly half the wait for action requests.
**Trade-off:** you get a plain summary instead of the model's own wording.
**Still asks the model when:** a tool fails ("unknown program"), you decline it, or any tool in the round isn't marked quick. The model then gets to explain or recover.

Plugin authors mark their own fire-and-forget tools with `@tool(quick=True)`. Never mark tools whose output the model needs to read, like `look`.

### `warm_up = true` (on by default)

When Reins starts, or you switch agents, it sends a tiny background request: the real system prompt and tool list, asking for 1 token. That loads the model into memory and lets the server cache the start of the prompt. Your first real message then only has to read what you typed.

**Gain:** removes the multi-second cold start on your first message.
**Trade-off:** the model is loaded even if you never send a message.

Ollama unloads idle models after 5 minutes. To keep them loaded longer, set `OLLAMA_KEEP_ALIVE=30m` (or `-1` for forever) in the environment the Ollama server runs in.

### `max_turns = 20` (on by default)

When an agent's history reaches 20 of your messages, the **oldest half** is dropped in one go, so the next turn starts with the newest 10.

Why half at once instead of one at a time: the server keeps a cached copy of the prompt's start and only re-reads what changed. Dropping one old message every turn would change the start *every* turn and wipe that cache every time. Dropping half at once breaks it once, then the cache holds for the next ten turns.

**Gain:** long sessions stay as fast as short ones. Small models also make **fewer mistakes** with shorter history.
**Trade-off:** the agent forgets older messages. Set `max_turns = 0` to keep everything.

Cuts always land at the start of one of your messages, so a tool call is never separated from its result.

### Smaller screenshots (desktop plugin)

`look` now scales screenshots to **1024 px** wide (it was 1280). A vision model reads an image as hundreds of small chunks, and the count grows with the image's area, so this is about a third less to read on every `look`. To change it:

```toml
[tools.desktop]
max_width = 768     # faster still; tiny buttons get harder to hit
```

### `shortcuts = false` (off by default, opt in)

With `shortcuts = true`, a message that **exactly** matches one of these runs immediately, with no model at all:

| You type | Runs |
|---|---|
| `open calculator` · `launch the browser` · `start terminal app` | `open_app`, but only if the name is in `[apps]` |
| `go to github.com` · `open example.org/page` · `visit wikipedia.org` | `open_url` |
| `search for qwen3 benchmarks` · `google cheap flights` | `web_search` |

The status bar shows `shortcut, no model · 0.0s`. The agent's history records what happened, so "close it" later still makes sense to the model.

Matching is strict: the **whole** message must fit the pattern. These all go to the model as usual:

- "open a discussion about cats" (not a program, not a website)
- "can you open calculator?" (not the whole message)
- "open photoshop" (not in `[apps]`)

**Why it's off by default:** it quietly bypasses your agent, which can be surprising. But with `qwen3:0.6b` it's both faster *and* more reliable for these commands. The patterns live in `reins/shortcuts.py` (look for `# CUSTOMIZE:`).

## Tips outside Reins

These are server settings, not harness code, but they make a big difference.

**Give each agent only the tools it needs.** Every tool description is read on every request. A chat-only agent should have `tools = []`. A launcher agent rarely needs the desktop tools.

**Keep `think = false` on Qwen3.** Reasoning mode writes hundreds of hidden tokens before every answer, and at 0.6–4B it rarely makes tool choices better.

**Use 4-bit models.** Ollama's default tags (`qwen3:1.7b`) are already Q4_K_M. On llama.cpp, pick `Q4_K_M` GGUFs. Bigger quantizations are slower on a CPU for little gain at this size.

**Speculative decoding (llama.cpp).** Let the tiny model guess ahead for the bigger one, which often speeds up writing a lot with identical output:

```bash
llama-server -m Qwen3-4B-Q4_K_M.gguf -md Qwen3-0.6B-Q4_K_M.gguf --jinja
```

**Several windows, one server.** Requests from all windows queue at the server.
- `OLLAMA_NUM_PARALLEL=2` (or more) lets them run side by side, if you have the RAM.
- Windows using the **same** model share one copy in memory. Each **different** model needs its own.
- `OLLAMA_MAX_LOADED_MODELS` caps how many models stay loaded at once.

**Two agents, one model, one window.** If two agents in the same window use the same model with *different* system prompts, switching between them changes the start of the prompt, so each switch re-reads it. Fine for occasional use. For constant back-and-forth, give each agent its own window.
