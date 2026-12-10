"""
SleepBrain v9 Benchmark: Open-Ended Python Skill Synthesis (Live Qwen2.5-1.5B).

Day 1 (Wake -> Sleep):
  - Solves 6 unseen atomic Python tasks (hardcoded one-off fixes)
  - Offline Sleep (`OpenSkillSynthesizer`) generalizes them into 6 reusable,
    parameterized Python functions, regression-tests every one, and exports
    `synthesized_skills.py`.

Day 2 & Day 3 (Live Local Qwen2.5-1.5B Transfer & Enterprise Composition):
  Tests ONE live local open-source model (`Qwen2.5-1.5B-Instruct-Q4_K_M`, zero API keys)
  head-to-head on 6 unseen Tier 2 & Tier 3 tasks (strict 2-attempt cap):
    A) Raw Qwen2.5-1.5B (writes raw Python from scratch)
    B) Qwen2.5-1.5B + English Notes (written tips, still writes raw Python)
    C) Qwen2.5-1.5B + SleepBrain v9 (imports & composes `synthesized_skills.py`!)
"""

import json
import os
import time

from sleepbrain.open_agent import DAY1_WAKE_SOLUTIONS, LocalCodeLLMAdapter, OpenCodeAgent
from sleepbrain.open_benchmark import generate_open_curriculum
from sleepbrain.synthesizer import OpenSkillLibrary, OpenSkillSynthesizer, SafeSandboxRunner


ENGLISH_CODING_NOTES = (
    "Tips from Day 1:\n"
    "- Euro currency: strip symbols, remove '.' thousands separator, replace ',' with '.', convert to float.\n"
    "- US phone: strip non-digits, drop leading '1' if 11 digits, format '+1-XXX-XXX-XXXX'.\n"
    "- PII: regex replace XXX-XX-XXXX with '[SSN]' and XXXX-XXXX-XXXX-XXXX with '[CARD]'.\n"
    "- Growth: round((cur - prev) / prev * 100, 1) if prev else 0.0.\n"
    "- Flatten dict: combine parent and child keys with sep.\n"
    "- Dates: split on 'T', replace '/' with '-', flip DD-MM-YYYY to YYYY-MM-DD."
)


def run_sleep_synthesis(export_path: str = "synthesized_skills.py") -> OpenSkillLibrary:
    """Execute Day 1 Wake wins + offline Sleep generalization into `synthesized_skills.py`."""
    tasks = generate_open_curriculum()
    lib = OpenSkillLibrary()
    synth = OpenSkillSynthesizer(lib)

    for t in [x for x in tasks if x.tier == 1]:
        code = DAY1_WAKE_SOLUTIONS[t.task_id]
        ok, res, err = SafeSandboxRunner.run_solve_code(code, t.input_data)
        assert ok and t.verify(res)[0], f"Day 1 Wake task {t.task_id} failed: {err}"
        synth.record_wake_win(t, code)

    synth.sleep_synthesize(day=1, export_py_path=export_path)
    return lib


def run_live_v9_benchmark():
    model_path = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Local model not found at {model_path}")

    print("Step 1: Running Day 1 Wake -> Offline Sleep Synthesis ...", flush=True)
    lib = run_sleep_synthesis(export_path="synthesized_skills.py")
    print(f"Synthesized {len(lib.order)} reusable Python skills -> synthesized_skills.py: {lib.order}", flush=True)

    print(f"\nStep 2: Loading live local LLM: {model_path} ...", flush=True)
    t0 = time.time()
    llm = LocalCodeLLMAdapter(model_path=model_path, n_ctx=2048, n_threads=2)
    print(f"Loaded in {time.time() - t0:.1f}s", flush=True)

    tasks = generate_open_curriculum()
    # 4 unseen evaluation tasks: 2 Tier-2 Parameterized Transfers + 2 Tier-3 Multi-Part Enterprise!
    eval_ids = [7, 9, 13, 16]
    eval_tasks = [t for t in tasks if t.task_id in eval_ids]

    conditions = [
        ("Raw Qwen2.5-1.5B", OpenCodeAgent(llm, library=None, english_notes="", max_attempts=2)),
        ("Qwen2.5-1.5B + English Notes", OpenCodeAgent(llm, library=None, english_notes=ENGLISH_CODING_NOTES, max_attempts=2)),
        ("Qwen2.5-1.5B + SleepBrain v9", OpenCodeAgent(llm, library=lib, english_notes="", max_attempts=2)),
    ]

    results = {}
    for cond_name, agent in conditions:
        print(f"\n--- Running Live Open-Ended Coding: {cond_name} ---", flush=True)
        out_rows = []
        for task in eval_tasks:
            ts = time.time()
            r = agent.solve_task(task)
            dt = round(time.time() - ts, 1)
            r["elapsed_s"] = dt
            out_rows.append(r)
            st = "WIN " if r["won"] else "FAIL"
            print(
                f"  [{st}] Task {task.task_id:02d} (T{task.tier}) {task.name:40s} | "
                f"attempts={r['attempts']} | lines={r['code_lines']:2d} | "
                f"skills={r['used_skills']} ({dt}s)",
                flush=True,
            )
        wins = sum(r["won"] for r in out_rows)
        t3 = [r for r in out_rows if r["tier"] == 3]
        t3_wins = sum(r["won"] for r in t3)
        avg_lines = round(sum(r["code_lines"] for r in out_rows) / len(out_rows), 1)
        results[cond_name] = {
            "wins": wins,
            "total": len(out_rows),
            "win_pct": round(wins / len(out_rows) * 100.0, 1),
            "t3_wins": t3_wins,
            "t3_total": len(t3),
            "t3_win_pct": round(t3_wins / len(t3) * 100.0, 1),
            "avg_code_lines": avg_lines,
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
                for r in out_rows
            ],
        }

    with open("benchmarks/v9_synthesis_results.json", "w") as f:
        json.dump(
            {
                "synthesized_skills": lib.order,
                "results": results,
            },
            f,
            indent=2,
        )

    print("\n" + "=" * 78)
    print(f"SLEEPBRAIN v9 — LIVE LOCAL QWEN2.5-1.5B OPEN-ENDED CODING ({len(eval_tasks)} UNSEEN TASKS)")
    print("=" * 78)
    for cond_name, s in results.items():
        print(
            f"{cond_name:30s} | Overall: {s['wins']}/{s['total']} ({s['win_pct']:5.1f}%) | "
            f"T3 Enterprise: {s['t3_wins']}/{s['t3_total']} ({s['t3_win_pct']:5.1f}%) | "
            f"Avg Lines: {s['avg_code_lines']}"
        )
    print("=" * 78)
    return results


if __name__ == "__main__":
    run_live_v9_benchmark()
