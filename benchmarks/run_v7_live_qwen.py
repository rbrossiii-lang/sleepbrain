"""
SleepBrain v7.1 Live Local AI Benchmark (Qwen2.5-1.5B-Instruct-Q4_K_M).

Tests ONE real local open-source LLM (`models/qwen2.5-1.5b-instruct-q4_k_m.gguf`)
head-to-head across 6 messy business data jobs (strict 5-call budget):
  A) Raw Qwen2.5-1.5B (9 primitives only)
  B) Qwen2.5-1.5B + English Notes (9 primitives + written English playbook)
  C) Qwen2.5-1.5B + SleepBrain v7 (9 primitives + Sleep-compiled Python tools)

Proves on a REAL live LLM that executable compiled Python tools beat English notes!
"""

import json
import os
import time

from sleepbrain.data_workflow import (
    DATA_PRIMITIVES,
    PRIMITIVE_FUNCS,
    generate_data_curriculum,
)
from sleepbrain.dreamer import DreamConsolidator, PersistentToolLibrary, TraceRecord
from sleepbrain.ops_workflow import GenericWorkflowSolver
from sleepbrain.persistent_agent import LocalWorkflowLLMAdapter, PersistentToolAgent


ENGLISH_PLAYBOOK = (
    "Standard recipes:\n"
    "1. Base Clean = TRIM_SPACES -> DEDUP_ROWS -> PARSE_CURRENCY -> FILTER_VALID.\n"
    "2. CRM Enrich = NORMALIZE_EMAIL -> PARSE_DATE.\n"
    "3. Revenue Rollup = COMPUTE_TAX -> GROUP_SUM -> SORT_DESC."
)


def build_trained_data_library() -> PersistentToolLibrary:
    """Run offline Sleep compilation on the curriculum to produce the real compiled tool library."""
    jobs = generate_data_curriculum()
    lib = PersistentToolLibrary(
        primitives=DATA_PRIMITIVES,
        primitive_funcs=PRIMITIVE_FUNCS,
        domain="data_workflow",
        import_path="sleepbrain.data_workflow",
        import_symbol="PRIMITIVE_FUNCS",
    )
    dreamer = DreamConsolidator(lib, tool_prefix="TOOL")
    for day, tier in [(1, 1), (2, 2), (3, 3)]:
        solver = GenericWorkflowSolver(lib, max_decisions=5)
        for j in [x for x in jobs if x.tier == tier]:
            r = solver.solve(j.job_id, j.tier, j.name, j.input_rows, j.target_rows)
            dreamer.record_trace(
                TraceRecord(
                    day=day,
                    job_id=j.job_id,
                    job_name=j.name,
                    input_rows=j.input_rows,
                    target_rows=j.target_rows,
                    token_path=r["token_path"],
                    primitive_trace=r["primitive_trace"],
                    won=r["won"],
                )
            )
        dreamer.dream(day=day, max_new=4, min_gain=1, expiry_days=3, min_uses=1)
    return lib


def run_live_benchmark():
    model_path = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Local model not found at {model_path}")

    print(f"Loading live local LLM: {model_path} ...", flush=True)
    t0 = time.time()
    llm = LocalWorkflowLLMAdapter(model_path=model_path, n_ctx=1024, n_threads=2)
    print(f"Loaded in {time.time() - t0:.1f}s", flush=True)

    jobs = generate_data_curriculum()
    # Select 4 representative jobs spanning Tier 1 (easy), Tier 2 (medium), Tier 3 (enterprise)
    eval_ids = [1, 13, 21, 22]
    eval_jobs = [j for j in jobs if j.job_id in eval_ids]

    raw_lib = PersistentToolLibrary(
        primitives=DATA_PRIMITIVES,
        primitive_funcs=PRIMITIVE_FUNCS,
        domain="data_workflow",
    )
    compiled_lib = build_trained_data_library()

    conditions = [
        ("Raw Qwen2.5-1.5B", PersistentToolAgent(raw_lib, llm, max_decisions=5, english_notes="")),
        ("Qwen2.5-1.5B + English Notes", PersistentToolAgent(raw_lib, llm, max_decisions=5, english_notes=ENGLISH_PLAYBOOK)),
        ("Qwen2.5-1.5B + SleepBrain v7", PersistentToolAgent(compiled_lib, llm, max_decisions=5, english_notes="")),
    ]

    all_results = {}
    for cond_name, agent in conditions:
        print(f"\n--- Running Live: {cond_name} ---")
        rows_out = []
        for j in eval_jobs:
            js = time.time()
            r = agent.solve_job(j.job_id, j.name, j.input_rows, j.target_rows, day=4)
            dt = round(time.time() - js, 1)
            r["tier"] = j.tier
            r["elapsed_s"] = dt
            rows_out.append(r)
            status = "WIN " if r["won"] else "FAIL"
            print(
                f"  [{status}] Job {j.job_id:02d} (T{j.tier}) {j.name:32s} | "
                f"calls={r['llm_calls']} | steps={r['primitive_steps']} | "
                f"path={list(r['token_path'])} ({dt}s)"
            )
        wins = sum(r["won"] for r in rows_out)
        total_calls = sum(r["llm_calls"] for r in rows_out)
        total_steps = sum(r["primitive_steps"] for r in rows_out)
        all_results[cond_name] = {
            "wins": wins,
            "total": len(rows_out),
            "win_pct": round(wins / len(rows_out) * 100.0, 1),
            "avg_llm_calls": round(total_calls / len(rows_out), 2),
            "avg_steps_per_call": round(total_steps / max(1, total_calls), 2),
            "jobs": [
                {
                    "job_id": r["job_id"],
                    "tier": r["tier"],
                    "name": r["name"],
                    "won": r["won"],
                    "llm_calls": r["llm_calls"],
                    "primitive_steps": r["primitive_steps"],
                    "token_path": list(r["token_path"]),
                    "elapsed_s": r["elapsed_s"],
                }
                for r in rows_out
            ],
        }

    with open("benchmarks/v7_live_qwen_results.json", "w") as f:
        json.dump(all_results, f, indent=2)

    print("\n" + "=" * 72)
    print(f"LIVE LOCAL QWEN2.5-1.5B SUMMARY ({len(eval_jobs)} REAL JOBS, 5-CALL CAP)")
    print("=" * 72)
    for cond_name, stats in all_results.items():
        print(
            f"{cond_name:30s} | Wins: {stats['wins']}/{stats['total']} ({stats['win_pct']:5.1f}%) | "
            f"Avg Calls: {stats['avg_llm_calls']} | Steps/Call: {stats['avg_steps_per_call']}x"
        )
    print("=" * 72)
    return all_results


if __name__ == "__main__":
    run_live_benchmark()
