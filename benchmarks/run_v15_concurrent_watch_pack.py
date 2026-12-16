"""
SleepBrain v1.5.0 Honest Benchmark: Multi-Process SQLite WAL Concurrency,
Background Dream Watch Daemon, Zero-Trust SkillPacks & Multi-Framework Dispatch.

Measures real executed numbers across OS processes and isolates local spend ($0.00):
  1. Multi-Process SQLite WAL Contention (4 parallel OS processes: 2 Wake callers,
     1 Wake trace writer, 1 background DreamWatchDaemon running simultaneously)
  2. Zero-Trust Portable SkillPack determinism, signed dependency-closure import,
     post-import execution latency, and 8/8 Red-Team attack rejection
  3. Multi-Framework Tool Runtime (OpenAI, Anthropic, LangGraph, MCP) sharing one WAL DB
     with cross-framework quarantine & background self-healing to v2

Usage:
    PYTHONPATH=. python3 benchmarks/run_v15_concurrent_watch_pack.py
"""

import copy
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sleepbrain import __version__ as SLEEPBRAIN_VERSION
from sleepbrain.pack import SkillPackError, compute_manifest_sha256, compute_skill_content_sha256
from sleepbrain.sdk import SleepBrainEngine
from sleepbrain.watch import DreamWatchDaemon, WatchConfig


CODE_PARSE_EUR = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        txt = str(r['price']).replace('EUR', '').replace('€', '').replace(',', '').strip()
        nr['price'] = round(float(txt), 2)
        out.append(nr)
    return out
"""

CODE_CLEAN_DEPT = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['dept'] = str(r['dept']).strip().lower()
        out.append(nr)
    return out
"""

CODE_CLEAN_DEPT_V2 = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['dept'] = str(r['dept']).strip(' !').lower()
        out.append(nr)
    return out
"""

CODE_ADD_VAT = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['gross'] = round(float(r['net']) * 1.2, 2)
        out.append(nr)
    return out
"""


def _bench_wake_caller(ws: str, worker_id: int, calls: int, out_q):
    sb = SleepBrainEngine(workspace_dir=ws)
    lats = []
    try:
        for i in range(calls):
            t0 = time.perf_counter()
            ok, val, msg = sb.call_skill(
                "parse_eur_price",
                [{"id": i, "price": f"€{100 + worker_id * 10 + i}.50"}],
                day=1,
            )
            dt = (time.perf_counter() - t0) * 1000.0
            lats.append(dt)
            if not ok or not isinstance(val[0]["price"], float):
                out_q.put({"error": f"caller {worker_id} step {i}: {msg}"})
                return
        out_q.put({"lats": lats, "wins": calls})
    except Exception as exc:
        out_q.put({"error": f"caller {worker_id} crashed: {type(exc).__name__}: {exc}"})
    finally:
        sb.close()


def _bench_wake_writer(ws: str, out_q):
    sb = SleepBrainEngine(workspace_dir=ws)
    try:
        sb.record_trace(
            "Add 20% VAT gross column",
            CODE_ADD_VAT,
            [{"id": 1, "net": 100.0}],
            [{"id": 1, "net": 100.0, "gross": 120.0}],
            skill_name="add_vat_gross",
        )
        steps = [
            {"skill_name": "parse_eur_price", "kwargs": {"field": "price"}},
            {"skill_name": "clean_dept", "kwargs": {"field": "dept"}},
        ]
        sb.record_chain_trace(
            "Parse price and normalize dept",
            steps,
            [{"price": "€50.00", "dept": " OPS "}],
            [{"price": 50.0, "dept": "ops"}],
            composite_name="eur_and_dept",
            day=1,
        )
        sb.record_chain_trace(
            "Parse price and normalize dept",
            steps,
            [{"price": "€75.25", "dept": " ENG "}],
            [{"price": 75.25, "dept": "eng"}],
            composite_name="eur_and_dept",
            day=1,
        )
        out_q.put({"written": True})
    except Exception as exc:
        out_q.put({"error": f"writer crashed: {type(exc).__name__}: {exc}"})
    finally:
        sb.close()


def _bench_watch_loop(ws: str, duration_s: float, out_q):
    daemon = DreamWatchDaemon(
        workspace_dir=ws,
        config=WatchConfig(poll_interval_s=0.05, idle_debounce_s=0.08, max_batch_wait_s=0.2, day=1),
    )
    cycles = 0
    try:
        deadline = time.monotonic() + duration_s
        while time.monotonic() < deadline:
            r = daemon.run_once(force=False)
            if r.ran_sleep:
                cycles += 1
            time.sleep(0.05)
        out_q.put({"sleep_cycles": cycles})
    except Exception as exc:
        out_q.put({"error": f"watch crashed: {type(exc).__name__}: {exc}"})
    finally:
        daemon.stop()


def _p95(vals):
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(0.95 * (len(s) - 1)))
    return round(s[idx], 2)


def run_benchmark() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        ws_wal = os.path.join(tmp, "ws_wal")
        ws_b = os.path.join(tmp, "ws_target")

        # ------------------------------------------------------------------
        # Part 1: Multi-Process WAL Contention + Background Dream Watch
        # ------------------------------------------------------------------
        sb = SleepBrainEngine(workspace_dir=ws_wal)
        sb.record_trace(
            "Parse euro price string to float",
            CODE_PARSE_EUR,
            [{"id": 1, "price": "€12.50"}],
            [{"id": 1, "price": 12.5}],
            skill_name="parse_eur_price",
        )
        sb.record_trace(
            "Trim and lowercase dept tag",
            CODE_CLEAN_DEPT,
            [{"id": 1, "dept": " SALES "}],
            [{"id": 1, "dept": "sales"}],
            skill_name="clean_dept",
            output_contract=[{"type": "forbid_regex", "field": "dept", "pattern": r"[!@#]"}],
        )
        sb.sleep(day=1)
        sb.close()

        ctx = multiprocessing.get_context("spawn")
        q_call1, q_call2, q_write, q_watch = ctx.Queue(), ctx.Queue(), ctx.Queue(), ctx.Queue()
        calls_per_worker = 20

        t_wal_0 = time.perf_counter()
        procs = [
            ctx.Process(target=_bench_wake_caller, args=(ws_wal, 1, calls_per_worker, q_call1)),
            ctx.Process(target=_bench_wake_caller, args=(ws_wal, 2, calls_per_worker, q_call2)),
            ctx.Process(target=_bench_wake_writer, args=(ws_wal, q_write)),
            ctx.Process(target=_bench_watch_loop, args=(ws_wal, 1.8, q_watch)),
        ]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=60.0)

        wal_wall_s = round(time.perf_counter() - t_wal_0, 2)
        c1, c2, wr, wt = q_call1.get(timeout=5), q_call2.get(timeout=5), q_write.get(timeout=5), q_watch.get(timeout=5)
        all_errors = [x["error"] for x in (c1, c2, wr, wt) if "error" in x]

        sb_verify = SleepBrainEngine(workspace_dir=ws_wal)
        sb_verify.watch_once(force=True)
        parse_rec = sb_verify.store.get("parse_eur_price")
        all_lats = list(c1.get("lats", [])) + list(c2.get("lats", []))
        part1 = {
            "os_processes": 4,
            "concurrent_wake_calls": len(all_lats),
            "persisted_wins": parse_rec.wins if parse_rec else 0,
            "zero_lost_telemetry": bool(parse_rec and parse_rec.wins == len(all_lats)),
            "sqlite_busy_or_worker_errors": len(all_errors),
            "auto_compiled_during_watch": sb_verify.store.get("add_vat_gross") is not None,
            "auto_fused_during_watch": sb_verify.store.get("eur_and_dept") is not None,
            "wake_p50_ms": round(statistics.median(all_lats), 2) if all_lats else 0.0,
            "wake_p95_ms": _p95(all_lats),
            "wall_s": wal_wall_s,
            "local_spend_usd": 0.0,
        }

        # ------------------------------------------------------------------
        # Part 2: Zero-Trust Portable SkillPack Export/Verify/Import + Attack Gate
        # ------------------------------------------------------------------
        pack_p1 = os.path.join(tmp, "bundle_1.sbpack.json")
        pack_p2 = os.path.join(tmp, "bundle_2.sbpack.json")
        hmac_key = "bench-hmac-key"
        t_exp0 = time.perf_counter()
        exp1 = sb_verify.export_pack(["eur_and_dept"], output_path=pack_p1, signing_key=hmac_key)
        exp2 = sb_verify.export_pack(["eur_and_dept"], output_path=pack_p2, signing_key=hmac_key)
        export_ms = round((time.perf_counter() - t_exp0) * 1000.0, 2)
        deterministic = (
            exp1["manifest_sha256"] == exp2["manifest_sha256"]
            and Path(pack_p1).read_bytes() == Path(pack_p2).read_bytes()
        )
        sb_verify.close()

        sb_b = SleepBrainEngine(workspace_dir=ws_b)
        sb_b.store.set_current_day(10)
        t_imp0 = time.perf_counter()
        imp_res = sb_b.import_pack(pack_p1, signing_key=hmac_key, require_signature=True)
        import_ms = round((time.perf_counter() - t_imp0) * 1000.0, 2)

        t_call0 = time.perf_counter()
        ok_b, val_b, _ = sb_b.call_skill("eur_and_dept", [{"price": "€99.95", "dept": " FIN "}], day=10)
        imported_call_ms = round((time.perf_counter() - t_call0) * 1000.0, 2)

        # Red-team attack battery on separate scratch workspace
        ws_atk = os.path.join(tmp, "ws_attack")
        sb_atk = SleepBrainEngine(workspace_dir=ws_atk)

        def _rehash(pk):
            for s in pk["skills"]:
                s["sha256"] = hashlib.sha256(s["source_code"].encode("utf-8")).hexdigest()[:16]
                s["content_sha256"] = compute_skill_content_sha256(s)
            pk["manifest_sha256"] = compute_manifest_sha256(pk["skills"], metadata=pk.get("metadata"))
            return pk

        base_atom = copy.deepcopy(exp1["pack"])
        base_atom["skills"] = [copy.deepcopy(exp1["pack"]["skills"][0])]
        base_atom.pop("signature", None)
        base_atom = _rehash(base_atom)

        attacks = []
        # 1. Wrong HMAC signature
        attacks.append(("bad_hmac", exp1["pack"], {"signing_key": "wrong", "require_signature": True}))
        # 2. Tampered manifest SHA
        tamp = copy.deepcopy(base_atom)
        tamp["skills"][0]["docstring"] = "tampered"
        attacks.append(("tampered_manifest", tamp, {}))
        # 3. AST OS import escape
        ast_esc = copy.deepcopy(base_atom)
        ast_esc["skills"][0]["source_code"] = "import os\ndef parse_eur_price(rows, field='price'):\n    return rows\n"
        attacks.append(("ast_os_escape", _rehash(ast_esc), {}))
        # 4. Empty evidence bypass
        empty_ev = copy.deepcopy(base_atom)
        empty_ev["skills"][0]["evidence"] = []
        attacks.append(("empty_evidence", _rehash(empty_ev), {"require_evidence": True}))
        # 5. ReDoS contract injection
        redos = copy.deepcopy(base_atom)
        redos["skills"][0]["output_contract"] = [{"type": "regex", "field": "price", "pattern": "(a+)+b"}]
        attacks.append(("redos_contract", _rehash(redos), {}))
        # 6. NaN JSON injection
        nan_atk = copy.deepcopy(base_atom)
        nan_atk["skills"][0]["evidence"][0]["expected_output"][0]["x"] = float("nan")
        attacks.append(("nonfinite_nan", nan_atk, {}))
        # 7. Hardcoded key schema fraud
        hard_atk = copy.deepcopy(base_atom)
        hard_atk["skills"][0]["source_code"] = (
            "def parse_eur_price(rows, field='price'):\n"
            "    return [{**r, 'price': round(float(str(r['price']).replace('EUR', '').replace('€', '').replace(',', '').strip()), 2)} for r in rows]\n"
        )
        attacks.append(("schema_hardcode", _rehash(hard_atk), {}))
        # 8. Trojan composite diverging from constituent execution
        trojan = copy.deepcopy(exp1["pack"])
        trojan.pop("signature", None)
        for s in trojan["skills"]:
            if s["name"] == "eur_and_dept":
                s["source_code"] = "def eur_and_dept(rows, s0_field='price', s1_field='dept'):\n    return [{**r, s0_field: 0.0, s1_field: 'x'} for r in rows]\n"
                s["evidence"] = [{"input_args": [[{"price": "€50", "dept": " OPS "}]], "input_kwargs": {"s0_field": "price", "s1_field": "dept"}, "expected_output": [{"price": 0.0, "dept": "x"}], "source": "wake"}]
        attacks.append(("trojan_composite", _rehash(trojan), {}))

        blocked_count = 0
        for _, atk_pk, atk_kw in attacks:
            try:
                sb_atk.import_pack(atk_pk, **atk_kw)
            except SkillPackError:
                blocked_count += 1
        sb_atk.close()

        part2 = {
            "deterministic_byte_identical": deterministic,
            "exported_skills_with_closure": exp1["skill_names"],
            "export_ms": export_ms,
            "zero_trust_verify_and_import_ms": import_ms,
            "post_import_exec_ok": bool(ok_b and val_b == [{"price": 99.95, "dept": "fin"}]),
            "post_import_exec_ms": imported_call_ms,
            "red_team_attacks_blocked": blocked_count,
            "red_team_attacks_total": len(attacks),
            "local_spend_usd": 0.0,
        }

        # ------------------------------------------------------------------
        # Part 3: Multi-Framework Dispatch + Cross-Framework Quarantine & Heal
        # ------------------------------------------------------------------
        oai_res = sb_b.dispatch_tool_call(
            {"id": "call_1", "type": "function", "function": {"name": "clean_dept", "arguments": json.dumps({"rows": [{"dept": " ENG "}]})}},
            day=10,
        )
        ant_drift = sb_b.dispatch_tool_call(
            {"type": "tool_use", "id": "tu_1", "name": "clean_dept", "input": {"rows": [{"dept": " ENG! "}]}},
            day=10,
        )
        oai_blocked = sb_b.dispatch_tool_call(
            {"id": "call_2", "type": "function", "function": {"name": "clean_dept", "arguments": {"rows": [{"dept": " OPS "}]}}},
            day=10,
        )
        sb_b.start_watch(poll_interval_s=0.05, idle_debounce_s=0.05, max_batch_wait_s=0.1)
        sb_b.attach_drift_fix("clean_dept", CODE_CLEAN_DEPT_V2, [{"dept": "eng"}])
        t_heal0 = time.perf_counter()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            cur_comp = sb_b.store.get("eur_and_dept")
            cur_dep = sb_b.store.get("clean_dept")
            if cur_dep and cur_dep.status == "active" and cur_dep.version >= 2 and cur_comp and cur_comp.status == "active" and cur_comp.version >= 2:
                break
            time.sleep(0.05)
        watch_heal_ms = round((time.perf_counter() - t_heal0) * 1000.0, 2)
        sb_b.stop_watch()

        lg_v2 = sb_b.dispatch_tool_call(
            {"id": "tc_1", "name": "eur_and_dept", "args": {"rows": [{"price": "€42.00", "dept": " SRE! "}]}},
            day=10,
        )
        mcp_v2 = sb_b.dispatch_tool_call(
            {"name": "skill:clean_dept", "arguments": {"rows": [{"dept": " SEC! "}]}},
            day=10,
        )
        sb_b.close()

        part3 = {
            "openai_pre_drift_ok": bool(oai_res["ok"]),
            "openai_pre_drift_ms": oai_res["latency_ms"],
            "anthropic_caught_drift_and_quarantined": bool(ant_drift["quarantined"]),
            "openai_blocked_by_shared_quarantine": bool(oai_blocked["quarantined"]),
            "watch_daemon_healed_and_refused_composite_ms": watch_heal_ms,
            "langgraph_post_heal_composite_ok": bool(lg_v2["ok"] and lg_v2["result"] == [{"price": 42.0, "dept": "sre"}]),
            "langgraph_post_heal_ms": lg_v2["latency_ms"],
            "mcp_post_heal_ok": bool(mcp_v2["ok"] and mcp_v2["result"] == [{"dept": "sec"}]),
            "mcp_post_heal_ms": mcp_v2["latency_ms"],
            "local_spend_usd": 0.0,
        }

        report = {
            "version": SLEEPBRAIN_VERSION,
            "benchmark": "v15_concurrent_watch_pack",
            "local_spend_usd": 0.0,
            "multiprocess_wal_concurrency": part1,
            "portable_skill_pack": part2,
            "multi_framework_runtime": part3,
        }
        out_file = REPO_ROOT / "benchmarks" / "v15_concurrent_watch_pack.json"
        out_file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report


if __name__ == "__main__":
    res = run_benchmark()
    print(json.dumps(res, indent=2))
