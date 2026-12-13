from __future__ import annotations

import json
import multiprocessing
import threading
import uuid
from concurrent.futures import Executor, Future, ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from multiprocessing.managers import AcquirerProxy, DictProxy, ListProxy
from typing import Any

from app.benchmarking.kpis import compute_simulation_kpis
from app.benchmarking.policy_comparison import compare_dispatch_policies
from app.benchmarking.runner import _collect_metrics
from app.optimization.adaptive import AdaptiveDispatcher
from app.optimization.baseline import (
    BaselineDispatcher,
    DispatchPolicy,
    FirstFreeBaselineDispatcher,
)
from app.optimization.demand_forecasting import LightGBMDemandForecaster
from app.optimization.disruption_recovery import (
    DisruptionInjectionSpec,
    DisruptionRecoveryEngine,
)
from app.optimization.eta_model import CustomerMLETAEngine
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.optimization.joint_store_rider import JointStoreRiderPolicy
from app.optimization.rider_safety import RiderSafetyGuard
from app.optimization.store_selection import (
    BaselineRandomStorePolicy,
    InventoryAwareStoreSelectionPolicy,
    NearestStoreBaselinePolicy,
    StoreSelectionPolicy,
)
from app.optimization.vrptw_dispatcher import RollingHorizonVRPTWDispatcher
from app.schemas.simulations import (
    ComparisonSubmissionRequest,
    DispatchPolicyName,
    DisruptionInjectionRequest,
    EngineModeName,
    PresetScenarioName,
    RepositioningRequest,
    RepositioningStrategyName,
    SimulationJobStatus,
    SimulationSubmissionRequest,
    StoreSelectionPolicyName,
)
from app.simulation.engine import (
    DemandSurgeConfig,
    DigitalTwin,
    RiderStatus,
    SimulationConfig,
)
from app.simulation.repositioning import (
    RepositioningConfig,
    build_calibrated_repositioning_config,
)
from app.simulation.rider_availability import RiderDisruptionConfig
from app.simulation.scenarios import (
    build_simulation_inputs_from_scenario,
    load_preset_scenario,
)
from app.simulation.travel import BengaluruTravelModel

DEFAULT_MAX_WORKERS = 1
DEFAULT_MAX_QUEUED_JOBS = 3
DEFAULT_MAX_SNAPSHOT_FRAMES = 64
DEFAULT_MAX_TOTAL_SNAPSHOT_FRAMES = 512


class SimulationQueueFullError(Exception):
    pass


class SimulationSubmissionError(Exception):
    pass


@dataclass(frozen=True)
class _SnapshotStore:
    job_id: str
    frames: ListProxy
    metadata: DictProxy
    lock: AcquirerProxy
    max_frames_per_job: int
    max_total_frames: int
    injection_queue: ListProxy | None = None


@dataclass(frozen=True)
class _SimulationExecution:
    config: SimulationConfig
    dispatch_policy: DispatchPolicyName
    store_selection_policy: StoreSelectionPolicyName
    sla_minutes: float
    snapshot_interval_minutes: float
    rider_disruption: RiderDisruptionConfig | None
    repositioning: RepositioningConfig | None
    repositioning_strategy: RepositioningStrategyName | None
    snapshot_store: _SnapshotStore
    preset_scenario: PresetScenarioName | None = None
    engine_mode: EngineModeName | None = None
    demand_surge: DemandSurgeConfig | None = None
    travel_model: BengaluruTravelModel | None = None
    store_inventory_overrides: dict[str, dict[str, int]] | None = None
    disruption_target_store_id: str | None = None
    initial_inventory_multiplier: float = 1.0
    scheduled_injections: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class SimulationSnapshotPage:
    snapshots: tuple[dict[str, Any], ...]
    next_sequence: int
    oldest_available_sequence: int
    evicted_through_sequence: int
    retention_gap: bool


@dataclass
class _SimulationJob:
    job_id: str
    status: SimulationJobStatus
    submitted_at: datetime
    future: Future[dict[str, Any]]
    started_at: datetime | None = None
    completed_at: datetime | None = None
    summary: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    metrics: dict[str, int | float | None] | None = None
    repositioning: RepositioningRequest | None = None
    error: str | None = None
    capacity_released: bool = False
    execution: _SimulationExecution | None = None
    injected_disruptions: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class SimulationJobSnapshot:
    job_id: str
    status: SimulationJobStatus
    submitted_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    summary: dict[str, Any] | None
    result: dict[str, Any] | None
    metrics: dict[str, int | float | None] | None
    repositioning: RepositioningRequest | None
    error: str | None


@dataclass(frozen=True)
class _ComparisonExecution:
    config: SimulationConfig
    policies: tuple[DispatchPolicyName, ...]
    sla_minutes: float


@dataclass
class _ComparisonJob:
    job_id: str
    status: SimulationJobStatus
    submitted_at: datetime
    policies: tuple[DispatchPolicyName, ...]
    future: Future[dict[str, Any]]
    started_at: datetime | None = None
    completed_at: datetime | None = None
    comparison: dict[str, Any] | None = None
    error: str | None = None
    capacity_released: bool = False


@dataclass(frozen=True)
class ComparisonJobSnapshot:
    job_id: str
    status: SimulationJobStatus
    submitted_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    policies: tuple[DispatchPolicyName, ...]
    comparison: dict[str, Any] | None
    error: str | None


def _execute_comparison(execution: _ComparisonExecution) -> dict[str, Any]:
    return compare_dispatch_policies(
        execution.config,
        policies=execution.policies,
        sla_minutes=execution.sla_minutes,
    )


def _create_policies(
    dispatch_name: DispatchPolicyName,
    store_selection_name: StoreSelectionPolicyName,
    sla_minutes: float,
) -> tuple[DispatchPolicy, StoreSelectionPolicy]:
    if dispatch_name == "joint_store_rider":
        joint_policy = JointStoreRiderPolicy()
        return joint_policy, joint_policy

    dispatch_policies: dict[str, DispatchPolicy] = {
        "baseline": BaselineDispatcher(),
        "fairness_aware": FairnessAwareDispatcher(),
        "adaptive": AdaptiveDispatcher(sla_minutes=sla_minutes),
    }
    store_selection_policies: dict[str, StoreSelectionPolicy] = {
        "baseline_random": BaselineRandomStorePolicy(),
        "inventory_aware": InventoryAwareStoreSelectionPolicy(),
    }
    return (
        dispatch_policies[dispatch_name],
        store_selection_policies[store_selection_name],
    )


def _execute_simulation(execution: _SimulationExecution) -> dict[str, Any]:
    dispatch_policy, store_selection_policy = _create_policies(
        execution.dispatch_policy,
        execution.store_selection_policy,
        execution.sla_minutes,
    )
    repositioning = execution.repositioning
    demand_forecaster = None
    sync_picking = False
    vrptw_dispatcher = None
    rider_safety = None
    eta_engine = None
    disruption_recovery = None

    if execution.engine_mode == "baseline":
        dispatch_policy = FirstFreeBaselineDispatcher()
        store_selection_policy = NearestStoreBaselinePolicy()
    elif execution.engine_mode == "swiftops_p2":
        dispatch_policy = AdaptiveDispatcher(sla_minutes=execution.sla_minutes)
        store_selection_policy = InventoryAwareStoreSelectionPolicy()
        if repositioning is None:
            repositioning = build_calibrated_repositioning_config("predictive_h3")
        demand_forecaster = LightGBMDemandForecaster(seed=execution.config.seed)
        sync_picking = True
    elif execution.engine_mode in {"swiftops_p3", "swiftops"}:
        dispatch_policy = AdaptiveDispatcher(sla_minutes=execution.sla_minutes)
        store_selection_policy = InventoryAwareStoreSelectionPolicy()
        if repositioning is None:
            repositioning = build_calibrated_repositioning_config("predictive_h3")
        demand_forecaster = LightGBMDemandForecaster(seed=execution.config.seed)
        vrptw_dispatcher = RollingHorizonVRPTWDispatcher(
            sla_minutes=execution.sla_minutes,
            road_factor=execution.config.road_factor,
        )
        rider_safety = RiderSafetyGuard(shift_duration_minutes=execution.config.duration_minutes)
        eta_engine = CustomerMLETAEngine(seed=execution.config.seed)
        disruption_recovery = DisruptionRecoveryEngine(
            sla_minutes=execution.sla_minutes,
            road_factor=execution.config.road_factor,
        )
        sync_picking = True

    def publish_snapshot(payload: str) -> None:
        snapshot = json.loads(payload)
        sequence = snapshot["sequence"]
        store = execution.snapshot_store
        with store.lock:
            metadata = dict(
                store.metadata.get(
                    store.job_id,
                    {
                        "next_sequence": 1,
                        "evicted_through_sequence": 0,
                    },
                )
            )
            metadata["next_sequence"] = max(
                metadata["next_sequence"],
                sequence + 1,
            )
            store.metadata[store.job_id] = metadata
            store.frames.append((store.job_id, sequence, payload))

            frames = list(store.frames)
            job_frames = sum(1 for frame in frames if frame[0] == store.job_id)
            while job_frames > store.max_frames_per_job:
                frames = list(store.frames)
                evicted_index = next(
                    index
                    for index, frame in enumerate(frames)
                    if frame[0] == store.job_id
                )
                evicted_job_id, evicted_sequence, _ = frames[evicted_index]
                del store.frames[evicted_index]
                _record_snapshot_eviction(
                    store,
                    evicted_job_id,
                    evicted_sequence,
                )
                job_frames -= 1

            while len(store.frames) > store.max_total_frames:
                evicted_job_id, evicted_sequence, _ = store.frames[0]
                del store.frames[0]
                _record_snapshot_eviction(
                    store,
                    evicted_job_id,
                    evicted_sequence,
                )

    scheduled_specs = tuple(
        DisruptionInjectionSpec(
            event_type=item["event_type"],
            zone_id=item.get("zone_id"),
            at_time_minutes=item.get("at_time_minutes"),
            duration_minutes=float(item.get("duration_minutes", 30.0)),
            traffic_multiplier=float(item.get("traffic_multiplier", 1.45)),
            affected_fraction=float(item.get("affected_fraction", 0.4)),
            sku_ids=tuple(item.get("sku_ids", ())),
        )
        for item in execution.scheduled_injections
    )

    twin = DigitalTwin(
        execution.config,
        dispatch_policy=dispatch_policy,
        store_selection_policy=store_selection_policy,
        rider_disruption=execution.rider_disruption,
        repositioning=repositioning,
        demand_surge=execution.demand_surge,
        travel_model=execution.travel_model,
        store_inventory_overrides=execution.store_inventory_overrides or {},
        disruption_target_store_id=execution.disruption_target_store_id,
        initial_inventory_multiplier=execution.initial_inventory_multiplier,
        demand_forecaster=demand_forecaster,
        sync_picking_with_dispatch=sync_picking,
        vrptw_dispatcher=vrptw_dispatcher,
        rider_safety=rider_safety,
        eta_engine=eta_engine,
        sla_minutes=execution.sla_minutes,
        disruption_recovery=disruption_recovery,
        scheduled_injections=scheduled_specs,
        external_injection_queue=execution.snapshot_store.injection_queue,
    )
    result = twin.run(
        snapshot_observer=publish_snapshot,
        snapshot_interval_minutes=execution.snapshot_interval_minutes,
    )
    metrics, _, _ = _collect_metrics(result, (), execution.sla_minutes)
    serialized_result = result.to_dict()
    if execution.engine_mode in {"swiftops_p2", "swiftops_p3", "swiftops"}:
        serialized_result["kpis"] = compute_simulation_kpis(
            result,
            sla_minutes=execution.sla_minutes,
        )
    if twin.rider_availability is not None:
        serialized_result["rider_availability"] = (
            twin.rider_availability.result_metadata()
        )
    if execution.repositioning is not None and execution.repositioning.enabled:
        repositioning_summary = serialized_result.get("repositioning", {})
        serialized_result["repositioning"] = {
            "enabled": True,
            "strategy": execution.repositioning_strategy,
            "count": repositioning_summary.get("count", 0),
            "total_distance_km": repositioning_summary.get("total_distance_km", 0.0),
            "active_riders": [
                {
                    "rider_id": rider.id,
                    "target_store_id": rider.repositioning_target_store_id,
                }
                for rider in result.riders
                if rider.status is RiderStatus.REPOSITIONING
            ],
            "events": [
                {
                    "time_minutes": event.time_minutes,
                    "rider_id": event.entity_id,
                    "event_type": event.event_type,
                    "details": event.details,
                }
                for event in result.events
                if event.entity_type == "rider"
                and event.event_type in {"reposition_started", "repositioned"}
            ],
        }
    serialized_result["assignment_explanations"] = [
        assignment.explanation
        for assignment in result.dispatch_metrics.assignments
        if assignment.explanation is not None
    ]
    serialized_result["store_selection_explanations"] = [
        {
            "order_id": decision.order_id,
            "preferred_store_id": decision.preferred_store_id,
            "selected_store_id": decision.selected_store_id,
            "preferred_delivery_distance_km": (
                round(decision.preferred_delivery_distance_km, 4)
                if decision.preferred_delivery_distance_km is not None
                else None
            ),
            "selected_delivery_distance_km": (
                round(decision.selected_delivery_distance_km, 4)
                if decision.selected_delivery_distance_km is not None
                else None
            ),
        }
        for decision in result.store_selection_decisions
    ]
    return {
        "summary": result.summary(),
        "result": serialized_result,
        "metrics": metrics,
    }


def _record_snapshot_eviction(
    store: _SnapshotStore,
    job_id: str,
    sequence: int,
) -> None:
    metadata = dict(
        store.metadata.get(
            job_id,
            {"next_sequence": sequence + 1, "evicted_through_sequence": 0},
        )
    )
    metadata["next_sequence"] = max(metadata["next_sequence"], sequence + 1)
    metadata["evicted_through_sequence"] = max(
        metadata["evicted_through_sequence"],
        sequence,
    )
    store.metadata[job_id] = metadata


class SimulationJobManager:
    def __init__(
        self,
        *,
        max_workers: int = DEFAULT_MAX_WORKERS,
        max_queued_jobs: int = DEFAULT_MAX_QUEUED_JOBS,
        max_snapshot_frames: int = DEFAULT_MAX_SNAPSHOT_FRAMES,
        max_total_snapshot_frames: int = DEFAULT_MAX_TOTAL_SNAPSHOT_FRAMES,
        executor: Executor | None = None,
    ) -> None:
        if (
            not isinstance(max_workers, int)
            or isinstance(max_workers, bool)
            or max_workers < 1
        ):
            raise ValueError("max_workers must be a positive integer")
        if (
            not isinstance(max_queued_jobs, int)
            or isinstance(max_queued_jobs, bool)
            or max_queued_jobs < 0
        ):
            raise ValueError("max_queued_jobs must be a non-negative integer")
        if (
            not isinstance(max_snapshot_frames, int)
            or isinstance(max_snapshot_frames, bool)
            or max_snapshot_frames < 1
        ):
            raise ValueError("max_snapshot_frames must be a positive integer")
        if (
            not isinstance(max_total_snapshot_frames, int)
            or isinstance(max_total_snapshot_frames, bool)
            or max_total_snapshot_frames < 1
        ):
            raise ValueError(
                "max_total_snapshot_frames must be a positive integer"
            )
        self.max_workers = max_workers
        self.max_queued_jobs = max_queued_jobs
        self.max_snapshot_frames = max_snapshot_frames
        self.max_total_snapshot_frames = max_total_snapshot_frames
        self._executor = (
            ProcessPoolExecutor(max_workers=max_workers)
            if executor is None
            else executor
        )
        try:
            self._snapshot_manager = multiprocessing.Manager()
        except Exception:
            self._executor.shutdown(wait=True, cancel_futures=True)
            raise
        self._snapshot_frames = self._snapshot_manager.list()
        self._snapshot_metadata = self._snapshot_manager.dict()
        self._snapshot_lock = self._snapshot_manager.RLock()
        self._capacity = threading.BoundedSemaphore(
            max_workers + max_queued_jobs
        )
        self._jobs: dict[str, _SimulationJob] = {}
        self._comparisons: dict[str, _ComparisonJob] = {}
        self._lock = threading.Lock()
        self._closed = False

    def submit(
        self,
        request: SimulationSubmissionRequest,
    ) -> SimulationJobSnapshot:
        job_id = uuid.uuid4().hex
        injection_queue = self._snapshot_manager.list()
        if request.preset_scenario is not None:
            scenario = load_preset_scenario(request.preset_scenario)
            (
                config,
                travel_model,
                demand_surge,
                rider_disruption,
                store_inventory_overrides,
                disruption_target_store_id,
            ) = build_simulation_inputs_from_scenario(
                scenario,
                seed=request.config.seed,
                duration_minutes=float(request.config.duration_minutes),
                arrival_rate_per_hour=float(request.config.arrival_rate_per_hour),
            )
            sla_minutes = float(scenario.sla_minutes)
            initial_inv_mult = scenario.initial_inventory_multiplier
        else:
            config = SimulationConfig(**request.config.model_dump())
            travel_model = None
            demand_surge = None
            rider_disruption = (
                RiderDisruptionConfig(
                    affected_fraction=(
                        request.rider_disruption.affected_fleet_percentage / 100
                    ),
                    start_minutes=request.rider_disruption.start_time_minutes,
                    duration_minutes=request.rider_disruption.duration_minutes,
                )
                if request.rider_disruption is not None
                and request.rider_disruption.enabled
                else None
            )
            store_inventory_overrides = {}
            disruption_target_store_id = None
            sla_minutes = float(request.sla_minutes)
            initial_inv_mult = 1.0

        execution = _SimulationExecution(
            config=config,
            dispatch_policy=request.dispatch_policy,
            store_selection_policy=request.store_selection_policy,
            sla_minutes=sla_minutes,
            snapshot_interval_minutes=float(request.snapshot_interval_minutes),
            rider_disruption=rider_disruption,
            repositioning=(
                build_calibrated_repositioning_config(
                    request.repositioning.strategy
                )
                if request.repositioning is not None
                and request.repositioning.enabled
                else None
            ),
            repositioning_strategy=(
                request.repositioning.strategy
                if request.repositioning is not None
                and request.repositioning.enabled
                else None
            ),
            snapshot_store=_SnapshotStore(
                job_id=job_id,
                frames=self._snapshot_frames,
                metadata=self._snapshot_metadata,
                lock=self._snapshot_lock,
                max_frames_per_job=self.max_snapshot_frames,
                max_total_frames=self.max_total_snapshot_frames,
                injection_queue=injection_queue,
            ),
            preset_scenario=request.preset_scenario,
            engine_mode=request.engine_mode,
            demand_surge=demand_surge,
            travel_model=travel_model,
            store_inventory_overrides=store_inventory_overrides,
            disruption_target_store_id=disruption_target_store_id,
            initial_inventory_multiplier=initial_inv_mult,
        )
        if not self._capacity.acquire(blocking=False):
            raise SimulationQueueFullError("Simulation queue is at capacity")

        submitted_at = datetime.now(timezone.utc)
        try:
            with self._lock:
                if self._closed:
                    raise SimulationSubmissionError(
                        "Simulation service is shutting down"
                    )
                future = self._executor.submit(_execute_simulation, execution)
                job = _SimulationJob(
                    job_id=job_id,
                    status="queued",
                    submitted_at=submitted_at,
                    future=future,
                    repositioning=request.repositioning,
                    execution=execution,
                )
                self._jobs[job_id] = job
        except Exception as exc:
            self._capacity.release()
            if isinstance(exc, SimulationSubmissionError):
                raise
            raise SimulationSubmissionError(
                f"Unable to submit simulation: {exc}"
            ) from exc

        future.add_done_callback(
            lambda completed_future: self._complete_job(
                job_id,
                completed_future,
            )
        )
        snapshot = self.get_job(job_id)
        if snapshot is None:
            raise RuntimeError("Submitted simulation job disappeared")
        return snapshot

    def get_job(self, job_id: str) -> SimulationJobSnapshot | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            future = job.future
            terminal = job.status in {"completed", "failed"}

        if not terminal and future.done():
            self._complete_job(job_id, future)
        elif not terminal and future.running():
            with self._lock:
                current = self._jobs.get(job_id)
                if current is not None and current.status == "queued":
                    current.status = "running"
                    current.started_at = datetime.now(timezone.utc)

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return SimulationJobSnapshot(
                job_id=job.job_id,
                status=job.status,
                submitted_at=job.submitted_at,
                started_at=job.started_at,
                completed_at=job.completed_at,
                summary=job.summary,
                result=job.result,
                metrics=job.metrics,
                repositioning=job.repositioning,
                error=job.error,
            )

    def inject_disruption(
        self,
        job_id: str,
        request: DisruptionInjectionRequest,
    ) -> dict[str, Any] | None:
        """Inject a disruption live mid-run (if running) or deterministically replay with shock."""
        job_snapshot = self.get_job(job_id)
        if job_snapshot is None:
            return None

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.execution is None:
                return None
            if job.status == "failed":
                raise SimulationSubmissionError(
                    f"Cannot inject disruption into failed job: {job.error}"
                )
            duration = float(job.execution.config.duration_minutes)
            applied_at = (
                float(request.at_time_minutes)
                if request.at_time_minutes is not None
                else round(min(max(1.0, duration * 0.45), max(1.0, duration - 2.0)), 2)
            )
            spec_dict: dict[str, Any] = {
                "event_type": request.event_type,
                "zone_id": request.zone_id,
                "at_time_minutes": applied_at,
                "duration_minutes": float(request.duration_minutes),
                "traffic_multiplier": float(request.traffic_multiplier),
                "affected_fraction": float(request.affected_fraction),
                "sku_ids": list(request.sku_ids),
            }
            job.injected_disruptions.append(spec_dict)
            execution = job.execution
            current_status = job.status
            scheduled_list = tuple(job.injected_disruptions)

        if current_status in {"queued", "running"} and execution.snapshot_store.injection_queue is not None:
            with execution.snapshot_store.lock:
                execution.snapshot_store.injection_queue.append(spec_dict)
            zone_label = execution.disruption_target_store_id or (request.zone_id or "DS-01")
            return {
                "job_id": job_id,
                "status": "queued_live",
                "event_type": request.event_type,
                "applied_at_minutes": applied_at,
                "banner": f"Queued live {request.event_type} injection for {zone_label} at t={applied_at:.1f}m",
                "affected_orders": 0,
                "replanned_orders": 0,
                "avg_eta_delta_minutes": 0.0,
                "decision_log_entry": None,
                "snapshot_sequence": None,
            }

        # Deterministic mid-run re-evaluation for fast-completed jobs
        with execution.snapshot_store.lock:
            execution.snapshot_store.metadata[job_id] = {
                "next_sequence": 1,
                "evicted_through_sequence": 0,
            }
            kept_frames = [
                frame for frame in list(execution.snapshot_store.frames) if frame[0] != job_id
            ]
            execution.snapshot_store.frames[:] = kept_frames

        replay_execution = _SimulationExecution(
            config=execution.config,
            dispatch_policy=execution.dispatch_policy,
            store_selection_policy=execution.store_selection_policy,
            sla_minutes=execution.sla_minutes,
            snapshot_interval_minutes=execution.snapshot_interval_minutes,
            rider_disruption=execution.rider_disruption,
            repositioning=execution.repositioning,
            repositioning_strategy=execution.repositioning_strategy,
            snapshot_store=execution.snapshot_store,
            preset_scenario=execution.preset_scenario,
            engine_mode=execution.engine_mode,
            demand_surge=execution.demand_surge,
            travel_model=execution.travel_model,
            store_inventory_overrides=execution.store_inventory_overrides,
            disruption_target_store_id=execution.disruption_target_store_id,
            initial_inventory_multiplier=execution.initial_inventory_multiplier,
            scheduled_injections=scheduled_list,
        )
        execution_result = _execute_simulation(replay_execution)
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.summary = execution_result["summary"]
                job.result = execution_result["result"]
                job.metrics = execution_result["metrics"]

        decision_log = execution_result["result"].get("decision_log", [])
        latest_entry = decision_log[-1] if decision_log else {}
        page = self.get_snapshot_page(job_id, 0)
        latest_seq = page.next_sequence - 1 if page.next_sequence > 1 else None
        return {
            "job_id": job_id,
            "status": "applied",
            "event_type": request.event_type,
            "applied_at_minutes": float(latest_entry.get("time_minutes", applied_at)),
            "banner": str(
                latest_entry.get(
                    "banner",
                    f"Applied {request.event_type} injection at t={applied_at:.1f}m",
                )
            ),
            "affected_orders": int(latest_entry.get("affected_orders", 0)),
            "replanned_orders": int(latest_entry.get("replanned_orders", 0)),
            "avg_eta_delta_minutes": float(latest_entry.get("avg_eta_delta_minutes", 0.0)),
            "decision_log_entry": latest_entry or None,
            "snapshot_sequence": latest_seq,
        }

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._executor.shutdown(wait=True, cancel_futures=True)
        finally:
            self._snapshot_manager.shutdown()

    def get_snapshot_page(
        self,
        job_id: str,
        after_sequence: int = 0,
    ) -> SimulationSnapshotPage:
        if (
            not isinstance(after_sequence, int)
            or isinstance(after_sequence, bool)
            or after_sequence < 0
        ):
            raise ValueError("after_sequence must be a non-negative integer")

        with self._snapshot_lock:
            retained_frames = [
                (sequence, payload)
                for frame_job_id, sequence, payload in list(self._snapshot_frames)
                if frame_job_id == job_id
            ]
            metadata = dict(
                self._snapshot_metadata.get(
                    job_id,
                    {
                        "next_sequence": 1,
                        "evicted_through_sequence": 0,
                    },
                )
            )

        snapshots = tuple(
            json.loads(payload)
            for sequence, payload in retained_frames
            if sequence > after_sequence
        )
        oldest_available_sequence = (
            min(sequence for sequence, _ in retained_frames)
            if retained_frames
            else metadata["next_sequence"]
        )
        evicted_through_sequence = metadata["evicted_through_sequence"]
        return SimulationSnapshotPage(
            snapshots=snapshots,
            next_sequence=metadata["next_sequence"],
            oldest_available_sequence=oldest_available_sequence,
            evicted_through_sequence=evicted_through_sequence,
            retention_gap=after_sequence < evicted_through_sequence,
        )

    def _complete_job(
        self,
        job_id: str,
        future: Future[dict[str, Any]],
    ) -> None:
        try:
            execution_result = future.result()
            summary = execution_result["summary"]
            result = execution_result["result"]
            metrics = execution_result["metrics"]
            if not isinstance(summary, dict) or not isinstance(result, dict):
                raise TypeError("Simulation worker returned an invalid result")
            if not isinstance(metrics, dict):
                raise TypeError("Simulation worker returned invalid metrics")
            status: SimulationJobStatus = "completed"
            error = None
        except Exception as exc:
            summary = None
            result = None
            metrics = None
            status = "failed"
            error = f"{type(exc).__name__}: {exc}"

        should_release_capacity = False
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status in {"completed", "failed"}:
                return
            job.status = status
            job.completed_at = datetime.now(timezone.utc)
            job.summary = summary
            job.result = result
            job.metrics = metrics
            job.error = error
            if not job.capacity_released:
                job.capacity_released = True
                should_release_capacity = True
        if should_release_capacity:
            self._capacity.release()

    def submit_comparison(
        self,
        request: ComparisonSubmissionRequest,
    ) -> ComparisonJobSnapshot:
        config = SimulationConfig(**request.config.model_dump())
        policies = tuple(request.policies)
        execution = _ComparisonExecution(
            config=config,
            policies=policies,
            sla_minutes=float(request.sla_minutes),
        )
        if not self._capacity.acquire(blocking=False):
            raise SimulationQueueFullError("Simulation queue is at capacity")

        job_id = uuid.uuid4().hex
        submitted_at = datetime.now(timezone.utc)
        try:
            with self._lock:
                if self._closed:
                    raise SimulationSubmissionError(
                        "Simulation service is shutting down"
                    )
                future = self._executor.submit(_execute_comparison, execution)
                job = _ComparisonJob(
                    job_id=job_id,
                    status="queued",
                    submitted_at=submitted_at,
                    policies=policies,
                    future=future,
                )
                self._comparisons[job_id] = job
        except Exception as exc:
            self._capacity.release()
            if isinstance(exc, SimulationSubmissionError):
                raise
            raise SimulationSubmissionError(
                f"Unable to submit comparison: {exc}"
            ) from exc

        future.add_done_callback(
            lambda completed_future: self._complete_comparison(
                job_id,
                completed_future,
            )
        )
        snapshot = self.get_comparison(job_id)
        if snapshot is None:
            raise RuntimeError("Submitted comparison job disappeared")
        return snapshot

    def get_comparison(self, job_id: str) -> ComparisonJobSnapshot | None:
        with self._lock:
            job = self._comparisons.get(job_id)
            if job is None:
                return None
            future = job.future
            terminal = job.status in {"completed", "failed"}

        if not terminal and future.done():
            self._complete_comparison(job_id, future)
        elif not terminal and future.running():
            with self._lock:
                current = self._comparisons.get(job_id)
                if current is not None and current.status == "queued":
                    current.status = "running"
                    current.started_at = datetime.now(timezone.utc)

        with self._lock:
            job = self._comparisons.get(job_id)
            if job is None:
                return None
            return ComparisonJobSnapshot(
                job_id=job.job_id,
                status=job.status,
                submitted_at=job.submitted_at,
                started_at=job.started_at,
                completed_at=job.completed_at,
                policies=job.policies,
                comparison=job.comparison,
                error=job.error,
            )

    def _complete_comparison(
        self,
        job_id: str,
        future: Future[dict[str, Any]],
    ) -> None:
        try:
            comparison = future.result()
            if not isinstance(comparison, dict):
                raise TypeError("Comparison worker returned an invalid result")
            status: SimulationJobStatus = "completed"
            error = None
        except Exception as exc:
            comparison = None
            status = "failed"
            error = f"{type(exc).__name__}: {exc}"

        should_release_capacity = False
        with self._lock:
            job = self._comparisons.get(job_id)
            if job is None or job.status in {"completed", "failed"}:
                return
            job.status = status
            job.completed_at = datetime.now(timezone.utc)
            job.comparison = comparison
            job.error = error
            if not job.capacity_released:
                job.capacity_released = True
                should_release_capacity = True
        if should_release_capacity:
            self._capacity.release()
