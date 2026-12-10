# Stop Teaching Persistent AI Agents to Take English Notes — Let Them Compile Python During Sleep

*Draft launch post for **SleepBrain v0.10.0** (`https://github.com/rbrossiii-lang/sleepbrain`) — kept private in-repo until public launch.*

---

## The Problem
Over the last month, two major reports exposed the exact ceiling of today's persistent AI agents:
1. **Epoch AI (EBR-bench, Dec 7, 2026)** showed frontier models can now improve by writing English notes — **but hit a wall on procedural, multi-step work** where written notes don't compress execution.
2. **LangChain (*Building Persistent Agents*, Dec 8, 2026)** described background **"dreaming"** jobs that tidy up written English memory files between runs.

English notes help an agent *remember* what to do. They don't make the agent *better at doing it*.

## What We Built: SleepBrain (`pip install -e .`)
**SleepBrain** is a tiny, open-source, self-compiling agent engine with zero cloud API requirements. Instead of tidying up English bullet points during offline Sleep, SleepBrain:
1. **Verifies first:** Blocks no-ops, loops, destructive schema changes, unsafe Python code (`ASTSafetyGate` / `RepoASTSafetyGate`), and any patch trying to touch `tests/` or `pyproject.toml`.
2. **Compiles & synthesizes real Python during Sleep:** Turns recurring workflows into stacked Python tools (`compiled_tools.py`, `compiled_ops_tools.py`, `compiled_repo_tools.py`), generalizes one-off coding fixes into polymorphic libraries (`synthesized_skills.py`), and in **v10.0**, distills tag-free Day-1 repo diffs into **rename-verified, cross-repo `pytest` utilities** (`synthesized_repo_skills.py`, Depth-2 `harden_python_repo`).
3. **Uses Progressive Disclosure (`SkillRouter` & `RepoSkillRouter`):** Surfaces only the relevant Sleep-synthesized Python tools for each new task or failing `pytest` traceback so even a tiny `1.5B` local model can harden unseen 5-module repos on Attempt #1.

---

## Live Results on a Free Local 1.5B Model (`Qwen2.5-1.5B-Instruct`, Zero API Keys)

| Live Benchmark (Same Local `Qwen2.5-1.5B`) | Raw AI | + English Notes | **+ SleepBrain** | Hard Enterprise Tasks |
|---|---:|---:|---:|---:|
| **Cross-Repo Real `pytest` PRs (Zero Preset Tags!)** | **`0.0%` (0/6)** | **`0.0%` (0/6)** | **`83.3%` (5/6)** | **`2/3` (`ent_payments` & `ent_compliance` on Try #1, `3` lines!)** |
| **Open-Ended Python Coding (Zero Preset Buttons!)** | `0.0%` | `25.0%` (`0%` T3) | **`83.3%` (5/6)** | **`100.0%` (3/3 on Attempt #1!)** |
| **Real Multi-File Python Repo Hardening** | `25.0%` (`0%` T2–T3) | `25.0%` (`0%` T2–T3) | **`75.0%` (3/4)** | **`100.0%` (3/3, `py_compile=True`)** |
| **Messy Business Data Pipelines** | `0.0%` | `25.0%` (`0%` T2–T3) | **`75.0%` (3/4)** | **`100.0%` (3/3, `4.8×` work/call)** |

* **v10.0 Cross-Repo `pytest` Highlight:** Across **6 unseen multi-file Python repos with real failing `pytest` suites**, both Raw `Qwen2.5-1.5B` and `+ English Notes` scored **`0/6` (`0.0%`)**, while **`Qwen2.5-1.5B + SleepBrain v10` solved `5/6` (`83.3%`)** (`3/3` unseen Tier 2 repos + `2/3` 5-module Tier 3 Enterprise repos, all 5 passing on Attempt #1 in 3 lines & `18.6–20.7s`).
* **Autonomous Day-1 Self-Invention (`v9.5`):** Live `Qwen2.5-1.5B` wrote Day-1 `Safe Growth` code from scratch on Attempt #1, and SleepBrain automatically generalized its live code into reusable `compute_safe_growth()`.

---

## Reproduce All 5 Domains in ~22 Seconds on Your Laptop
```bash
git clone https://github.com/rbrossiii-lang/sleepbrain
cd sleepbrain
pip install -e .
sleepbrain bench
```
