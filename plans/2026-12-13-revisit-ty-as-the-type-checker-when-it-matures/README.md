# Probes (in `probes.zip`) behind `contributing/type-checker-selection.md`

Scratch scripts and inputs from the 2026-12-13 comparison, kept so a later look at ty re-runs only
the probe a condition names. They are evidence, not product code: not written to pass the gate, and
deleted with the plan that owns them. Raw outputs, virtual environments, caches and the
machine-specific generated configs were left out, so each probe is rebuilt by running it.

- **`lsp/`** — a stdlib LSP client (`lsp_probe.py`, `summarize.py`) and the small projects it opens.
  It takes a JSON config naming the server command, workspace folders and file to open; the config
  files held absolute paths and were not kept, so write one per server and project.
- **`rules/`** — `run.py` and `cases/<rule>/{bad,good}`: one violating and one clean snippet per
  basedpyright rule, run through each tool. `results.txt` is the 2026-12-13 output.
- **`libs/`** — `run_cases.py` and `cases/` (the third-party typing probe), `lever/run_lever.py`
  (the per-tool levers), `probe.py` (the first 8-misuse probe) and `imports/`.
- **`monorepo/`** — `ws/` (a three-member uv workspace with differing `requires-python`), `exp.py`
  and `run_mono.py`.
- **`inherit/`** — the base and consumer scratch projects for pyrefly `extends` and ty config
  merging.
- **`invoke-stubs-probe.py`** — the `invoke-stubs` partial stub package, checked by all three tools.

Versions they ran against: basedpyright 1.40.2, ty 1.4.0, pyrefly 1.5.3, mypy 2.4.1, ruff 0.17.7.
