# Unattended mode (experimental)

```bash
reins --unattended "open the editor, then search the web for markdown tables"
reins --runs                    # what ran, newest first
reins --runs show 1672          # one run, step by step (any unique part of its ID)
```

Unattended mode works on one task with nobody to answer questions. It's for tasks longer than a small model's context window can hold, and it logs every run so you can see afterwards what went wrong.

## How a step works

A small model can't keep a long task's whole conversation. Each step sends only:

| Part | What it holds |
|---|---|
| system prompt + unattended rules | the agent's prompt, plus "nobody is there; save what you need; call `done` when finished" |
| `TASK` + `MEM` block | everything the model knows about earlier steps |
| the last `context_steps` steps | in full (default 3) |

The MEM block is written for the model, not for people. It's as short as possible, because every token there is one the model can't spend on the task:

```
TASK: Start at item K4. Follow each item's next code ... total of all the values.
MEM s=9/25 t=386s
N: 1|item K4 = 7 2|...                           notes the model saved with note()
L: 1:read_item(K4)>item K4: value 7, next P9 ; 2:read_item(P9)>item P9: value 3, next B2 ; ...
L-folded: 4 older actions
```

- `L` is written by Reins: one line per action, `step:call(args)>result`, results cut to 40 characters, newest 10 kept.
- `N` is written by the model with `note(text)`: up to 12 notes of 120 characters, oldest dropped first.

The model also gets three tools that only exist in this mode: `note`, `done(summary)` and `give_up(reason)`.

## When a run stops

| Outcome | Why |
|---|---|
| `done` / `gave_up` | the model called `done` or `give_up` |
| `stalled` | three steps in a row without a tool call (each gets a "continue with a tool" nudge) |
| `looping` | the same tool calls three steps running |
| `max_steps` / `timeout` | `max_steps` (30) or `unattended_timeout` (900 s) reached |
| `error` | the model server failed; the error is in the log |
| `interrupted` | Ctrl-C |

The exit code is 0 for `done`, 1 for any other outcome, and 2 if it refused to start (`confirm = true`).

## Run logs

Each run gets a folder in the [shared state folder](architecture.md#running-several-windows), under `runs/<time>-<id>/`:

| File | Contents |
|---|---|
| `meta.json` | task, agent, model, settings, outcome, result, step count |
| `trace.jsonl` | every step: the **exact messages sent** (`request`), the reply and tool calls (`reply`), each tool result (`tool`), errors |
| `memory.jsonl` | the memory after each step |

**The logs are transient.** Only the newest `keep_runs` (default 5) are kept, and older ones are deleted when a new run starts. To keep one, `reins --runs pin ID` (`unpin` undoes it). Screenshots are stored as their size only.

`reins --runs show ID` turns a trace into a timeline: the size of each step's prompt, what the model said and called, results, and the notes it added. `--full` adds every message that was sent.

**Privacy:** unlike `activity.log`, which never holds chat text, these logs hold the task, the prompts and the model's replies. They stay in your state folder, only the last few are kept, and you can delete the `runs/` folder at any time.

## Safety

- With `confirm = true`, unattended mode refuses to start: it has nobody to ask, and it won't answer for you. Use a separate config with `confirm = false` for unattended runs.
- It uses the agent's normal tools and all their limits: `[apps]` only, the fallback's rules, and `http`/`https` URLs only.
- The mouse and keyboard are leased per step, like a turn, so other Reins windows can take turns between steps.

## Settings (`[tools]`)

| Key | Default | Meaning |
|---|---|---|
| `max_steps` | `30` | steps before the run stops (`--max-steps` overrides) |
| `context_steps` | `3` | past steps sent in full; older ones only live in MEM |
| `unattended_timeout` | `900` | seconds before the run stops |
| `keep_runs` | `5` | run logs kept, plus pinned ones |

## What's been tried

A test task: follow a chain of 8 items, where each names the next (so they must be read one step at a time), then report the total of their values (44). It ran with `context_steps = 1`, so every value scrolled out of the prompt.

| Model | Memory | Result |
|---|---|---|
| Qwen3 1.7B | on | `done`, total 44, 11 steps, prompt about 420 tokens every step |
| Qwen3 1.7B | off (MEM keeps only the task) | followed the chain, then lost the values: invented a code, `looping` |
| Qwen3 0.6B | on | read 3 items, then wrote `done(...)` as text instead of calling it: `stalled` |

That's three runs on one task, so treat it as a smoke test, not a benchmark.

## Known limits

- One agent per run, from the command line only (no `/unattended` command in the chat window yet).
- The MEM caps (`NOTE_CAP`, `LOG_CAP`, `RESULT_LEN` in `reins/unattended.py`) are guesses; a task with more than 10 actions to remember relies on notes.
- 0.6B often writes tool calls as plain text (`done(...)`). Reins doesn't guess at those, so the run stalls rather than ending with a possibly wrong answer.
