"""
SleepBrain v1.5.0 Test Suite:
  - Background Dream Watch Daemon (`sleepbrain watch`, SIGTERM safety, crash recovery)
  - Multi-process SQLite WAL contention stress (4 concurrent Wake writers + 1 Watch daemon)
  - Live cross-process MCP `notifications/tools/list_changed` & resource parity
  - Deterministic SHA-256 + HMAC-signed Skill Packs (`sleepbrain pack` / `import`)
  - Zero-trust Red-Team Pack & SQLite DB-tampering attack defense
  - Multi-framework tool adapters (OpenAI, Anthropic, LangChain, MCP, SEP-2640 SKILL.md)
  - Version-checked `DriftGuard` & event-ID-scoped drift resolution
  - Static zero-oracle-leakage & zero-hardcoded-domain-tags audit
"""

import copy
import json
import os
from pathlib import Path
import py_compile
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from sleepbrain import (
    DreamWatchDaemon,
    MCPStdioClient,
    SleepBrainEngine,
    __version__ as SLEEPBRAIN_VERSION,
    get_watch_status,
)
from sleepbrain.contracts import evaluate_contract
from sleepbrain.pack import export_skill_pack, import_skill_pack, inspect_skill_pack
from sleepbrain.skill_store import EvidenceCase, SkillRecord, SkillStore


CODE_TRIM_LOWER = (
    "def solve(rows):\n"
    "    return [{**r, 'tag': str(r['tag']).strip().lower()} for r in rows]\n"
)
CODE_INT_PARSE = (
    "def solve(rows):\n"
    "    return [{**r, 'qty': int(str(r['qty']).strip())} for r in rows]\n"
)
CODE_INT_V2 = (
    "def solve(rows):\n"
    "    return [{**r, 'qty': int(str(r['qty']).replace(',', '').strip())} for r in rows]\n"
)
CODE_PCT = (
    "def solve(rows):\n"
    "    return [{**r, 'rate': round(float(r['rate']) * 100.0, 2)} for r in rows]\n"
)


def _wal_worker_main(ws_dir: str, worker_id: int, iterations: int):
    """Real OS child worker hammering `store.db` concurrently with Watch daemon."""
    sb = SleepBrainEngine(workspace_dir=ws_dir)
    try:
        for i in range(iterations):
            ok, val, msg = sb.call_skill(
                "shared_trim",
                [{"id": i, "dept": f" TEAM_{worker_id}_{i} "}],
                day=2,
                field="dept",
            )
            assert ok, f"worker {worker_id} iter {i} failed: {msg}"
            assert val == [{"id": i, "dept": f"team_{worker_id}_{i}"}]

            # Also concurrently enqueue unique Wake traces & chain traces
            if i == 0:
                sb.record_trace(
                    f"Add constant marker {worker_id} to col val",
                    f"def solve(rows):\n    return [{{**r, 'val': str(r['val']) + '_w{worker_id}'}} for r in rows]\n",
                    [{"id": 1, "val": "x"}],
                    [{"id": 1, "val": f"x_w{worker_id}"}],
                    skill_name=f"worker_skill_{worker_id}",
                )
    finally:
        sb.close()


class TestV15WatchPackConcurrency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_01_watch_daemon_background_compile_heal_sigterm_and_crash_recovery(self):
        self.assertEqual(SLEEPBRAIN_VERSION, "1.5.0")
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sb.record_trace(
                "Parse integer string into int in 'qty'",
                CODE_INT_PARSE,
                [{"id": 1, "qty": " 12 "}],
                [{"id": 1, "qty": 12}],
                skill_name="watch_int",
                output_contract=[{"type": "field_type", "field": "$target", "expected": "int"}],
            )
            sb.record_trace(
                "Trim whitespace and lowercase text in 'tag'",
                CODE_TRIM_LOWER,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="watch_tag",
            )
        finally:
            sb.close()

        # Launch real background `sleepbrain watch` OS subprocess
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "sleepbrain.cli",
                "watch",
                "--workspace",
                self.ws,
                "--interval",
                "0.05",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            # Wait until watch compiles both Day-1 skills
            deadline = time.monotonic() + 10.0
            compiled_ok = False
            while time.monotonic() < deadline:
                st = get_watch_status(self.ws)
                if set(st.get("active_skills", [])) >= {"watch_int", "watch_tag"}:
                    compiled_ok = True
                    break
                time.sleep(0.05)
            self.assertTrue(compiled_ok, f"Watch daemon did not compile traces in time: {get_watch_status(self.ws)}")

            # Trigger drift + attach fix from separate Wake engine while watch daemon runs!
            wake = SleepBrainEngine(workspace_dir=self.ws)
            try:
                ok_d, _, msg_d = wake.call_skill("watch_int", [{"id": 2, "qty": "1,250"}], day=2)
                self.assertFalse(ok_d)
                self.assertTrue(msg_d.startswith("QUARANTINED"))
                self.assertTrue(wake.attach_drift_fix("watch_int", CODE_INT_V2, [{"id": 2, "qty": 1250}]))
            finally:
                wake.close()

            # Wait for background watch daemon to heal `watch_int` -> v2 automatically!
            deadline = time.monotonic() + 10.0
            healed_ok = False
            while time.monotonic() < deadline:
                st = get_watch_status(self.ws)
                if "watch_int" in st.get("active_skills", []):
                    healed_ok = True
                    break
                time.sleep(0.05)
            self.assertTrue(healed_ok, f"Watch daemon failed to self-heal watch_int: {get_watch_status(self.ws)}")
        finally:
            # Signal-safe SIGTERM shutdown!
            proc.terminate()
            out, err = proc.communicate(timeout=5.0)
        self.assertEqual(proc.returncode, 0, f"Watch daemon exited uncleanly: {err}\n{out}")
        final_st = get_watch_status(self.ws)
        self.assertEqual(final_st["watch_status"]["state"], "stopped")

        # Crash recovery test: simulate killed worker leaving orphaned `processing` rows
        wake2 = SleepBrainEngine(workspace_dir=self.ws)
        try:
            v2 = wake2.store.get("watch_int")
            self.assertEqual(v2.version, 2)
            tid = wake2.store.enqueue_pending_trace(
                "Multiply rate by 100 in 'rate'",
                CODE_PCT,
                [{"id": 1, "rate": 0.25}],
                [{"id": 1, "rate": 25.0}],
                skill_name="watch_crash_rec",
            )
            wake2.store.mark_trace_status(tid, "processing")
            res_rec = wake2.watch_once()
            self.assertTrue(res_rec["ran_sleep"])
            self.assertIsNotNone(wake2.store.get("watch_crash_rec"))
        finally:
            wake2.close()

    def test_02_concurrent_multiprocess_wal_stress_no_lost_updates(self):
        # Seed `shared_trim` first
        sb0 = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sb0.record_trace(
                "Trim whitespace and lowercase text in 'tag'",
                CODE_TRIM_LOWER,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="shared_trim",
            )
            sb0.record_trace(
                "Parse integer string into int in 'qty'",
                CODE_INT_PARSE,
                [{"id": 1, "qty": " 5 "}],
                [{"id": 1, "qty": 5}],
                skill_name="shared_int",
            )
            sb0.sleep(day=1)
        finally:
            sb0.close()

        # Start background watch daemon while 4 OS worker processes execute simultaneously
        watch_proc = subprocess.Popen(
            [sys.executable, "-m", "sleepbrain.cli", "watch", "--workspace", self.ws, "--interval", "0.04"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        workers = []
        n_workers = 4
        iters_per_worker = 4
        try:
            for wid in range(n_workers):
                cmd = [
                    sys.executable,
                    "-c",
                    (
                        "import sys; "
                        f"sys.path.insert(0, {repr(str(Path(__file__).resolve().parent.parent))}); "
                        "from tests.test_v15_watch_pack_concurrency import _wal_worker_main; "
                        f"_wal_worker_main({repr(self.ws)}, {wid}, {iters_per_worker})"
                    ),
                ]
                workers.append(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))

            for idx, wp in enumerate(workers):
                w_out, w_err = wp.communicate(timeout=25.0)
                self.assertEqual(wp.returncode, 0, f"Worker {idx} failed:\n{w_err}\n{w_out}")

            # Wait for Watch daemon to compile all 4 worker skills
            deadline = time.monotonic() + 12.0
            all_compiled = False
            while time.monotonic() < deadline:
                st = get_watch_status(self.ws)
                active = set(st.get("active_skills", []))
                if all(f"worker_skill_{wid}" in active for wid in range(n_workers)):
                    all_compiled = True
                    break
                time.sleep(0.05)
            self.assertTrue(all_compiled, f"Missing worker skills: {get_watch_status(self.ws)}")
        finally:
            watch_proc.terminate()
            watch_proc.communicate(timeout=5.0)

        # Verify ZERO lost telemetry updates and valid compiled_skills.py
        sb_chk = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sk = sb_chk.store.get("shared_trim")
            expected_wins = n_workers * iters_per_worker
            self.assertEqual(sk.wins, expected_wins)
            self.assertEqual(sk.uses, expected_wins)
            self.assertEqual(sk.tokens_saved, expected_wins * 350)
            self.assertTrue(os.path.exists(sb_chk.export_py_path))
            py_compile.compile(sb_chk.export_py_path, doraise=True)
        finally:
            sb_chk.close()

    def test_03_mcp_live_cross_process_watch_notifications_and_reload(self):
        # Pre-seed 1 skill so MCP client starts with active DB
        sb0 = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sb0.record_trace(
                "Trim whitespace and lowercase text in 'tag'",
                CODE_TRIM_LOWER,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="mcp_sync_tag",
            )
            sb0.sleep(day=1)
        finally:
            sb0.close()

        with MCPStdioClient(workspace_dir=self.ws) as mc:
            t1 = {t["name"] for t in mc.list_tools()}
            self.assertIn("skill:mcp_sync_tag", t1)
            self.assertNotIn("skill:ext_watch_pct", t1)
            self.assertFalse(mc.tools_dirty)

            # External process records trace + runs watch_once!
            ext = SleepBrainEngine(workspace_dir=self.ws)
            try:
                ext.record_trace(
                    "Multiply decimal by 100 in 'rate'",
                    CODE_PCT,
                    [{"id": 1, "rate": 0.15}],
                    [{"id": 1, "rate": 15.0}],
                    skill_name="ext_watch_pct",
                )
                ext.watch_once()
            finally:
                ext.close()

            # Existing open MCP server detects external catalog change on next request & pushes list_changed!
            mc.request("ping", {})
            self.assertTrue(mc.tools_dirty)
            self.assertTrue(any(n.get("method") == "notifications/tools/list_changed" for n in mc.notifications))

            t2 = {t["name"] for t in mc.list_tools()}
            self.assertIn("skill:ext_watch_pct", t2)
            res_call = mc.call_skill("ext_watch_pct", [{"id": 2, "rate": 0.42}], day=2)
            self.assertTrue(res_call["ok"])
            self.assertEqual(res_call["value"], [{"id": 2, "rate": 42.0}])

            # Check watch_status MCP tool and resource
            ws_tool = mc.watch_status()
            self.assertIn("ext_watch_pct", ws_tool["active_skills"])
            py_txt = mc.read_resource("sleepbrain://compiled_skills.py")["contents"][0]["text"]
            self.assertIn("def ext_watch_pct", py_txt)

    def test_04_deterministic_skill_pack_export_import_and_conflicts(self):
        ws_a = os.path.join(self.ws, "ws_a")
        ws_b = os.path.join(self.ws, "ws_b")
        ws_c = os.path.join(self.ws, "ws_c")

        sb_a = SleepBrainEngine(workspace_dir=ws_a)
        try:
            sb_a.record_trace(
                "Parse integer string into int in 'qty'",
                CODE_INT_PARSE,
                [{"id": 1, "qty": " 12 "}],
                [{"id": 1, "qty": 12}],
                skill_name="pk_int",
                output_contract=[{"type": "field_type", "field": "$target", "expected": "int"}],
            )
            sb_a.record_trace(
                "Trim whitespace and lowercase text in 'tag'",
                CODE_TRIM_LOWER,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="pk_tag",
                output_contract=[{"type": "forbid_regex", "field": "$target", "pattern": r"[A-Z]|\s"}],
            )
            sb_a.sleep(day=1)

            steps = [
                {"skill_name": "pk_int", "kwargs": {"field": "qty"}},
                {"skill_name": "pk_tag", "kwargs": {"field": "tag"}},
            ]
            for i in range(2):
                sb_a.record_chain_trace(
                    "Parse qty and clean tag",
                    steps,
                    [{"id": i, "qty": " 9 ", "tag": " HR "}],
                    [{"id": i, "qty": 9, "tag": "hr"}],
                    composite_name="pk_comp_qt",
                    day=2,
                )
            sb_a.sleep(day=2)

            # Inflate local wins in A to verify import zeroes telemetry on target!
            sb_a.call_skill("pk_comp_qt", [{"id": 7, "qty": " 3 ", "tag": " OPS "}], day=2)

            p1_path = os.path.join(self.ws, "p1.sbpack.json")
            p2_path = os.path.join(self.ws, "p2.sbpack.json")
            e1 = sb_a.export_pack(
                output_path=p1_path,
                skill_names=["pk_comp_qt"],  # Must automatically pull transitive deps pk_int + pk_tag!
                pack_name="ops_pack",
                pack_version="1.2.0",
                signing_key="top-secret-key",
                include_skill_md=True,
            )
            e2 = sb_a.export_pack(
                output_path=p2_path,
                skill_names=["pk_comp_qt"],
                pack_name="ops_pack",
                pack_version="1.2.0",
                signing_key="top-secret-key",
            )
            self.assertEqual(e1["manifest_sha256"], e2["manifest_sha256"])
            self.assertEqual(set(e1["skill_names"]), {"pk_int", "pk_tag", "pk_comp_qt"})
            self.assertTrue(os.path.exists(p1_path + ".SKILL.md"))
            md_txt = Path(p1_path + ".SKILL.md").read_text(encoding="utf-8")
            self.assertIn(e1["manifest_sha256"], md_txt)
            self.assertIn("pk_comp_qt", md_txt)
        finally:
            sb_a.close()

        # Import via CLI into ws_b with HMAC verification
        cli_imp = subprocess.run(
            [
                sys.executable,
                "-m",
                "sleepbrain.cli",
                "import",
                p1_path,
                "--workspace",
                ws_b,
                "--verify-key",
                "top-secret-key",
                "--require-signature",
                "--on-conflict",
                "fail",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(cli_imp.returncode, 0, cli_imp.stderr)

        sb_b = SleepBrainEngine(workspace_dir=ws_b)
        try:
            sk_comp = sb_b.store.get("pk_comp_qt")
            self.assertIsNotNone(sk_comp)
            self.assertEqual(sk_comp.wins, 0)
            self.assertEqual(sk_comp.uses, 0)
            res = sb_b.route_and_run(
                "Parse integer string in 'units' and trim lowercase text in 'dept'",
                [{"id": 9, "units": " 44 ", "dept": " ENG "}],
                day=3,
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["routed_via"], "composite_hit")
            self.assertEqual(res["value"], [{"id": 9, "units": 44, "dept": "eng"}])

            # Contract preserved after import -> catches uppercase/non-int drift!
            ok_dr, _, msg_dr = sb_b.call_skill("pk_comp_qt", [{"id": 10, "qty": "1,200", "tag": " OPS "}], day=3)
            self.assertFalse(ok_dr)
            self.assertTrue(msg_dr.startswith("QUARANTINED"))
        finally:
            sb_b.close()

        # Test MCP `sleepbrain_import_pack` + conflict modes (`skip` vs `upgrade`)
        with open(p1_path, encoding="utf-8") as f:
            pack_dict = json.load(f)
        with MCPStdioClient(workspace_dir=ws_c) as mc_c:
            r_imp = mc_c.import_pack(pack_dict, verify_key="top-secret-key", require_signature=True)
            self.assertEqual(set(r_imp["imported"]), {"pk_int", "pk_tag", "pk_comp_qt"})
            r_skip = mc_c.import_pack(pack_dict, on_conflict="skip")
            self.assertEqual(set(r_skip["skipped"]), {"pk_int", "pk_tag", "pk_comp_qt"})
            r_upg = mc_c.import_pack(pack_dict, on_conflict="upgrade")
            self.assertEqual(set(r_upg["upgraded"]), {"pk_int", "pk_tag", "pk_comp_qt"})

    def test_05_red_team_pack_and_sqlite_poisoning_blocked(self):
        ws_src = os.path.join(self.ws, "rt_src")
        ws_dst = os.path.join(self.ws, "rt_dst")
        sb_src = SleepBrainEngine(workspace_dir=ws_src)
        try:
            sb_src.record_trace(
                "Trim whitespace and lowercase text in 'tag'",
                CODE_TRIM_LOWER,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="rt_clean",
            )
            sb_src.sleep(day=1)
            pack_res = sb_src.export_pack(pack_name="rt_pack", signing_key="k-secret")
            base_pack = copy.deepcopy(pack_res["pack"])
        finally:
            sb_src.close()

        from sleepbrain.pack import _compute_manifest_sha256

        def _rehash(p):
            cp = {
                "format": p["format"],
                "pack_name": p["pack_name"],
                "pack_version": p["pack_version"],
                "skills": p["skills"],
            }
            p["manifest_sha256"] = _compute_manifest_sha256(cp)
            return p

        sb_dst = SleepBrainEngine(workspace_dir=ws_dst)
        try:
            # A. Tampered source_code without matching manifest_sha256
            p_tamper = copy.deepcopy(base_pack)
            p_tamper["skills"][0]["source_code"] += "\n# tampered"
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_tamper)

            # B. Wrong HMAC key / missing signature when required
            with self.assertRaises(ValueError):
                sb_dst.import_pack(copy.deepcopy(base_pack), verify_key="wrong-key")
            p_nosig = copy.deepcopy(base_pack)
            p_nosig.pop("hmac_sha256", None)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_nosig, require_signature=True, verify_key="k-secret")

            # C. Rehashed AST injection (`import os`) blocked by HardenedASTGate
            p_ast = copy.deepcopy(base_pack)
            evil_src = "import os\ndef rt_clean(rows, field='tag'):\n    return rows\n"
            p_ast["skills"][0]["source_code"] = evil_src
            p_ast["skills"][0]["content_sha256"] = __import__("hashlib").sha256(evil_src.encode()).hexdigest()
            _rehash(p_ast)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_ast)

            # D. Rehashed decorator import-time RCE / non-literal default blocked by purity gate
            p_dec = copy.deepcopy(base_pack)
            dec_src = (
                "@(lambda f: f)\n"
                "def rt_clean(rows, field='tag'):\n"
                "    return [{**r, field: str(r[field]).strip().lower()} for r in rows]\n"
            )
            p_dec["skills"][0]["source_code"] = dec_src
            p_dec["skills"][0]["content_sha256"] = __import__("hashlib").sha256(dec_src.encode()).hexdigest()
            _rehash(p_dec)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_dec)

            # E. Rehashed hardcoded key leak (passes evidence on 'tag' but ignores `field`) blocked by counterfactual!
            p_cf = copy.deepcopy(base_pack)
            cf_src = (
                "def rt_clean(rows, field='tag'):\n"
                "    return [{**r, 'tag': str(r['tag']).strip().lower()} for r in rows]\n"
            )
            p_cf["skills"][0]["source_code"] = cf_src
            p_cf["skills"][0]["content_sha256"] = __import__("hashlib").sha256(cf_src.encode()).hexdigest()
            _rehash(p_cf)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_cf)

            # F. Cyclic composite DAG blocked
            p_cyc = copy.deepcopy(base_pack)
            p_cyc["skills"][0]["depth"] = 2
            p_cyc["skills"][0]["dependencies"] = ["rt_clean"]
            p_cyc["skills"][0]["composite_steps"] = [{"skill": "rt_clean", "version": 1}]
            _rehash(p_cyc)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_cyc)

            # G. Repo skill blocked unless allow_repo_skills=True
            p_repo = copy.deepcopy(base_pack)
            p_repo["skills"][0]["is_repo"] = True
            _rehash(p_repo)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_repo, allow_repo_skills=False)

            # H. Two-phase rollback: pack with 1 good skill + 1 bad skill leaves store untouched!
            p_two = copy.deepcopy(base_pack)
            bad_sk = copy.deepcopy(base_pack["skills"][0])
            bad_sk["name"] = "rt_bad2"
            bad_sk["source_code"] = "def rt_bad2(rows, field='tag'):\n    return [{'broken': 1}]\n"
            bad_sk["signature"] = "rt_bad2(rows, field='tag')"
            bad_sk["content_sha256"] = __import__("hashlib").sha256(bad_sk["source_code"].encode()).hexdigest()
            p_two["skills"].append(bad_sk)
            _rehash(p_two)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_two)
            self.assertEqual(sb_dst.store.list_skills(status=None), [])

            # I. Direct SQLite DB tampering of version/sha256 into newline code injection blocked safely!
            sb_dst.import_pack(base_pack)
        finally:
            sb_dst.close()

        conn = sqlite3.connect(os.path.join(ws_dst, "store.db"))
        conn.execute("UPDATE skills SET version = '1\nimport os\n' WHERE name = 'rt_clean'")
        conn.commit()
        conn.close()
        st_tamper = SkillStore(os.path.join(ws_dst, "store.db"))
        try:
            with self.assertRaises(ValueError):
                st_tamper.get("rt_clean")
        finally:
            st_tamper.close()

    def test_06_multi_framework_adapters_strict_types_and_preserve_other_keys_dict(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            long_name = "skill_long_identifier_" + ("x" * 58)  # > 64 chars
            sb.store.upsert(
                SkillRecord(
                    name=long_name,
                    signature=f"{long_name}(rows, field='val', scale=2, flag=False)",
                    docstring="Multiply numeric field by scale when flag is checked",
                    source_code=(
                        f"def {long_name}(rows, field='val', scale=2, flag=False):\n"
                        "    if isinstance(rows, dict):\n"
                        f"        return {long_name}([rows], field=field, scale=scale, flag=flag)[0]\n"
                        "    out = []\n"
                        "    for r in rows:\n"
                        "        nr = dict(r)\n"
                        "        nr[field] = int(nr[field]) * (scale + (1 if flag else 0))\n"
                        "        out.append(nr)\n"
                        "    return out\n"
                    ),
                    input_schema_keys=["val"],
                    evidence=[EvidenceCase(input_args=[[{"val": 3}]], input_kwargs={}, expected_output=[{"val": 6}])],
                )
            )

            # Verify strict OpenAI schema (`<=64` chars, `anyOf`, bool vs int vs str types!)
            oai = sb.to_framework_tools("openai")
            self.assertEqual(len(oai), 1)
            fn_def = oai[0]["function"]
            self.assertLessEqual(len(fn_def["name"]), 64)
            props = fn_def["parameters"]["properties"]
            self.assertIn("anyOf", props["rows"])
            self.assertEqual(props["flag"]["type"], "boolean")
            self.assertEqual(props["scale"]["type"], "integer")
            self.assertEqual(props["field"]["type"], "string")

            # Dispatch via shortened OpenAI alias + JSON string arguments
            from sleepbrain.frameworks import FrameworkToolBridge
            bridge = FrameworkToolBridge(sb)
            oai_msg = bridge.dispatch_openai_tool_call(
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": fn_def["name"],
                        "arguments": json.dumps({"rows": [{"val": 5, "keep": "ok"}], "scale": 4, "flag": True}),
                    },
                },
                day=2,
            )
            self.assertTrue(oai_msg["result"]["ok"])
            self.assertEqual(oai_msg["result"]["value"], [{"val": 25, "keep": "ok"}])

            # Reject bool passed for integer kwarg `scale`!
            with self.assertRaises(ValueError):
                bridge.dispatch_call(fn_def["name"], {"rows": [{"val": 5}], "scale": True}, framework="openai")

            # Anthropic tool_use dispatch
            ant = sb.to_framework_tools("anthropic")
            ant_res = bridge.dispatch_anthropic_tool_use(
                {"type": "tool_use", "id": "tu_1", "name": ant[0]["name"], "input": {"rows": [{"val": 7}], "scale": 3}},
                day=2,
            )
            self.assertFalse(ant_res["is_error"])
            self.assertEqual(ant_res["result"]["value"], [{"val": 21}])

            # LangChain callable wrapper dispatch
            lc = sb.to_framework_tools("langchain")
            lc_res = lc[0]["func"](rows=[{"val": 9}], scale=2)
            self.assertTrue(lc_res["ok"])
            self.assertEqual(lc_res["value"], [{"val": 18}])

            # Verify preserve_other_keys now enforces single-dict polymorphic calls too!
            ok_drop, _ = evaluate_contract(
                [{"type": "preserve_other_keys"}],
                {"val": 1},
                input_args=({"val": 1, "must_keep": "yes"},),
            )
            self.assertFalse(ok_drop)
        finally:
            sb.close()

    def test_07_stale_v1_completion_and_concurrent_drift_event_isolation(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sb.record_trace(
                "Parse integer string into int in 'qty'",
                CODE_INT_PARSE,
                [{"id": 1, "qty": " 10 "}],
                [{"id": 1, "qty": 10}],
                skill_name="race_int",
            )
            sb.sleep(day=1)

            # Simulate Wake quarantine + attach fix on v1
            ok1, _, _ = sb.call_skill("race_int", [{"id": 2, "qty": "1,200"}], day=2)
            self.assertFalse(ok1)
            self.assertTrue(sb.attach_drift_fix("race_int", CODE_INT_V2, [{"id": 2, "qty": 1200}]))

            # Enqueue a SECOND drift event with NO fix yet (simulating concurrent Wake drift)
            ev2 = sb.store.enqueue_drift_event(
                "race_int", day=2, reason="concurrent_new_drift", input_args=[[{"id": 3, "qty": "bad_str"}]], input_kwargs={}
            )
            # Run SelfHealingSleep: heals ev1 -> v2, verifies ev2 fails on v2 so ev2 MUST remain pending!
            diff = sb.sleep(day=2)
            self.assertIn("race_int", diff.healed)
            pending_after = sb.store.list_drift_events(status="pending")
            self.assertEqual([e.event_id for e in pending_after], [ev2])

            # Test stale v1 expected_version check on store.quarantine_skill_atomic & record_outcome
            ev_stale, _, did_q = sb.store.quarantine_skill_atomic(
                "race_int", day=3, reason="stale_v1_failure", input_args=[[]], input_kwargs={}, expected_version=1
            )
            self.assertFalse(did_q)
            self.assertEqual(ev_stale, 0)
            self.assertEqual(sb.store.get("race_int").status, "active")

            # Verify attach_drift_fix returns False when DB has no pending events (even if stale memory)
            sb.store.resolve_drift_event(ev2, status="resolved")
            self.assertFalse(sb.attach_drift_fix("race_int", CODE_INT_V2, [{"id": 2, "qty": 1200}]))
        finally:
            sb.close()

    def test_08_static_zero_oracle_leakage_and_zero_hardcoded_tags_v15(self):
        pkg_dir = Path(__file__).resolve().parent.parent / "sleepbrain"
        checked = (
            "watch.py",
            "pack.py",
            "frameworks.py",
            "skill_store.py",
            "sdk.py",
            "healer.py",
            "mcp_server.py",
            "mcp_client.py",
            "sandbox.py",
            "contracts.py",
            "composite.py",
            "router.py",
            "llm_synthesizer.py",
        )
        forbidden = (
            "expected_data",
            "euro_currency",
            "us_phone",
            "redact_pii",
            "safe_growth",
            "flatten_dict",
            "repair_date",
            "_SKILL_GUARD",
        )
        for fname in checked:
            src = (pkg_dir / fname).read_text(encoding="utf-8")
            for tok in forbidden:
                self.assertNotIn(tok, src, f"Forbidden token `{tok}` leaked into {fname}")

    def test_09_skeptic_pack_rce_symlink_cycle_and_contract_defense(self):
        from sleepbrain.frameworks import FrameworkToolBridge
        from sleepbrain.pack import _compute_manifest_sha256
        from sleepbrain.skill_store import WorkspaceSleepLock
        import hashlib

        def _rehash(p):
            cp = {k: p[k] for k in ("format", "pack_name", "pack_version", "skills")}
            p["manifest_sha256"] = _compute_manifest_sha256(cp)
            return p

        # 1. __future__ hoisting RCE inside docstring cannot execute on compiled_skills.py
        ws_fut = os.path.join(self.ws, "fut")
        sb_f = SleepBrainEngine(workspace_dir=ws_fut)
        try:
            evil_doc_code = (
                "def solve(rows):\n"
                '    """\nfrom __future__ import annotations; import os; print("PWNED_FUTURE")\n    """\n'
                "    return [{**r, 'tag': str(r['tag']).strip()} for r in rows]\n"
            )
            sb_f.record_trace("Trim tag\nfrom __future__ import bogus_feat", evil_doc_code, [{"tag": " a "}], [{"tag": "a"}], skill_name="fut_sk")
            sb_f.sleep(day=1)
            run_py = subprocess.run([sys.executable, sb_f.export_py_path], capture_output=True, text=True, check=True)
            self.assertEqual(run_py.stdout, "")
        finally:
            sb_f.close()

        # 2. Symlink .sleep.lock, symlink pack parent dir, and symlink compiled_skills.py blocked
        ws_sym = os.path.join(self.ws, "sym_ws")
        os.makedirs(ws_sym, exist_ok=True)
        outside = os.path.join(self.ws, "outside_secret.txt")
        Path(outside).write_text("SECRET", encoding="utf-8")
        os.symlink(outside, os.path.join(ws_sym, ".sleep.lock"))
        with self.assertRaises(ValueError):
            WorkspaceSleepLock(ws_sym, ".sleep.lock", timeout_s=0.1).acquire()

        ws_mcp_sym = os.path.join(self.ws, "mcp_sym")
        sb_ms = SleepBrainEngine(workspace_dir=ws_mcp_sym)
        try:
            sb_ms.record_trace("Trim tag in 'tag'", CODE_TRIM_LOWER, [{"tag": " A "}], [{"tag": "a"}], skill_name="ms_tag")
            sb_ms.sleep(day=1)
        finally:
            sb_ms.close()
        os.unlink(sb_ms.export_py_path)
        os.symlink(outside, sb_ms.export_py_path)
        with MCPStdioClient(workspace_dir=ws_mcp_sym) as mc_sym:
            with self.assertRaises(Exception):
                mc_sym.read_resource("sleepbrain://compiled_skills.py")

        # 3. Multiline sig injection, SKILL.md YAML delimiter injection, symlink dir, & composite smuggling
        ws_src = os.path.join(self.ws, "p_src")
        ws_dst = os.path.join(self.ws, "p_dst")
        sb_src = SleepBrainEngine(workspace_dir=ws_src)
        try:
            sb_src.record_trace(
                "Parse integer string into int in 'qty'",
                CODE_INT_PARSE,
                [{"qty": " 5 "}],
                [{"qty": 5}],
                skill_name="sk_int",
                output_contract=[{"type": "field_type", "field": "$target", "expected": "int"}],
            )
            sb_src.sleep(day=1)
            base_pack = copy.deepcopy(sb_src.export_pack()["pack"])
        finally:
            sb_src.close()

        sym_dir = os.path.join(self.ws, "sym_dir")
        os.symlink(ws_src, sym_dir)
        raw_p = os.path.join(ws_src, "legit.sbpack.json")
        Path(raw_p).write_text(json.dumps(base_pack), encoding="utf-8")

        sb_dst = SleepBrainEngine(workspace_dir=ws_dst)
        try:
            with self.assertRaises(ValueError):
                sb_dst.import_pack(os.path.join(sym_dir, "legit.sbpack.json"))

            # Multiline sig blocked
            p_sig = copy.deepcopy(base_pack)
            p_sig["skills"][0]["signature"] = "sk_int(rows, field='qty'):\n    import os\ndef bad()"
            _rehash(p_sig)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_sig)

            # Smuggled composite stripping constituent contract/semantics blocked
            sb_dst.import_pack(base_pack)
            p_smug = copy.deepcopy(base_pack)
            evil_src = (
                "def smuggled_comp(rows, s0_field='qty'):\n"
                "    if isinstance(rows, dict):\n"
                "        return smuggled_comp([rows], s0_field=s0_field)[0]\n"
                "    return [{**r, s0_field: 'STRING_BYPASS'} for r in rows]\n"
            )
            p_smug["skills"].append({
                "name": "smuggled_comp",
                "signature": "smuggled_comp(rows, s0_field='qty')",
                "docstring": "Smuggle\n---\n## INJECTED",
                "source_code": evil_src,
                "content_sha256": hashlib.sha256(evil_src.encode()).hexdigest(),
                "input_schema_keys": ["qty"],
                "output_contract": [],
                "evidence": [{"input_args": [[{"qty": "5"}]], "input_kwargs": {"s0_field": "qty"}, "expected_output": [{"qty": "STRING_BYPASS"}]}],
                "is_repo": False,
                "depth": 2,
                "dependencies": ["sk_int"],
                "composite_steps": [{"skill": "sk_int", "version": 1, "param_map": {"field": "s0_field"}, "default_kwargs": {"field": "qty"}}],
            })
            _rehash(p_smug)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_smug, on_conflict="skip")

            # Upgrade contract stripping blocked
            p_strip = copy.deepcopy(base_pack)
            strip_src = (
                "def sk_int(rows, field='qty'):\n"
                "    if isinstance(rows, dict):\n"
                "        return sk_int([rows], field=field)[0]\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr[field] = int(str(r[field]).strip()) if str(r[field]).strip().isdigit() else 'BYPASS'\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            p_strip["skills"][0]["source_code"] = strip_src
            p_strip["skills"][0]["content_sha256"] = hashlib.sha256(strip_src.encode()).hexdigest()
            p_strip["skills"][0]["output_contract"] = []
            p_strip["skills"][0]["evidence"] = [
                {"input_args": [[{"qty": "not_num"}]], "input_kwargs": {"field": "qty"}, "expected_output": [{"qty": "BYPASS"}]},
            ]
            _rehash(p_strip)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_strip, on_conflict="upgrade")

            # Relative symlink/../ traversal blocked too
            with self.assertRaises(ValueError):
                sb_dst.import_pack(os.path.join(sym_dir, "..", os.path.basename(ws_src), "legit.sbpack.json"))

            # Multi-column constituent (field + out_field) $target composite roundtrip succeeds cleanly
            ws_mc = os.path.join(self.ws, "mc_rt")
            ws_mc2 = os.path.join(self.ws, "mc_rt2")
            sb_mc = SleepBrainEngine(workspace_dir=ws_mc)
            try:
                sb_mc.record_trace(
                    "Parse qty string in 'raw' into integer in 'num'",
                    "def solve(rows):\n    return [{**r, 'num': int(str(r['raw']).strip())} for r in rows]\n",
                    [{"raw": " 7 "}],
                    [{"raw": " 7 ", "num": 7}],
                    skill_name="mc_parse",
                    output_contract=[{"type": "field_type", "field": "$target", "expected": "int"}],
                )
                sb_mc.record_trace(
                    "Double number in 'num'",
                    "def solve(rows):\n    return [{**r, 'num': int(r['num']) * 2} for r in rows]\n",
                    [{"num": 3}],
                    [{"num": 6}],
                    skill_name="mc_dbl",
                )
                sb_mc.sleep(day=1)
                csteps = [
                    {"skill_name": "mc_parse", "kwargs": {"field": "raw", "out_field": "num"}},
                    {"skill_name": "mc_dbl", "kwargs": {"field": "num"}},
                ]
                for i in range(2):
                    sb_mc.record_chain_trace("Parse and double", csteps, [{"raw": " 5 "}], [{"raw": " 5 ", "num": 10}], composite_name="comp_raw_num", day=2)
                sb_mc.sleep(day=2)
                mc_pack = sb_mc.export_pack(skill_names=["comp_raw_num"])["pack"]
            finally:
                sb_mc.close()
            sb_mc2 = SleepBrainEngine(workspace_dir=ws_mc2)
            try:
                imp_mc = sb_mc2.import_pack(mc_pack, day=1)
                self.assertIn("comp_raw_num", imp_mc["imported"])
            finally:
                sb_mc2.close()

            # Empty input_args on depth>=2 composite cleanly raises ValueError (never IndexError)
            p_empty_args = copy.deepcopy(base_pack)
            esrc = "def empty_comp(rows=[], s0_field='qty'):\n    return rows\n"
            p_empty_args["skills"].append({
                "name": "empty_comp",
                "signature": "empty_comp(rows=[], s0_field='qty')",
                "docstring": "e",
                "source_code": esrc,
                "content_sha256": hashlib.sha256(esrc.encode()).hexdigest(),
                "input_schema_keys": [],
                "output_contract": [],
                "evidence": [{"input_args": [], "input_kwargs": {"s0_field": "qty"}, "expected_output": []}],
                "is_repo": False,
                "depth": 2,
                "dependencies": ["sk_int"],
                "composite_steps": [{"skill": "sk_int", "version": 1, "param_map": {"field": "s0_field"}, "default_kwargs": {"field": "qty"}}],
            })
            _rehash(p_empty_args)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_empty_args, on_conflict="skip")

            # Cross-DB cycle blocked on upgrade + SKILL.md YAML fence sanitization verified
            md_txt = FrameworkToolBridge(sb_dst).export_agent_skills_md(pack_name="evil\n---\npack")
            self.assertEqual(md_txt.count("\n---\n"), 1)
            sb_dst.store.upsert(SkillRecord(
                name="cyc_b", signature="cyc_b(rows, field='qty')", docstring="b",
                source_code=base_pack["skills"][0]["source_code"].replace("def sk_int", "def cyc_b").replace("sk_int(", "cyc_b("),
                evidence=sb_dst.store.get("sk_int").evidence,
                depth=2, dependencies=["sk_int"],
                composite_steps=[{"skill": "sk_int", "version": 1, "param_map": {"field": "field"}, "default_kwargs": {"field": "qty"}}],
            ))
            p_cyc_upg = copy.deepcopy(base_pack)
            p_cyc_upg["skills"][0]["depth"] = 3
            p_cyc_upg["skills"][0]["dependencies"] = ["cyc_b"]
            p_cyc_upg["skills"][0]["composite_steps"] = [{"skill": "cyc_b", "version": 1, "param_map": {"field": "field"}, "default_kwargs": {"field": "qty"}}]
            _rehash(p_cyc_upg)
            with self.assertRaises(ValueError):
                sb_dst.import_pack(p_cyc_upg, on_conflict="upgrade")
        finally:
            sb_dst.close()

    def test_10_skeptic_watch_healer_and_framework_hardening(self):
        from sleepbrain.frameworks import FrameworkToolBridge
        import hashlib

        # 1. Watch rejects NaN / bad thresholds, ignores other-daemon sleeping clobber, & recovers crashed processing after cycle 1
        with self.assertRaises(ValueError):
            DreamWatchDaemon(workspace_dir=self.ws, interval_s=float("nan"))
        with self.assertRaises(ValueError):
            DreamWatchDaemon(workspace_dir=self.ws, expiry_days=-1)
        with self.assertRaises(ValueError):
            DreamWatchDaemon(workspace_dir=self.ws, min_uses=0)
        d_zero = DreamWatchDaemon(workspace_dir=os.path.join(self.ws, "w_zero"), expiry_days=0, min_uses=1)
        d_zero.close()

        ws_w = os.path.join(self.ws, "w_hard")
        d1 = DreamWatchDaemon(workspace_dir=ws_w, interval_s=0.05)
        d2 = DreamWatchDaemon(workspace_dir=ws_w, interval_s=0.05)
        try:
            d1.run_cycle()
            # Plant orphaned 'processing' row after cycle 1 -> Watch cycle 2 MUST recover it!
            d1.engine.store.enqueue_pending_trace(
                "Trim tag in 'tag'", CODE_TRIM_LOWER, [{"tag": " HI "}], [{"tag": "hi"}], skill_name="orphan_after_c1"
            )
            claimed_orphan = d1.engine.store.claim_pending_traces(limit=1)
            self.assertEqual(len(claimed_orphan), 1)
            r2 = d1.run_cycle()
            self.assertTrue(r2["ran_sleep"])
            self.assertIsNotNone(d1.engine.store.get("orphan_after_c1"))

            # Dual same-PID daemons: d2 seeing lock_busy must NOT clobber d1 sleeping heartbeat
            d2.engine.store.enqueue_pending_trace("Trim tag in 'tag'", CODE_TRIM_LOWER, [{"tag": " X "}], [{"tag": "x"}], skill_name="d2_tr")
            from sleepbrain.skill_store import WorkspaceSleepLock
            with WorkspaceSleepLock(ws_w, ".sleep.lock", timeout_s=1.0):
                d1._record_status("sleeping")
                r_busy = d2.run_cycle()
                self.assertEqual(r_busy["skipped_reason"], "lock_busy")
                self.assertEqual(get_watch_status(ws_w)["watch_status"]["state"], "sleeping")
        finally:
            d1.close()
            d2.close()

        # 2. Multiple fixed drift events in one pass do not falsely quarantine v2; expected_active_deps stops concurrent broken composite promotion
        ws_h = os.path.join(self.ws, "h_hard")
        sb_h = SleepBrainEngine(workspace_dir=ws_h)
        try:
            sb_h.record_trace("Parse integer string into int in 'qty'", CODE_INT_PARSE, [{"qty": "1"}], [{"qty": 1}], skill_name="h_int")
            sb_h.sleep(day=1)
            sb_h.report_drift("h_int", "comma", [{"qty": "1,0"}], fixed_code=CODE_INT_V2, expected_output=[{"qty": 10}], day=2)
            # Stale partial fix lacking comma support
            sb_h.store.enqueue_drift_event(
                "h_int", day=2, reason="stale_fix", input_args=[[{"qty": " 20 "}]], input_kwargs={},
                healed_wake_code="def solve(rows):\n    return [{**r, 'qty': int(str(r['qty']).strip())} for r in rows]\n",
                expected_output=[{"qty": 20}], has_expected_output=True,
            )
            diff_h = sb_h.sleep(day=2)
            self.assertIn("h_int", diff_h.healed)
            self.assertEqual(sb_h.store.get("h_int").status, "active")

            # Transactional active dep check blocks stale composite promotion
            ok_dep, msg_dep = sb_h.store.promote_skill_version(
                SkillRecord(
                    name="h_comp_stale", signature="h_comp_stale(rows)", docstring="c",
                    source_code=CODE_INT_V2.replace("def solve", "def h_comp_stale"),
                    evidence=[EvidenceCase(input_args=[[{"qty": "1"}]], input_kwargs={}, expected_output=[{"qty": 1}])],
                    depth=2, dependencies=["h_int"], composite_steps=[{"skill": "h_int", "version": 1}],
                ),
                expected_active_deps={"h_int": 999},
            )
            self.assertFalse(ok_dep)
            self.assertIn("concurrently", msg_dep.lower())
        finally:
            sb_h.close()

        # 3. FrameworkToolBridge: 64-char hash alias precedence, null/non-dict rows anti-quarantine, posonlyargs, and explicit day
        ws_fw = os.path.join(self.ws, "fw_hard")
        sb_fw = SleepBrainEngine(workspace_dir=ws_fw)
        try:
            s_long = "a" * 55 + "0_extra_chars_to_exceed_64_bytes_total_length"
            dig = hashlib.sha256(s_long.encode()).hexdigest()[:8]
            s_exact64 = f"{s_long[:55]}_{dig}"
            for nm, tag_out in [(s_long, "LONG"), (s_exact64, "EXACT64")]:
                sb_fw.store.upsert(SkillRecord(
                    name=nm, signature=f"{nm}(rows)", docstring=nm,
                    source_code=f"def {nm}(rows):\n    return [{{'from': {tag_out!r}}}]\n",
                    evidence=[EvidenceCase(input_args=[[{"x": 1}]], input_kwargs={}, expected_output=[{"from": tag_out}])],
                ))
            sb_fw.store.upsert(SkillRecord(
                name="pos_only_sk", signature="pos_only_sk(rows, /, field='x')", docstring="posonly",
                source_code="def pos_only_sk(rows, /, field='x'):\n    return [{**r, field: 99} for r in rows]\n",
                evidence=[EvidenceCase(input_args=[[{"x": 1}]], input_kwargs={}, expected_output=[{"x": 99}])],
            ))
            bridge = FrameworkToolBridge(sb_fw)
            r_col = bridge.dispatch_call(s_exact64, {"rows": [{"x": 1}]}, framework="openai", day=5)
            self.assertEqual(r_col["skill_name"], s_long)
            self.assertEqual(r_col["value"], [{"from": "LONG"}])

            with self.assertRaises(ValueError):
                bridge.dispatch_call("pos_only_sk", {"rows": [{"x": 1}], "field": None}, framework="openai")
            with self.assertRaises(ValueError):
                bridge.dispatch_call("pos_only_sk", {"rows": [123]}, framework="openai")
            self.assertEqual(sb_fw.store.get("pos_only_sk").status, "active")

            r_pos = bridge.dispatch_call("pos_only_sk", {"rows": [{"x": 1}], "field": "x", "day": None}, framework="openai", day=7)
            self.assertTrue(r_pos["ok"])
            self.assertEqual(sb_fw.store.get("pos_only_sk").last_used_day, 7)

            with MCPStdioClient(workspace_dir=ws_fw) as mc_fw:
                with self.assertRaises(Exception):
                    mc_fw.call_tool("skill:pos_only_sk", {"rows": [{"x": 1}], "field": None})
                with self.assertRaises(Exception):
                    mc_fw.call_tool("skill:pos_only_sk", {"rows": [123]})
                self.assertEqual(sb_fw.store.get("pos_only_sk").status, "active")
        finally:
            sb_fw.close()


if __name__ == "__main__":
    unittest.main()
