"""
Procedural Unfamiliar-World Benchmark for Test-Time Continual Learning.

Designed to capture the core cognitive challenges of ARC-AGI-3:
- Zero instructions: surface symbols/colors are randomized per world.
- Hidden causal mechanisms: switches, barriers, keys, locked doors, pushable
  blocks, pressure plates, and distractors (spurious correlations that punish
  premature rule commitment).
- Continual sequence (Worlds 1..30): later worlds recombine mechanisms under
  brand-new surface symbols and layouts, testing true cross-world abstraction
  and transfer.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
import random


ACTIONS = ["UP", "DOWN", "LEFT", "RIGHT", "INTERACT"]
DIRS = {"UP": (-1, 0), "DOWN": (1, 0), "LEFT": (0, -1), "RIGHT": (0, 1)}


@dataclass
class WorldSpec:
    world_id: int
    size: int
    mechanisms: List[str]  # subset of: 'switch_barrier', 'key_door', 'plate_gate', 'distractor'
    # Surface symbol mapping (randomized per world so agents cannot memorize names/colors)
    sym_map: Dict[str, str]
    walls: Set[Tuple[int, int]]
    start: Tuple[int, int]
    goal: Tuple[int, int]
    objects: Dict[str, Tuple[int, int]]  # canonical_role -> initial (r, c)
    # True causal rules for ground-truth evaluation of committed beliefs
    true_relations: Set[Tuple[str, str, str]]  # (source_sym, relation, target_sym)


class UnfamiliarWorld:
    """Interactive grid world with hidden causal rules and randomized surface symbols."""

    def __init__(self, spec: WorldSpec):
        self.spec = spec
        self.reset()

    def reset(self):
        self.pos = self.spec.start
        self.steps = 0
        self.won = False
        self.inventory: Set[str] = set()
        self.obj_pos: Dict[str, Tuple[int, int]] = dict(self.spec.objects)
        # Dynamic states of mechanisms
        self.switch_on = False
        self.door_unlocked = False
        self.gate_open = False
        self.distractor_phase = 0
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
        """Return purely surface-level observation (canonical roles are HIDDEN)."""
        smap = self.spec.sym_map
        visible_objs: Dict[str, Tuple[int, int]] = {}
        states: Dict[str, str] = {}

        for role, pos in self.obj_pos.items():
            if pos is None:
                continue
            sym = smap[role]
            visible_objs[sym] = pos
            if role == "switch":
                states[sym] = "active" if self.switch_on else "idle"
            elif role == "barrier":
                states[sym] = "open" if self.switch_on else "closed"
            elif role == "door":
                states[sym] = "open" if self.door_unlocked else "closed"
            elif role == "gate":
                states[sym] = "open" if self.gate_open else "closed"
            elif role == "plate":
                states[sym] = "pressed" if self.gate_open else "idle"
            elif role == "distractor":
                states[sym] = f"phase_{self.distractor_phase}"
            else:
                states[sym] = "present"

        return {
            "pos": self.pos,
            "goal": self.spec.goal,
            "walls": self.spec.walls,
            "size": self.spec.size,
            "objects": visible_objs,
            "states": states,
            "inventory": tuple(sorted(self.inventory)),
            "won": self.won,
            "steps": self.steps,
        }

    def step(self, action: str) -> Tuple[dict, bool]:
        self.steps += 1
        # Distractor toggles periodically on every 2nd step (spurious correlation trap!)
        if "distractor" in self.spec.mechanisms:
            if self.steps % 2 == 1:
                self.distractor_phase = 1 - self.distractor_phase

        if action in DIRS:
            dr, dc = DIRS[action]
            nr, nc = self.pos[0] + dr, self.pos[1] + dc

            # Check pushable block
            if "plate_gate" in self.spec.mechanisms and (nr, nc) == self.obj_pos.get("block"):
                br, bc = nr + dr, nc + dc
                if self._passable(br, bc) and (br, bc) not in [
                    p for k, p in self.obj_pos.items() if k != "plate" and p is not None
                ]:
                    self.obj_pos["block"] = (br, bc)
                    self.pos = (nr, nc)
                    self.gate_open = (self.obj_pos["block"] == self.obj_pos["plate"])
            elif self._passable(nr, nc):
                self.pos = (nr, nc)

        elif action == "INTERACT":
            # Interact with object at current cell or adjacent cell
            adj = {self.pos} | {(self.pos[0] + dr, self.pos[1] + dc) for dr, dc in DIRS.values()}

            if "switch_barrier" in self.spec.mechanisms:
                if self.obj_pos.get("switch") in adj:
                    self.switch_on = not self.switch_on

            if "key_door" in self.spec.mechanisms:
                key_sym = self.spec.sym_map["key"]
                if self.obj_pos.get("key") in adj:
                    self.inventory.add(key_sym)
                    self.obj_pos["key"] = None
                elif self.obj_pos.get("door") in adj and key_sym in self.inventory:
                    self.door_unlocked = True

            if "distractor" in self.spec.mechanisms:
                # Interacting near distractor does NOTHING causally, though its phase
                # may happen to flip on odd steps (creating a classic spurious correlation!)
                pass

        if self.pos == self.spec.goal:
            self.won = True

        return self.observe(), self.won


SYMBOL_POOL = [
    "amber", "cobalt", "crimson", "emerald", "indigo", "jade", "ochre",
    "quartz", "saffron", "teal", "umber", "violet", "zinc", "coral",
    "flint", "ivory", "moss", "onyx", "pearl", "ruby"
]


def generate_world_suite(n_worlds: int = 30, seed: int = 42) -> List[WorldSpec]:
    """Generate a curriculum of 30 unfamiliar worlds with randomized symbols & mechanisms."""
    rng = random.Random(seed)
    suite: List[WorldSpec] = []

    mech_templates = [
        ["switch_barrier", "distractor"],
        ["key_door", "distractor"],
        ["plate_gate", "distractor"],
        ["switch_barrier", "key_door", "distractor"],
        ["switch_barrier", "plate_gate", "distractor"],
        ["key_door", "plate_gate", "distractor"],
        ["switch_barrier", "key_door", "plate_gate", "distractor"],
    ]

    for wid in range(n_worlds):
        # Gradually increase compositional complexity from single to multi-mechanism worlds
        if wid < 9:
            mechs = mech_templates[wid % 3]
        elif wid < 21:
            mechs = mech_templates[3 + (wid % 3)]
        else:
            mechs = mech_templates[6]

        size = 7
        # Build a clean 2-room or 3-room layout separated by horizontal wall(s)
        # so the agent MUST trigger the hidden mechanisms to reach the goal!
        walls: Set[Tuple[int, int]] = set()
        # Room divider at row 3 with a single choke point
        choke_col = rng.choice([1, 3, 5])
        for c in range(size):
            if c != choke_col:
                walls.add((3, c))

        # Second divider at row 5 if 2+ mechanisms
        active_mechs = [m for m in mechs if m != "distractor"]
        choke_col2 = rng.choice([1, 3, 5])
        if len(active_mechs) >= 2:
            for c in range(size):
                if c != choke_col2:
                    walls.add((5, c))

        start = (0, rng.choice([0, 2, 4, 6]))
        goal = (6, rng.choice([0, 2, 4, 6]))

        # Assign unique randomized surface symbols (zero name leakage!)
        roles = ["switch", "barrier", "key", "door", "block", "plate", "gate", "distractor"]
        chosen_syms = rng.sample(SYMBOL_POOL, len(roles))
        sym_map = dict(zip(roles, chosen_syms))

        objects: Dict[str, Tuple[int, int]] = {}
        used = {start, goal} | walls

        def pick_cell(rows: List[int], avoid_edges: bool = False) -> Tuple[int, int]:
            cands = [
                (r, c) for r in rows for c in range(size)
                if (r, c) not in used
                and (not avoid_edges or (1 <= r <= size - 2 and 1 <= c <= size - 2))
            ]
            pos = rng.choice(cands)
            used.add(pos)
            return pos

        # Place blockers strictly on choke points so mechanisms are genuinely required
        blocker_slots = [(3, choke_col)]
        if len(active_mechs) >= 2:
            blocker_slots.append((5, choke_col2))
        if len(active_mechs) == 3:
            # Put a 3rd choke right above the goal
            g_r, g_c = goal
            blocker_slots.append((5, choke_col2))
            # Instead, place 3rd blocker adjacent to choke 1 at (4, choke_col) and wall off row 4?
            # Simpler & guaranteed solvable: wall off goal's neighbors except (6, goal_entry)
            entry_c = g_c - 1 if g_c > 0 else g_c + 1
            for dr, dc in DIRS.values():
                nr, nc = g_r + dr, g_c + dc
                if 0 <= nr < size and 0 <= nc < size and (nr, nc) != (g_r, entry_c) and (nr, nc) not in used:
                    walls.add((nr, nc))
                    used.add((nr, nc))
            blocker_slots[2] = (g_r, entry_c)

        # Assign each active mechanism to a room + blocker slot
        room_rows = [[0, 1, 2], [4], [4]]
        true_rels: Set[Tuple[str, str, str]] = set()

        for idx, m in enumerate(active_mechs):
            bslot = blocker_slots[idx]
            used.add(bslot)
            r_choices = [0, 1, 2] if idx == 0 else [4]
            if m == "switch_barrier":
                objects["barrier"] = bslot
                objects["switch"] = pick_cell(r_choices)
                true_rels.add((sym_map["switch"], "toggles", sym_map["barrier"]))
            elif m == "key_door":
                objects["door"] = bslot
                objects["key"] = pick_cell(r_choices)
                true_rels.add((sym_map["key"], "unlocks", sym_map["door"]))
            elif m == "plate_gate":
                objects["gate"] = bslot
                # Block & plate placed in room 0 (rows 0..2) so block has push room!
                # Pick block on row 1, cols 1..5 so it can always be pushed onto plate
                b_cands = [(1, c) for c in range(1, size - 1) if (1, c) not in used]
                b_pos = rng.choice(b_cands)
                used.add(b_pos)
                # Plate 1 step away horizontally or vertically inside room 0
                p_cands = [
                    (b_pos[0] + dr, b_pos[1] + dc)
                    for dr, dc in [(0, 1), (0, -1), (1, 0)]
                    if (0 <= b_pos[0] + dr <= 2)
                    and (0 <= b_pos[1] + dc < size)
                    and (b_pos[0] + dr, b_pos[1] + dc) not in used
                    # Ensure opposite cell (push-from cell) is also free!
                    and (0 <= b_pos[0] - dr <= 2)
                    and (0 <= b_pos[1] - dc < size)
                    and (b_pos[0] - dr, b_pos[1] - dc) not in used
                ]
                p_pos = rng.choice(p_cands)
                used.add(p_pos)
                objects["block"] = b_pos
                objects["plate"] = p_pos
                true_rels.add((sym_map["block"], "presses_to_open", sym_map["gate"]))

        if "distractor" in mechs:
            objects["distractor"] = pick_cell([0, 1, 2])

        suite.append(WorldSpec(
            world_id=wid,
            size=size,
            mechanisms=mechs,
            sym_map=sym_map,
            walls=walls,
            start=start,
            goal=goal,
            objects=objects,
            true_relations=true_rels,
        ))

    return suite
