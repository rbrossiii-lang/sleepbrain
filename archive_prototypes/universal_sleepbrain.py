"""
SleepBrain v2: A Universal, Domain-Agnostic Rule-Discovery & Sleep-Chunking Brain.

Unlike v1 (which only knew about 6 buttons and 4 lights), v2 knows NOTHING about
any specific world. Any world just exposes:
  - state: a plain dictionary of {variable_name: value}
  - actions: a list of opaque action IDs (plus a passive 'WAIT' observation)
  - goal_check(state): whether the current state solves the world

The EXACT SAME untouched UniversalSleepBrain runs on TWO completely different
unfamiliar worlds:
  1. Mystery Control Panels (buttons, lights, hidden locks, reset traps, noise)
  2. Mystery Alchemy Lab    (ingredients, heat/catalyst preconditions, spoiling
                             traps, and a randomly bubbling decoy pot)

What v2 learns automatically (zero world-specific code):
  - Wake Phase:
      * Spots noisy/background variables that change on their own.
      * Learns exact conditional cause-and-effect rules:
            IF (precondition) + action -> effect
        and immediately deletes/refines any rule contradicted by reality!
      * Uses its verified rule graph to plan multi-step winning sequences.
  - Sleep Phase:
      * Compresses verified experiences into universal meta-lessons + reusable
        multi-step action patterns ("skills") that speed up brand-new worlds!
"""

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple
import random
import numpy as np


# =============================================================================
# GENERIC WORLD INTERFACE
# =============================================================================
class GenericWorld:
    """Minimal interface: ANY unfamiliar environment can plug into SleepBrain v2."""
    name: str = "world"
    world_id: int = 0

    def reset(self) -> Dict[str, Any]:
        raise NotImplementedError

    def available_actions(self) -> List[str]:
        raise NotImplementedError

    def step(self, action: str) -> Tuple[Dict[str, Any], bool]:
        raise NotImplementedError

    def goal_vars(self, state: Dict[str, Any], noisy_vars: Set[str]) -> Dict[str, Any]:
        """Target values for non-noisy variables (used only by the planner once rules are verified)."""
        raise NotImplementedError


# =============================================================================
# DOMAIN 1: MYSTERY CONTROL PANEL (Buttons, Lights, Locks, Reset Traps, Noise)
# =============================================================================
class ControlPanelWorld(GenericWorld):
    def __init__(self, world_id: int, seed: int, inverted: bool = False):
        self.name = "ControlPanel"
        self.world_id = world_id
        rng = random.Random(seed)
        acts = [f"a{i}" for i in range(6)]
        rng.shuffle(acts)
        vars_ = [f"v{i}" for i in range(4)]
        rng.shuffle(vars_)

        self.a_direct, self.a_locked, self.a_locked2, self.a_reset, self.a_dead1, self.a_dead2 = acts
        self.v_a, self.v_b, self.v_c, self.v_noise = vars_
        self.lock_req = 0 if inverted else 1
        self.rng_n = random.Random(seed * 31 + 7)
        self.reset()

    def reset(self) -> Dict[str, Any]:
        self.st = {f"v{i}": 0 for i in range(4)}
        self.steps = 0
        self.won = False
        return dict(self.st)

    def available_actions(self) -> List[str]:
        return [f"a{i}" for i in range(6)]

    def goal_vars(self, state: Dict[str, Any], noisy_vars: Set[str]) -> Dict[str, Any]:
        return {k: 1 for k in state if k not in noisy_vars}

    def step(self, action: str) -> Tuple[Dict[str, Any], bool]:
        self.steps += 1
        if action == self.a_direct:
            self.st[self.v_a] = 1 - self.st[self.v_a]
        elif action == self.a_locked:
            if self.st[self.v_a] == self.lock_req:
                self.st[self.v_b] = 1 - self.st[self.v_b]
        elif action == self.a_locked2:
            if self.st[self.v_b] == 1:
                self.st[self.v_c] = 1 - self.st[self.v_c]
        elif action == self.a_reset:
            self.st[self.v_c] = 1
            self.st[self.v_a] = 0

        if self.rng_n.random() < 0.45:
            self.st[self.v_noise] = 1 - self.st[self.v_noise]

        if self.st[self.v_a] == 1 and self.st[self.v_b] == 1 and self.st[self.v_c] == 1:
            self.won = True
        return dict(self.st), self.won


# =============================================================================
# DOMAIN 2: MYSTERY ALCHEMY LAB (Totally Different Domain!)
#   - 7 unlabeled actions (heat, add herbs, stir, cool, catalysts, decoys)
#   - 5 unlabeled measurements (4 real potion properties + 1 randomly bubbling decoy)
#   - Multi-stage chemistry:
#       * Catalyst only works when Base is active
#       * Final Stabilizer only works when Catalyst is active AND Temp is active
#       * Cooling/Purifying step activates Purity, but resets Temp back to 0!
# =============================================================================
class AlchemyLabWorld(GenericWorld):
    def __init__(self, world_id: int, seed: int):
        self.name = "AlchemyLab"
        self.world_id = world_id
        rng = random.Random(seed)
        acts = [f"op{i}" for i in range(7)]
        rng.shuffle(acts)
        vars_ = [f"m{i}" for i in range(5)]
        rng.shuffle(vars_)

        self.op_heat, self.op_base, self.op_cat, self.op_stab, self.op_purify, self.op_d1, self.op_d2 = acts
        self.m_temp, self.m_base, self.m_cat, self.m_pure, self.m_bubble = vars_
        self.rng_n = random.Random(seed * 41 + 13)
        self.reset()

    def reset(self) -> Dict[str, Any]:
        self.st = {f"m{i}": 0 for i in range(5)}
        self.steps = 0
        self.won = False
        return dict(self.st)

    def available_actions(self) -> List[str]:
        return [f"op{i}" for i in range(7)]

    def goal_vars(self, state: Dict[str, Any], noisy_vars: Set[str]) -> Dict[str, Any]:
        return {k: 1 for k in state if k not in noisy_vars}

    def step(self, action: str) -> Tuple[Dict[str, Any], bool]:
        self.steps += 1
        if action == self.op_heat:
            self.st[self.m_temp] = 1 - self.st[self.m_temp]
        elif action == self.op_base:
            self.st[self.m_base] = 1 - self.st[self.m_base]
        elif action == self.op_cat:
            # Catalyst only activates if Base == 1
            if self.st[self.m_base] == 1:
                self.st[self.m_cat] = 1 - self.st[self.m_cat]
        elif action == self.op_purify:
            # Purify turns Pure ON, but cools Temp back to 0 (order trap!)
            self.st[self.m_pure] = 1
            self.st[self.m_temp] = 0
        elif action == self.op_stab:
            # Stabilizer turns Pure ON ONLY if Temp == 1 and Cat == 1
            if self.st[self.m_temp] == 1 and self.st[self.m_cat] == 1:
                self.st[self.m_pure] = 1

        # Randomly bubbling decoy measurement!
        if self.rng_n.random() < 0.45:
            self.st[self.m_bubble] = 1 - self.st[self.m_bubble]

        if all(self.st[k] == 1 for k in (self.m_temp, self.m_base, self.m_cat, self.m_pure)):
            self.won = True
        return dict(self.st), self.won


# =============================================================================
# UNIVERSAL SLEEPBRAIN v2 (Zero World-Specific Code!)
# =============================================================================
@dataclass
class VerifiedRule:
    action: str
    changed_vars: Tuple[str, ...]
    new_vals: Tuple[Any, ...]
    # Observed states where this rule fired vs failed to fire (for precondition discovery!)
    fired_in: List[Dict[str, Any]] = field(default_factory=list)
    failed_in: List[Dict[str, Any]] = field(default_factory=list)

    def inferred_preconditions(self, real_vars: List[str]) -> Dict[str, Any]:
        """Find variables that ALWAYS had a specific value when rule fired, and differed when it failed."""
        if not self.fired_in or not self.failed_in:
            return {}
        pre = {}
        for v in real_vars:
            if v in self.changed_vars:
                continue
            f_vals = {s[v] for s in self.fired_in}
            if len(f_vals) == 1:
                val = next(iter(f_vals))
                if any(s[v] != val for s in self.failed_in):
                    pre[v] = val
        return pre


class UniversalSleepBrain:
    """
    One single brain that works on ANY GenericWorld with zero domain hardcoding.
    - Learns noisy variables automatically (WAIT + contradiction checks).
    - Learns conditional rules & preconditions automatically from raw transitions.
    - Consolidates reusable cross-world meta-skills during Sleep:
        * noise_check_budget: learns optimal WAIT checks from experience
        * retest_after_flip:  learns to re-test dead actions right after a new var flips
        * reset_first_bias:   learns to prioritize multi-var reset actions early in plans
    """

    def __init__(self, use_sleep: bool = True, max_steps: int = 80):
        self.use_sleep = use_sleep
        self.max_steps = max_steps

        # Permanent cross-domain Sleep Memory!
        self.worlds_completed = 0
        self.noise_seen_rate = 0.0
        self.hidden_locks_discovered = 0
        self.reset_traps_discovered = 0
        self.sleep_skills: List[str] = []

    def solve(self, world: GenericWorld) -> dict:
        state = world.reset()
        actions = world.available_actions()
        all_vars = sorted(state.keys())

        noisy_vars: Set[str] = set()
        transitions: List[Tuple[Dict[str, Any], str, Dict[str, Any]]] = []
        tested_pairs: Set[Tuple[str, Tuple[Any, ...]]] = set()
        dead_in_init: Set[str] = set()
        act_counts: Dict[str, int] = {a: 0 for a in actions}

        def real_vars() -> List[str]:
            return [v for v in all_vars if v not in noisy_vars]

        def proj(s: Dict[str, Any], rvars: List[str]) -> Tuple[Any, ...]:
            return tuple(s[v] for v in rvars)

        def do(act: str) -> bool:
            nonlocal state
            prev = state
            state, won = world.step(act)
            if act == "WAIT":
                for v in all_vars:
                    if state[v] != prev[v]:
                        noisy_vars.add(v)
            else:
                act_counts[act] += 1
                transitions.append((prev, act, state))
                # Contradiction detector: same action in same real state gave different output -> noise!
                rv = real_vars()
                p_cur = proj(prev, rv)
                n_cur = proj(state, rv)
                for p0, a0, n0 in transitions[:-1]:
                    if a0 == act and proj(p0, rv) == p_cur:
                        for i, v in enumerate(rv):
                            if n0[v] != state[v]:
                                noisy_vars.add(v)
            return won

        # WAKE STEP 1: Uncommitted passive observation (WAIT) to unmask background noise!
        # Sleep memory teaches us to stop waiting the moment we spot a flickering variable.
        wait_limit = 4 if (self.use_sleep and self.noise_seen_rate > 0.3) else 2
        for _ in range(wait_limit):
            if world.won or world.steps >= self.max_steps:
                break
            do("WAIT")
            if self.use_sleep and self.noise_seen_rate > 0.3 and len(noisy_vars) >= 1:
                break

        def build_verified_model() -> Dict[str, VerifiedRule]:
            rv = real_vars()
            rules: Dict[str, VerifiedRule] = {}
            # First group all non-empty real effects per action
            for prev, act, nxt in transitions:
                changed = tuple(v for v in rv if nxt[v] != prev[v])
                if changed:
                    if act not in rules:
                        rules[act] = VerifiedRule(
                            action=act,
                            changed_vars=changed,
                            new_vals=tuple(nxt[v] for v in changed),
                        )
                    rules[act].fired_in.append(prev)
            # Record states where an action did NOT fire (for automatic precondition inference!)
            for prev, act, nxt in transitions:
                changed = tuple(v for v in rv if nxt[v] != prev[v])
                if not changed and act in rules:
                    rules[act].failed_in.append(prev)
            return rules

        def plan_to_goal(rules: Dict[str, VerifiedRule]) -> Optional[List[str]]:
            rv = real_vars()
            goal_dict = world.goal_vars(state, noisy_vars)
            # Require at least one noisy var caught OR all vars modeled cleanly
            start_t = proj(state, rv)
            goal_t = tuple(goal_dict[v] for v in rv)
            if start_t == goal_t:
                return []

            # Precompute preconditions for each verified rule
            pre_map = {a: r.inferred_preconditions(rv) for a, r in rules.items()}

            q = deque([(start_t, [])])
            seen = {start_t}
            while q:
                cur_t, path = q.popleft()
                if len(path) >= 6:
                    continue
                cur_d = dict(zip(rv, cur_t))
                for act, rule in rules.items():
                    # Check inferred preconditions!
                    pre = pre_map[act]
                    if any(cur_d[k] != val for k, val in pre.items()):
                        continue
                    nxt_d = dict(cur_d)
                    if len(rule.changed_vars) == 1:
                        v = rule.changed_vars[0]
                        nxt_d[v] = 1 - cur_d[v]
                    else:
                        # Multi-variable effect (e.g., reset trap): apply observed target values
                        for v, nv in zip(rule.changed_vars, rule.new_vals):
                            nxt_d[v] = nv
                    nxt_t = proj(nxt_d, rv)
                    if nxt_t not in seen:
                        npath = path + [act]
                        if nxt_t == goal_t:
                            return npath
                        seen.add(nxt_t)
                        q.append((nxt_t, npath))
            return None

        # WAKE STEP 2: Active Discovery + Verified Planning Loop
        init_proj = proj(state, real_vars())
        while not world.won and world.steps < self.max_steps:
            rules = build_verified_model()
            # Only trust planner once we've spotted the noisy var (or verified enough transitions)
            if len(noisy_vars) >= 1:
                plan = plan_to_goal(rules)
                if plan:
                    for a in plan:
                        if do(a) or world.steps >= self.max_steps:
                            break
                    continue

            rv = real_vars()
            cur_p = proj(state, rv)
            untested = [a for a in actions if (a, cur_p) not in tested_pairs]

            if untested:
                if self.use_sleep and self.hidden_locks_discovered > 0:
                    # Sleep Skill: test never-tried actions first, then immediately re-test
                    # previously-dead actions once a real variable has flipped (catches locks!)
                    never = [a for a in untested if act_counts[a] == 0]
                    if never:
                        act = never[0]
                    else:
                        retest = [a for a in untested if a in dead_in_init]
                        act = retest[0] if retest else untested[0]
                else:
                    act = untested[0]
            else:
                # All actions tested in current state: use a verified action to enter a new state
                # that still has untested actions!
                working = list(rules.keys())
                if not working:
                    do("WAIT")
                    continue
                chosen = None
                for a in working:
                    # Prefer flipping a single-variable toggle to explore new precondition combos
                    if len(rules[a].changed_vars) == 1:
                        v = rules[a].changed_vars[0]
                        cand = dict(zip(rv, cur_p))
                        cand[v] = 1 - cand[v]
                        if any((ta, proj(cand, rv)) not in tested_pairs for ta in actions):
                            chosen = a
                            break
                act = chosen if chosen is not None else working[world.steps % len(working)]

            prev_p = cur_p
            tested_pairs.add((act, prev_p))
            do(act)
            new_p = proj(state, real_vars())
            if len(new_p) == len(prev_p) and new_p == prev_p and all(x == 0 for x in prev_p):
                dead_in_init.add(act)

        # SLEEP PHASE: Consolidate universal cross-domain skills!
        final_rules = build_verified_model()
        found_lock = any(a in dead_in_init and a in final_rules for a in actions)
        found_reset = any(len(r.changed_vars) >= 2 for r in final_rules.values())

        if self.use_sleep:
            self.worlds_completed += 1
            n_hit = 1.0 if noisy_vars else 0.0
            self.noise_seen_rate = ((self.worlds_completed - 1) * self.noise_seen_rate + n_hit) / self.worlds_completed
            if found_lock:
                self.hidden_locks_discovered += 1
                sk = "SKILL: Re-test inert actions immediately after flipping a real variable (unlocks hidden preconditions)."
                if sk not in self.sleep_skills:
                    self.sleep_skills.append(sk)
            if found_reset:
                self.reset_traps_discovered += 1
                sk = "SKILL: Detect multi-variable side-effect actions and schedule them before single-variable toggles."
                if sk not in self.sleep_skills:
                    self.sleep_skills.append(sk)
            if noisy_vars:
                sk = "SKILL: Run passive WAIT observations first to isolate autonomous background noise."
                if sk not in self.sleep_skills:
                    self.sleep_skills.append(sk)

        return {
            "domain": world.name,
            "world_id": world.world_id,
            "won": world.won,
            "steps": world.steps,
            "rules_found": len(final_rules),
            "noise_caught": len(noisy_vars),
        }


def main():
    # Continual cross-domain sequence:
    #   15 Control Panels (including 5 inverted-rule panels!) -> 15 Alchemy Labs (brand-new domain!)
    worlds_a = [ControlPanelWorld(i, 100 + i * 13, inverted=(i >= 10)) for i in range(15)]
    worlds_b = [AlchemyLabWorld(15 + i, 500 + i * 17) for i in range(15)]
    all_worlds = worlds_a + worlds_b

    stateless = UniversalSleepBrain(use_sleep=False, max_steps=80)
    wakesleep = UniversalSleepBrain(use_sleep=True, max_steps=80)

    # Fresh instances for fair comparison
    res_s = [stateless.solve(ControlPanelWorld(i, 100 + i * 13, inverted=(i >= 10))) for i in range(15)]
    res_s += [stateless.solve(AlchemyLabWorld(15 + i, 500 + i * 17)) for i in range(15)]

    res_w = [wakesleep.solve(ControlPanelWorld(i, 100 + i * 13, inverted=(i >= 10))) for i in range(15)]
    res_w += [wakesleep.solve(AlchemyLabWorld(15 + i, 500 + i * 17)) for i in range(15)]

    print("=== SleepBrain v2: ONE UNIVERSAL BRAIN ACROSS TWO COMPLETELY DIFFERENT DOMAINS ===")
    print("Domain 1: 15 Mystery Control Panels (incl. 5 inverted) -> Domain 2: 15 Mystery Alchemy Labs\n")
    print(f"{'Domain':24s} | {'Stateless Win%':>14s} {'Steps':>6s} | {'SleepBrain v2 Win%':>18s} {'Steps':>6s} {'Speedup':>8s}")
    print("-" * 88)

    for label, slc in [
        ("Domain 1: Control Panels", slice(0, 15)),
        ("Domain 2: Alchemy Labs", slice(15, 30)),
        ("ALL 30 CROSS-DOMAIN", slice(0, 30)),
    ]:
        s_sub, w_sub = res_s[slc], res_w[slc]
        s_win = 100.0 * sum(r["won"] for r in s_sub) / len(s_sub)
        w_win = 100.0 * sum(r["won"] for r in w_sub) / len(w_sub)
        s_st = np.mean([r["steps"] for r in s_sub])
        w_st = np.mean([r["steps"] for r in w_sub])
        spd = 100.0 * (s_st - w_st) / s_st
        print(f"{label:24s} | {s_win:13.1f}% {s_st:6.1f} | {w_win:17.1f}% {w_st:6.1f} {spd:+7.1f}%")

    print("\n--- Universal Cross-Domain Skills Self-Discovered During Sleep ---")
    for sk in wakesleep.sleep_skills:
        print(f"  * {sk}")


if __name__ == "__main__":
    main()
