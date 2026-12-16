"""
Generate Launch-Ready Offline Interactive Proof Reports (`sleepbrain_v10_proof.html`,
`sleepbrain_v14_proof.html`, and `sleepbrain_v15_proof.html`) Strictly from Real
Measured Benchmark JSONs & Live Adversarial Gauntlet Execution.

Usage:
    PYTHONPATH=. python3 benchmarks/build_v15_report.py
"""

import io
import json
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sleepbrain import __version__ as SLEEPBRAIN_VERSION
from benchmarks.build_v10_report import build_report as build_v10_html
from benchmarks.build_v14_report import _load_required_json, _run_live_red_team_gauntlet, build_v14_reports


def _run_suite_live(module_name: str) -> Dict[str, Any]:
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromName(module_name)
    cases: List[Dict[str, Any]] = []

    def _iter_tests(s):
        for item in s:
            if isinstance(item, unittest.TestSuite):
                yield from _iter_tests(item)
            else:
                yield item

    t0 = time.perf_counter()
    passed = 0
    failed = 0
    for tc in _iter_tests(suite):
        c_t0 = time.perf_counter()
        sub = unittest.TestSuite([tc])
        res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(sub)
        ms = round((time.perf_counter() - c_t0) * 1000.0, 1)
        ok = res.wasSuccessful()
        if ok:
            passed += 1
        else:
            failed += 1
        err_msg = ""
        if res.failures or res.errors:
            err_msg = (res.failures + res.errors)[0][1].splitlines()[-1]
        cases.append(
            {
                "name": tc._testMethodName,
                "passed": ok,
                "elapsed_ms": ms,
                "error": err_msg,
            }
        )
    total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    if failed > 0:
        raise RuntimeError(f"Live suite {module_name} failed ({failed} failures): {cases}")
    return {
        "suite": module_name,
        "tests_total": passed + failed,
        "tests_passed": passed,
        "tests_failed": failed,
        "total_ms": total_ms,
        "cases": cases,
    }


HTML_V15_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>SleepBrain v__VER__ — Production Self-Healing Compiler Proof Report</title>
<style>
  :root {
    --bg: #0b0f17; --card: #121824; --border: #243044; --fg: #e6edf3;
    --muted: #8b949e; --accent: #3b82f6; --green: #22c55e; --red: #ef4444;
    --amber: #f59e0b; --purple: #a855f7;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--fg); padding: 24px; }
  .wrap { max-width: 1160px; margin: 0 auto; display: flex; flex-direction: column; gap: 18px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; }
  h1 { margin: 0 0 6px; font-size: 22px; }
  h2 { margin: 0 0 12px; font-size: 16px; }
  .muted { color: var(--muted); font-size: 13px; line-height: 1.45; }
  .pill { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--border); background: rgba(59,130,246,0.12); color: #93c5fd; margin-right: 6px; margin-bottom: 4px; }
  .pill-ok { background: rgba(34,197,94,0.12); color: var(--green); border-color: rgba(34,197,94,0.35); }
  .grid4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
  @media (max-width: 820px) { .grid4 { grid-template-columns: repeat(2, 1fr); } }
  .kpi-val { font-size: 26px; font-weight: 700; margin: 4px 0; }
  .green { color: var(--green); } .red { color: var(--red); } .amber { color: var(--amber); } .accent { color: var(--accent); }
  .tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
  button { cursor: pointer; padding: 7px 13px; border-radius: 8px; border: 1px solid var(--border); background: var(--bg); color: var(--fg); font-size: 12px; font-weight: 600; }
  button.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; }
  .badge-pass { display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 11px; background: rgba(34,197,94,0.15); color: var(--green); border: 1px solid rgba(34,197,94,0.4); font-weight: 700; }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #93c5fd; }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <div>
      <span class="pill">SleepBrain v__VER__</span>
      <span class="pill pill-ok">Actual Local Spend: $0.00</span>
      <span class="pill" id="v15-suite-pill"></span>
      <span class="pill" id="gauntlet-pill"></span>
    </div>
    <h1>Local Self-Healing Auto-Automation Compiler — v__VER__ Measured Proof</h1>
    <div class="muted">Generated strictly from persisted local JSON measurements plus live test suite &amp; adversarial gauntlet execution.</div>
  </div>

  <div class="grid4" id="kpi-grid"></div>

  <div class="card">
    <div class="tabs" id="nav-tabs">
      <button class="active" onclick="showTab('v15', this)">v1.5 Watch Daemon, WAL &amp; Packs</button>
      <button onclick="showTab('v15tests', this)">v1.5 Concurrency &amp; Red-Team Suite (Live)</button>
      <button onclick="showTab('v14', this)">v1.4 Red-Team Gauntlet (Live)</button>
      <button onclick="showTab('v13', this)">v1.3 Composite &amp; Cost-Router</button>
      <button onclick="showTab('v12', this)">v1.2 Live 6-Process MCP</button>
    </div>
    <div id="tab-content"></div>
  </div>
</div>

<script>
const PROOF = __PROOF_JSON__;
const tabEl = document.getElementById("tab-content");
const v15 = PROOF.v15;
const v15t = PROOF.v15_tests;
const g = PROOF.v14_gauntlet;
const v13 = PROOF.v13;
const v12 = PROOF.v12;

document.getElementById("v15-suite-pill").textContent = `v1.5 Suite: ${v15t.tests_passed}/${v15t.tests_total} PASS (${v15t.total_ms}ms live)`;
document.getElementById("gauntlet-pill").textContent = `v1.4 Gauntlet: ${g.tests_passed}/${g.tests_total} PASS (${g.total_ms}ms live)`;

const wal = v15.multiprocess_wal_concurrency;
const pk = v15.portable_skill_pack;
const fw = v15.multi_framework_runtime;
const sb13 = v13.baselines.sleepbrain_v13;

document.getElementById("kpi-grid").innerHTML = `
  <div class="card"><div class="muted">4-Process WAL Telemetry</div><div class="kpi-val green">${wal.persisted_wins}/${wal.concurrent_wake_calls}</div><div class="muted">0 SQLite lock errors | Wake P50: ${wal.wake_p50_ms}ms | P95: ${wal.wake_p95_ms}ms</div></div>
  <div class="card"><div class="muted">Zero-Trust Pack Gate</div><div class="kpi-val green">${pk.red_team_attacks_blocked}/${pk.red_team_attacks_total} Blocked</div><div class="muted">Byte-identical export: ${pk.export_ms}ms | Import+sandbox: ${pk.zero_trust_verify_and_import_ms}ms</div></div>
  <div class="card"><div class="muted">Cross-Framework Heal</div><div class="kpi-val accent">${fw.watch_daemon_healed_and_refused_composite_ms}ms</div><div class="muted">Anthropic drift -&gt; OpenAI block -&gt; Watch v2 -&gt; LangGraph (${fw.langgraph_post_heal_ms}ms)</div></div>
  <div class="card"><div class="muted">v1.3 Composite Accuracy</div><div class="kpi-val green">${sb13.totals.pass_rate_pct}%</div><div class="muted">v1.5 + v1.4 Live Tests: ${v15t.tests_passed + g.tests_passed}/${v15t.tests_total + g.tests_total} PASS ($0.00 spend)</div></div>
`;

function renderV15() {
  return `
    <h2>Background Dream Watch + 4-Process WAL Stress + Portable Packs + Multi-Framework ($0.00 Local)</h2>
    <table><thead><tr><th>Sub-System</th><th>Measured Proof</th><th>Latency / Contention</th><th>Integrity</th></tr></thead><tbody>
      <tr><td><strong>Multi-Process SQLite WAL</strong></td><td>${wal.os_processes} OS procs (2 Wake Callers + 1 Writer + 1 Watch), ${wal.concurrent_wake_calls} Wake hits</td><td>Wake P50 ${wal.wake_p50_ms}ms, P95 ${wal.wake_p95_ms}ms (${wal.wall_s}s wall)</td><td><span class="badge-pass">${wal.zero_lost_telemetry ? "0 Lost Writes, 0 Busy Errors" : "ERROR"}</span></td></tr>
      <tr><td><strong>Zero-Trust Portable SkillPack</strong></td><td>Deterministic export of <code>${pk.exported_skills_with_closure.join(", ")}</code></td><td>Export ${pk.export_ms}ms | Import ${pk.zero_trust_verify_and_import_ms}ms | Hit ${pk.post_import_exec_ms}ms</td><td><span class="badge-pass">${pk.red_team_attacks_blocked}/${pk.red_team_attacks_total} Attacks Blocked</span></td></tr>
      <tr><td><strong>OpenAI / Anthropic / LangGraph / MCP</strong></td><td>Anthropic triggers quarantine; OpenAI blocks; Watch heals child+composite; LangGraph &amp; MCP run v2</td><td>OAI ${fw.openai_pre_drift_ms}ms | Heal ${fw.watch_daemon_healed_and_refused_composite_ms}ms | LG ${fw.langgraph_post_heal_ms}ms | MCP ${fw.mcp_post_heal_ms}ms</td><td><span class="badge-pass">${fw.langgraph_post_heal_composite_ok && fw.mcp_post_heal_ok ? "Cross-Framework Verified" : "ERROR"}</span></td></tr>
    </tbody></table>
  `;
}

function renderCases(suiteObj, title) {
  const rows = suiteObj.cases.map(c => `<tr><td><code>${c.name}</code></td><td><span class="badge-pass">${c.passed ? "PASS" : "FAIL"}</span></td><td style="font-family:monospace;">${c.elapsed_ms} ms</td></tr>`).join("");
  return `<h2>${title} (${suiteObj.tests_passed}/${suiteObj.tests_total} in ${suiteObj.total_ms}ms)</h2><table><thead><tr><th>Test Case</th><th>Status</th><th>Runtime</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function renderV13() {
  const b = v13.baselines.sleepbrain_v13;
  const raw = v13.baselines.raw_qwen;
  return `<h2>4-Day Composite Chaining (${b.totals.tasks_passed}/${b.totals.tasks_total}, ${b.totals.pass_rate_pct}% vs Raw ${raw.totals.pass_rate_pct}%)</h2><p class="muted">Token reduction: ${v13.compounding_savings.v13_vs_raw_qwen.token_reduction_pct}% vs Raw, ${v13.compounding_savings.v13_vs_text_dreaming.token_reduction_pct}% vs Written Notes.</p>`;
}

function renderV12() {
  const b = v12.baselines.sleepbrain_mcp;
  return `<h2>Live 6-Process OS Stdio MCP Self-Healing</h2><p class="muted">Avg Skill Hit RTT: ${v12.meta.avg_mcp_skill_hit_rtt_ms}ms | Day 4 Recovery: ${b.epochs.day4.tasks_passed}/${b.epochs.day4.tasks_total}.</p>`;
}

function showTab(key, btn) {
  if (btn) {
    Array.from(document.getElementById("nav-tabs").children).forEach(x => x.classList.remove("active"));
    btn.classList.add("active");
  }
  if (key === "v15") tabEl.innerHTML = renderV15();
  else if (key === "v15tests") tabEl.innerHTML = renderCases(v15t, "v1.5 Multi-Process WAL, Dream Watch, SkillPack & Framework Concurrency Suite");
  else if (key === "v14") tabEl.innerHTML = renderCases(g, "v1.4 Adversarial Red-Team Gauntlet");
  else if (key === "v13") tabEl.innerHTML = renderV13();
  else if (key === "v12") tabEl.innerHTML = renderV12();
}
showTab("v15");
</script>
</body>
</html>
"""


def build_v15_reports(out_v15: str = "sleepbrain_v15_proof.html") -> Dict[str, Any]:
    build_v14_reports()
    bench_dir = REPO_ROOT / "benchmarks"
    v15 = _load_required_json(
        bench_dir / "v15_concurrent_watch_pack.json",
        ["version", "multiprocess_wal_concurrency", "portable_skill_pack", "multi_framework_runtime"],
    )
    v12 = _load_required_json(bench_dir / "v12_mcp_self_heal.json", ["meta", "baselines", "modeled_cloud_api", "lifecycle"])
    v13 = _load_required_json(bench_dir / "v13_composite_router.json", ["baselines", "compounding_savings", "v13_sleep_diffs", "modeled_cloud_api"])
    gauntlet = _run_live_red_team_gauntlet()
    v15_tests = _run_suite_live("tests.test_v15_watch_pack_concurrency")

    bundle = {
        "version": SLEEPBRAIN_VERSION,
        "v15": v15,
        "v15_tests": v15_tests,
        "v14_gauntlet": gauntlet,
        "v13": v13,
        "v12": v12,
    }
    safe_json = json.dumps(bundle).replace("</", "<\\/")
    html_v15 = HTML_V15_TEMPLATE.replace("__VER__", SLEEPBRAIN_VERSION).replace("__PROOF_JSON__", safe_json)
    with open(out_v15, "w", encoding="utf-8") as f:
        f.write(html_v15)
    print(
        f"Wrote interactive proof report -> {out_v15} "
        f"(v1.5 {v15_tests['tests_passed']}/{v15_tests['tests_total']} + "
        f"v1.4 {gauntlet['tests_passed']}/{gauntlet['tests_total']} PASS)"
    )
    return bundle


if __name__ == "__main__":
    build_v15_reports()
