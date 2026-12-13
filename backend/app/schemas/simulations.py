from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

DispatchPolicyName = Literal[
    "baseline",
    "fairness_aware",
    "adaptive",
    "joint_store_rider",
]
StoreSelectionPolicyName = Literal[
    "baseline_random",
    "inventory_aware",
    "joint_store_rider",
]
RepositioningStrategyName = Literal[
    "selective_surge",
    "balanced_surge",
    "predictive_h3",
]
PresetScenarioName = Literal["A", "B", "C", "D"]
EngineModeName = Literal["baseline", "swiftops_p2", "swiftops_p3", "swiftops"]
DisruptionEventTypeName = Literal["rain", "traffic", "stockout", "rider_shortage"]
SimulationJobStatus = Literal["queued", "running", "completed", "failed"]
MAX_SNAPSHOT_CAPTURES_PER_JOB = 1000


class SimulationConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_minutes: FiniteFloat = Field(default=240.0, gt=0)
    seed: StrictInt = 42
    arrival_rate_per_hour: FiniteFloat = Field(default=24.0, ge=0)
    pickers_per_store: StrictInt = Field(default=2, ge=1)
    rider_speed_kmph: FiniteFloat = Field(default=18.0, gt=0)


class RiderDisruptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool = False
    affected_fleet_percentage: FiniteFloat = 20.0
    start_time_minutes: FiniteFloat = Field(default=60.0, ge=0)
    duration_minutes: FiniteFloat = Field(default=30.0, gt=0)

    @field_validator("affected_fleet_percentage")
    @classmethod
    def require_supported_percentage(cls, value: float) -> float:
        if value not in {20.0, 40.0}:
            raise ValueError("affected_fleet_percentage must be 20 or 40")
        return value


class RepositioningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool = False
    strategy: RepositioningStrategyName = "selective_surge"


class SimulationSubmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: SimulationConfigRequest = Field(
        default_factory=SimulationConfigRequest
    )
    dispatch_policy: DispatchPolicyName = "baseline"
    store_selection_policy: StoreSelectionPolicyName = "baseline_random"
    sla_minutes: FiniteFloat = Field(default=30.0, gt=0)
    snapshot_interval_minutes: FiniteFloat = Field(default=5.0, gt=0)
    rider_disruption: RiderDisruptionRequest | None = None
    repositioning: RepositioningRequest | None = None
    preset_scenario: PresetScenarioName | None = None
    engine_mode: EngineModeName | None = None

    @model_validator(mode="after")
    def require_joint_policy_pair(self) -> SimulationSubmissionRequest:
        uses_joint_policy = (
            self.dispatch_policy == "joint_store_rider"
            or self.store_selection_policy == "joint_store_rider"
        )
        if uses_joint_policy and not (
            self.dispatch_policy == "joint_store_rider"
            and self.store_selection_policy == "joint_store_rider"
        ):
            raise ValueError(
                "joint_store_rider must be selected for both dispatch and "
                "store selection"
            )
        return self

    @model_validator(mode="after")
    def limit_snapshot_capture_count(self) -> SimulationSubmissionRequest:
        estimated_count = (
            math.ceil(
                self.config.duration_minutes / self.snapshot_interval_minutes
            )
            + 2
        )
        if estimated_count > MAX_SNAPSHOT_CAPTURES_PER_JOB:
            raise ValueError(
                "Simulation configuration requests too many snapshots; "
                f"maximum is {MAX_SNAPSHOT_CAPTURES_PER_JOB}"
            )
        return self

    @model_validator(mode="after")
    def validate_rider_disruption_window(self) -> SimulationSubmissionRequest:
        disruption = self.rider_disruption
        if disruption is None or not disruption.enabled:
            return self
        scheduled_end = (
            disruption.start_time_minutes + disruption.duration_minutes
        )
        if (
            not math.isfinite(scheduled_end)
            or scheduled_end >= self.config.duration_minutes
        ):
            raise ValueError(
                "Enabled rider disruption must end before the simulation cutoff"
            )
        return self


class SimulationAcceptedResponse(BaseModel):
    job_id: str
    status: Literal["queued"]


class SimulationStatusResponse(BaseModel):
    job_id: str
    status: SimulationJobStatus
    submitted_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    summary: dict[str, Any] | None = None
    repositioning: RepositioningRequest | None = None
    error: str | None = None


class SimulationTravelLegSnapshot(BaseModel):
    start_position: tuple[FiniteFloat, FiniteFloat]
    end_position: tuple[FiniteFloat, FiniteFloat]
    progress: FiniteFloat = Field(ge=0, le=1)


class SimulationRiderSnapshot(BaseModel):
    id: str
    position: tuple[FiniteFloat, FiniteFloat]
    state: Literal["available", "to_pickup", "delivering", "repositioning"]
    available: bool
    outage_active: bool = False
    return_pending: bool = False
    scheduled_return_time_minutes: FiniteFloat | None = None
    repositioning_target_store_id: str | None = None
    active_order_id: str | None
    travel_leg: SimulationTravelLegSnapshot | None


class SimulationOrderSnapshot(BaseModel):
    id: str
    state: Literal[
        "created",
        "queued",
        "picking",
        "ready",
        "assigned",
        "in_transit",
        "delivered",
        "out_of_stock",
    ]
    store_id: str | None
    customer_position: tuple[FiniteFloat, FiniteFloat]
    created_at_minutes: FiniteFloat
    assigned_rider_id: str | None


class SimulationPickerWorkItemSnapshot(BaseModel):
    order_id: str
    work_minutes: FiniteFloat
    started_at_minutes: FiniteFloat | None = None


class SimulationPickerWorkloadSnapshot(BaseModel):
    capacity: int
    active_work: list[SimulationPickerWorkItemSnapshot]
    queued_work: list[SimulationPickerWorkItemSnapshot]


class SimulationStoreSnapshot(BaseModel):
    id: str
    name: str
    position: tuple[FiniteFloat, FiniteFloat]
    inventory: dict[str, int]
    picker_workload: SimulationPickerWorkloadSnapshot


class SimulationAssignmentSnapshot(BaseModel):
    order_id: str
    rider_id: str
    time_minutes: FiniteFloat
    pickup_distance_km: FiniteFloat


class SimulationEventSnapshot(BaseModel):
    index: int
    time_minutes: FiniteFloat
    entity_type: str
    entity_id: str
    event_type: str
    details: str


class SimulationSnapshotResponse(BaseModel):
    sequence: int
    simulation_time_minutes: FiniteFloat
    riders: list[SimulationRiderSnapshot]
    orders: list[SimulationOrderSnapshot]
    order_counts: dict[str, int]
    stores: list[SimulationStoreSnapshot]
    assignments: list[SimulationAssignmentSnapshot]
    assignment_explanations: list[dict[str, Any]] = Field(default_factory=list)
    assignment_cursor: int
    events: list[SimulationEventSnapshot]
    event_cursor: int
    repositioning: dict[str, Any] | None = None
    h3_zones: list[dict[str, Any]] = Field(default_factory=list)
    decision_log: list[dict[str, Any]] = Field(default_factory=list)
    sla_risk_orders: list[dict[str, Any]] = Field(default_factory=list)
    store_loads: list[dict[str, Any]] = Field(default_factory=list)


class DisruptionInjectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: DisruptionEventTypeName
    zone_id: Literal["DS-01", "DS-02", "DS-03"] | None = None
    at_time_minutes: FiniteFloat | None = Field(default=None, ge=0)
    duration_minutes: FiniteFloat = Field(default=30.0, gt=0)
    traffic_multiplier: FiniteFloat = Field(default=1.45, gt=0.5, le=5.0)
    affected_fraction: FiniteFloat = Field(default=0.4, gt=0.0, le=0.95)
    sku_ids: list[str] = Field(default_factory=list)


class DisruptionInjectionResponse(BaseModel):
    job_id: str
    status: Literal["applied", "queued_live"]
    event_type: DisruptionEventTypeName
    applied_at_minutes: FiniteFloat
    banner: str
    affected_orders: int
    replanned_orders: int
    avg_eta_delta_minutes: FiniteFloat
    decision_log_entry: dict[str, Any] | None = None
    snapshot_sequence: int | None = None


class SimulationSnapshotsResponse(BaseModel):
    job_id: str
    status: SimulationJobStatus
    snapshots: list[SimulationSnapshotResponse]
    next_sequence: int
    oldest_available_sequence: int
    evicted_through_sequence: int
    retention_gap: bool


class SimulationResultsResponse(BaseModel):
    job_id: str
    status: Literal["completed"]
    result: dict[str, Any]
    metrics: dict[str, int | float | None]


class ComparisonSubmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: SimulationConfigRequest = Field(
        default_factory=SimulationConfigRequest
    )
    policies: list[DispatchPolicyName] = Field(
        default_factory=lambda: [
            "baseline",
            "fairness_aware",
            "adaptive",
            "joint_store_rider",
        ]
    )
    sla_minutes: FiniteFloat = Field(default=30.0, gt=0)

    @field_validator("policies")
    @classmethod
    def validate_policies(
        cls,
        value: list[DispatchPolicyName],
    ) -> list[DispatchPolicyName]:
        if len(value) < 2:
            raise ValueError("At least two dispatch policies must be selected")
        if len(set(value)) != len(value):
            raise ValueError("Duplicate dispatch policies are not allowed")
        return value


class ComparisonAcceptedResponse(BaseModel):
    job_id: str
    status: Literal["queued"]


class ComparisonStatusResponse(BaseModel):
    job_id: str
    status: SimulationJobStatus
    submitted_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    policies: list[DispatchPolicyName]
    error: str | None = None


class ComparisonResultsResponse(BaseModel):
    job_id: str
    status: Literal["completed"]
    comparison: dict[str, Any]
