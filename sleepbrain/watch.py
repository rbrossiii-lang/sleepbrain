"""
SleepBrain v1.5.0: Interrupt-Safe Background Dream Watch Daemon (`sleepbrain watch`).

Continuously monitors a SleepBrain SQLite WAL workspace in the background:
  - Zero wasted CPU/subprocess work when idle (`get_work_summary()` single read query).
  - Non-blocking Sleep coordination via `WorkspaceSleepLock(..., timeout_s=0.0)` so
    background Sleep never stalls concurrent Wake agents or MCP clients and two daemons
    cannot race.
  - Crash recovery (`recover_orphaned_claims()`) restores any interrupted `processing`
    traces/chains if a prior daemon crashed or was SIGKILLed.
  - Signal-safe (`SIGINT` / `SIGTERM`) shutdown finishes the active atomic unit cleanly
    and persists live health/heartbeat telemetry to `engine_state['watch_status']`.
"""

import json
import math
import os
import signal
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from sleepbrain.sdk import SleepBrainEngine
from sleepbrain.skill_store import SkillStore, _utc_now_iso


class DreamWatchDaemon:
    """Interrupt-safe, durable background Sleep consolidation daemon."""

    def __init__(
        self,
        workspace_dir: str = ".sleepbrain",
        interval_s: float = 1.0,
        debounce_s: float = 0.0,
        expiry_days: int = 3,
        min_uses: int = 2,
        min_chain_occurrences: int = 2,
        prune_interval_cycles: int = 30,
        llm_fn: Optional[Callable[[str], str]] = None,
        timeout_s: float = 3.0,
        stop_event: Optional[threading.Event] = None,
    ):
        if (
            isinstance(interval_s, bool)
            or not isinstance(interval_s, (int, float))
            or not math.isfinite(interval_s)
            or interval_s < 0.01
        ):
            raise ValueError("`interval_s` must be a finite number >= 0.01")
        if (
            isinstance(debounce_s, bool)
            or not isinstance(debounce_s, (int, float))
            or not math.isfinite(debounce_s)
            or debounce_s < 0.0
        ):
            raise ValueError("`debounce_s` must be a finite number >= 0.0")
        if isinstance(expiry_days, bool) or not isinstance(expiry_days, int) or expiry_days < 0:
            raise ValueError("`expiry_days` must be an integer >= 0")
        if isinstance(min_uses, bool) or not isinstance(min_uses, int) or min_uses < 1:
            raise ValueError("`min_uses` must be an integer >= 1")
        if isinstance(min_chain_occurrences, bool) or not isinstance(min_chain_occurrences, int) or min_chain_occurrences < 1:
            raise ValueError("`min_chain_occurrences` must be an integer >= 1")
        if isinstance(prune_interval_cycles, bool) or not isinstance(prune_interval_cycles, int) or prune_interval_cycles < 0:
            raise ValueError("`prune_interval_cycles` must be an integer >= 0")

        self.workspace_dir = workspace_dir
        self.interval_s = float(interval_s)
        self.debounce_s = float(debounce_s)
        self.expiry_days = int(expiry_days)
        self.min_uses = int(min_uses)
        self.min_chain_occurrences = int(min_chain_occurrences)
        self.prune_interval_cycles = int(prune_interval_cycles)
        self.stop_event = stop_event or threading.Event()

        self.engine = SleepBrainEngine(
            workspace_dir=workspace_dir,
            llm_fn=llm_fn,
            timeout_s=timeout_s,
        )
        self.cycles_completed: int = 0
        self.cycles_with_work: int = 0
        self._first_cycle: bool = True
        self._daemon_id: str = f"{os.getpid()}:{id(self)}"

    def close(self):
        self.engine.close()

    def stop(self):
        self.stop_event.set()

    def _record_status(self, state: str, **extra: Any):
        payload: Dict[str, Any] = {
            "state": state,
            "pid": os.getpid(),
            "daemon_id": self._daemon_id,
            "workspace_dir": os.path.abspath(self.workspace_dir),
            "cycles_completed": self.cycles_completed,
            "cycles_with_work": self.cycles_with_work,
            "catalog_version": self.engine.store.get_catalog_version(),
            "updated_at": _utc_now_iso(),
        }
        payload.update(extra)
        try:
            self.engine.store.set_engine_state("watch_status", json.dumps(payload))
        except Exception:
            pass

    def _can_overwrite_status(self) -> bool:
        try:
            raw = self.engine.store.get_engine_state("watch_status")
            cur_status = json.loads(raw) if raw else {}
        except Exception:
            cur_status = {}
        if not isinstance(cur_status, dict) or cur_status.get("state") != "sleeping":
            return True
        owner_id = cur_status.get("daemon_id")
        if owner_id:
            return owner_id == self._daemon_id
        return cur_status.get("pid") == os.getpid()

    def has_pending_work(self, force_prune: bool = False) -> Tuple[bool, Dict[str, int], bool]:
        summary = self.engine.store.get_work_summary()
        prune_due = bool(
            force_prune
            or (
                self.prune_interval_cycles > 0
                and ((self.cycles_completed + 1) % self.prune_interval_cycles == 0)
            )
        )
        has_work = bool(
            summary["pending_traces"] > 0
            or summary["pending_chains"] > 0
            or summary.get("processing_traces", 0) > 0
            or summary.get("processing_chains", 0) > 0
            or summary["ready_drift_fixes"] > 0
            or prune_due
        )
        return has_work, summary, prune_due

    def run_cycle(self, force_prune: bool = False) -> Dict[str, Any]:
        """
        Execute a single non-blocking watch cycle:
          - If idle (and not recovering crashed worker state), skips in <2ms.
          - If work exists, tries `.sleep.lock` non-blocking (`lock_timeout_s=0.0`),
            compiles/heals/fuses pending traces/chains, exports `compiled_skills.py`,
            and persists telemetry.
        """
        t0 = time.perf_counter()
        has_work, summary, prune_due = self.has_pending_work(force_prune=force_prune)
        if not has_work and not self._first_cycle:
            self.cycles_completed += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            # Only update idle heartbeat if nobody else owns sleeping state
            if self._can_overwrite_status():
                self._record_status("idle", last_cycle_ms=elapsed_ms, work_summary=summary)
            return {
                "ran_sleep": False,
                "skipped_reason": "idle",
                "cycles_completed": self.cycles_completed,
                "catalog_version": summary["catalog_version"],
                "elapsed_ms": elapsed_ms,
                "work_summary": summary,
            }

        if self.debounce_s > 0.0 and not self.stop_event.is_set() and (
            summary["pending_traces"] > 0 or summary["pending_chains"] > 0 or summary["ready_drift_fixes"] > 0
        ):
            self.stop_event.wait(self.debounce_s)
            if self.stop_event.is_set():
                return {
                    "ran_sleep": False,
                    "skipped_reason": "stopped",
                    "cycles_completed": self.cycles_completed,
                    "catalog_version": summary["catalog_version"],
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

        cur_day = self.engine.store.get_current_day(default=1)
        try:
            diff = self.engine.sleep(
                day=cur_day,
                expiry_days=self.expiry_days,
                min_uses=self.min_uses,
                min_chain_occurrences=self.min_chain_occurrences,
                lock_timeout_s=0.0,
                monotonic_day=True,
                skip_prune=not prune_due,
                on_lock_acquired=lambda: self._record_status("sleeping", work_summary=summary),
            )
            self._first_cycle = False
            self.cycles_completed += 1
            did_mut = bool(diff.compiled or diff.fused or diff.healed or diff.pruned or diff.failed_traces)
            if did_mut:
                self.cycles_with_work += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            cat_ver = self.engine.store.get_catalog_version()
            self._record_status(
                "idle",
                last_cycle_ms=elapsed_ms,
                last_diff=diff.to_dict(),
                catalog_version=cat_ver,
            )
            return {
                "ran_sleep": True,
                "skipped_reason": None,
                "cycles_completed": self.cycles_completed,
                "cycles_with_work": self.cycles_with_work,
                "catalog_version": cat_ver,
                "elapsed_ms": elapsed_ms,
                "morning_diff": diff.to_dict(),
                "summary": diff.plain_english(),
            }
        except TimeoutError:
            self.cycles_completed += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if self._can_overwrite_status():
                self._record_status("idle", last_cycle_ms=elapsed_ms, skipped_reason="lock_busy")
            return {
                "ran_sleep": False,
                "skipped_reason": "lock_busy",
                "cycles_completed": self.cycles_completed,
                "catalog_version": self.engine.store.get_catalog_version(),
                "elapsed_ms": elapsed_ms,
            }
        except Exception as exc:
            self.cycles_completed += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._record_status(
                "error",
                last_cycle_ms=elapsed_ms,
                last_error=f"{type(exc).__name__}: {exc}",
            )
            raise

    def run_forever(self, max_cycles: Optional[int] = None, install_signals: bool = True) -> Dict[str, Any]:
        """Run the watch loop until stopped or `max_cycles` is reached."""
        old_sigint = None
        old_sigterm = None
        installed = False
        if install_signals and threading.current_thread() is threading.main_thread():
            def _handle_sig(_signum, _frame):
                self.stop_event.set()

            try:
                old_sigint = signal.getsignal(signal.SIGINT)
                old_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGINT, _handle_sig)
                signal.signal(signal.SIGTERM, _handle_sig)
                installed = True
            except Exception:
                installed = False

        self._record_status("starting")
        last_res: Dict[str, Any] = {}
        try:
            while not self.stop_event.is_set():
                last_res = self.run_cycle()
                if max_cycles is not None and self.cycles_completed >= max_cycles:
                    break
                self.stop_event.wait(self.interval_s)
        finally:
            self._record_status("stopped", stopped_at=_utc_now_iso())
            if installed:
                try:
                    signal.signal(signal.SIGINT, old_sigint)
                    signal.signal(signal.SIGTERM, old_sigterm)
                except Exception:
                    pass
            self.close()

        return {
            "stopped": True,
            "cycles_completed": self.cycles_completed,
            "cycles_with_work": self.cycles_with_work,
            "last_cycle": last_res,
        }


def get_watch_status(workspace_dir: str = ".sleepbrain") -> Dict[str, Any]:
    """Read live watch daemon status + pending work counts from a workspace."""
    db_path = os.path.join(workspace_dir, "store.db")
    if not os.path.exists(db_path):
        return {
            "workspace_dir": os.path.abspath(workspace_dir),
            "exists": False,
            "watch_status": None,
            "work_summary": None,
            "last_diff": None,
        }
    store = SkillStore(db_path)
    try:
        raw = store.get_engine_state("watch_status")
        watch_st = json.loads(raw) if raw else None
        snap = store.read_mcp_snapshot()
        return {
            "workspace_dir": os.path.abspath(workspace_dir),
            "exists": True,
            "watch_status": watch_st,
            "catalog_version": snap["catalog_version"],
            "current_day": snap["current_day"],
            "work_summary": {
                "pending_traces": snap["pending_traces"],
                "pending_chains": snap["pending_chains"],
                "pending_drift_events": snap["pending_drift_events"],
            },
            "active_skills": [s.name for s in snap["skills"] if s.status == "active"],
            "quarantined_skills": [s.name for s in snap["skills"] if s.status == "quarantined"],
            "last_diff": snap["last_diff"],
        }
    finally:
        store.close()
