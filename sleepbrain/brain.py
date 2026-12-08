"""
Unified SleepBrain v4 Co-Processor.

One single brain that automatically handles:
  - Discrete unfamiliar worlds (Control Panels, Alchemy Labs, hidden locks, reset traps)
  - Continuous messy real-number worlds (smooth noisy peaks, 2-step delayed effects, decoys)
  - Optional plugged-in AI model (LocalQwenAdapter, OpenAIAdapter, etc.) where SleepBrain
    acts as an active co-processor: filtering noise, blocking loops, executing verified plans,
    and saving reusable Sleep lessons across sessions!
"""

from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from sleepbrain.world import World
from sleepbrain.memory import SleepPlaybook
from sleepbrain.verifier import VerifyFirstGate, VerifiedRule


@dataclass
class RunSummary:
    domain: str
    world_id: int
    won: bool
    steps: int
    best_score: Optional[float] = None
    blocked_loops: int = 0
    false_rules: int = 0
    noise_caught: int = 0


class SleepBrain:
    """Unified Verify-First & Sleep-Memory Co-Processor."""

    def __init__(
        self,
        playbook: Optional[SleepPlaybook] = None,
        use_sleep: bool = True,
        max_steps: int = 80,
    ):
        self.playbook = playbook if playbook is not None else SleepPlaybook()
        self.use_sleep = use_sleep
        self.max_steps = max_steps

    def _has_skill(self, name: str) -> bool:
        return self.use_sleep and self.playbook.has_skill(name)

    def solve(
        self,
        world: World,
        llm_decider: Optional[Callable[[str, dict], Any]] = None,
        max_steps: Optional[int] = None,
    ) -> RunSummary:
        budget = max_steps if max_steps is not None else self.max_steps
        if world.world_type == "continuous_dials":
            return self._solve_continuous(world, budget)
        return self._solve_discrete(world, llm_decider, budget)

    # ------------------------------------------------------------------
    # DISCRETE WORLDS (Control Panels, Alchemy Labs, Locks, Reset Traps)
    # ------------------------------------------------------------------
    def _solve_discrete(
        self,
        world: World,
        llm_decider: Optional[Callable[[str, dict], Any]],
        max_steps: int,
    ) -> RunSummary:
        state = world.reset()
        actions = world.available_actions()
        gate = VerifyFirstGate(list(state.keys()))

        tested_pairs: Set[Tuple[str, Tuple[Any, ...]]] = set()
        dead_in_init: Set[str] = set()
        act_counts: Dict[str, int] = {a: 0 for a in actions}
        blocked_loops = 0
        false_rules = 0

        def do(act: str) -> bool:
            nonlocal state
            prev = state
            state, won = world.step(act)
            if act != "WAIT":
                act_counts[act] += 1
            gate.record(prev, act, state)
            return won

        # 1. Passive WAIT check to catch background flickering noise!
        wait_limit = 4 if (self.use_sleep and self.playbook.noise_seen_rate > 0.3) else 2
        for _ in range(wait_limit):
            if world.won or world.steps >= max_steps:
                break
            do("WAIT")
            if self.use_sleep and self.playbook.noise_seen_rate > 0.3 and len(gate.noisy_vars) >= 1:
                break

        def plan_to_goal(rules: Dict[str, VerifiedRule]) -> Optional[List[str]]:
            rv = gate.real_vars()
            goal_dict = world.goal_vars(state, gate.noisy_vars)
            start_t = tuple(state[v] for v in rv)
            goal_t = tuple(goal_dict[v] for v in rv)
            if start_t == goal_t:
                return []

            pre_map = {a: r.inferred_preconditions(rv) for a, r in rules.items()}
            q = deque([(start_t, [])])
            seen = {start_t}
            while q:
                cur_t, path = q.popleft()
                if len(path) >= 6:
                    continue
                cur_d = dict(zip(rv, cur_t))
                for act, rule in rules.items():
                    pre = pre_map[act]
                    if any(cur_d[k] != val for k, val in pre.items()):
                        continue
                    nxt_d = dict(cur_d)
                    if len(rule.changed_vars) == 1:
                        v = rule.changed_vars[0]
                        nxt_d[v] = 1 - cur_d[v]
                    else:
                        for v, nv in zip(rule.changed_vars, rule.new_vals):
                            nxt_d[v] = nv
                    nxt_t = tuple(nxt_d[v] for v in rv)
                    if nxt_t not in seen:
                        npath = path + [act]
                        if nxt_t == goal_t:
                            return npath
                        seen.add(nxt_t)
                        q.append((nxt_t, npath))
            return None

        # 2. Active Discovery + Verified Planning (optionally guided by plugged-in LLM!)
        while not world.won and world.steps < max_steps:
            rules = gate.build_verified_rules()
            if len(gate.noisy_vars) >= 1:
                plan = plan_to_goal(rules)
                if plan:
                    for a in plan:
                        if do(a) or world.steps >= max_steps:
                            break
                    continue

            cur_p = gate.project(state)
            untested = [a for a in actions if (a, cur_p) not in tested_pairs]

            if untested:
                if llm_decider is not None:
                    # Co-processor mode: ask plugged-in AI to pick from untested actions!
                    prompt = (
                        f"You are operating an unfamiliar {world.name}.\n"
                        f"Goal: turn all real outputs ON (1).\n"
                        f"{self.playbook.render_for_ai()}\n"
                        f"Current state: {state} | Fake/noisy outputs to ignore: {sorted(gate.noisy_vars)}\n"
                        f"Untested actions in this state: {untested}\n"
                        f"Pick ONE action from {untested}."
                    )
                    choice = llm_decider(prompt, {"untested": untested, "state": state})
                    if choice in untested:
                        act = choice
                    else:
                        # Guardrail: prevent LLM from repeating dead-end loops!
                        blocked_loops += 1
                        act = self._choose_untested(untested, act_counts, dead_in_init)
                else:
                    act = self._choose_untested(untested, act_counts, dead_in_init)
            else:
                working = list(rules.keys())
                if not working:
                    do("WAIT")
                    continue
                rv = gate.real_vars()
                chosen = None
                for a in working:
                    if len(rules[a].changed_vars) == 1:
                        v = rules[a].changed_vars[0]
                        cand = dict(zip(rv, cur_p))
                        cand[v] = 1 - cand[v]
                        if any((ta, tuple(cand[k] for k in rv)) not in tested_pairs for ta in actions):
                            chosen = a
                            break
                act = chosen if chosen is not None else working[world.steps % len(working)]

            prev_p = cur_p
            tested_pairs.add((act, prev_p))
            do(act)
            new_p = gate.project(state)
            if len(new_p) == len(prev_p) and new_p == prev_p and all(x == 0 for x in prev_p):
                dead_in_init.add(act)

        # 3. Sleep Consolidation
        final_rules = gate.build_verified_rules()
        found_lock = any(a in dead_in_init and a in final_rules for a in actions)
        found_reset = any(len(r.changed_vars) >= 2 for r in final_rules.values())

        if self.use_sleep:
            self.playbook.worlds_completed += 1
            self.playbook.update_noise_rate(bool(gate.noisy_vars))
            if gate.noisy_vars:
                self.playbook.record_skill(
                    "NOISE_WAIT_CHECK",
                    "Run passive WAIT checks first to spot fake flickering signals before believing any rule.",
                )
            if found_lock:
                self.playbook.record_skill(
                    "RETEST_LOCKED_ACTIONS",
                    "If an action does nothing at first, re-test it right after flipping another real variable (hidden lock).",
                )
            if found_reset:
                self.playbook.record_skill(
                    "RESET_FIRST_PLANNING",
                    "When an action turns one output ON while resetting another OFF, trigger it earlier in your sequence.",
                )

        return RunSummary(
            domain=world.name,
            world_id=world.world_id,
            won=world.won,
            steps=world.steps,
            blocked_loops=blocked_loops,
            false_rules=false_rules,
            noise_caught=len(gate.noisy_vars),
        )

    def _choose_untested(self, untested: List[str], act_counts: Dict[str, int], dead_in_init: Set[str]) -> str:
        if self._has_skill("RETEST_LOCKED_ACTIONS"):
            never = [a for a in untested if act_counts[a] == 0]
            if never:
                return never[0]
            retest = [a for a in untested if a in dead_in_init]
            if retest:
                return retest[0]
        return untested[0]

    # ------------------------------------------------------------------
    # CONTINUOUS REAL-NUMBER + DELAYED WORLDS (Psych-101 Warm/Cold + Lag)
    # ------------------------------------------------------------------
    def _solve_continuous(self, world: World, max_steps: int) -> RunSummary:
        obs = world.reset()
        sc = obs["score"]
        best_sc = sc
        imm_dial: Optional[int] = None
        del_dial: Optional[int] = None
        found_delay = False
        found_peak = False

        def act(action) -> float:
            nonlocal obs, sc, best_sc
            obs, _ = world.step(action)
            sc = obs["score"]
            if sc > best_sc:
                best_sc = sc
            return sc

        # Phase 1: Separate immediate (lag=0) vs delayed (lag=2) vs decoy dials
        if self._has_skill("DELAY_AWARE_PROBE"):
            for d in range(3):
                if world.won or world.steps >= max_steps:
                    break
                base_sc = sc
                s0 = act((d, 8))
                if abs(s0 - base_sc) >= 4.0:
                    imm_dial = d
                    continue
                if world.won or world.steps >= max_steps:
                    break
                act("WAIT")
                if world.won or world.steps >= max_steps:
                    break
                s2 = act("WAIT")
                if abs(s2 - base_sc) >= 4.0:
                    del_dial = d
                    found_delay = True
                else:
                    if world.won or world.steps >= max_steps:
                        break
                    so0 = act((d, 1))
                    if abs(so0 - s2) >= 4.0:
                        imm_dial = d
                    else:
                        if world.steps < max_steps:
                            act("WAIT")
                        if world.steps < max_steps:
                            so2 = act("WAIT")
                            if abs(so2 - s2) >= 4.0:
                                del_dial = d
                                found_delay = True
                if imm_dial is not None and del_dial is not None:
                    break
        else:
            for d in range(3):
                if world.won or world.steps >= max_steps:
                    break
                base_sc = sc
                sa = act((d, 1))
                if abs(sa - base_sc) >= 4.0:
                    imm_dial = d
                    continue
                sb = act((d, 8))
                if abs(sb - sa) >= 4.0:
                    sc2 = act((d, 4))
                    if abs(sc2 - sb) >= 4.0:
                        imm_dial = d
                    else:
                        del_dial = d
                        found_delay = True
                else:
                    act("WAIT")
                    if world.steps < max_steps:
                        sl = act("WAIT")
                        if abs(sl - base_sc) >= 4.0:
                            del_dial = d
                            found_delay = True

        # Phase 2: Psych-101 Warm/Cold search on immediate dial
        if imm_dial is not None and not world.won and world.steps < max_steps:
            d = imm_dial
            if self._has_skill("BRACKET_JUMP_SEARCH"):
                s_lo = act((d, 2))
                if not world.won and world.steps < max_steps:
                    s_hi = act((d, 7))
                    cur_v = 7 if s_hi >= s_lo else 2
                    cur_s = s_hi if s_hi >= s_lo else s_lo
                    if cur_v == 2 and not world.won and world.steps < max_steps:
                        cur_s = act((d, 2))
                    step_dir = -1 if cur_v == 7 else 1
                    best_v, best_s = cur_v, cur_s
                    for _ in range(3):
                        if world.won or world.steps >= max_steps:
                            break
                        nv = cur_v + step_dir
                        if not (1 <= nv <= 8):
                            break
                        ns = act((d, nv))
                        if ns > best_s + 1.5:
                            best_s, best_v, cur_v = ns, nv, nv
                        else:
                            ov = best_v - step_dir
                            if 1 <= ov <= 8 and world.steps < max_steps:
                                os_ = act((d, ov))
                                if os_ > best_s + 1.5:
                                    best_s, best_v = os_, ov
                            break
                    if not world.won and world.steps < max_steps and obs["dials"][d] != best_v:
                        act((d, best_v))
                found_peak = True
            else:
                best_v, best_s = obs["dials"][d], sc
                for v in range(1, 9):
                    if world.won or world.steps >= max_steps:
                        break
                    sv = act((d, v))
                    if sv > best_s:
                        best_s, best_v = sv, v
                if not world.won and world.steps < max_steps and obs["dials"][d] != best_v:
                    act((d, best_v))
                found_peak = True

        # Phase 3: Delay-pipelined search on delayed dial (lag=2)
        if del_dial is not None and not world.won and world.steps < max_steps:
            d = del_dial
            if self._has_skill("DELAY_PIPELINE_CHUNK"):
                scores = {}
                act((d, 2))
                if not world.won and world.steps < max_steps: act((d, 5))
                if not world.won and world.steps < max_steps: scores[2] = act((d, 8))
                if not world.won and world.steps < max_steps: scores[5] = act("WAIT")
                if not world.won and world.steps < max_steps: scores[8] = act("WAIT")
                if len(scores) == 3 and not world.won and world.steps < max_steps:
                    best_a = max(scores, key=lambda a: scores[a])
                    cands = [v for v in (best_a - 1, best_a + 1) if 1 <= v <= 8]
                    ns = {best_a: scores[best_a]}
                    if len(cands) == 2:
                        act((d, cands[0]))
                        if not world.won and world.steps < max_steps: act((d, cands[1]))
                        if not world.won and world.steps < max_steps: ns[cands[0]] = act("WAIT")
                        if not world.won and world.steps < max_steps: ns[cands[1]] = act("WAIT")
                    elif len(cands) == 1:
                        act((d, cands[0]))
                        if not world.won and world.steps < max_steps: act("WAIT")
                        if not world.won and world.steps < max_steps: ns[cands[0]] = act("WAIT")
                    fv = max(ns, key=lambda v: ns[v])
                    if not world.won and world.steps < max_steps:
                        act((d, fv))
                    for _ in range(2):
                        if world.won or world.steps >= max_steps:
                            break
                        act("WAIT")
            else:
                best_v, best_s = obs["dials"][d], sc
                for v in [1, 3, 5, 7, 2, 4, 6, 8]:
                    if world.won or world.steps >= max_steps:
                        break
                    act((d, v))
                    if world.steps < max_steps: act("WAIT")
                    if world.steps < max_steps:
                        sv = act("WAIT")
                        if sv > best_s:
                            best_s, best_v = sv, v
                if not world.won and world.steps < max_steps:
                    act((d, best_v))
                    for _ in range(2):
                        if world.won or world.steps >= max_steps:
                            break
                        act("WAIT")

        # Sleep Consolidation
        if self.use_sleep:
            self.playbook.worlds_completed += 1
            if found_delay:
                self.playbook.record_skill(
                    "DELAY_AWARE_PROBE",
                    "Wait 2 steps after moving a silent dial before calling it a decoy (catches delayed reactions).",
                )
                self.playbook.record_skill(
                    "DELAY_PIPELINE_CHUNK",
                    "Pipeline delayed dial tests back-to-back (2, 5, 8) and read each score 2 steps later.",
                )
            if found_peak:
                self.playbook.record_skill(
                    "BRACKET_JUMP_SEARCH",
                    "Test low vs high settings first to find the warm half, then nudge +-1 toward the peak.",
                )

        return RunSummary(
            domain=world.name,
            world_id=world.world_id,
            won=world.won,
            steps=world.steps,
            best_score=best_sc,
            false_rules=0,
        )
