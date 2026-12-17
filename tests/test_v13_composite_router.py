"""
SleepBrain v1.3.0 Test Suite: Multi-Step Composite Skill Chaining,
Dependency-Cascade Self-Healing, Autonomous Cost-Router, Cross-Process
Stdio MCP Pipeline Execution, Zero-Oracle-Leakage Audit, and Red-Team Checks.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from sleepbrain import __version__ as SLEEPBRAIN_VERSION
from sleepbrain.composite import CompositeSkillSynthesizer
from sleepbrain.mcp_client import MCPError, MCPStdioClient
from sleepbrain.router import SkillCostRouter
from sleepbrain.sdk import SleepBrainEngine


CODE_INT = (
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['qty'] = int(str(nr['qty']).strip())\n"
    "        out.append(nr)\n"
    "    return out\n"
)

CODE_INT_V2 = (
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['qty'] = int(str(nr['qty']).replace(',', '').strip())\n"
    "        out.append(nr)\n"
    "    return out\n"
)

CODE_TAG = (
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['tag'] = str(nr['tag']).strip().lower()\n"
    "        out.append(nr)\n"
    "    return out\n"
)

CODE_FLAG_POSITIVE = (
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['qty'] = abs(int(nr['qty']))\n"
    "        out.append(nr)\n"
    "    return out\n"
)

CODE_ROUND_PCT = (
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['rate'] = round(float(nr['rate']) * 100.0, 2)\n"
    "        out.append(nr)\n"
    "    return out\n"
)

CODE_PROD_SCALE = (
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['scaled'] = int(nr['qty']) * 10\n"
    "        out.append(nr)\n"
    "    return out\n"
)

CODE_CONS_ADD = (
    "def solve(rows):\n"
    "    out = []\n"
    "    for r in rows:\n"
    "        nr = dict(r)\n"
    "        nr['total'] = int(nr['scaled']) + 5\n"
    "        out.append(nr)\n"
    "    return out\n"
)


class TestV13CompositeRouter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_atomics(self, sb: SleepBrainEngine, day: int = 1):
        sb.record_trace(
            "Parse integer quantity count string into int",
            CODE_INT,
            [{"id": 1, "qty": " 42 ", "note": "a"}],
            [{"id": 1, "qty": 42, "note": "a"}],
            skill_name="parse_int_qty",
        )
        sb.record_trace(
            "Trim and lowercase category tag text",
            CODE_TAG,
            [{"id": 1, "tag": " OPS ", "note": "a"}],
            [{"id": 1, "tag": "ops", "note": "a"}],
            skill_name="clean_tag",
        )
        sb.sleep(day=day)

    def test_01_version_and_chain_fusion_polymorphism(self):
        self.assertRegex(SLEEPBRAIN_VERSION, r"^1\.(?:3|4|5)\.\d+$")
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)

            sample = [{"id": 1, "units": " 15 ", "dept": " SALES "}]
            steps = [
                {"skill_name": "parse_int_qty", "kwargs": {"field": "units"}},
                {"skill_name": "clean_tag", "kwargs": {"field": "dept"}},
            ]
            golden = [{"id": 1, "units": 15, "dept": "sales"}]

            # Single occurrence does NOT fuse yet with min_chain_occurrences=2
            sb.record_chain_trace("Parse units and clean dept", steps, sample, golden, composite_name="comp_units_dept", day=1)
            diff1 = sb.sleep(day=1, min_chain_occurrences=2)
            self.assertEqual(diff1.fused, [])
            self.assertEqual(len(sb.store.list_chain_traces(status="pending")), 1)

            # Second occurrence fuses cleanly on Sleep day=2
            sb.record_chain_trace(
                "Parse units and clean dept",
                steps,
                [{"id": 2, "units": " 8 ", "dept": " HR "}],
                [{"id": 2, "units": 8, "dept": "hr"}],
                composite_name="comp_units_dept",
                day=2,
            )
            diff2 = sb.sleep(day=2, min_chain_occurrences=2)
            self.assertIn("comp_units_dept", diff2.fused)

            comp = sb.store.get("comp_units_dept")
            self.assertIsNotNone(comp)
            self.assertEqual(comp.depth, 2)
            self.assertEqual(comp.dependencies, ["parse_int_qty", "clean_tag"])
            self.assertEqual(len(comp.composite_steps), 2)

            # List execution + single-dict polymorphism + field rebinding kwargs
            ok_list, val_list, _ = sb.call_skill(
                "comp_units_dept",
                [{"id": 9, "units": " 77 ", "dept": " ENG "}],
                day=2,
            )
            self.assertTrue(ok_list)
            self.assertEqual(val_list, [{"id": 9, "units": 77, "dept": "eng"}])

            ok_dict, val_dict, _ = sb.call_skill(
                "comp_units_dept",
                {"id": 10, "count": " 91 ", "team": " QA "},
                day=2,
                s0_field="count",
                s1_field="team",
            )
            self.assertTrue(ok_dict)
            self.assertEqual(val_dict, {"id": 10, "count": 91, "team": "qa"})
        finally:
            sb.close()

    def test_02_repeated_same_skill_producer_consumer_and_depth3_nesting(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)
            sb.record_trace(
                "Multiply qty by ten into scaled field",
                CODE_PROD_SCALE,
                [{"id": 1, "qty": 3}],
                [{"id": 1, "qty": 3, "scaled": 30}],
                skill_name="scale_ten",
            )
            sb.record_trace(
                "Add five to scaled into total field",
                CODE_CONS_ADD,
                [{"id": 1, "scaled": 30}],
                [{"id": 1, "scaled": 30, "total": 35}],
                skill_name="add_five",
            )
            sb.sleep(day=1)

            # A. Same skill chained twice `[clean_tag, clean_tag]` on two distinct columns
            same_steps = [
                {"skill_name": "clean_tag", "kwargs": {"field": "dept"}},
                {"skill_name": "clean_tag", "kwargs": {"field": "role"}},
            ]
            s_in = [{"id": 1, "dept": " ENG ", "role": " LEAD "}]
            s_out = [{"id": 1, "dept": "eng", "role": "lead"}]
            sb.record_chain_trace("Normalize dept and role", same_steps, s_in, s_out, composite_name="comp_two_tags", day=2)
            sb.record_chain_trace("Normalize dept and role", same_steps, s_in, s_out, composite_name="comp_two_tags", day=2)

            # B. Producer -> consumer `out_field` chaining
            pc_steps = [
                {"skill_name": "scale_ten", "kwargs": {"field": "qty", "out_field": "mid"}},
                {"skill_name": "add_five", "kwargs": {"field": "mid", "out_field": "final"}},
            ]
            pc_in = [{"id": 1, "qty": 4}]
            pc_out = [{"id": 1, "qty": 4, "mid": 40, "final": 45}]
            sb.record_chain_trace("Scale qty then add five", pc_steps, pc_in, pc_out, composite_name="comp_scale_add", day=2)
            sb.record_chain_trace("Scale qty then add five", pc_steps, pc_in, pc_out, composite_name="comp_scale_add", day=2)
            d2 = sb.sleep(day=2)
            self.assertIn("comp_two_tags", d2.fused)
            self.assertIn("comp_scale_add", d2.fused)

            ok_pc, val_pc, _ = sb.call_skill("comp_scale_add", [{"id": 5, "qty": 6}], day=2)
            self.assertTrue(ok_pc)
            self.assertEqual(val_pc, [{"id": 5, "qty": 6, "mid": 60, "final": 65}])

            # C. Depth-3 nested composite: `comp_scale_add` (Depth 2) -> `clean_tag` (Depth 1)
            d3_steps = [
                {"skill_name": "comp_scale_add", "kwargs": {}},
                {"skill_name": "clean_tag", "kwargs": {"field": "team"}},
            ]
            d3_in = [{"id": 1, "qty": 2, "team": " DATA "}]
            d3_out = [{"id": 1, "qty": 2, "mid": 20, "final": 25, "team": "data"}]
            sb.record_chain_trace("Scale, add, and clean team", d3_steps, d3_in, d3_out, composite_name="comp_depth3_pipe", day=3)
            sb.record_chain_trace("Scale, add, and clean team", d3_steps, d3_in, d3_out, composite_name="comp_depth3_pipe", day=3)
            d3 = sb.sleep(day=3)
            self.assertIn("comp_depth3_pipe", d3.fused)
            c3 = sb.store.get("comp_depth3_pipe")
            self.assertIsNotNone(c3)
            self.assertEqual(c3.depth, 3)

            ok3, v3, _ = sb.call_skill("comp_depth3_pipe", [{"id": 7, "qty": 5, "team": " OPS "}], day=3)
            self.assertTrue(ok3)
            self.assertEqual(v3, [{"id": 7, "qty": 5, "mid": 50, "final": 55, "team": "ops"}])
        finally:
            sb.close()

    def test_03_dependency_cascade_quarantine_refusion_and_fail_closed(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)
            steps = [
                {"skill_name": "parse_int_qty", "kwargs": {"field": "qty"}},
                {"skill_name": "clean_tag", "kwargs": {"field": "tag"}},
            ]
            s_in = [{"id": 1, "qty": " 10 ", "tag": " OPS "}]
            s_out = [{"id": 1, "qty": 10, "tag": "ops"}]
            sb.record_chain_trace("Parse qty and clean tag", steps, s_in, s_out, composite_name="comp_qty_tag", day=1)
            sb.record_chain_trace("Parse qty and clean tag", steps, s_in, s_out, composite_name="comp_qty_tag", day=1)
            sb.sleep(day=1)

            # Dependency `parse_int_qty` fails on comma-formatted numbers -> MUST cascade-quarantine `comp_qty_tag`
            ok_fail, _, msg_fail = sb.call_skill(
                "parse_int_qty",
                [{"id": 2, "qty": "1,250", "tag": " OPS "}],
                day=2,
            )
            self.assertFalse(ok_fail)
            self.assertTrue(msg_fail.startswith("QUARANTINED"))
            self.assertEqual(sb.store.get("parse_int_qty").status, "quarantined")
            self.assertEqual(sb.store.get("comp_qty_tag").status, "quarantined")

            # Sleep WITHOUT attaching fix for `parse_int_qty` MUST keep `comp_qty_tag` quarantined!
            diff_nofix = sb.sleep(day=2)
            self.assertNotIn("comp_qty_tag", diff_nofix.healed)
            self.assertEqual(sb.store.get("comp_qty_tag").status, "quarantined")

            # Attach v2 fix for `parse_int_qty` -> Sleep heals `parse_int_qty` to v2 AND auto re-fuses `comp_qty_tag` to v2!
            sb.attach_drift_fix(
                "parse_int_qty",
                CODE_INT_V2,
                [{"id": 2, "qty": 1250, "tag": " OPS "}],
            )
            diff_heal = sb.sleep(day=3)
            self.assertIn("parse_int_qty", diff_heal.healed)
            self.assertIn("comp_qty_tag", diff_heal.healed)

            sk_dep = sb.store.get("parse_int_qty")
            sk_comp = sb.store.get("comp_qty_tag")
            self.assertEqual(sk_dep.status, "active")
            self.assertEqual(sk_dep.version, 2)
            self.assertEqual(sk_comp.status, "active")
            self.assertEqual(sk_comp.version, 2)

            ok_v2, val_v2, _ = sb.call_skill(
                "comp_qty_tag",
                [{"id": 3, "qty": "2,400", "tag": " FIN "}],
                day=4,
            )
            self.assertTrue(ok_v2)
            self.assertEqual(val_v2, [{"id": 3, "qty": 2400, "tag": "fin"}])
        finally:
            sb.close()

    def test_04_cascade_probe_keeps_composite_quarantined_if_probe_fails(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)
            steps = [
                {"skill_name": "parse_int_qty", "kwargs": {"field": "qty"}},
                {"skill_name": "clean_tag", "kwargs": {"field": "tag"}},
            ]
            sb.record_chain_trace(
                "Parse qty and clean tag",
                steps,
                [{"id": 1, "qty": " 5 ", "tag": " OPS "}],
                [{"id": 1, "qty": 5, "tag": "ops"}],
                composite_name="comp_probe_guard",
                day=1,
            )
            sb.record_chain_trace(
                "Parse qty and clean tag",
                steps,
                [{"id": 1, "qty": " 5 ", "tag": " OPS "}],
                [{"id": 1, "qty": 5, "tag": "ops"}],
                composite_name="comp_probe_guard",
                day=1,
            )
            sb.sleep(day=1)

            # Direct runtime failure on composite itself with input `"bad_num"` that v2 comma-fix STILL won't parse
            ok_c, _, _ = sb.call_skill("comp_probe_guard", [{"id": 2, "qty": "not_a_number", "tag": " OPS "}], day=2)
            self.assertFalse(ok_c)
            self.assertEqual(sb.store.get("comp_probe_guard").status, "quarantined")

            # Also drift & heal `parse_int_qty` with comma-only fix (`CODE_INT_V2` still fails `"not_a_number"`)
            sb.report_drift(
                "parse_int_qty",
                "comma_drift",
                [{"id": 3, "qty": "1,100"}],
                fixed_code=CODE_INT_V2,
                expected_output=[{"id": 3, "qty": 1100}],
                day=2,
            )
            d = sb.sleep(day=3)
            self.assertIn("parse_int_qty", d.healed)
            self.assertNotIn("comp_probe_guard", d.healed)
            self.assertEqual(sb.store.get("comp_probe_guard").status, "quarantined")
        finally:
            sb.close()

    def test_05_dependency_safe_pruning(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)
            sb.record_trace(
                "Parse positive integer count",
                CODE_FLAG_POSITIVE,
                [{"id": 1, "qty": -3}],
                [{"id": 1, "qty": 3}],
                skill_name="unused_orphan",
            )
            sb.sleep(day=1)

            # Build active composite on top of `parse_int_qty` and `clean_tag`
            steps = [
                {"skill_name": "parse_int_qty", "kwargs": {"field": "qty"}},
                {"skill_name": "clean_tag", "kwargs": {"field": "tag"}},
            ]
            sb.record_chain_trace(
                "Parse qty and clean tag",
                steps,
                [{"id": 1, "qty": " 7 ", "tag": " OPS "}],
                [{"id": 1, "qty": 7, "tag": "ops"}],
                composite_name="comp_keep_deps",
                day=1,
            )
            sb.record_chain_trace(
                "Parse qty and clean tag",
                steps,
                [{"id": 1, "qty": " 7 ", "tag": " OPS "}],
                [{"id": 1, "qty": 7, "tag": "ops"}],
                composite_name="comp_keep_deps",
                day=1,
            )
            sb.sleep(day=1)

            # Use the composite twice so the composite stays fresh (`uses >= 2` or recently used)
            sb.call_skill("comp_keep_deps", [{"id": 2, "qty": " 9 ", "tag": " HR "}], day=8)
            sb.call_skill("comp_keep_deps", [{"id": 3, "qty": " 11 ", "tag": " QA "}], day=8)

            # Prune with expiry_days=3, min_uses=2 on day=10:
            # `parse_int_qty` and `clean_tag` have uses=0 directly and last_used_day=1,
            # BUT they are dependencies of active `comp_keep_deps` -> MUST NOT BE PRUNED!
            # `unused_orphan` has no active composite dependents -> MUST BE PRUNED!
            pruned = sb.store.prune_stale(current_day=10, expiry_days=3, min_uses=2)
            self.assertIn("unused_orphan", pruned)
            self.assertNotIn("parse_int_qty", pruned)
            self.assertNotIn("clean_tag", pruned)
            self.assertEqual(sb.store.get("parse_int_qty").status, "active")
            self.assertEqual(sb.store.get("clean_tag").status, "active")
        finally:
            sb.close()

    def test_06_cost_router_cascade_and_stopword_safety(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)

            # Day 1 novel multi-step task with ZERO matching composite -> Tier 1 `wake_chain_hit` (0 LLM calls!)
            llm_calls = []

            def fake_llm(prompt: str):
                llm_calls.append(prompt)
                if "rate" in prompt and "percentage" in prompt:
                    return (
                        "```python\n"
                        "def solve(rows):\n"
                        "    out = []\n"
                        "    for r in rows:\n"
                        "        nr = dict(r)\n"
                        "        nr['rate'] = round(float(nr['rate']) * 100.0, 2)\n"
                        "        out.append(nr)\n"
                        "    return out\n"
                        "```",
                        110,
                        40,
                    )
                if "reverse" in prompt.lower():
                    return (
                        "```python\n"
                        "def solve(rows):\n"
                        "    out = []\n"
                        "    for r in rows:\n"
                        "        nr = dict(r)\n"
                        "        nr['label'] = str(nr['label'])[::-1]\n"
                        "        out.append(nr)\n"
                        "    return out\n"
                        "```",
                        120,
                        45,
                    )
                # Comma-fix matching whichever input column appears in the LLM prompt
                col = "units" if "units" in prompt else "qty"
                return (
                    "```python\n"
                    "def solve(rows):\n"
                    "    out = []\n"
                    "    for r in rows:\n"
                    "        nr = dict(r)\n"
                    f"        nr[{col!r}] = int(str(nr[{col!r}]).replace(',', '').strip())\n"
                    "        out.append(nr)\n"
                    "    return out\n"
                    "```",
                    95,
                    35,
                )

            task_2step = "Parse units into integer count and clean dept tag text"
            r1 = sb.route_and_run(
                task_2step,
                [{"id": 1, "units": " 22 ", "dept": " ENG "}],
                llm_fn=fake_llm,
                day=1,
                composite_name_hint="comp_units_dept_rt",
            )
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["routed_via"], "wake_chain_hit")
            self.assertEqual(r1["llm_calls"], 0)
            self.assertEqual(r1["value"], [{"id": 1, "units": 22, "dept": "eng"}])

            # Second identical wake_chain_hit triggers auto-recording twice -> Sleep fuses composite!
            r2 = sb.route_and_run(
                task_2step,
                [{"id": 2, "units": " 33 ", "dept": " OPS "}],
                llm_fn=fake_llm,
                day=1,
                composite_name_hint="comp_units_dept_rt",
            )
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["routed_via"], "wake_chain_hit")

            diff1 = sb.sleep(day=1)
            self.assertIn("comp_units_dept_rt", diff1.fused)

            # Tier 0: Composite Hit (0 LLM calls, 1 composite skill)
            r_comp = sb.route_and_run(
                task_2step,
                [{"id": 3, "units": " 44 ", "dept": " FIN "}],
                llm_fn=fake_llm,
                day=2,
            )
            self.assertTrue(r_comp["ok"])
            self.assertEqual(r_comp["routed_via"], "composite_hit")
            self.assertEqual(r_comp["skills_used"], ["comp_units_dept_rt"])
            self.assertEqual(r_comp["llm_calls"], 0)
            self.assertEqual(r_comp["value"], [{"id": 3, "units": 44, "dept": "fin"}])

            # Truly novel task using generic stopwords ("Convert row column value in string dict")
            # MUST escalate to LLM (`llm_escalation`), NEVER misroute to unrelated atomic skill!
            before_calls = len(llm_calls)
            r_novel = sb.route_and_run(
                "Reverse the text characters in column label string value",
                [{"id": 4, "label": "abc"}],
                llm_fn=fake_llm,
                day=2,
                skill_name_hint="reverse_label",
            )
            self.assertTrue(r_novel["ok"])
            self.assertEqual(r_novel["routed_via"], "llm_escalation")
            self.assertEqual(r_novel["llm_calls"], 1)
            self.assertEqual(len(llm_calls), before_calls + 1)
            self.assertEqual(r_novel["value"], [{"id": 4, "label": "cba"}])

            # Partial chain + novel uncovered clause: runs healthy `parse_int_qty` at $0 and escalates ONLY uncovered clause!
            r_partial = sb.route_and_run(
                "Parse units integer count and convert rate float into percentage",
                [{"id": 5, "units": " 12 ", "rate": 0.25}],
                llm_fn=fake_llm,
                day=2,
            )
            self.assertTrue(r_partial["ok"])
            self.assertEqual(r_partial["routed_via"], "partial_chain_plus_llm")
            self.assertEqual(r_partial["skills_used"], ["parse_int_qty"])
            self.assertEqual(r_partial["llm_calls"], 1)
            self.assertEqual(r_partial["value"], [{"id": 5, "units": 12, "rate": 25.0}])

            # Drift on composite during Day 3 -> cascade quarantines composite & `parse_int_qty`,
            # runs healthy `clean_tag`, escalates ONLY `parse_int_qty` to LLM, attaches fix to `parse_int_qty`!
            r_drift = sb.route_and_run(
                task_2step,
                [{"id": 6, "units": "1,250", "dept": " SALES "}],
                llm_fn=fake_llm,
                day=3,
            )
            self.assertTrue(r_drift["ok"])
            self.assertEqual(r_drift["routed_via"], "partial_chain_drift_fallback")
            self.assertIn("clean_tag", r_drift["skills_used"])
            self.assertIn("parse_int_qty", r_drift["quarantined_skills"])
            self.assertEqual(r_drift["value"], [{"id": 6, "units": 1250, "dept": "sales"}])

            # Overnight Sleep day=3 heals `parse_int_qty` AND re-fuses `comp_units_dept_rt` to v2!
            diff3 = sb.sleep(day=3)
            self.assertIn("parse_int_qty", diff3.healed)
            self.assertIn("comp_units_dept_rt", diff3.healed)

            r_recovered = sb.route_and_run(
                task_2step,
                [{"id": 7, "units": "9,999", "dept": " CEO "}],
                llm_fn=fake_llm,
                day=4,
            )
            self.assertTrue(r_recovered["ok"])
            self.assertEqual(r_recovered["routed_via"], "composite_hit")
            self.assertEqual(r_recovered["llm_calls"], 0)
            self.assertEqual(r_recovered["value"], [{"id": 7, "units": 9999, "dept": "ceo"}])
        finally:
            sb.close()

    def test_07_session_id_commit_chain_and_cross_process_mcp_tools(self):
        # Test session_id chain tracking + cross-process stdio MCP `route_task` & `record_chain`
        with MCPStdioClient(workspace_dir=self.ws) as mc1:
            mc1.record_trace(
                "Parse integer qty count field",
                CODE_INT,
                [{"id": 1, "qty": " 15 "}],
                [{"id": 1, "qty": 15}],
                skill_name="mcp_qty",
            )
            mc1.record_trace(
                "Clean lowercase tag field",
                CODE_TAG,
                [{"id": 1, "tag": " OPS "}],
                [{"id": 1, "tag": "ops"}],
                skill_name="mcp_tag",
            )
            d1 = mc1.dream_now(day=1)
            self.assertTrue(d1["tools_changed"])
            self.assertTrue(mc1.tools_dirty)
            self.assertTrue(any(n.get("method") == "notifications/tools/list_changed" for n in mc1.notifications))

        with MCPStdioClient(workspace_dir=self.ws) as mc2:
            # Auto-route Wake chain twice via MCP `sleepbrain_route_task` -> records chains for Sleep fusion
            r1 = mc2.route_task(
                "Parse units integer count and clean dept tag text",
                [{"id": 1, "units": " 10 ", "dept": " HR "}],
                day=2,
                composite_name_hint="mcp_comp_units_dept",
            )
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["routed_via"], "wake_chain_hit")
            r2 = mc2.route_task(
                "Parse units integer count and clean dept tag text",
                [{"id": 2, "units": " 20 ", "dept": " FIN "}],
                day=2,
                composite_name_hint="mcp_comp_units_dept",
            )
            self.assertTrue(r2["ok"])

            # Dream now fuses `mcp_comp_units_dept` and emits tools/list_changed notification!
            d2 = mc2.dream_now(day=2)
            self.assertIn("mcp_comp_units_dept", d2["morning_diff"]["fused"])
            self.assertTrue(d2["tools_changed"])
            self.assertTrue(mc2.tools_dirty)
            self.assertTrue(any(n.get("method") == "notifications/tools/list_changed" for n in mc2.notifications))

        with MCPStdioClient(workspace_dir=self.ws) as mc3:
            # Verify composite hit across fresh MCP stdio process restart
            r3 = mc3.route_task(
                "Parse units integer count and clean dept tag text",
                [{"id": 3, "units": " 55 ", "dept": " LEGAL "}],
                day=3,
            )
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["routed_via"], "composite_hit")
            self.assertEqual(r3["skills_used"], ["mcp_comp_units_dept"])
            self.assertEqual(r3["value"], [{"id": 3, "units": 55, "dept": "legal"}])

            # Test explicit `record_chain` + `plan` (`execute=False`)
            plan_only = mc3.route_task(
                "Reverse unseen column text",
                [{"id": 4, "word": "hello"}],
                execute=False,
            )
            self.assertEqual(plan_only["strategy"], "escalate_llm")

            rc = mc3.record_chain(
                "Manual chain parse qty and clean tag",
                [
                    {"skill_name": "mcp_qty", "kwargs": {"field": "qty"}},
                    {"skill_name": "mcp_tag", "kwargs": {"field": "tag"}},
                ],
                [{"id": 1, "qty": " 9 ", "tag": " QA "}],
                [{"id": 1, "qty": 9, "tag": "qa"}],
                composite_name="mcp_manual_comp",
                day=3,
            )
            self.assertTrue(rc["recorded"])
            self.assertGreaterEqual(rc["pending_chains"], 1)

        # Also test Python SDK `call_skill(..., session_id=...)` + `commit_chain`
        sb_sess = SleepBrainEngine(workspace_dir=self.ws)
        try:
            inp = [{"id": 8, "qty": " 18 ", "tag": " RND "}]
            ok1, mid, _ = sb_sess.call_skill("mcp_qty", inp, session_id="sess_42", day=3)
            ok2, final, _ = sb_sess.call_skill("mcp_tag", mid, session_id="sess_42", day=3)
            self.assertTrue(ok1 and ok2)
            self.assertEqual(final, [{"id": 8, "qty": 18, "tag": "rnd"}])
            cid = sb_sess.commit_chain("sess_42", "Session qty and tag chain", composite_name="sess_comp_qt", day=3)
            self.assertIsNotNone(cid)
            # Duplicate once and sleep with min_chain_occurrences=2
            sb_sess.record_chain_trace(
                "Session qty and tag chain",
                [{"skill_name": "mcp_qty", "kwargs": {"field": "qty"}}, {"skill_name": "mcp_tag", "kwargs": {"field": "tag"}}],
                inp,
                final,
                composite_name="sess_comp_qt",
                day=3,
            )
            # Reuse `existing_composites` won't recreate duplicate unless chain is distinct, so pass min_chain_occurrences
            self.assertIsNone(sb_sess.commit_chain("sess_42", "Already drained"))
        finally:
            sb_sess.close()

    def test_08_red_team_security_and_edge_cases(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)

            # 1. Counterfactual Schema-Perturbation blocks composite that hardcodes or drops columns
            # Inject an unsafe/hardcoded skill directly into store (bypassing normal synth) to ensure composite refuses to fuse it!
            from sleepbrain.skill_store import EvidenceCase, SkillRecord

            bad_hardcode = SkillRecord(
                name="bad_drop_cols",
                signature="bad_drop_cols(rows)",
                docstring="Drops unexpected keys",
                source_code="def bad_drop_cols(rows):\n    return [{'qty': int(r['qty'])} for r in rows]\n",
                input_schema_keys=["qty"],
                evidence=[EvidenceCase(input_args=([{"id": 1, "qty": "5"}],), input_kwargs={}, expected_output=[{"qty": 5}], source="wake")],
                status="active",
                depth=1,
            )
            sb.store.upsert(bad_hardcode)
            sb.record_chain_trace(
                "Drop and tag",
                [{"skill_name": "bad_drop_cols", "kwargs": {}}, {"skill_name": "clean_tag", "kwargs": {"field": "tag"}}],
                [{"id": 1, "qty": "5", "tag": " OPS "}],
                [{"qty": 5}],
                day=2,
            )
            sb.record_chain_trace(
                "Drop and tag",
                [{"skill_name": "bad_drop_cols", "kwargs": {}}, {"skill_name": "clean_tag", "kwargs": {"field": "tag"}}],
                [{"id": 1, "qty": "5", "tag": " OPS "}],
                [{"qty": 5}],
                day=2,
            )
            diff_bad = sb.sleep(day=2)
            self.assertNotIn("comp_bad_drop_clean", diff_bad.fused)
            self.assertTrue(any("Counterfactual" in m or "failed" in m.lower() or "KeyError" in m for m in diff_bad.failed_traces))

            # 2. Unsafe AST injection in constituent MUST fail HardenedASTGate inside composite assembly
            unsafe_sk = SkillRecord(
                name="evil_import",
                signature="evil_import(rows)",
                docstring="Imports os",
                source_code="import os\ndef evil_import(rows):\n    return rows\n",
                input_schema_keys=[],
                evidence=[],
                status="active",
                depth=1,
            )
            from sleepbrain.skill_store import ChainTraceRecord
            sb.store.upsert(unsafe_sk)
            comp_rec, status = sb.composer.fuse_traces(
                [
                    ChainTraceRecord(
                        task_description="Evil",
                        steps=[{"skill_name": "evil_import", "kwargs": {}}, {"skill_name": "clean_tag", "kwargs": {"field": "tag"}}],
                        sample_input=[{"tag": " X "}],
                        golden_output=[{"tag": "x"}],
                        composite_name="comp_evil",
                    )
                ],
                day=2,
                persist=False,
            )
            self.assertIsNone(comp_rec)
            self.assertIn("Unsafe", status)

            # 3. Direct self-dependency cycle protection on `list_dependents` & cascade quarantine
            cyc = SkillRecord(
                name="comp_cycle_test",
                signature="comp_cycle_test(rows)",
                docstring="Cycle guard test",
                source_code="def comp_cycle_test(rows):\n    return rows\n",
                input_schema_keys=[],
                evidence=[],
                status="active",
                depth=2,
                dependencies=["comp_cycle_test", "parse_int_qty"],
                composite_steps=[{"skill": "comp_cycle_test", "version": 1}],
            )
            sb.store.upsert(cyc)
            deps = sb.store.list_dependents("comp_cycle_test")
            self.assertIn("comp_cycle_test", [d.name for d in deps])
        finally:
            sb.close()

        # 4. MCP input validation: reject invalid bool min_chain_occurrences, invalid steps, invalid contract
        with MCPStdioClient(workspace_dir=self.ws) as mc_sec:
            with self.assertRaises(MCPError):
                mc_sec.call_tool("sleepbrain_dream_now", {"min_chain_occurrences": True})
            with self.assertRaises(MCPError):
                mc_sec.call_tool("sleepbrain_dream_now", {"min_chain_occurrences": 0})
            with self.assertRaises(MCPError):
                mc_sec.call_tool(
                    "sleepbrain_record_chain",
                    {
                        "task_description": "Too short",
                        "steps": [{"skill_name": "only_one"}],
                        "sample_input": [{"a": 1}],
                        "golden_output": [{"a": 1}],
                    },
                )
            with self.assertRaises(MCPError):
                mc_sec.call_tool(
                    "sleepbrain_route_task",
                    {
                        "task_description": "Run test",
                        "sample_input": [{"a": 1}],
                        "output_contract": [{"type": "forbid_regex", "target": "$target", "pattern": "("}],
                    },
                )

    def test_09_static_zero_oracle_leakage_and_zero_hardcoded_domain_tags(self):
        pkg_dir = Path(__file__).resolve().parent.parent / "sleepbrain"
        v13_files = [
            pkg_dir / "composite.py",
            pkg_dir / "router.py",
            pkg_dir / "skill_store.py",
            pkg_dir / "healer.py",
            pkg_dir / "sdk.py",
            pkg_dir / "mcp_server.py",
            pkg_dir / "mcp_client.py",
        ]
        forbidden_tokens = [
            "expected_data",
            "euro_currency",
            "us_phone",
            "redact_pii",
            "safe_growth",
            "flatten_dict",
            "repair_date",
            "_SKILL_GUARD",
        ]
        for fp in v13_files:
            src = fp.read_text(encoding="utf-8")
            for tok in forbidden_tokens:
                self.assertNotIn(tok, src, f"Forbidden leakage/domain token `{tok}` found in {fp.name}")

    def test_10_red_team_skeptic_regressions(self):
        import io
        from sleepbrain.mcp_server import SleepBrainMCPServer

        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_atomics(sb, day=1)

            # 1. Updating an existing active skill (`llm_synthesizer.py` repo_mode fix)
            sb.record_trace(
                "Parse integer quantity count string into int",
                CODE_INT_V2,
                [{"id": 2, "qty": "1,250", "note": "a"}],
                [{"id": 2, "qty": 1250, "note": "a"}],
                skill_name="parse_int_qty",
            )
            diff_upd = sb.sleep(day=2)
            self.assertIn("parse_int_qty", diff_upd.compiled)
            self.assertEqual(sb.store.get("parse_int_qty").version, 2)

            # 2. Implicit `$target` contract rules without `"field"` key MUST remap onto `$s1_field` (no target swap!)
            sb.record_trace(
                "Normalize lowercase slug code",
                CODE_TAG,
                [{"id": 1, "tag": " ABC1 "}],
                [{"id": 1, "tag": "abc1"}],
                skill_name="slug_tag",
                output_contract=[{"type": "regex", "pattern": "^[a-z0-9]+$"}],
            )
            sb.sleep(day=2)
            c_steps = [
                {"skill_name": "parse_int_qty", "kwargs": {"field": "a"}},
                {"skill_name": "slug_tag", "kwargs": {"field": "b"}},
            ]
            sb.record_chain_trace("Parse a and lowercase slug b", c_steps, [{"a": "5", "b": " X1 "}], [{"a": 5, "b": "x1"}], composite_name="comp_contract_strict", day=2)
            sb.record_chain_trace("Parse a and lowercase slug b", c_steps, [{"a": "6", "b": " Y2 "}], [{"a": 6, "b": "y2"}], composite_name="comp_contract_strict", day=2)
            d_c = sb.sleep(day=2)
            self.assertIn("comp_contract_strict", d_c.fused)
            ok_bad, _, msg_bad = sb.call_skill("comp_contract_strict", [{"a": "5", "b": "!!!"}], day=3)
            self.assertFalse(ok_bad)
            self.assertTrue(msg_bad.startswith("QUARANTINED"))

            # 3. Closure variable capture, conflicting import aliases, reserved names, active skill overwrite ALL rejected
            from sleepbrain.skill_store import EvidenceCase, SkillRecord

            sk_cap = SkillRecord(
                name="sk_cap",
                signature="sk_cap(rows)",
                docstring="Captures free var",
                source_code="def sk_cap(rows):\n    try:\n        return sb_pipe_cur\n    except Exception:\n        return rows\n",
                input_schema_keys=[],
                evidence=[EvidenceCase([[{"tag": "A"}]], {}, [{"tag": "A"}], "wake")],
                status="active",
                depth=1,
            )
            sk_imp1 = SkillRecord(
                name="sk_imp1",
                signature="sk_imp1(rows)",
                docstring="Alias re",
                source_code="import re as h\ndef sk_imp1(rows):\n    return rows\n",
                input_schema_keys=[],
                evidence=[EvidenceCase([[{"x": 1}]], {}, [{"x": 1}], "wake")],
                status="active",
                depth=1,
            )
            sk_imp2 = SkillRecord(
                name="sk_imp2",
                signature="sk_imp2(rows)",
                docstring="Alias math",
                source_code="import math as h\ndef sk_imp2(rows):\n    return rows\n",
                input_schema_keys=[],
                evidence=[EvidenceCase([[{"x": 2}]], {}, [{"x": 2}], "wake")],
                status="active",
                depth=1,
            )
            sb.store.upsert(sk_cap)
            sb.store.upsert(sk_imp1)
            sb.store.upsert(sk_imp2)

            ct_cls = sb.store.list_chain_traces(status=None)[0].__class__
            rec_cap, st_cap = sb.composer.fuse_traces(
                [ct_cls("Capture", [{"skill_name": "clean_tag", "kwargs": {"field": "tag"}}, {"skill_name": "sk_cap", "kwargs": {}}], [{"tag": " X "}], [{"tag": "x"}])],
                day=3,
                persist=False,
            )
            self.assertIsNone(rec_cap)
            self.assertIn("unbound", st_cap.lower())

            rec_imp, st_imp = sb.composer.fuse_traces(
                [ct_cls("Imports", [{"skill_name": "sk_imp1", "kwargs": {}}, {"skill_name": "sk_imp2", "kwargs": {}}], [{"x": 1}], [{"x": 1}])],
                day=3,
                persist=False,
            )
            self.assertIsNone(rec_imp)
            self.assertIn("Conflicting import alias", st_imp)

            rec_res, _ = sb.composer.fuse_traces(
                [ct_cls("Reserved", [{"skill_name": "clean_tag", "kwargs": {"field": "tag"}}, {"skill_name": "clean_tag", "kwargs": {"field": "note"}}], [{"tag": "A", "note": "B"}], [{"tag": "a", "note": "b"}])],
                day=3,
                composite_name="cur",
                persist=False,
            )
            self.assertIsNone(rec_res)

            rec_ovw, st_ovw = sb.composer.fuse_traces(
                [ct_cls("Overwrite", [{"skill_name": "clean_tag", "kwargs": {"field": "tag"}}, {"skill_name": "clean_tag", "kwargs": {"field": "note"}}], [{"tag": "A", "note": "B"}], [{"tag": "a", "note": "b"}])],
                day=3,
                composite_name="clean_tag",
                persist=False,
            )
            self.assertIsNone(rec_ovw)
            self.assertIn("already used", st_ovw)

            # 4. Router safety: 0-param nested non-hijack, opposite verb safety, m_in empty protection, producer->consumer routing
            flat_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = {}\n"
                "        for k, v in r.items():\n"
                "            if isinstance(v, dict):\n"
                "                for sk, sv in v.items():\n"
                "                    nr[f'{k}.{sk}'] = sv\n"
                "            else:\n"
                "                nr[k] = v\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            sb.record_trace(
                "Flatten nested dictionary keys with dot separator",
                flat_code,
                [{"id": 1, "meta": {"ok": True}}],
                [{"id": 1, "meta.ok": True}],
                skill_name="flatten_nested_dicts",
            )
            sb.record_trace("Multiply qty by ten into scaled field", CODE_PROD_SCALE, [{"id": 1, "qty": 3}], [{"id": 1, "qty": 3, "scaled": 30}], skill_name="scale_ten")
            sb.record_trace("Add five to scaled into total field", CODE_CONS_ADD, [{"id": 1, "scaled": 30}], [{"id": 1, "scaled": 30, "total": 35}], skill_name="add_five")
            sb.sleep(day=3)

            p_flat_hijack = sb.plan_route("Double numeric score", [{"id": 1, "meta": {"ok": True}, "score": 5}])
            self.assertEqual(p_flat_hijack["strategy"], "escalate_llm")

            p_opp1 = sb.plan_route("Reverse category tag text in 'dept'", [{"id": 1, "dept": "Eng"}])
            self.assertEqual(p_opp1["strategy"], "escalate_llm")

            p_opp2 = sb.plan_route("Trim and lowercase text", [{"id": 1, "note": "SECRET_UPPER", "tag": " OPS "}])
            if p_opp2["strategy"] != "escalate_llm":
                self.assertEqual([s["kwargs"].get("field") for s in p_opp2["steps"]], ["tag"])

            pc_task = "Multiply qty by ten into mid and add five to mid into final"
            p_pc = sb.plan_route(
                "Multiply 'qty' by ten into 'mid' and add five to 'mid' into 'final'",
                [{"id": 1, "qty": 4}],
            )
            self.assertEqual(p_pc["strategy"], "wake_chain_hit")

            # Producer -> consumer also routes via composite_hit once fused!
            r_pc1 = sb.route_and_run(
                "Multiply 'qty' by ten into 'mid' and add five to 'mid' into 'final'",
                [{"id": 1, "qty": 4}],
                day=3,
                composite_name_hint="comp_prod_cons_rt",
            )
            r_pc2 = sb.route_and_run(
                "Multiply 'qty' by ten into 'mid' and add five to 'mid' into 'final'",
                [{"id": 2, "qty": 5}],
                day=3,
                composite_name_hint="comp_prod_cons_rt",
            )
            self.assertTrue(r_pc1["ok"] and r_pc2["ok"])
            d_pc = sb.sleep(day=3)
            self.assertIn("comp_prod_cons_rt", d_pc.fused)
            r_pc3 = sb.route_and_run(
                "Multiply 'qty' by ten into 'mid' and add five to 'mid' into 'final'",
                [{"id": 3, "qty": 7}],
                day=4,
            )
            self.assertEqual(r_pc3["routed_via"], "composite_hit")
            self.assertEqual(r_pc3["value"], [{"id": 3, "qty": 7, "mid": 70, "final": 75}])

            # 5. Poisoned execution_chain trace is marked 'failed', allowing legitimate repeats to fuse cleanly
            sb.store.enqueue_chain_trace(
                "Clean and scale forged",
                [{"skill_name": "scale_ten", "kwargs": {"field": "qty", "out_field": "s"}}, {"skill_name": "clean_tag", "kwargs": {"field": "tag"}}],
                [{"id": 1, "qty": 2, "tag": " OPS "}],
                [{"id": 1, "qty": 9999, "tag": "wrong"}],  # Poisoned mismatch!
                composite_name="comp_unpoisoned",
                day=4,
            )
            sb.record_chain_trace(
                "Clean and scale real",
                [{"skill_name": "scale_ten", "kwargs": {"field": "qty", "out_field": "s"}}, {"skill_name": "clean_tag", "kwargs": {"field": "tag"}}],
                [{"id": 1, "qty": 2, "tag": " OPS "}],
                [{"id": 1, "qty": 2, "tag": "ops", "s": 20}],
                composite_name="comp_unpoisoned",
                day=4,
            )
            sb.record_chain_trace(
                "Clean and scale real",
                [{"skill_name": "scale_ten", "kwargs": {"field": "qty", "out_field": "s"}}, {"skill_name": "clean_tag", "kwargs": {"field": "tag"}}],
                [{"id": 2, "qty": 3, "tag": " HR "}],
                [{"id": 2, "qty": 3, "tag": "hr", "s": 30}],
                composite_name="comp_unpoisoned",
                day=4,
            )
            d_pois = sb.sleep(day=4)
            self.assertIn("comp_unpoisoned", d_pois.fused)
            failed_chains = sb.store.list_chain_traces(status="failed")
            self.assertEqual(len(failed_chains), 1)
        finally:
            sb.close()

        # 6. MCP server NaN JSON rejection (-32700) & invalid type/bounds rejection (-32602, NOT -32000!)
        srv = SleepBrainMCPServer(workspace_dir=self.ws)
        stdin_data = (
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
            '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "skill:clean_tag", "arguments": {"rows": [{"tag": NaN}]}}}\n'
            + json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "sleepbrain_dream_now", "arguments": {"day": {"bad": 1}}}}) + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "sleepbrain_dream_now", "arguments": {"day": 5, "expiry_days": -10}}}) + "\n"
        )
        out_buf = io.StringIO()
        srv.serve_stdio(stdin=io.StringIO(stdin_data), stdout=out_buf)
        resps = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
        by_id = {r.get("id"): r for r in resps}
        self.assertEqual(by_id[None]["error"]["code"], -32700)
        self.assertEqual(by_id[3]["error"]["code"], -32602)
        self.assertEqual(by_id[4]["error"]["code"], -32602)

        # (a) Pre-injected sandbox `re` usage without `import re` auto-hoists `import re` on fusion
        from sleepbrain.skill_store import EvidenceCase, SkillRecord

        with tempfile.TemporaryDirectory() as td_rt:
            rt_eng = SleepBrainEngine(td_rt)
            try:
                rt_eng.store.upsert(
                    SkillRecord(
                        name="rt_strip_tag",
                        signature="def rt_strip_tag(rows, field='tag'):",
                        docstring="Strip tag prefix via regex",
                        source_code=(
                            "def rt_strip_tag(rows, field='tag'):\n"
                            "    out = []\n"
                            "    for r in rows:\n"
                            "        nr = dict(r)\n"
                            "        nr[field] = re.sub(r'^tag:', '', str(nr.get(field, '')))\n"
                            "        out.append(nr)\n"
                            "    return out\n"
                        ),
                        input_schema_keys=["id", "tag"],
                        evidence=[
                            EvidenceCase(
                                input_args=[[{"id": 1, "tag": "tag:vip"}]],
                                input_kwargs={"field": "tag"},
                                expected_output=[{"id": 1, "tag": "vip"}],
                            )
                        ],
                    )
                )
                rt_eng.store.upsert(
                    SkillRecord(
                        name="rt_upper_tag",
                        signature="def rt_upper_tag(rows, field='tag'):",
                        docstring="Uppercase tag string",
                        source_code=(
                            "def rt_upper_tag(rows, field='tag'):\n"
                            "    out = []\n"
                            "    for r in rows:\n"
                            "        nr = dict(r)\n"
                            "        nr[field] = str(nr.get(field, '')).strip().upper()\n"
                            "        out.append(nr)\n"
                            "    return out\n"
                        ),
                        input_schema_keys=["id", "tag"],
                        evidence=[
                            EvidenceCase(
                                input_args=[[{"id": 1, "tag": "vip"}]],
                                input_kwargs={"field": "tag"},
                                expected_output=[{"id": 1, "tag": "VIP"}],
                            )
                        ],
                    )
                )
                steps = [
                    {"skill_name": "rt_strip_tag", "kwargs": {"field": "tag"}},
                    {"skill_name": "rt_upper_tag", "kwargs": {"field": "tag"}},
                ]
                rt_eng.store.enqueue_chain_trace(
                    task_description="Strip tag prefix and uppercase tag field",
                    steps=steps,
                    sample_input=[{"id": 1, "tag": "tag:vip"}],
                    golden_output=[{"id": 1, "tag": "VIP"}],
                    composite_name="rt_clean_tag_pipeline",
                    day=1,
                )
                rt_eng.store.enqueue_chain_trace(
                    task_description="Strip tag prefix and uppercase tag field",
                    steps=steps,
                    sample_input=[{"id": 2, "tag": "tag:gold"}],
                    golden_output=[{"id": 2, "tag": "GOLD"}],
                    composite_name="rt_clean_tag_pipeline",
                    day=2,
                )
                hoist_diff = rt_eng.sleep(day=2, min_chain_occurrences=2)
                self.assertIn("rt_clean_tag_pipeline", hoist_diff.fused)
                fused_sk = rt_eng.store.get("rt_clean_tag_pipeline")
                self.assertIsNotNone(fused_sk)
                self.assertIn("import re", fused_sk.source_code)
                ok_h, out_h, msg_h = rt_eng.call_skill(
                    "rt_clean_tag_pipeline",
                    [{"id": 3, "tag": "tag:silver"}],
                    day=3,
                )
                self.assertTrue(ok_h, msg=msg_h)
                self.assertEqual(out_h, [{"id": 3, "tag": "SILVER"}])

                # (b) Cross-clause column stealing prevention for 2-param skill seeing only 1 col per clause
                rt_eng.store.upsert(
                    SkillRecord(
                        name="rt_pair_ratio",
                        signature="def rt_pair_ratio(rows, a_col='a', b_col='b'):",
                        docstring="Compute ratio combining first numeric column and second numeric column",
                        source_code=(
                            "def rt_pair_ratio(rows, a_col='a', b_col='b'):\n"
                            "    out = []\n"
                            "    for r in rows:\n"
                            "        nr = dict(r)\n"
                            "        nr['ratio'] = round(float(nr[a_col]) / max(1.0, float(nr[b_col])), 2)\n"
                            "        out.append(nr)\n"
                            "    return out\n"
                        ),
                        input_schema_keys=["a", "b"],
                        evidence=[
                            EvidenceCase(
                                input_args=[[{"a": 10.0, "b": 2.0}]],
                                input_kwargs={"a_col": "a", "b_col": "b"},
                                expected_output=[{"a": 10.0, "b": 2.0, "ratio": 5.0}],
                            )
                        ],
                    )
                )
                cross_plan = SkillCostRouter.plan(
                    rt_eng.store,
                    "Inspect numeric balance in column 'a', then inspect denominator metric in column 'b'",
                    [{"a": 10.0, "b": 2.0}],
                )
                bound_cross = [st["skill_name"] for st in cross_plan["steps"]]
                self.assertNotIn("rt_pair_ratio", bound_cross)

                # (c) Alphabetic string skill (`clean_tag`) vetoes integer column `'variance'`
                rt_eng.store.upsert(
                    SkillRecord(
                        name="clean_tag",
                        signature="def clean_tag(rows, field='tag'):",
                        docstring="Clean alphabetic label in column",
                        source_code=(
                            "def clean_tag(rows, field='tag'):\n"
                            "    out = []\n"
                            "    for r in rows:\n"
                            "        nr = dict(r)\n"
                            "        nr[field] = str(nr.get(field, '')).strip().lower()\n"
                            "        out.append(nr)\n"
                            "    return out\n"
                        ),
                        input_schema_keys=["tag", "variance"],
                        evidence=[
                            EvidenceCase(
                                input_args=[[{"tag": " Alpha "} ]],
                                input_kwargs={"field": "tag"},
                                expected_output=[{"tag": "alpha"}],
                            )
                        ],
                    )
                )
                veto_plan = SkillCostRouter.plan(
                    rt_eng.store,
                    "Clean label in column 'variance'",
                    [{"tag": "Alpha", "variance": 42}],
                )
                self.assertNotEqual(veto_plan["strategy"], "atomic_hit")
                self.assertNotIn("clean_tag", [st["skill_name"] for st in veto_plan["steps"]])
            finally:
                rt_eng.close()


if __name__ == "__main__":
    unittest.main()
