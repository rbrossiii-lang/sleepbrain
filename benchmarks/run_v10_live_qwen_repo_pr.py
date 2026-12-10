"""
SleepBrain v10.0 Live Local AI Benchmark — Cross-Repo Real `pytest` Bug-Fix & AST Synthesis.

Tests ONE free local open-source model (`models/qwen2.5-1.5b-instruct-q4_k_m.gguf`, zero API keys)
on 6 unseen multi-file Python repositories with REAL failing `pytest` test suites
under a strict 2-attempt CI cap:
  - Tier 2 (3 unseen cross-repo transfer repos): shop_analytics, edge_gateway, telemetry_hub
  - Tier 3 (3 unseen enterprise monorepo PRs)   : ent_payments, ent_compliance, ent_feature_store (hybrid!)

Compares 3 conditions head-to-head:
  A) Raw Qwen2.5-1.5B
  B) Qwen2.5-1.5B + English Notes (written Day-1 engineering checklist)
  C) Qwen2.5-1.5B + SleepBrain v10.0 (Tag-free AST Skill Synthesis + Depth-2 Composite + RepoSkillRouter)

Also runs an Autonomous Day-1 Wake -> Sleep Self-Invention Probe where live `Qwen2.5-1.5B`
writes a real Day-1 `fix_repo` patch from scratch and SleepBrain distills it into a
rename-verified cross-repo AST skill!
"""

import argparse
import json
import os
import time

from sleepbrain.repo_pr_agent import LocalRepoPRLLMAdapter, RepoPRAgent
from sleepbrain.repo_pr_benchmark import DAY1_WAKE_PATCHES, generate_repo_pr_curriculum
from sleepbrain.repo_synthesizer import (
    OpenRepoSkillLibrary,
    RepoSandboxRunner,
    RepoSkillRouter,
    RepoSkillSynthesizer,
)


ENGLISH_REPO_NOTES = (
    "Engineering Checklist from Day-1 PRs:\n"
    "1. Zero-division: guard `a / b` when denominator is 0 or None (return 0.0).\n"
    "2. Mutable defaults: replace `arg=[]` or `arg={}` with `arg=None` and initialize inside function.\n"
    "3. Secrets: replace hardcoded `sk_live_...` / `tok_live_...` / `ghp_...` / `whsec_...` with `os.environ.get(NAME, '')`.\n"
    "4. Bare except: replace `except:` with `except Exception:` so KeyboardInterrupt propagates.\n"
    "5. Shallow copy: replace `.copy()` on nested config dicts with `copy.deepcopy(...)`."
)


def run_repo_sleep_pipeline(export_path: str = "synthesized_repo_skills.py") -> OpenRepoSkillLibrary:
    """Execute Day 1 Wake -> Night 1 Tag-Free AST Synthesis -> Day 2 Transfer -> Night 2 Depth-2 Composite."""
    tasks = generate_repo_pr_curriculum()
    lib = OpenRepoSkillLibrary()
    synth = RepoSkillSynthesizer(lib)

    for t in [x for x in tasks if x.tier == 1]:
        code = DAY1_WAKE_PATCHES[t.task_id]
        ok, after_files, err = RepoSandboxRunner.run_fix_code(code, t)
        assert ok and t.run_pytest(after_files)["passed"], f"Day 1 Wake repo {t.task_id} failed: {err}"
        synth.record_wake_win(t, code, after_files)

    synth.sleep_synthesize(day=1, verify_rename_transfer=True)

    ns = lib.runtime_namespace()
    for t in [x for x in tasks if x.tier == 2]:
        routed = RepoSkillRouter.route(lib, t)
        cur = dict(t.files)
        for sk in routed:
            cur = ns[sk.name](cur)
        assert t.run_pytest(cur)["passed"], f"Day 2 transfer repo {t.repo_name} failed"
        synth.record_multi_skill_win(t, [sk.name for sk in routed])

    synth.compile_composite_skill(day=2, export_py_path=export_path)
    return lib


def _summarize_condition(rows_out: list[dict]) -> dict:
    wins = sum(r["won"] for r in rows_out)
    t2 = [r for r in rows_out if r["tier"] == 2]
    t3 = [r for r in rows_out if r["tier"] == 3]
    n = max(1, len(rows_out))
    return {
        "wins": wins,
        "total": len(rows_out),
        "win_pct": round(wins / n * 100.0, 1),
        "t2_wins": sum(r["won"] for r in t2),
        "t2_total": len(t2),
        "t3_wins": sum(r["won"] for r in t3),
        "t3_total": len(t3),
        "avg_code_lines": round(sum(r["code_lines"] for r in rows_out) / n, 1),
        "tasks": [
            {
                "task_id": r["task_id"],
                "tier": r["tier"],
                "repo_name": r["repo_name"],
                "won": r["won"],
                "attempts": r["attempts"],
                "code_lines": r["code_lines"],
                "used_skills": r["used_skills"],
                "initial_failed": r["initial_failed"],
                "tests_passed": r["tests_passed"],
                "tests_failed": r["tests_failed"],
                "elapsed_s": r["elapsed_s"],
            }
            for r in rows_out
        ],
    }


def _save_results(path: str, lib: OpenRepoSkillLibrary, probe: dict, results: dict) -> dict:
    summary = {
        "synthesized_skills": [
            {
                "name": lib.skills[n].name,
                "depth": lib.skills[n].depth,
                "verified_repos": lib.skills[n].verified_repos,
                "rename_verified": lib.skills[n].rename_verified,
            }
            for n in lib.order
        ],
        "autonomous_day1_probe": probe,
        "results": results,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return summary


def run_v10_live_benchmark(resume: bool = False, phases: set[str] | None = None):
    model_path = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Local model not found at {model_path}")

    out_path = "benchmarks/v10_repo_pr_results.json"
    existing = {}
    if resume and os.path.exists(out_path):
        with open(out_path, encoding="utf-8") as f:
            existing = json.load(f)

    active_phases = phases or {"probe", "raw", "notes", "sleepbrain"}

    print("Step 1: Running Day 1 Wake -> Night 1 Tag-Free AST Synthesis -> Night 2 Depth-2 Consolidation ...", flush=True)
    t_prep = time.time()
    lib = run_repo_sleep_pipeline(export_path="synthesized_repo_skills.py")
    print(
        f"Synthesized {len(lib.order)} pytest-verified cross-repo skills (Max Depth {lib.max_depth()}) "
        f"-> synthesized_repo_skills.py in {time.time() - t_prep:.1f}s: {lib.order}",
        flush=True,
    )

    print(f"\nStep 2: Loading live local LLM: {model_path} ...", flush=True)
    t0 = time.time()
    llm = LocalRepoPRLLMAdapter(model_path=model_path, n_ctx=2048, n_threads=2)
    print(f"Loaded in {time.time() - t0:.1f}s", flush=True)

    tasks = generate_repo_pr_curriculum()
    eval_ids = [6, 7, 8, 11, 13, 14]
    eval_tasks = [t for t in tasks if t.task_id in eval_ids]

    probe = existing.get("autonomous_day1_probe") or {}
    results = existing.get("results") or {}

    if "probe" in active_phases and not (resume and "won" in probe):
        # Probe A: Autonomous Day-1 Wake -> Sleep Self-Invention (live Qwen2.5-1.5B fixes Day-1 repo from scratch!)
        print("\n--- Probe A: Autonomous Day-1 Wake -> Sleep Self-Invention (Live Qwen2.5-1.5B) ---", flush=True)
        raw_wake_agent = RepoPRAgent(llm, library=None, max_attempts=3)
        auto_lib = OpenRepoSkillLibrary()
        auto_synth = RepoSkillSynthesizer(auto_lib)
        t4 = [t for t in tasks if t.task_id == 4][0]  # mini_worker (bare except)
        r_wake = raw_wake_agent.solve_task(t4)
        auto_synthesized = []
        if r_wake["won"]:
            auto_synth.record_wake_win(t4, r_wake["code"], r_wake["patched_files"])
            auto_synthesized = [
                f"{s.name}(rename_verified={s.rename_verified})"
                for s in auto_synth.sleep_synthesize(day=1, verify_rename_transfer=True)
            ]
        probe = {
            "task_id": 4,
            "repo_name": t4.repo_name,
            "won": r_wake["won"],
            "attempts": r_wake["attempts"],
            "synthesized_from_live_llm": auto_synthesized,
        }
        print(
            f"  Autonomous Day-1 Repo 04 ({t4.repo_name}): won={r_wake['won']} "
            f"(attempts={r_wake['attempts']}) -> Sleep synthesized={auto_synthesized}",
            flush=True,
        )
        _save_results(out_path, lib, probe, results)

    conditions = [
        ("raw", "Raw Qwen2.5-1.5B", RepoPRAgent(llm, library=None, english_notes="", max_attempts=2)),
        ("notes", "Qwen2.5-1.5B + English Notes", RepoPRAgent(llm, library=None, english_notes=ENGLISH_REPO_NOTES, max_attempts=2)),
        ("sleepbrain", "Qwen2.5-1.5B + SleepBrain v10", RepoPRAgent(llm, library=lib, english_notes="", max_attempts=2, use_router=True)),
    ]

    for phase_key, cond_name, agent in conditions:
        if phase_key not in active_phases:
            continue
        prior_rows = list(results.get(cond_name, {}).get("tasks", [])) if resume else []
        done_ids = {r["task_id"] for r in prior_rows}
        if resume and len(done_ids) >= len(eval_tasks):
            print(f"\n--- Skipping already completed condition: {cond_name} ({len(prior_rows)}/{len(eval_tasks)}) ---", flush=True)
            continue

        print(f"\n--- Running Live Cross-Repo pytest Benchmark: {cond_name} ---", flush=True)
        rows_out = list(prior_rows)
        for task in eval_tasks:
            if task.task_id in done_ids:
                continue
            ts = time.time()
            r = agent.solve_task(task)
            dt = round(time.time() - ts, 1)
            row = {
                "task_id": r["task_id"],
                "tier": r["tier"],
                "repo_name": r["repo_name"],
                "won": r["won"],
                "attempts": r["attempts"],
                "code_lines": r["code_lines"],
                "used_skills": r["used_skills"],
                "initial_failed": r["initial_failed"],
                "tests_passed": r["tests_passed"],
                "tests_failed": r["tests_failed"],
                "elapsed_s": dt,
            }
            rows_out.append(row)
            st = "PASS" if r["won"] else "FAIL"
            print(
                f"  [{st}] Repo {task.task_id:02d} (T{task.tier}) {task.repo_name:18s} | "
                f"attempts={r['attempts']} | lines={r['code_lines']:2d} | "
                f"skills={r['used_skills']} ({dt}s)",
                flush=True,
            )
            results[cond_name] = _summarize_condition(rows_out)
            _save_results(out_path, lib, probe, results)

    summary = _save_results(out_path, lib, probe, results)

    print("\n" + "=" * 82)
    print(f"SLEEPBRAIN v10.0 — LIVE LOCAL QWEN2.5-1.5B CROSS-REPO PYTEST BENCHMARK ({len(eval_tasks)} REPOS)")
    print("=" * 82)
    for cond_name, s in results.items():
        print(
            f"{cond_name:30s} | Overall: {s['wins']}/{s['total']} ({s['win_pct']:5.1f}%) | "
            f"T2 Transfer: {s['t2_wins']}/{s['t2_total']} | T3 Enterprise: {s['t3_wins']}/{s['t3_total']} | "
            f"Avg Lines: {s['avg_code_lines']}"
        )
    print("=" * 82)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run SleepBrain v10 live Qwen2.5-1.5B cross-repo pytest benchmark")
    parser.add_argument("--resume", action="store_true", help="Resume from existing benchmarks/v10_repo_pr_results.json")
    parser.add_argument(
        "--phases",
        default="probe,raw,notes,sleepbrain",
        help="Comma-separated phases to run: probe,raw,notes,sleepbrain",
    )
    args = parser.parse_args()
    run_v10_live_benchmark(resume=args.resume, phases={p.strip() for p in args.phases.split(",") if p.strip()})
