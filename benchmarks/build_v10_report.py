"""
SleepBrain v1.0.0 (Day 4): Self-Contained Interactive Proof Report Builder.

Reads REAL measured data strictly from `benchmarks/v10_results.json` (fails loudly
if missing!) and generates a zero-CDN, offline-safe, plain-English HTML report
(`sleepbrain_v10_proof.html`).
"""

import json
import os
import sys


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>SleepBrain v1.0.0 — 4-Baseline Live Sequential Proof</title>
<style>
  :root {
    --bg: #0f1117; --card: #171b24; --border: #2a3142;
    --fg: #eef2ff; --muted: #9aa5be; --accent: #60a5fa;
    --green: #34d399; --amber: #fbbf24; --red: #f87171; --purple: #a78bfa;
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f8fafc; --card: #ffffff; --border: #e2e8f0;
      --fg: #0f172a; --muted: #475569; --accent: #2563eb;
      --green: #059669; --amber: #d97706; --red: #dc2626; --purple: #7c3aed;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 20px; background: var(--bg); color: var(--fg); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; font-size: 14px; line-height: 1.5; }
  .wrap { max-width: 1020px; margin: 0 auto; display: flex; flex-direction: column; gap: 18px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }
  h1 { margin: 0 0 6px; font-size: 24px; }
  h2 { margin: 0 0 8px; font-size: 16px; }
  .muted { color: var(--muted); font-size: 12px; }
  .pill { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; border: 1px solid var(--border); background: var(--bg); color: var(--accent); margin-right: 6px; }
  .grid4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }
  .kpi-val { font-size: 24px; font-weight: 700; margin-top: 4px; }
  .green { color: var(--green); } .amber { color: var(--amber); } .red { color: var(--red); } .accent { color: var(--accent); }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; }
  .bar-wrap { width: 100%; height: 10px; background: var(--bg); border: 1px solid var(--border); border-radius: 999px; overflow: hidden; margin-top: 4px; }
  .bar { height: 100%; border-radius: 999px; }
  .tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
  button { cursor: pointer; padding: 6px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--bg); color: var(--fg); font-size: 12px; font-weight: 600; }
  button.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  pre { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 12px; overflow-x: auto; font-size: 12px; line-height: 1.45; margin: 0; }
  .badge-warn { display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 11px; background: rgba(251,191,36,0.15); color: var(--amber); border: 1px solid var(--amber); }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <div style="margin-bottom:8px;">
      <span class="pill">SleepBrain v1.0.0</span>
      <span class="pill" id="hw-pill"></span>
      <span class="pill" id="time-pill"></span>
    </div>
    <h1>Self-Healing Code Compilation vs. Written Notes &amp; Frozen Skills</h1>
    <div class="muted" id="subtitle"></div>
  </div>

  <div class="grid4" id="kpi-grid"></div>

  <div class="card">
    <h2>1. Pass Rate Across 3 Days + Post-Heal Wave</h2>
    <div class="muted" style="margin-bottom:10px;">All 4 systems start from the exact same Day 1 Cold Start (<code>epoch1_shared_cold_start: true</code>), face brand-new column names on Day 2, hit deliberate format drift on Day 3, and run fresh drifted tasks after SleepBrain heals overnight.</div>
    <div style="overflow-x:auto;"><table id="epoch-table"></table></div>
  </div>

  <div class="card">
    <h2>2. Measured Local Efficiency &amp; Modeled Cloud Equivalent</h2>
    <div class="tabs">
      <button id="btn-tok" class="active" onclick="setMetricView('tokens')">Measured Local Tokens</button>
      <button id="btn-ms" onclick="setMetricView('ms')">Measured Speed (ms/task)</button>
      <button id="btn-cloud" onclick="setMetricView('cloud')">Modeled Cloud Cost (Projection)</button>
    </div>
    <div id="metric-view"></div>
  </div>

  <div class="card" id="drift-card"></div>

  <div class="card">
    <h2>4. Real Auto-Written Python Tools &amp; Morning Diff</h2>
    <div id="morning-diff" style="margin-bottom:12px;"></div>
    <div class="tabs" id="skill-tabs"></div>
    <pre id="skill-code"></pre>
  </div>
</div>

<script>
const DATA = __V10_JSON__;
const LABELS = {
  raw_qwen: "AI Alone (No Memory)",
  text_dreaming: "Written Notes Only",
  frozen_skills: "Fixed Skills (No Self-Healing)",
  sleepbrain_v1: "SleepBrain v1.0 (Self-Healing)"
};
const COLORS = {
  raw_qwen: "var(--red)",
  text_dreaming: "var(--amber)",
  frozen_skills: "var(--purple)",
  sleepbrain_v1: "var(--green)"
};

document.getElementById("hw-pill").textContent = DATA.meta.hardware;
document.getElementById("time-pill").textContent = "Live Run: " + DATA.meta.total_runtime_s + "s ($0.00 actual spend)";
document.getElementById("subtitle").textContent = "Model: " + DATA.meta.model + " • Zero cloud APIs • Zero oracle leakage • Deterministic sandbox verification.";

const sb = DATA.baselines.sleepbrain_v1;
const raw = DATA.baselines.raw_qwen;
const notes = DATA.baselines.text_dreaming;
const frz = DATA.baselines.frozen_skills;

document.getElementById("kpi-grid").innerHTML = `
  <div class="card"><div class="muted">Overall Pass Rate</div><div class="kpi-val green">${sb.totals.pass_rate_pct}%</div><div class="muted">vs ${raw.totals.pass_rate_pct}% AI Alone / ${notes.totals.pass_rate_pct}% Notes</div></div>
  <div class="card"><div class="muted">Post-Heal Wave (Day 3B)</div><div class="kpi-val green">${sb.epochs.epoch3b.pass_rate_pct}%</div><div class="muted">vs ${frz.epochs.epoch3b.pass_rate_pct}% Fixed Skills</div></div>
  <div class="card"><div class="muted">Measured Token Reduction</div><div class="kpi-val accent">${sb.vs_raw.token_reduction_pct}%</div><div class="muted">${sb.totals.total_tokens} vs ${raw.totals.total_tokens} local tokens</div></div>
  <div class="card"><div class="muted">Measured Speedup vs Raw</div><div class="kpi-val accent">${sb.vs_raw.latency_speedup_x}×</div><div class="muted">${sb.totals.skill_hits} fast deterministic skill hits</div></div>
`;

let tHtml = `<thead><tr><th>System</th><th>Day 1: Cold Start</th><th>Day 2: New Schemas</th><th>Day 3: Format Drift</th><th>Day 3B: Post-Heal</th><th>Total Pass</th></tr></thead><tbody>`;
for (const key of ["raw_qwen", "text_dreaming", "frozen_skills", "sleepbrain_v1"]) {
  const b = DATA.baselines[key];
  tHtml += `<tr>
    <td style="font-weight:600;color:${COLORS[key]}">${LABELS[key]}</td>
    <td>${b.epochs.epoch1.tasks_passed}/${b.epochs.epoch1.tasks_total} (${b.epochs.epoch1.pass_rate_pct}%)</td>
    <td>${b.epochs.epoch2.tasks_passed}/${b.epochs.epoch2.tasks_total} (${b.epochs.epoch2.pass_rate_pct}%)</td>
    <td>${b.epochs.epoch3.tasks_passed}/${b.epochs.epoch3.tasks_total} (${b.epochs.epoch3.pass_rate_pct}%)</td>
    <td>${b.epochs.epoch3b.tasks_passed}/${b.epochs.epoch3b.tasks_total} (${b.epochs.epoch3b.pass_rate_pct}%)</td>
    <td style="font-weight:700">${b.totals.tasks_passed}/${b.totals.tasks_total} (${b.totals.pass_rate_pct}%)</td>
  </tr>`;
}
tHtml += "</tbody>";
document.getElementById("epoch-table").innerHTML = tHtml;

function setMetricView(mode) {
  ["tok", "ms", "cloud"].forEach(k => document.getElementById("btn-" + k).classList.remove("active"));
  document.getElementById("btn-" + (mode === "tokens" ? "tok" : mode)).classList.add("active");
  const el = document.getElementById("metric-view");
  if (mode === "tokens" || mode === "ms") {
    const field = mode === "tokens" ? "total_tokens" : "avg_ms_per_task";
    const unit = mode === "tokens" ? " tokens" : " ms/task";
    const maxV = Math.max(...Object.values(DATA.baselines).map(b => b.totals[field]), 1);
    let html = "";
    for (const key of ["raw_qwen", "text_dreaming", "frozen_skills", "sleepbrain_v1"]) {
      const val = DATA.baselines[key].totals[field];
      const pct = Math.max(3, Math.round(val / maxV * 100));
      html += `<div style="margin-bottom:10px;">
        <div style="display:flex;justify-content:space-between;font-size:12px;">
          <span>${LABELS[key]}</span><span style="font-family:monospace;">${val}${unit}</span>
        </div>
        <div class="bar-wrap"><div class="bar" style="width:${pct}%;background:${COLORS[key]};"></div></div>
      </div>`;
    }
    el.innerHTML = html;
  } else {
    const mc = DATA.modeled_cloud_api;
    let html = `<div style="margin-bottom:10px;"><span class="badge-warn">MODELED PROJECTION ONLY — Not Measured API Spend</span><div class="muted" style="margin-top:4px;">${mc.disclaimer}</div></div>`;
    html += `<table><thead><tr><th>Cloud Model</th><th>AI Alone (1k steady-state)</th><th>Written Notes (1k)</th><th>SleepBrain v1.0 (1k)</th></tr></thead><tbody>`;
    for (const [m, perB] of Object.entries(mc.models)) {
      html += `<tr><td style="font-weight:600">${m}</td><td>$${perB.raw_qwen.steady_state_1k_tasks_usd}</td><td>$${perB.text_dreaming.steady_state_1k_tasks_usd}</td><td class="green" style="font-weight:700">$${perB.sleepbrain_v1.steady_state_1k_tasks_usd}</td></tr>`;
    }
    html += `</tbody></table>`;
    el.innerHTML = html;
  }
}
setMetricView("tokens");

const dc = DATA.artifacts.drift_case_showdown;
document.getElementById("drift-card").innerHTML = dc ? `
  <h2>3. Format-Change Survival Showdown (${dc.name})</h2>
  <div class="grid4" style="margin-top:8px;">
    <div class="card"><div class="muted">AI Alone</div><div style="font-weight:700;margin-top:4px;" class="${dc.raw_passed?'green':'red'}">${dc.raw_passed?'PASS':'FAIL'}</div></div>
    <div class="card"><div class="muted">Written Notes Only</div><div style="font-weight:700;margin-top:4px;" class="${dc.notes_passed?'green':'red'}">${dc.notes_passed?'PASS':'FAIL (stale notes)'}</div></div>
    <div class="card"><div class="muted">Fixed Skills</div><div style="font-weight:700;margin-top:4px;" class="${dc.frozen_passed?'green':'red'}">${dc.frozen_passed?'PASS':'CRASHED'}</div><div class="muted">${dc.frozen_error}</div></div>
    <div class="card"><div class="muted">SleepBrain v1.0</div><div style="font-weight:700;margin-top:4px;" class="${dc.sleepbrain_recovered?'green':'amber'}">QUARANTINED &rarr; ${dc.sleepbrain_recovered?'RECOVERED':'FALLBACK'}</div><div class="muted">${dc.sleepbrain_reason}</div></div>
  </div>
` : `<h2>3. Format-Change Survival</h2><div class="muted">No drift quarantine triggered in this run.</div>`;

const md2 = DATA.artifacts.morning_diffs.sleep_2;
document.getElementById("morning-diff").innerHTML = `<div class="muted"><strong>Sleep 2 Morning Diff:</strong> compiled=${JSON.stringify(md2.compiled)} | quarantined=${JSON.stringify(md2.quarantined)} | self-healed=${JSON.stringify(md2.healed)} | active=${md2.active_skills}</div>`;

const skills = DATA.artifacts.compiled_skills || [];
const tabEl = document.getElementById("skill-tabs");
const codeEl = document.getElementById("skill-code");
if (skills.length) {
  skills.forEach((s, idx) => {
    const b = document.createElement("button");
    b.textContent = `${s.name} (v${s.version}, ${s.status})`;
    if (idx === 0) b.className = "active";
    b.onclick = () => {
      Array.from(tabEl.children).forEach(x => x.classList.remove("active"));
      b.classList.add("active");
      codeEl.textContent = s.source_code;
    };
    tabEl.appendChild(b);
  });
  codeEl.textContent = skills[0].source_code;
} else {
  codeEl.textContent = "# No skills compiled in this run.";
}
</script>
</body>
</html>
"""


def build_report(
    results_path: str = "benchmarks/v10_results.json",
    out_paths: tuple = ("sleepbrain_v10_proof.html",),
):
    if not os.path.exists(results_path):
        raise FileNotFoundError(f"Required measured results file not found: {results_path}")
    with open(results_path) as f:
        data = json.load(f)
    for req_key in ("meta", "baselines", "modeled_cloud_api", "artifacts"):
        if req_key not in data:
            raise ValueError(f"Malformed v10_results.json: missing top-level key `{req_key}`")

    rendered = HTML_TEMPLATE.replace("__V10_JSON__", json.dumps(data))
    for p in out_paths:
        with open(p, "w") as f:
            f.write(rendered)
        print(f"Wrote interactive proof report -> {p}")


if __name__ == "__main__":
    targets = sys.argv[1:] if len(sys.argv) > 1 else ["sleepbrain_v10_proof.html"]
    build_report(out_paths=tuple(targets))
