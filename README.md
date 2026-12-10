# SleepBrain v0.10: Persistent Self-Compiling Agent Engine ("Code-Compiling Sleep")

## Why We Built This
Most persistent agents in late 2026 "dream" by tidying up **written English notes** — which Epoch AI's December 7, 2026 EBR-bench report showed hits a hard ceiling on **procedural, multi-step work**.

**SleepBrain** goes one level deeper in a single installable Python package (`pip install -e .`):
1. **Verify-First Sandbox & Immutable-Test Gate (`v4`, `v8.0`, `v10.0`):** Eliminates false world-model rules, repeat loops, schema-breaking shortcuts, unsafe AST ops (`ASTSafetyGate`), and any patch attempting to alter `tests/` or `pyproject.toml`.
2. **Executable Code-Compiling Sleep (`v5–v10`):** Replays winning traces offline during Sleep, compiles recurring workflows into stacked Depth-2 & Depth-3 Python tools, and **tag-free distills (`ASTDiffDistiller`) real bug-fix diffs into rename-verified cross-repo Python skills**.
3. **Progressive Disclosure Routing (`v9.5–v10.0`):** Domain-agnostic `DreamConsolidator` (`sleepbrain/dreamer.py`), `SkillRouter`, and `RepoSkillRouter` surface only the Sleep-synthesized tools needed for the current bug or failing `pytest` traceback.

---

## Cross-Domain Proof (Zero Core Compiler Changes — 5 Real Domains!)
All **5** domains verified on disk via `sleepbrain bench` (`22.15s`, `py_compile=True`, `AST Safe: True`, `Rename Safe: True`):

| Domain | Raw / Notes | **SleepBrain** | Auto-Written Python Code |
|---|---:|---:|---|
| **Cross-Repo Live `pytest` PRs** (`benchmarks/run_v10_live_qwen_repo_pr.py`) | `0/6` (`0.0%` Live `1.5B`) | **`5/6` (`83.3%`, `100%` T2)** | **6 tag-free Depth-2 AST skills** (`synthesized_repo_skills.py`, `rename_verified=True`) |
| **Open-Ended Python Synthesis** (`benchmarks/run_v9_open_synthesis.py`) | `0%` Raw / `25%` Notes | **`83.3%` (`100%` T3)** | **6 polymorphic skills** (`synthesized_skills.py`, `AST Safe: True`) |
| **Real Multi-File Python Repo Hardening** (`benchmarks/run_v8_repo_maintenance.py`) | `33.3%` (**`0%`** T2–T3) | **`93.3%`** (**`100%` T3 in `2.5` calls!**) | **11 runnable functions** (`compiled_repo_tools.py`, `py_compile=True`) |
| **Server Log & Incident Triage** (`benchmarks/run_v7_ops_triage.py`) | `56.7%` (`10%` T3) | **`100.0%`** (T3 in **`3.9`** calls) | **8 runnable functions** (`compiled_ops_tools.py`, Depth 3) |
| **Business Data & Invoices** (`benchmarks/run_v6_real_workflows.py`) | `50.0%` (`30%` T3) | **`100.0%`** (T3 in **`2.2`** calls) | **9 runnable functions** (`compiled_tools.py`, Depth 3) |

---

## Live Local AI Proof (`Qwen2.5-1.5B-Instruct`, Zero API Keys)
Tested **one live local open-source model** (`models/qwen2.5-1.5b-instruct-q4_k_m.gguf`) head-to-head across FOUR real-world coding & repo engineering domains:

| Live Benchmark (Same `Qwen2.5-1.5B`) | Raw AI | + English Notes | **+ SleepBrain** | Hard Enterprise Tasks | Key Edge |
|---|---:|---:|---:|---:|---|
| **Cross-Repo Real `pytest` PRs (Zero Preset Tags!)** (`run_v10_live_qwen_repo_pr.py`) | `0/6` (`0.0%`) | `0/6` (`0.0%`) | **`5/6` (`83.3%`)** | **`2/3` (Try #1, `3` lines!)** | **`3/3` (`100%`) T2 transfer, `3.8` avg lines** |
| **Open-Ended Python Synthesis** (`run_v9_5_routed_qwen.py`) | `0/4` (`0%`) | `1/4` (`25%`) | **`5/6` (`83.3%`)** | **`3/3` (`100%` on Try #1!)** | **`4.7` avg lines (2.7× cleaner)** |
| **Real Multi-File Python Repos** (`run_v8_live_qwen_repos.py`) | `1/4` (`25%`) | `1/4` (`25%`) | **`3/4` (`75.0%`)** | **`3/3` (`100%`, `py_compile=True`)** | **`7.5×` work/call** |
| **Business Data Pipelines** (`run_v7_live_qwen.py`) | `0/4` (`0%`) | `1/4` (`25%`) | **`3/4` (`75.0%`)** | **`3/3` (`100%`)** | **`4.8×` work/call** |

* **v10.0 Highlight:** Across **6 unseen multi-file Python repos with real failing `pytest` suites**, both Raw `Qwen2.5-1.5B` and `+ English Notes` (given the full 5-bug checklist) scored **`0/6` (`0.0%`)**. **`Qwen2.5-1.5B + SleepBrain v10` solved `5/6` (`83.3%`)** — **`3/3` (`100%`) unseen Tier 2 repos + `2/3` 5-module Tier 3 Enterprise repos (`ent_payments`, `ent_compliance`), every single win on Attempt #1 in 3 lines (`18.6–20.7s`)** using Depth-2 `harden_python_repo(files)` synthesized tag-free from Day-1 `(before, after)` AST diffs! (The sole miss, hybrid `ent_feature_store`, kept only its brand-new unseen `clean_tag` bug.)

---

## Quick Start (Reproduce All 5 Real-World Domains in ~22 Seconds)
```bash
pip install -e .
sleepbrain bench                                           # Verifies all 5 domains in ~22s (AST + pytest Safe)
python3 -m unittest discover -s tests -v                   # Runs full 19-test suite (~45s)
PYTHONPATH=. python3 -u benchmarks/run_v10_live_qwen_repo_pr.py --resume  # Live Qwen2.5-1.5B cross-repo pytest benchmark
```
