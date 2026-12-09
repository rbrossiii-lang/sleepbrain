# SleepBrain v7: Persistent Self-Compiling Agent Engine ("Code-Compiling Sleep")

## Why We Built This
Most persistent agents in late 2026 "dream" by tidying up **written English notes** — which Epoch AI's December 7, 2026 EBR-bench report showed hits a hard ceiling on **procedural, multi-step work**.

**SleepBrain** goes one level deeper in a single installable Python package (`pip install -e .`):
1. **Verify-First Sandbox Gate (v4):** Eliminates false world-model rules and repeat loops before trusting any action (closing the **26×–270× false-rule gap** measured across 230 real ARC-AGI-3 human vs. frontier-AI runs).
2. **Executable Code-Compiling Sleep (v5–v6):** Replays winning traces offline during Sleep, compiles recurring multi-step workflows into **real, runnable Python functions** (`compiled_tools.py`, `compiled_ops_tools.py`), and stacks Depth-2 & Depth-3 composite tools on top of earlier ones.
3. **Persistent Dreaming Consolidator (v7):** Domain-agnostic offline Dreamer (`sleepbrain/dreamer.py`) that persists execution traces (`traces.jsonl`), compiles new tools, merges duplicates with parent rewiring, and prunes stale unused leaf tools safely.

---

## v7.1 Headline Result: Live Local AI (`Qwen2.5-1.5B-Instruct`, Zero API Keys)
Tested **one live local open-source model** (`models/qwen2.5-1.5b-instruct-q4_k_m.gguf`) head-to-head on 4 messy business data pipelines under a strict **5-call budget** (`benchmarks/run_v7_live_qwen.py`):

| Condition (Same Live `Qwen2.5-1.5B`, Max 5 Calls) | Overall Wins | Hard Enterprise Jobs (T2–T3) | Avg LLM Calls | Work Done / Call |
|---|---:|---:|---:|---:|
| **Raw `Qwen2.5-1.5B`** (Primitives only) | `0/4` (`0.0%`) | `0/3` (`0.0%`) | `5.00` | `1.0×` |
| **`Qwen2.5-1.5B` + English Notes** (Written playbook) | `1/4` (`25.0%`) | `0/3` (`0.0%`) | `4.25` | `1.0×` |
| **`Qwen2.5-1.5B` + SleepBrain v7** (Compiled Python Tools) | **`3/4` (`75.0%`)** | **`3/3` (`100.0%`)** | **`2.50`** | **`4.8×`** |

* Solved **Enterprise CRM ETL + Rollup** in **1 single LLM call** (`tool_08()`) and **Enterprise Invoice ETL + Rollup** in **2 LLM calls** (`tool_08() -> tool_05()`).

---

## v6 & v7.3 Cross-Domain Generalization (Zero Core Compiler Changes)
The **exact same** Sleep compiler & `DreamConsolidator` tested across two completely different real-world domains (30 jobs each, strict 5-call cap):

| Domain (30 Jobs, Max 5 Calls) | Raw Primitives | English Notes | **SleepBrain v6/v7** | Auto-Written Python Tools |
|---|---:|---:|---:|---|
| **Business Data & Invoices** (`benchmarks/run_v6_real_workflows.py`) | `50.0%` (`30%` T3) | `50.0%` (`30%` T3) | **`100.0%` (30/30)** — T3 in **`2.2` calls** | **8 runnable functions** (`compiled_tools.py`, Depth 3) |
| **Server Log & Incident Triage** (`benchmarks/run_v7_ops_triage.py`) | `56.7%` (`10%` T3) | `56.7%` (`10%` T3) | **`100.0%` (30/30)** — T3 in **`3.9` calls** | **8 runnable functions** (`compiled_ops_tools.py`, Depth 3) |
| **Visual Procedural Blueprints** (`benchmarks/run_v5_procedural.py`) | `33.3%` (`0%` T2–T3) | `33.3%` (`0%` T2–T3) | **`100.0%` (30/30)** — 138 steps in **11 clicks** | **5-level hierarchy** (`compiled_skills.json`) |

---

## Quick Start
```bash
pip install -e .
python3 -m unittest discover -s tests -v
python3 benchmarks/run_v6_real_workflows.py
python3 benchmarks/run_v7_ops_triage.py
python3 benchmarks/run_v7_live_qwen.py   # Requires local Qwen2.5-1.5B GGUF in models/
```
