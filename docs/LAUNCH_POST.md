# Stop Teaching Persistent AI Agents to Take English Notes — Let Them Compile Self-Healing Python During Sleep

*Launch post draft for **SleepBrain v1.1.0** (`https://github.com/rbrossiii-lang/sleepbrain`) — kept quietly in-repo until public reveal.*

---

## Why Written Notes Fail in Production
Anthropic, LangChain, and Letta all shipped background **"dreaming"** jobs that edit written Markdown notes between runs — and developers are turning them off because written notes **bloat prompts and silently rot when APIs, schemas, or codebases change**.

Meanwhile, academic skill-compilation systems require expensive cloud compilers (like GPT-4o) and **freeze permanently** the moment formats shift.

## What We Built: SleepBrain v1.1.0
**SleepBrain** is a local, zero-cloud, **Self-Healing Auto-Automation Compiler** that plugs into Claude Code, Cursor, or any local model via a **5-line Python SDK** or **zero-dependency MCP server (`sleepbrain mcp`)**:
1. **Hardened Subprocess Sandbox:** Every compiled tool runs in an isolated `python3 -I` child process with OS CPU/RAM caps and a static AST Safety Gate (blocking frame traversal, module escapes, path traversal, and unsafe format strings).
2. **Zero-Template Sleep Compilation + Counterfactual Gate:** Lifts hardcoded keys and real AST bug-fix diffs into reusable parameterized Python skills verified on renamed schemas/repositories before saving to SQLite WAL (`store.db`) + `compiled_skills.py`.
3. **DriftGuard + Overnight Self-Healing:** When an upstream format or schema shifts, `DriftGuard` immediately **quarantines** the stale tool, falls back safely, and `SelfHealingSleep` compiles a `v2` tool overnight with **0 regressions** — printing a plain-English **Morning Diff**.
4. **Surgical Repo Patching (`SurgicalRepoEditor`):** Combines AST localization + multi-modal surgical patching (`SEARCH/REPLACE`, AST function replacement, unified diffs) with compiled Python transforms, pushing a free local `1.5B` model to **`6/6 (100%)` on unseen multi-file `pytest` PRs** (vs `0/6` Raw AI and `1/6` English Notes, with `58.7%` fewer tokens than Notes) and solving & compiling reusable fixes from real cloned GitHub bugs (`more-itertools`).

---

## Live 4-Baseline Proof on a Free Local 1.5B Model (`Qwen2.5-1.5B`, $0.00 Spend)
Across 3 sequential days + a post-heal wave (16 tasks, zero oracle leakage, `2-core CPU`):
- **AI Alone (`raw_qwen`):** `0/16 (0.0%)` | `4,251` tokens | `13.0s/task`
- **Written Notes (`text_dreaming`):** `0/16 (0.0%)` | `5,539` tokens (**30.3% MORE tokens!**) | `13.6s/task`
- **Fixed Skills (`frozen_skills`):** `6/16 (37.5%)` — passed Day 2 (`4/4`), then **permanently broke (`1/4`)** after Day 3 format drift!
- **SleepBrain v1.0 (`sleepbrain_v1`):** **`9/16 (56.2%)`** — **`4/4 (100%)` on Day 2**, **quarantined 3/3 drifted skills on Day 3**, **self-healed all 3/3 to `v2` overnight (0 regressions)**, and hit **`4/4 (100%)` on Day 3B in `<100ms` with `0` AI tokens** — cutting total tokens **52.2%** and running **2.2× faster**!

## Try It Locally in 10 Seconds
```bash
git clone https://github.com/rbrossiii-lang/sleepbrain
cd sleepbrain && pip install -e .
sleepbrain demo
```
