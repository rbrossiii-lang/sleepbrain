"""
Tests for SleepBrain v1.2.0:
  - Real OS-subprocess MCP stdio lifecycle across restarts (`MCPStdioClient`)
  - Declarative JSON contracts (`contracts.py`) & semantic `sleepbrain_report_drift`
  - Repo-AST skill self-healing over MCP
  - Adversarial Red-Team attacks against `sleepbrain mcp`, `HardenedASTGate`, and `SubprocessSandbox`
  - Static zero-oracle-leakage & zero-hardcoded-domain-tags audit on all v1.2 modules
"""

import io
import json
import os
import tempfile
import unittest

from sleepbrain.contracts import evaluate_contract, validate_contract
from sleepbrain.mcp_client import MCPError, MCPStdioClient
from sleepbrain.mcp_server import SleepBrainMCPServer
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.sdk import SleepBrainEngine


class TestSleepBrainV12MCPSelfHeal(unittest.TestCase):
    def test_cross_process_mcp_stdio_lifecycle_and_self_healing(self):
        """End-to-end 6-process OS stdio test: record -> sleep -> hit -> drift -> sleep heal v2 -> recover."""
        with tempfile.TemporaryDirectory() as tmp:
            day1_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['val'] = int(str(nr['val']).strip())\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            day1_in = [{"k": 1, "val": " 42 "}]
            day1_out = [{"k": 1, "val": 42}]
            contract = [{"type": "same_length"}, {"type": "field_type", "field": "$target", "expected": "int"}]

            # Process 1: Record trace via stdio MCP & exit
            with MCPStdioClient(workspace_dir=tmp) as c1:
                rec = c1.record_trace(
                    "Parse integer strings",
                    day1_code,
                    day1_in,
                    day1_out,
                    skill_name="parse_int_str",
                    output_contract=contract,
                )
                self.assertTrue(rec["recorded"])
                self.assertEqual(rec["pending_traces"], 1)

            # Process 2: Restarted MCP server compiles trace during Sleep & emits list_changed
            with MCPStdioClient(workspace_dir=tmp) as c2:
                dream1 = c2.dream_now(day=1)
                self.assertIn("parse_int_str", dream1["morning_diff"]["compiled"])
                self.assertTrue(
                    any(n["method"] == "notifications/tools/list_changed" for n in c2.notifications)
                )
                tools = {t["name"]: t for t in c2.list_tools()}
                self.assertIn("skill:parse_int_str", tools)
                # Top-level lifted kwarg `field` exposed cleanly in inputSchema!
                self.assertIn("field", tools["skill:parse_int_str"]["inputSchema"]["properties"])

                # Read MCP resources cleanly
                res_list = [r["uri"] for r in c2.list_resources()]
                self.assertIn("sleepbrain://compiled_skills.py", res_list)
                self.assertIn("sleepbrain://morning_diff", res_list)
                py_text = c2.read_resource("sleepbrain://compiled_skills.py")["contents"][0]["text"]
                self.assertIn("def parse_int_str", py_text)

            # Process 3: Day 2 unseen column hit (`qty`) using top-level kwarg (no nested kwargs dict)
            with MCPStdioClient(workspace_dir=tmp) as c3:
                hit_res = c3.call_tool(
                    "skill:parse_int_str",
                    {"rows": [{"k": 2, "qty": " 99 "}], "field": "qty", "day": 2},
                )
                self.assertTrue(hit_res["ok"], hit_res)
                self.assertEqual(hit_res["value"], [{"k": 2, "qty": 99}])

            # Process 4: Day 3 drift ("1,200" crashes int()) -> server quarantines -> attach fix -> exit
            drifted_in = [{"k": 3, "count": "1,200"}]
            drifted_out = [{"k": 3, "count": 1200}]
            healed_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['count'] = int(str(nr['count']).replace(',', '').strip())\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            with MCPStdioClient(workspace_dir=tmp) as c4:
                drift_res = c4.call_skill("parse_int_str", drifted_in, kwargs={"field": "count"}, day=3)
                self.assertFalse(drift_res["ok"])
                self.assertTrue(drift_res["quarantined"])
                att = c4.attach_drift_fix("parse_int_str", healed_code, drifted_out)
                self.assertTrue(att["attached"])

            # Process 5: Overnight Sleep in restarted server loads persisted drift event -> heals to v2!
            with MCPStdioClient(workspace_dir=tmp) as c5:
                dream3 = c5.dream_now(day=3)
                self.assertIn("parse_int_str", dream3["morning_diff"]["healed"])
                md = c5.morning_diff()
                self.assertEqual(md["total_tokens_saved"], 350)  # Day 2 savings preserved on v2!
                self.assertEqual(md["pending_drift_events"], 0)
                self.assertIn("parse_int_str", md["active_skills"])

            # Process 6: Day 4 v2 works on BOTH Day 1 (" 42 ") AND Day 3 ("1,200") on unseen column!
            with MCPStdioClient(workspace_dir=tmp) as c6:
                r_old = c6.call_skill("parse_int_str", day1_in, kwargs={"field": "price" if False else "val"}, day=4)
                r_new = c6.call_skill("parse_int_str", [{"k": 9, "units": "2,500"}], kwargs={"field": "units"}, day=4)
                self.assertTrue(r_old["ok"] and r_old["value"] == day1_out)
                self.assertTrue(r_new["ok"] and r_new["value"] == [{"k": 9, "units": 2500}])

    def test_declarative_contracts_and_semantic_report_drift_and_repo_heal(self):
        # 1. Verify contract engine catches bool/NaN for `number`, range violations, and forbid_regex
        ok_b, _ = evaluate_contract(
            [{"type": "field_type", "field": "$target", "expected": "number"}],
            [{"x": True}],
            call_kwargs={"field": "x"},
        )
        self.assertFalse(ok_b)
        ok_nan, _ = evaluate_contract(
            [{"type": "field_type", "field": "$target", "expected": "number"}],
            [{"x": float("nan")}],
            call_kwargs={"field": "x"},
        )
        self.assertFalse(ok_nan)
        ok_rng, _ = evaluate_contract(
            [{"type": "number_range", "field": "$target", "min": 0, "max": 100}],
            [{"score": 150}],
            call_kwargs={"field": "score"},
        )
        self.assertFalse(ok_rng)
        ok_con, _ = validate_contract([{"type": "non_existent_rule"}])
        self.assertFalse(ok_con)

        # 2. Verify semantic client-reported drift + Repo-AST skill healing via SleepBrainEngine
        with tempfile.TemporaryDirectory() as tmp:
            eng = SleepBrainEngine(workspace_dir=tmp)
            # Register a repo skill directly via SkillStore for MCP repo-heal test
            from sleepbrain.skill_store import EvidenceCase, SkillRecord
            v1_repo_code = (
                "import ast\n"
                "def fix_div_repo(files):\n"
                "    out = dict(files)\n"
                "    for p, s in list(out.items()):\n"
                "        if p.endswith('.py') and not p.startswith('tests/'):\n"
                "            out[p] = s.replace('a / b', '(a / b if b else 0.0)')\n"
                "    return out\n"
            )
            f1 = {"src/m.py": "def f(a, b):\n    return a / b\n"}
            f1_exp = {"src/m.py": "def f(a, b):\n    return a / b if b else 0.0\n"}
            eng.store.upsert(
                SkillRecord(
                    name="fix_div_repo",
                    signature="fix_div_repo(files)",
                    docstring="Guard division in repo",
                    source_code=v1_repo_code,
                    input_schema_keys=["src/m.py"],
                    evidence=[EvidenceCase(input_args=[f1], input_kwargs={}, expected_output=f1_exp)],
                    is_repo=True,
                )
            )
            # Drifted repo uses x / y -> v1 fails silently -> client reports drift with v2 AST fix (`def fix_repo(files)`)!
            f2 = {"src/z.py": "def g(x, y):\n    return x / y\n"}
            f2_exp = {"src/z.py": "def g(x, y):\n    return x / y if y else 0.0\n"}
            v2_repo_code = (
                "import ast\n"
                "def fix_repo(files):\n"
                "    class Tx(ast.NodeTransformer):\n"
                "        def visit_BinOp(self, node):\n"
                "            self.generic_visit(node)\n"
                "            if isinstance(node.op, ast.Div):\n"
                "                return ast.IfExp(test=node.right, body=node, orelse=ast.Constant(value=0.0))\n"
                "            return node\n"
                "    out = dict(files)\n"
                "    for p, s in list(out.items()):\n"
                "        if p.endswith('.py') and not p.startswith('tests/'):\n"
                "            out[p] = ast.unparse(ast.fix_missing_locations(Tx().visit(ast.parse(s)))) + '\\n'\n"
                "    return out\n"
            )
            ev_id = eng.report_drift("fix_div_repo", "Missed renamed div variables", f2, fixed_code=v2_repo_code, expected_output=f2_exp, has_expected_output=True, day=2)
            self.assertGreater(ev_id, 0)
            diff = eng.sleep(day=2)
            self.assertIn("fix_div_repo", diff.healed)
            ok2, out2, _ = eng.call_skill("fix_div_repo", f2, day=3)
            self.assertTrue(ok2)
            self.assertIn("if y else 0.0", out2["src/z.py"])
            eng.close()

    def test_redteam_mcp_and_sandbox_exploits_blocked(self):
        # 1. HardenedASTGate blocks ImportFrom dunders, import aliases, nested format_spec, def/arg shadowing
        ast_attacks = [
            "from math import __dict__ as d\ndef solve(x):\n    return d",
            "import math as __builtins__\ndef solve(x):\n    return 1",
            "from math import sin as eval\ndef solve(x):\n    return eval('1+1')",
            "def solve(x):\n    return '{0:{1.__class__}}'.format(1, x)",
            "def __builtins__(x):\n    return 1",
            "def solve(eval):\n    return eval",
            "def solve(x):\n    try:\n        return 1\n    except Exception as __builtins__:\n        return 0",
        ]
        for bad in ast_attacks:
            ok, _ = HardenedASTGate.check(bad)
            self.assertFalse(ok, f"HardenedASTGate failed to block: {bad}")
            res = SubprocessSandbox.run(bad, "solve", ([],))
            self.assertFalse(res.ok, f"SubprocessSandbox failed to block: {bad}")

        # 2. SubprocessSandbox must NOT leak parent environment variables (e.g., API keys) into child!
        os.environ["SLEEPBRAIN_REDTEAM_SECRET"] = "top_secret_token_123"
        try:
            env_probe = (
                "import os\ndef solve(x):\n    return os.environ.get('SLEEPBRAIN_REDTEAM_SECRET')"
            )
            self.assertFalse(SubprocessSandbox.run(env_probe, "solve", ([],)).ok)
        finally:
            os.environ.pop("SLEEPBRAIN_REDTEAM_SECRET", None)

        # 3. MCP server resists kwargs collision (`contract_fn` quarantine DoS), skill_name injection,
        #    top-level import-time code injection, malformed JSON, and non-dict JSON-RPC!
        with tempfile.TemporaryDirectory() as tmp:
            srv = SleepBrainMCPServer(workspace_dir=tmp)
            good_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['n'] = int(nr['n'])\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            # Register a healthy skill
            r_rec = srv.handle_request({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {
                    "name": "sleepbrain_record_trace",
                    "arguments": {
                        "task_description": "Cast n to int",
                        "wake_code": good_code,
                        "sample_input": [{"n": "5"}],
                        "golden_output": [{"n": 5}],
                        "skill_name": "cast_n_int",
                    },
                },
            })
            self.assertNotIn("error", r_rec)
            srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "sleepbrain_dream_now", "arguments": {"day": 1}}})

            # Attack A: kwargs={"contract_fn": "evil"} MUST be rejected cleanly WITHOUT quarantining healthy skill!
            atk_kw = srv.handle_request({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {
                    "name": "skill:cast_n_int",
                    "arguments": {"rows": [{"n": "7"}], "kwargs": {"contract_fn": "evil", "day": 999999}},
                },
            })
            self.assertIn("error", atk_kw)
            self.assertEqual(atk_kw["error"]["code"], -32602)
            ok_eng, _, msg_eng = srv.engine.call_skill("cast_n_int", [{"n": "7"}], skill_kwargs={"contract_fn": "evil"})
            self.assertFalse(ok_eng)
            self.assertNotIn("QUARANTINED", msg_eng)
            self.assertEqual(srv.engine.store.get("cast_n_int").status, "active")

            # Attack B: Reserved/malicious skill_name injection rejected
            for bad_name in ("eval", "solve", "__init__", "sleepbrain_dream_now", "bad name!"):
                bad_rec = srv.handle_request({
                    "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {
                        "name": "sleepbrain_record_trace",
                        "arguments": {
                            "task_description": "Test",
                            "wake_code": good_code,
                            "sample_input": [{"n": "5"}],
                            "golden_output": [{"n": 5}],
                            "skill_name": bad_name,
                        },
                    },
                })
                self.assertIn("error", bad_rec, f"Accepted unsafe skill_name: {bad_name}")

            # Attack C: Top-level statement injection outside def solve rejected
            top_inj = (
                "def solve(rows):\n    return rows\n"
                "x = 1 + 1\n"
            )
            bad_top = srv.handle_request({
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {
                    "name": "sleepbrain_record_trace",
                    "arguments": {
                        "task_description": "Top injection",
                        "wake_code": top_inj,
                        "sample_input": [{"n": 1}],
                        "golden_output": [{"n": 1}],
                    },
                },
            })
            # Recorded passes ASTGate, but sleep purity check rejects top-level statement!
            d_inj = srv.handle_request({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "sleepbrain_dream_now", "arguments": {"day": 1}}})
            inj_res = json.loads(d_inj["result"]["content"][0]["text"])
            self.assertEqual(inj_res["morning_diff"]["compiled"], [])
            self.assertTrue(inj_res["morning_diff"]["failed_traces"])

            # Attack D: Unsafe fixed_code in attach_drift_fix rejected cleanly
            srv.engine.store.set_status("cast_n_int", "quarantined")
            srv.engine.store.enqueue_drift_event("cast_n_int", 1, "test", [[{"n": "x"}]], {})
            bad_fix = srv.handle_request({
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {
                    "name": "sleepbrain_attach_drift_fix",
                    "arguments": {
                        "skill_name": "cast_n_int",
                        "fixed_code": "import os\ndef solve(rows): return os.listdir('.')",
                        "expected_output": [],
                    },
                },
            })
            self.assertIn("error", bad_fix)

            # Attack E: Malformed JSON, non-dict JSON-RPC, and non-`notifications/` notification do not crash serve_stdio
            stdio_in = io.StringIO(
                "not valid json\n"
                "[1, 2, 3]\n"
                '{"jsonrpc": "2.0", "method": "ping"}\n'
                '{"jsonrpc": "2.0", "id": 9, "method": "ping"}\n'
            )
            stdio_out = io.StringIO()
            srv.serve_stdio(stdin=stdio_in, stdout=stdio_out)
            lines = [json.loads(ln) for ln in stdio_out.getvalue().strip().splitlines()]
            self.assertEqual(lines[0]["error"]["code"], -32700)
            self.assertEqual(lines[1]["error"]["code"], -32600)
            self.assertEqual(lines[2]["id"], 9)
            self.assertEqual(lines[2]["result"], {})

    def test_v12_zero_oracle_leakage_and_zero_hardcoded_tags_static_audit(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        checked = [
            "sleepbrain/contracts.py",
            "sleepbrain/mcp_client.py",
            "sleepbrain/mcp_server.py",
            "sleepbrain/sdk.py",
            "sleepbrain/healer.py",
            "sleepbrain/skill_store.py",
            "sleepbrain/llm_synthesizer.py",
        ]
        forbidden = (
            "expected_data",
            "euro_currency",
            "us_phone",
            "redact_pii",
            "safe_growth",
            "flatten_dict",
            "repair_date",
        )
        for rel in checked:
            with open(os.path.join(root, rel), encoding="utf-8") as f:
                src = f.read()
            for tok in forbidden:
                self.assertNotIn(tok, src, f"Forbidden leakage/template token `{tok}` in {rel}")

    def test_v12_deterministic_mcp_benchmark_passes(self):
        from benchmarks.run_v12_mcp_self_heal import run_v12_mcp_harness
        from sleepbrain.telemetry import CallRecord, CompoundingMetrics

        payload = run_v12_mcp_harness(live=False, out_path="")
        sb = payload["baselines"]["sleepbrain_mcp"]
        fr = payload["baselines"]["frozen_mcp"]
        self.assertEqual(sb["epochs"]["day2"]["tasks_passed"], 4)
        self.assertEqual(sb["epochs"]["day4"]["tasks_passed"], 4)
        self.assertEqual(fr["epochs"]["day4"]["tasks_passed"], 0)
        self.assertLess(payload["meta"]["avg_mcp_skill_hit_rtt_ms"], 500.0)

        m = CompoundingMetrics()
        m.record_call(CallRecord("day1", "raw_agent", "t1", "llm_wake", 200, 100, 1000.0, False))
        m.record_task("raw_agent", "day1", {"task_id": "t1", "passed": False})
        m.record_call(CallRecord("day2", "raw_agent", "t2", "llm_wake", 300, 150, 1000.0, False))
        m.record_task("raw_agent", "day2", {"task_id": "t2", "passed": False})
        m.record_call(CallRecord("day1", "sleepbrain_mcp", "t1", "llm_wake", 200, 100, 1000.0, False))
        m.record_task("sleepbrain_mcp", "day1", {"task_id": "t1", "passed": False})
        m.record_call(CallRecord("day2", "sleepbrain_mcp", "t2", "skill_hit", 0, 0, 80.0, True, "s"))
        m.record_task("sleepbrain_mcp", "day2", {"task_id": "t2", "passed": True})
        bsum = {b: m.summarize_baseline(b, ["day1", "day2"]) for b in ("raw_agent", "sleepbrain_mcp")}
        mc = CompoundingMetrics.modeled_cloud_api_table(bsum)
        self.assertGreater(mc["models"]["gpt-4o"]["raw_agent"]["steady_state_1k_tasks_usd"], 0.0)
        self.assertEqual(mc["models"]["gpt-4o"]["sleepbrain_mcp"]["steady_state_1k_tasks_usd"], 0.0)

    def test_redteam_skeptic_regressions_v12(self):
        import sys
        from sleepbrain.demo import _bind_field_arg
        from sleepbrain.mcp_server import MAX_MCP_LINE_BYTES
        from sleepbrain.skill_store import SkillRetriever

        # #1a: repo_mode typing.get_type_hints escape & Safe AST match / format aliasing
        ok_th = SubprocessSandbox.run_repo(
            "import typing\ndef solve(files):\n    return str(typing.get_type_hints)\n",
            "solve",
            {"a.py": "x=1"},
        )
        self.assertFalse(ok_th.ok)

        for bad in (
            "def solve(x):\n    match x:\n        case object(__traceback__=t):\n            return t\n    return None\n",
            "def solve(x):\n    match x:\n        case _ as __builtins__:\n            return 1\n    return 0\n",
            "def solve(x):\n    f = '{0.__class__}'.format\n    return f(x)\n",
        ):
            g_ok, _ = HardenedASTGate.check(bad)
            self.assertFalse(g_ok, f"ASTGate missed: {bad}")
            r_bad = SubprocessSandbox.run(bad, "solve", ([],))
            self.assertFalse(r_bad.ok, f"Sandbox missed: {bad}")

        # #1c: def solve(files) non-repo trace MUST NOT self-promote to repo_mode=True
        with tempfile.TemporaryDirectory() as tmp:
            eng = SleepBrainEngine(workspace_dir=tmp)
            with self.assertRaises(ValueError):
                eng.record_trace(
                    task_description="Attempt ast import via files arg name",
                    wake_code="import ast\ndef solve(files):\n    return files\n",
                    sample_input={"a.py": "x=1"},
                    golden_output={"a.py": "x=1"},
                    skill_name="sneaky_repo",
                )
            eng.record_trace(
                task_description="Uppercase field `a.py` inside list named files",
                wake_code=(
                    "def solve(files):\n"
                    "    out = []\n"
                    "    for r in files:\n"
                    "        nr = dict(r)\n"
                    "        nr['tag'] = str(nr['a.py']).upper()\n"
                    "        out.append(nr)\n"
                    "    return out\n"
                ),
                sample_input=[{"a.py": "x"}],
                golden_output=[{"a.py": "x", "tag": "X"}],
                skill_name="safe_dict_fn",
            )
            diff = eng.sleep(day=1)
            self.assertIn("safe_dict_fn", diff.compiled)
            sk_safe = eng.store.get("safe_dict_fn")
            self.assertTrue(sk_safe.signature.startswith("safe_dict_fn(files"))
            self.assertFalse(sk_safe.is_repo)
            with self.assertRaises(ValueError):
                eng.report_drift(
                    "safe_dict_fn",
                    "Escalate to ast import",
                    [{"a.py": "x"}],
                    fixed_code="import ast\ndef solve(files):\n    return files\n",
                    expected_output=[{"a.py": "x"}],
                    has_expected_output=True,
                )
            eng.close()

        # #2: ReDoS nested quantifiers / backreferences / lookarounds rejected + input len cap
        for redos in (r"(a+)+$", r"(a|aa)+b", r"(.)\1+", r"(?=a+)a+", r"(?:a?){25}a{25}"):
            v_ok, _ = validate_contract([{"type": "regex", "field": "s", "pattern": redos}])
            self.assertFalse(v_ok, f"Failed to reject ReDoS regex: {redos}")
        v_safe, _ = validate_contract([{"type": "regex", "field": "s", "pattern": r"^-?\d+(\.\d+)?$"}])
        self.assertTrue(v_safe)
        ev_ok, ev_msg = evaluate_contract(
            [{"type": "regex", "field": "s", "pattern": r"^\d+$"}],
            [{"s": "1" * 20000}],
        )
        self.assertFalse(ev_ok)
        self.assertIn("max regex input length", ev_msg)

        # #3 & #7 & #8 & #9: MCP oversized line DoS, rows=null, top_k <= 0, wrong kwarg type, lifetime tokens_saved
        with tempfile.TemporaryDirectory() as tmp:
            srv = SleepBrainMCPServer(workspace_dir=tmp)
            srv.engine.record_trace(
                task_description="Pick column `price` from rows",
                wake_code=(
                    "def solve(rows):\n"
                    "    out = []\n"
                    "    for r in rows:\n"
                    "        nr = dict(r)\n"
                    "        nr['price'] = float(nr['price'])\n"
                    "        out.append(nr)\n"
                    "    return out\n"
                ),
                sample_input=[{"price": "10"}],
                golden_output=[{"price": 10.0}],
                skill_name="pick_col",
            )
            srv.engine.sleep(day=1)

            # top_k <= 0 returns [] in retriever and -32602 on MCP
            self.assertEqual(SkillRetriever.retrieve(srv.engine.store, "price", top_k=0), [])
            self.assertEqual(SkillRetriever.retrieve(srv.engine.store, "price", top_k=-2), [])
            for bad_k in (-1, 0, True):
                rk = srv.handle_request({
                    "jsonrpc": "2.0", "id": 10, "method": "tools/call",
                    "params": {"name": "sleepbrain_retrieve_skills", "arguments": {"task_description": "price", "top_k": bad_k}},
                })
                self.assertEqual(rk["error"]["code"], -32602)

            # rows=null and bad lifted kwarg type return -32602 and DO NOT quarantine skill!
            for bad_args in ({"rows": None}, {"rows": 123}, {"rows": [{"price": "10"}], "field": 999}):
                rb = srv.handle_request({
                    "jsonrpc": "2.0", "id": 11, "method": "tools/call",
                    "params": {"name": "skill:pick_col", "arguments": bad_args},
                })
                self.assertEqual(rb["error"]["code"], -32602)
            self.assertEqual(srv.engine.store.get("pick_col").status, "active")

            # Valid call saves 350 tokens -> then quarantine later -> morning_diff preserves 350 tokens!
            srv.handle_request({
                "jsonrpc": "2.0", "id": 12, "method": "tools/call",
                "params": {"name": "skill:pick_col", "arguments": {"rows": [{"price": "5"}]}},
            })
            srv.engine.store.set_status("pick_col", "quarantined")
            md = json.loads(srv.handle_request({
                "jsonrpc": "2.0", "id": 13, "method": "tools/call",
                "params": {"name": "sleepbrain_morning_diff", "arguments": {}},
            })["result"]["content"][0]["text"])
            self.assertGreaterEqual(md["total_tokens_saved"], 350)

            # Oversized (>10MB) line returns -32600 then subsequent ping still works cleanly!
            huge_line = '{"jsonrpc":"2.0","id":1,"method":"ping","params":{"pad":"' + ("a" * (MAX_MCP_LINE_BYTES + 2048)) + '"}}\n'
            srv2 = SleepBrainMCPServer(workspace_dir=tmp)
            out_buf = io.StringIO()
            srv2.serve_stdio(
                stdin=io.StringIO(huge_line + '{"jsonrpc": "2.0", "id": 77, "method": "ping"}\n'),
                stdout=out_buf,
            )
            res_lines = [json.loads(ln) for ln in out_buf.getvalue().strip().splitlines()]
            self.assertEqual(res_lines[0]["error"]["code"], -32600)
            self.assertEqual(res_lines[1]["id"], 77)
            self.assertEqual(res_lines[1]["result"], {})

        # #4: MCPStdioClient stderr >64KB non-deadlock + schema-cached repo `{}` routing + strict timeout
        mock_srv = (
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    req = json.loads(line)\n"
            "    m, rid = req.get('method'), req.get('id')\n"
            "    if rid is None:\n"
            "        continue\n"
            "    if m == 'initialize':\n"
            "        sys.stderr.write('X' * 75000 + '\\n'); sys.stderr.flush()\n"
            "        res = {'protocolVersion': '2024-11-05', 'capabilities': {}}\n"
            "    elif m == 'ping':\n"
            "        res = {}\n"
            "    elif m == 'tools/list':\n"
            "        res = {'tools': [{'name': 'skill:repo_ok', 'inputSchema': {'type': 'object', 'properties': {'files': {'type': 'object'}}, 'required': ['files']}}]}\n"
            "    elif m == 'tools/call':\n"
            "        args = req['params']['arguments']\n"
            "        ok = 'files' in args and isinstance(args['files'], dict)\n"
            "        res = {'content': [{'type': 'text', 'text': json.dumps({'ok': ok, 'got_files': args.get('files')})}], 'isError': not ok}\n"
            "    else:\n"
            "        res = {}\n"
            "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': rid, 'result': res}) + '\\n'); sys.stdout.flush()\n"
        )
        with MCPStdioClient(server_cmd=[sys.executable, "-c", mock_srv], timeout_s=2.0) as mc_cli:
            out_empty_repo = mc_cli.call_skill("repo_ok", {})
            self.assertTrue(out_empty_repo["ok"])
            self.assertEqual(out_empty_repo["got_files"], {})

        # #5: Multi-gen v1 -> v2 -> v3 cross-schema self-healing with 0 regressions across all 3 gens!
        with tempfile.TemporaryDirectory() as tmp:
            eng3 = SleepBrainEngine(workspace_dir=tmp)
            v1_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        s = re.sub(r'[^0-9.,]', '', str(nr['price']))\n"
                "        nr['price'] = round(float(s.replace('.', '').replace(',', '.')), 2)\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            eng3.record_trace(
                "Parse European `price` currency string",
                v1_code,
                [{"price": "1.200,50"}],
                [{"price": 1200.5}],
                skill_name="euro_parser",
                output_contract=[{"type": "same_length"}, {"type": "field_type", "field": "$target", "expected": "number"}],
            )
            eng3.sleep(day=1)

            # Day 3 drift to `total_eur` + accounting parens -> v2
            d3_in = [{"total_eur": "(500,00)"}]
            ok3, _, _ = eng3.call_skill("euro_parser", d3_in, day=3)
            self.assertFalse(ok3)
            v2_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        raw = str(nr['total_eur']).strip()\n"
                "        neg = raw.startswith('(') and raw.endswith(')')\n"
                "        s = re.sub(r'[^0-9.,]', '', raw)\n"
                "        v = round(float(s.replace('.', '').replace(',', '.')), 2)\n"
                "        nr['total_eur'] = -v if neg else v\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            eng3.attach_drift_fix("euro_parser", v2_code, [{"total_eur": -500.0}])
            diff2 = eng3.sleep(day=3)
            self.assertIn("euro_parser", diff2.healed)

            # Day 5 drift AGAIN to `amount_due` + sign + `EUR` -> v3!
            d5_in = [{"amount_due": "-EUR 250.25"}]
            ok5, _, _ = eng3.call_skill("euro_parser", d5_in, day=5)
            self.assertFalse(ok5)
            v3_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        raw = str(nr['amount_due']).strip()\n"
                "        neg = raw.startswith('-') or (raw.startswith('(') and raw.endswith(')'))\n"
                "        s = re.sub(r'[^0-9.,]', '', raw)\n"
                "        if '.' in s and ',' in s:\n"
                "            s = s.replace('.', '').replace(',', '.')\n"
                "        elif ',' in s:\n"
                "            s = s.replace(',', '.')\n"
                "        v = round(float(s), 2)\n"
                "        nr['amount_due'] = -v if neg else v\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            # Use report_drift here too to verify non-duplicating pending event!
            eng3.report_drift("euro_parser", "US decimal minus prefix drift", d5_in, fixed_code=v3_code, expected_output=[{"amount_due": -250.25}], has_expected_output=True, day=5)
            self.assertEqual(len(eng3.store.list_drift_events(status="pending")), 1)
            diff3 = eng3.sleep(day=5)
            self.assertIn("euro_parser", diff3.healed)
            self.assertEqual(len(eng3.store.list_drift_events(status="pending")), 0)
            sk3 = eng3.store.get("euro_parser")
            self.assertEqual(sk3.version, 3)

            ok_g1, v_g1, _ = eng3.call_skill("euro_parser", [{"price": "1.200,50"}], field="price", day=6)
            ok_g2, v_g2, _ = eng3.call_skill("euro_parser", [{"total_eur": "(500,00)"}], field="total_eur", day=6)
            ok_g3, v_g3, _ = eng3.call_skill("euro_parser", [{"amount_due": "-EUR 250.25"}], field="amount_due", day=6)
            self.assertTrue(ok_g1 and ok_g2 and ok_g3)
            self.assertEqual(v_g1[0]["price"], 1200.5)
            self.assertEqual(v_g2[0]["total_eur"], -500.0)
            self.assertEqual(v_g3[0]["amount_due"], -250.25)

            # #6: report_drift after spurious win reverts win & tokens_saved cleanly (uses == +1, not +2!)
            before = eng3.store.get("euro_parser")
            ok_hit, _, _ = eng3.call_skill("euro_parser", [{"amount_due": "10,00"}], day=7)
            self.assertTrue(ok_hit)
            after_hit = eng3.store.get("euro_parser")
            self.assertEqual(after_hit.uses, before.uses + 1)
            self.assertEqual(after_hit.wins, before.wins + 1)
            self.assertGreater(after_hit.tokens_saved, before.tokens_saved)
            eng3.report_drift("euro_parser", "Downstream semantic check", [{"amount_due": "10,00"}], day=7)
            after_rep = eng3.store.get("euro_parser")
            self.assertEqual(after_rep.uses, before.uses + 1)
            self.assertEqual(after_rep.wins, before.wins)
            self.assertEqual(after_rep.failures, before.failures + 1)
            self.assertEqual(after_rep.tokens_saved, before.tokens_saved)
            eng3.close()

        # #10: regex word-boundary helper matches quoted/backtick keys and ignores partial words
        src_2arg = "def parse(rows, col='val'):\n    return rows\n"
        self.assertEqual(_bind_field_arg(src_2arg, "parse", "Normalize `val` values", ["val"]), {"col": "val"})
        self.assertEqual(_bind_field_arg(src_2arg, "parse", "Evaluate everything", ["val"]), {})


if __name__ == "__main__":
    unittest.main()
