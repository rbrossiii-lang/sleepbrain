"""
SleepBrain v1.3.0 Live Qwen2.5-1.5B Benchmark Harness:
Multi-Step Composite Skill Chaining + Dependency-Cascade Self-Healing + Cost-Router.

Runs FOUR real live local LLM baselines on `models/qwen2.5-1.5b-instruct-q4_k_m.gguf`
across an 18-task / 4-day lifecycle (Cold Start -> Unseen Multi-Step & Novel ->
Composite Hit + Hybrid Partial + Drift Quarantine -> Post-Heal v2 Composite Recovery):
  1. `raw_qwen`          : Zero memory, solves every task cold with Qwen2.5-1.5B.
  2. `text_dreaming`     : Appends plain-English "dreamed notes" to Qwen's prompt.
  3. `atomic_sleepbrain` : v1.2-style single-skill BM25 (no Cost-Router chaining/fusion).
  4. `sleepbrain_v13`    : Full v1.3 AST Composite Chaining + Cascade Heal + Cost-Router.

All latency, token counts, LLM call counts, and pass rates are 100% real local execution.
Cloud API cost comparisons use `CompoundingMetrics.modeled_cloud_api_table` (explicitly badged MODELED).
"""

import argparse
import copy
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from sleepbrain.contracts import evaluate_contract
from sleepbrain.open_agent import extract_python_code
from sleepbrain.router import _find_task_fields_and_clauses
from sleepbrain.sandbox import SubprocessSandbox
from sleepbrain.sdk import SleepBrainEngine
from sleepbrain.telemetry import (
    CallRecord,
    CompoundingMetrics,
    TrackedLocalQwenAdapter,
)

SYS_PROMPT = (
    "You are a concise Python data engineer. Return only a single pure-Python function "
    "`def solve(rows):` using built-ins (`int`, `float`, `str`, `round`, `abs`, `.strip()`, "
    "`.lower()`, `.upper()`, `.replace()`) or optional `re`/`math`.\n"
    "Always modify ONLY the requested column key(s) in `nr = dict(r)` using the exact key "
    "name(s) from the task/input and append `nr` (never create a `'col'` key and never rebuild a literal dict):\n"
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['<exact_key>'] = ...\n"
    "        out.append(nr)\n"
    "    return out"
)


def _solve_with_retry(
    llm: TrackedLocalQwenAdapter,
    metrics: CompoundingMetrics,
    baseline: str,
    epoch: str,
    task_id: str,
    task_desc: str,
    sample_input: Any,
    extra_notes: str = "",
    output_contract: Optional[List[Dict[str, Any]]] = None,
    max_attempts: int = 1,
) -> Tuple[bool, Any, str, int, int, float, int]:
    """Run live Qwen up to `max_attempts` with ZERO oracle answers leaked into prompts."""
    notes_block = f"Learned operational notes:\n{extra_notes}\n\n" if extra_notes else ""
    last_err = ""
    total_pt = 0
    total_ct = 0
    total_ms = 0.0
    calls = 0
    last_code = ""
    _, t_in, t_out, _, _ = _find_task_fields_and_clauses(task_desc, sample_input)
    def_kw = {"field": t_out[-1]} if t_out else ({"field": t_in[0]} if len(t_in) == 1 else None)

    for attempt in range(max_attempts):
        retry_hint = f"\nPrevious error to fix: {last_err}" if (attempt > 0 and last_err) else ""
        prompt = (
            f"{notes_block}"
            f"Task: {task_desc}\n"
            f"Sample input: {json.dumps(sample_input)}\n"
            f"{retry_hint}\n"
            f"Write `def solve(rows):`:"
        )
        txt, pt, ct, ms = llm.generate(prompt, system_prompt=SYS_PROMPT)
        calls += 1
        total_pt += pt
        total_ct += ct
        total_ms += ms
        code = extract_python_code(txt)
        last_code = code

        res = SubprocessSandbox.run(code, "solve", args=(copy.deepcopy(sample_input),), timeout_s=3.0)
        ok_try = bool(res.ok)
        err_try = res.error if not res.ok else ""
        if ok_try and output_contract:
            ok_c, msg_c = evaluate_contract(
                output_contract, res.value, input_args=(sample_input,), default_kwargs=def_kw
            )
            if not ok_c:
                ok_try = False
                err_try = f"Postcondition check failed: {msg_c}"

        metrics.record_call(
            CallRecord(
                epoch=epoch,
                baseline=baseline,
                task_id=task_id,
                kind="llm_wake",
                prompt_tokens=pt,
                completion_tokens=ct,
                elapsed_ms=ms,
                passed=ok_try,
            )
        )
        if ok_try:
            return True, res.value, code, total_pt, total_ct, total_ms, calls
        last_err = err_try

    return False, None, last_code, total_pt, total_ct, total_ms, calls


def build_benchmark_days() -> List[Tuple[str, int, List[Dict[str, Any]]]]:
    """18 deterministic tasks across 4 days testing atomic -> multi-step -> drift -> v2 recovery."""
    day1 = [
        {
            "task_id": "d1_int",
            "category": "atomic",
            "skill_hint": "int_qty",
            "task": "Parse whitespace integer string into int in 'qty'",
            "input": [{"id": 1, "qty": " 42 ", "rev": 1}],
            "expected": [{"id": 1, "qty": 42, "rev": 1}],
            "contract": [{"type": "field_type", "field": "$target", "expected": "int"}, {"type": "preserve_other_keys"}],
        },
        {
            "task_id": "d1_tag",
            "category": "atomic",
            "skill_hint": "clean_tag",
            "task": "Trim whitespace and lowercase text in 'tag'",
            "input": [{"id": 1, "tag": " OPS ", "rev": 1}],
            "expected": [{"id": 1, "tag": "ops", "rev": 1}],
            "contract": [{"type": "forbid_regex", "field": "$target", "pattern": r"[A-Z]|\s"}, {"type": "preserve_other_keys"}],
        },
        {
            "task_id": "d1_pct",
            "category": "atomic",
            "skill_hint": "pct_rate",
            "task": "Multiply decimal float by 100 rounded to 2 decimals in 'rate'",
            "input": [{"id": 1, "rate": 0.125, "rev": 1}],
            "expected": [{"id": 1, "rate": 12.5, "rev": 1}],
            "contract": [{"type": "number_range", "field": "$target", "min": 0, "max": 100}, {"type": "preserve_other_keys"}],
        },
        {
            "task_id": "d1_slug",
            "category": "atomic",
            "skill_hint": "slug_code",
            "task": "Replace spaces with underscores and lowercase text in 'code'",
            "input": [{"id": 1, "code": "Alpha Beta", "rev": 1}],
            "expected": [{"id": 1, "code": "alpha_beta", "rev": 1}],
            "contract": [{"type": "forbid_regex", "field": "$target", "pattern": r"\s|[A-Z]"}, {"type": "preserve_other_keys"}],
        },
    ]

    day2 = [
        {
            "task_id": "d2_pipe1",
            "category": "multi_step",
            "comp_hint": "comp_3step_ops",
            "task": (
                "Parse whitespace integer string into int in 'units', "
                "trim whitespace and lowercase text in 'dept', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'margin'"
            ),
            "input": [{"id": 1, "units": " 18 ", "dept": " SALES ", "margin": 0.25, "audit": "y"}],
            "expected": [{"id": 1, "units": 18, "dept": "sales", "margin": 25.0, "audit": "y"}],
            "contract": [
                {"type": "field_type", "field": "units", "expected": "int"},
                {"type": "forbid_regex", "field": "dept", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "margin", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d2_pipe2",
            "category": "multi_step",
            "comp_hint": "comp_3step_ops",
            "task": (
                "Parse whitespace integer string into int in 'seats', "
                "trim whitespace and lowercase text in 'team', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'commission'"
            ),
            "input": [{"id": 2, "seats": " 9 ", "team": " ENG ", "commission": 0.085, "region": "eu"}],
            "expected": [{"id": 2, "seats": 9, "team": "eng", "commission": 8.5, "region": "eu"}],
            "contract": [
                {"type": "field_type", "field": "seats", "expected": "int"},
                {"type": "forbid_regex", "field": "team", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "commission", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d2_novel",
            "category": "novel",
            "skill_hint": "abs_delta",
            "task": "Convert negative integer to positive absolute value in 'delta'",
            "input": [{"id": 4, "delta": -42, "memo": "ok"}],
            "expected": [{"id": 4, "delta": 42, "memo": "ok"}],
            "contract": [{"type": "number_range", "field": "$target", "min": 0}, {"type": "preserve_other_keys"}],
        },
    ]

    day3 = [
        {
            "task_id": "d3_comp_hit1",
            "category": "composite_hit",
            "task": (
                "Parse whitespace integer string into int in 'stock', "
                "trim whitespace and lowercase text in 'division', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'discount'"
            ),
            "input": [{"id": 10, "stock": " 75 ", "division": " RETAIL ", "discount": 0.15, "src": "pos"}],
            "expected": [{"id": 10, "stock": 75, "division": "retail", "discount": 15.0, "src": "pos"}],
            "contract": [
                {"type": "field_type", "field": "stock", "expected": "int"},
                {"type": "forbid_regex", "field": "division", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "discount", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d3_partial_mix",
            "category": "hybrid_partial",
            "task": (
                "Trim whitespace and lowercase text in 'dept' and "
                "multiply integer 'score' by 10"
            ),
            "input": [{"id": 12, "dept": " HR ", "score": 6, "keep": True}],
            "expected": [{"id": 12, "dept": "hr", "score": 60, "keep": True}],
            "contract": [
                {"type": "forbid_regex", "field": "dept", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "score", "min": 10},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d3_drift",
            "category": "format_drift",
            "task": (
                "Parse whitespace integer string into int in 'units', "
                "trim whitespace and lowercase text in 'dept', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'margin'"
            ),
            "input": [{"id": 13, "units": "1,250", "dept": " FIN ", "margin": 0.3}],
            "expected": [{"id": 13, "units": 1250, "dept": "fin", "margin": 30.0}],
            "contract": [
                {"type": "field_type", "field": "units", "expected": "int"},
                {"type": "forbid_regex", "field": "dept", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "margin", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
    ]

    day4 = [
        {
            "task_id": "d4_v2_rec1",
            "category": "composite_v2_hit",
            "task": (
                "Parse whitespace integer string into int in 'units', "
                "trim whitespace and lowercase text in 'dept', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'margin'"
            ),
            "input": [{"id": 20, "units": "2,400", "dept": " LEGAL ", "margin": 0.12}],
            "expected": [{"id": 20, "units": 2400, "dept": "legal", "margin": 12.0}],
            "contract": [
                {"type": "field_type", "field": "units", "expected": "int"},
                {"type": "forbid_regex", "field": "dept", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "margin", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d4_v2_rec2",
            "category": "composite_v2_hit",
            "task": (
                "Parse whitespace integer string into int in 'orders', "
                "trim whitespace and lowercase text in 'channel', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'fee'"
            ),
            "input": [{"id": 21, "orders": "9,950", "channel": " WEB ", "fee": 0.045, "tag_orig": "a"}],
            "expected": [{"id": 21, "orders": 9950, "channel": "web", "fee": 4.5, "tag_orig": "a"}],
            "contract": [
                {"type": "field_type", "field": "orders", "expected": "int"},
                {"type": "forbid_regex", "field": "channel", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "fee", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d4_v2_rec3",
            "category": "composite_v2_hit",
            "task": (
                "Parse whitespace integer string into int in 'batch', "
                "trim whitespace and lowercase text in 'hub', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'yield_rate'"
            ),
            "input": [{"id": 22, "batch": "10,500", "hub": " NYC ", "yield_rate": 0.992}],
            "expected": [{"id": 22, "batch": 10500, "hub": "nyc", "yield_rate": 99.2}],
            "contract": [
                {"type": "field_type", "field": "batch", "expected": "int"},
                {"type": "forbid_regex", "field": "hub", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "yield_rate", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d4_chain_mix1",
            "category": "wake_chain_mix",
            "task": (
                "Replace spaces with underscores and lowercase text in 'project', "
                "trim whitespace and lowercase text in 'owner', and "
                "convert negative integer to positive absolute value in 'variance'"
            ),
            "input": [{"id": 23, "project": "Cloud Core", "owner": " DEV ", "variance": -15}],
            "expected": [{"id": 23, "project": "cloud_core", "owner": "dev", "variance": 15}],
            "contract": [
                {"type": "forbid_regex", "field": "project", "pattern": r"\s|[A-Z]"},
                {"type": "forbid_regex", "field": "owner", "pattern": r"\s|[A-Z]"},
                {"type": "number_range", "field": "variance", "min": 0},
                {"type": "preserve_other_keys"},
            ],
        },
        {
            "task_id": "d4_v2_rec4",
            "category": "composite_v2_hit",
            "task": (
                "Parse whitespace integer string into int in 'tickets', "
                "trim whitespace and lowercase text in 'queue', and "
                "multiply decimal float by 100 rounded to 2 decimals in 'sla'"
            ),
            "input": [{"id": 25, "tickets": "3,120", "queue": " TIER1 ", "sla": 0.975}],
            "expected": [{"id": 25, "tickets": 3120, "queue": "tier1", "sla": 97.5}],
            "contract": [
                {"type": "field_type", "field": "tickets", "expected": "int"},
                {"type": "forbid_regex", "field": "queue", "pattern": r"[A-Z]|\s"},
                {"type": "number_range", "field": "sla", "min": 0, "max": 100},
                {"type": "preserve_other_keys"},
            ],
        },
    ]

    return [
        ("day1_cold_start", 1, day1),
        ("day2_multi_step", 2, day2),
        ("day3_composite_and_drift", 3, day3),
        ("day4_v2_recovery", 4, day4),
    ]


def run_benchmark(model_path: str, out_json_path: str) -> Dict[str, Any]:
    if not Path(model_path).exists():
        raise FileNotFoundError(
            f"Local GGUF model missing at {model_path}. Run on provisioned Qwen2.5-1.5B GGUF."
        )

    llm = TrackedLocalQwenAdapter(
        model_path=model_path,
        n_ctx=1024,
        n_threads=max(1, min(4, os.cpu_count() or 2)),
        max_tokens=128,
        temperature=0.0,
    )
    metrics = CompoundingMetrics()
    days = build_benchmark_days()
    epoch_names = [e for e, _, _ in days]

    # 1. Raw Qwen (zero persistence, zero skill cache)
    print("\n=== Baseline 1/4: raw_qwen ===")
    for epoch, _, tasks in days:
        for t in tasks:
            ok_try, val, _, pt, ct, ms, calls = _solve_with_retry(
                llm, metrics, "raw_qwen", epoch, t["task_id"], t["task"], t["input"], output_contract=t["contract"]
            )
            passed = bool(ok_try and val == t["expected"])
            metrics.record_task(
                "raw_qwen",
                epoch,
                {
                    "task_id": t["task_id"],
                    "passed": passed,
                    "llm_calls": calls,
                    "prompt_tokens": pt,
                    "completion_tokens": ct,
                    "total_tokens": pt + ct,
                    "elapsed_ms": round(ms, 2),
                    "skill_hit": False,
                },
            )
            print(f"  [raw_qwen] {t['task_id']:14s} pass={passed} calls={calls} tok={pt+ct} ms={ms:.0f}")

    # 2. Text Dreaming (accumulates natural-language "notes" appended to context each night)
    print("\n=== Baseline 2/4: text_dreaming ===")
    dreamed_notes: List[str] = []
    for epoch, day_num, tasks in days:
        notes_txt = "\n".join(dreamed_notes[-6:])
        for t in tasks:
            ok_try, val, _, pt, ct, ms, calls = _solve_with_retry(
                llm,
                metrics,
                "text_dreaming",
                epoch,
                t["task_id"],
                t["task"],
                t["input"],
                extra_notes=notes_txt,
                output_contract=t["contract"],
            )
            passed = bool(ok_try and val == t["expected"])
            metrics.record_task(
                "text_dreaming",
                epoch,
                {
                    "task_id": t["task_id"],
                    "passed": passed,
                    "llm_calls": calls,
                    "prompt_tokens": pt,
                    "completion_tokens": ct,
                    "total_tokens": pt + ct,
                    "elapsed_ms": round(ms, 2),
                    "skill_hit": False,
                },
            )
            print(f"  [text_dream] {t['task_id']:14s} pass={passed} calls={calls} tok={pt+ct} ms={ms:.0f}")
        if day_num == 1:
            dreamed_notes.extend([
                "- Parse ints with int(str(val).strip()).",
                "- Normalize strings with str(val).strip().lower().",
                "- Convert float fractions to pct via round(float(val)*100, 2).",
                "- Convert slugs via str(val).strip().lower().replace(' ', '_').",
            ])
        elif day_num == 2:
            dreamed_notes.append("- Negative ints to positive via abs(int(val)).")
        elif day_num == 3:
            dreamed_notes.append("- Remove thousands separators using .replace(',', '') before int().")

    # 3. Atomic SleepBrain (v1.2-style single-skill BM25 without multi-step chaining/partial fallback)
    print("\n=== Baseline 3/4: atomic_sleepbrain (v1.2 baseline) ===")
    with tempfile.TemporaryDirectory() as ws_v12:
        sb12 = SleepBrainEngine(workspace_dir=ws_v12)
        try:
            for epoch, day_num, tasks in days:
                for t in tasks:
                    t0 = time.perf_counter()
                    # Single-skill retrieval can only hit directly when task is atomic (single column, not multi-step)
                    routed_ok = False
                    routed_val = None
                    q_count = 0
                    h_count = 0
                    pt = ct = calls = 0
                    hit_flag = False
                    if t["category"] in ("atomic", "atomic_repeat"):
                        hits = sb12.retrieve(t["task"], input_schema_keys=list(t["input"][0].keys()), top_k=1)
                        if hits and hits[0][1] >= 1.0:
                            sk = hits[0][0]
                            # Attempt direct field bind for single-skill baseline
                            in_keys = [k for k in t["input"][0].keys() if k != "id" and k in t["task"]]
                            kw = {"field": in_keys[0]} if in_keys else {}
                            ok_c, val_c, msg_c = sb12.call_skill(sk.name, t["input"], contract_specs=t["contract"], day=day_num, skill_kwargs=kw)
                            if ok_c:
                                routed_ok = True
                                routed_val = val_c
                                hit_flag = True
                            elif msg_c.startswith("QUARANTINED"):
                                q_count += 1
                    if not routed_ok:
                        ok_try, val_try, code_try, pt, ct, _, calls = _solve_with_retry(
                            llm, metrics, "atomic_sleepbrain", epoch, t["task_id"], t["task"], t["input"], output_contract=t["contract"]
                        )
                        routed_ok = ok_try
                        routed_val = val_try
                        if ok_try and t["category"] in ("atomic", "novel"):
                            sb12.record_trace(t["task"], code_try, t["input"], val_try, skill_name=t.get("skill_hint"), output_contract=t["contract"])
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    passed = bool(routed_ok and routed_val == t["expected"])
                    if hit_flag:
                        metrics.record_call(
                            CallRecord(
                                epoch=epoch,
                                baseline="atomic_sleepbrain",
                                task_id=t["task_id"],
                                kind="skill_hit",
                                prompt_tokens=0,
                                completion_tokens=0,
                                elapsed_ms=elapsed_ms,
                                passed=passed,
                            )
                        )
                    metrics.record_task(
                        "atomic_sleepbrain",
                        epoch,
                        {
                            "task_id": t["task_id"],
                            "passed": passed,
                            "llm_calls": calls,
                            "prompt_tokens": pt,
                            "completion_tokens": ct,
                            "total_tokens": pt + ct,
                            "elapsed_ms": round(elapsed_ms, 2),
                            "skill_hit": hit_flag,
                            "drift_quarantine": q_count,
                            "drift_heal": h_count,
                        },
                    )
                    print(f"  [v1.2_atom] {t['task_id']:14s} pass={passed} hit={hit_flag} calls={calls} tok={pt+ct} ms={elapsed_ms:.1f}")
                sb12.sleep(day=day_num, min_chain_occurrences=999)  # v1.2 does NOT fuse chains
        finally:
            sb12.close()

    # 4. SleepBrain v1.3.0 (Composite Skill Chaining + Dependency-Cascade Heal + Cost-Router)
    print("\n=== Baseline 4/4: sleepbrain_v13 (Autonomous Cost-Router + Composites) ===")
    v13_routes: List[Dict[str, Any]] = []
    v13_sleep_diffs: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as ws_v13:
        sb13 = SleepBrainEngine(workspace_dir=ws_v13)
        try:
            def qwen_router_fn(prompt: str):
                txt, pt, ct, _ = llm.generate(prompt, system_prompt=SYS_PROMPT)
                return txt, pt, ct

            for epoch, day_num, tasks in days:
                for t in tasks:
                    res = sb13.route_and_run(
                        task_description=t["task"],
                        sample_input=t["input"],
                        llm_fn=qwen_router_fn,
                        output_contract=t["contract"],
                        day=day_num,
                        auto_record=True,
                        skill_name_hint=t.get("skill_hint"),
                        composite_name_hint=t.get("comp_hint"),
                    )

                    passed = bool(res["ok"] and res["value"] == t["expected"])
                    if not passed:
                        print(f"    DEBUG {t['task_id']}: ok={res['ok']} route={res['routed_via']} msg={res['message']} val={res['value']}")
                    hit_flag = res["llm_calls"] == 0 and passed
                    q_cnt = len(res.get("quarantined_skills") or [])
                    if res["llm_calls"] > 0:
                        metrics.record_call(
                            CallRecord(
                                epoch=epoch,
                                baseline="sleepbrain_v13",
                                task_id=t["task_id"],
                                kind="llm_wake",
                                prompt_tokens=res["prompt_tokens"],
                                completion_tokens=res["completion_tokens"],
                                elapsed_ms=res["elapsed_ms"],
                                passed=passed,
                            )
                        )
                        for _extra_c in range(1, int(res["llm_calls"])):
                            metrics.record_call(
                                CallRecord(
                                    epoch=epoch,
                                    baseline="sleepbrain_v13",
                                    task_id=t["task_id"],
                                    kind="llm_wake",
                                    prompt_tokens=0,
                                    completion_tokens=0,
                                    elapsed_ms=0.0,
                                    passed=passed,
                                )
                            )
                    else:
                        metrics.record_call(
                            CallRecord(
                                epoch=epoch,
                                baseline="sleepbrain_v13",
                                task_id=t["task_id"],
                                kind="skill_hit",
                                prompt_tokens=0,
                                completion_tokens=0,
                                elapsed_ms=res["elapsed_ms"],
                                passed=passed,
                            )
                        )
                    metrics.record_task(
                        "sleepbrain_v13",
                        epoch,
                        {
                            "task_id": t["task_id"],
                            "passed": passed,
                            "llm_calls": res["llm_calls"],
                            "prompt_tokens": res["prompt_tokens"],
                            "completion_tokens": res["completion_tokens"],
                            "total_tokens": res["total_tokens"],
                            "elapsed_ms": res["elapsed_ms"],
                            "skill_hit": hit_flag,
                            "drift_quarantine": q_cnt,
                            "drift_heal": 0,
                            "routed_via": res["routed_via"],
                        },
                    )
                    v13_routes.append(
                        {
                            "day": day_num,
                            "task_id": t["task_id"],
                            "category": t["category"],
                            "routed_via": res["routed_via"],
                            "skills_used": res["skills_used"],
                            "quarantined": res.get("quarantined_skills", []),
                            "llm_calls": res["llm_calls"],
                            "tokens": res["total_tokens"],
                            "ms": res["elapsed_ms"],
                            "passed": passed,
                        }
                    )
                    print(
                        f"  [v1.3] {t['task_id']:14s} route={res['routed_via']:28s} "
                        f"pass={passed} calls={res['llm_calls']} tok={res['total_tokens']} ms={res['elapsed_ms']:.1f}"
                    )

                diff = sb13.sleep(day=day_num, min_chain_occurrences=2)
                v13_sleep_diffs.append(diff.to_dict())
                print(f"  [Sleep {day_num}] {diff.plain_english()}")
        finally:
            sb13.close()

    baselines = {}
    for bname in ("raw_qwen", "text_dreaming", "atomic_sleepbrain", "sleepbrain_v13"):
        baselines[bname] = metrics.summarize_baseline(bname, epoch_names)

    raw_tot = baselines["raw_qwen"]
    v13_vs_raw = CompoundingMetrics.compute_vs_raw(baselines["sleepbrain_v13"], raw_tot)
    v13_vs_dream = CompoundingMetrics.compute_vs_raw(baselines["sleepbrain_v13"], baselines["text_dreaming"])
    v13_vs_v12 = CompoundingMetrics.compute_vs_raw(baselines["sleepbrain_v13"], baselines["atomic_sleepbrain"])
    modeled_cloud = CompoundingMetrics.modeled_cloud_api_table(baselines)

    report = {
        "benchmark": "sleepbrain_v13_composite_router_live_qwen",
        "model": Path(model_path).name,
        "measurement_honesty": "100% live local Qwen2.5-1.5B execution; modeled_cloud_api is explicitly badged MODELED.",
        "tasks_total_per_baseline": sum(len(ts) for _, _, ts in days),
        "epochs": epoch_names,
        "baselines": baselines,
        "compounding_savings": {
            "v13_vs_raw_qwen": v13_vs_raw,
            "v13_vs_text_dreaming": v13_vs_dream,
            "v13_vs_atomic_v12": v13_vs_v12,
        },
        "v13_routing_trace": v13_routes,
        "v13_sleep_diffs": v13_sleep_diffs,
        "modeled_cloud_api": modeled_cloud,
    }

    Path(out_json_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json_path).write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n" + "=" * 86)
    print("SLEEPBRAIN v1.3.0 — LIVE QWEN2.5-1.5B 4-DAY COMPOSITE & COST-ROUTER SCOREBOARD")
    print("=" * 86)
    for bname in ("raw_qwen", "text_dreaming", "atomic_sleepbrain", "sleepbrain_v13"):
        s = baselines[bname]["totals"]
        print(
            f"{bname:18s} | Pass: {s['tasks_passed']:2d}/{s['tasks_total']:2d} ({s['pass_rate_pct']:5.1f}%) | "
            f"Calls: {s['llm_calls']:2d} | Tok: {s['total_tokens']:5d} | "
            f"Hits: {s['skill_hits']:2d} | Total ms: {s['total_ms']:8.1f}"
        )
    print("-" * 86)
    print(
        f"v1.3 vs raw_qwen       -> Token Reduction: {v13_vs_raw['token_reduction_pct']}% | "
        f"LLM Call Reduction: {v13_vs_raw['llm_call_reduction_pct']}% | "
        f"Speedup: {v13_vs_raw['latency_speedup_x']}x"
    )
    print(
        f"v1.3 vs text_dreaming  -> Token Reduction: {v13_vs_dream['token_reduction_pct']}% | "
        f"LLM Call Reduction: {v13_vs_dream['llm_call_reduction_pct']}% | "
        f"Speedup: {v13_vs_dream['latency_speedup_x']}x"
    )
    print(
        f"v1.3 vs atomic_v12     -> Token Reduction: {v13_vs_v12['token_reduction_pct']}% | "
        f"LLM Call Reduction: {v13_vs_v12['llm_call_reduction_pct']}% | "
        f"Speedup: {v13_vs_v12['latency_speedup_x']}x"
    )
    print("=" * 86)
    return report


def main():
    parser = argparse.ArgumentParser(description="Run SleepBrain v1.3 Live Qwen2.5-1.5B Composite & Cost-Router Benchmark")
    parser.add_argument("--model", default="models/qwen2.5-1.5b-instruct-q4_k_m.gguf")
    parser.add_argument("--out", default="benchmarks/v13_composite_router.json")
    args = parser.parse_args()
    run_benchmark(model_path=args.model, out_json_path=args.out)


if __name__ == "__main__":
    main()
