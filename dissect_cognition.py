"""
Dissect Human vs. Frontier AI World-Model Induction on ARC-AGI-3.

Compares matched human think-aloud trajectories against frontier LLM agents
(Direct, Schema, VISTA, OPINE-World, Provider Adapter) across:
1. Cognitive representation types (qualitative, abstraction, analogy, planning_with_partial_model)
2. Action purposes (open exploration vs. hypothesis testing vs. exploitation)
3. Mechanism recognition efficiency (exposure-to-recognition lag in actions)
4. Cross-level transfer patterns
5. Error types & belief-revision / recovery rates
"""

import glob
import json
import os
from collections import Counter, defaultdict
import numpy as np


def main():
    with open("data/metadata.jsonl") as f:
        meta = {r["trajectory_id"]: r for r in map(json.loads, f)}

    files = sorted(glob.glob("data/annotations/*.json"))
    print(f"Analyzing {len(files)} downloaded annotated trajectories...")

    groups = defaultdict(list)
    for fp in files:
        tid = os.path.basename(fp)[:-5]
        m = meta.get(tid)
        if not m:
            continue
        try:
            with open(fp) as f:
                d = json.load(f)
        except Exception:
            continue
        grp_name = "Human" if m["kind"] == "human" else f"Agent:{m.get('harness') or 'Unknown'}"
        groups[grp_name].append((m, d))
        if m["kind"] == "agent":
            groups["ALL_AGENTS"].append((m, d))

    print("\n=== 1. COGNITIVE REPRESENTATIONS (% of trajectories where observed) ===")
    rep_keys = ["qualitative", "abstraction", "planning_with_partial_model", "analogy"]
    header = f"{'Group':22s} {'N':>4s} {'Win%':>6s} {'MedAct':>7s} | " + " ".join(f"{k[:12]:>12s}" for k in rep_keys)
    print(header)
    print("-" * len(header))

    order = ["Human", "ALL_AGENTS"] + sorted(k for k in groups if k.startswith("Agent:"))
    for g in order:
        items = groups[g]
        if not items:
            continue
        n = len(items)
        wins = sum(1 for m, _ in items if m.get("state") == "WIN")
        med_act = int(np.median([m.get("actions", 0) for m, _ in items]))
        rep_pcts = []
        for rk in rep_keys:
            cnt = 0
            denom = 0
            for _, d in items:
                ap = d.get("action_purposes") or {}
                reps = ap.get("representations") or {}
                if rk in reps:
                    denom += 1
                    if reps[rk].get("status") == "observed":
                        cnt += 1
            pct = (100.0 * cnt / denom) if denom else 0.0
            rep_pcts.append(f"{pct:11.1f}%")
        print(f"{g:22s} {n:4d} {100*wins/n:5.1f}% {med_act:7d} | " + " ".join(rep_pcts))

    print("\n=== 2. ACTION PURPOSE DISTRIBUTION (% of annotated action steps) ===")
    for g in ["Human", "ALL_AGENTS"] + sorted(k for k in groups if k.startswith("Agent:")):
        items = groups[g]
        if not items:
            continue
        purp_steps = Counter()
        sub_steps = Counter()
        for _, d in items:
            ap = d.get("action_purposes") or {}
            for seg in ap.get("action_segments") or []:
                span = max(1, (seg.get("end", 0) - seg.get("start", 0) + 1))
                p = seg.get("purpose") or "unknown"
                purp_steps[p] += span
                if seg.get("information_subtype"):
                    sub_steps[seg["information_subtype"]] += span
        tot = sum(purp_steps.values()) or 1
        top_p = ", ".join(f"{k}:{100*v/tot:.1f}%" for k, v in purp_steps.most_common(4))
        tot_s = sum(sub_steps.values()) or 1
        top_s = ", ".join(f"{k}:{100*v/tot_s:.1f}%" for k, v in sub_steps.most_common(3))
        print(f"  {g:22s} | purposes=[{top_p}] | info_subtypes=[{top_s}]")

    print("\n=== 3. ERROR CATEGORIES & BELIEF REVISION ===")
    for g in ["Human", "ALL_AGENTS"] + sorted(k for k in groups if k.startswith("Agent:")):
        items = groups[g]
        if not items:
            continue
        cats = Counter()
        total_err_events = 0
        recovered = 0
        has_rec_field = 0
        for _, d in items:
            er = d.get("error_revision") or {}
            for ev in er.get("events") or []:
                total_err_events += 1
                cats[ev.get("category", "unknown")] += 1
                # Check common recovery indicators
                rec = ev.get("recovery") or ev.get("recovered") or ev.get("revision_status")
                if rec is not None:
                    has_rec_field += 1
                    if rec is True or (isinstance(rec, str) and rec.lower() in ("recovered", "revised", "yes", "corrected")) or (isinstance(rec, dict) and rec.get("status") in ("recovered", "revised", "corrected")):
                        recovered += 1
        per_traj = total_err_events / len(items)
        top_c = ", ".join(f"{k}:{v}" for k, v in cats.most_common(4))
        print(f"  {g:22s} | errs/traj={per_traj:4.1f} | top=[{top_c}]")

    print("\n=== 4. MECHANISM RECOGNITION EFFICIENCY (exposure -> recognition lag) ===")
    for g in ["Human", "ALL_AGENTS"]:
        items = groups[g]
        lags = []
        recognized = 0
        eligible = 0
        for _, d in items:
            for mech in d.get("mechanisms") or []:
                if (mech.get("eligibility") or {}).get("status") != "eligible":
                    continue
                eligible += 1
                exp = ((mech.get("availability") or {}).get("objective_first_exposure") or {}).get("absolute_action")
                rr = mech.get("recognition_review") or {}
                rec_act = rr.get("first_recognition_action") or rr.get("recognition_action") or (rr.get("recognition") or {}).get("absolute_action")
                if rr.get("status") in ("recognized", "confirmed", "observed") or rec_act is not None:
                    recognized += 1
                    if exp is not None and rec_act is not None and rec_act >= exp:
                        lags.append(rec_act - exp)
        med_lag = f"{np.median(lags):.1f}" if lags else "n/a"
        print(f"  {g:22s} | eligible_mechs={eligible:4d} | recognized={recognized:4d} ({100*recognized/max(1,eligible):.1f}%) | median_lag={med_lag} actions (n_lags={len(lags)})")


if __name__ == "__main__":
    main()
