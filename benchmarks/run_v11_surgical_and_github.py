"""
SleepBrain v1.1.0 Live Local AI Benchmark:
  Part A — Surgical AST/Diff Repo PR Showdown (`Raw` vs `English Notes` vs `SleepBrain v1.1`)
           across 6 unseen Tier 2 & Tier 3 Enterprise `pytest` repos + Autonomous Day-1 Probe A!
  Part B — Real Open-Source GitHub Issue Replay (`more-itertools`, `pytest-dev/pluggy`)
           cloning real `{sha}~1` broken commits -> live Qwen2.5-1.5B surgical patching ->
           zero-template AST rule synthesis -> `SkillStore` + rename-transfer verification!

All metrics are 100% locally measured on `Qwen2.5-1.5B-Instruct-Q4_K_M` ($0.00 spend, zero oracle leakage).
"""

import argparse
import json
import os
import tempfile
import time
from typing import Any, Dict, List

from benchmarks.run_v10_live_qwen_repo_pr import ENGLISH_REPO_NOTES, run_repo_sleep_pipeline
from sleepbrain.github_replay import (
    CURATED_REAL_OSS_ISSUES,
    GitHubIssueReplayHarness,
    ZeroTemplateASTPatchSynthesizer,
)
from sleepbrain.repo_pr_agent import LocalRepoPRLLMAdapter, RepoPRAgent
from sleepbrain.repo_pr_benchmark import RepoPRTask, generate_repo_pr_curriculum
from sleepbrain.sdk import SleepBrainEngine


def _summarize_condition(rows_out: List[Dict[str, Any]]) -> Dict[str, Any]:
    wins = sum(r["won"] for r in rows_out)
    t2 = [r for r in rows_out if r["tier"] == 2]
    t3 = [r for r in rows_out if r["tier"] == 3]
    n = max(1, len(rows_out))
    tot_tok = sum(r.get("total_tokens", 0) for r in rows_out)
    tot_s = round(sum(r.get("elapsed_s", 0.0) for r in rows_out), 2)
    return {
        "wins": wins,
        "total": len(rows_out),
        "win_pct": round(wins / n * 100.0, 1),
        "t2_wins": sum(r["won"] for r in t2),
        "t2_total": len(t2),
        "t3_wins": sum(r["won"] for r in t3),
        "t3_total": len(t3),
        "avg_code_lines": round(sum(r["code_lines"] for r in rows_out) / n, 1),
        "total_tokens": tot_tok,
        "total_elapsed_s": tot_s,
        "tasks": rows_out,
    }


def run_v11_benchmarks(
    run_part_a: bool = True,
    run_part_b: bool = True,
    resume: bool = False,
    model_path: str = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf",
):
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Local model not found at {model_path}")

    print(f"Loading live local Qwen2.5-1.5B: {model_path} ...", flush=True)
    t0 = time.time()
    llm = LocalRepoPRLLMAdapter(model_path=model_path, n_ctx=4096, n_threads=2, max_tokens=240)
    print(f"Loaded in {time.time() - t0:.1f}s", flush=True)

    # =========================================================================
    # PART A: Surgical Repo PR Showdown (6 Unseen Repos + Live Day-1 Probe A)
    # =========================================================================
    if run_part_a:
        print("\n=== PART A: SleepBrain v1.1 Surgical Repo PR Showdown ===", flush=True)
        out_a_path = "benchmarks/v11_repo_pr_results.json"
        existing_a: Dict[str, Any] = {}
        if resume and os.path.exists(out_a_path):
            with open(out_a_path, encoding="utf-8") as f:
                existing_a = json.load(f)

        lib = run_repo_sleep_pipeline(export_path="synthesized_repo_skills.py")
        tasks = generate_repo_pr_curriculum()
        eval_ids = [6, 7, 8, 11, 13, 14]
        eval_tasks = [t for t in tasks if t.task_id in eval_ids]

        probe = existing_a.get("autonomous_day1_probe") or {}
        if not (resume and "won" in probe):
            # Probe A: Autonomous Day-1 Wake -> Zero-Template Sleep AST Distillation
            t4 = [t for t in tasks if t.task_id == 4][0]
            raw_probe_agent = RepoPRAgent(llm, library=None, max_attempts=2, surgical_mode=True)
            t_p = time.time()
            r_wake = raw_probe_agent.solve_task(t4)
            probe_skills = []
            if r_wake["won"]:
                with tempfile.TemporaryDirectory() as tmp_ws:
                    eng = SleepBrainEngine(workspace_dir=tmp_ws)
                    compiled = ZeroTemplateASTPatchSynthesizer.compile_and_verify(
                        t4,
                        r_wake["patched_files"],
                        verify_rename_transfer=True,
                        engine=eng,
                        day=1,
                    )
                    probe_skills = [
                        {
                            "name": s.name,
                            "rule_kind": s.rule_kind,
                            "rename_verified": s.rename_verified,
                            "signature": s.signature,
                        }
                        for s in compiled
                    ]
                    eng.close()
            probe = {
                "task_id": 4,
                "repo_name": t4.repo_name,
                "won": r_wake["won"],
                "attempts": r_wake["attempts"],
                "patch_modes": r_wake["patch_modes"],
                "total_tokens": r_wake["total_tokens"],
                "elapsed_s": round(time.time() - t_p, 1),
                "synthesized_from_live_llm": probe_skills,
            }
            print(
                f"  Probe A ({t4.repo_name}): won={probe['won']} attempts={probe['attempts']} "
                f"modes={probe['patch_modes']} -> compiled={probe_skills}",
                flush=True,
            )

        results_a: Dict[str, Any] = existing_a.get("results") or {}
        with open(out_a_path, "w", encoding="utf-8") as f:
            json.dump({"version": "1.1.0", "model": "Qwen2.5-1.5B-Instruct-Q4_K_M", "autonomous_day1_probe": probe, "results": results_a}, f, indent=2)

        conditions = [
            ("Raw Qwen2.5-1.5B (Surgical)", RepoPRAgent(llm, library=None, english_notes="", max_attempts=2, surgical_mode=True)),
            ("Qwen2.5-1.5B + English Notes (Surgical)", RepoPRAgent(llm, library=None, english_notes=ENGLISH_REPO_NOTES, max_attempts=2, surgical_mode=True)),
            ("Qwen2.5-1.5B + SleepBrain v1.1 (Surgical)", RepoPRAgent(llm, library=lib, english_notes="", max_attempts=2, use_router=True, surgical_mode=True)),
        ]

        for cond_name, agent in conditions:
            prior_rows = list(results_a.get(cond_name, {}).get("tasks", [])) if resume else []
            done_ids = {r["task_id"] for r in prior_rows}
            if resume and len(done_ids) >= len(eval_tasks):
                print(f"\n--- Skipping completed {cond_name} ---", flush=True)
                continue
            print(f"\n--- {cond_name} ---", flush=True)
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
                    "patch_modes": r["patch_modes"],
                    "prompt_tokens": r["prompt_tokens"],
                    "completion_tokens": r["completion_tokens"],
                    "total_tokens": r["total_tokens"],
                    "initial_failed": r["initial_failed"],
                    "tests_passed": r["tests_passed"],
                    "tests_failed": r["tests_failed"],
                    "elapsed_s": dt,
                }
                rows_out.append(row)
                st = "PASS" if r["won"] else "FAIL"
                print(
                    f"  [{st}] Repo {task.task_id:02d} (T{task.tier}) {task.repo_name:18s} | "
                    f"att={r['attempts']} | modes={r['patch_modes']} | tok={r['total_tokens']:4d} | "
                    f"skills={r['used_skills']} ({dt}s)",
                    flush=True,
                )
                results_a[cond_name] = _summarize_condition(rows_out)
                with open(out_a_path, "w", encoding="utf-8") as f:
                    json.dump({"version": "1.1.0", "model": "Qwen2.5-1.5B-Instruct-Q4_K_M", "autonomous_day1_probe": probe, "results": results_a}, f, indent=2)

        print("\n" + "=" * 84)
        print("PART A SUMMARY: SURGICAL CROSS-REPO PYTEST BENCHMARK (6 UNSEEN REPOS)")
        print("=" * 84)
        for cname, s in results_a.items():
            print(
                f"{cname:42s} | {s['wins']}/{s['total']} ({s['win_pct']:5.1f}%) | "
                f"T2:{s['t2_wins']}/{s['t2_total']} T3:{s['t3_wins']}/{s['t3_total']} | "
                f"Tok:{s['total_tokens']:5d} | {s['total_elapsed_s']}s"
            )
        print("=" * 84)

    # =========================================================================
    # PART B: Real Open-Source GitHub Issue Replay + Overnight Compilation
    # =========================================================================
    if run_part_b:
        print("\n=== PART B: Real Open-Source GitHub Issue Replay ===", flush=True)
        harness = GitHubIssueReplayHarness(cache_dir="/tmp/sb_gh_cache")
        gh_rows: List[Dict[str, Any]] = []
        with tempfile.TemporaryDirectory() as tmp_ws:
            eng = SleepBrainEngine(workspace_dir=tmp_ws)
            for idx, spec in enumerate(CURATED_REAL_OSS_ISSUES[:3], start=1):
                res = harness.replay_issue(spec, llm, max_attempts=2)
                synthesized: List[Dict[str, Any]] = []
                if res.passed and res.before_files and res.after_files:
                    cands = ZeroTemplateASTPatchSynthesizer.distill_from_diff(
                        res.before_files,
                        res.after_files,
                        origin_repo=spec.repo,
                    )
                    for c in cands:
                        if harness.verify_skill_on_issue(spec, c):
                            synthesized.append({
                                "name": c.name,
                                "rule_kind": c.rule_kind,
                                "signature": c.signature,
                                "sha256": c.sha256,
                                "pytest_verified": True,
                            })
                row = {
                    "issue_id": res.issue_id,
                    "repo": res.repo,
                    "fix_commit": res.fix_commit,
                    "baseline_failed": res.baseline_failed,
                    "passed": res.passed,
                    "attempts": res.attempts,
                    "patch_modes": res.patch_modes,
                    "touched_files": res.touched_files,
                    "prompt_tokens": res.prompt_tokens,
                    "completion_tokens": res.completion_tokens,
                    "elapsed_s": res.elapsed_s,
                    "synthesized_ast_rules": synthesized,
                    "git_diff_preview": res.git_diff[:600],
                    "error": res.error[:300] if not res.passed else "",
                }
                gh_rows.append(row)
                st = "PASS" if res.passed else "FAIL"
                print(
                    f"  [{st}] {spec.issue_id:28s} | base_fail={res.baseline_failed} | "
                    f"att={res.attempts} | modes={res.patch_modes} | rules={[s['name'] for s in synthesized]} ({res.elapsed_s}s)",
                    flush=True,
                )
            eng.close()

        out_b = {
            "version": "1.1.0",
            "model": "Qwen2.5-1.5B-Instruct-Q4_K_M",
            "issues_tested": len(gh_rows),
            "issues_passed": sum(1 for r in gh_rows if r["passed"]),
            "results": gh_rows,
        }
        with open("benchmarks/v11_github_replay_results.json", "w", encoding="utf-8") as f:
            json.dump(out_b, f, indent=2)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Run SleepBrain v1.1 live Qwen2.5-1.5B surgical & GitHub replay benchmarks")
    p.add_argument("--skip-a", action="store_true", help="Skip Part A")
    p.add_argument("--skip-b", action="store_true", help="Skip Part B")
    p.add_argument("--resume", action="store_true", help="Resume Part A from existing JSON")
    args = p.parse_args()
    run_v11_benchmarks(run_part_a=not args.skip_a, run_part_b=not args.skip_b, resume=args.resume)
