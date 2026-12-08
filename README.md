# SleepBrain v4: A Verify-First & Sleep-Memory Co-Processor for AI Agents

## Why We Built This
Today's AI models are great at recognizing familiar websites and patterns they already saw on the internet—but when dropped into **brand-new environments with hidden rules and no instructions**, they break down:
- Across **230 real trajectories** from the 2026 **ARC-AGI-3 Human Think-Aloud** dataset (`dissect_cognition.py`), frontier AI agents hallucinated **26× to 270× more false rules** than humans (**1.5 to 15.1** false rules per run vs. **0.06** for humans).
- Across **42,300 real human choices** from **Psych-101** (`probe_psych101.py`), humans explore messy real numbers by sticking when high (**84.9%**), nudging a neighbor when getting warm (**52%**), and jumping far away when cold (**94.9%**).
- Worse, normal AI agents wake up with **amnesia** every session.

**SleepBrain** is a lightweight, installable co-processor (`pip install -e .`) that sits between any AI model and an unfamiliar world:
1. **Verify-First Gate:** Runs quick passive checks to spot fake/noisy signals and delayed reactions before letting the AI commit any rule.
2. **Active Co-Processor Planner:** Blocks dead-end loops and chains verified multi-step moves automatically.
3. **Sleep Consolidation (`sleep_playbook.json`):** Compresses verified experience into reusable cross-domain skills between sessions so the AI gets permanently faster—even when dropped into a totally different domain.

---

## Quick Start (5 Lines of Python)
```bash
pip install -e .
```
```python
from sleepbrain import SleepBrain, ControlPanelWorld, AlchemyLabWorld, DelayedReactorWorld

brain = SleepBrain(use_sleep=True)
print(brain.solve(ControlPanelWorld(0, seed=42)))
print(brain.solve(AlchemyLabWorld(1, seed=43)))     # Transfers lessons to a brand-new domain!
print(brain.solve(DelayedReactorWorld(2, seed=44))) # Handles real numbers + 2-step delays!
brain.playbook.save("my_playbook.json")
```

---

## Unified v4 Benchmark Results (30 Cross-Domain Unfamiliar Worlds)
One single untouched `SleepBrain` instance tested continuously across all 3 unfamiliar domains (`python3 benchmarks/run_all.py`):

| Unfamiliar Domain | Stateless *(starts fresh)* | **SleepBrain v4** | Speedup |
|---|---:|---:|---:|
| **1. Mystery Control Panels (10, incl. inverted rules)** | `100.0%` (`18.3` steps) | **`100.0%`** (`13.2` steps) | **`+27.9%` faster** |
| **2. Mystery Alchemy Labs (10, multi-stage locks)** | `90.0%` (`38.9` steps) | **`100.0%`** (`15.1` steps) | **`+61.2%` faster** |
| **3. Delayed Real-Number Reactors (10, 2-step lag)** | `100.0%` (`16.9` steps) | **`100.0%`** (`10.1` steps) | **`+40.2%` faster** |
| **ALL 30 CROSS-DOMAIN WORLDS** | `96.7%` (`24.7` steps) | **`100.0%` (`12.8` steps)** | **`+48.2%` faster** |

---

## Repo Layout
- `sleepbrain/` — Unified installable Python package (`world.py`, `verifier.py`, `memory.py`, `brain.py`, `llm_adapter.py`)
- `benchmarks/` — Unified 30-world benchmark (`run_all.py`) and live local `Qwen2.5-1.5B` AI test (`run_live_qwen.py`)
- `tests/` — Automated unit test suite (`python3 -m unittest discover -s tests`)
- `dissect_cognition.py` & `probe_psych101.py` — Human vs. AI cognitive analysis scripts
- `MILESTONES_30D.md` — Dated 30-day accountability log
- `archive_prototypes/` — Earlier v1–v3 research prototypes (including 80% Scrambled MiniGrid)
