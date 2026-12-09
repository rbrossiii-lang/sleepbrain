"""
SleepBrain v6: Real-World Compounding Data & Software Benchmark (30 Business Jobs).

Strict Decision Budget: MAX 5 DECISIONS PER JOB.
  - Tier 1 (Jobs  1..10): Simple cleanup (2..4 primitive operations)
  - Tier 2 (Jobs 11..20): Multi-step Finance & CRM pipelines (6..7 operations)
  - Tier 3 (Jobs 21..30): Full Enterprise ETL & Reconciliation (8..9 operations)

Compares Raw Primitives, English Notes (2x search width), and SleepBrain v6
(which compiles verified Depth-1 -> Depth-3 Python tools during Sleep and
exports them to a real runnable `compiled_tools.py` module!).
"""

import numpy as np
from sleepbrain.data_workflow import (
    generate_data_curriculum,
    DataToolLibrary,
    DataSkillCompiler,
    DataWorkflowSolver,
)


def row_str(label: str, raw_r, notes_r, v6_r):
    def fmt(lst):
        w = 100.0 * sum(r["won"] for r in lst) / len(lst)
        d = np.mean([r["decisions"] for r in lst])
        return f"{w:5.1f}% ({d:3.1f} calls)"
    print(f"{label:28s} | {fmt(raw_r):18s} | {fmt(notes_r):18s} | {fmt(v6_r):18s}")


def main():
    jobs = generate_data_curriculum()
    budget = 5

    raw_solver = DataWorkflowSolver(DataToolLibrary(), max_decisions=budget, beam_width=36)
    raw_res = [raw_solver.solve(j) for j in jobs]

    notes_solver = DataWorkflowSolver(DataToolLibrary(), max_decisions=budget, beam_width=72)
    notes_res = [notes_solver.solve(j) for j in jobs]

    lib = DataToolLibrary()
    compiler = DataSkillCompiler(lib)
    v6_solver = DataWorkflowSolver(lib, max_decisions=budget, beam_width=36)
    v6_res = []

    # Tier 1 -> Sleep #1
    for j in jobs[:10]:
        r = v6_solver.solve(j)
        v6_res.append(r)
        if r["won"]:
            compiler.record_win(j, r["primitive_trace"])
    compiler.sleep_compile(max_new=4, min_gain=1)

    # Tier 2 -> Sleep #2 (stacks Depth-2+ composite Python tools!)
    for j in jobs[10:20]:
        r = v6_solver.solve(j)
        v6_res.append(r)
        if r["won"]:
            compiler.record_win(j, r["primitive_trace"])
    compiler.sleep_compile(max_new=4, min_gain=1)

    # Tier 3 (Full Enterprise ETL pipelines!)
    for j in jobs[20:30]:
        r = v6_solver.solve(j)
        v6_res.append(r)
        if r["won"]:
            compiler.record_win(j, r["primitive_trace"])
    compiler.sleep_compile(max_new=3, min_gain=2)

    # Export real runnable Python module!
    lib.export_python_module("compiled_tools.py")

    print("=== SleepBrain v6: REAL-WORLD DATA PIPELINES (30 JOBS, MAX 5 CALLS PER JOB) ===\n")
    print(f"{'Real-World Job Tier':28s} | {'Raw Primitives':>18s} | {'English Notes':>18s} | {'SleepBrain v6':>18s}")
    print("-" * 92)
    row_str("Tier 1: Basic Cleanup (10)", raw_res[:10], notes_res[:10], v6_res[:10])
    row_str("Tier 2: Finance/CRM (10)", raw_res[10:20], notes_res[10:20], v6_res[10:20])
    row_str("Tier 3: Enterprise ETL (10)", raw_res[20:30], notes_res[20:30], v6_res[20:30])
    print("-" * 92)
    row_str("ALL 30 REAL-WORLD JOBS", raw_res, notes_res, v6_res)

    print(f"\n--- Real Python Functions Exported to `compiled_tools.py` (max depth={lib.max_depth()}) ---")
    for name in lib.order:
        t = lib.tools[name]
        print(f"  * def {t.name.lower()}(rows) [Depth {t.depth} | {len(t.primitives)} steps | verified {t.verified_jobs}x]: {' -> '.join(t.body)}")

    t3_wins = [r for r in v6_res[20:] if r["won"]]
    if t3_wins:
        ex = t3_wins[-1]
        print(f"\nHighlight (Job {ex['job_id']} '{ex['name']}'): {ex['primitive_steps']} raw data ops solved in ONLY {ex['decisions']} calls!")
        print(f"  Executed tool chain: {' -> '.join(ex['token_path'])}")


if __name__ == "__main__":
    main()
