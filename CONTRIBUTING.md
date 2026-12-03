# Contributing

Thanks for helping. Reins stays useful by staying small, so please keep that in mind.

## Ground rules

1. **No new dependencies in the core.** Everything in `reins/` is standard-library only. Features that need packages go in `plugins/` with an optional extra in `pyproject.toml`.
2. **Each module has one job.** See the module map in [docs/architecture.md](docs/architecture.md). If a change touches several modules, check whether it could live in a plugin instead.
3. **Write for small models.** Short tool descriptions, few parameters, a fixed list of choices where possible.
4. **Comment for the next human.** Mark lines people are likely to edit with `# CUSTOMIZE:`, and explain *why* a line exists, not just what it does.

## Development setup

```bash
git clone https://github.com/YOUR-USERNAME/reins && cd reins
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"    # Requirements: see README.md

python -m unittest discover -s tests -v   # no model server needed
ruff check .

python -m evals.fallback_eval --model qwen3:0.6b --runs 3   # optional: needs a model server, see docs/evals.md
```

The tests use a fake model server and a throwaway `REINS_HOME`, so they never touch your real state folder. CI runs them on Linux, macOS and Windows with Python 3.11 and 3.13.

## Trying it without a GPU

Any OpenAI-compatible server works. Small models run fine on a laptop CPU:

```bash
ollama pull qwen3:0.6b
reins --agent mini
```

## Pull requests

- One change per PR, with a test if behavior changes.
- Update `CHANGELOG.md` under "Unreleased".
- If you add a config key, document it in `docs/configuration.md`.
