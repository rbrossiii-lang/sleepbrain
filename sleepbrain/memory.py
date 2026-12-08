"""
SleepPlaybook: Persistent cross-domain memory & reusable multi-step skills
consolidated between sessions ("Sleep").
"""

from dataclasses import dataclass, field
from typing import Dict, List
import json
import os


@dataclass
class SleepPlaybook:
    worlds_completed: int = 0
    noise_seen_rate: float = 0.0
    skills: Dict[str, int] = field(default_factory=dict)
    lessons: List[str] = field(default_factory=list)

    def has_skill(self, skill_name: str) -> bool:
        return self.skills.get(skill_name, 0) > 0

    def record_skill(self, skill_name: str, plain_english_lesson: str):
        self.skills[skill_name] = self.skills.get(skill_name, 0) + 1
        if plain_english_lesson not in self.lessons:
            self.lessons.append(plain_english_lesson)

    def update_noise_rate(self, spotted_noise: bool):
        n = self.worlds_completed
        hit = 1.0 if spotted_noise else 0.0
        self.noise_seen_rate = ((n - 1) * self.noise_seen_rate + hit) / max(1, n)

    def render_for_ai(self) -> str:
        if not self.lessons:
            return "No saved lessons from past worlds yet."
        lines = "\n".join(f"- {l}" for l in self.lessons)
        return f"Saved Sleep Lessons (from {self.worlds_completed} past worlds):\n{lines}"

    def save(self, path: str = "sleep_playbook.json"):
        with open(path, "w") as f:
            json.dump({
                "worlds_completed": self.worlds_completed,
                "noise_seen_rate": round(self.noise_seen_rate, 4),
                "skills": self.skills,
                "lessons": self.lessons,
            }, f, indent=2)

    @classmethod
    def load(cls, path: str = "sleep_playbook.json") -> "SleepPlaybook":
        if not os.path.exists(path):
            return cls()
        with open(path) as f:
            d = json.load(f)
        return cls(
            worlds_completed=d.get("worlds_completed", 0),
            noise_seen_rate=d.get("noise_seen_rate", 0.0),
            skills=d.get("skills", {}),
            lessons=d.get("lessons", []),
        )
