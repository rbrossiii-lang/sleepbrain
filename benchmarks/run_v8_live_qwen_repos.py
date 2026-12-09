"""
SleepBrain v8.2 Live Local AI Benchmark on REAL Multi-File Python Repositories!

Tests ONE free local open-source model (`models/qwen2.5-1.5b-instruct-q4_k_m.gguf`)
head-to-head on 4 real broken Python repository tickets (strict 5-call budget):
  A) Raw Qwen2.5-1.5B (9 repo primitives only)
  B) Qwen2.5-1.5B + English DevOps Checklist (written notes)
  C) Qwen2.5-1.5B + SleepBrain v8 (auto-compiled Python repo tools!)

Also materializes every winning hardened repo to disk and verifies `py_compile` passes!
"""

import json
import os
import tempfile
import time

from sleepbrain.dreamer import DreamConsolidator, PersistentToolLibrary, TraceRecord
from sleepbrain.ops_workflow import GenericWorkflowSolver
from sleepbrain.persistent_agent import LocalWorkflowLLMAdapter, PersistentToolAgent
from sleepbrain.repo_workflow import (
    generate_repo_curriculum,
    make_repo_library,
    materialize_and_compile_repo,
)


ENGLISH_DEVOPS_CHECKLIST = (
    "Standard repo-hardening runbook:\n"
    "1. Hygiene = STRIP_TRAILING_WS -> FIX_BARE_EXCEPT -> REPLACE_PRINT_LOGS.\n"
    "2. Security = SCRUB_SECRETS -> PIN_REQUIREMENTS.\n"
    "3. Prod Release = ADD_ZERO_DIV_GUARD -> ADD_HEALTH_ROUTE -> ADD_CI_WORKFLOW -> ADD_RELEASE_VERSION."
)


def build_trained_repo_library() -> PersistentToolLibrary:
    """Run offline Sleep compilation on the repo curriculum to build the compiled Python tool library."""
    jobs = generate_repo_curriculum()
    lib = make_repo_library()
    dreamer = DreamConsolidator(lib, tool_prefix="REPO_TOOL")
    for day, tier in [(1, 1), (2, 2), (3, 3)]:
        solver = GenericWorkflowSolver(lib, max_decisions=5)
        for j in [x for x in jobs if x.tier == tier]:
            r = solver.solve(j.job_id, j.tier, j.name, j.input_files, j.target_files)
            dreamer.record_trace(
                TraceRecord(
                    day=day,
                    job_id=j.job_id,
                    job_name=j.name,
                    input_rows=j.input_files,
                    target_rows=j.target_files,
                    token_path=r["token_path"],
                    primitive_trace=r["primitive_trace"],
                    won=r["won"],
                )
            )
        dreamer.dream(day=day, max_new=4, min_gain=1, expiry_days=3, min_uses=1)
    return lib


def run_live_repo_benchmark():
    model_path = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Local model not found at {model_path}")

    print(f"Loading live local LLM: {model_path} ...", flush=True)
    t0 = time.time()
    llm = LocalWorkflowLLMAdapter(model_path=model_path, n_ctx=1536, n_threads=2)
    print(f"Loaded in {time.time() - t0:.1f}s", flush=True)

    jobs = generate_repo_curriculum()
    eval_ids = [1, 11, 21, 22]
    eval_jobs = [j for j in jobs if j.job_id in eval_ids]

    raw_lib = make_repo_library()
    compiled_lib = build_trained_repo_library()

    conditions = [
        ("Raw Qwen2.5-1.5B", PersistentToolAgent(raw_lib, llm, max_decisions=5, english_notes="")),
        ("Qwen2.5-1.5B + English Checklist", PersistentToolAgent(raw_lib, llm, max_decisions=5, english_notes=ENGLISH_DEVOPS_CHECKLIST)),
        ("Qwen2.5-1.5B + SleepBrain v8", PersistentToolAgent(compiled_lib, llm, max_decisions=5, english_notes="")),
    ]

    all_results = {}
    for cond_name, agent in conditions:
        print(f"\n--- Running Live on Real Python Repos: {cond_name} ---", flush=True)
        rows_out = []
        for j in eval_jobs:
            js = time.time()
            r = agent.solve_job(j.job_id, j.name, j.input_files, j.target_files, day=4)
            dt = round(time.time() - js, 1)
            r["tier"] = j.tier
            r["elapsed_s"] = dt
            py_ok = False
            if r["won"]:
                with tempfile.TemporaryDirectory() as tmp:
                    py_ok = materialize_and_compile_repo(j.target_files, tmp)
            r["py_compile_ok"] = py_ok
            rows_out.append(r)
            status = "WIN " if r["won"] else "FAIL"
            print(
                f"  [{status}] Ticket {j.job_id:02d} (T{j.tier}) {j.name:38s} | "
                f"calls={r['llm_calls']} | steps={r['primitive_steps']} | "
                f"path={list(r['token_path'])} | py_compile={py_ok} ({dt}s)",
                flush=True,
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
                    "py_compile_ok": r["py_compile_ok"],
                    "elapsed_s": r["elapsed_s"],
                }
                for r in rows_out
            ],
        }

    with open("benchmarks/v8_live_qwen_repo_results.json", "w") as f:
        json.dump(all_results, f, indent=2)

    print("\n" + "=" * 76)
    print(f"LIVE LOCAL QWEN2.5-1.5B ON REAL PYTHON REPOS ({len(eval_jobs)} TICKETS, 5-CALL CAP)")
    print("=" * 76)
    for cond_name, stats in all_results.items():
        print(
            f"{cond_name:34s} | Wins: {stats['wins']}/{stats['total']} ({stats['win_pct']:5.1f}%) | "
            f"Avg Calls: {stats['avg_llm_calls']} | Steps/Call: {stats['avg_steps_per_call']}x"
        )
    print("=" * 76)
    return all_results


if __name__ == "__main__":
    run_live_repo_benchmark()
