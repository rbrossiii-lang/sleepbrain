"""
SleepBrain v1.5.0: Background Dream Watch Daemon (`DreamWatchDaemon`).

Continuously monitors a SQLite WAL workspace (`mutation_seq` + pending queues)
and runs Sleep consolidation in the background without blocking Wake callers:
  - Debounced consolidation after bursts with an anti-starvation `max_batch_wait_s` cap
  - Cross-process exclusive `"sleep_consolidation"` lease + heartbeat renewal
  - Automatic stale-claim recovery after worker crashes (`reclaim_stale_claims`)
  - Pure-read idle polling (`0` write transactions when queue is calm)
  - Graceful `SIGINT`/`SIGTERM` & thread `stop()` shutdown + PASSIVE WAL checkpoints
"""

from dataclasses import asdict, dataclass, field
import math
import os
import signal
import socket
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from sleepbrain.skill_store import SkillStore


def _utc_now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _validate_pos_float(val: Any, name: str, allow_zero: bool = False) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"`{name}` must be a finite number")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"`{name}` must be finite")
    if allow_zero:
        if fval < 0.0:
            raise ValueError(f"`{name}` must be >= 0")
    else:
        if fval <= 0.0:
            raise ValueError(f"`{name}` must be > 0")
    return fval


@dataclass
class WatchConfig:
    poll_interval_s: float = 0.25
    idle_debounce_s: float = 0.4
    max_batch_wait_s: float = 2.0
    expiry_days: int = 3
    min_uses: int = 2
    min_chain_occurrences: int = 2
    lease_ttl_s: float = 30.0
    stale_claim_s: float = 300.0
    wait_for_lease_s: float = 0.0
    checkpoint_every_n_cycles: int = 10
    day: Optional[int] = None
    day_auto: bool = False
    max_cycles: Optional[int] = None

    def __post_init__(self):
        self.poll_interval_s = _validate_pos_float(self.poll_interval_s, "poll_interval_s")
        self.idle_debounce_s = _validate_pos_float(self.idle_debounce_s, "idle_debounce_s", allow_zero=True)
        self.max_batch_wait_s = _validate_pos_float(self.max_batch_wait_s, "max_batch_wait_s", allow_zero=True)
        self.lease_ttl_s = _validate_pos_float(max(2.0, self.lease_ttl_s), "lease_ttl_s")
        self.stale_claim_s = _validate_pos_float(self.stale_claim_s, "stale_claim_s")
        self.wait_for_lease_s = _validate_pos_float(self.wait_for_lease_s, "wait_for_lease_s", allow_zero=True)
        if self.expiry_days < 0:
            raise ValueError("`expiry_days` must be >= 0")
        if self.min_uses < 1:
            raise ValueError("`min_uses` must be >= 1")
        if self.min_chain_occurrences < 1:
            raise ValueError("`min_chain_occurrences` must be >= 1")
        if self.checkpoint_every_n_cycles < 1:
            raise ValueError("`checkpoint_every_n_cycles` must be >= 1")
        if self.day is not None and self.day < 1:
            raise ValueError("`day` must be >= 1")
        if self.max_cycles is not None and self.max_cycles < 1:
            raise ValueError("`max_cycles` must be >= 1")


@dataclass
class WatchCycleResult:
    cycle_num: int
    ran_sleep: bool
    skipped_reason: str = ""
    day: int = 1
    compiled: List[str] = field(default_factory=list)
    fused: List[str] = field(default_factory=list)
    healed: List[str] = field(default_factory=list)
    quarantined: List[str] = field(default_factory=list)
    pruned: List[str] = field(default_factory=list)
    failed_traces: List[str] = field(default_factory=list)
    reclaimed_claims: Dict[str, int] = field(default_factory=dict)
    duration_ms: float = 0.0
    mutation_seq: int = 0
    catalog_digest: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def read_watch_status(workspace_dir_or_store: Any) -> Dict[str, Any]:
    """Read persisted watch daemon status, lease ownership, and pending queue metrics."""
    created_store = False
    if isinstance(workspace_dir_or_store, SkillStore):
        store = workspace_dir_or_store
    elif isinstance(workspace_dir_or_store, str):
        db_path = (
            workspace_dir_or_store
            if workspace_dir_or_store.endswith(".db")
            else os.path.join(workspace_dir_or_store, "store.db")
        )
        store = SkillStore(db_path)
        created_store = True
    else:
        raise ValueError("`workspace_dir_or_store` must be a workspace path or SkillStore")

    try:
        watch_state = store.get_watch_state() or {
            "active": False,
            "pid": None,
            "owner_id": None,
            "cycles_completed": 0,
        }
        lease = store.get_lease("sleep_consolidation")
        pending = store.get_pending_counts()
        return {
            "watch_state": watch_state,
            "lease": lease,
            "pending": pending,
            "current_day": store.get_current_day(default=1),
            "mutation_seq": store.get_mutation_seq(),
            "catalog_digest": store.get_active_catalog_digest(),
        }
    finally:
        if created_store:
            store.close()


class DreamWatchDaemon:
    """
    Background Dream Consolidation Daemon operating safely over SQLite WAL.

    May be run:
      - In-process on a background thread via `daemon.start()` / `daemon.stop()`
      - Synchronously in its own OS process via `sleepbrain watch` (`run_forever`)
      - Single-shot via `daemon.run_once(force=...)`
    """

    def __init__(
        self,
        engine: Optional[Any] = None,
        workspace_dir: Optional[str] = None,
        config: Optional[WatchConfig] = None,
        llm_fn: Optional[Callable[[str], str]] = None,
        timeout_s: float = 3.0,
        on_cycle: Optional[Callable[[WatchCycleResult], None]] = None,
    ):
        if engine is None:
            from sleepbrain.sdk import SleepBrainEngine
            ws = workspace_dir or ".sleepbrain"
            self.engine = SleepBrainEngine(workspace_dir=ws, llm_fn=llm_fn, timeout_s=timeout_s)
            self._owns_engine = True
        else:
            self.engine = engine
            self._owns_engine = False

        self.store: SkillStore = self.engine.store
        self.config = config or WatchConfig()
        self.on_cycle = on_cycle
        self.owner_id = f"watch:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._stopped_done_event = threading.Event()
        self._stopped_done_event.set()
        self._thread: Optional[threading.Thread] = None
        self._runner_thread: Optional[threading.Thread] = None
        self._running = False
        self._cycles_completed = 0
        self._sleep_runs = 0
        self._started_at: Optional[str] = None
        self._last_cycle: Optional[WatchCycleResult] = None
        self._last_error: Optional[str] = None

        self._last_settled_seq: Optional[int] = None
        self._last_settled_sig: Optional[Tuple[int, int, int, int]] = None
        self._last_seen_seq: Optional[int] = None
        self._last_change_at: Optional[float] = None
        self._dirty_since: Optional[float] = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return bool(self._running or (self._thread is not None and self._thread.is_alive()))

    def _has_local_pending_traces(self) -> bool:
        lock = getattr(self.engine, "_lock", None)
        if lock is not None:
            with lock:
                return bool(getattr(self.engine, "pending_traces", None))
        return bool(getattr(self.engine, "pending_traces", None))

    def _persist_state(self, active: bool, extra: Optional[Dict[str, Any]] = None) -> None:
        state: Dict[str, Any] = {
            "active": bool(active),
            "pid": os.getpid(),
            "owner_id": self.owner_id,
            "started_at": self._started_at or _utc_now_iso(),
            "last_tick_at": _utc_now_iso(),
            "cycles_completed": self._cycles_completed,
            "sleep_runs": self._sleep_runs,
            "mutation_seq": self.store.get_mutation_seq(),
            "catalog_digest": self.store.get_active_catalog_digest(),
        }
        if self._last_cycle is not None:
            state["last_cycle"] = self._last_cycle.to_dict()
        if self._last_error is not None:
            state["last_error"] = self._last_error
        if extra:
            state.update(extra)
        try:
            self.store.set_watch_state(state)
        except Exception:
            pass

    def _target_day(self, for_forced: bool = False) -> Optional[int]:
        if self.config.day is not None:
            return self.config.day
        if for_forced:
            return self.store.get_current_day(default=1)
        return None

    def run_once(self, force: bool = False) -> WatchCycleResult:
        """
        Evaluate pending Wake activity once via an atomic WAL MVCC snapshot
        and run Sleep consolidation if ready (or unconditionally if `force=True`).
        Thread- and multi-process-safe.
        """
        t0 = time.perf_counter()
        with self._lock:
            self._cycles_completed += 1
            cycle_idx = self._cycles_completed

        now = time.monotonic()
        snap = self.store.get_watch_snapshot()
        counts = snap["pending"]
        reclaimed: Dict[str, int] = {"traces": 0, "drifts": 0, "chains": 0}
        if counts.get("processing_claims", 0) > 0 or force:
            reclaimed = self.store.reclaim_stale_claims(stale_after_s=self.config.stale_claim_s)
            if any(reclaimed.values()):
                snap = self.store.get_watch_snapshot()
                counts = snap["pending"]

        seq = snap["mutation_seq"]
        cur_day = snap["current_day"]
        digest = snap["catalog_digest"]
        reclaimed_any = any(reclaimed.values())
        has_local_traces = self._has_local_pending_traces()

        # Actionable composite work = only composites whose dependencies are all active AND changed!
        q_comp_actionable = counts.get("quarantined_ready_composites", counts.get("quarantined_composites", 0))
        queue_sig = (
            int(counts["pending_traces"]),
            int(counts["pending_healable_drifts"]),
            int(counts["pending_chains"]),
            int(q_comp_actionable),
        )
        has_work = (
            counts["pending_traces"] > 0
            or counts["pending_healable_drifts"] > 0
            or counts["pending_chains"] >= self.config.min_chain_occurrences
            or q_comp_actionable > 0
            or reclaimed_any
            or has_local_traces
        )

        if not force:
            if not has_work:
                prev_seq = self._last_settled_seq
                self._last_settled_seq = seq
                self._last_settled_sig = queue_sig
                self._last_seen_seq = seq
                self._dirty_since = None
                dur = (time.perf_counter() - t0) * 1000.0
                res = WatchCycleResult(
                    cycle_num=cycle_idx,
                    ran_sleep=False,
                    skipped_reason="clean" if prev_seq == seq else "no_work",
                    day=cur_day,
                    reclaimed_claims=reclaimed,
                    duration_ms=round(dur, 2),
                    mutation_seq=seq,
                    catalog_digest=digest,
                )
                self._last_cycle = res
                return res

            if (
                seq == self._last_settled_seq
                and queue_sig == self._last_settled_sig
                and not reclaimed_any
                and not has_local_traces
            ):
                dur = (time.perf_counter() - t0) * 1000.0
                res = WatchCycleResult(
                    cycle_num=cycle_idx,
                    ran_sleep=False,
                    skipped_reason="clean",
                    day=cur_day,
                    reclaimed_claims=reclaimed,
                    duration_ms=round(dur, 2),
                    mutation_seq=seq,
                    catalog_digest=digest,
                )
                self._last_cycle = res
                return res

            # Anti-starvation debounce window (max_batch_wait_s == 0.0 triggers immediate flush)
            if self._last_seen_seq != seq or self._last_change_at is None:
                self._last_seen_seq = seq
                self._last_change_at = now
                if self._dirty_since is None:
                    self._dirty_since = now

            idle_elapsed = now - self._last_change_at
            batch_elapsed = now - (self._dirty_since or now)
            starved = (
                self.config.max_batch_wait_s <= 0.0
                or batch_elapsed >= self.config.max_batch_wait_s
            )
            if self.config.idle_debounce_s > 0 and idle_elapsed < self.config.idle_debounce_s and not starved:
                dur = (time.perf_counter() - t0) * 1000.0
                res = WatchCycleResult(
                    cycle_num=cycle_idx,
                    ran_sleep=False,
                    skipped_reason="debouncing",
                    day=cur_day,
                    reclaimed_claims=reclaimed,
                    duration_ms=round(dur, 2),
                    mutation_seq=seq,
                    catalog_digest=digest,
                )
                self._last_cycle = res
                return res

        # Run Sleep consolidation inside exclusive WAL lease
        sleep_wait = self.config.wait_for_lease_s if not force else max(5.0, self.config.wait_for_lease_s)
        try:
            diff = self.engine.sleep(
                day=self._target_day(for_forced=force),
                expiry_days=self.config.expiry_days,
                min_uses=self.config.min_uses,
                min_chain_occurrences=self.config.min_chain_occurrences,
                owner_id=self.owner_id,
                wait_for_lease_s=sleep_wait,
                lease_ttl_s=self.config.lease_ttl_s,
                skip_noop=(not force),
            )
        except RuntimeError as exc:
            if "lease" in str(exc).lower():
                snap_busy = self.store.get_watch_snapshot()
                dur = (time.perf_counter() - t0) * 1000.0
                res = WatchCycleResult(
                    cycle_num=cycle_idx,
                    ran_sleep=False,
                    skipped_reason="lease_held",
                    day=snap_busy["current_day"],
                    reclaimed_claims=reclaimed,
                    duration_ms=round(dur, 2),
                    mutation_seq=snap_busy["mutation_seq"],
                    catalog_digest=snap_busy["catalog_digest"],
                )
                self._last_cycle = res
                return res
            raise

        with self._lock:
            self._sleep_runs += 1
            runs = self._sleep_runs
            self._last_error = None

        # Advance logical day automatically ONLY when real consolidation mutations landed
        if self.config.day_auto and self.config.day is None and (diff.compiled or diff.fused or diff.healed):
            try:
                self.store.set_current_day(diff.day + 1)
            except Exception:
                pass

        # Post-sleep atomic snapshot check so concurrent Wake mutations during sleep() are NEVER swallowed
        post_snap = self.store.get_watch_snapshot()
        post_counts = post_snap["pending"]
        post_seq = post_snap["mutation_seq"]
        post_q_ready = post_counts.get("quarantined_ready_composites", 0)
        post_sig = (
            int(post_counts["pending_traces"]),
            int(post_counts["pending_healable_drifts"]),
            int(post_counts["pending_chains"]),
            int(post_q_ready),
        )
        still_has_new_work = (
            post_counts["pending_traces"] > 0
            or post_counts["pending_healable_drifts"] > 0
            or post_q_ready > 0
            or (post_counts["pending_chains"] >= self.config.min_chain_occurrences and post_sig != queue_sig)
        )
        if still_has_new_work:
            # Concurrent mutations arrived (or CAS conflicted) during Sleep: stay dirty for next tick!
            self._last_settled_seq = None
            self._last_settled_sig = None
            self._last_seen_seq = post_seq
            self._last_change_at = time.monotonic()
            self._dirty_since = self._dirty_since or self._last_change_at
        else:
            self._last_settled_seq = post_seq
            self._last_settled_sig = post_sig
            self._last_seen_seq = post_seq
            self._last_change_at = None
            self._dirty_since = None

        if runs % self.config.checkpoint_every_n_cycles == 0:
            self.store.wal_checkpoint("PASSIVE")

        dur = (time.perf_counter() - t0) * 1000.0
        res = WatchCycleResult(
            cycle_num=cycle_idx,
            ran_sleep=True,
            skipped_reason="",
            day=diff.day,
            compiled=list(diff.compiled),
            fused=list(diff.fused),
            healed=list(diff.healed),
            quarantined=list(diff.quarantined),
            pruned=list(diff.pruned),
            failed_traces=list(diff.failed_traces),
            reclaimed_claims=reclaimed,
            duration_ms=round(dur, 2),
            mutation_seq=post_seq,
            catalog_digest=post_snap["catalog_digest"],
        )
        self._last_cycle = res
        if self.on_cycle is not None:
            try:
                self.on_cycle(res)
            except Exception:
                pass
        return res

    def _worker_loop(self):
        try:
            state_tick = 0
            while not self._stop_event.is_set():
                try:
                    cycle_res = self.run_once(force=False)
                    state_tick += 1
                    if cycle_res.ran_sleep or (state_tick % 8 == 0):
                        self._persist_state(active=True)
                except Exception as exc:
                    with self._lock:
                        self._last_error = f"{type(exc).__name__}: {exc}"
                    self._persist_state(active=True)
                if self.config.max_cycles is not None and self._cycles_completed >= self.config.max_cycles:
                    break
                if self._stop_event.wait(timeout=self.config.poll_interval_s):
                    break
        finally:
            with self._lock:
                self._running = False
                self._runner_thread = None
            try:
                self.store.release_lease("sleep_consolidation", self.owner_id)
                self.store.wal_checkpoint("PASSIVE")
            except Exception:
                pass
            self._persist_state(active=False)
            self._stopped_done_event.set()

    def start(self) -> "DreamWatchDaemon":
        """Start the DreamWatchDaemon in a background daemon thread."""
        with self._lock:
            if self.is_running:
                return self
            self._stop_event.clear()
            self._stopped_done_event.clear()
            self._running = True
            self._started_at = _utc_now_iso()
            self._persist_state(active=True)
            t = threading.Thread(
                target=self._worker_loop,
                name=f"sleepbrain-watch-{os.getpid()}",
                daemon=True,
            )
            self._thread = t
            self._runner_thread = t
            t.start()
            return self

    def stop(self, timeout_s: float = 5.0) -> Dict[str, Any]:
        """Signal the daemon to stop gracefully and await clean shutdown."""
        self._stop_event.set()
        with self._lock:
            t = self._thread
            runner = self._runner_thread
            was_running = self._running
        cur_t = threading.current_thread()
        if t is not None and t is not cur_t:
            t.join(timeout=max(0.1, float(timeout_s)))
        elif was_running and runner is not None and runner is not cur_t:
            self._stopped_done_event.wait(timeout=max(0.1, float(timeout_s)))
        with self._lock:
            alive = bool(
                (t is not None and t.is_alive())
                or (self._running and runner is not None and runner is not cur_t and not self._stopped_done_event.is_set())
            )
            if not alive:
                self._running = False
                self._thread = None
                self._runner_thread = None
        snapshot: Optional[Dict[str, Any]] = None
        if not alive:
            try:
                self.store.release_lease("sleep_consolidation", self.owner_id)
                self.store.wal_checkpoint("PASSIVE")
            except Exception:
                pass
            self._persist_state(active=False)
            try:
                snapshot = self.status()
            except Exception:
                snapshot = None
            if self._owns_engine:
                try:
                    self.engine.close()
                except Exception:
                    pass
        if snapshot is not None:
            return snapshot
        try:
            return self.status()
        except Exception:
            return {
                "daemon_running": alive,
                "owner_id": self.owner_id,
                "cycles_completed": self._cycles_completed,
                "sleep_runs": self._sleep_runs,
                "last_cycle": self._last_cycle.to_dict() if self._last_cycle else None,
            }

    def run_forever(self, install_signal_handlers: bool = False) -> int:
        """
        Block in the watch loop on the calling thread (for dedicated CLI daemon
        mode). Installs clean `SIGINT`/`SIGTERM` stop handlers when called on
        the main thread with `install_signal_handlers=True`.
        """
        prev_int = None
        prev_term = None
        installed = False
        if install_signal_handlers and threading.current_thread() is threading.main_thread():
            def _handle_sig(signum, frame):
                self._stop_event.set()

            prev_int = signal.getsignal(signal.SIGINT)
            prev_term = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGINT, _handle_sig)
            signal.signal(signal.SIGTERM, _handle_sig)
            installed = True

        with self._lock:
            self._stop_event.clear()
            self._stopped_done_event.clear()
            self._running = True
            self._runner_thread = threading.current_thread()
            self._started_at = _utc_now_iso()
        self._persist_state(active=True)

        try:
            self._worker_loop()
        finally:
            if installed:
                if prev_int is not None:
                    signal.signal(signal.SIGINT, prev_int)
                if prev_term is not None:
                    signal.signal(signal.SIGTERM, prev_term)
        return self._sleep_runs

    def status(self) -> Dict[str, Any]:
        """Return live thread state + persisted SQLite WAL watch status."""
        base = read_watch_status(self.store)
        base["daemon_running"] = self.is_running
        base["owner_id"] = self.owner_id
        base["cycles_completed"] = self._cycles_completed
        base["sleep_runs"] = self._sleep_runs
        base["last_cycle"] = self._last_cycle.to_dict() if self._last_cycle else None
        if self._last_error is not None:
            base["last_error"] = self._last_error
        return base
