# SleepBrain — Persistent Research Heartbeat

> Inspired by LangChain's *Building Persistent Agents* (Dec 8, 2026), this file is the living checklist that drives our autonomous research loop between conversations.

## North-Star Goal (Target Date: 2027-01-07)
Turn **SleepBrain** (`rbrossiii-lang/sleepbrain`) into the category-defining open-source **Local Self-Healing Auto-Automation Compiler (Skill Cache) for AI Agents** — plugging into Claude Code, Cursor, LangGraph, or local models via a 5-line SDK (`SleepBrainEngine`) and zero-dependency MCP server (`sleepbrain mcp`) to turn slow, repetitive AI reasoning into `<100ms`, `$0` verified local Python tools overnight during Sleep, and **automatically detect format/code drift, quarantine stale tools, and self-heal them overnight with zero regressions**.

### Measurable Success Metrics (Verified on `v1.0.0`)
- **4-Baseline Live Local AI Proof (`Qwen2.5-1.5B`, `$0.00` spend, zero oracle leakage, `benchmarks/v10_results.json`):**
  - Raw AI: `0/16 (0.0%)` | `4,251` tokens | `12,996 ms/task`
  - Written English-Note Dreaming: `0/16 (0.0%)` | `5,539` tokens (**-30.3% token bloat**)
  - Frozen Compiled Skills: `6/16 (37.5%)` — shatters permanently (`1/4`) after Day 3 drift
  - **SleepBrain v1.0.0:** **`9/16 (56.2%)`** | **`4/4 (100%)` Day 2 (`76.9ms`, `0` tokens)** | **`3/3` drifted skills quarantined & self-healed to `v2` overnight (0 regressions)** | **`4/4 (100%)` Post-Heal Wave (`85.4ms`, `0` tokens)** | **`+52.2%` tokens saved** | **`2.2×` faster overall**.
- **Cross-Repo Real `pytest` PRs (`v10.0`):** Live `Qwen2.5-1.5B`: **`0/6` Raw & `0/6` English Notes → `5/6 (83.3%)` SleepBrain** (`3/3` `100%` unseen Tier 2 transfer, `2/3` Tier 3 Enterprise on Attempt #1 in 3 lines).
- **Security & Skeptic-Proof Core:** `SubprocessSandbox` blocks **10/10** adversarial escape/DoS attacks; static audit enforces **0 oracle leakage** and **0 hardcoded domain tags**; **29/29 unit & integration tests passing**.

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
- [x] **v1.0.0 Day 4 (Grand Finale) — 4-Baseline Live Sequential Proof + 60s Demo + Offline Proof Report (`telemetry.py`, `demo.py`, `run_v10_proof.py`, `build_v10_report.py`, `sleepbrain_v10_proof.html`):**
  Fixed cross-schema self-healing regression replay (`persist=False` + AST default-kwarg binding). Ran the live 4-baseline `Qwen2.5-1.5B` 3-epoch + post-heal proof (`434s` on 2-core CPU, `$0.00` spend, zero oracle leakage): **Raw AI `0/16 (0%)` (`4,251` tok)** | **Written Notes `0/16 (0%)` (`5,539` tok, `-30.3%` bloat!)** | **Frozen Skills `6/16 (37.5%)` (`1/4` after drift)** | **SleepBrain v1.0 `9/16 (56.2%)` (`4/4` Day 2, `3/3` drift quarantined & self-healed to `v2` overnight with 0 regressions, `4/4` `100%` Post-Heal Wave in `<100ms` with `0` tokens, `+52.2%` token reduction, `2.2×` faster)**. Shipped `sleepbrain demo [--live]`, offline `sleepbrain_v10_proof.html`, and final `v1.0.0` README + Claude Code/Cursor MCP docs.
- [ ] **v1.1.0 — Surgical AST/Line-Diff Repo PR Editor + Real Open-Source GitHub Issue Replay:**
  Upgrade `RepoPRAgent` (`sleepbrain/repo_pr_agent.py`) from whole-file string overwrites to surgical AST function/line-diff patching so live `Qwen2.5-1.5B` solves hybrid multi-file repos (`ent_feature_store` novel `clean_tag` bug → `6/6` `100%` target), AND build a real public GitHub issue replay harness that clones real open-source Python bugs with failing `pytest` suites and proves SleepBrain compiles reusable fixes overnight.
- [ ] **v1.2.0 — Live MCP Self-Healing Loop & Real Agent Harness Proof (`sleepbrain mcp`):**
  Build an end-to-end automated harness simulating a real external AI agent (Claude Code / Cursor style MCP client) calling `sleepbrain mcp` over `stdio` across 3 simulated days: Day 1 cold start → overnight Sleep compiles `skill:<name>` → Day 2 instant `<100ms` `$0` MCP hits → Day 3 sudden schema/API drift triggers live `DriftGuard` quarantine → overnight `SelfHealingSleep` heals to `v2` (0 regressions) → Day 4 seamless `v2` MCP recovery. Export live latency/token proof to `benchmarks/v12_mcp_self_heal.json`.
- [ ] **v1.3.0 — Multi-Step Composite Skill Chaining & Autonomous Cost-Router:**
  Upgrade `LLMSkillSynthesizer` and `SleepBrainEngine` to detect recurring multi-tool chains (`skill_A → skill_B → skill_C`) in execution logs, fuse them into single verified composite Python tools during Sleep, and automatically route repeat work to `<100ms` `$0` local tools while escalating only truly novel tasks to an LLM — proving 60–80%+ real token reduction on multi-day agent workloads.
- [ ] **v1.4.0 — Adversarial Red-Team Gauntlet & Launch-Ready Public Proof Refresh:**
  Run a brutal red-team suite (prompt injection inside data payloads, adversarial file/schema drift, malicious code synthesis attempts, static anti-leakage & zero-template audits) against all `v1.0–v1.3` modules, regenerate `sleepbrain_v10_proof.html` from real measured JSONs, and polish `docs/LAUNCH_POST.md` (keep private in-repo until January 7, 2027 or explicit user approval).

---

## 100× Operating Doctrine (Non-Negotiable Every Autonomous Run)
1. **Compound Exponentially:** Every 9:00 AM / 5:00 PM run must ship a step-function leap — never cosmetic tweaks or toy benchmarks.
2. **Use Parallel Subagents When Valuable:** Spawn a Frontier Scout, Builder, and **Adversarial Red-Team Skeptic** in parallel on big leaps so every new capability is attacked before shipping.
3. **5 Non-Negotiable Engineering Rules:**
   - **Zero Oracle Leakage:** Retrievers/routers/prompts must never peek at expected answers.
   - **Zero Hardcoded Domain Tags / Templates:** Generalize purely from execution/AST diffs.
   - **Deterministic Verification Only:** Never trust small models to self-judge — verify inside `SubprocessSandbox` / `pytest` / counterfactual perturbation checks.
   - **Honest Measured Numbers First:** Always report real executed local numbers; explicitly badge any cloud cost projections as modeled.
   - **1-Command Reproducibility:** Always `git pull --rebase origin main` first, install via `pip install -e . --no-deps` (+ `pytest`), run `python3 -m unittest discover -s tests -v`, verify `sleepbrain demo`, and push cleanly to `main`.
4. **Stay Quiet Publicly Until Launch:** Never post on X, Hacker News, or public forums — update `docs/LAUNCH_POST.md` quietly in-repo until **January 7, 2027** or explicit user approval.

---

## Heartbeat Run Log
- **2026-12-09 (Setup):** Initialized `HEARTBEAT.md` following LangChain's *Building Persistent Agents* model.
- **2026-12-09 (`v7` `/goal` Sprint):** Shipped `v7.1–v7.4` (Live `Qwen2.5-1.5B` `0% → 25% → 75%`, `DreamConsolidator`, Server Incident Triage `100%`, interactive dashboard, 9/9 tests).
- **2026-12-09 (`v8.0–v8.2`):** Shipped Multi-File Repo Hardening (`100%` T3 in `2.5` calls), live `Qwen2.5-1.5B` on real repos (`75%`, `100%` hard, `7.5×` work/call), and `sleepbrain bench` CLI.
- **2026-12-09 (`v9.0–v9.5`):** Shipped Open-Ended Python Synthesis + `SkillRouter` (`83.3%` live `Qwen2.5-1.5B`, `100%` 3/3 Enterprise on Try #1, Autonomous Day-1 Self-Invention).
- **2026-12-10 (9 AM Automation — `v10.0` Cross-Repo `pytest` PRs):** Shipped 14 real multi-file repos + tag-free `ASTDiffDistiller` + cross-repo rename verification + Depth-2 `harden_python_repo` (`synthesized_repo_skills.py`). Live `Qwen2.5-1.5B`: **`0/6` Raw & `0/6` English Notes → `5/6 (83.3%)` SleepBrain v10**.
- **2026-12-10 (`v1.0.0` 4-Day Moonshot Complete!):** Shipped `SubprocessSandbox` (10/10 attacks blocked), SQLite WAL `SkillStore` + zero-leakage BM25, zero-template `LLMSkillSynthesizer` + Counterfactual Gate, `DriftGuard` + `SelfHealingSleep` (cross-schema verified), 5-line SDK, zero-dep `sleepbrain mcp` server, `sleepbrain demo [--live]`, `sleepbrain_v10_proof.html`, and 4-baseline live `Qwen2.5-1.5B` proof (**Raw `0%` / Notes `0%` (`-30.3%` token bloat) / Frozen `37.5%` → SleepBrain v1.0 `56.2%` (`100%` Day 2 & `100%` Post-Heal Wave, `+52.2%` tokens saved, `3/3` drifted tools self-healed)**)!
