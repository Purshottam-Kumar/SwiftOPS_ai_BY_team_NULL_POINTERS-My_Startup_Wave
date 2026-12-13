from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from app.optimization.adaptive import AdaptiveDispatchDecision, AdaptiveDispatcher
from app.optimization.baseline import BaselineDispatcher, haversine_distance_km
from app.optimization.fairness_aware_dispatcher import (
    FairnessAwareDispatchDecision,
    FairnessAwareDispatcher,
)
from app.optimization.joint_store_rider import JointStoreRiderPolicy
from app.optimization.store_selection import StoreSelectionDecision


@dataclass(frozen=True)
class AssignmentExplanation:
    order_id: str
    selected_rider_id: str
    policy_name: str
    reason_codes: tuple[str, ...]
    summary: str
    pickup_distance_km: float
    pickup_eta_minutes: float | None
    eligible_candidate_count: int
    unavailable_rider_counts: dict[str, int]
    unavailable_riders: tuple[dict[str, object], ...]
    preferred_store_id: str | None = None
    selected_store_id: str | None = None
    store_reason_codes: tuple[str, ...] = ()
    selected_delivery_distance_km: float | None = None
    preferred_delivery_distance_km: float | None = None
    policy_details: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "order_id": self.order_id,
            "selected_rider_id": self.selected_rider_id,
            "policy_name": self.policy_name,
            "reason_codes": list(self.reason_codes),
            "summary": self.summary,
            "pickup_distance_km": round(self.pickup_distance_km, 4),
            "pickup_eta_minutes": (
                round(self.pickup_eta_minutes, 4)
                if self.pickup_eta_minutes is not None
                else None
            ),
            "eligible_candidate_count": self.eligible_candidate_count,
            "unavailable_rider_counts": dict(self.unavailable_rider_counts),
            "unavailable_riders": [dict(item) for item in self.unavailable_riders],
            "preferred_store_id": self.preferred_store_id,
            "selected_store_id": self.selected_store_id,
            "store_reason_codes": list(self.store_reason_codes),
            "selected_delivery_distance_km": (
                round(self.selected_delivery_distance_km, 4)
                if self.selected_delivery_distance_km is not None
                else None
            ),
            "preferred_delivery_distance_km": (
                round(self.preferred_delivery_distance_km, 4)
                if self.preferred_delivery_distance_km is not None
                else None
            ),
            "policy_details": dict(self.policy_details) if self.policy_details else {},
        }


def _unwrap_policy(policy: object) -> object:
    seen: set[int] = set()
    current = policy
    while hasattr(current, "policy") and id(current) not in seen:
        seen.add(id(current))
        current = getattr(current, "policy")
    return current


def _find_decision_for_order(
    decisions: Sequence[Any],
    order_id: str,
    selected_rider_id: str,
) -> Any | None:
    for decision in reversed(decisions):
        if (
            getattr(decision, "order_id", None) == order_id
            and getattr(decision, "selected_rider_id", None) == selected_rider_id
        ):
            return decision
    for decision in reversed(decisions):
        if getattr(decision, "order_id", None) == order_id:
            return decision
    return None


def _store_selection_rationale(
    store_decision: StoreSelectionDecision | None,
) -> tuple[tuple[str, ...], list[str], dict[str, object]]:
    if store_decision is None:
        return (), [], {}

    reason_codes: list[str] = []
    notes: list[str] = []
    preferred_id = store_decision.preferred_store_id
    selected_id = store_decision.selected_store_id
    selected_dist = store_decision.selected_delivery_distance_km
    preferred_dist = store_decision.preferred_delivery_distance_km

    if preferred_id is not None and selected_id is not None and selected_id != preferred_id:
        preferred_candidate = next(
            (c for c in store_decision.candidates if c.store_id == preferred_id),
            None,
        )
        selected_candidate = next(
            (c for c in store_decision.candidates if c.store_id == selected_id),
            None,
        )
        if preferred_candidate is not None and preferred_candidate.rejection_reasons:
            reason_codes.append("preferred_store_insufficient_inventory")
            notes.append(
                f"Store {selected_id} selected because originally preferred store "
                f"{preferred_id} had insufficient inventory."
            )
        elif (
            preferred_candidate is not None
            and selected_candidate is not None
            and selected_candidate.estimated_fulfillment_time_minutes is not None
            and preferred_candidate.estimated_fulfillment_time_minutes is not None
            and selected_candidate.estimated_fulfillment_time_minutes
            < preferred_candidate.estimated_fulfillment_time_minutes
        ):
            reason_codes.append("lower_estimated_fulfillment_time")
            notes.append(
                f"Store {selected_id} selected over {preferred_id} for lower estimated "
                f"fulfilment time ({selected_candidate.estimated_fulfillment_time_minutes:.1f} min "
                f"vs {preferred_candidate.estimated_fulfillment_time_minutes:.1f} min)."
            )

        if (
            selected_dist is not None
            and preferred_dist is not None
            and selected_dist > preferred_dist + 1e-6
        ):
            reason_codes.append("longer_delivery_distance_for_fulfillment")
            notes.append(
                f"Longer delivery distance accepted ({selected_dist:.2f} km vs "
                f"{preferred_dist:.2f} km) to improve order fulfilment."
            )

    details: dict[str, object] = {
        "store_selection_policy": store_decision.policy_name,
    }
    return tuple(reason_codes), notes, details


def build_assignment_explanation(
    *,
    order_id: str,
    selected_rider_id: str,
    pickup_position: tuple[float, float],
    pickup_distance_km: float,
    rider_speed_kmph: float,
    dispatch_policy: object,
    available_riders: Sequence[Any],
    all_riders: Sequence[Any],
    rider_availability: Any | None,
    store_decision: StoreSelectionDecision | None,
) -> AssignmentExplanation:
    available_ids = {rider.id for rider in available_riders}
    unavailable_counts = {"busy": 0, "outage_active": 0, "return_pending": 0}
    unavailable_list: list[dict[str, object]] = []

    for rider in all_riders:
        if rider.id in available_ids or rider.id == selected_rider_id:
            continue
        if (
            rider_availability is not None
            and rider.id in rider_availability.unavailable_rider_ids
        ):
            reason = "outage_active"
        elif (
            rider_availability is not None
            and rider.id in rider_availability.return_pending_rider_ids
        ):
            reason = "return_pending"
        elif getattr(rider.status, "value", str(rider.status)) != "available":
            reason = "busy"
        else:
            continue
        unavailable_counts[reason] += 1
        unavailable_list.append(
            {
                "rider_id": rider.id,
                "reason": reason,
                "active_order_id": rider.active_order_id,
            }
        )

    store_codes, store_notes, store_details = _store_selection_rationale(store_decision)
    pickup_eta = (
        pickup_distance_km / rider_speed_kmph * 60
        if rider_speed_kmph > 0
        else None
    )

    unwrapped = _unwrap_policy(dispatch_policy)
    reason_codes: list[str] = []
    rider_note = "Selected according to the active dispatch policy."
    eligible_count = len(available_riders)
    policy_details: dict[str, object] = dict(store_details)

    if isinstance(unwrapped, FairnessAwareDispatcher):
        policy_name = "fairness_aware"
        decision: FairnessAwareDispatchDecision | None = _find_decision_for_order(
            unwrapped.decisions,
            order_id,
            selected_rider_id,
        )
        if decision is not None:
            eligible_count = len(decision.eligible_rider_ids)
            selected_eta = next(
                (c for c in decision.candidate_etas if c.rider_id == selected_rider_id),
                None,
            )
            closer_eligible = [
                c
                for c in decision.candidate_etas
                if c.fairness_eligible
                and c.rider_id != selected_rider_id
                and selected_eta is not None
                and c.pickup_eta_minutes < selected_eta.pickup_eta_minutes - 1e-9
            ]
            if selected_eta is not None and closer_eligible:
                reason_codes.extend(
                    ["lower_eligible_workload", "within_pickup_eta_tolerance"]
                )
                rider_note = (
                    f"Rider {selected_rider_id} selected because their current workload was lower "
                    f"({selected_eta.busy_minutes_to_date:.1f} busy min) within the eligible pickup "
                    f"ETA window ({selected_eta.pickup_eta_minutes:.1f} min vs min "
                    f"{decision.minimum_pickup_eta_minutes:.1f} min)."
                )
            elif selected_eta is not None:
                reason_codes.append("lowest_eligible_pickup_eta")
                rider_note = (
                    f"Rider {selected_rider_id} selected because they had the lowest eligible "
                    f"pickup ETA ({selected_eta.pickup_eta_minutes:.1f} min, "
                    f"{selected_eta.pickup_distance_km:.2f} km)."
                )
            else:
                reason_codes.append("policy_selected")

            policy_details.update(
                {
                    "minimum_pickup_eta_minutes": decision.minimum_pickup_eta_minutes,
                    "eligible_rider_ids": list(decision.eligible_rider_ids),
                    "selected_busy_minutes_to_date": (
                        round(selected_eta.busy_minutes_to_date, 4)
                        if selected_eta is not None
                        else None
                    ),
                }
            )
        else:
            reason_codes.append("policy_selected")

    elif isinstance(unwrapped, AdaptiveDispatcher):
        policy_name = "adaptive"
        decision_ad: AdaptiveDispatchDecision | None = _find_decision_for_order(
            unwrapped.decisions,
            order_id,
            selected_rider_id,
        )
        if decision_ad is not None:
            selected_score = next(
                (c for c in decision_ad.candidate_scores if c.rider_id == selected_rider_id),
                None,
            )
            others = [
                c for c in decision_ad.candidate_scores if c.rider_id != selected_rider_id
            ]
            runner_up = (
                min(others, key=lambda c: (c.total_cost, c.rider_id))
                if others
                else None
            )
            if selected_score is not None:
                reason_codes.append("lowest_adaptive_cost")
                dominant_component: str | None = None
                if runner_up is not None:
                    deltas = {
                        comp: runner_up.weighted_components.get(comp, 0.0)
                        - selected_score.weighted_components.get(comp, 0.0)
                        for comp in selected_score.weighted_components
                    }
                    dominant_component = max(deltas, key=lambda comp: deltas[comp])
                    if deltas[dominant_component] > 0:
                        component_code = {
                            "rider_workload": "lower_rider_workload",
                            "pickup_time": "lowest_pickup_time_cost",
                            "delivery_time": "lowest_delivery_time_cost",
                            "sla_violation": "lower_sla_risk",
                            "travel_distance": "shorter_travel_distance",
                        }.get(dominant_component)
                        if component_code:
                            reason_codes.append(component_code)
                    rider_note = (
                        f"Rider {selected_rider_id} selected with lowest adaptive cost "
                        f"({selected_score.total_cost:.3f} vs {runner_up.rider_id} at "
                        f"{runner_up.total_cost:.3f}; primary advantage: "
                        f"{dominant_component.replace('_', ' ')})."
                    )
                else:
                    rider_note = (
                        f"Rider {selected_rider_id} selected as the only available candidate "
                        f"(adaptive cost {selected_score.total_cost:.3f})."
                    )
                policy_details.update(
                    {
                        "selected_total_cost": round(selected_score.total_cost, 6),
                        "selected_rider_workload": round(selected_score.rider_workload, 4),
                        "runner_up_rider_id": runner_up.rider_id if runner_up else None,
                        "runner_up_total_cost": (
                            round(runner_up.total_cost, 6) if runner_up else None
                        ),
                        "dominant_component": dominant_component,
                    }
                )
            else:
                reason_codes.append("policy_selected")
        else:
            reason_codes.append("policy_selected")

    elif isinstance(unwrapped, (JointStoreRiderPolicy, BaselineDispatcher)):
        policy_name = (
            "joint_store_rider"
            if isinstance(unwrapped, JointStoreRiderPolicy)
            else "baseline"
        )
        candidate_distances = sorted(
            (
                haversine_distance_km(rider.position, pickup_position),
                rider.id,
            )
            for rider in available_riders
        )
        if candidate_distances and candidate_distances[0][1] == selected_rider_id:
            reason_codes.append("lowest_pickup_distance")
            if pickup_eta is not None:
                reason_codes.append("lowest_pickup_eta")
                rider_note = (
                    f"Rider {selected_rider_id} selected with the lowest pickup distance "
                    f"({pickup_distance_km:.2f} km, ETA {pickup_eta:.1f} min) among "
                    f"{len(available_riders)} available riders."
                )
            else:
                rider_note = (
                    f"Rider {selected_rider_id} selected with the lowest pickup distance "
                    f"({pickup_distance_km:.2f} km)."
                )
            if len(candidate_distances) > 1:
                policy_details["runner_up_rider_id"] = candidate_distances[1][1]
                policy_details["runner_up_pickup_distance_km"] = round(
                    candidate_distances[1][0], 4
                )
        else:
            reason_codes.append("policy_selected")
    else:
        policy_name = type(unwrapped).__name__
        reason_codes.append("policy_selected")

    summary_parts = [*store_notes, rider_note]
    return AssignmentExplanation(
        order_id=order_id,
        selected_rider_id=selected_rider_id,
        policy_name=policy_name,
        reason_codes=tuple(reason_codes),
        summary=" ".join(summary_parts),
        pickup_distance_km=pickup_distance_km,
        pickup_eta_minutes=pickup_eta,
        eligible_candidate_count=eligible_count,
        unavailable_rider_counts=unavailable_counts,
        unavailable_riders=tuple(unavailable_list),
        preferred_store_id=(
            store_decision.preferred_store_id if store_decision else None
        ),
        selected_store_id=(
            store_decision.selected_store_id if store_decision else None
        ),
        store_reason_codes=store_codes,
        selected_delivery_distance_km=(
            store_decision.selected_delivery_distance_km if store_decision else None
        ),
        preferred_delivery_distance_km=(
            store_decision.preferred_delivery_distance_km if store_decision else None
        ),
        policy_details=policy_details,
    )
