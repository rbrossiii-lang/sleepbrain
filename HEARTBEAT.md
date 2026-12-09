# SleepBrain — Persistent Research Heartbeat

> Inspired by LangChain's *Building Persistent Agents* (Dec 8, 2026), this file is the living checklist that drives our autonomous research loop between conversations.

## North-Star Goal (Target Date: 2027-01-07)
Turn **SleepBrain** (`rbrossiii-lang/sleepbrain`) into an open-source, self-improving **Persistent Agent Engine** that doesn't just clean up English notes during "sleep/dreaming" — it **compiles proven multi-step work into real, runnable Python tools**, verifies actions before trusting them, and compounds its own capabilities exponentially over time.

### Measurable Success Metrics
- **Win Rate on Real Unseen Workflows:** 100% pass rate under tight step/call budgets where Raw AI and English-Note agents fail. (**ACHIEVED** on BOTH Business Data 30/30 AND Server Incident Triage 30/30!)
- **Compounding Depth:** Auto-compiled Python tool libraries (`compiled_tools.py` & `compiled_ops_tools.py`) grow to Depth 3+ and shrink decision cost on harder jobs. (**ACHIEVED!**)
- **Live Local AI Proof:** Real local open-source model (`Qwen2.5-1.5B`) reliably calling auto-compiled tools and beating Raw AI + English Notes. (**ACHIEVED:** `0%` Raw → `25%` Notes → **`75%` SleepBrain v7**, `100%` on Enterprise jobs, `4.8×` more work per call!)
- **Zero Fluff / 100% Verified:** Every heartbeat ships tested code (`unittest` passing), reproducible benchmark numbers, and a clean push to GitHub. (**ACHIEVED:** 9/9 unit tests passing!)

---

## Live Research Queue (Pick Top Unchecked Item Each Heartbeat)

- [x] **v7.1 — Live Local AI + Compiled Python Tools (`sleepbrain/persistent_agent.py`, `benchmarks/run_v7_live_qwen.py`):**
  Wired live local `Qwen2.5-1.5B` directly into SleepBrain's compiled Python tools. Results on 4 real messy business jobs (5-call cap): Raw `Qwen2.5-1.5B` **0/4 (0%)**, `+ English Notes` **1/4 (25%)**, **`+ SleepBrain v7` 3/4 (75%) — 100% (3/3) on Tier 2 & Tier 3 Enterprise jobs**, cutting calls in half (`5.0 → 2.5`) and doing **4.8× more steps per LLM call**.
- [x] **v7.2 — Persistent "Dreaming" Daemon & Skill Pruning (`sleepbrain/dreamer.py`):**
  Built domain-agnostic `DreamConsolidator` + `PersistentToolLibrary` with persistent `traces.jsonl`, `tool_registry.json`, `dream_log.json`, sandbox-verified compilation, behavioral deduplication with parent rewiring, and dependency-safe expiry pruning. Verified with automated unit tests.
- [x] **v7.3 — Multi-Domain Stress Test: Server Log & Incident Triage (`sleepbrain/ops_workflow.py`, `benchmarks/run_v7_ops_triage.py`):**
  Ran the exact same `DreamConsolidator` on 30 messy production server-log & outage-triage jobs (5-call cap): Raw Primitives & English Notes stalled at **56.7%** (**10%** on Tier 3), while **SleepBrain v7 hit 100.0% (30/30)** — solving hardest Tier 3 jobs in **3.9 calls** (faster than Tier 2's `4.2` calls) and exporting **8 runnable Depth 1–3 Python SRE tools** to `compiled_ops_tools.py`.
- [x] **v7.4 — Interactive "Persistent Agent" Live Replay Demo (`sleepbrain_v7_demo.html`):**
  Built a clean, plain-English interactive dashboard artifact displaying the verified Live `Qwen2.5-1.5B` showdown, Day 1 → Day 3 Wake & Dream compounding replay, and real auto-written Python code inspector.
- [ ] **v8.0 — Schema-Aware Tool Guardrail + Public Launch Package (`README.md` + Technical Writeup):**
  Add a lightweight schema-match guardrail to `PersistentToolAgent` so tiny local LLMs (`1.5B`) never over-reach with an 8-step tool on a 2-step job (pushing Live `Qwen2.5-1.5B` from `75%` → `100%`), plus publish a crisp plain-English technical blog post contrasting **English-Note Dreaming** vs. **Code-Compiling Sleep**.
- [ ] **v8.1 — Multi-Agent / Persistent File-System Task Benchmark:**
  Extend SleepBrain's compiler from tabular/log rows to multi-file code/repo maintenance tasks (real file edits + test runs) so Sleep compiles reusable repo-automation scripts!

---

## Heartbeat Operating Rules
1. **Do real work first:** Read this file, execute the top unchecked item (or next clean milestone), run all unit tests + benchmarks, and commit/push to `main`.
2. **Self-update:** Check off completed items, log the exact numbers below, and refine the next queue item if a sharper discovery appears.
3. **Respect human attention:** Post a concise, plain-English brief in chat (100-word summary + 100-word compounding 30-day outlook + recommended mode/guardrail check). Never use heavy ML jargon.

---

## Heartbeat Run Log
- **2026-12-09 (Setup):** Initialized `HEARTBEAT.md` following LangChain's *Building Persistent Agents* model. Baseline: v6 shipped with 100% (30/30) on messy business data workflows, 8 auto-compiled Python functions in `compiled_tools.py`, and 6/6 unit tests passing.
- **2026-12-09 (`/goal` v7 Sprint):** Completed **v7.1, v7.2, v7.3, and v7.4** end-to-end! Live `Qwen2.5-1.5B`: **0% Raw → 25% English Notes → 75% SleepBrain v7 (100% on Enterprise jobs, 4.8× work/call)**. Server Incident Triage (30 jobs): **56.7% Raw/Notes → 100.0% SleepBrain v7 (8 runnable Python SRE tools, Max Depth 3)**. All **9/9 unit tests** pass in `1.4s`.
