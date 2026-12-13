# Stop Teaching Persistent AI Agents to Take English Notes — Let Them Compile Self-Healing Python During Sleep

*Launch post draft for **SleepBrain v1.4.0** (`https://github.com/rbrossiii-lang/sleepbrain`) — kept quietly in-repo until the **January 7, 2027** public reveal.*

---

## Why Written Notes Fail in Production
Anthropic, LangChain, and Letta all shipped background **"dreaming"** jobs that edit written Markdown notes between runs — and developers are turning them off because written notes **bloat prompts and silently rot when APIs, schemas, or codebases change**.

Meanwhile, academic skill-compilation systems require expensive cloud compilers (like GPT-4o) and **freeze permanently** the moment formats shift.

## What We Built: SleepBrain v1.4.0
**SleepBrain** is a local, zero-cloud, **Self-Healing Auto-Automation Compiler** that plugs into Claude Code, Cursor, or any local model via a **5-line Python SDK** or **zero-dependency 8-tool MCP server (`sleepbrain mcp`)** — compiling repeated workflows AND multi-step skill pipelines into `<100ms` verified Python tools overnight:
1. **Hardened Subprocess Sandbox & Red-Team Defense (`v1.4.0`):** Every compiled tool runs in an isolated `python3 -I` child process with OS CPU/RAM caps and a static AST Safety Gate (blocking frame & generator/coroutine `gi_*/cr_*/ag_*` traversal, format-aliasing, path/drive-colon traversal, prompt-injection trace poisoning, prose-homonym decoy misrouting, `NaN`/bool/64-bit MCP abuse, and ReDoS contracts — backed by **61/61 automated unit & Red-Team Gauntlet tests**).
2. **Zero-Template Sleep Compilation + Counterfactual Gate:** Lifts hardcoded keys (including `{**r, ...}` dict unpacking) and real AST bug-fix diffs into reusable parameterized Python skills verified on renamed schemas/repositories before saving to SQLite WAL (`store.db`) + `compiled_skills.py`.
3. **DriftGuard + Overnight Self-Healing Across Restarted MCP Processes:** When an upstream format or schema shifts, `DriftGuard` (backed by declarative JSON postcondition contracts + `sleepbrain_report_drift`) immediately **quarantines** the stale tool, emits `notifications/tools/list_changed`, falls back safely, and `SelfHealingSleep` compiles a `v2` tool overnight with **0 regressions** (verified across multi-generation `v1 → v2 → v3` shifts) — printing a plain-English **Morning Diff**.
4. **Surgical Repo Patching (`SurgicalRepoEditor`):** Combines AST localization + multi-modal surgical patching (`SEARCH/REPLACE`, AST function replacement, unified diffs) with compiled Python transforms, pushing a free local `1.5B` model to **`6/6 (100%)` on unseen multi-file `pytest` PRs** (vs `0/6` Raw AI and `1/6` English Notes, with `58.7%` fewer tokens than Notes) and solving & compiling reusable fixes from real cloned GitHub bugs (`more-itertools`).
5. **Multi-Step Composite Fusion & Autonomous 3-Tier Cost-Router (`v1.3.0+`):** Detects recurring multi-skill pipelines, AST-inlines them into single `<100ms` verified Python tools overnight, disambiguates asymmetric argument prepositions cleanly, and cascades drift quarantines topologically from Depth-1 skills to composite dependents so Sleep re-fuses `v2` composites cleanly with zero stale hits.

---

## Live Agent Proofs on a Free Local 1.5B Model (`Qwen2.5-1.5B`, $0.00 Actual Spend)
1. **4-Day Multi-Step Composite Pipeline & Autonomous Cost-Router (`v1.3.0`, `benchmarks/v13_composite_router.json`):** Across 15 multi-step data tasks, `sleepbrain_v13` hit **15/15 (100.0%)** vs Raw `8/15 (53.3%)`, Atomic `v1.2` `8/15 (53.3%)`, and English-note Text Dreaming `14/15 (93.3%)` — cutting tokens by **58.8%** vs Raw/Atomic (`1,871` vs `4,537`) and **65.8%** vs Text Dreaming (`5,473`), cutting LLM calls by **53.3%** (`7` vs `15`), and running **2.73× faster** than Raw (`47.3s` vs `129.0s`; **3.00× faster** than Text Dreaming). On Day 4 after cascade `v2` healing, all **5/5** tasks ran locally with **`0` LLM calls and `0` tokens** (`87.0–91.1ms` per `composite_hit`). *(Explicitly badged MODELED cloud list-price projection: `$0.335/1k` steady on `gpt-4o` vs `$1.287/1k` Raw / `$1.508/1k` Text Dreaming; `$0.00` Day 4 recovery wave.)*
2. **Real 6-Process OS `stdio` MCP Self-Healing Loop (`benchmarks/v12_mcp_self_heal.json`):**
   - **Raw AI (`raw_agent`):** `1/16 (6.2%)` | `4,249` tokens | `12.8s/task`
   - **Frozen MCP (`frozen_mcp`):** `4/16 (25.0%)` — hit Day 2 (`4/4`), then **shattered to `0/4`** after Day 3 drift!
   - **SleepBrain v1.2 (`sleepbrain_mcp`):** **`8/16 (50.0%)` overall** — **`4/4 (100%)` Day 2 + `4/4 (100%)` Post-Heal Day 4 at `89.21ms` avg stdio RTT (`0` LLM tokens)**, **`4/4` quarantined & self-healed to `v2` overnight (0 regressions)**, **`46.2%` fewer tokens**, **`2.05×` faster overall**, and **`$0.00` steady-state modeled cloud API cost**!
3. **4-Baseline Sequential Drift Proof (`benchmarks/v10_results.json`):**
   - **AI Alone (`raw_qwen`):** `0/16 (0.0%)` | `4,251` tokens | `13.0s/task`
   - **Written Notes (`text_dreaming`):** `0/16 (0.0%)` | `5,539` tokens (**30.3% MORE tokens!**) | `13.6s/task`
   - **Fixed Skills (`frozen_skills`):** `6/16 (37.5%)` — passed Day 2 (`4/4`), then **permanently broke (`1/4`)** after Day 3 format drift!
   - **SleepBrain v1.0 (`sleepbrain_v1`):** **`9/16 (56.2%)`** — **`4/4 (100%)` on Day 2**, **quarantined 3/3 drifted skills on Day 3**, **self-healed all 3/3 to `v2` overnight (0 regressions)**, and hit **`4/4 (100%)` on Day 3B in `<100ms` with `0` AI tokens** — cutting total tokens **52.2%** and running **2.2× faster**!

## Try It Locally in 10 Seconds
```bash
git clone https://github.com/rbrossiii-lang/sleepbrain
cd sleepbrain && pip install -e .
sleepbrain demo
sleepbrain mcp
```
