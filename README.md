# SleepBrain v1.0.0 — Local Self-Healing Auto-Automation Compiler for AI Agents

**Turn repetitive AI agent workflows into verified, `<100ms` local Python tools overnight — with automatic drift quarantine and self-healing when formats or APIs change.**

Most persistent agents in late 2026 "dream" by rewriting **written English notes** — which bloats prompts and silently breaks when schemas or codebases change. **SleepBrain** compiles proven workflows into **AST-verified, subprocess-sandboxed Python tools** exposed via a **5-line Python SDK** or a **zero-dependency local MCP server (`sleepbrain mcp`)**.

---

## Instant 2-Command Quickstart (Zero Cloud API Keys)
```bash
pip install -e .
sleepbrain demo          # ~1.5s 6-act self-healing showdown (no model download needed)
sleepbrain demo --live   # ~35s live local Qwen2.5-1.5B showdown
```

---

## Live Proof: 4-Baseline Sequential Showdown (`benchmarks/run_v10_proof.py`)
Measured 100% locally on **`Qwen2.5-1.5B-Instruct-Q4_K_M`** (`2-core CPU, 7.8GB RAM, $0.00 actual spend`, zero oracle leakage, `epoch1_shared_cold_start: true` with verified Day-1 traces shared identically across all 3 memory-enabled baselines):

| System (Same Live `Qwen2.5-1.5B`) | Day 1: Cold Start | Day 2: Unseen Schemas | Day 3: Format Drift | Day 3B: Post-Heal | Overall Pass | Total Tokens (vs Raw) | Avg ms / Task |
|---|---:|---:|---:|---:|---:|---:|---:|
| **AI Alone (`raw_qwen`)** | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/16` (`0.0%`) | `4,251` (`+0.0%`) | `12,996 ms` |
| **Written Notes (`text_dreaming`)** | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/4` (`0%`) | `0/16` (`0.0%`) | `5,539` (**`-30.3%` bloat!**) | `13,629 ms` |
| **Fixed Skills (`frozen_skills`)** | `0/4` (`0%`) | `4/4` (`100%`) | `1/4` (`25%`) | `1/4` (`25%`) | `6/16` (`37.5%`) | `1,009` (`+76.3%`) | `3,080 ms` |
| **SleepBrain v1.0 (`sleepbrain_v1`)** | `0/4` (`0%`) | **`4/4` (`100%`)** | `1/4` (`3/3 quarantined`) | **`4/4` (`100%` self-healed!)** | **`9/16` (`56.2%`)** | **`2,032` (`+52.2%` saved)** | **`5,917 ms` (`2.2×` faster)** |

* **Key Finding 1 (Written Notes Bloat):** Text-memory dreaming burned **30.3% more tokens** than raw AI while still scoring **0%**.
* **Key Finding 2 (Drift Survival):** When formats mutated on Day 3, Frozen Skills crashed (`1/4` permanently broken), while SleepBrain’s `DriftGuard` **quarantined 3/3 drifted skills**, `SelfHealingSleep` **healed all 3/3 to `v2` overnight with 0 regressions**, and Day 3B ran **4/4 (100%) in `<100ms` with 0 AI tokens**.
* Open `sleepbrain_v10_proof.html` (generated directly from `benchmarks/v10_results.json`) for interactive charts, `v1 → v2` Python diffs, and clearly badged modeled cloud-API equivalents.

---

## 5-Line Drop-In Python SDK (`sleepbrain/sdk.py`)
```python
from sleepbrain import SleepBrainEngine

sb = SleepBrainEngine("./.sleepbrain")
sb.record_trace("Parse euro prices", wake_code, sample_in, verified_out)
diff = sb.sleep(day=1)                                   # AST-lifts + counterfactual-verifies in SubprocessSandbox
ok, out, msg = sb.call_skill("skill_parse_euro_prices", new_rows, field="total_eur")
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

- **Core Tools:** `sleepbrain_record_trace`, `sleepbrain_retrieve_skills`, `sleepbrain_dream_now`, `sleepbrain_morning_diff`
- **Dynamic Compiled Tools:** Every verified Sleep-compiled Python function automatically registers in `tools/list` as `skill:<name>`!
- **Resources:** `sleepbrain://compiled_skills.py`, `sleepbrain://morning_diff`

---

## Full Reproducibility
```bash
python3 -m unittest discover -s tests -v              # 29/29 unit + sandbox + MCP + pytest tests
sleepbrain bench                                      # 5-domain benchmark suite
sleepbrain demo --live                                # 6-act live local Qwen2.5-1.5B showdown
PYTHONPATH=. python3 benchmarks/run_v10_proof.py      # Full 4-baseline live sequential proof (~7 min on 2-core CPU)
python3 benchmarks/build_v10_report.py                # Rebuilds offline sleepbrain_v10_proof.html
```
