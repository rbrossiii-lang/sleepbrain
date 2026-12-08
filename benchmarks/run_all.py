"""
Unified SleepBrain v4 Cross-Domain Benchmark (30 Unfamiliar Worlds):
  - Worlds  1..10: Mystery Control Panels (incl. 5 inverted-rule twists)
  - Worlds 11..20: Mystery Alchemy Labs   (multi-stage chemistry + cooling traps)
  - Worlds 21..30: Delayed Real-Number Reactors (smooth noisy peaks + 2-step lag)

Runs ONE SINGLE untouched `SleepBrain` instance continuously across all 30 worlds
and compares against starting fresh (`Stateless`, no Sleep memory).
"""

import numpy as np
from sleepbrain import (
    ControlPanelWorld,
    AlchemyLabWorld,
    DelayedReactorWorld,
    SleepBrain,
    SleepPlaybook,
)


def make_curriculum():
    return (
        [ControlPanelWorld(i, 100 + i * 13, inverted=(i >= 5)) for i in range(10)]
        + [AlchemyLabWorld(10 + i, 500 + i * 17) for i in range(10)]
        + [DelayedReactorWorld(20 + i, 1200 + i * 23) for i in range(10)]
    )


def main():
    stateless = SleepBrain(use_sleep=False, max_steps=80)
    playbook = SleepPlaybook()
    v4_brain = SleepBrain(playbook=playbook, use_sleep=True, max_steps=80)

    res_s = [stateless.solve(w) for w in make_curriculum()]
    res_v4 = [v4_brain.solve(w) for w in make_curriculum()]
    playbook.save("sleep_playbook_v4.json")

    print("=== SleepBrain v4: ONE UNIFIED BRAIN ACROSS ALL 3 UNFAMILIAR DOMAINS (30 WORLDS) ===\n")
    print(f"{'Domain':28s} | {'Stateless Win%':>14s} {'Steps':>6s} | {'SleepBrain v4 Win%':>18s} {'Steps':>6s} {'Speedup':>8s}")
    print("-" * 92)

    for label, slc in [
        ("1. Control Panels (10)", slice(0, 10)),
        ("2. Alchemy Labs (10)", slice(10, 20)),
        ("3. Delayed Reactors (10)", slice(20, 30)),
        ("ALL 30 CROSS-DOMAIN WORLDS", slice(0, 30)),
    ]:
        s_sub, v_sub = res_s[slc], res_v4[slc]
        sw = 100.0 * sum(r.won for r in s_sub) / len(s_sub)
        vw = 100.0 * sum(r.won for r in v_sub) / len(v_sub)
        ss = np.mean([r.steps for r in s_sub])
        vs = np.mean([r.steps for r in v_sub])
        spd = 100.0 * (ss - vs) / ss
        print(f"{label:28s} | {sw:13.1f}% {ss:6.1f} | {vw:17.1f}% {vs:6.1f} {spd:+7.1f}%")

    print(f"\n--- Persistent Playbook Saved (`sleep_playbook_v4.json`): {len(playbook.skills)} Skills ---")
    for sk, cnt in sorted(playbook.skills.items(), key=lambda x: -x[1]):
        print(f"  * {sk:24s} (verified across {cnt:2d} worlds)")


if __name__ == "__main__":
    main()
