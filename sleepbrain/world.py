"""
Generic World interface + 3 built-in zero-instruction benchmark domains:
  1. ControlPanelWorld    - On/off switches, hidden locks, reset traps, flickering noise
  2. AlchemyLabWorld      - Multi-stage chemistry, catalyst locks, cooling traps, bubbling decoy
  3. DelayedReactorWorld  - Real numbers (dials 1..8), smooth noisy peaks, 2-step lag, decoy dial
"""

from collections import deque
from typing import Any, Dict, List, Optional, Set, Tuple
import random


class World:
    """Minimal interface for plugging any unfamiliar world into SleepBrain."""

    name: str = "generic"
    world_type: str = "discrete"  # 'discrete' (on/off vars) or 'continuous_dials' (real numbers + score)
    world_id: int = 0

    def reset(self) -> Dict[str, Any]:
        raise NotImplementedError

    def available_actions(self) -> List[Any]:
        raise NotImplementedError

    def step(self, action: Any) -> Tuple[Dict[str, Any], bool]:
        raise NotImplementedError

    def goal_vars(self, state: Dict[str, Any], noisy_vars: Set[str]) -> Dict[str, Any]:
        return {k: 1 for k in state if k not in noisy_vars}


class ControlPanelWorld(World):
    """Unlabeled control panel with 6 buttons, 4 lights, hidden locks, reset trap, and 1 fake flickering light."""

    def __init__(self, world_id: int, seed: int, inverted: bool = False):
        self.name = "ControlPanel"
        self.world_type = "discrete"
        self.world_id = world_id
        self.inverted = inverted
        rng = random.Random(seed)
        acts = [f"B{i}" for i in range(6)]
        rng.shuffle(acts)
        vars_ = [f"L{i}" for i in range(4)]
        rng.shuffle(vars_)

        self.a_direct, self.a_locked, self.a_locked2, self.a_reset, self.a_dead1, self.a_dead2 = acts
        self.v_a, self.v_b, self.v_c, self.v_noise = vars_
        self.lock_req = 0 if inverted else 1
        self.rng_n = random.Random(seed * 31 + 7)
        self.reset()

    def reset(self) -> Dict[str, Any]:
        self.st = {f"L{i}": 0 for i in range(4)}
        self.steps = 0
        self.won = False
        return dict(self.st)

    def available_actions(self) -> List[str]:
        return [f"B{i}" for i in range(6)]

    def step(self, action: Any) -> Tuple[Dict[str, Any], bool]:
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

    def is_true_effect(self, action: str, var: str) -> bool:
        if action == self.a_direct and var == self.v_a:
            return True
        if action == self.a_locked and var == self.v_b:
            return True
        if action == self.a_locked2 and var == self.v_c:
            return True
        if action == self.a_reset and var in (self.v_c, self.v_a):
            return True
        return False


class AlchemyLabWorld(World):
    """Unlabeled alchemy lab with 7 operations, 5 measurements, multi-stage chemistry, cooling trap, and bubbling decoy."""

    def __init__(self, world_id: int, seed: int):
        self.name = "AlchemyLab"
        self.world_type = "discrete"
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

    def step(self, action: Any) -> Tuple[Dict[str, Any], bool]:
        self.steps += 1
        if action == self.op_heat:
            self.st[self.m_temp] = 1 - self.st[self.m_temp]
        elif action == self.op_base:
            self.st[self.m_base] = 1 - self.st[self.m_base]
        elif action == self.op_cat:
            if self.st[self.m_base] == 1:
                self.st[self.m_cat] = 1 - self.st[self.m_cat]
        elif action == self.op_purify:
            self.st[self.m_pure] = 1
            self.st[self.m_temp] = 0
        elif action == self.op_stab:
            if self.st[self.m_temp] == 1 and self.st[self.m_cat] == 1:
                self.st[self.m_pure] = 1

        if self.rng_n.random() < 0.45:
            self.st[self.m_bubble] = 1 - self.st[self.m_bubble]

        if all(self.st[k] == 1 for k in (self.m_temp, self.m_base, self.m_cat, self.m_pure)):
            self.won = True
        return dict(self.st), self.won


class DelayedReactorWorld(World):
    """Messy real-number world: 3 unlabeled dials (1..8), smooth noisy peaks, 1 immediate, 1 lag-2 delayed, 1 decoy."""

    def __init__(self, world_id: int, seed: int, target_score: float = 42.0):
        self.name = "DelayedReactor"
        self.world_type = "continuous_dials"
        self.world_id = world_id
        self.target_score = target_score
        rng = random.Random(seed)
        dials = [0, 1, 2]
        rng.shuffle(dials)
        self.d_immediate, self.d_delayed, self.d_decoy = dials
        self.peak_imm = rng.randint(1, 8)
        self.peak_del = rng.randint(1, 8)
        self.noise_rng = random.Random(seed * 53 + 19)
        self.reset()

    def reset(self) -> Dict[str, Any]:
        self.dials = [4, 4, 4]
        self.delay_pipe = deque([4, 4], maxlen=2)
        self.effective_delayed = 4
        self.steps = 0
        self.won = False
        return self._obs()

    def _score(self) -> float:
        s_imm = max(0.0, 25.0 - 4.5 * abs(self.dials[self.d_immediate] - self.peak_imm))
        s_del = max(0.0, 25.0 - 4.5 * abs(self.effective_delayed - self.peak_del))
        noise = self.noise_rng.uniform(-2.0, 2.0)
        return round(max(0.0, min(50.0, s_imm + s_del + noise)), 2)

    def _obs(self) -> Dict[str, Any]:
        return {
            "dials": tuple(self.dials),
            "score": self._score(),
            "target": self.target_score,
        }

    def available_actions(self) -> List[Tuple[int, int]]:
        return [(d, v) for d in range(3) for v in range(1, 9)]

    def step(self, action: Any) -> Tuple[Dict[str, Any], bool]:
        """action = (dial_idx, new_val in 1..8) or 'WAIT' / None."""
        self.steps += 1
        self.effective_delayed = self.delay_pipe[0]
        if action is not None and action != "WAIT":
            d, val = action
            self.dials[int(d)] = max(1, min(8, int(val)))
        self.delay_pipe.append(self.dials[self.d_delayed])
        obs = self._obs()
        if obs["score"] >= self.target_score:
            self.won = True
        return obs, self.won
