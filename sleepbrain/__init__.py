"""SleepBrain v0.4 — Verify-First & Sleep-Memory Co-Processor for AI Agents."""

from sleepbrain.world import (
    World,
    ControlPanelWorld,
    AlchemyLabWorld,
    DelayedReactorWorld,
)
from sleepbrain.memory import SleepPlaybook
from sleepbrain.verifier import VerifyFirstGate, VerifiedRule
from sleepbrain.brain import SleepBrain, RunSummary
from sleepbrain.llm_adapter import LocalQwenAdapter, OpenAIAdapter

__version__ = "0.4.0"

__all__ = [
    "World",
    "ControlPanelWorld",
    "AlchemyLabWorld",
    "DelayedReactorWorld",
    "SleepPlaybook",
    "VerifyFirstGate",
    "VerifiedRule",
    "SleepBrain",
    "RunSummary",
    "LocalQwenAdapter",
    "OpenAIAdapter",
]
