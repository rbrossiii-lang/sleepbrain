# SleepBrain — Persistent Research Heartbeat

> Inspired by LangChain's *Building Persistent Agents* (Dec 8, 2026), this file is the living checklist that drives our autonomous research loop between conversations.

## North-Star Goal (Target Date: 2027-01-07)
Turn **SleepBrain** (`rbrossiii-lang/sleepbrain`) into an open-source, self-improving **Persistent Agent Engine** that doesn't just clean up English notes during "sleep/dreaming" — it **compiles proven multi-step work into real, runnable Python tools**, verifies actions before trusting them, and compounds its own capabilities exponentially over time.

### Measurable Success Metrics
- **Win Rate on Real Unseen Workflows:** 100% pass rate under tight step/call budgets where Raw AI and English-Note agents fail.
- **Compounding Depth:** Auto-compiled Python tool library (`compiled_tools.py`) grows in depth (Layer 1 → Layer 2 → Layer 3 → Layer 4+) and shrinks decision cost on harder jobs.
- **Live Local AI Proof:** Real local open-source model (`Qwen2.5-1.5B`) reliably calling auto-compiled tools and improving measurably after Sleep cycles.
- **Zero Fluff / 100% Verified:** Every heartbeat ships tested code (`unittest` passing), reproducible benchmark numbers, and a clean push to GitHub.

---

## Live Research Queue (Pick Top Unchecked Item Each Heartbeat)

- [ ] **v7.1 — Live Local AI + Compiled Python Tools (`sleepbrain/persistent_agent.py`):**
  Wire our local `Qwen2.5-1.5B` model directly into the v6 business-data workflow engine so a real LLM chooses between raw primitives vs. SleepBrain's auto-compiled Python tools (`compiled_tools.py`). Benchmark Raw `Qwen2.5-1.5B` vs. `Qwen2.5-1.5B + SleepBrain v7` on messy data pipelines and save reproducible results.
- [ ] **v7.2 — Persistent "Dreaming" Daemon & Skill Pruning (`sleepbrain/dreamer.py`):**
  Build the offline Dreaming/Consolidation engine that reads saved execution traces from disk, prunes unused or flaky compiled tools (salience + expiry), merges overlapping skills (deduplication), and writes a clean `dream_log.json` + updated `compiled_tools.py`. Add full unit tests.
- [ ] **v7.3 — Multi-Domain Stress Test (Software Bug-Fix / Log-Triage Pipeline):**
  Add a second real-world work domain (messy server logs + config/code triage) to prove SleepBrain's compiler generalizes across completely different real jobs without changing the core compiler.
- [ ] **v7.4 — Interactive "Persistent Agent" Live Replay Demo:**
  Build a clean, plain-English visual artifact showing SleepBrain waking up across Day 1 → Day 5, solving harder real-world jobs in fewer steps, and displaying the exact Python functions it wrote during Sleep.
- [ ] **v8.0 — Public Launch Package & Benchmark Paper (`README.md` + Writeup):**
  Polish `rbrossiii-lang/sleepbrain` with one-command benchmarks, clean architecture diagrams, and a punchy plain-English writeup contrasting **English-Note Dreaming** vs. **Executable Code-Compiling Sleep**.

---

## Heartbeat Operating Rules
1. **Do real work first:** Read this file, execute the top unchecked item (or next clean milestone), run all unit tests + benchmarks, and commit/push to `main`.
2. **Self-update:** Check off completed items, log the exact numbers below, and refine the next queue item if a sharper discovery appears.
3. **Respect human attention:** Post a concise, plain-English brief in chat (100-word summary + 100-word compounding 30-day outlook + recommended mode/guardrail check). Never use heavy ML jargon.

---

## Heartbeat Run Log
- **2026-12-09 (Setup):** Initialized `HEARTBEAT.md` following LangChain's *Building Persistent Agents* model (ready to pair with `/schedule` or `/goal` once background scheduling permissions are enabled). Baseline: v6 shipped with 100% (30/30) on messy business data workflows, 8 auto-compiled Python functions in `compiled_tools.py`, and 6/6 unit tests passing.
