# Stop Teaching Persistent AI Agents to Take English Notes — Let Them Compile Self-Healing Python During Sleep

*Launch post draft for **SleepBrain v1.5.0** (`https://github.com/rbrossiii-lang/sleepbrain`) — kept quietly in-repo until the **January 7, 2027** public reveal.*

---

## Why Written Notes Fail in Production
Anthropic, LangChain, and Letta all shipped background **"dreaming"** jobs that edit written Markdown notes between runs — and developers are turning them off because written notes **bloat prompts and silently rot when APIs, schemas, or codebases change**.

Meanwhile, academic skill-compilation systems require expensive cloud compilers (like GPT-4o) and **freeze permanently** the moment formats shift.

## What We Built: SleepBrain v1.5.0
**SleepBrain** is a local, zero-cloud, **Self-Healing Auto-Automation Compiler** that plugs into OpenAI, Anthropic, LangChain, Claude Code, Cursor, or any local model via a **5-line Python SDK** or **zero-dependency local MCP server (`sleepbrain mcp`)** — compiling repeated workflows AND multi-step skill pipelines into `<100ms` verified Python tools in the background:
1. **Background Dream Watch Daemon & Concurrent Multi-Process SQLite WAL (`v1.5.0`):** `sleepbrain watch` continuously compiles traces, fuses composites, heals drifted tools, recovers crashed `processing` claims, and exits cleanly on `SIGTERM` while **6+ concurrent OS agent & MCP processes** read/write SQLite WAL with **`0` worker errors, `0` lost telemetry updates (`24/24` conserved)**, and live cross-process `notifications/tools/list_changed` reloads.
2. **Deterministic Zero-Trust Skill Packs (`sleepbrain pack` / `sleepbrain import`) & Multi-Framework Adapters:** Export any verified workflow + dependency DAG + optional `agentskills.io` `SKILL.md` into canonical SHA-256 + HMAC bundles (`10.9ms`), re-verify every skill cleanly inside the target sandbox (`10/10` Pack poisoning/symlink/cycle/contract-strip attacks blocked), and drop compiled skills straight into **OpenAI, Anthropic, LangChain (`87–104ms`, `0` LLM tokens)**, and **MCP**.
3. **Hardened Subprocess Sandbox & Red-Team Gauntlet:** Every compiled, healed, or imported tool runs in an isolated `python3 -I` child process with OS CPU/RAM caps and a static AST Safety Gate (blocking frame/generator/coroutine traversal, decorators, format aliasing, AST-unsafe `__future__` hoisting, symlink `O_NOFOLLOW` lock/pack races, and ReDoS contracts — backed by **71/71 automated unit & Adversarial Red-Team tests**).
4. **Zero-Template Sleep Compilation + Counterfactual Gate:** Lifts hardcoded keys (including `{**r, ...}` dict unpacking) and real AST bug-fix diffs into reusable parameterized Python skills verified on renamed schemas/repositories before saving to SQLite WAL (`store.db`) + `compiled_skills.py`.
5. **DriftGuard + Multi-Step Composite Fusion & Surgical Repo PRs (`100%` Unseen `pytest` PRs):** When upstream schemas or codebases change, `DriftGuard` (backed by declarative JSON postcondition contracts) quarantines stale tools, cascades invalidation topologically to dependent composites, and heals `v2` tools overnight with **0 regressions** — pushing a free local `1.5B` model to **`6/6 (100%)` on unseen multi-file `pytest` PRs** (vs `0/6` Raw AI and `1/6` English Notes) and solving/distilling real cloned GitHub bugs (`more-itertools`).

---

## Live Agent Proofs on a Free Local Setup (`$0.00` Actual Spend)
1. **Multi-Process Watch, Zero-Trust Skill Pack & 4-Framework Parity (`v1.5.0`, `benchmarks/v15_watch_pack_results.json`):** `6` concurrent OS processes hit **`24/24` wins conserved (`0` errors)**, live cross-process `Watch -> v2` composite self-heal pushed over MCP `stdio`, clean `SIGTERM` & crash recovery, **`10/10` Red-Team Pack attacks blocked**, and **OpenAI (`87.35ms`), Anthropic (`98.51ms`), LangChain (`104.20ms`), & MCP (`91.33ms`) dispatch all passing at `0` LLM tokens**.
2. **4-Day Multi-Step Composite Pipeline & Autonomous Cost-Router on `Qwen2.5-1.5B` (`v1.3.0`, `benchmarks/v13_composite_router.json`):** Across 15 multi-step data tasks, `sleepbrain_v13` hit **15/15 (100.0%)** vs Raw `8/15 (53.3%)`, Atomic `v1.2` `8/15 (53.3%)`, and English-note Text Dreaming `14/15 (93.3%)` — cutting tokens by **58.8%** vs Raw/Atomic (`1,871` vs `4,537`) and **65.8%** vs Text Dreaming (`5,473`), cutting LLM calls by **53.3%** (`7` vs `15`), and running **2.73× faster** than Raw (`47.3s` vs `129.0s`; **3.00× faster** than Text Dreaming). On Day 4 after cascade `v2` healing, all **5/5** tasks ran locally with **`0` LLM calls and `0` tokens** (`87.0–91.1ms` per `composite_hit`). *(Explicitly badged MODELED cloud list-price projection: `$0.335/1k` steady on `gpt-4o` vs `$1.287/1k` Raw / `$1.508/1k` Text Dreaming; `$0.00` Day 4 recovery wave.)*
3. **Real 6-Process OS `stdio` MCP Self-Healing Loop (`benchmarks/v12_mcp_self_heal.json`):**
   - **Raw AI (`raw_agent`):** `1/16 (6.2%)` | `4,249` tokens | `12.8s/task`
   - **Frozen MCP (`frozen_mcp`):** `4/16 (25.0%)` — hit Day 2 (`4/4`), then **shattered to `0/4`** after Day 3 drift!
   - **SleepBrain v1.2 (`sleepbrain_mcp`):** **`8/16 (50.0%)` overall** — **`4/4 (100%)` Day 2 + `4/4 (100%)` Post-Heal Day 4 at `89.21ms` avg stdio RTT (`0` LLM tokens)**, **`4/4` quarantined & self-healed to `v2` overnight (0 regressions)**, **`46.2%` fewer tokens**, **`2.05×` faster overall**, and **`$0.00` steady-state modeled cloud API cost**!
4. **4-Baseline Sequential Drift Proof (`benchmarks/v10_results.json`):**
   - **AI Alone (`raw_qwen`):** `0/16 (0.0%)` | `4,251` tokens | `13.0s/task`
   - **Written Notes (`text_dreaming`):** `0/16 (0.0%)` | `5,539` tokens (**30.3% MORE tokens!**) | `13.6s/task`
   - **Fixed Skills (`frozen_skills`):** `6/16 (37.5%)` — passed Day 2 (`4/4`), then **permanently broke (`1/4`)** after Day 3 format drift!
   - **SleepBrain v1.0 (`sleepbrain_v1`):** **`9/16 (56.2%)`** — **`4/4 (100%)` on Day 2**, **quarantined 3/3 drifted skills on Day 3**, **self-healed all 3/3 to `v2` overnight (0 regressions)**, and hit **`4/4 (100%)` on Day 3B in `<100ms` with `0` AI tokens** — cutting total tokens **52.2%** and running **2.2× faster**!

## Try It Locally in 10 Seconds
```bash
git clone https://github.com/rbrossiii-lang/sleepbrain
cd sleepbrain && pip install -e .
sleepbrain bench
sleepbrain watch --workspace .sleepbrain
sleepbrain pack -o team_skills.sbpack.json --skill-md
```
