# Stop Teaching Persistent AI Agents to Take English Notes — Let Them Compile Python During Sleep

*Draft launch post for **SleepBrain v0.9.5** (`https://github.com/rbrossiii-lang/sleepbrain`) — kept private in-repo until public launch.*

---

## The Problem
Over the last month, two major reports exposed the exact ceiling of today's persistent AI agents:
1. **Epoch AI (EBR-bench, Dec 7, 2026)** showed frontier models can now improve by writing English notes — **but hit a wall on procedural, multi-step work** where written notes don't compress execution.
2. **LangChain (*Building Persistent Agents*, Dec 8, 2026)** described background **"dreaming"** jobs that tidy up written English memory files between runs.

English notes help an agent *remember* what to do. They don't make the agent *better at doing it*.

## What We Built: SleepBrain (`pip install -e .`)
**SleepBrain** is a tiny, open-source, self-compiling agent engine with zero cloud API requirements. Instead of tidying up English bullet points during offline Sleep, SleepBrain:
1. **Verifies first:** Blocks no-ops, loops, destructive schema changes, and unsafe Python code via a static **AST Safety Gate** (`sleepbrain/synthesizer.py`).
2. **Compiles & synthesizes real Python during Sleep:** Turns recurring workflows into stacked, runnable Python functions (`compiled_tools.py`, `compiled_ops_tools.py`, `compiled_repo_tools.py`) — and in **v9.5**, generalizes one-off Python bug fixes into **brand-new, polymorphic, parameterized Python libraries** (`synthesized_skills.py`) verified by real unit tests.
3. **Uses Progressive Disclosure (`SkillRouter`):** Surfaces only the relevant Sleep-synthesized Python tools for each new task so even a tiny `1.5B` local model can chain 4 skills on Attempt #1.

---

## Live Results on a Free Local 1.5B Model (`Qwen2.5-1.5B-Instruct`, Zero API Keys)

| Live Benchmark (Same Local `Qwen2.5-1.5B`) | Raw AI | + English Notes | **+ SleepBrain v9.5** | Hard Enterprise Tasks |
|---|---:|---:|---:|---:|
| **Open-Ended Python Coding (Zero Preset Buttons!)** | `0.0%` | `25.0%` (`0%` T3) | **`83.3%` (5/6)** | **`100.0%` (3/3 on Attempt #1!)** |
| **Real Multi-File Python Repo Hardening** | `25.0%` (`0%` T2–T3) | `25.0%` (`0%` T2–T3) | **`75.0%` (3/4)** | **`100.0%` (3/3, `py_compile=True`)** |
| **Messy Business Data Pipelines** | `0.0%` | `25.0%` (`0%` T2–T3) | **`75.0%` (3/4)** | **`100.0%` (3/3, `4.8×` work/call)** |

* **Highlight:** On 3 brand-new multi-part Enterprise coding tasks (chaining nested JSON flattening, European currency parsing, US phone normalization, PII redaction, and ISO date repair), Raw `Qwen2.5-1.5B` and `+ English Notes` scored **0%**, while **`Qwen2.5-1.5B + SleepBrain v9.5` solved 3/3 (100%) on Attempt #1 in 4.7 average lines of Python**!
* **Autonomous Day-1 Self-Invention:** Live `Qwen2.5-1.5B` wrote Day-1 `Safe Growth` code from scratch on Attempt #1, and SleepBrain automatically generalized its live code into reusable `compute_safe_growth()`.

---

## Reproduce All 4 Domains in 7 Seconds on Your Laptop
```bash
git clone https://github.com/rbrossiii-lang/sleepbrain
cd sleepbrain
pip install -e .
sleepbrain bench
```
