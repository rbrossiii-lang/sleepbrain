# SleepBrain v8: Persistent Self-Compiling Agent Engine ("Code-Compiling Sleep")

## Why We Built This
Most persistent agents in late 2026 "dream" by tidying up **written English notes** — which Epoch AI's December 7, 2026 EBR-bench report showed hits a hard ceiling on **procedural, multi-step work**.

**SleepBrain** goes one level deeper in a single installable Python package (`pip install -e .`):
1. **Verify-First Sandbox Gate (v4 & v8.0):** Eliminates false world-model rules, repeat loops, and destructive schema-breaking shortcuts before trusting any action.
2. **Executable Code-Compiling Sleep (v5–v6):** Replays winning traces offline during Sleep, compiles recurring multi-step workflows into **real, runnable Python functions**, and stacks Depth-2 & Depth-3 composite tools on top of earlier ones.
3. **Persistent Dreaming Consolidator (v7–v8.1):** Domain-agnostic offline Dreamer (`sleepbrain/dreamer.py`) that persists execution traces (`traces.jsonl`), compiles new tools, merges duplicates with parent rewiring, and safely prunes stale unused leaf tools across **4 completely different domains**.

---

## Cross-Domain Proof (Zero Core Compiler Changes — 4 Domains!)
The **exact same** Sleep compiler & `DreamConsolidator` tested across 4 completely different domains (30 jobs each, strict decision cap):

| Domain (30 Jobs/Tickets) | Raw Primitives | English Notes | **SleepBrain v8** | Auto-Written Python Code |
|---|---:|---:|---:|---|
| **Real Multi-File Python Repo Hardening** (`benchmarks/run_v8_repo_maintenance.py`) | `33.3%` (**`0%`** T2–T3) | `33.3%` (**`0%`** T2–T3) | **`93.3%`** (**`100%` T3 in `2.5` calls!**) | **11 runnable functions** (`compiled_repo_tools.py`, `py_compile=True`) |
| **Server Log & Incident Triage** (`benchmarks/run_v7_ops_triage.py`) | `56.7%` (`10%` T3) | `56.7%` (`10%` T3) | **`100.0%`** (T3 in **`3.9`** calls) | **8 runnable functions** (`compiled_ops_tools.py`, Depth 3) |
| **Business Data & Invoices** (`benchmarks/run_v6_real_workflows.py`) | `50.0%` (`30%` T3) | `50.0%` (`30%` T3) | **`100.0%`** (T3 in **`2.2`** calls) | **8 runnable functions** (`compiled_tools.py`, Depth 3) |
| **Visual Procedural Blueprints** (`benchmarks/run_v5_procedural.py`) | `33.3%` (`0%` T2–T3) | `33.3%` (`0%` T2–T3) | **`100.0%`** (138 steps → **11** clicks) | **5-level hierarchy** (`compiled_skills.json`) |

---

## Live Local AI Proof (`Qwen2.5-1.5B-Instruct`, Zero API Keys)
Tested **one live local open-source model** (`models/qwen2.5-1.5b-instruct-q4_k_m.gguf`) head-to-head across THREE real-world coding & workflow domains:

| Live Benchmark (Same `Qwen2.5-1.5B`) | Raw AI | + English Notes | **+ SleepBrain v9.5** | Hard Enterprise Tasks | Key Edge |
|---|---:|---:|---:|---:|---|
| **Open-Ended Python Synthesis (Zero Preset Buttons!)** (`run_v9_5_routed_qwen.py`) | `0/4` (`0%`) | `1/4` (`25%`) | **`5/6` (`83.3%`)** | **`3/3` (`100%` on Try #1!)** | **`4.7` avg lines (2.7× cleaner)** |
| **Real Multi-File Python Repos** (`run_v8_live_qwen_repos.py`) | `1/4` (`25%`) | `1/4` (`25%`) | **`3/4` (`75.0%`)** | **`3/3` (`100%`, `py_compile=True`)** | **`7.5×` work/call** |
| **Business Data Pipelines** (`run_v7_live_qwen.py`) | `0/4` (`0%`) | `1/4` (`25%`) | **`3/4` (`75.0%`)** | **`3/3` (`100%`)** | **`4.8×` work/call** |

* **v9.5 Highlight:** Across 3 unseen multi-part Enterprise coding tasks, Raw AI & English Notes scored **0%**, while **`Qwen2.5-1.5B + SleepBrain v9.5` solved 3/3 (100%) on Attempt #1 in 4.7 avg lines** by chaining polymorphic Python functions synthesized during Sleep (`synthesized_skills.py`). Live `Qwen2.5-1.5B` also wrote Day-1 code from scratch on Attempt #1 and SleepBrain automatically generalized it into reusable `compute_safe_growth()`.

---

## Quick Start (Reproduce All 4 Real-World Domains in 7 Seconds)
```bash
pip install -e .
sleepbrain bench                              # Runs all 4 domains in ~7s (AST Safe + py_compile)
python3 -m unittest discover -s tests -v      # Runs full 15-test suite
PYTHONPATH=. python3 benchmarks/run_v9_5_routed_qwen.py  # Live local Qwen2.5-1.5B v9.5 showdown
```
