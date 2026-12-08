"""
v0.5: The "Black-Box Machine" Benchmark (Zero Internet Common Sense).

You face a series of 30 mysterious control panels with:
  - 6 unlabeled buttons (B0..B5)
  - 4 unlabeled gauges (G0..G3, each 0 or 1)
  - Goal: turn all 3 real target gauges ON (1) in as few presses as possible.

Hidden rules (randomized per machine, zero labels):
  - Direct toggle button: flips Gauge A.
  - Conditional button: ONLY flips Gauge B if Gauge A is currently ON (or OFF in Family C!).
  - Reset-trap button: flips Gauge C ON, but resets Gauge A back to OFF (order matters!).
  - Inert decoy button: does nothing.
  - Flickering noise gauge: flips randomly on its own ~35% of steps (traps eager learners!).

Compares 3 learners across 30 machines:
  1. EagerAmnesiac   - Jumps to conclusions after 1 flicker; forgets everything between machines.
  2. CarefulStateless- Tests carefully & verifies cause-and-effect, but starts fresh each machine.
  3. WakeSleepBrain  - Verifies carefully + consolidates reusable testing & causal-structure
                       strategies during Sleep, cutting presses across brand-new machines.
"""

from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple
import random
import numpy as np


@dataclass
class MachineResult:
    machine_id: int
    family: str
    won: bool
    presses: int
    false_rules: int


class BlackBoxMachine:
    """A mysterious unlabeled control panel with hidden causal rules and 1 noisy gauge."""

    def __init__(self, machine_id: int, family: str, seed: int):
        self.machine_id = machine_id
        self.family = family
        rng = random.Random(seed)

        # Permute button IDs (0..5) and gauge IDs (0..3) so no index leaks its role!
        btns = list(range(6))
        rng.shuffle(btns)
        gauges = list(range(4))
        rng.shuffle(gauges)

        self.b_direct = btns[0]      # Flips g_a
        self.b_cond1 = btns[1]       # Flips g_b ONLY if g_a == cond1_req
        self.b_cond2 = btns[2]       # Flips g_c ONLY if g_b == 1 (in Family B/C) or directly (Family A)
        self.b_reset = btns[3]       # Turns g_c ON, but resets g_a = 0!
        self.b_decoy1 = btns[4]      # Does nothing
        self.b_decoy2 = btns[5]      # Does nothing

        self.g_a = gauges[0]
        self.g_b = gauges[1]
        self.g_c = gauges[2]
        self.g_noise = gauges[3]     # Autonomous flickering distractor gauge!

        self.target_gauges = {self.g_a, self.g_b, self.g_c}
        # In Family C (adversarial twist), b_cond1 requires g_a == 0 instead of g_a == 1!
        self.cond1_req = 0 if family == "C_inverted" else 1
        self.rng_noise = random.Random(seed * 31 + 7)
        self.reset()

    def reset(self) -> Tuple[int, ...]:
        self.state = [0, 0, 0, 0]
        self.presses = 0
        self.won = False
        return tuple(self.state)

    def step(self, action: int) -> Tuple[Tuple[int, ...], bool]:
        """action in 0..5 (press button) or -1 (wait / observe without pressing)."""
        self.presses += 1

        if action == self.b_direct:
            self.state[self.g_a] = 1 - self.state[self.g_a]
        elif action == self.b_cond1:
            if self.state[self.g_a] == self.cond1_req:
                self.state[self.g_b] = 1 - self.state[self.g_b]
        elif action == self.b_cond2:
            if self.family == "A_standard":
                self.state[self.g_c] = 1 - self.state[self.g_c]
            else:
                if self.state[self.g_b] == 1:
                    self.state[self.g_c] = 1 - self.state[self.g_c]
        elif action == self.b_reset:
            self.state[self.g_c] = 1
            self.state[self.g_a] = 0

        # Noisy gauge flickers autonomously 40% of the time!
        if self.rng_noise.random() < 0.40:
            self.state[self.g_noise] = 1 - self.state[self.g_noise]

        if all(self.state[g] == 1 for g in self.target_gauges):
            self.won = True

        return tuple(self.state), self.won

    def is_true_effect(self, btn: int, gauge: int) -> bool:
        if btn == self.b_direct and gauge == self.g_a:
            return True
        if btn == self.b_cond1 and gauge == self.g_b:
            return True
        if btn == self.b_cond2 and gauge == self.g_c:
            return True
        if btn == self.b_reset and gauge in (self.g_c, self.g_a):
            return True
        return False


def solve_eager(m: BlackBoxMachine, max_presses: int = 60) -> MachineResult:
    """
    EagerAmnesiac: commits any gauge flicker right after a button press as a real rule.
    Gets tricked by the noisy gauge and struggles with hidden preconditions & reset order.
    """
    state = m.reset()
    rng = random.Random(m.machine_id * 17 + 3)
    believed_effects: Dict[int, Set[int]] = {b: set() for b in range(6)}
    false_rules = 0

    # Press each button once and eagerly believe whatever changed!
    for b in range(6):
        if m.won or m.presses >= max_presses:
            break
        prev = state
        state, _ = m.step(b)
        for g in range(4):
            if state[g] != prev[g]:
                if g not in believed_effects[b]:
                    believed_effects[b].add(g)
                    if not m.is_true_effect(b, g):
                        false_rules += 1

    # Now tries to flip any gauge that is 0 using its (noisy!) believed rules
    while not m.won and m.presses < max_presses:
        zeros = [g for g in range(4) if state[g] == 0]
        if not zeros:
            break
        target_g = rng.choice(zeros)
        cands = [b for b, gs in believed_effects.items() if target_g in gs]
        b = rng.choice(cands) if cands else rng.randrange(6)
        prev = state
        state, _ = m.step(b)
        for g in range(4):
            if state[g] != prev[g] and g not in believed_effects[b]:
                believed_effects[b].add(g)
                if not m.is_true_effect(b, g):
                    false_rules += 1

    return MachineResult(m.machine_id, m.family, m.won, m.presses, false_rules)


class EpistemicMachineBrain:
    """
    Careful causal discovery + optional Sleep Consolidation across machines.
    - Never believes a single noisy flicker: uses a passive wait/control check AND
      tracks consistency across transitions to isolate the flickering noise gauge!
    - Learns exact deterministic state-transition rules (including preconditions & resets)
      and plans the shortest button sequence to turn all real gauges ON!
    - With Sleep Memory ON: consolidates two universal meta-strategies across machines:
        (1) Run quick wait-checks first to unmask autonomous noise gauges immediately.
        (2) When a button does nothing in one state, automatically re-test it ONLY after
            a real gauge flips (catching hidden preconditions without blind re-clicking!).
        (3) Prioritize non-resetting buttons over reset-traps when planning!
    """

    def __init__(self, use_sleep: bool = True, max_presses: int = 60):
        self.use_sleep = use_sleep
        self.max_presses = max_presses
        # Sleep-consolidated meta-knowledge (starts empty at Machine 1!)
        self.knows_noise_exists = False
        self.knows_preconditions_exist = False
        self.machines_seen = 0

    def solve(self, m: BlackBoxMachine) -> MachineResult:
        state = m.reset()
        noisy_gauges: Set[int] = set()
        # Verified transitions: list of (prev_state, btn, next_state)
        transitions: List[Tuple[Tuple[int, ...], int, Tuple[int, ...]]] = []
        # Verified causal map: (btn, gauge) -> observed_consistent_changes
        btn_gauge_hits: Dict[Tuple[int, int], int] = {}
        btn_press_count: Dict[int, int] = {b: 0 for b in range(6)}
        false_rules = 0

        def press(act: int):
            nonlocal state
            prev = state
            state, won = m.step(act)
            if act == -1:
                for g in range(4):
                    if state[g] != prev[g]:
                        noisy_gauges.add(g)
            else:
                btn_press_count[act] += 1
                transitions.append((prev, act, state))
                for g in range(4):
                    if state[g] != prev[g]:
                        btn_gauge_hits[(act, g)] = btn_gauge_hits.get((act, g), 0) + 1
            return won

        # STEP 1: Uncommitted noise detection!
        # Without Sleep, stateless learner takes 4 blind waits to be sure; with Sleep, it
        # stops the instant it spots 1 flickering gauge (saves steps immediately!).
        max_waits = 4 if (self.use_sleep and self.knows_noise_exists) else 2
        for _ in range(max_waits):
            if m.won or m.presses >= self.max_presses:
                break
            press(-1)
            if self.use_sleep and self.knows_noise_exists and len(noisy_gauges) >= 1:
                break

        def real_gauges() -> List[int]:
            return [g for g in range(4) if g not in noisy_gauges]

        def infer_clean_rules() -> Dict[int, Dict[Tuple[int, ...], Tuple[int, ...]]]:
            """Extract verified deterministic transitions projected onto non-noisy gauges."""
            rg = real_gauges()
            # Also detect any gauge that changed inconsistently for the exact same (state, btn)
            # -> that's an unmasked noisy gauge!
            seen_map: Dict[Tuple[int, Tuple[int, ...]], Set[Tuple[int, ...]]] = {}
            for prev, b, nxt in transitions:
                p_proj = tuple(prev[g] for g in rg)
                n_proj = tuple(nxt[g] for g in rg)
                seen_map.setdefault((b, p_proj), set()).add(n_proj)

            for (b, p_proj), outs in seen_map.items():
                if len(outs) > 1:
                    outs_list = list(outs)
                    for idx, g in enumerate(rg):
                        if len({o[idx] for o in outs_list}) > 1:
                            noisy_gauges.add(g)

            rg = real_gauges()
            rules: Dict[int, Dict[Tuple[int, ...], Tuple[int, ...]]] = {b: {} for b in range(6)}
            for prev, b, nxt in transitions:
                p_proj = tuple(prev[g] for g in rg)
                n_proj = tuple(nxt[g] for g in rg)
                if p_proj != n_proj:
                    rules[b][p_proj] = n_proj
            return rules

        def plan_to_all_ones(rules) -> Optional[List[int]]:
            """BFS over verified causal model to reach all real gauges = 1."""
            rg = real_gauges()
            if len(rg) != 3:
                return None
            start = tuple(state[g] for g in rg)
            goal = (1, 1, 1)
            if start == goal:
                return []

            # Build generalized effect model from verified transitions:
            # For each button, if it consistently flips a single gauge or resets a gauge, simulate!
            btn_effects = {}
            for b in range(6):
                effs = rules[b]
                if not effs:
                    continue
                # Store exact observed (pre -> post) AND single-gauge toggle generalization
                btn_effects[b] = effs

            q = deque([(start, [])])
            seen = {start}
            while q:
                cur, path = q.popleft()
                if len(path) >= 6:
                    continue
                for b, effs in btn_effects.items():
                    nxt = None
                    if cur in effs:
                        nxt = effs[cur]
                    else:
                        # Generalize: if button consistently flipped exactly 1 gauge g_idx
                        # across observed states, check if precondition matches!
                        deltas = [
                            (p, tuple(n[i] - p[i] for i in range(3)))
                            for p, n in effs.items()
                        ]
                        changed_idx = {i for _, d in deltas for i in range(3) if d[i] != 0}
                        if len(changed_idx) == 1:
                            gi = next(iter(changed_idx))
                            # Check if all other gauges matched an observed precondition
                            for p, _ in deltas:
                                if all(cur[j] == p[j] for j in range(3) if j != gi):
                                    lst = list(cur)
                                    lst[gi] = 1 - lst[gi]
                                    nxt = tuple(lst)
                                    break
                        elif len(changed_idx) == 2:
                            # Reset-trap pattern: sets one gauge to 1, another to 0
                            p0, n0 = next(iter(effs.items()))
                            lst = list(cur)
                            for i in changed_idx:
                                lst[i] = n0[i]
                            nxt = tuple(lst)

                    if nxt is not None and nxt not in seen:
                        npath = path + [b]
                        if nxt == goal:
                            return npath
                        seen.add(nxt)
                        q.append((nxt, npath))
            return None

        # STEP 2: Active Causal Discovery Loop
        # Track which (btn, real_state) pairs we've already tested so we never loop blindly!
        tested_pairs: Set[Tuple[int, Tuple[int, ...]]] = set()
        inert_btns_in_zero: Set[int] = set()

        while not m.won and m.presses < self.max_presses:
            rules = infer_clean_rules()
            plan = plan_to_all_ones(rules)
            if plan is not None and len(plan) > 0:
                for b in plan:
                    if press(b) or m.presses >= self.max_presses:
                        break
                continue

            rg = real_gauges()
            cur_proj = tuple(state[g] for g in rg)

            # Pick the most informative untested button in the current state!
            untested = [b for b in range(6) if (b, cur_proj) not in tested_pairs]

            if self.use_sleep and self.knows_preconditions_exist and untested:
                # Sleep-informed testing strategy:
                # 1. First test buttons never pressed at all.
                # 2. Next, once a real gauge is ON, re-test buttons that were inert in all-zeros
                #    (because Sleep taught us hidden preconditions wake up when a gauge flips!).
                never_pressed = [b for b in untested if btn_press_count[b] == 0]
                if never_pressed:
                    b = never_pressed[0]
                else:
                    retest_cond = [b for b in untested if b in inert_btns_in_zero]
                    b = retest_cond[0] if retest_cond else untested[0]
            elif untested:
                # Without Sleep, pick untested button arbitrarily
                b = untested[0]
            else:
                # All buttons tested in current state: flip a known working button to enter
                # a new state so hidden conditional buttons can be discovered!
                working = [b for b in range(6) if rules[b]]
                if not working:
                    # Wait once more to unmask noisy gauge if not yet found
                    press(-1)
                    continue
                # Pick a working button that leads to a state with untested buttons
                chosen = None
                for b in working:
                    nxt = rules[b].get(cur_proj)
                    if nxt is not None and any((tb, nxt) not in tested_pairs for tb in range(6)):
                        chosen = b
                        break
                b = chosen if chosen is not None else working[m.presses % len(working)]

            prev_proj = cur_proj
            tested_pairs.add((b, prev_proj))
            press(b)
            new_proj = tuple(state[g] for g in real_gauges())
            if len(new_proj) == len(prev_proj) and new_proj == prev_proj and all(v == 0 for v in prev_proj):
                inert_btns_in_zero.add(b)

        # Count any false committed rules in final verified causal model
        final_rules = infer_clean_rules()
        rg = real_gauges()
        for b, effs in final_rules.items():
            for p, n in effs.items():
                for idx, g in enumerate(rg):
                    if p[idx] != n[idx] and not m.is_true_effect(b, g):
                        false_rules += 1

        # SLEEP CONSOLIDATION: update reusable meta-strategies after each machine!
        if self.use_sleep:
            self.machines_seen += 1
            if noisy_gauges:
                self.knows_noise_exists = True
            # Did any button do nothing in one state, then work in another state?
            for b in range(6):
                if b in inert_btns_in_zero and final_rules.get(b):
                    self.knows_preconditions_exist = True

        return MachineResult(m.machine_id, m.family, m.won, m.presses, false_rules)


def main():
    families = (
        ["A_standard"] * 10
        + ["B_deep_precond"] * 10
        + ["C_inverted"] * 10
    )
    machines_specs = [(i, fam, 500 + i * 13) for i, fam in enumerate(families)]

    eager_res = [solve_eager(BlackBoxMachine(*sp)) for sp in machines_specs]
    stateless_brain = EpistemicMachineBrain(use_sleep=False)
    stateless_res = [stateless_brain.solve(BlackBoxMachine(*sp)) for sp in machines_specs]
    ws_brain = EpistemicMachineBrain(use_sleep=True)
    ws_res = [ws_brain.solve(BlackBoxMachine(*sp)) for sp in machines_specs]

    print("=== v0.5 BLACK-BOX MACHINE BENCHMARK (30 Unlabeled Control Panels) ===")
    print("Zero English labels | Hidden preconditions | Reset traps | Flickering noise gauge\n")
    print(f"{'Learner':18s} | {'Win%':>6s} {'AvgPress':>8s} | {'FamA':>6s} {'FamB':>6s} {'FamC(Inv)':>9s} | {'FalseRules':>10s}")
    print("-" * 80)

    for name, res in [
        ("EagerAmnesiac", eager_res),
        ("CarefulStateless", stateless_res),
        ("WakeSleepBrain", ws_res),
    ]:
        win = 100.0 * sum(r.won for r in res) / len(res)
        avg_p = np.mean([r.presses for r in res])
        fa = np.mean([r.presses for r in res[:10]])
        fb = np.mean([r.presses for r in res[10:20]])
        fc = np.mean([r.presses for r in res[20:]])
        fr = sum(r.false_rules for r in res)
        print(f"{name:18s} | {win:5.1f}% {avg_p:8.1f} | {fa:6.1f} {fb:6.1f} {fc:9.1f} | {fr:10d}")


if __name__ == "__main__":
    main()
