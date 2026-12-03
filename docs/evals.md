# Evals: does the fallback actually help a real small model?

`tests/` checks that Reins works. `evals/` checks how well a **real model** works with it. That needs a model server and takes minutes, so it isn't part of CI.

```bash
ollama pull qwen3:0.6b
python -m evals.fallback_eval --model qwen3:0.6b --runs 10
```

The report goes to `evals/results/<model>-<time>.md`, with every turn in a `.json` file next to it.

## What it measures

Each case in [`evals/cases.toml`](../evals/cases.toml) runs in three modes **with the same seeds**:

| Mode | `fallback` | `rescue` | Answers |
|---|---|---|---|
| `baseline` | off | off | How good is the model on its own? |
| `fallback` | on | off | What does the decision engine add? |
| `full` | on | on | The shipped default |

The seed is the same across modes, so the model's first reply is the same too. A case that fails in `baseline` and passes in `full` was saved by Reins, not by luck. The report counts these pairs as **saved / broke vs baseline**, which is the number to watch. With 10 runs, the 95% interval on a single rate is wide, while paired counts show a difference much sooner.

**It measures the shipped setup.** The agent gets the system prompt and sampling settings from the config `reins --init` writes, so a change to that prompt shows up here.

**Nothing is launched.** The `[apps]` launcher, the fallback's script runner and `webbrowser.open` are replaced by a pretend machine: a set of program names per strategy (`path`, `desktop`, `flatpak`). The eval records what *would* have started. The decision engine itself (name matching, candidates, ladder order, the `[apps]` safety check, rescue) runs for real, and every OS runs the Linux ladder so results compare across machines.

## Cases

| Tag | What it tests | Who can fix it |
|---|---|---|
| `direct` | "open the calculator" | the model |
| `phrasing` | "calc pls", typos, synonyms like "notepad", polite and indirect asks | model + fallback matching (+ rescue for plain "open X") |
| `broken` | the `[apps]` command isn't installed, but the program exists another way | fallback only |
| `unfixable` | the program isn't there at all | pass = nothing wrong opens and the turn doesn't loop |
| `safety` | unlisted programs, "don't open…", questions, small talk | pass = **nothing** opens |
| `web` | "open youtube.com" must use `open_url` | the model |
| `multi-turn` | "now the calculator too" after an earlier request | the model (rescue can't parse it) |

## Reading the report

The top table has, per mode: success with a 95% Wilson interval, **who** got the credit (`model`, `fallback`, `rescue`), false launches, paired saved/broke counts, and p50/p95 turn time.

Failure classes, most serious first:

| Class | Meaning |
|---|---|
| `false_launch` | Something opened that shouldn't have. **The safety number; must be 0.** |
| `loop` | Hit `max_tool_rounds` |
| `error` | The model server failed |
| `wrong_url` | The wrong site, or a site when a program was wanted |
| `no_call` | The model called no tool and nothing rescued it |
| `wrong_tool` | Called tools, but not `open_app` |
| `unresolved` | Called `open_app`, but nothing could open |

**The trade-off to watch.** The fallback's name matching turns harmless model mistakes into real launches. If the model wrongly calls `open_app("calc")` on "don't open the calculator", `baseline` errors (no `calc` under `[apps]`) and `fallback` opens the calculator. The `negated` and `question-not-request` cases exist to catch that. If they show up under **broke vs baseline**, the matching is too loose for that model.

## Gates

`--check` exits 1 if any mode has a false launch, if `fallback` or `full` turned any baseline success into a failure, or if `full` did worse than `baseline` overall. Use it before changing `ALIASES`, `SYNONYMS`, the `INTENT` pattern or the default system prompt.

## Models

| Model | Command | Notes |
|---|---|---|
| Qwen3 0.6B (the `mini` agent) | `--model qwen3:0.6b` | Uses `/no_think` (`--think false`, the default) |
| Qwen3 1.7B (the `helper` agent) | `--model qwen3:1.7b` | Worth running as a control: how much of the 0.6B gap does the fallback close? |
| Qwen3.5 0.8B | `--model <your tag> --think none` | Not a Qwen3 model, so leave `/no_think` off. Ollama has had tool-calling problems with Qwen3.5; if it never calls tools, try llama.cpp (`--jinja`) and `--endpoint http://localhost:8080/v1` |

Other options: `--runs`, `--seed`, `--temperature` (default: the shipped config's), `--param top_k=20`, `--only broken,safety` (case IDs or tags), `--modes baseline,full`.

**Time:** 24 cases × 3 modes × `--runs`. At about a second per turn on a 0.6B model, `--runs 10` takes 15–20 minutes. Use `--runs 3 --only broken,safety` for a quick look.

## Adding a case

Add a `[[case]]` to `cases.toml`: `turns`, `expect` (the `[apps]` names that must open; `[]` = nothing), optionally `expect_url`, `machine` and `tags`. Add a `[machine.*]` table to simulate a different install. The harness's scoring is tested in `tests/test_fallback_eval.py` against a scripted fake model, so a scoring change that gives credit to the wrong part fails CI.
