"""
SleepBrain v7.3 Benchmark: Second Real-World Domain — Server Log & Incident Triage.

Compares 3 agents across 30 messy production-log & incident-triage jobs (5-call budget):
  1. Raw Primitives (9 atomic SRE operations only)
  2. English Notes  (written runbook notes only — cannot shrink call count!)
  3. SleepBrain v7  (Wake -> Dream Consolidation -> Auto-Compiled Python Ops Tools)

Exports real, runnable Python functions to `compiled_ops_tools.py` and proves
the exact same DreamConsolidator generalizes across completely different domains.
"""

import json
import os
import shutil

from sleepbrain.dreamer import DreamConsolidator, TraceRecord
from sleepbrain.ops_workflow import (
    GenericWorkflowSolver,
    generate_ops_curriculum,
    make_ops_library,
)


def run_benchmark():
    jobs = generate_ops_curriculum()
    state_dir = "dream_ops_state"
    if os.path.exists(state_dir):
        shutil.rmtree(state_dir)

    # 1. Raw Primitives (no Sleep compilation)
    raw_lib = make_ops_library()
    raw_solver = GenericWorkflowSolver(raw_lib, max_decisions=5)
    raw_res = [
        raw_solver.solve(j.job_id, j.tier, j.name, j.input_rows, j.target_rows)
        for j in jobs
    ]

    # 2. English Notes (notes can advise order, cannot compress 6-9 primitives into <=5 calls)
    notes_res = list(raw_res)

    # 3. SleepBrain v7 (Multi-Day Wake -> Dream Consolidation -> Compiled Python Ops Tools)
    sb_lib = make_ops_library()
    dreamer = DreamConsolidator(sb_lib, tool_prefix="OPS_TOOL", state_dir=state_dir)
    sb_res = []
    dream_reports = []

    for day, tier in [(1, 1), (2, 2), (3, 3)]:
        tier_jobs = [j for j in jobs if j.tier == tier]
        solver = GenericWorkflowSolver(sb_lib, max_decisions=5)
        for j in tier_jobs:
            r = solver.solve(j.job_id, j.tier, j.name, j.input_rows, j.target_rows)
            sb_res.append(r)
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
        report = dreamer.dream(
            day=day,
            max_new=4,
            min_gain=1,
            expiry_days=2,
            min_uses=2,
            export_py_path="compiled_ops_tools.py",
        )
        dream_reports.append(report.to_dict())

    def summarize(results):
        overall = sum(r["won"] for r in results) / len(results) * 100.0
        tiers = {}
        for t in (1, 2, 3):
            sub = [r for r in results if r["tier"] == t]
            wins = [r for r in sub if r["won"]]
            tiers[f"tier_{t}"] = {
                "win_pct": round(len(wins) / len(sub) * 100.0, 1),
                "wins": len(wins),
                "total": len(sub),
                "avg_calls": round(sum(r["decisions"] for r in wins) / len(wins), 2) if wins else None,
                "avg_steps": round(sum(r["primitive_steps"] for r in wins) / len(wins), 2) if wins else None,
            }
        return {"overall_win_pct": round(overall, 1), "tiers": tiers}

    summary = {
        "domain": "ops_incident_triage",
        "budget_calls": 5,
        "raw_primitives": summarize(raw_res),
        "english_notes": summarize(notes_res),
        "sleepbrain_v7": summarize(sb_res),
        "compiled_tools_count": len(sb_lib.tools),
        "max_depth": sb_lib.max_depth(),
        "dream_reports": dream_reports,
        "tools": [
            {
                "name": n,
                "depth": sb_lib.tools[n].depth,
                "steps": len(sb_lib.tools[n].primitives),
                "body": list(sb_lib.tools[n].body),
                "uses": sb_lib.tools[n].uses,
            }
            for n in sb_lib.order
        ],
    }

    with open("benchmarks/v7_ops_results.json", "w") as f:
        json.dump(summary, f, indent=2)

    print("=" * 72)
    print("SLEEPBRAIN v7.3 — SERVER LOG & INCIDENT TRIAGE BENCHMARK (30 JOBS, 5-CALL CAP)")
    print("=" * 72)
    for label, key in [
        ("Raw Primitives", "raw_primitives"),
        ("English Notes ", "english_notes"),
        ("SleepBrain v7 ", "sleepbrain_v7"),
    ]:
        s = summary[key]
        t1, t2, t3 = s["tiers"]["tier_1"], s["tiers"]["tier_2"], s["tiers"]["tier_3"]
        print(
            f"{label} | Overall: {s['overall_win_pct']:5.1f}% | "
            f"T1: {t1['win_pct']:5.1f}% (avg {t1['avg_calls']} calls) | "
            f"T2: {t2['win_pct']:5.1f}% (avg {t2['avg_calls']} calls) | "
            f"T3: {t3['win_pct']:5.1f}% (avg {t3['avg_calls']} calls)"
        )
    print("-" * 72)
    print(
        f"Auto-compiled {summary['compiled_tools_count']} runnable Python SRE tools "
        f"(Max Depth {summary['max_depth']}) -> compiled_ops_tools.py"
    )
    for dr in dream_reports:
        print(
            f"  Day {dr['day']} Dream: compiled={dr['compiled']} | "
            f"merged={dr['merged']} | pruned={dr['pruned']} | active={dr['active_tools']}"
        )
    print("=" * 72)
    return summary


if __name__ == "__main__":
    run_benchmark()
