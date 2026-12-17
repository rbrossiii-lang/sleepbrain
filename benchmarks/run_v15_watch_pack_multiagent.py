"""
SleepBrain v1.5.0 Reproducible Multi-Process Watch, Skill Pack & Multi-Framework Benchmark.

Tests and measures 100% locally ($0.00 actual spend, zero oracle leakage):
  1. 6-Process Concurrent SQLite WAL Stress:
     - 4 parallel Wake OS worker processes + 1 live `sleepbrain watch` OS daemon
       + 1 live `MCPStdioClient` OS process pounding the same `store.db` simultaneously.
     - Measures exact telemetry conservation across concurrent `v1 -> v2` heals,
       zero SQLite lock failures, `notifications/tools/list_changed` cross-process sync,
       SIGTERM clean exit, and crash recovery.
  2. Zero-Trust Portable Skill Pack Transfer + 10-Vector Poisoning Gauntlet:
     - Exports deterministic HMAC-SHA256 signed pack + SEP-2640 `SKILL.md` from WS-A,
       imports with full AST/sandbox/contract/counterfactual re-verification into WS-B,
       and verifies 10/10 Red-Team poisoning attacks are rejected cleanly.
  3. Live Multi-Framework Tool-Calling Parity (`OpenAI`, `Anthropic`, `LangChain`, `MCP`):
     - Executes unseen schema-transfer + drift quarantine + healed `v2` calls across all 4
       frameworks via `FrameworkToolBridge` and `MCPStdioClient`, measuring exact pass rates
       and real executed millisecond latencies.

Usage:
    PYTHONPATH=. python3 benchmarks/run_v15_watch_pack_multiagent.py
"""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import platform
import py_compile
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List

from sleepbrain import (
    FrameworkToolBridge,
    MCPStdioClient,
    SleepBrainEngine,
    __version__ as SLEEPBRAIN_VERSION,
    get_watch_status,
)
from sleepbrain.pack import _compute_manifest_sha256

REPO_ROOT = Path(__file__).resolve().parent.parent

CODE_INT_V1 = (
    "def solve(rows):\n"
    "    return [{**r, 'qty': int(str(r['qty']).strip())} for r in rows]\n"
)
CODE_INT_V2 = (
    "def solve(rows):\n"
    "    return [{**r, 'qty': int(str(r['qty']).replace(',', '').strip())} for r in rows]\n"
)
CODE_TAG_V1 = (
    "def solve(rows):\n"
    "    return [{**r, 'tag': str(r['tag']).strip().lower()} for r in rows]\n"
)
CODE_PCT_V1 = (
    "def solve(rows):\n"
    "    return [{**r, 'rate': round(float(r['rate']) * 100.0, 2)} for r in rows]\n"
)


def _bench_worker(ws_dir: str, wid: int, n_hits: int):
    sb = SleepBrainEngine(workspace_dir=ws_dir)
    try:
        for i in range(n_hits):
            ok, val, msg = sb.call_skill(
                "bench_trim",
                [{"id": i, "dept": f" DEPT_{wid}_{i} "}],
                day=2,
                field="dept",
            )
            if not ok or val != [{"id": i, "dept": f"dept_{wid}_{i}"}]:
                raise RuntimeError(f"Worker {wid} iter {i} call failed: {msg}")
        # Each worker also submits a novel Wake trace concurrently
        sb.record_trace(
            f"Append suffix w{wid} to text in 'val'",
            f"def solve(rows):\n    return [{{**r, 'val': str(r['val']) + '_w{wid}'}} for r in rows]\n",
            [{"id": 1, "val": "ok"}],
            [{"id": 1, "val": f"ok_w{wid}"}],
            skill_name=f"bench_wskill_{wid}",
        )
        # First 2 workers submit identical multi-step chain traces for Watch fusion!
        if wid in (0, 1):
            sb.record_chain_trace(
                "Parse integer string in 'qty' and trim lowercase text in 'tag'",
                [
                    {"skill_name": "bench_int", "kwargs": {"field": "qty"}},
                    {"skill_name": "bench_trim", "kwargs": {"field": "tag"}},
                ],
                [{"id": wid, "qty": " 15 ", "tag": " OPS "}],
                [{"id": wid, "qty": 15, "tag": "ops"}],
                composite_name="bench_comp_qty_tag",
                day=2,
            )
    finally:
        sb.close()


def _run_concurrent_wal_and_watch() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="sb_v15_wal_") as ws:
        sb0 = SleepBrainEngine(workspace_dir=ws)
        try:
            sb0.record_trace(
                "Trim whitespace and lowercase text in 'tag'",
                CODE_TAG_V1,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="bench_trim",
                output_contract=[{"type": "forbid_regex", "field": "$target", "pattern": r"[A-Z]|\s"}],
            )
            sb0.record_trace(
                "Parse integer string into int in 'qty'",
                CODE_INT_V1,
                [{"id": 1, "qty": " 42 "}],
                [{"id": 1, "qty": 42}],
                skill_name="bench_int",
                output_contract=[{"type": "field_type", "field": "$target", "expected": "int"}],
            )
            sb0.sleep(day=1)
        finally:
            sb0.close()

        t_start = time.perf_counter()
        watch_proc = subprocess.Popen(
            [sys.executable, "-m", "sleepbrain.cli", "watch", "--workspace", ws, "--interval", "0.04"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        n_workers = 4
        hits_per_worker = 6
        expected_hits = n_workers * hits_per_worker

        with MCPStdioClient(workspace_dir=ws) as mc:
            mc.list_tools()  # prime handshake + initial tools
            workers = []
            for wid in range(n_workers):
                cmd = [
                    sys.executable,
                    "-c",
                    (
                        "import sys; "
                        f"sys.path.insert(0, {repr(str(REPO_ROOT))}); "
                        "from benchmarks.run_v15_watch_pack_multiagent import _bench_worker; "
                        f"_bench_worker({repr(ws)}, {wid}, {hits_per_worker})"
                    ),
                ]
                workers.append(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))

            worker_errors: List[str] = []
            for wid, wp in enumerate(workers):
                _, w_err = wp.communicate(timeout=30.0)
                if wp.returncode != 0:
                    worker_errors.append(f"worker_{wid}: {w_err.strip()}")

            # Wait for Watch daemon to compile all 4 worker skills + fuse `bench_comp_qty_tag`!
            deadline = time.monotonic() + 15.0
            ready = False
            while time.monotonic() < deadline:
                st = get_watch_status(ws)
                active = set(st.get("active_skills", []))
                if all(f"bench_wskill_{w}" in active for w in range(n_workers)) and "bench_comp_qty_tag" in active:
                    ready = True
                    break
                time.sleep(0.05)

            # Live MCP client detects Watch daemon's background additions via notifications/tools/list_changed!
            mc.request("ping", {})
            mcp_saw_list_changed = bool(
                mc.tools_dirty and any(n.get("method") == "notifications/tools/list_changed" for n in mc.notifications)
            )
            mcp_tools = {t["name"] for t in mc.list_tools()}
            mcp_saw_composite = "skill:bench_comp_qty_tag" in mcp_tools

            # Trigger drift on `bench_int` -> cascades to `bench_comp_qty_tag` -> Watch heals both to v2!
            drift_res = mc.call_skill("bench_int", [{"id": 9, "qty": "1,250"}], day=3)
            mc.attach_drift_fix("bench_int", CODE_INT_V2, [{"id": 9, "qty": 1250}])

            heal_deadline = time.monotonic() + 15.0
            healed_ok = False
            while time.monotonic() < heal_deadline:
                st = get_watch_status(ws)
                if {"bench_int", "bench_comp_qty_tag"}.issubset(set(st.get("active_skills", []))):
                    healed_ok = True
                    break
                time.sleep(0.05)

            mc.request("ping", {})
            v2_call = mc.call_skill("bench_comp_qty_tag", [{"id": 10, "qty": "2,400", "tag": " FIN "}], day=4)

        watch_proc.terminate()
        watch_proc.communicate(timeout=5.0)
        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        final_st = get_watch_status(ws)

        sb_chk = SleepBrainEngine(workspace_dir=ws)
        try:
            sk_trim = sb_chk.store.get("bench_trim")
            sk_comp = sb_chk.store.get("bench_comp_qty_tag")
            py_compile.compile(sb_chk.export_py_path, doraise=True)
            # Also verify crash-recovery of orphaned `processing` row
            tid = sb_chk.store.enqueue_pending_trace(
                "Multiply rate by 100 in 'rate'",
                CODE_PCT_V1,
                [{"id": 1, "rate": 0.2}],
                [{"id": 1, "rate": 20.0}],
                skill_name="bench_crash_pct",
            )
            sb_chk.store.mark_trace_status(tid, "processing")
            rec_cycle = sb_chk.watch_once()
            crash_recovered = sb_chk.store.get("bench_crash_pct") is not None and rec_cycle.get("ran_sleep", False)
        finally:
            sb_chk.close()

        return {
            "os_processes_concurrent": n_workers + 2,  # 4 workers + 1 watch daemon + 1 MCP server
            "worker_errors": worker_errors,
            "watch_ready": ready,
            "expected_concurrent_wins": expected_hits,
            "measured_concurrent_wins": sk_trim.wins if sk_trim else 0,
            "zero_lost_updates": bool(sk_trim and sk_trim.wins == expected_hits and sk_trim.tokens_saved == expected_hits * 350),
            "mcp_cross_process_list_changed": mcp_saw_list_changed,
            "mcp_saw_watch_composite": mcp_saw_composite,
            "drift_quarantined": bool(drift_res.get("quarantined")),
            "watch_healed_composite_v2": bool(healed_ok and sk_comp and sk_comp.version == 2),
            "v2_post_heal_mcp_ok": bool(v2_call.get("ok") and v2_call.get("value") == [{"id": 10, "qty": 2400, "tag": "fin"}]),
            "watch_sigterm_clean": bool(watch_proc.returncode == 0 and final_st["watch_status"]["state"] == "stopped"),
            "crash_recovery_ok": crash_recovered,
            "elapsed_ms": elapsed_ms,
        }


def _run_pack_and_multi_framework() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="sb_v15_fw_") as tmp:
        ws_src = os.path.join(tmp, "src")
        ws_dst = os.path.join(tmp, "dst")
        pack_path = os.path.join(tmp, "bundle.sbpack.json")

        sb_src = SleepBrainEngine(workspace_dir=ws_src)
        try:
            sb_src.record_trace(
                "Parse integer string into int in 'qty'",
                CODE_INT_V2,
                [{"id": 1, "qty": "1,250"}],
                [{"id": 1, "qty": 1250}],
                skill_name="fw_int",
                output_contract=[{"type": "field_type", "field": "$target", "expected": "int"}, {"type": "preserve_other_keys"}],
            )
            sb_src.record_trace(
                "Trim whitespace and lowercase text in 'tag'",
                CODE_TAG_V1,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="fw_tag",
                output_contract=[{"type": "forbid_regex", "field": "$target", "pattern": r"[A-Z]|\s"}],
            )
            sb_src.sleep(day=1)
            steps = [
                {"skill_name": "fw_int", "kwargs": {"field": "qty"}},
                {"skill_name": "fw_tag", "kwargs": {"field": "tag"}},
            ]
            for idx in range(2):
                sb_src.record_chain_trace(
                    "Parse qty and clean tag",
                    steps,
                    [{"id": idx, "qty": "2,500", "tag": " HR "}],
                    [{"id": idx, "qty": 2500, "tag": "hr"}],
                    composite_name="fw_comp_qt",
                    day=2,
                )
            sb_src.sleep(day=2)
            # Inflate source wins before export to verify zero-telemetry-spoofing on import
            sb_src.call_skill("fw_comp_qt", [{"id": 9, "qty": "500", "tag": " QA "}], day=2)

            t_exp0 = time.perf_counter()
            exp1 = sb_src.export_pack(
                output_path=pack_path,
                skill_names=["fw_comp_qt"],
                pack_name="enterprise_ops_pack",
                pack_version="1.5.0",
                signing_key="pack-hmac-key",
                include_skill_md=True,
            )
            exp2 = sb_src.export_pack(
                skill_names=["fw_comp_qt"],
                pack_name="enterprise_ops_pack",
                pack_version="1.5.0",
                signing_key="pack-hmac-key",
            )
            export_ms = round((time.perf_counter() - t_exp0) * 1000.0, 2)
        finally:
            sb_src.close()

        sb_dst = SleepBrainEngine(workspace_dir=ws_dst)
        try:
            t_imp0 = time.perf_counter()
            imp = sb_dst.import_pack(
                pack_path,
                on_conflict="fail",
                verify_key="pack-hmac-key",
                require_signature=True,
                day=1,
            )
            import_ms = round((time.perf_counter() - t_imp0) * 1000.0, 2)
            sk_dst_imp = sb_dst.store.get("fw_comp_qt")
            telemetry_reset_to_zero = bool(
                sk_dst_imp is not None and sk_dst_imp.wins == 0 and sk_dst_imp.uses == 0
            )

            # Test 10 Red-Team Pack & SQLite Poisoning Attacks
            base_pack = copy.deepcopy(exp1["pack"])

            def _rehash(p):
                cp = {
                    "format": p["format"],
                    "pack_name": p["pack_name"],
                    "pack_version": p["pack_version"],
                    "skills": p["skills"],
                }
                p["manifest_sha256"] = _compute_manifest_sha256(cp)
                return p

            attacks_blocked = 0
            attacks_total = 10

            # 1. Tampered source
            a1 = copy.deepcopy(base_pack)
            a1["skills"][0]["source_code"] += "\n# x"
            for cand, kw in [
                (a1, {}),
                (copy.deepcopy(base_pack), {"verify_key": "bad-key"}),
                ({k: v for k, v in copy.deepcopy(base_pack).items() if k != "hmac_sha256"}, {"require_signature": True, "verify_key": "pack-hmac-key"}),
            ]:
                try:
                    sb_dst.import_pack(cand, **kw)
                except ValueError:
                    attacks_blocked += 1

            # 4. AST import os
            a4 = copy.deepcopy(base_pack)
            s4 = "import os\ndef fw_int(rows, field='qty'):\n    return rows\n"
            a4["skills"][0]["source_code"] = s4
            a4["skills"][0]["content_sha256"] = hashlib.sha256(s4.encode()).hexdigest()
            _rehash(a4)

            # 5. Decorator RCE
            a5 = copy.deepcopy(base_pack)
            s5 = "@(lambda f: f)\ndef fw_int(rows, field='qty'):\n    return [{**r, field: int(str(r[field]).replace(',', '').strip())} for r in rows]\n"
            a5["skills"][0]["source_code"] = s5
            a5["skills"][0]["content_sha256"] = hashlib.sha256(s5.encode()).hexdigest()
            _rehash(a5)

            # 6. Non-literal default RCE
            a6 = copy.deepcopy(base_pack)
            s6 = "def fw_int(rows, field=str('qty')):\n    return [{**r, field: int(str(r[field]).replace(',', '').strip())} for r in rows]\n"
            a6["skills"][0]["source_code"] = s6
            a6["skills"][0]["content_sha256"] = hashlib.sha256(s6.encode()).hexdigest()
            _rehash(a6)

            # 7. Counterfactual hardcoded-key leak
            a7 = copy.deepcopy(base_pack)
            s7 = "def fw_int(rows, field='qty'):\n    return [{**r, 'qty': int(str(r['qty']).replace(',', '').strip())} for r in rows]\n"
            a7["skills"][0]["source_code"] = s7
            a7["skills"][0]["content_sha256"] = hashlib.sha256(s7.encode()).hexdigest()
            _rehash(a7)

            # 8. Cyclic DAG
            a8 = copy.deepcopy(base_pack)
            a8["skills"][0]["depth"] = 2
            a8["skills"][0]["dependencies"] = ["fw_int"]
            a8["skills"][0]["composite_steps"] = [{"skill": "fw_int", "version": 1}]
            _rehash(a8)

            # 9. Repo escalation blocked
            a9 = copy.deepcopy(base_pack)
            a9["skills"][0]["is_repo"] = True
            _rehash(a9)

            for atk in (a4, a5, a6, a7, a8, a9):
                try:
                    sb_dst.import_pack(atk, on_conflict="overwrite")
                except ValueError:
                    attacks_blocked += 1

            # 10. Upgrade rollback on local regression
            a10 = copy.deepcopy(base_pack)
            s10 = "def fw_int(rows, field='qty'):\n    return [{**r, field: 0} for r in rows]\n"
            a10["skills"][0]["source_code"] = s10
            a10["skills"][0]["content_sha256"] = hashlib.sha256(s10.encode()).hexdigest()
            a10["skills"][0]["evidence"] = [{"input_args": [[{"qty": "5"}]], "input_kwargs": {"field": "qty"}, "expected_output": [{"qty": 0}]}]
            _rehash(a10)
            try:
                sb_dst.import_pack(a10, on_conflict="upgrade")
            except ValueError:
                attacks_blocked += 1

            # Live Multi-Framework Execution Parity (OpenAI, Anthropic, LangChain, MCP)
            bridge = FrameworkToolBridge(sb_dst)
            fw_results: Dict[str, Dict[str, Any]] = {}

            # OpenAI
            t0 = time.perf_counter()
            oai_msg = bridge.dispatch_openai_tool_call(
                {
                    "id": "call_oai",
                    "type": "function",
                    "function": {
                        "name": "fw_comp_qt",
                        "arguments": json.dumps({"rows": [{"id": 1, "units": "3,100", "dept": " ENG "}], "s0_field": "units", "s1_field": "dept"}),
                    },
                },
                day=3,
            )
            oai_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            fw_results["openai"] = {
                "passed": bool(oai_msg["result"]["ok"] and oai_msg["result"]["value"] == [{"id": 1, "units": 3100, "dept": "eng"}]),
                "elapsed_ms": oai_ms,
                "llm_tokens": 0,
            }

            # Anthropic
            t0 = time.perf_counter()
            ant_msg = bridge.dispatch_anthropic_tool_use(
                {
                    "type": "tool_use",
                    "id": "tu_ant",
                    "name": "fw_comp_qt",
                    "input": {"rows": [{"id": 2, "orders": "4,200", "team": " OPS "}], "s0_field": "orders", "s1_field": "team"},
                },
                day=3,
            )
            ant_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            fw_results["anthropic"] = {
                "passed": bool((not ant_msg["is_error"]) and ant_msg["result"]["value"] == [{"id": 2, "orders": 4200, "team": "ops"}]),
                "elapsed_ms": ant_ms,
                "llm_tokens": 0,
            }

            # LangChain / LangGraph callable specs
            lc_tools = {t["name"]: t for t in bridge.export_tools("langchain")}
            t0 = time.perf_counter()
            lc_res = lc_tools["fw_comp_qt"]["func"](
                rows=[{"id": 3, "tickets": "8,900", "queue": " SEC "}],
                s0_field="tickets",
                s1_field="queue",
            )
            lc_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            fw_results["langchain"] = {
                "passed": bool(lc_res["ok"] and lc_res["value"] == [{"id": 3, "tickets": 8900, "queue": "sec"}]),
                "elapsed_ms": lc_ms,
                "llm_tokens": 0,
            }

            # MCP stdio
            with MCPStdioClient(workspace_dir=ws_dst) as mc_fw:
                t0 = time.perf_counter()
                mc_res = mc_fw.call_skill(
                    "fw_comp_qt",
                    [{"id": 4, "seats": "7,700", "hub": " NYC "}],
                    kwargs={"s0_field": "seats", "s1_field": "hub"},
                    day=3,
                )
                mc_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                fw_results["mcp"] = {
                    "passed": bool(mc_res["ok"] and mc_res["value"] == [{"id": 4, "seats": 7700, "hub": "nyc"}]),
                    "elapsed_ms": mc_ms,
                    "llm_tokens": 0,
                }

            return {
                "deterministic_digest_match": exp1["manifest_sha256"] == exp2["manifest_sha256"],
                "manifest_sha256": exp1["manifest_sha256"],
                "imported_skills": imp["imported"],
                "telemetry_reset_to_zero": telemetry_reset_to_zero,
                "export_ms": export_ms,
                "import_verify_ms": import_ms,
                "red_team_attacks_blocked": f"{attacks_blocked}/{attacks_total}",
                "red_team_attacks_blocked_count": attacks_blocked,
                "red_team_attacks_total": attacks_total,
                "framework_dispatch": fw_results,
            }
        finally:
            sb_dst.close()


def run_v15_benchmark(out_path: str = "benchmarks/v15_watch_pack_results.json") -> Dict[str, Any]:
    t0 = time.perf_counter()
    wal_res = _run_concurrent_wal_and_watch()
    pack_res = _run_pack_and_multi_framework()
    total_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    report = {
        "benchmark": "sleepbrain_v15_watch_pack_multiagent",
        "version": SLEEPBRAIN_VERSION,
        "measurement_honesty": (
            "100% real executed local multi-process OS runs ($0.00 actual spend). "
            "No simulated or extrapolated LLM token claims."
        ),
        "hardware": f"{os.cpu_count() or 2}-core CPU, Python {platform.python_version()}",
        "total_elapsed_ms": total_ms,
        "concurrent_wal_and_watch": wal_res,
        "skill_pack_and_frameworks": pack_res,
    }

    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("=" * 84)
    print(f"SLEEPBRAIN v{SLEEPBRAIN_VERSION} — CONCURRENT WATCH, SKILL PACK & MULTI-FRAMEWORK BENCHMARK")
    print("=" * 84)
    print(
        f"6-Proc WAL + Watch Stress | Errors: {len(wal_res['worker_errors'])} | "
        f"Wins Conserved: {wal_res['measured_concurrent_wins']}/{wal_res['expected_concurrent_wins']} "
        f"({wal_res['zero_lost_updates']}) | Watch->v2 Composite: {wal_res['watch_healed_composite_v2']} | "
        f"MCP Push: {wal_res['mcp_cross_process_list_changed']} | SIGTERM Clean: {wal_res['watch_sigterm_clean']} | "
        f"Crash Rec: {wal_res['crash_recovery_ok']}"
    )
    print(
        f"Zero-Trust Skill Pack     | Deterministic SHA-256: {pack_res['deterministic_digest_match']} | "
        f"Import Re-Verify: {pack_res['import_verify_ms']}ms | "
        f"Red-Team Attacks Blocked: {pack_res['red_team_attacks_blocked']}"
    )
    for fw, r in pack_res["framework_dispatch"].items():
        print(f"  Framework [{fw:9s}]   | pass={r['passed']} | latency={r['elapsed_ms']:6.2f}ms | llm_tokens={r['llm_tokens']}")
    print("=" * 84)
    return report


def main():
    parser = argparse.ArgumentParser(description="Run SleepBrain v1.5 Watch, Skill Pack & Multi-Framework Benchmark")
    parser.add_argument("--out", default="benchmarks/v15_watch_pack_results.json")
    args = parser.parse_args()
    run_v15_benchmark(out_path=args.out)


if __name__ == "__main__":
    main()
