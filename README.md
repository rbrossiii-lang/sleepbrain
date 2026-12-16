# SleepBrain v1.5.0 — Local Self-Healing Auto-Automation Compiler for AI Agents

**Turn repetitive AI agent workflows into verified, `<100ms` local Python tools overnight (or automatically in the background) — with multi-process WAL concurrency, Zero-Trust portable SkillPacks, cross-framework quarantine, and self-healing when formats or APIs change.**

Most persistent agents in late 2026 "dream" by rewriting **written English notes** — which bloats prompts and silently breaks when schemas or codebases change. **SleepBrain** compiles proven workflows and repository bug fixes into **AST-verified, subprocess-sandboxed Python tools** exposed via a **5-line Python SDK** (OpenAI, Anthropic, LangGraph, MCP), a **zero-dependency local MCP server (`sleepbrain mcp`)**, a **background Dream Watch daemon (`sleepbrain watch`)**, and **signed Zero-Trust portable SkillPacks (`sleepbrain pack` / `import`)**.

---

## Instant 2-Command Quickstart (Zero Cloud API Keys)
```bash
pip install -e .
sleepbrain demo          # ~1.5s 6-act self-healing showdown (no model download needed)
sleepbrain demo --live   # ~15–35s live local Qwen2.5-1.5B showdown
sleepbrain bench         # ~27s 8-domain reproducible benchmark incl. MCP self-heal & Composite Chain Router
sleepbrain mcp           # Start zero-dep JSON-RPC 2.0 MCP server on stdio (11 tools + live Watch sync)
sleepbrain sleep         # Run overnight Sleep compilation, healing & pruning on .sleepbrain
sleepbrain watch         # Run interrupt-safe background Dream Watch daemon over SQLite WAL
sleepbrain pack -o team.sbpack.json --signing-key "$KEY"   # Export deterministic signed SkillPack
sleepbrain import team.sbpack.json --signing-key "$KEY" --require-signature  # Zero-Trust verify & install
sleepbrain replay        # Inspect curated real open-source GitHub bug specs
```

---

## Measured Proof Highlights (`$0.00` Actual Local Spend)

### 1. Background Dream Watch, 4-Process WAL Contention, Portable SkillPacks & Multi-Framework (`v1.5.0`, `benchmarks/v15_concurrent_watch_pack.json`)
- **4 Parallel OS Processes Under Live SQLite WAL Contention (`2` Wake Callers + `1` Trace/Chain Writer + `1` `DreamWatchDaemon`):** **`40/40` concurrent Wake wins preserved (`0` lost writes, `0` `SQLITE_BUSY`/worker errors)** at **`79.05ms` Wake P50 (`89.98ms` P95)** while Sleep compiled & fused new skills continuously in background (`2.18s` wall clock).
- **Zero-Trust Portable SkillPacks (`sleepbrain.pack.v1`, `.sbpack.json`):** Bit-for-bit deterministic export with automatic dependency closure (`13.65ms`), full AST + contract + `in`/`out` counterfactual schema perturbation + composite step-equivalence replay before any DB mutation (`964.43ms`), `81.79ms` post-import execution, and **`8/8 (100%)` Red-Team attacks blocked**.
- **Shared-WAL Multi-Framework Self-Healing Loop (`OpenAI` + `Anthropic` + `LangGraph` + `MCP`):** OpenAI tool hit (`77.85ms`) → Anthropic triggers contract drift quarantine → OpenAI immediately blocked → Background `DreamWatchDaemon` heals atomic + re-fuses composite in **`612.14ms`** → LangGraph runs healed composite `v2` (`86.52ms`) & MCP runs atomic `v2` (`78.58ms`).

### 2. Multi-Day Composite Pipelines & Cost-Router on Qwen2.5-1.5B (`benchmarks/v13_composite_router.json`)

| Strategy | Accuracy (15 tasks / 4 days) | LLM Calls | Total Tokens | Skill Hits | Wall Clock |
| --- | --- | --- | --- | --- | --- |
| `raw_qwen` (no cache) | 8/15 (53.3%) | 15 | 4,537 | 0 | 129.0s |
| `text_dreaming` (English notes) | 14/15 (93.3%) | 15 | 5,473 | 0 | 141.9s |
| `atomic_sleepbrain` (`v1.2`) | 8/15 (53.3%) | 15 | 4,537 | 0 | 126.2s |
| **`sleepbrain_v13` (Composite + Router)** | **15/15 (100.0%)** | **7** (**-53.3%**) | **1,871** (**-58.8% vs Raw / -65.8% vs Notes**) | **8** | **47.3s (2.73x / 3.00x)** |

* **Day 4 Recovery Wave (`v2` Re-Fused Composites + Wake Chain):** **5/5 in `0` LLM calls and `0` tokens** (`607.76ms` total, `87.0ms–91.1ms` per `composite_hit`, `$0.00` actual local spend on `Qwen2.5-1.5B-Instruct-Q4_K_M`).
* **Explicitly Badged MODELED Cloud Equivalence (if run on cloud APIs at list rates using exact measured token counts):** `gpt-4o`: **$0.007355** total (**$0.335 / 1k steady**) vs Raw `$0.019142` (`$1.2867 / 1k`) and Text Dreaming `$0.022255` (`$1.5075 / 1k`); `claude-3.5-sonnet`: **$0.009897** total (**$0.449 / 1k steady**) vs Raw `$0.026091` (`$1.753 / 1k`). Day 4 recovery wave costs **$0.00** everywhere.

### 3. Real External Agent Over `sleepbrain mcp` Stdio (`benchmarks/v12_mcp_self_heal.json`)
Measured 100% locally across **6 restarted OS `stdio` subprocesses** (`MCPStdioClient` → `sleepbrain mcp`) using **`Qwen2.5-1.5B-Instruct-Q4_K_M`** (`2-core CPU, 7.8GB RAM, $0.00 actual local spend`, zero oracle leakage, `day1_shared_cold_start: true` with verified Day-1 traces recorded via `sleepbrain_record_trace`):

| Baseline (`Qwen2.5-1.5B` Live) | Day 2: Unseen Transfer | Day 4: Post-Drift Recovery | Overall Pass | Total Tokens (vs Raw) | Avg Skill RTT (`0` Tok) | Modeled Steady-State Cloud (1k Tasks)* |
|---|---:|---:|---:|---:|---:|---:|
| **Raw AI (`raw_agent`)** | `1/4` (`25%`) | `0/4` (`0%`) | `1/16` (`6.2%`) | `4,249` | `12,813.6 ms` | `$1.405` (GPT-4o) / `$1.991` (Sonnet 3.5) |
| **Frozen MCP (`frozen_mcp`)** | `4/4` (`100%`) | `0/4` (**0% shattered!**) | `4/16` (`25.0%`) | `1,068` (`-74.9%`) | — | — |
| **SleepBrain v1.2 (`sleepbrain_mcp`)** | **`4/4` (`100%`)** | **`4/4` (`100%` self-healed `v2`!)** | **`8/16` (`50.0%`)** | **`2,286` (`-46.2%`)** | **`89.21 ms`** (`100.96 ms` max) | **`$0.00` (local & modeled steady-state)** |

* **Persistent Cross-Restart Self-Healing:** Night 1 compiles 4 `skill:<name>` tools over `stdio`; Day 3 schema/format drift triggers both declarative JSON `output_contract` quarantines (`3/3`) and client `sleepbrain_report_drift` quarantine (`1/1`); Night 3 `SelfHealingSleep` promotes all `4/4` to `v2` with **0 regressions** (emitting `notifications/tools/list_changed`); Day 4 executes `4/4 (100%)` in `<101ms` with **`0` LLM tokens** and exact lifetime telemetry preserved in SQLite WAL.
* *Modeled cloud cost disclaimer:* All runs executed 100% locally at `$0.00` spend; the right-most column applies public list token rates strictly to our exact measured Day 2 / Day 4 steady-state token counts.

---

### 4. Surgical Cross-Repo `pytest` PRs & Real GitHub Replay (`benchmarks/v11_*.json`)
Measured 100% locally on **`Qwen2.5-1.5B-Instruct-Q4_K_M`** (`2-core CPU, $0.00 actual spend`, zero oracle leakage, `TracebackLocalizer` + `SurgicalRepoEditor`):

| System (Same Live `Qwen2.5-1.5B`) | Day-1 `Probe A` | Unseen Tier 2 | Tier 3 Enterprise | Overall Pass | Total Tokens | Total Time |
|---|---:|---:|---:|---:|---:|---:|
| **AI Alone (Surgical)** | — | `0/3` (`0%`) | `0/3` (`0%`) | `0/6` (`0.0%`) | `8,833` | `236.9s` |
| **Written Notes (Surgical)** | — | `1/3` (`33%`) | `0/3` (`0%`) | `1/6` (`16.7%`) | `10,302` (`+16.6%` bloat) | `309.4s` |
| **SleepBrain v1.1 (Surgical)** | **`1/1` (`mini_worker`, Try #1)** | **`3/3` (`100%`)** | **`3/3` (`100%`)** | **`6/6` (`100.0%`)** | **`4,252` (`-58.7%` vs Notes)** | **`125.7s` (`2.46×` faster)** |

* **Zero-Template Real Open-Source GitHub Replay (`benchmarks/v11_github_replay_results.json`):** Cloned historical `{fix_commit}~1` bugs with failing upstream `pytest` suites overlaid strictly from `{fix_commit}` test files: live `Qwen2.5-1.5B` solved **`more-itertools@73b4b905e7`** (`1/3` overall) on Attempt 1 in `17.45s` (`526` tokens) and dynamically synthesized + `SubprocessSandbox.run_repo`-verified `guard_param_repeat` without hardcoded templates.

---

### 5. 4-Baseline Sequential Drift Showdown (`benchmarks/run_v10_proof.py`)
Measured 100% locally on **`Qwen2.5-1.5B-Instruct-Q4_K_M`** (`2-core CPU, 7.8GB RAM, $0.00 actual spend`, zero oracle leakage, `epoch1_shared_cold_start: true` with verified Day-1 traces shared identically across all 3 memory-enabled baselines):

| System (Same Live `Qwen2.5-1.5B`) | Day 1: Cold Start | Day 2: Unseen Schemas | Day 3: Format Drift | Day 3B: Post-Heal | Overall Pass | Total Tokens (vs Raw) | Avg ms / Task |
|---|---:|---:|---:|---:|---:|---:|---:|
| **AI Alone (`raw_qwen`)** | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/16` (`0.0%`) | `4,251` (`+0.0%`) | `12,996 ms` |
| **Written Notes (`text_dreaming`)** | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/16` (`0.0%`) | `5,539` (**`-30.3%` bloat!**) | `13,629 ms` |
| **Fixed Skills (`frozen_skills`)** | `0/4` (`0%`) | `4/4` (`100%`) | `1/4` (`25%`) | `1/4` (`25%`) | `6/16` (`37.5%`) | `1,009` (`+76.3%`) | `3,080 ms` |
| **SleepBrain v1.0 (`sleepbrain_v1`)** | `0/4` (`0%`) | **`4/4` (`100%`)** | `1/4` (`3/3 quarantined`) | **`4/4` (`100%` self-healed!)** | **`9/16` (`56.2%`)** | **`2,032` (`+52.2%` saved)** | **`5,917 ms` (`2.2×` faster)** |

* Open `sleepbrain_v15_proof.html` (generated strictly from measured JSONs and live Gauntlet execution) for unified interactive charts across `v1.0–v1.5`.

---

## 5-Line Drop-In Python SDK (`sleepbrain/sdk.py`)
```python
from sleepbrain import SleepBrainEngine

sb = SleepBrainEngine("./.sleepbrain")
sb.start_watch()                                         # Optional background Dream Watch daemon over WAL
sb.record_trace("Parse euro prices", wake_code, sample_in, verified_out)
res = sb.dispatch_tool_call(openai_or_anthropic_or_langgraph_payload)  # Cross-framework DriftGuard + Sandbox
sb.export_pack(["skill_parse_euro_prices"], output_path="team.sbpack.json", signing_key="secret")
```

---

## Drop-In Local MCP Server (`sleepbrain mcp`, Zero External Dependencies)
Plug SleepBrain directly into **Claude Code** or **Cursor** over `stdio`:

**Claude Code:**
```bash
claude mcp add sleepbrain -- sleepbrain mcp --workspace .sleepbrain
```

**Cursor (`.cursor/mcp.json`):**
```json
{
  "mcpServers": {
    "sleepbrain": {
      "command": "sleepbrain",
      "args": ["mcp", "--workspace", ".sleepbrain"]
    }
  }
}
```

- **11 Core Tools:** `sleepbrain_record_trace`, `sleepbrain_record_chain`, `sleepbrain_route_task`, `sleepbrain_retrieve_skills`, `sleepbrain_report_drift`, `sleepbrain_attach_drift_fix`, `sleepbrain_dream_now`, `sleepbrain_morning_diff`, `sleepbrain_export_pack`, `sleepbrain_import_pack` (inline-only Zero-Trust verification), `sleepbrain_watch_status`
- **Dynamic Compiled Tools:** Every verified Sleep-compiled atomic (`skill:<name>`) or fused composite pipeline automatically registers in `tools/list` (with lifted parameter schemas + `notifications/tools/list_changed` push alerts on compile/fuse/quarantine/heal or external background Watch updates!)
- **Resources:** `sleepbrain://compiled_skills.py`, `sleepbrain://morning_diff`, `sleepbrain://skill_store/stats`, `sleepbrain://watch_status`

---

## Full Reproducibility
```bash
python3 -m unittest discover -s tests -v                             # 68/68 unit, concurrency, Watch, Pack, Red-Team & MCP tests
sleepbrain bench                                                    # 8-domain deterministic benchmark suite (~27s)
sleepbrain demo                                                     # 6-act self-healing compiler demo (<100ms compiled hits)
PYTHONPATH=. python3 benchmarks/run_v15_concurrent_watch_pack.py    # 4-proc WAL, Watch, Zero-Trust Pack & Multi-Framework benchmark
PYTHONPATH=. python3 benchmarks/build_v15_report.py                 # Rebuilds sleepbrain_v15_proof.html, v14 & v10 proofs
PYTHONPATH=. python3 benchmarks/run_v13_composite_router.py         # Live Qwen2.5-1.5B 4-baseline composite & cost-router proof
PYTHONPATH=. python3 benchmarks/run_v12_mcp_self_heal.py            # Live Qwen2.5-1.5B 6-process OS stdio MCP self-heal proof
```
