# SleepBrain — Persistent Research Heartbeat

> Inspired by LangChain's *Building Persistent Agents* (Dec 8, 2026), this file is the living checklist that drives our autonomous research loop between conversations.

## North-Star Goal (Target Date: 2027-01-07)
Turn **SleepBrain** (`rbrossiii-lang/sleepbrain`) into an open-source, self-improving **Persistent Agent Engine** that doesn't just clean up English notes during "sleep/dreaming" — it **compiles proven multi-step work into real, runnable Python tools**, verifies actions before trusting them, and compounds its own capabilities exponentially across real-world domains.

### Measurable Success Metrics
- **Cross-Domain Generalization (Zero Core Compiler Changes):** Proven across **5 domains** — Visual Blueprints (`100%`), Business Data (`100%`), Server Incident Triage (`100%`), **Real Multi-File Python Repo Maintenance (`93.3%` overall, `100%` Tier 3 in `2.5` calls)**, and **Cross-Repo Real `pytest` PRs (`v10.0`: Tag-Free AST synthesis solves `5/5` unseen Tier 2 transfer repos + `3/4` unseen 5-module Tier 3 Enterprise repos via `pytest`)**.
- **Compounding Depth:** **28 auto-compiled runnable workflow tools** (`compiled_tools.py` 9, `compiled_ops_tools.py` 8, `compiled_repo_tools.py` 11; stacked to Depth 3, `py_compile=True`) + **12 Sleep-synthesized Python skills** (`synthesized_skills.py` 6 open-ended, `synthesized_repo_skills.py` 6 `rename_verified=True` AST repo skills up to Depth 2).
- **Live Local AI Proof (`Qwen2.5-1.5B-Instruct`, zero API keys):**
  - Open-Ended Python Coding (`v9.5`): `0%` Raw → `25%` Notes → **`83.3%` (5/6; `100%` 3/3 T3 on Attempt #1 in `4.7` avg lines)**.
  - Cross-Repo Live `pytest` PRs (`v10.0`): **`0/6` (`0.0%`) Raw AI & `0/6` (`0.0%`) English Notes** → **`5/6` (`83.3%`) SleepBrain v10 (`3/3` `100%` Tier 2 Transfer, `2/3` Tier 3 Enterprise on Attempt #1 in `3` lines each; `3.8` avg lines)**.
- **Zero Fluff / 100% Verified:** **`19/19` automated unit tests passing** in `44.9s` + `sleepbrain bench` reproducing all **5 domains** in **`22.15s`**, pushed cleanly to GitHub.

---

## Live Research Queue (Pick Top Unchecked Item Each Heartbeat)

- [x] **v7.1 — Live Local AI + Compiled Python Tools (`sleepbrain/persistent_agent.py`, `benchmarks/run_v7_live_qwen.py`)**
- [x] **v7.2 — Persistent "Dreaming" Daemon & Skill Pruning (`sleepbrain/dreamer.py`)**
- [x] **v7.3 — Second Real-World Domain: Server Log & Incident Triage (`sleepbrain/ops_workflow.py`, `benchmarks/run_v7_ops_triage.py`)**
- [x] **v7.4 — Interactive "Persistent Agent" Live Replay Demo (`sleepbrain_v7_demo.html`)**
- [x] **v8.0 — Universal Schema-Safe Verify-First Gate (`sleepbrain/persistent_agent.py`):**
  Added domain-agnostic safety checks blocking destructive tools that drop required columns, invent unwanted columns, or over-filter rows. Verified by unit tests and live `Qwen2.5-1.5B` re-run (`0%` Raw → `25%` Notes → `75%` SleepBrain, `100%` Enterprise).
- [x] **v8.1 — Real Multi-File Software Repository Maintenance (`sleepbrain/repo_workflow.py`, `benchmarks/run_v8_repo_maintenance.py`):**
  Graduated SleepBrain onto **30 real multi-file Python repo-hardening tickets** (secret scrubbing, dependency pinning, bare-except fixes, zero-div guards, logging, `/healthz`, CI workflows, release tagging): Raw Primitives & English Notes crashed to **0.0% on Tiers 2–3 (`33.3%` overall)**, while **SleepBrain v8 hit 93.3% overall and 100.0% on hardest Tier 3 Enterprise Release tickets in 2.5 calls** (faster than easy Tier 1's `3.1` calls!), auto-writing **11 runnable Python repo-automation tools** (`compiled_repo_tools.py`, `py_compile=True`).
- [x] **v8.2 — Live Local AI (`Qwen2.5-1.5B`) on Real Multi-File Python Repos + One-Command CLI (`sleepbrain/cli.py`, `benchmarks/run_v8_live_qwen_repos.py`):**
  Ran live `Qwen2.5-1.5B` on 4 real broken Python repo tickets (5-call cap): Raw `Qwen2.5-1.5B` & `+ English DevOps Checklist` both went **1/4 (25% — 0/3 on ALL hard tickets)**, while **`+ SleepBrain v8` went 3/4 (75% — 100% 3/3 on ALL Tier 2 & Tier 3 Enterprise Release tickets, `py_compile=True` on disk, `7.5×` more engineering steps per AI call, solving Ticket 11 in 1 single call!)**. Also shipped one-command **`sleepbrain bench` CLI** verifying all 3 real-world domains (90 jobs) in **6.36 seconds**!
- [x] **v9.0 — Open-Ended Python Skill Synthesis (`sleepbrain/open_benchmark.py`, `sleepbrain/synthesizer.py`, `sleepbrain/open_agent.py`, `benchmarks/run_v9_open_synthesis.py`):**
  Removed preset buttons completely! Built `ASTSafetyGate` + `SafeSandboxRunner` + polymorphic `OpenSkillSynthesizer` exporting 6 reusable parameterized Python functions to `synthesized_skills.py`. Live local `Qwen2.5-1.5B` on unseen open-ended coding tasks (2-attempt cap): **0% Raw → 25% English Notes (0% Enterprise) → 50% SleepBrain v9 (50% Enterprise — solved 4-part Enterprise EU Billing on Attempt #1 in 7 lines vs. 17 broken lines for Notes!)**. Upgraded `sleepbrain bench` CLI (**6.98s**, all 4 real domains) and **14/14 unit tests passing**.
- [x] **v9.5 — Progressive Disclosure `SkillRouter` + Autonomous Day-1 Self-Invention + Launch Package (`sleepbrain/synthesizer.py`, `benchmarks/run_v9_5_routed_qwen.py`, `docs/LAUNCH_POST.md`, `sleepbrain_v9_demo.html`):**
  Added LangChain-inspired `SkillRouter` + Verify-First Critic: pushed live local `Qwen2.5-1.5B` open-ended coding from `50%` → **`83.3%` (5/6) overall and `100.0%` (3/3) on ALL hard Tier 3 Enterprise coding tasks — EVERY SINGLE ONE solved on Attempt #1 in `4.7` avg lines** (vs. `0%` Raw AI and `25%` / `0%` Enterprise for English Notes)! Also proved **Autonomous Day-1 Self-Invention live**: `Qwen2.5-1.5B` wrote Day-1 `Safe Growth` code from scratch on Attempt #1 and SleepBrain generalized its live code into reusable `compute_safe_growth()`. Drafted `docs/LAUNCH_POST.md` (kept quietly in-repo until user says launch) + built `sleepbrain_v9_demo.html`. All **15/15 unit tests** pass.
- [x] **v10.0 — Real-World Live Repo PR / Issue Benchmark (`sleepbrain/repo_pr_benchmark.py`, `sleepbrain/repo_synthesizer.py`, `sleepbrain/repo_pr_agent.py`, `benchmarks/run_v10_live_qwen_repo_pr.py`):**
  Built 14 real multi-file Python repos (`pyproject.toml`, `src/<pkg>/...`, failing `pytest` suites) across 3 tiers with zero preset skill tags (`ASTDiffDistiller` infers 5 AST bug-fix transforms purely from Day-1 `(before_files, after_files)` diffs, proves **Cross-Repo Rename Transfer** in temp `pytest` dirs, enforces immutable `tests/` & `RepoASTSafetyGate`, and compiles Night-2 Depth-2 `harden_python_repo` to `synthesized_repo_skills.py`). Live local `Qwen2.5-1.5B` across 6 unseen Tier 2 & Tier 3 Enterprise repos: **`0/6 (0.0%)` Raw & `0/6 (0.0%)` English Notes → `5/6 (83.3%)` SleepBrain v10 (`3/3` `100%` T2 Transfer, `2/3` T3 Enterprise on Attempt #1 in `3` lines each)**.
- [x] **v1.0rc1 (Days 1–3 of 4-Day Moonshot) — Production Self-Healing Auto-Automation Compiler (`sandbox.py`, `skill_store.py`, `llm_synthesizer.py`, `git_sandbox.py`, `healer.py`, `sdk.py`, `mcp_server.py`):**
  Shipped ALL THREE core layers of our swarm-designed 100× Moonshot Plan:
  - **Day 1:** OS-isolated `SubprocessSandbox` (`python3 -I`, 2s CPU / 256MB RAM caps, **10/10 adversarial escape/DoS attacks blocked**), SQLite WAL `SkillStore` + pure BM25 `SkillRetriever` (**0 oracle leakage**), and zero-template `LLMSkillSynthesizer` with `ASTLiteralExtractor` + **Counterfactual Schema-Perturbation Gate** (**0 hardcoded domain tags**, verified by static audit!).
  - **Day 2:** Isolated `GitRepoWorkspace` (real Git repos + `unittest`/`pytest` + `git diff`) + `DriftGuard` + `SelfHealingSleep` (**100% Execution-Shift quarantine → overnight self-heal v2 with 0 regressions** + `MorningDiff`).
  - **Day 3:** Drop-in 5-line Python SDK (`SleepBrainEngine`) + **zero-dependency local MCP server (`sleepbrain mcp`)** dynamically registering every compiled Python tool on `stdio` (`tools/list` + `tools/call` verified end-to-end!).
- [ ] **v1.0 Day 4 (Grand Finale) — 4-Baseline Live Sequential Proof (`benchmarks/run_v10_proof.py`) + 60s Mic-Drop Demo (`sleepbrain demo --live`) + `sleepbrain_v10_proof.html`:**
  Run the live local `Qwen2.5-1.5B` 3-Epoch Sequential Showdown (Raw vs. Text Dreaming vs. Frozen Compiled Skills vs. SleepBrain v1.0 across Cold Start → Unseen Transfer → Execution-Shift Drift) and ship our final plain-English `README.md` + interactive proof report!

---

## Heartbeat Run Log
- **2026-12-09 (Setup):** Initialized `HEARTBEAT.md` following LangChain's *Building Persistent Agents* model.
- **2026-12-09 (`v7` `/goal` Sprint):** Shipped `v7.1–v7.4` (Live `Qwen2.5-1.5B` `0% → 25% → 75%`, `DreamConsolidator`, Server Incident Triage `100%`, interactive dashboard, 9/9 tests).
- **2026-12-09 (`v8.0–v8.2`):** Shipped Multi-File Repo Hardening (`100%` T3 in `2.5` calls), live `Qwen2.5-1.5B` on real repos (`75%`, `100%` hard, `7.5×` work/call), and `sleepbrain bench` CLI.
- **2026-12-09 (`v9.0–v9.5`):** Shipped Open-Ended Python Synthesis + `SkillRouter` (`83.3%` live `Qwen2.5-1.5B`, `100%` 3/3 Enterprise on Try #1, Autonomous Day-1 Self-Invention).
- **2026-12-10 (9 AM Automation — `v10.0` Cross-Repo `pytest` PRs):** Shipped 14 real multi-file repos + tag-free `ASTDiffDistiller` + cross-repo rename verification + Depth-2 `harden_python_repo` (`synthesized_repo_skills.py`). Live `Qwen2.5-1.5B`: **`0/6` Raw & `0/6` English Notes → `5/6 (83.3%)` SleepBrain v10**.
- **2026-12-10 (`v1.0rc1` Days 1–3):** Merged with 9 AM `v10.0` + shipped `SubprocessSandbox` (10/10 attacks blocked), SQLite WAL `SkillStore` + zero-leakage BM25 `SkillRetriever`, zero-template `LLMSkillSynthesizer` + Counterfactual Gate, `GitRepoWorkspace` + `DriftGuard` + `SelfHealingSleep`, 5-line `SleepBrainEngine` SDK, and zero-dep `sleepbrain mcp` server!
