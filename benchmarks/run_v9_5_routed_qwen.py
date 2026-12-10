"""
SleepBrain v9.5 Live Local AI Benchmark — Progressive Disclosure SkillRouter + Verify-First Critic.

Runs our REAL local open-source model (`models/qwen2.5-1.5b-instruct-q4_k_m.gguf`, zero API keys)
on 6 unseen Tier 2 & Tier 3 Open-Ended Python Coding tasks (strict 2-attempt cap):
  - Task 07 (T2): Euro Invoices (brand-new field 'invoice_total')
  - Task 08 (T2): Support Callback Numbers (brand-new field 'callback')
  - Task 09 (T2): Scrub Audit Logs (brand-new field 'log_msg')
  - Task 13 (T3): Enterprise EU Billing Pipeline (4 skills chained)
  - Task 14 (T3): Enterprise CRM Privacy & Phone Scrub (4 skills chained)
  - Task 16 (T3): Enterprise Support Escalation Bundle (3 skills chained)

Also runs an autonomous Day-1 Wake probe showing live `Qwen2.5-1.5B` writing real
Day-1 code from scratch and feeding it into `OpenSkillSynthesizer`.
"""

import json
import os
import time

from benchmarks.run_v9_open_synthesis import run_sleep_synthesis
from sleepbrain.open_agent import LocalCodeLLMAdapter, OpenCodeAgent
from sleepbrain.open_benchmark import generate_open_curriculum
from sleepbrain.synthesizer import OpenSkillLibrary, OpenSkillSynthesizer


def run_v9_5_benchmark():
    model_path = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Local model not found at {model_path}")

    print("Step 1: Synthesizing Sleep skill library -> synthesized_skills.py ...", flush=True)
    lib = run_sleep_synthesis(export_path="synthesized_skills.py")

    print(f"Step 2: Loading live local LLM: {model_path} ...", flush=True)
    t0 = time.time()
    llm = LocalCodeLLMAdapter(model_path=model_path, n_ctx=2048, n_threads=2)
    print(f"Loaded in {time.time() - t0:.1f}s", flush=True)

    tasks = generate_open_curriculum()

    # Probe A: Autonomous Day-1 Wake -> Sleep self-invention (live Qwen2.5-1.5B writes Day 1 code!)
    print("\n--- Autonomous Day-1 Wake -> Sleep Self-Invention Probe (Live Qwen2.5-1.5B) ---", flush=True)
    raw_wake_agent = OpenCodeAgent(llm, library=None, max_attempts=3)
    auto_lib = OpenSkillLibrary()
    auto_synth = OpenSkillSynthesizer(auto_lib)
    t4 = [t for t in tasks if t.task_id == 4][0]  # Safe Percentage Growth
    r_wake = raw_wake_agent.solve_task(t4)
    auto_synthesized = []
    if r_wake["won"]:
        auto_synth.record_wake_win(t4, r_wake["code"])
        auto_synthesized = [s.name for s in auto_synth.sleep_synthesize(day=1)]
    print(
        f"  Autonomous Day-1 Task 04 (Safe Growth): won={r_wake['won']} "
        f"(attempts={r_wake['attempts']}) -> Sleep synthesized={auto_synthesized}",
        flush=True,
    )

    # Probe B: Full 6-Task Unseen Transfer + Enterprise Benchmark with v9.5 SkillRouter!
    eval_ids = [7, 8, 9, 13, 14, 16]
    eval_tasks = [t for t in tasks if t.task_id in eval_ids]
    agent = OpenCodeAgent(llm, library=lib, max_attempts=2, use_router=True)

    print("\n--- Running Live: Qwen2.5-1.5B + SleepBrain v9.5 (SkillRouter + Critic) ---", flush=True)
    rows_out = []
    for task in eval_tasks:
        ts = time.time()
        r = agent.solve_task(task)
        dt = round(time.time() - ts, 1)
        r["elapsed_s"] = dt
        rows_out.append(r)
        st = "WIN " if r["won"] else "FAIL"
        print(
            f"  [{st}] Task {task.task_id:02d} (T{task.tier}) {task.name:40s} | "
            f"attempts={r['attempts']} | lines={r['code_lines']:2d} | "
            f"skills={r['used_skills']} ({dt}s)",
            flush=True,
        )

    wins = sum(r["won"] for r in rows_out)
    t2 = [r for r in rows_out if r["tier"] == 2]
    t3 = [r for r in rows_out if r["tier"] == 3]
    summary = {
        "autonomous_day1_probe": {
            "task_id": 4,
            "won": r_wake["won"],
            "attempts": r_wake["attempts"],
            "synthesized_from_live_llm": auto_synthesized,
        },
        "v9_5_routed": {
            "wins": wins,
            "total": len(rows_out),
            "win_pct": round(wins / len(rows_out) * 100.0, 1),
            "t2_wins": sum(r["won"] for r in t2),
            "t2_total": len(t2),
            "t3_wins": sum(r["won"] for r in t3),
            "t3_total": len(t3),
            "avg_code_lines": round(sum(r["code_lines"] for r in rows_out) / len(rows_out), 1),
            "tasks": [
                {
                    "task_id": r["task_id"],
                    "tier": r["tier"],
                    "name": r["name"],
                    "won": r["won"],
                    "attempts": r["attempts"],
                    "code_lines": r["code_lines"],
                    "used_skills": r["used_skills"],
                    "elapsed_s": r["elapsed_s"],
                }
                for r in rows_out
            ],
        },
    }

    with open("benchmarks/v9_5_routed_results.json", "w") as f:
        json.dump(summary, f, indent=2)

    s = summary["v9_5_routed"]
    print("\n" + "=" * 78)
    print(
        f"SLEEPBRAIN v9.5 (SkillRouter + Critic) | Overall: {s['wins']}/{s['total']} ({s['win_pct']:5.1f}%) | "
        f"T2 Transfer: {s['t2_wins']}/{s['t2_total']} | T3 Enterprise: {s['t3_wins']}/{s['t3_total']} | "
        f"Avg Lines: {s['avg_code_lines']}"
    )
    print("=" * 78)
    return summary


if __name__ == "__main__":
    run_v9_5_benchmark()
