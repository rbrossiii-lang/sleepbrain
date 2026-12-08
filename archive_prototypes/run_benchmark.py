"""
Run the 30-World Unfamiliar-Environment Continual Learning Benchmark.

Compares:
  1. EagerAgent      (unconstrained rule commitment, no sleep consolidation)
  2. EpistemicAgent  (uncommitted exploration + falsification gate, no sleep)
  3. WakeSleepAgent  (epistemic gate + offline Sleep Consolidation library)
"""

import numpy as np
from env_worlds import generate_world_suite, UnfamiliarWorld
from agents import EagerAgent, EpistemicAgent, WakeSleepAgent


def summarize(name, results):
    n = len(results)
    wins = sum(r.won for r in results)
    steps_all = [r.steps for r in results]
    steps_win = [r.steps for r in results if r.won]
    false_tot = sum(r.false_rules_committed for r in results)
    early = [r.steps for r in results[:9]]
    mid = [r.steps for r in results[9:21]]
    late = [r.steps for r in results[21:]]
    print(
        f"{name:18s} | Win: {100*wins/n:5.1f}% ({wins:2d}/{n}) | "
        f"MeanSteps: {np.mean(steps_all):5.1f} (early:{np.mean(early):4.1f}, mid:{np.mean(mid):4.1f}, late:{np.mean(late):4.1f}) | "
        f"FalseRules(wm_wrong): {false_tot:3d} ({false_tot/n:.2f}/world)"
    )


def main():
    suite = generate_world_suite(n_worlds=30, seed=42)
    print(f"Generated {len(suite)} unfamiliar worlds (randomized symbols, distractors, 1–3 compositional mechanisms).\n")

    eager = EagerAgent(max_steps=160)
    epistemic = EpistemicAgent(max_steps=160)
    wakesleep = WakeSleepAgent(max_steps=160)

    res_eager = [eager.solve_world(UnfamiliarWorld(spec)) for spec in suite]
    res_epist = [epistemic.solve_world(UnfamiliarWorld(spec)) for spec in suite]
    res_ws = [wakesleep.solve_world(UnfamiliarWorld(spec)) for spec in suite]

    print("=== 30-WORLD CONTINUAL LEARNING BENCHMARK RESULTS ===")
    summarize("EagerAgent", res_eager)
    summarize("EpistemicAgent", res_epist)
    summarize("WakeSleepAgent", res_ws)

    # Compute percentage action reduction on compositional worlds (Worlds 10..30)
    e_comp = np.mean([r.steps for r in res_eager[9:]])
    ep_comp = np.mean([r.steps for r in res_epist[9:]])
    ws_comp = np.mean([r.steps for r in res_ws[9:]])
    print("\n--- COMPOSITIONAL TRANSFER (Worlds 10–30: unseen 2- and 3-mechanism combinations) ---")
    print(f"  Eager -> Epistemic  : {e_comp:.1f} -> {ep_comp:.1f} steps ({100*(e_comp-ep_comp)/e_comp:+.1f}% fewer actions)")
    print(f"  Epistemic -> WakeSleep: {ep_comp:.1f} -> {ws_comp:.1f} steps ({100*(ep_comp-ws_comp)/ep_comp:+.1f}% fewer actions via Sleep library)")
    print(f"  Eager -> WakeSleep  : {e_comp:.1f} -> {ws_comp:.1f} steps ({100*(e_comp-ws_comp)/e_comp:+.1f}% total reduction)")

    print("\n--- WAKE-SLEEP SELF-DISCOVERED COGNITIVE LIBRARY (after World 30) ---")
    for schema, count in sorted(wakesleep.cognitive_library.items(), key=lambda x: -x[1]):
        print(f"  {schema:32s}: consolidated across {count:2d} worlds")


if __name__ == "__main__":
    main()
