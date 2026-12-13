import math
from dataclasses import dataclass
from typing import Protocol, Sequence


class PickLine(Protocol):
    product_id: str
    quantity: int


@dataclass(frozen=True)
class PickerWorkItemSnapshot:
    order_id: str
    work_minutes: float
    started_at_minutes: float | None = None


@dataclass(frozen=True)
class PickerWorkloadSnapshot:
    store_id: str
    current_time_minutes: float
    picker_capacity: int
    active_work: tuple[PickerWorkItemSnapshot, ...]
    queued_work: tuple[PickerWorkItemSnapshot, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "active_work", tuple(self.active_work))
        object.__setattr__(self, "queued_work", tuple(self.queued_work))


@dataclass(frozen=True)
class PickerWorkloadEstimate:
    store_id: str
    current_time_minutes: float
    picker_capacity: int
    active_remaining_work_minutes: tuple[tuple[str, float], ...]
    queued_work_minutes: tuple[tuple[str, float], ...]
    total_queued_work_minutes: float
    picker_available_in_minutes: tuple[float, ...]
    predicted_wait_minutes: float


def calculate_pick_duration(lines: Sequence[PickLine]) -> float:
    return 1.5 + 0.75 * len(lines) + 0.25 * sum(
        line.quantity for line in lines
    )


def estimate_picker_wait(
    snapshot: PickerWorkloadSnapshot,
) -> PickerWorkloadEstimate:
    if not math.isfinite(snapshot.current_time_minutes) or snapshot.current_time_minutes < 0:
        raise ValueError("current_time_minutes must be finite and non-negative")
    if (
        not isinstance(snapshot.picker_capacity, int)
        or isinstance(snapshot.picker_capacity, bool)
        or snapshot.picker_capacity < 1
    ):
        raise ValueError("picker_capacity must be a positive integer")
    if len(snapshot.active_work) > snapshot.picker_capacity:
        raise ValueError("Active picker work cannot exceed picker capacity")

    order_ids = [
        item.order_id
        for item in (*snapshot.active_work, *snapshot.queued_work)
    ]
    if len(order_ids) != len(set(order_ids)):
        raise ValueError("Picker work item order IDs must be unique")

    active_remaining: list[tuple[str, float]] = []
    picker_available = [0.0] * snapshot.picker_capacity
    for index, item in enumerate(snapshot.active_work):
        if item.started_at_minutes is None:
            raise ValueError("Active picker work must have a start time")
        if (
            not math.isfinite(item.started_at_minutes)
            or item.started_at_minutes < 0
        ):
            raise ValueError("Active picker start time must be finite and non-negative")
        if item.started_at_minutes > snapshot.current_time_minutes:
            raise ValueError("Active picker work cannot start in the future")
        _validate_work_minutes(item.work_minutes)
        elapsed = snapshot.current_time_minutes - item.started_at_minutes
        remaining = max(0.0, item.work_minutes - elapsed)
        active_remaining.append((item.order_id, remaining))
        picker_available[index] = remaining

    queued_work: list[tuple[str, float]] = []
    for item in snapshot.queued_work:
        if item.started_at_minutes is not None:
            raise ValueError("Queued picker work cannot have a start time")
        _validate_work_minutes(item.work_minutes)
        queued_work.append((item.order_id, item.work_minutes))
        available_picker = min(
            range(snapshot.picker_capacity),
            key=lambda index: (picker_available[index], index),
        )
        picker_available[available_picker] += item.work_minutes

    available_in_minutes = tuple(sorted(picker_available))
    return PickerWorkloadEstimate(
        store_id=snapshot.store_id,
        current_time_minutes=snapshot.current_time_minutes,
        picker_capacity=snapshot.picker_capacity,
        active_remaining_work_minutes=tuple(active_remaining),
        queued_work_minutes=tuple(queued_work),
        total_queued_work_minutes=sum(work for _, work in queued_work),
        picker_available_in_minutes=available_in_minutes,
        predicted_wait_minutes=available_in_minutes[0],
    )


def _validate_work_minutes(work_minutes: float) -> None:
    if not math.isfinite(work_minutes) or work_minutes < 0:
        raise ValueError("work_minutes must be finite and non-negative")
