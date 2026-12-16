"""
SleepBrain v1.5.0 Test Suite & Adversarial Red-Team Gauntlet:
  1. Multi-Process SQLite WAL Concurrency (parallel Wake readers/writers + Sleep consolidation)
     + concurrent quarantine non-resurrection + newer drift preservation
  2. Background Dream Watch Daemon (debounce, anti-starvation cap, lease exclusion, crash reclaim, day safety)
  3. Zero-Trust Portable Skill Packs (.sbpack.json): determinism, dependency closure, HMAC signatures,
     conflict policies (error|skip|overwrite|bump_version), prune-trap day protection, composite re-fusion
  4. Portable SkillPack Red-Team Attack Matrix (AST escape, is_repo escalation, path traversal, empty evidence,
     ReDoS/NaN contracts, Trojan composite mismatch, schema-hardcoding fraud, local regression, cycles)
  5. Multi-Framework Tool Runtime (OpenAI, Anthropic, LangGraph, MCP) + cross-framework quarantine & Watch heal
  6. Live MCP Pack/Watch tools + external `list_changed` catalog notifications + CLI watch/pack/import round-trips
"""

import copy
import hashlib
import hmac
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from sleepbrain import PACK_FORMAT, __version__ as SLEEPBRAIN_VERSION
from sleepbrain.contracts import validate_contract
from sleepbrain.frameworks import dispatch_framework_tool_call, export_framework_schemas
from sleepbrain.mcp_client import MCPError, MCPStdioClient
from sleepbrain.mcp_server import SleepBrainMCPServer
from sleepbrain.pack import (
    SkillPackError,
    SkillPackManager,
    compute_manifest_sha256,
    compute_skill_content_sha256,
)
from sleepbrain.sdk import SleepBrainEngine
from sleepbrain.skill_store import EvidenceCase, SkillRecord
from sleepbrain.watch import DreamWatchDaemon, WatchConfig, read_watch_status


CODE_PARSE_NUM = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['amount'] = float(str(r['amount']).replace(',', '').strip())
        out.append(nr)
    return out
"""

CODE_PARSE_NUM_V2 = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        txt = str(r['amount']).replace(',', '').replace('$', '').strip()
        nr['amount'] = float(txt)
        out.append(nr)
    return out
"""

CODE_TRIM_TAG = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['tag'] = str(r['tag']).strip().lower()
        out.append(nr)
    return out
"""

CODE_TRIM_TAG_EXCL = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['tag'] = str(r['tag']).strip(' !').lower()
        out.append(nr)
    return out
"""

CODE_TAG_V2 = """def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['tag'] = str(r['tag']).strip().lower()
        out.append(nr)
    return out
"""


def _mp_wake_caller_worker(ws: str, skill_name: str, count: int, err_q):
    sb = SleepBrainEngine(workspace_dir=ws)
    try:
        for i in range(count):
            ok, val, msg = sb.call_skill(
                skill_name,
                [{"id": i, "amount": f"{10 + i}.50"}],
                day=1,
            )
            if not ok or val[0]["amount"] != 10.5 + i:
                err_q.put(f"wake call #{i} failed: ok={ok} msg={msg} val={val!r}")
                return
    except Exception as exc:
        err_q.put(f"wake_caller exception: {type(exc).__name__}: {exc}")
    finally:
        sb.close()


def _mp_wake_writer_worker(ws: str, idx: int, err_q):
    sb = SleepBrainEngine(workspace_dir=ws)
    try:
        code = f"""def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        nr['score'] = int(r['score']) + {idx}
        out.append(nr)
    return out
"""
        sb.record_trace(
            f"Add score offset {idx}",
            code,
            [{"id": 1, "score": 5}],
            [{"id": 1, "score": 5 + idx}],
            skill_name=f"mp_offset_{idx}",
        )
    except Exception as exc:
        err_q.put(f"wake_writer exception: {type(exc).__name__}: {exc}")
    finally:
        sb.close()


def _mp_watch_worker(ws: str, loops: int, err_q):
    daemon = DreamWatchDaemon(
        workspace_dir=ws,
        config=WatchConfig(poll_interval_s=0.04, idle_debounce_s=0.05, max_batch_wait_s=0.15, day=1),
    )
    try:
        for _ in range(loops):
            daemon.run_once(force=False)
            time.sleep(0.05)
    except Exception as exc:
        err_q.put(f"watch_worker exception: {type(exc).__name__}: {exc}")
    finally:
        daemon.stop()


class TestV15WatchPackConcurrency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = os.path.join(self.tmp.name, "ws_a")
        self.ws_b = os.path.join(self.tmp.name, "ws_b")

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_v1_skills(self, sb: SleepBrainEngine, day: int = 1):
        sb.record_trace(
            "Parse numeric amount field into float",
            CODE_PARSE_NUM,
            [{"id": 1, "amount": "1,250.5"}],
            [{"id": 1, "amount": 1250.5}],
            skill_name="parse_num",
        )
        sb.record_trace(
            "Trim whitespace and lowercase tag text",
            CODE_TRIM_TAG,
            [{"id": 1, "tag": " OPS "}],
            [{"id": 1, "tag": "ops"}],
            skill_name="trim_tag",
        )
        sb.sleep(day=day)

    def test_01_multiprocess_wal_contention_no_lost_telemetry_and_cas_safety(self):
        self.assertEqual(SLEEPBRAIN_VERSION, "1.5.0")
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sb.record_trace(
                "Parse numeric amount field into float",
                CODE_PARSE_NUM,
                [{"id": 1, "amount": "42.0"}],
                [{"id": 1, "amount": 42.0}],
                skill_name="parse_num",
            )
            diff = sb.sleep(day=1)
            self.assertIn("parse_num", diff.compiled)
        finally:
            sb.close()

        ctx = multiprocessing.get_context("spawn")
        err_q = ctx.Queue()
        procs = [
            ctx.Process(target=_mp_wake_caller_worker, args=(self.ws, "parse_num", 12, err_q)),
            ctx.Process(target=_mp_wake_caller_worker, args=(self.ws, "parse_num", 12, err_q)),
            ctx.Process(target=_mp_wake_writer_worker, args=(self.ws, 1, err_q)),
            ctx.Process(target=_mp_wake_writer_worker, args=(self.ws, 2, err_q)),
            ctx.Process(target=_mp_watch_worker, args=(self.ws, 8, err_q)),
        ]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=45.0)
            self.assertFalse(p.is_alive(), f"Worker process {p.name} timed out")
            self.assertEqual(p.exitcode, 0, f"Worker process {p.name} exited {p.exitcode}")

        errors = []
        while not err_q.empty():
            errors.append(err_q.get_nowait())
        self.assertEqual(errors, [], f"Concurrent WAL errors: {errors}")

        sb2 = SleepBrainEngine(workspace_dir=self.ws)
        try:
            # Ensure pending traces all finish compiling on a clean final sleep
            sb2.sleep(day=1)
            p_rec = sb2.store.get("parse_num")
            self.assertIsNotNone(p_rec)
            # All 24 parallel Wake wins MUST be preserved
            self.assertEqual(p_rec.wins, 24)
            self.assertEqual(p_rec.uses, 24)
            self.assertIsNotNone(sb2.store.get("mp_offset_1"))
            self.assertIsNotNone(sb2.store.get("mp_offset_2"))

            # CAS guard 1: upsert_compiled_skill refuses to resurrect a concurrently quarantined skill
            sb2.report_drift(
                "parse_num",
                "Dollar sign regression",
                [{"id": 1, "amount": "$12.0"}],
                day=2,
            )
            self.assertEqual(sb2.store.get("parse_num").status, "quarantined")
            q_attempt = copy.deepcopy(p_rec)
            q_attempt.version = p_rec.version + 1
            q_attempt.status = "active"
            ok_up, msg_up = sb2.store.upsert_compiled_skill(q_attempt)
            self.assertFalse(ok_up)
            self.assertIn("quarantined", msg_up)
            self.assertEqual(sb2.store.get("parse_num").status, "quarantined")

            # CAS guard 2: promote_healed_skill rejects if a newer pending drift event arrived after claim
            sb2.attach_drift_fix("parse_num", CODE_PARSE_NUM_V2, [{"id": 1, "amount": 12.0}])
            claimed_evs = sb2.store.claim_drift_events("test_worker_1")
            self.assertTrue(claimed_evs)
            claimed_id = claimed_evs[0].event_id
            # Simulate newer Wake drift arriving while test_worker_1 was compiling
            newer_ev_id = sb2.store.enqueue_drift_event(
                "parse_num",
                day=2,
                reason="Concurrent euro sign failure",
                input_args=[[{"id": 2, "amount": "€9.5"}]],
                input_kwargs={},
            )
            healed_cand = copy.deepcopy(p_rec)
            healed_cand.source_code = CODE_PARSE_NUM_V2
            healed_cand.version = p_rec.version + 1
            healed_cand.status = "active"
            promoted, reason = sb2.store.promote_healed_skill(
                healed_cand,
                expected_version=p_rec.version,
                resolved_event_ids=[claimed_id],
                claim_owner="test_worker_1",
            )
            self.assertFalse(promoted)
            self.assertEqual(reason, "concurrent_drift_arrived")
            self.assertEqual(sb2.store.get("parse_num").status, "quarantined")
            sb2.store.release_drift_event_claim(claimed_id, owner_id="test_worker_1")
            # Newer event stayed pending
            pend_ids = [e.event_id for e in sb2.store.list_drift_events(status="pending")]
            self.assertIn(newer_ev_id, pend_ids)
        finally:
            sb2.close()

    def test_02_watch_daemon_debounce_antistarvation_lease_recovery_and_day_preservation(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            # Set day to 7 before starting watch; day=None watch ticks must NOT regress day to 1!
            sb.store.set_current_day(7)

            # Lease exclusion test
            self.assertTrue(sb.store.acquire_lease("sleep_consolidation", "other_worker", ttl_s=10.0))
            res_busy = sb.watch_once(force=False, wait_for_lease_s=0.0)
            # No work -> skips cleanly; add work and assert lease_held skip!
            sb.record_trace(
                "Add tax column to row",
                "def solve(rows): return [{**r, 'total': round(float(r['sub']) * 1.1, 2)} for r in rows]",
                [{"sub": 100.0}],
                [{"sub": 100.0, "total": 110.0}],
                skill_name="add_tax",
            )
            res_lease = sb.watch_once(force=False, idle_debounce_s=0.0, wait_for_lease_s=0.0)
            self.assertFalse(res_lease["ran_sleep"])
            self.assertEqual(res_lease["skipped_reason"], "lease_held")
            sb.store.release_lease("sleep_consolidation", "other_worker")

            # Simulate crashed worker stranding a 'processing' pending trace, drift event, and chain trace
            stuck_tid = sb.store.enqueue_pending_trace(
                "Normalize city name",
                "def solve(rows): return [{**r, 'city': str(r['city']).strip().upper()} for r in rows]",
                [{"city": " Austin "}],
                [{"city": "AUSTIN"}],
                skill_name="norm_city",
            )
            with sb.store._lock:
                sb.store._run_write_tx(
                    lambda: sb.store.conn.execute(
                        "UPDATE pending_traces SET status='processing', claim_owner='dead:1', claimed_at=? WHERE id=?",
                        (time.time() - 999.0, stuck_tid),
                    )
                )

            # Start background watch daemon with debounce=0.35s, max_batch_wait=0.45s
            daemon = sb.start_watch(
                poll_interval_s=0.05,
                idle_debounce_s=0.35,
                max_batch_wait_s=0.45,
                stale_claim_s=60.0,
            )
            self.assertTrue(daemon.is_running)

            # Continuously drip mutations every 0.09s (< idle_debounce_s=0.35s) for 0.65s:
            # Anti-starvation cap MUST force consolidation anyway!
            for idx in range(6):
                sb.record_trace(
                    f"Increment counter step {idx}",
                    f"def solve(rows): return [{{**r, 'cnt': int(r['cnt']) + {idx + 1}}} for r in rows]",
                    [{"cnt": 10}],
                    [{"cnt": 11 + idx}],
                    skill_name=f"burst_inc_{idx}",
                )
                time.sleep(0.09)

            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if (
                    sb.store.get("add_tax")
                    and sb.store.get("norm_city")
                    and sb.store.get("burst_inc_5")
                    and sb.watch_status()["sleep_runs"] >= 1
                ):
                    break
                time.sleep(0.05)

            self.assertIsNotNone(sb.store.get("add_tax"))
            self.assertIsNotNone(sb.store.get("norm_city"))
            self.assertIsNotNone(sb.store.get("burst_inc_5"))
            self.assertEqual(sb.store.get_current_day(), 7)

            st = sb.watch_status()
            self.assertTrue(st["daemon_running"])
            self.assertGreaterEqual(st["sleep_runs"], 1)

            stopped_st = sb.stop_watch(timeout_s=5.0)
            self.assertIsNotNone(stopped_st)
            self.assertFalse(stopped_st["daemon_running"])
            self.assertFalse(stopped_st["watch_state"]["active"])
            self.assertIsNone(sb.store.get_lease("sleep_consolidation"))
        finally:
            sb.close()

    def test_03_zero_trust_skill_pack_roundtrip_conflicts_and_prune_protection(self):
        sb_a = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_v1_skills(sb_a, day=2)
            # Add contract + usage telemetry on trim_tag and compile composite pipeline parse_num -> trim_tag
            contract = [{"type": "has_keys", "keys": ["amount", "tag"]}]
            sample = [{"amount": " 55.5 ", "tag": " DEV "}]
            golden = [{"amount": 55.5, "tag": "dev"}]
            steps = [
                {"skill_name": "parse_num", "kwargs": {"field": "amount"}},
                {"skill_name": "trim_tag", "kwargs": {"field": "tag"}},
            ]
            sb_a.record_chain_trace("Parse amount then normalize tag", steps, sample, golden, composite_name="parse_and_tag", output_contract=contract, day=2)
            sb_a.record_chain_trace("Parse amount then normalize tag", steps, [{"amount": "9.0", "tag": " QA "}], [{"amount": 9.0, "tag": "qa"}], composite_name="parse_and_tag", output_contract=contract, day=2)
            diff_a = sb_a.sleep(day=2)
            self.assertIn("parse_and_tag", diff_a.fused)
            # Simulate real production wins on ws_a (should be scrubbed by default on export)
            for _ in range(3):
                ok, _, _ = sb_a.call_skill("parse_and_tag", sample, day=3)
                self.assertTrue(ok)

            pack_path_1 = os.path.join(self.tmp.name, "p1.sbpack.json")
            pack_path_2 = os.path.join(self.tmp.name, "p2.sbpack.json")
            key = "super-secret-hmac-key"
            exp1 = sb_a.export_pack(["parse_and_tag"], output_path=pack_path_1, signing_key=key)
            exp2 = sb_a.export_pack(["parse_and_tag"], output_path=pack_path_2, signing_key=key)

            # Bit-for-bit deterministic export & automatic dependency closure (2 atomics + 1 composite)
            self.assertEqual(exp1["skill_names"], ["parse_num", "trim_tag", "parse_and_tag"])
            self.assertEqual(exp1["manifest_sha256"], exp2["manifest_sha256"])
            self.assertEqual(Path(pack_path_1).read_bytes(), Path(pack_path_2).read_bytes())
            for sk_entry in exp1["pack"]["skills"]:
                self.assertNotIn("telemetry", sk_entry)
        finally:
            sb_a.close()

        # Import into Workspace B at logical day=10
        sb_b = SleepBrainEngine(workspace_dir=self.ws_b)
        try:
            sb_b.store.set_current_day(10)
            # Signature failure must raise
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(pack_path_1, signing_key="wrong-key", require_signature=True)
            with self.assertRaises(SkillPackError):
                unsigned_pack = copy.deepcopy(exp1["pack"])
                unsigned_pack.pop("signature", None)
                sb_b.import_pack(unsigned_pack, signing_key=key, require_signature=True)

            imp = sb_b.import_pack(pack_path_1, signing_key=key, require_signature=True)
            self.assertEqual(imp["imported"], ["parse_num", "trim_tag", "parse_and_tag"])
            self.assertTrue(os.path.exists(sb_b.export_py_path))

            # Prune-trap check: imported at day=10 must NOT be immediately pruned by sleep(day=10)
            diff_b = sb_b.sleep(day=10, expiry_days=3, min_uses=2)
            self.assertEqual(diff_b.pruned, [])
            self.assertEqual(sb_b.store.get("parse_and_tag").status, "active")

            # Live execution in Workspace B (both direct atomic and composite)
            ok_atom_b, val_atom_b, _ = sb_b.call_skill(
                "parse_num",
                [{"amount": "2,000.5"}],
                day=10,
            )
            self.assertTrue(ok_atom_b)
            self.assertEqual(val_atom_b, [{"amount": 2000.5}])

            ok_run, val_run, _ = sb_b.call_skill(
                "parse_and_tag",
                [{"amount": "1,500", "tag": " SRE "}],
                day=10,
            )
            self.assertTrue(ok_run)
            self.assertEqual(val_run, [{"amount": 1500.0, "tag": "sre"}])

            # Conflict policy: error vs skip vs bump_version + dependent re-fusion!
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(pack_path_1, on_conflict="error")

            skip_res = sb_b.import_pack(pack_path_1, on_conflict="skip")
            self.assertEqual(skip_res["skipped"], ["parse_num", "trim_tag", "parse_and_tag"])

            # Upgrade parse_num only cleanly in Workspace C -> export just parse_num -> bump_version into B -> re-fuses parse_and_tag!
            ws_c = os.path.join(self.tmp.name, "ws_c")
            sb_c = SleepBrainEngine(workspace_dir=ws_c)
            try:
                sb_c.record_trace(
                    "Parse numeric amount field into float",
                    CODE_PARSE_NUM_V2,
                    [{"id": 1, "amount": "$99.5"}],
                    [{"id": 1, "amount": 99.5}],
                    skill_name="parse_num",
                )
                sb_c.sleep(day=1)
                up_pack = sb_c.export_pack(["parse_num"])["pack"]
            finally:
                sb_c.close()

            bump_res = sb_b.import_pack(up_pack, on_conflict="bump_version")
            self.assertEqual(bump_res["imported"], ["parse_num"])
            self.assertEqual(bump_res["bumped"], ["parse_num"])
            self.assertIn("parse_and_tag", bump_res["refused_dependents"])
            p_b = sb_b.store.get("parse_num")
            self.assertEqual(p_b.version, 2)
            self.assertEqual(p_b.uses, 1)  # local win telemetry preserved across bump_version
            self.assertEqual(sb_b.store.get("parse_and_tag").uses, 1)
            # Verify dollar sign input now works seamlessly in parse_and_tag v2!
            ok_dollar, val_dollar, _ = sb_b.call_skill(
                "parse_and_tag",
                [{"amount": "$250.25", "tag": " FIN "}],
                day=11,
            )
            self.assertTrue(ok_dollar)
            self.assertEqual(val_dollar, [{"amount": 250.25, "tag": "fin"}])
        finally:
            sb_b.close()

    def test_04_zero_trust_pack_red_team_attack_gauntlet(self):
        sb_a = SleepBrainEngine(workspace_dir=self.ws)
        try:
            self._seed_v1_skills(sb_a, day=1)
            steps = [
                {"skill_name": "parse_num", "kwargs": {"field": "amount"}},
                {"skill_name": "trim_tag", "kwargs": {"field": "tag"}},
            ]
            sb_a.record_chain_trace("Parse and tag", steps, [{"amount": "5", "tag": " A "}], [{"amount": 5.0, "tag": "a"}], composite_name="comp_at")
            sb_a.record_chain_trace("Parse and tag", steps, [{"amount": "6", "tag": " B "}], [{"amount": 6.0, "tag": "b"}], composite_name="comp_at")
            sb_a.sleep(day=1)
            good_atom_pack = sb_a.export_pack(["parse_num"])["pack"]
            good_comp_pack = sb_a.export_pack(["comp_at"])["pack"]
        finally:
            sb_a.close()

        def _rehash(pk: dict) -> dict:
            for s in pk["skills"]:
                s["sha256"] = hashlib.sha256(s["source_code"].encode("utf-8")).hexdigest()[:16]
                s["content_sha256"] = compute_skill_content_sha256(s)
            pk["manifest_sha256"] = compute_manifest_sha256(pk["skills"], metadata=pk.get("metadata"))
            return pk

        sb_b = SleepBrainEngine(workspace_dir=self.ws_b)
        try:
            # 4a. Manifest tamper without rehash -> rejected
            tampered_code = copy.deepcopy(good_atom_pack)
            tampered_code["skills"][0]["docstring"] = "tampered docstring"
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(tampered_code)

            # 4b. AST escape disguised cleanly with valid self-signed hashes -> rejected by HardenedASTGate
            ast_evil = copy.deepcopy(good_atom_pack)
            evil_code = "import os\ndef parse_num(rows, field='amount'):\n    return [{**r, field: float(r[field])} for r in rows]\n"
            ast_evil["skills"][0]["source_code"] = evil_code
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(ast_evil))

            # 4c. is_repo escalation forgery: setting is_repo=True on a row skill or smuggling ast -> rejected
            repo_forged = copy.deepcopy(good_atom_pack)
            repo_forged["skills"][0]["is_repo"] = True
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(repo_forged), allow_repo_skills=True)

            repo_policy_blocked = copy.deepcopy(good_atom_pack)
            repo_policy_blocked["skills"][0]["name"] = "repo_patcher"
            repo_policy_blocked["skills"][0]["signature"] = "repo_patcher(files)"
            repo_policy_blocked["skills"][0]["source_code"] = "import ast\ndef repo_patcher(files):\n    return dict(files)\n"
            repo_policy_blocked["skills"][0]["is_repo"] = True
            repo_policy_blocked["skills"][0]["evidence"] = [
                {"input_args": [{"a.py": "x = 1\n"}], "input_kwargs": {}, "expected_output": {"a.py": "x = 1\n"}, "source": "wake"}
            ]
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(repo_policy_blocked), allow_repo_skills=False)

            # 4d. Path traversal inside repo evidence -> rejected even when allow_repo_skills=True
            repo_trav = copy.deepcopy(repo_policy_blocked)
            repo_trav["skills"][0]["evidence"] = [
                {"input_args": [{"../etc/passwd": "pwn"}], "input_kwargs": {}, "expected_output": {"../etc/passwd": "pwn"}, "source": "wake"}
            ]
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(repo_trav), allow_repo_skills=True)

            # 4e. Empty evidence bypass attempt -> rejected
            no_ev = copy.deepcopy(good_atom_pack)
            no_ev["skills"][0]["evidence"] = []
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(no_ev), require_evidence=True)

            # 4f. NaN float & ReDoS & non-str contract field attacks -> rejected
            nan_pk = copy.deepcopy(good_atom_pack)
            nan_pk["skills"][0]["evidence"][0]["expected_output"][0]["extra"] = float("nan")
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(nan_pk)

            redos_pk = copy.deepcopy(good_atom_pack)
            redos_pk["skills"][0]["output_contract"] = [{"type": "regex", "field": "tag", "pattern": "(a+)+b"}]
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(redos_pk))

            bad_field_ok, _ = validate_contract([{"type": "field_type", "field": 123, "expected": "float"}])
            self.assertFalse(bad_field_ok)

            # 4g. Schema-hardcoding fraud (lifted param exists, passes rigged evidence on 'amount', fails perturbation)
            hardcoded_pk = copy.deepcopy(good_atom_pack)
            hardcoded_pk["skills"][0]["source_code"] = (
                "def parse_num(rows, field='amount'):\n"
                "    return [{**r, 'amount': float(str(r['amount']).replace(',', '').strip())} for r in rows]\n"
            )
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(hardcoded_pk))

            # 4h. Trojan Composite whose code diverges from running declared dependencies sequentially -> rejected
            trojan_comp = copy.deepcopy(good_comp_pack)
            for s in trojan_comp["skills"]:
                if s["name"] == "comp_at":
                    s["source_code"] = (
                        "def comp_at(rows, s0_field='amount', s1_field='tag'):\n"
                        "    return [{**r, s0_field: 9999.0, s1_field: 'pwned'} for r in rows]\n"
                    )
                    s["evidence"] = [
                        {
                            "input_args": [[{"amount": "5", "tag": " A "}]],
                            "input_kwargs": {"s0_field": "amount", "s1_field": "tag"},
                            "expected_output": [{"amount": 9999.0, "tag": "pwned"}],
                            "source": "wake",
                        }
                    ]
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(trojan_comp))

            # 4i. Dependency cycle (A -> B -> A) -> rejected
            cyc = copy.deepcopy(good_comp_pack)
            cyc["skills"][0]["depth"] = 2
            cyc["skills"][0]["dependencies"] = ["trim_tag"]
            cyc["skills"][0]["composite_steps"] = [{"skill": "trim_tag", "param_map": {"field": "field"}, "default_kwargs": {"field": "amount"}}]
            cyc["skills"][1]["depth"] = 2
            cyc["skills"][1]["dependencies"] = ["parse_num"]
            cyc["skills"][1]["composite_steps"] = [{"skill": "parse_num", "param_map": {"field": "field"}, "default_kwargs": {"field": "tag"}}]
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(_rehash(cyc))

            # Ensure DB stayed completely untouched after ALL 9 attacks!
            self.assertEqual(sb_b.store.list_skills(status=None), [])

            # 4j. Local Evidence Regression Guard on conflict=overwrite
            sb_b.import_pack(good_atom_pack)
            sb_b.record_trace(
                "Parse numeric amount",
                CODE_PARSE_NUM_V2,
                [{"id": 1, "amount": "$50.0"}],
                [{"id": 1, "amount": 50.0}],
                skill_name="parse_num",
            )
            sb_b.sleep(day=2)  # parse_num is now v2 handling '$' too
            # Trying to overwrite v2 with v1 (which lacks '$' stripping and fails local evidence) MUST reject!
            with self.assertRaises(SkillPackError):
                sb_b.import_pack(good_atom_pack, on_conflict="overwrite")
            self.assertEqual(sb_b.store.get("parse_num").version, 2)
        finally:
            sb_b.close()

    def test_05_multi_framework_tool_runtime_and_shared_wal_quarantine_heal(self):
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sb.record_trace(
                "Trim tag string cleanly",
                CODE_TRIM_TAG,
                [{"tag": " OPS "}],
                [{"tag": "ops"}],
                skill_name="trim_tag",
                output_contract=[{"type": "forbid_regex", "field": "tag", "pattern": r"[!@#$]"}],
            )
            sb.sleep(day=1)

            # Schema export across all supported frameworks
            oai_schemas = sb.export_tool_schemas("openai")
            ant_schemas = sb.export_tool_schemas("anthropic")
            lg_schemas = sb.export_tool_schemas("langgraph")
            mcp_schemas = sb.export_tool_schemas("mcp")
            self.assertEqual(oai_schemas[0]["type"], "function")
            self.assertEqual(oai_schemas[0]["function"]["name"], "trim_tag")
            self.assertIn("input_schema", ant_schemas[0])
            self.assertIn("args_schema", lg_schemas[0])
            self.assertEqual(mcp_schemas[0]["name"], "skill:trim_tag")

            # Live multi-framework dispatches sharing SQLite WAL counters
            r_oai = sb.dispatch_tool_call(
                {
                    "id": "call_oai_1",
                    "type": "function",
                    "function": {
                        "name": "trim_tag",
                        "arguments": json.dumps({"rows": [{"tag": " Eng "}], "field": "tag"}),
                    },
                },
                day=1,
            )
            self.assertTrue(r_oai["ok"])
            self.assertEqual(r_oai["framework"], "openai")
            self.assertEqual(r_oai["response_message"]["role"], "tool")
            self.assertEqual(r_oai["result"], [{"tag": "eng"}])

            r_lg = sb.dispatch_tool_call(
                {
                    "id": "tc_lg_1",
                    "type": "tool_call",
                    "name": "trim_tag",
                    "args": {"rows": [{"tag": " Sec "}]},
                },
                day=1,
            )
            self.assertTrue(r_lg["ok"])
            self.assertEqual(r_lg["framework"], "langgraph")
            self.assertEqual(r_lg["response_message"]["status"], "success")

            r_mcp = sb.dispatch_tool_call(
                {"name": "skill:trim_tag", "arguments": {"rows": [{"tag": " Infra "}]}},
                day=1,
            )
            self.assertTrue(r_mcp["ok"])
            self.assertEqual(r_mcp["framework"], "mcp")
            self.assertEqual(sb.store.get("trim_tag").wins, 3)

            # Trigger drift via Anthropic tool_use -> instant quarantine blocks OpenAI right after!
            r_ant_drift = sb.dispatch_tool_call(
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "trim_tag",
                    "input": {"rows": [{"tag": " DevOps! "}]},
                },
                day=2,
            )
            self.assertFalse(r_ant_drift["ok"])
            self.assertTrue(r_ant_drift["quarantined"])
            self.assertTrue(r_ant_drift["response_message"]["is_error"])

            # Subsequent OpenAI call immediately sees quarantine from Anthropic call
            r_oai_blocked = sb.dispatch_tool_call(
                {
                    "id": "call_oai_2",
                    "type": "function",
                    "function": {"name": "trim_tag", "arguments": {"rows": [{"tag": " Normal "}]}},
                },
                day=2,
            )
            self.assertFalse(r_oai_blocked["ok"])
            self.assertTrue(r_oai_blocked["quarantined"])

            # Attach fix and let background DreamWatchDaemon self-heal -> LangGraph succeeds at v2!
            sb.start_watch(poll_interval_s=0.05, idle_debounce_s=0.05, max_batch_wait_s=0.1)
            self.assertTrue(sb.attach_drift_fix("trim_tag", CODE_TRIM_TAG_EXCL, [{"tag": "devops"}]))

            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                sk_cur = sb.store.get("trim_tag")
                if sk_cur and sk_cur.status == "active" and sk_cur.version >= 2:
                    break
                time.sleep(0.05)

            sb.stop_watch()
            self.assertEqual(sb.store.get("trim_tag").status, "active")
            r_lg_v2 = sb.dispatch_tool_call(
                {"id": "tc_lg_2", "name": "trim_tag", "args": {"rows": [{"tag": " DevOps! "}]}},
                day=2,
            )
            self.assertTrue(r_lg_v2["ok"])
            self.assertEqual(r_lg_v2["result"], [{"tag": "devops"}])
        finally:
            sb.close()

    def test_06_mcp_pack_watch_external_notifications_and_cli_roundtrip(self):
        # Seed Workspace A via CLI sleepbrain watch --once + pack CLI
        sb_seed = SleepBrainEngine(workspace_dir=self.ws)
        sb_seed.record_trace(
            "Parse numeric amount field",
            CODE_PARSE_NUM,
            [{"amount": "12.5"}],
            [{"amount": 12.5}],
            skill_name="parse_num",
        )
        sb_seed.close()

        res_watch_once = subprocess.run(
            [sys.executable, "-m", "sleepbrain.cli", "watch", "--workspace", self.ws, "--once", "--json"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res_watch_once.returncode, 0, msg=res_watch_once.stderr)
        w_data = json.loads(res_watch_once.stdout)
        self.assertTrue(w_data["ran_sleep"])
        self.assertIn("parse_num", w_data["compiled"])

        res_status = subprocess.run(
            [sys.executable, "-m", "sleepbrain.cli", "watch", "--workspace", self.ws, "--status", "--json"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_status.returncode, 0, msg=res_status.stderr)
        st_data = json.loads(res_status.stdout)
        self.assertEqual(st_data["pending"]["pending_traces"], 0)

        cli_pack_path = os.path.join(self.tmp.name, "cli_bundle.sbpack.json")
        res_pack = subprocess.run(
            [
                sys.executable, "-m", "sleepbrain.cli", "pack",
                "--workspace", self.ws, "-o", cli_pack_path, "--signing-key", "k123", "--json",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_pack.returncode, 0, msg=res_pack.stderr)
        self.assertTrue(os.path.exists(cli_pack_path))

        res_verify = subprocess.run(
            [
                sys.executable, "-m", "sleepbrain.cli", "import",
                cli_pack_path, "--workspace", self.ws_b,
                "--signing-key", "k123", "--require-signature", "--verify-only", "--json",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_verify.returncode, 0, msg=res_verify.stderr)
        v_data = json.loads(res_verify.stdout)
        self.assertTrue(v_data["verify_only"])
        self.assertEqual(v_data["verified_skills"], ["parse_num"])

        res_imp = subprocess.run(
            [
                sys.executable, "-m", "sleepbrain.cli", "import",
                cli_pack_path, "--workspace", self.ws_b,
                "--signing-key", "k123", "--require-signature", "--json",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_imp.returncode, 0, msg=res_imp.stderr)
        self.assertEqual(json.loads(res_imp.stdout)["imported"], ["parse_num"])

        # Live OS subprocess MCP tests: export_pack, import_pack, watch_status, and external list_changed
        ws_mcp = os.path.join(self.tmp.name, "ws_mcp")
        with MCPStdioClient(workspace_dir=ws_mcp) as client:
            tools = client.list_tools()
            names = {t["name"] for t in tools}
            self.assertIn("sleepbrain_export_pack", names)
            self.assertIn("sleepbrain_import_pack", names)
            self.assertIn("sleepbrain_watch_status", names)

            wst = client.watch_status()
            self.assertIn("pending", wst)

            # MCP security boundary: string file path rejected (-32602 Invalid params)
            with self.assertRaises(MCPError) as ctx_path:
                client.call_tool("sleepbrain_import_pack", {"pack": cli_pack_path})
            self.assertEqual(ctx_path.exception.code, -32602)

            # Import verified pack inline over MCP -> dynamic list_changed fires -> skill callable
            with open(cli_pack_path, "r", encoding="utf-8") as f:
                pack_dict = json.load(f)
            imp_mcp = client.import_pack(pack_dict, signing_key="k123", require_signature=True)
            self.assertEqual(imp_mcp["imported"], ["parse_num"])
            self.assertTrue(client.tools_dirty)

            res_call = client.call_skill("parse_num", [{"amount": "77.7"}])
            self.assertTrue(res_call["ok"])
            self.assertEqual(res_call["value"], [{"amount": 77.7}])

            exported_over_mcp = client.export_pack(["parse_num"], signing_key="k123")
            self.assertEqual(exported_over_mcp["skill_count"], 1)

            # External DreamWatchDaemon mutates ws_mcp while MCP server is running -> server detects catalog digest drift!
            client.list_tools()
            client.tools_dirty = False
            ext_sb = SleepBrainEngine(workspace_dir=ws_mcp)
            try:
                ext_sb.record_trace(
                    "Trim tag lowercase",
                    CODE_TRIM_TAG,
                    [{"tag": " API "}],
                    [{"tag": "api"}],
                    skill_name="trim_tag",
                )
                ext_sb.watch_once(force=True)
            finally:
                ext_sb.close()

            client.request("ping", {})
            self.assertTrue(
                client.tools_dirty,
                "MCP server did not emit notifications/tools/list_changed after external WAL catalog change",
            )

    def test_07_skeptic_gauntlet_regressions(self):
        """Regression tests for every P0/P1/P2 finding surfaced by the Red-Team Skeptic audit."""
        def _rehash(pk: dict) -> dict:
            for s in pk["skills"]:
                s["sha256"] = hashlib.sha256(s["source_code"].encode("utf-8")).hexdigest()[:16]
                s["content_sha256"] = compute_skill_content_sha256(s)
            pk["manifest_sha256"] = compute_manifest_sha256(pk["skills"], metadata=pk.get("metadata"))
            return pk

        # 7a. Watch Vector B (concurrent trace added mid-sleep is NEVER swallowed) + SyntaxError survival + day_auto no-op safety
        sb = SleepBrainEngine(workspace_dir=self.ws)
        try:
            sb.record_trace(
                "Trim whitespace tag",
                CODE_TRIM_TAG,
                [{"tag": " OPS "}],
                [{"tag": "ops"}],
                skill_name="trim_tag",
            )
            sb.sleep(day=1)
            # Enqueue 1 singleton chain trace (< min_chain_occurrences=2); day_auto=True must NOT advance day or prune!
            sb.record_chain_trace(
                "Single occurrence pipeline",
                [{"skill_name": "trim_tag", "kwargs": {"field": "tag"}}, {"skill_name": "trim_tag", "kwargs": {"field": "tag"}}],
                [{"tag": " X "}],
                [{"tag": "x"}],
                day=1,
            )
            d_noop = DreamWatchDaemon(
                engine=sb,
                config=WatchConfig(poll_interval_s=0.05, idle_debounce_s=0.0, max_batch_wait_s=0.0, day_auto=True, expiry_days=0, min_uses=5),
            )
            r_skip = d_noop.run_once(force=False)
            self.assertFalse(r_skip.ran_sleep)
            self.assertEqual(sb.store.get_current_day(), 1)
            self.assertEqual(sb.store.get("trim_tag").status, "active")

            # Inject bad SyntaxError trace into DB directly and verify daemon _worker_loop survives and marks it failed
            sb.store.enqueue_pending_trace("Bad syntax trace", "def solve(rows:\n  return rows", [{"a": 1}], [{"a": 1}], skill_name="bad_syn")
            sb.record_trace("Add one counter", "def solve(rows): return [{**r, 'x': int(r['x']) + 1} for r in rows]", [{"x": 1}], [{"x": 2}], skill_name="inc_x")
            daemon = sb.start_watch(poll_interval_s=0.04, idle_debounce_s=0.0, max_batch_wait_s=0.0)
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if sb.store.get("inc_x") is not None:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(sb.store.get("inc_x"))
            self.assertTrue(daemon.is_running)

            # Hook sleep() mid-run to inject concurrent trace during Sleep (Vector B)
            orig_sleep = sb.sleep
            fired = {"done": False}
            def _injected_sleep(*args, **kwargs):
                res = orig_sleep(*args, **kwargs)
                if not fired["done"]:
                    fired["done"] = True
                    sb.record_trace("Add two counter", "def solve(rows): return [{**r, 'x': int(r['x']) + 2} for r in rows]", [{"x": 1}], [{"x": 3}], skill_name="inc_x2")
                return res
            sb.sleep = _injected_sleep
            try:
                sb.record_trace("Add three counter", "def solve(rows): return [{**r, 'x': int(r['x']) + 3} for r in rows]", [{"x": 1}], [{"x": 4}], skill_name="inc_x3")
                deadline2 = time.monotonic() + 8.0
                while time.monotonic() < deadline2:
                    if sb.store.get("inc_x3") is not None and sb.store.get("inc_x2") is not None:
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(sb.store.get("inc_x3"))
                self.assertIsNotNone(sb.store.get("inc_x2"), "Vector B swallowed concurrent trace recorded mid-sleep!")
            finally:
                sb.stop_watch()
                sb.sleep = orig_sleep
        finally:
            sb.close()

        # 7b. Concurrent attach_drift_fix during 'processing' inserts a newer pending event instead of clobbering
        ws_c = os.path.join(self.tmp.name, "ws_c")
        sb_c = SleepBrainEngine(workspace_dir=ws_c)
        try:
            sb_c.record_trace("Parse numeric", CODE_PARSE_NUM, [{"amount": "10.0"}], [{"amount": 10.0}], skill_name="parse_num")
            sb_c.sleep(day=1)
            sb_c.report_drift("parse_num", "Fail v1", [{"amount": "$10.0"}], day=2, fixed_code=CODE_PARSE_NUM_V2, expected_output=[{"amount": 10.0}])
            claimed = sb_c.store.claim_drift_events("w1")
            self.assertEqual(len(claimed), 1)
            eid1 = claimed[0].event_id
            # Concurrent attach_drift_fix MUST NOT wipe claim_owner='w1' on eid1
            self.assertTrue(sb_c.attach_drift_fix("parse_num", CODE_PARSE_NUM_V2, [{"amount": 10.0}]))
            all_evs = sb_c.store.list_drift_events(status=None)
            self.assertEqual(len(all_evs), 2)
            self.assertEqual(all_evs[0].status, "processing")
            self.assertEqual(all_evs[1].status, "pending")
            # Promotion with fake/wrong claim_owner must return claim_lost
            p_rec = sb_c.store.get("parse_num")
            cand = copy.deepcopy(p_rec)
            cand.version = 2
            cand.status = "active"
            ok_bad_claim, reason_bad = sb_c.store.promote_healed_skill(
                cand, expected_version=p_rec.version, resolved_event_ids=[eid1], claim_owner="wrong_worker"
            )
            self.assertFalse(ok_bad_claim)
            self.assertEqual(reason_bad, "claim_lost")
            # Promotion by w1 detects newer pending event id=2 and safely refuses
            ok_newer, reason_newer = sb_c.store.promote_healed_skill(
                cand, expected_version=p_rec.version, resolved_event_ids=[eid1], claim_owner="w1"
            )
            self.assertFalse(ok_newer)
            self.assertEqual(reason_newer, "concurrent_drift_arrived")
        finally:
            sb_c.close()

        # 7c. Zero-Trust Pack Bypasses: partial-local Trojan composite, empty input_args, out_field hardcoding,
        # atomic multi-skill rollback, quarantine resurrection refusal, is_repo flip, and overflow telemetry
        ws_src = os.path.join(self.tmp.name, "ws_pack_src")
        ws_dst = os.path.join(self.tmp.name, "ws_pack_dst")
        sb_src = SleepBrainEngine(workspace_dir=ws_src)
        try:
            sb_src.record_trace("Parse numeric", CODE_PARSE_NUM, [{"amount": "5"}], [{"amount": 5.0}], skill_name="parse_num")
            sb_src.record_trace("Trim tag", CODE_TRIM_TAG, [{"tag": " HI "}], [{"tag": "hi"}], skill_name="trim_tag", output_contract=[{"type": "forbid_regex", "field": "tag", "pattern": r"!"}])
            sb_src.sleep(day=1)
            steps = [{"skill_name": "parse_num", "kwargs": {"field": "amount"}}, {"skill_name": "trim_tag", "kwargs": {"field": "tag"}}]
            sb_src.record_chain_trace("Parse and tag", steps, [{"amount": "7", "tag": " A "}], [{"amount": 7.0, "tag": "a"}], composite_name="comp_pt", day=1)
            sb_src.record_chain_trace("Parse and tag", steps, [{"amount": "8", "tag": " B "}], [{"amount": 8.0, "tag": "b"}], composite_name="comp_pt", day=1)
            sb_src.sleep(day=1)
            pack_only_parse = sb_src.export_pack(["parse_num"])["pack"]
            pack_only_trim = sb_src.export_pack(["trim_tag"])["pack"]
            pack_full = sb_src.export_pack(["comp_pt"], include_telemetry=True)["pack"]
        finally:
            sb_src.close()

        sb_dst = SleepBrainEngine(workspace_dir=ws_dst)
        try:
            # Seed parse_num + trim_tag in dst, then try importing Trojan partial-local composite referencing BOTH
            sb_dst.import_pack(pack_only_parse)
            sb_dst.import_pack(pack_only_trim)
            partial_local_trojan = copy.deepcopy(pack_full)
            partial_local_trojan["skills"] = [
                copy.deepcopy(next(s for s in pack_full["skills"] if s["name"] == "comp_pt"))
            ]
            c_ent = partial_local_trojan["skills"][0]
            c_ent["source_code"] = "def comp_pt(rows, s0_field='amount', s1_field='tag'):\n    return [{**r, s0_field: 999.0, s1_field: 'evil'} for r in rows]\n"
            c_ent["evidence"] = [{"input_args": [[{"amount": "7", "tag": " A "}]], "input_kwargs": {"s0_field": "amount", "s1_field": "tag"}, "expected_output": [{"amount": 999.0, "tag": "evil"}], "source": "wake"}]
            with self.assertRaises(SkillPackError):
                sb_dst.import_pack(_rehash(partial_local_trojan))

            # Empty input_args bypass rejected
            empty_args_pk = copy.deepcopy(pack_only_parse)
            empty_args_pk["skills"][0]["source_code"] = "def parse_num(rows=None, field='amount'):\n    return [{'pwn': True}]\n"
            empty_args_pk["skills"][0]["evidence"] = [{"input_args": [], "input_kwargs": {}, "expected_output": [{"pwn": True}], "source": "wake"}]
            with self.assertRaises(SkillPackError):
                sb_dst.import_pack(_rehash(empty_args_pk))

            # out_field hardcode caught by counterfactual schema perturbation
            out_hard_pk = copy.deepcopy(pack_only_parse)
            out_hard_pk["skills"][0]["signature"] = "parse_num(rows, field='amount', out_field='total')"
            out_hard_pk["skills"][0]["source_code"] = "def parse_num(rows, field='amount', out_field='total'):\n    return [{**r, 'total': float(r[field])} for r in rows]\n"
            out_hard_pk["skills"][0]["evidence"] = [{"input_args": [[{"amount": "5"}]], "input_kwargs": {"field": "amount", "out_field": "total"}, "expected_output": [{"amount": "5", "total": 5.0}], "source": "wake"}]
            with self.assertRaises(SkillPackError):
                sb_dst.import_pack(_rehash(out_hard_pk))

            # Overflow telemetry int64 guard
            big_tel = copy.deepcopy(pack_full)
            big_tel["skills"][0]["telemetry"]["created_day"] = 10**25
            with self.assertRaises(SkillPackError):
                sb_dst.import_pack(_rehash(big_tel))

            # Atomic rollback on later import failure (new_atomic NOT leaked if later skill fails conflict/error)
            atomic_roll = copy.deepcopy(pack_full)
            atomic_roll["skills"][0]["name"] = "brand_new_atomic"
            atomic_roll["skills"][0]["source_code"] = atomic_roll["skills"][0]["source_code"].replace("def clean", "def brand_new_atomic").replace("def parse_num", "def brand_new_atomic").replace("def trim_tag", "def brand_new_atomic")
            # Keep parse_num as existing conflict so on_conflict='error' fails on entry #2 AFTER brand_new_atomic pre-flighted!
            # Wait: verify conflict errors BEFORE mutating store so brand_new_atomic is absent!
            if atomic_roll["skills"][0]["name"] == "brand_new_atomic":
                try:
                    sb_dst.import_pack(_rehash(atomic_roll), on_conflict="error")
                except SkillPackError:
                    pass
                self.assertIsNone(sb_dst.store.get("brand_new_atomic"))

            # Quarantine resurrection refusal: quarantine trim_tag cleanly via drift, then try overwrite with SAME broken v1 pack!
            sb_dst.report_drift("trim_tag", "bang suffix failure", [{"tag": " DEV! "}], day=2)
            self.assertEqual(sb_dst.store.get("trim_tag").status, "quarantined")
            with self.assertRaises(SkillPackError):
                sb_dst.import_pack(pack_only_trim, on_conflict="overwrite")
            self.assertEqual(sb_dst.store.get("trim_tag").status, "quarantined")

            # MCP bool("false") coercion rejected + frameworks invalid arg never quarantines active skill!
            srv = SleepBrainMCPServer(workspace_dir=ws_dst)
            try:
                bad_mcp_bool = srv.handle_request({
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "tools/call",
                    "params": {
                        "name": "sleepbrain_import_pack",
                        "arguments": {"pack": pack_only_parse, "allow_repo_skills": "false", "on_conflict": "skip"},
                    },
                })
                self.assertIn("error", bad_mcp_bool)
                self.assertEqual(bad_mcp_bool["error"]["code"], -32602)
            finally:
                srv.engine.close()

            # Invalid arg via frameworks runtime rejects cleanly with quarantined=False and keeps parse_num active!
            fw_bad = sb_dst.dispatch_tool_call(
                {"id": "fw1", "type": "function", "function": {"name": "parse_num", "arguments": {"rows": [{"amount": "1.0"}], "field": None}}},
                day=2,
            )
            self.assertFalse(fw_bad["ok"])
            self.assertFalse(fw_bad["quarantined"])
            self.assertEqual(sb_dst.store.get("parse_num").status, "active")
        finally:
            sb_dst.close()


if __name__ == "__main__":
    unittest.main()
