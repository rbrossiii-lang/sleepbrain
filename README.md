# SleepBrain: A Verify-First & Sleep-Memory Co-Processor for AI Agents

## Why We Built This
Today's AI models are great at recognizing things they already read on the internet, but they struggle badly when dropped into **unfamiliar systems with hidden rules and no instructions**.

When we analyzed **230 real trajectories** from the 2026 **ARC-AGI-3 Human Think-Aloud** dataset (comparing humans against today's best AI agents), we found a **270× gap**:
- **Humans** spend nearly half their early exploration (`45.1%`) just poking around *without* jumping to conclusions—and almost never invent fake rules (**0.06 false rules per game**).
- **Frontier AI agents** jump straight to confident guesses and hallucinate **1.5 to 15.1 false rules per game** (**26× to 270× more than humans**), poisoning their own memory and plans.

Even worse, AI agents wake up with **amnesia** on every new task—or stuff messy text notes into prompts that small models ignore.

## How SleepBrain Works
**SleepBrain** is a lightweight co-processor that sits between an AI model and any unfamiliar environment:
1. **Explore Before Believing:** Runs quick observation checks to spot fake/noisy signals before blaming an action for them.
2. **Verify-First Gate:** Blocks repeat loops and unverified guesses; only locks in cause-and-effect rules that actually hold up.
3. **Sleep Memory Between Sessions:** Compresses verified lessons into a tiny reusable playbook saved to disk (`sleep_playbook.json`)—without hardcoding labels or resetting to zero on the next task.

## What's Inside This Repo
| File | What It Tests | Key Result |
|---|---|---|
| `dissect_cognition.py` | 230 real Human vs. Frontier-AI runs on ARC-AGI-3 | Discovered the **26×–270× false-rule gap** & **45% uncommitted exploration** in humans |
| `env_worlds_v2.py` & `engine_v2_regime.py` | 40 unlabeled puzzle worlds (25 standard + 15 adversarial rule-inversion) | **88%** standard / **80%** inverted wins, **0 false rules** (vs. **33%** for naive memory) |
| `minigrid_bench.py` | 30 official Farama MiniGrid worlds (zero instructions) | **90% wins** in **41 steps** vs. **3.3%** starting fresh (**72×** less wasted guessing) |
| `minigrid_scrambled_v4.py` | 30 official MiniGrid worlds with **every label & color scrambled** | **80% wins** (**100%** on Unlock, UnlockPickup, KeyCorridor) with zero memorized IDs |
| `blackbox_bench.py` | 30 mystery unlabeled control panels (hidden locks, reset traps, noise) | **100% wins**, **40% faster** than starting fresh, **71% fewer false rules** |
| `sleep_brain.py` & `run_live_llm_test.py` | Live local open-source AI (**Qwen2.5-0.5B**) alone vs. with SleepBrain | Plug-and-play co-processor verified live on local CPU with zero API keys |

## Quick Start
```bash
# Run the 30-world scrambled official MiniGrid test
python3 minigrid_scrambled_v4.py

# Run the 30-machine mystery control-panel test
python3 blackbox_bench.py

# Run the live local Qwen2.5-0.5B head-to-head test
python3 run_live_llm_test.py
```
