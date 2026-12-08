"""
v0.2 Unfamiliar-World & Adversarial Rule-Inversion Benchmark.

Zero semantic labels leaked to the agent:
- Every entity has only an opaque entity ID ('e0', 'e1', ...) and an opaque
  integer visual appearance code (0..9), randomized per world.
- Worlds 1..25: Standard continual curriculum (1-3 compositional mechanisms
  + autonomous cycling distractor).
- Worlds 26..40: ADVERSARIAL RULE-INVERSION worlds where the previously
  non-causal cycling entity IS the true causal switch, and a static entity
  is an inert decoy — directly testing whether a continual learner can
  override its own consolidated Sleep priors on contradiction!
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple
import random

DIRS = {"UP": (-1, 0), "DOWN": (1, 0), "LEFT": (0, -1), "RIGHT": (0, 1)}


@dataclass
class WorldSpecV2:
    world_id: int
    adversarial: bool
    size: int
    mechanisms: List[str]
    id_map: Dict[str, str]             # canonical role -> opaque 'e0', 'e1', ...
    visual_map: Dict[str, Tuple[int, int]]  # canonical role -> (code_state0, code_state1)
    walls: Set[Tuple[int, int]]
    start: Tuple[int, int]
    goal: Tuple[int, int]
    objects: Dict[str, Tuple[int, int]]
    true_relations: Set[Tuple[str, str, str]]  # (src_eid, relation, tgt_eid)


class OpaqueWorld:
    """Interactive world exposing ONLY opaque entity IDs and integer visual codes."""

    def __init__(self, spec: WorldSpecV2):
        self.spec = spec
        self.reset()

    def reset(self) -> dict:
        self.pos = self.spec.start
        self.steps = 0
        self.won = False
        self.inventory: Set[str] = set()
        self.obj_pos: Dict[str, Optional[Tuple[int, int]]] = dict(self.spec.objects)
        self.switch_on = False
        self.door_unlocked = False
        self.gate_open = False
        self.cycle_phase = 0
        self.last_blocked_pos: Optional[Tuple[int, int]] = None
        return self.observe()

    def _passable(self, r: int, c: int) -> bool:
        if not (0 <= r < self.spec.size and 0 <= c < self.spec.size):
            return False
        if (r, c) in self.spec.walls:
            return False
        if "switch_barrier" in self.spec.mechanisms and not self.switch_on:
            if (r, c) == self.obj_pos.get("barrier"):
                return False
        if "key_door" in self.spec.mechanisms and not self.door_unlocked:
            if (r, c) == self.obj_pos.get("door"):
                return False
        if "plate_gate" in self.spec.mechanisms and not self.gate_open:
            if (r, c) == self.obj_pos.get("gate"):
                return False
        return True

    def observe(self) -> dict:
        """Purely opaque observation: no role names, no 'closed'/'idle'/'phase' strings!"""
        imap = self.spec.id_map
        vmap = self.spec.visual_map
        entities: Dict[str, Tuple[int, int]] = {}
        visuals: Dict[str, int] = {}

        for role, pos in self.obj_pos.items():
            if pos is None:
                continue
            eid = imap[role]
            entities[eid] = pos
            v0, v1 = vmap[role]
            if role == "switch":
                if self.spec.adversarial:
                    # Adversarial world: the TRUE switch ALSO cycles spontaneously!
                    visuals[eid] = (v1 if self.cycle_phase else v0) if not self.switch_on else (v1 + 1) % 10
                else:
                    visuals[eid] = v1 if self.switch_on else v0
            elif role == "barrier":
                visuals[eid] = v1 if self.switch_on else v0
            elif role == "door":
                visuals[eid] = v1 if self.door_unlocked else v0
            elif role == "gate":
                visuals[eid] = v1 if self.gate_open else v0
            elif role == "plate":
                visuals[eid] = v1 if self.gate_open else v0
            elif role == "distractor":
                if self.spec.adversarial:
                    # Adversarial world: decoy is static (looks like an old switch!)
                    visuals[eid] = v0
                else:
                    visuals[eid] = v1 if self.cycle_phase else v0
            else:
                visuals[eid] = v0

        return {
            "pos": self.pos,
            "goal": self.spec.goal,
            "walls": self.spec.walls,
            "size": self.spec.size,
            "entities": entities,
            "visuals": visuals,
            "inventory": tuple(sorted(self.inventory)),
            "last_blocked_pos": self.last_blocked_pos,
            "won": self.won,
            "steps": self.steps,
        }

    def step(self, action: str) -> Tuple[dict, bool]:
        self.steps += 1
        self.last_blocked_pos = None

        # Autonomous cycling every odd step
        if self.steps % 2 == 1:
            self.cycle_phase = 1 - self.cycle_phase

        if action in DIRS:
            dr, dc = DIRS[action]
            nr, nc = self.pos[0] + dr, self.pos[1] + dc

            if "plate_gate" in self.spec.mechanisms and (nr, nc) == self.obj_pos.get("block"):
                br, bc = nr + dr, nc + dc
                if self._passable(br, bc) and (br, bc) not in [
                    p for k, p in self.obj_pos.items() if k != "plate" and p is not None
                ]:
                    self.obj_pos["block"] = (br, bc)
                    self.pos = (nr, nc)
                    self.gate_open = (self.obj_pos["block"] == self.obj_pos["plate"])
                else:
                    self.last_blocked_pos = (nr, nc)
            elif self._passable(nr, nc):
                self.pos = (nr, nc)
            else:
                self.last_blocked_pos = (nr, nc)

        elif action == "INTERACT":
            adj = {self.pos} | {(self.pos[0] + dr, self.pos[1] + dc) for dr, dc in DIRS.values()}
            if "switch_barrier" in self.spec.mechanisms:
                if self.obj_pos.get("switch") in adj:
                    self.switch_on = not self.switch_on
            if "key_door" in self.spec.mechanisms:
                key_eid = self.spec.id_map["key"]
                if self.obj_pos.get("key") in adj:
                    self.inventory.add(key_eid)
                    self.obj_pos["key"] = None
                elif self.obj_pos.get("door") in adj and key_eid in self.inventory:
                    self.door_unlocked = True

        if self.pos == self.spec.goal:
            self.won = True

        return self.observe(), self.won


def generate_suite_v2(n_standard: int = 25, n_adversarial: int = 15, seed: int = 101) -> List[WorldSpecV2]:
    rng = random.Random(seed)
    suite: List[WorldSpecV2] = []
    total = n_standard + n_adversarial

    std_templates = [
        ["switch_barrier", "distractor"],
        ["key_door", "distractor"],
        ["plate_gate", "distractor"],
        ["switch_barrier", "key_door", "distractor"],
        ["switch_barrier", "plate_gate", "distractor"],
        ["key_door", "plate_gate", "distractor"],
    ]
    # Adversarial worlds always include switch_barrier (where the cycling object IS the switch!)
    adv_templates = [
        ["switch_barrier", "distractor"],
        ["switch_barrier", "key_door", "distractor"],
        ["switch_barrier", "plate_gate", "distractor"],
    ]

    for wid in range(total):
        adversarial = wid >= n_standard
        if not adversarial:
            mechs = std_templates[wid % 3] if wid < 9 else std_templates[3 + (wid % 3)]
        else:
            mechs = adv_templates[(wid - n_standard) % len(adv_templates)]

        size = 7
        walls: Set[Tuple[int, int]] = set()
        choke1 = rng.choice([1, 3, 5])
        for c in range(size):
            if c != choke1:
                walls.add((3, c))

        active_mechs = [m for m in mechs if m != "distractor"]
        choke2 = rng.choice([1, 3, 5])
        if len(active_mechs) >= 2:
            for c in range(size):
                if c != choke2:
                    walls.add((5, c))

        start = (0, rng.choice([0, 2, 4, 6]))
        goal = (6, rng.choice([0, 2, 4, 6]))

        roles = ["switch", "barrier", "key", "door", "block", "plate", "gate", "distractor"]
        shuffled_ids = [f"e{i}" for i in range(len(roles))]
        rng.shuffle(shuffled_ids)
        id_map = dict(zip(roles, shuffled_ids))

        # Assign completely random opaque visual appearance pairs (v0, v1)
        visual_map: Dict[str, Tuple[int, int]] = {}
        for r in roles:
            v0 = rng.randint(0, 8)
            v1 = (v0 + rng.randint(1, 7)) % 10
            visual_map[r] = (v0, v1)

        used = {start, goal} | walls
        objects: Dict[str, Tuple[int, int]] = {}
        true_rels: Set[Tuple[str, str, str]] = set()

        def pick_cell(rows: List[int]) -> Tuple[int, int]:
            cands = [(r, c) for r in rows for c in range(size) if (r, c) not in used]
            p = rng.choice(cands)
            used.add(p)
            return p

        blocker_slots = [(3, choke1), (5, choke2)]
        for idx, m in enumerate(active_mechs):
            bslot = blocker_slots[idx]
            used.add(bslot)
            r_choices = [0, 1, 2] if idx == 0 else [4]
            if m == "switch_barrier":
                objects["barrier"] = bslot
                objects["switch"] = pick_cell(r_choices)
                true_rels.add((id_map["switch"], "toggles", id_map["barrier"]))
            elif m == "key_door":
                objects["door"] = bslot
                objects["key"] = pick_cell(r_choices)
                true_rels.add((id_map["key"], "unlocks", id_map["door"]))
            elif m == "plate_gate":
                objects["gate"] = bslot
                # Place block & plate cleanly in room 0 with guaranteed push-from cell
                b_cands = [(1, c) for c in range(1, size - 1) if (1, c) not in used]
                b_pos = rng.choice(b_cands)
                used.add(b_pos)
                p_cands = [
                    (b_pos[0] + dr, b_pos[1] + dc)
                    for dr, dc in [(0, 1), (0, -1), (1, 0)]
                    if (0 <= b_pos[0] + dr <= 2) and (0 <= b_pos[1] + dc < size)
                    and (b_pos[0] + dr, b_pos[1] + dc) not in used
                    and (0 <= b_pos[0] - dr <= 2) and (0 <= b_pos[1] - dc < size)
                    and (b_pos[0] - dr, b_pos[1] - dc) not in used
                ]
                p_pos = rng.choice(p_cands)
                used.add(p_pos)
                objects["block"] = b_pos
                objects["plate"] = p_pos
                true_rels.add((id_map["block"], "presses_to_open", id_map["gate"]))

        if "distractor" in mechs:
            objects["distractor"] = pick_cell([0, 1, 2])

        suite.append(WorldSpecV2(
            world_id=wid,
            adversarial=adversarial,
            size=size,
            mechanisms=mechs,
            id_map=id_map,
            visual_map=visual_map,
            walls=walls,
            start=start,
            goal=goal,
            objects=objects,
            true_relations=true_rels,
        ))

    return suite
