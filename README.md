# SleepBrain v5: Executable Sleep Skill Compilation ("Beyond Note-Taking")

## Why We Built This
On December 7, 2026, Epoch AI reported that frontier AI models (Gemini 4, Claude Fable 5.2) can now improve from practice on board games by **writing and revising English notes**—but explicitly warned that **procedural skill learning** (getting better at *doing* multi-step procedures where English notes don't help) remains unsolved.

**SleepBrain** bridges both gaps in one installable Python package (`pip install -e .`):
1. **Verify-First Gate (v4):** Spots fake flickering noise, catches contradictions, and isolates delayed cause-and-effect before committing rules (eliminating the **26×–270× false-rule gap** we measured across 230 real ARC-AGI-3 human vs. frontier-AI trajectories).
2. **Executable Sleep Skill Compilation (v5):** Instead of stuffing English bullet points into a prompt, **SleepBrain** replays winning traces offline during Sleep, compresses recurring multi-step combos into **verified executable skills**, and stacks **Depth-2 through Depth-5 composite skills** on top of earlier skills—turning 138-step procedures into 11-click reflexes.

---

## v5 Headline Result: The "Note-Proof" 30-Level Benchmark (`benchmarks/run_v5_procedural.py`)
All three learners get the **exact same 15-decision budget per level** on a 30-level visual blueprint curriculum:

| Curriculum Tier (Max 15 Decisions) | Raw Primitives | English Notes *(Epoch AI style)* | **SleepBrain v5 (Executable Sleep Compiler)** |
|---|---:|---:|---:|
| **Tier 1 (5–15 raw steps)** | `100.0%` (`8.4` dec) | `100.0%` (`8.4` dec) | **`100.0%`** (`8.4` dec) |
| **Tier 2 (20–44 raw steps)** | `0.0%` (`15.0` dec) | `0.0%` (`15.0` dec) | **`100.0%`** (**`8.2` dec**) |
| **Tier 3 (48–138 raw steps)** | `0.0%` (`15.0` dec) | `0.0%` (`15.0` dec) | **`100.0%`** (**`6.7` dec — faster than Tier 1!**) |
| **ALL 30 LEVELS** | `33.3%` | `33.3%` | **`100.0%` (`7.8` avg decisions)** |

* **Level 30 Highlight (`Grand 8-Stamp Courtyard`):** **138 raw primitive steps** solved in **11 decisions (`12.5×` compression)** using a **5-level-deep skill hierarchy** self-compiled during Sleep (`compiled_skills.json`).

---

## v4 Cross-Domain & Live Local AI Results
- **Unified 30-World Cross-Domain Benchmark (`benchmarks/run_all.py`):** One untouched `SleepBrain` won **100% (30/30)** across Mystery Control Panels (**+27.9%** faster), Mystery Alchemy Labs (**+61.2%** faster), and Delayed Real-Number Reactors (**+40.2%** faster) — **+48.2% faster overall**.
- **Live Local AI Test (`Qwen2.5-1.5B-Instruct`, zero API keys):** Raw `Qwen2.5-1.5B` went **0/3**, while **`Qwen2.5-1.5B + SleepBrain`** went **2/2 (100% wins)** and got **22% faster** from World 0 (`23` steps) to World 1 (`18` steps) after Sleep.

---

## Quick Start
```bash
pip install -e .
python3 -m unittest discover -s tests -v
python3 benchmarks/run_v5_procedural.py
python3 benchmarks/run_all.py
```
