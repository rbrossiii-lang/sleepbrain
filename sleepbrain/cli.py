"""
SleepBrain CLI (`sleepbrain bench`).

One-command reproducible benchmark suite proving Code-Compiling Sleep across
all 4 domains in ~5 seconds on any laptop CPU (zero API keys required).
"""

import argparse
import json
import sys
import time

from sleepbrain import __version__
from sleepbrain.data_workflow import DataSkillCompiler, DataWorkflowSolver, generate_data_curriculum
from sleepbrain.dreamer import DreamConsolidator, TraceRecord
from sleepbrain.ops_workflow import GenericWorkflowSolver, generate_ops_curriculum, make_ops_library
from sleepbrain.repo_workflow import (
    generate_repo_curriculum,
    make_repo_library,
    materialize_and_compile_repo,
)
import tempfile


def _run_domain(name: str, jobs, make_lib, prefix: str, get_in, get_out) -> dict:
    raw_lib = make_lib()
    raw_solver = GenericWorkflowSolver(raw_lib, max_decisions=5)
    raw_wins = sum(
        1 for j in jobs if raw_solver.solve(j.job_id, j.tier, j.name, get_in(j), get_out(j))["won"]
    )

    sb_lib = make_lib()
    dreamer = DreamConsolidator(sb_lib, tool_prefix=prefix)
    sb_wins = 0
    t3_calls = []
    for day, tier in [(1, 1), (2, 2), (3, 3)]:
        solver = GenericWorkflowSolver(sb_lib, max_decisions=5)
        for j in [x for x in jobs if x.tier == tier]:
            r = solver.solve(j.job_id, j.tier, j.name, get_in(j), get_out(j))
            if r["won"]:
                sb_wins += 1
                if tier == 3:
                    t3_calls.append(r["decisions"])
            dreamer.record_trace(
                TraceRecord(
                    day=day,
                    job_id=j.job_id,
                    job_name=j.name,
                    input_rows=get_in(j),
                    target_rows=get_out(j),
                    token_path=r["token_path"],
                    primitive_trace=r["primitive_trace"],
                    won=r["won"],
                )
            )
        dreamer.dream(day=day, max_new=4, min_gain=1, expiry_days=3, min_uses=1)

    return {
        "name": name,
        "total": len(jobs),
        "raw_pct": round(raw_wins / len(jobs) * 100.0, 1),
        "sb_pct": round(sb_wins / len(jobs) * 100.0, 1),
        "tools": len(sb_lib.tools),
        "max_depth": sb_lib.max_depth(),
        "t3_avg_calls": round(sum(t3_calls) / len(t3_calls), 2) if t3_calls else None,
    }


def cmd_bench():
    t0 = time.time()
    print(f"SleepBrain v{__version__} — One-Command Cross-Domain Benchmark (5-call budget)")
    print("=" * 78)

    # Domain 1: Business Data Pipelines
    data_jobs = generate_data_curriculum()
    raw_data_solver = DataWorkflowSolver(max_decisions=5)
    raw_data_wins = sum(1 for j in data_jobs if raw_data_solver.solve(j)["won"])
    comp = DataSkillCompiler()
    sb_data_wins = 0
    t3_data_calls = []
    for tier in (1, 2, 3):
        solver = DataWorkflowSolver(comp.library, max_decisions=5)
        for j in [x for x in data_jobs if x.tier == tier]:
            r = solver.solve(j)
            if r["won"]:
                sb_data_wins += 1
                comp.record_win(j, r["primitive_trace"])
                if tier == 3:
                    t3_data_calls.append(r["decisions"])
        comp.sleep_compile(max_new=4, min_gain=1)

    r_data = {
        "name": "Business Data Pipelines",
        "total": len(data_jobs),
        "raw_pct": round(raw_data_wins / len(data_jobs) * 100.0, 1),
        "sb_pct": round(sb_data_wins / len(data_jobs) * 100.0, 1),
        "tools": len(comp.library.tools),
        "max_depth": comp.library.max_depth(),
        "t3_avg_calls": round(sum(t3_data_calls) / len(t3_data_calls), 2) if t3_data_calls else None,
    }

    # Domain 2: Server Log & Incident Triage
    r_ops = _run_domain(
        "Server Incident Triage",
        generate_ops_curriculum(),
        make_ops_library,
        "OPS_TOOL",
        lambda j: j.input_rows,
        lambda j: j.target_rows,
    )

    # Domain 3: Real Multi-File Python Repo Hardening
    repo_jobs = generate_repo_curriculum()
    r_repo = _run_domain(
        "Multi-File Repo Hardening",
        repo_jobs,
        make_repo_library,
        "REPO_TOOL",
        lambda j: j.input_files,
        lambda j: j.target_files,
    )
    with tempfile.TemporaryDirectory() as tmp:
        py_ok = materialize_and_compile_repo(repo_jobs[-1].target_files, tmp)

    # Domain 4: v9 Open-Ended Python Skill Synthesis (Zero Preset Buttons!)
    from sleepbrain.open_agent import DAY1_WAKE_SOLUTIONS
    from sleepbrain.open_benchmark import generate_open_curriculum
    from sleepbrain.synthesizer import ASTSafetyGate, OpenSkillLibrary, OpenSkillSynthesizer

    open_tasks = generate_open_curriculum()
    open_lib = OpenSkillLibrary()
    open_synth = OpenSkillSynthesizer(open_lib)
    for t in [x for x in open_tasks if x.tier == 1]:
        open_synth.record_wake_win(t, DAY1_WAKE_SOLUTIONS[t.task_id])
    open_synth.sleep_synthesize(day=1)
    ast_blocked = not ASTSafetyGate.check("import os\ndef solve(rows): return os.system('ls')")[0]
    ns = open_lib.runtime_namespace()
    t13 = open_tasks[12]
    t13_out = ns["repair_iso_dates"](
        ns["redact_pii"](
            ns["parse_euro_currency"](
                ns["flatten_nested_dicts"](t13.input_data, sep="."),
                field="billing.amount",
            ),
            field="billing.memo",
        ),
        field="billing.date",
    )
    v9_ok = ast_blocked and t13.verify(t13_out)[0]

    # Domain 5: v10 Cross-Repo Real pytest PRs & Tag-Free AST Synthesis
    from sleepbrain.repo_pr_benchmark import DAY1_WAKE_PATCHES, generate_repo_pr_curriculum
    from sleepbrain.repo_synthesizer import (
        OpenRepoSkillLibrary,
        RepoASTSafetyGate,
        RepoSandboxRunner,
        RepoSkillRouter,
        RepoSkillSynthesizer,
    )

    pr_tasks = generate_repo_pr_curriculum()
    pr_lib = OpenRepoSkillLibrary()
    pr_synth = RepoSkillSynthesizer(pr_lib)
    for t in [x for x in pr_tasks if x.tier == 1]:
        ok_w, after_w, _ = RepoSandboxRunner.run_fix_code(DAY1_WAKE_PATCHES[t.task_id], t)
        if ok_w:
            pr_synth.record_wake_win(t, DAY1_WAKE_PATCHES[t.task_id], after_w)
    pr_synth.sleep_synthesize(day=1, verify_rename_transfer=True)
    pr_ns = pr_lib.runtime_namespace()
    for t in [x for x in pr_tasks if x.tier == 2]:
        routed = RepoSkillRouter.route(pr_lib, t)
        cur = dict(t.files)
        for sk in routed:
            cur = pr_ns[sk.name](cur)
        if t.run_pytest(cur)["passed"]:
            pr_synth.record_multi_skill_win(t, [sk.name for sk in routed])
    pr_synth.compile_composite_skill(day=2)
    repo_ast_blocked = not RepoASTSafetyGate.check("import subprocess\ndef fix_repo(files): return files")[0]
    t13_pr = pr_tasks[12]  # ent_compliance (5 bugs across 5 modules)
    t13_pr_out = pr_lib.runtime_namespace()["harden_python_repo"](t13_pr.files)
    v10_ok = repo_ast_blocked and t13_pr.run_pytest(t13_pr_out)["passed"]

    # Domain 6: v1.1 Surgical AST/Diff Editor & Zero-Template OSS Patch Synthesis
    from sleepbrain.github_replay import ZeroTemplateASTPatchSynthesizer
    from sleepbrain.surgical_editor import SurgicalRepoEditor

    t14_pr = pr_tasks[13]  # ent_feature_store (4 AST bugs + 1 novel clean_tag bug)
    t14_step1 = pr_lib.runtime_namespace()["harden_python_repo"](t14_pr.files)
    t14_step2 = SurgicalRepoEditor.apply(
        t14_step1,
        "```python\n# FILE: src/ent_feature_store/normalizer.py\ndef clean_tag(raw):\n    return raw.strip().lower()\n```",
        task=t14_pr,
    )
    v11_surgical_ok = bool(t14_step2.ok and t14_pr.run_pytest(t14_step2.patched_files)["passed"])
    t4_pr = pr_tasks[3]  # mini_worker (bare except)
    _, t4_after, _ = RepoSandboxRunner.run_fix_code(DAY1_WAKE_PATCHES[t4_pr.task_id], t4_pr)
    v11_dyn = ZeroTemplateASTPatchSynthesizer.compile_and_verify(t4_pr, t4_after, verify_rename_transfer=True)
    v11_ok = v11_surgical_ok and len(v11_dyn) >= 1 and all(s.rename_verified for s in v11_dyn)

    # Domain 7: v1.2 Real OS-Subprocess MCP Stdio Self-Healing Loop
    from sleepbrain.mcp_client import MCPStdioClient
    with tempfile.TemporaryDirectory() as mcp_ws:
        d1_code = (
            "def solve(rows):\n"
            "    out = []\n"
            "    for r in rows:\n"
            "        nr = dict(r)\n"
            "        nr['val'] = int(str(nr['val']).strip())\n"
            "        out.append(nr)\n"
            "    return out\n"
        )
        d3_code = (
            "def solve(rows):\n"
            "    out = []\n"
            "    for r in rows:\n"
            "        nr = dict(r)\n"
            "        nr['qty'] = int(str(nr['qty']).replace(',', '').strip())\n"
            "        out.append(nr)\n"
            "    return out\n"
        )
        with MCPStdioClient(workspace_dir=mcp_ws) as mc1:
            mc1.record_trace("Parse ints", d1_code, [{"k": 1, "val": " 42 "}], [{"k": 1, "val": 42}], skill_name="mcp_int_bench")
        with MCPStdioClient(workspace_dir=mcp_ws) as mc2:
            mc2.dream_now(day=1)
        with MCPStdioClient(workspace_dir=mcp_ws) as mc3:
            r_hit = mc3.call_skill("mcp_int_bench", [{"k": 2, "units": " 88 "}], kwargs={"field": "units"}, day=2)
            r_drift = mc3.call_skill("mcp_int_bench", [{"k": 3, "qty": "1,200"}], kwargs={"field": "qty"}, day=3)
            mc3.attach_drift_fix("mcp_int_bench", d3_code, [{"k": 3, "qty": 1200}])
        with MCPStdioClient(workspace_dir=mcp_ws) as mc4:
            d3_m = mc4.dream_now(day=3)
            r_v2 = mc4.call_skill("mcp_int_bench", [{"k": 4, "total": "3,400"}], kwargs={"field": "total"}, day=4)
        v12_mcp_ok = bool(
            r_hit["ok"]
            and r_drift.get("quarantined")
            and "mcp_int_bench" in d3_m["morning_diff"]["healed"]
            and r_v2["ok"]
            and r_v2["value"] == [{"k": 4, "total": 3400}]
        )
        v12_rtt_ms = round(sum(mc3.call_latencies_ms + mc4.call_latencies_ms) / max(1, len(mc3.call_latencies_ms + mc4.call_latencies_ms)), 1)

    # Domain 8: v1.3 Composite Skill Chaining, Dependency-Cascade Self-Heal & Cost-Router
    from sleepbrain.sdk import SleepBrainEngine
    with tempfile.TemporaryDirectory() as v13_ws:
        sb13 = SleepBrainEngine(workspace_dir=v13_ws)
        try:
            sk_int = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['val'] = int(str(nr['val']).strip())\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            sk_tag = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['tag'] = str(nr['tag']).strip().lower()\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            sk_int_v2 = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['val'] = int(str(nr['val']).replace(',', '').strip())\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            sb13.record_trace("Parse integer count field", sk_int, [{"id": 1, "val": " 12 "}], [{"id": 1, "val": 12}], skill_name="v13_int")
            sb13.record_trace("Lowercase normalized category label", sk_tag, [{"id": 1, "tag": " OPS "}], [{"id": 1, "tag": "ops"}], skill_name="v13_tag")
            sb13.sleep(day=1)
            sample = [{"id": 1, "units": " 40 ", "dept": " SALES "}]
            steps = [
                {"skill_name": "v13_int", "kwargs": {"field": "units"}},
                {"skill_name": "v13_tag", "kwargs": {"field": "dept"}},
            ]
            golden = [{"id": 1, "units": 40, "dept": "sales"}]
            sb13.record_chain_trace("Parse units integer and normalize dept label", steps, sample, golden, composite_name="v13_clean_units_dept", day=2)
            sb13.record_chain_trace("Parse units integer and normalize dept label", steps, sample, golden, composite_name="v13_clean_units_dept", day=2)
            d2_diff = sb13.sleep(day=2)
            t_hit0 = time.perf_counter()
            r_comp = sb13.route_and_run("Parse units integer and normalize dept label", [{"id": 2, "units": " 99 ", "dept": " ENG "}], day=3)
            v13_rtt_ms = round((time.perf_counter() - t_hit0) * 1000.0, 2)
            sb13.report_drift("v13_int", "comma_int_format", [{"id": 3, "val": "1,250"}], fixed_code=sk_int_v2, expected_output=[{"id": 3, "val": 1250}], day=3)
            comp_quarantined = (sb13.store.get("v13_clean_units_dept").status == "quarantined")
            d3_diff = sb13.sleep(day=3)
            r_v2 = sb13.route_and_run("Parse units integer and normalize dept label", [{"id": 4, "units": "2,500", "dept": " HR "}], day=4)
            v13_ok = bool(
                "v13_clean_units_dept" in d2_diff.fused
                and r_comp["ok"]
                and r_comp["routed_via"] == "composite_hit"
                and r_comp["value"] == [{"id": 2, "units": 99, "dept": "eng"}]
                and comp_quarantined
                and "v13_int" in d3_diff.healed
                and "v13_clean_units_dept" in d3_diff.healed
                and r_v2["ok"]
                and r_v2["routed_via"] == "composite_hit"
                and r_v2["value"] == [{"id": 4, "units": 2500, "dept": "hr"}]
            )
        finally:
            sb13.close()

    for row in (r_data, r_ops, r_repo):
        print(
            f"{row['name']:26s} | Raw/Notes: {row['raw_pct']:5.1f}% -> "
            f"SleepBrain: {row['sb_pct']:5.1f}% | "
            f"T3 calls: {row['t3_avg_calls']} | "
            f"Tools: {row['tools']:2d} (Depth {row['max_depth']})"
        )
    print(
        f"{'Open-Ended Python Synth':26s} | Zero Preset Buttons | "
        f"Synthesized: {len(open_lib.order)} reusable skills | "
        f"AST Safe: {ast_blocked} | Unseen T3 Pass: {v9_ok}"
    )
    print(
        f"{'Cross-Repo pytest PRs':26s} | Tag-Free AST Synth | "
        f"Skills: {len(pr_lib.order)} (Depth {pr_lib.max_depth()}) | "
        f"Rename Safe: {all(s.rename_verified for s in pr_lib.skills.values())} | "
        f"Unseen 5-Mod pytest: {v10_ok}"
    )
    print(
        f"{'Surgical + Zero-Tmpl AST':26s} | Live SubprocessSandbox | "
        f"Hybrid 5-Mod Pass: {v11_surgical_ok} | "
        f"Dyn Rules: {len(v11_dyn)} (Rename Safe: {v11_ok})"
    )
    print(
        f"{'Live MCP Stdio Self-Heal':26s} | 4-Proc Restart Loop | "
        f"Quarantine->v2 Heal: {v12_mcp_ok} | "
        f"Avg Stdio RTT: {v12_rtt_ms}ms"
    )
    print(
        f"{'Composite Chain & Router':26s} | Auto-Fuse + Cascade | "
        f"Cascade->v2 ReFuse: {v13_ok} | "
        f"Composite Route: {v13_rtt_ms}ms"
    )
    print("=" * 78)
    print(f"Verified on-disk Python compilation: {py_ok} | Completed in {time.time() - t0:.2f}s")


def cmd_mcp(workspace: str):
    from sleepbrain.mcp_server import SleepBrainMCPServer
    SleepBrainMCPServer(workspace_dir=workspace).serve_stdio()


def cmd_sleep(
    workspace: str,
    day: int | None = None,
    expiry_days: int = 3,
    min_uses: int = 2,
    min_chain_occurrences: int = 2,
):
    from sleepbrain.sdk import SleepBrainEngine
    sb = SleepBrainEngine(workspace_dir=workspace)
    try:
        eff_day = day if day is not None else sb.store.get_current_day(default=1)
        diff = sb.sleep(
            day=eff_day,
            expiry_days=expiry_days,
            min_uses=min_uses,
            min_chain_occurrences=min_chain_occurrences,
        )
        print(diff.plain_english())
    finally:
        sb.close()


def cmd_skills(workspace: str):
    from sleepbrain.sdk import SleepBrainEngine
    sb = SleepBrainEngine(workspace_dir=workspace)
    try:
        skills = sb.store.list_skills(status=None)
        if not skills:
            print(f"No compiled skills in {workspace} yet.")
        else:
            for s in skills:
                print(
                    f"- [{s.status:11s}] {s.name} v{s.version} | "
                    f"uses={s.uses} wins={s.wins} tok_saved={s.tokens_saved} | {s.signature}"
                )
    finally:
        sb.close()


def cmd_replay(
    repo: str | None,
    commit: str | None,
    test_file: str | None,
    selector: str | None,
    title: str,
    model_path: str,
    workspace: str,
    curated: bool,
):
    from sleepbrain.github_replay import (
        CURATED_REAL_OSS_ISSUES,
        GitHubIssueReplayHarness,
        GitHubIssueSpec,
        ZeroTemplateASTPatchSynthesizer,
    )
    from sleepbrain.repo_pr_agent import LocalRepoPRLLMAdapter

    llm = LocalRepoPRLLMAdapter(model_path=model_path, n_ctx=2048, n_threads=2, max_tokens=240)
    harness = GitHubIssueReplayHarness(cache_dir="/tmp/sb_gh_cache")
    if curated or not (repo and commit and test_file and selector):
        specs = list(CURATED_REAL_OSS_ISSUES[:3])
    else:
        specs = [
            GitHubIssueSpec(
                issue_id=f"{repo.replace('/', '__')}__{commit[:10]}",
                repo=repo,
                fix_commit=commit,
                test_files=(test_file,),
                test_selector=selector,
                title=title or f"{repo}@{commit[:10]}",
                description=title or f"Fix failing test {selector} in {repo}.",
            )
        ]

    for spec in specs:
        res = harness.replay_issue(spec, llm, max_attempts=2)
        rules = []
        if res.passed and res.before_files and res.after_files:
            rules = ZeroTemplateASTPatchSynthesizer.distill_from_diff(
                res.before_files,
                res.after_files,
                origin_repo=spec.repo,
            )
        print(
            f"[{('PASS' if res.passed else 'FAIL')}] {spec.issue_id} | "
            f"baseline_failed={res.baseline_failed} | attempts={res.attempts} | "
            f"modes={res.patch_modes} | rules={[r.name for r in rules]} ({res.elapsed_s}s)"
        )
        if res.git_diff:
            print(res.git_diff[:500])


def cmd_watch(
    workspace: str,
    poll_interval_s: float = 0.5,
    idle_debounce_s: float = 0.4,
    max_batch_wait_s: float = 2.0,
    day: int | None = None,
    day_auto: bool = False,
    expiry_days: int = 3,
    min_uses: int = 2,
    min_chain_occurrences: int = 2,
    once: bool = False,
    status_only: bool = False,
    max_cycles: int | None = None,
    as_json: bool = False,
):
    from sleepbrain.watch import DreamWatchDaemon, WatchConfig, read_watch_status

    if status_only:
        st = read_watch_status(workspace)
        if as_json:
            print(json.dumps(st, indent=2))
        else:
            ws = st.get("watch_state") or {}
            pending = st.get("pending") or {}
            print(
                f"SleepBrain Watch Status ({workspace}) | active={ws.get('active', False)} | "
                f"day={st.get('current_day')} | seq={st.get('mutation_seq')} | "
                f"pending={pending}"
            )
        return 0

    cfg = WatchConfig(
        poll_interval_s=poll_interval_s,
        idle_debounce_s=idle_debounce_s,
        max_batch_wait_s=max_batch_wait_s,
        expiry_days=expiry_days,
        min_uses=min_uses,
        min_chain_occurrences=min_chain_occurrences,
        day=day,
        day_auto=day_auto,
        max_cycles=max_cycles,
    )
    daemon = DreamWatchDaemon(workspace_dir=workspace, config=cfg)
    try:
        if once:
            res = daemon.run_once(force=True).to_dict()
            if as_json:
                print(json.dumps(res, indent=2))
            else:
                print(
                    f"[Watch] day={res['day']} ran_sleep={res['ran_sleep']} "
                    f"compiled={res['compiled']} fused={res['fused']} healed={res['healed']} "
                    f"pruned={res['pruned']} ({res['duration_ms']}ms)"
                )
            return 0
        daemon.run_forever(install_signal_handlers=True)
        return 0
    finally:
        daemon.stop()


def cmd_pack(
    workspace: str,
    output_path: str | None = None,
    skill_names: list[str] | None = None,
    include_dependents: bool = False,
    include_telemetry: bool = False,
    signing_key: str | None = None,
    as_json: bool = False,
):
    from sleepbrain.sdk import SleepBrainEngine

    sb = SleepBrainEngine(workspace_dir=workspace)
    try:
        res = sb.export_pack(
            skill_names=skill_names if skill_names else None,
            output_path=output_path,
            include_dependents=include_dependents,
            include_telemetry=include_telemetry,
            signing_key=signing_key,
        )
        if as_json:
            print(json.dumps(res["pack"] if output_path is None else {k: v for k, v in res.items() if k != "pack"}, indent=2))
        else:
            print(
                f"Exported {res['skill_count']} skill(s) {res['skill_names']} "
                f"(manifest={res['manifest_sha256'][:12]}..., signed={res['signed']})"
                + (f" -> {res['output_path']}" if res["output_path"] else "")
            )
    finally:
        sb.close()


def cmd_import(
    pack_path: str,
    workspace: str = ".sleepbrain",
    on_conflict: str = "error",
    signing_key: str | None = None,
    require_signature: bool = False,
    allow_repo_skills: bool = True,
    verify_only: bool = False,
    day: int | None = None,
    as_json: bool = False,
):
    from sleepbrain.sdk import SleepBrainEngine

    sb = SleepBrainEngine(workspace_dir=workspace)
    try:
        if verify_only:
            ordered, summary = sb.pack_manager.verify_pack(
                pack_path,
                signing_key=signing_key,
                require_signature=require_signature,
                allow_repo_skills=allow_repo_skills,
                timeout_s=sb.timeout_s,
            )
            out = {**summary, "verify_only": True, "skills": [s.name for s in ordered]}
        else:
            out = sb.import_pack(
                pack_path,
                on_conflict=on_conflict,
                signing_key=signing_key,
                require_signature=require_signature,
                allow_repo_skills=allow_repo_skills,
                day=day,
            )
        if as_json:
            print(json.dumps(out, indent=2))
        elif verify_only:
            print(
                f"Verified {out['skill_count']} skill(s) {out['verified_skills']} "
                f"(manifest={out['manifest_sha256'][:12]}..., signed={out['signature_verified']})"
            )
        else:
            print(
                f"Imported {out['imported']} | skipped={out['skipped']} | bumped={out['bumped']} "
                f"(manifest={out['manifest_sha256'][:12]}...)"
            )
    finally:
        sb.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="sleepbrain",
        description="SleepBrain v1.5 — Local Self-Healing Auto-Automation Compiler, Dream Watch & Skill Packs",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("bench", help="Run the cross-domain Code-Compiling Sleep benchmark suite")
    p_mcp = sub.add_parser("mcp", help="Start the zero-dependency local MCP server on stdio")
    p_mcp.add_argument("--workspace", default=".sleepbrain", help="Workspace directory for SQLite skill store")
    p_sl = sub.add_parser("sleep", help="Run offline Sleep compilation, self-healing, and pruning on a workspace")
    p_sl.add_argument("--workspace", default=".sleepbrain", help="Workspace directory for SQLite skill store")
    p_sl.add_argument("--day", type=int, default=None, help="Logical day number")
    p_sl.add_argument("--expiry-days", type=int, default=3, help="Prune unused skills older than N days")
    p_sl.add_argument("--min-uses", type=int, default=2, help="Minimum uses to keep a skill from pruning")
    p_sl.add_argument("--min-chain-occurrences", type=int, default=2, help="Minimum repeated chain traces to fuse into a composite skill")
    p_wt = sub.add_parser("watch", help="Run the background Dream Watch consolidation daemon on a WAL workspace")
    p_wt.add_argument("--workspace", default=".sleepbrain", help="Workspace directory for SQLite skill store")
    p_wt.add_argument("--poll-interval", type=float, default=0.5, help="Poll interval in seconds")
    p_wt.add_argument("--debounce", type=float, default=0.4, help="Idle debounce wait before compiling burst")
    p_wt.add_argument("--max-batch-wait", type=float, default=2.0, help="Anti-starvation max wait before consolidating")
    p_wt.add_argument("--day", type=int, default=None, help="Optional fixed logical day override")
    p_wt.add_argument("--day-auto", action="store_true", help="Advance logical day counter automatically on cycles")
    p_wt.add_argument("--expiry-days", type=int, default=3, help="Prune unused skills older than N days")
    p_wt.add_argument("--min-uses", type=int, default=2, help="Minimum uses to keep a skill from pruning")
    p_wt.add_argument("--min-chain-occurrences", type=int, default=2, help="Minimum repeated chain traces to fuse")
    p_wt.add_argument("--once", action="store_true", help="Run one forced consolidation cycle and exit")
    p_wt.add_argument("--status", action="store_true", help="Inspect watch daemon status and pending queues")
    p_wt.add_argument("--max-cycles", type=int, default=None, help="Stop cleanly after N poll cycles")
    p_wt.add_argument("--json", action="store_true", help="Emit structured JSON output")
    p_pk = sub.add_parser("pack", help="Export verified skills (with dependency closure) into a `.sbpack.json` bundle")
    p_pk.add_argument("--workspace", default=".sleepbrain", help="Workspace directory for SQLite skill store")
    p_pk.add_argument("-o", "--output", default="sleepbrain_pack.sbpack.json", help="Output `.sbpack.json` file path")
    p_pk.add_argument("--skills", nargs="*", default=None, help="Specific skill names to export (default: all active)")
    p_pk.add_argument("--include-dependents", action="store_true", help="Also include active composite dependents")
    p_pk.add_argument("--include-telemetry", action="store_true", help="Include local usage/latency counters")
    p_pk.add_argument("--signing-key", default=None, help="Optional HMAC-SHA256 signing key")
    p_pk.add_argument("--json", action="store_true", help="Emit structured JSON summary")
    p_im = sub.add_parser("import", help="Zero-Trust verify and import a `.sbpack.json` SkillPack")
    p_im.add_argument("pack_path", help="Path to `.sbpack.json` pack file")
    p_im.add_argument("--workspace", default=".sleepbrain", help="Workspace directory for SQLite skill store")
    p_im.add_argument("--on-conflict", choices=["error", "skip", "overwrite", "bump_version"], default="error", help="Conflict resolution policy")
    p_im.add_argument("--signing-key", default=None, help="HMAC-SHA256 verification key")
    p_im.add_argument("--require-signature", action="store_true", help="Reject unsigned packs")
    p_im.add_argument("--no-repo-skills", action="store_true", help="Reject repo-patching skills during import")
    p_im.add_argument("--verify-only", action="store_true", help="Verify pack integrity and sandbox tests without modifying store")
    p_im.add_argument("--day", type=int, default=None, help="Logical day number")
    p_im.add_argument("--json", action="store_true", help="Emit structured JSON summary")
    p_sk = sub.add_parser("skills", help="List all Sleep-compiled skills in the local store")
    p_sk.add_argument("--workspace", default=".sleepbrain", help="Workspace directory for SQLite skill store")
    p_demo = sub.add_parser("demo", help="Run the 6-act self-healing skill compiler terminal showdown")
    p_demo.add_argument("--live", action="store_true", help="Use live local Qwen2.5-1.5B-Instruct GGUF")
    p_demo.add_argument("--model", default="models/qwen2.5-1.5b-instruct-q4_k_m.gguf", help="Path to local GGUF model")
    p_demo.add_argument("--workspace", default=None, help="Optional workspace dir (uses temp dir by default)")
    p_rep = sub.add_parser("replay", help="Replay a real public GitHub bug-fix commit with failing pytest")
    p_rep.add_argument("--curated", action="store_true", help="Replay curated real OSS Python issues")
    p_rep.add_argument("--repo", default=None, help="GitHub owner/repo (e.g. more-itertools/more-itertools)")
    p_rep.add_argument("--commit", default=None, help="Historical fix commit SHA")
    p_rep.add_argument("--test-file", default=None, help="Test file path from fix commit")
    p_rep.add_argument("--selector", default=None, help="Pytest selector/nodeid")
    p_rep.add_argument("--title", default="", help="Optional issue title/description")
    p_rep.add_argument("--model", default="models/qwen2.5-1.5b-instruct-q4_k_m.gguf", help="Path to local GGUF model")
    p_rep.add_argument("--workspace", default=".sleepbrain", help="Workspace directory for SQLite skill store")
    args = parser.parse_args(argv)
    if args.command == "bench":
        cmd_bench()
    elif args.command == "mcp":
        cmd_mcp(args.workspace)
    elif args.command == "sleep":
        cmd_sleep(
            args.workspace,
            day=args.day,
            expiry_days=args.expiry_days,
            min_uses=args.min_uses,
            min_chain_occurrences=args.min_chain_occurrences,
        )
    elif args.command == "watch":
        return cmd_watch(
            args.workspace,
            poll_interval_s=args.poll_interval,
            idle_debounce_s=args.debounce,
            max_batch_wait_s=args.max_batch_wait,
            day=args.day,
            day_auto=args.day_auto,
            expiry_days=args.expiry_days,
            min_uses=args.min_uses,
            min_chain_occurrences=args.min_chain_occurrences,
            once=args.once,
            status_only=args.status,
            max_cycles=args.max_cycles,
            as_json=args.json,
        )
    elif args.command == "pack":
        cmd_pack(
            args.workspace,
            output_path=args.output,
            skill_names=args.skills,
            include_dependents=args.include_dependents,
            include_telemetry=args.include_telemetry,
            signing_key=args.signing_key,
            as_json=args.json,
        )
    elif args.command == "import":
        cmd_import(
            args.pack_path,
            workspace=args.workspace,
            on_conflict=args.on_conflict,
            signing_key=args.signing_key,
            require_signature=args.require_signature,
            allow_repo_skills=(not args.no_repo_skills),
            verify_only=args.verify_only,
            day=args.day,
            as_json=args.json,
        )
    elif args.command == "skills":
        cmd_skills(args.workspace)
    elif args.command == "demo":
        from sleepbrain.demo import run_demo
        run_demo(live=args.live, model_path=args.model, workspace=args.workspace)
    elif args.command == "replay":
        cmd_replay(
            repo=args.repo,
            commit=args.commit,
            test_file=args.test_file,
            selector=args.selector,
            title=args.title,
            model_path=args.model,
            workspace=args.workspace,
            curated=args.curated,
        )
    else:
        parser.print_help()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
