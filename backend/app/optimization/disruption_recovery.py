from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Sequence

from app.optimization.baseline import haversine_distance_km
from app.optimization.eta_model import CustomerMLETAEngine

DisruptionEventType = Literal["rain", "traffic", "stockout", "rider_shortage"]

ZONE_LABELS: dict[str, str] = {
    "DS-01": "Zone A · Indiranagar",
    "DS-02": "Zone B · Koramangala",
    "DS-03": "Zone C · CBD",
}


@dataclass(frozen=True)
class DisruptionInjectionSpec:
    event_type: DisruptionEventType
    zone_id: str | None = None
    at_time_minutes: float | None = None
    duration_minutes: float = 30.0
    traffic_multiplier: float = 1.45
    affected_fraction: float = 0.40
    sku_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class DecisionLogEntry:
    time_minutes: float
    event_type: DisruptionEventType
    zone_id: str
    zone_label: str
    affected_orders: int
    replanned_orders: int
    skipped_hysteresis_orders: int
    avg_eta_delta_minutes: float
    sla_saved_count: int
    banner: str
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "time_minutes": round(self.time_minutes, 3),
            "event_type": self.event_type,
            "zone_id": self.zone_id,
            "zone_label": self.zone_label,
            "affected_orders": self.affected_orders,
            "replanned_orders": self.replanned_orders,
            "skipped_hysteresis_orders": self.skipped_hysteresis_orders,
            "avg_eta_delta_minutes": round(self.avg_eta_delta_minutes, 2),
            "sla_saved_count": self.sla_saved_count,
            "banner": self.banner,
            "reason": self.reason,
        }


class DisruptionRecoveryEngine:
    """5-stage event-driven disruption recovery with net-gain hysteresis & decision log."""

    def __init__(
        self,
        *,
        sla_minutes: float = 30.0,
        min_net_eta_gain_minutes: float = 1.25,
        road_factor: float = 1.32,
    ) -> None:
        self.sla_minutes = float(sla_minutes)
        self.min_net_eta_gain_minutes = float(min_net_eta_gain_minutes)
        self.road_factor = float(road_factor)
        self.decision_log: list[DecisionLogEntry] = []

    def resolve_zone_label(self, zone_id: str | None) -> tuple[str, str]:
        resolved = zone_id if zone_id in ZONE_LABELS else "DS-01"
        return resolved, ZONE_LABELS[resolved]

    def _dist_km(self, a: tuple[float, float], b: tuple[float, float]) -> float:
        return haversine_distance_km(a, b) * self.road_factor

    def recover_from_disruption(
        self,
        *,
        spec: DisruptionInjectionSpec,
        current_time_minutes: float,
        stores: Sequence[Any],
        orders: Sequence[Any],
        available_riders: Sequence[Any],
        speed_kmph: float,
        traffic_multiplier: float,
        is_rain: bool,
        eta_engine: CustomerMLETAEngine | None = None,
        picker_wait_by_store: dict[str, float] | None = None,
    ) -> DecisionLogEntry:
        """Execute 5-stage recovery over ONLY impacted active orders."""
        zone_id, zone_label = self.resolve_zone_label(spec.zone_id)
        stores_by_id = {s.id: s for s in stores}
        target_store = stores_by_id.get(zone_id) or (stores[0] if stores else None)
        picker_waits = picker_wait_by_store or {}

        # Stage 2: Impact Assessment (only active un-delivered orders near/at affected zone)
        active_states = {"created", "queued", "picking", "ready", "assigned", "in_transit"}
        affected_orders: list[Any] = []
        for order in orders:
            status_val = getattr(order.status, "value", str(order.status)).lower()
            if status_val not in active_states:
                continue
            if spec.zone_id is None:
                affected_orders.append(order)
                continue
            if order.store_id == zone_id:
                affected_orders.append(order)
                continue
            if target_store is not None:
                if self._dist_km(target_store.position, order.customer_position) <= 5.5:
                    affected_orders.append(order)

        replanned_count = 0
        skipped_hysteresis = 0
        eta_deltas: list[float] = []
        sla_saved = 0

        # Stage 3 & 4: Recompute ETAs + evaluate alternative store/route assignments
        effective_speed = max(12.0, float(speed_kmph))
        for order in affected_orders:
            cur_store = stores_by_id.get(order.store_id) if order.store_id else target_store
            if cur_store is None:
                continue
            status_val = getattr(order.status, "value", str(order.status)).lower()
            can_reroute_store = status_val in {"created", "queued"} and not bool(
                getattr(order, "inventory_reserved", False)
            )

            # Unmitigated projected ETA from remaining store-to-customer leg + disruption shock
            cur_wait = picker_waits.get(cur_store.id, 1.5)
            cur_dist_km = self._dist_km(cur_store.position, order.customer_position)
            cur_delivery_min = cur_dist_km / effective_speed * 60.0 * traffic_multiplier
            nearby_cur = [
                self._dist_km(r.position, cur_store.position)
                / effective_speed
                * 60.0
                * traffic_multiplier
                for r in available_riders
            ]
            cur_pickup_min = min(nearby_cur) if nearby_cur else 2.2 * traffic_multiplier
            if spec.event_type == "rider_shortage" and cur_store.id == zone_id:
                cur_pickup_min += 4.5
            elif spec.event_type in {"rain", "traffic"} and traffic_multiplier >= 1.25:
                cur_delivery_min *= 1.15  # unmitigated congestion delay without re-route

            cur_in_stock = all(
                cur_store.inventory.get(line.product_id, 0) >= line.quantity
                for line in order.lines
            )
            unmitigated_total_eta = max(
                1.0,
                (current_time_minutes - order.created_at)
                + max(cur_wait, cur_pickup_min)
                + cur_delivery_min,
            )

            best_store = cur_store
            best_total_eta = unmitigated_total_eta
            rescued_stockout = False

            # Evaluate alternate stores with stock & idle nearby riders
            if can_reroute_store and len(stores) > 1:
                for cand_store in stores:
                    if cand_store.id == cur_store.id:
                        continue
                    has_stock = all(
                        cand_store.inventory.get(line.product_id, 0) >= line.quantity
                        for line in order.lines
                    )
                    if not has_stock:
                        continue
                    cand_wait = picker_waits.get(cand_store.id, 1.0)
                    cand_dist_km = self._dist_km(cand_store.position, order.customer_position)
                    cand_delivery_min = (
                        cand_dist_km / effective_speed * 60.0 * traffic_multiplier
                    )
                    # Find closest eligible rider to candidate store
                    nearby_pickups = [
                        self._dist_km(r.position, cand_store.position)
                        / effective_speed
                        * 60.0
                        * traffic_multiplier
                        for r in available_riders
                    ]
                    cand_pickup_min = min(nearby_pickups) if nearby_pickups else 2.2
                    cand_total_eta = max(
                        1.0,
                        (current_time_minutes - order.created_at)
                        + max(cand_wait, cand_pickup_min)
                        + cand_delivery_min,
                    )
                    if (not cur_in_stock) or (cand_total_eta < best_total_eta):
                        best_total_eta = cand_total_eta
                        best_store = cand_store
                        if not cur_in_stock:
                            rescued_stockout = True

            # Also consider proactive route/dispatch priority mitigation at same store
            if best_store.id == cur_store.id:
                nearby_cur = [
                    self._dist_km(r.position, cur_store.position)
                    / effective_speed
                    * 60.0
                    * traffic_multiplier
                    for r in available_riders
                ]
                mitigated_pickup = min(nearby_cur) if nearby_cur else 1.8
                mitigated_delivery = (
                    cur_dist_km / effective_speed * 60.0 * traffic_multiplier
                )
                mitigated_eta = max(
                    1.0,
                    (current_time_minutes - order.created_at)
                    + max(cur_wait, mitigated_pickup)
                    + mitigated_delivery,
                )
                if mitigated_eta < best_total_eta:
                    best_total_eta = mitigated_eta

            eta_gain = unmitigated_total_eta - best_total_eta
            rescued_sla = (
                unmitigated_total_eta > self.sla_minutes >= best_total_eta
            )

            # Stage 5: Net-gain hysteresis gate prevents plan churn
            if rescued_stockout or rescued_sla or eta_gain >= self.min_net_eta_gain_minutes:
                if best_store.id != order.store_id:
                    order.store_id = best_store.id
                if eta_engine is not None:
                    best_dist_min = (
                        self._dist_km(best_store.position, order.customer_position)
                        / effective_speed
                        * 60.0
                        * traffic_multiplier
                    )
                    order.promised_eta_minutes = eta_engine.compute_live_eta_from_plan(
                        order_created_at=order.created_at,
                        current_time_minutes=current_time_minutes,
                        estimated_pick_ready_at=current_time_minutes + picker_waits.get(best_store.id, 1.5),
                        rider_arrival_at_store_minutes=current_time_minutes + 1.5,
                        route_leg_minutes_to_customer=best_dist_min,
                        traffic_multiplier=traffic_multiplier,
                    )
                else:
                    order.promised_eta_minutes = round(best_total_eta, 4)

                replanned_count += 1
                eta_deltas.append(max(0.0, eta_gain))
                if rescued_sla:
                    sla_saved += 1
            else:
                skipped_hysteresis += 1
                # Still refresh live ETA honestly under updated disruption conditions
                if eta_engine is not None and order.promised_eta_minutes is not None:
                    cur_leg_min = (
                        self._dist_km(cur_store.position, order.customer_position)
                        / effective_speed
                        * 60.0
                        * traffic_multiplier
                    )
                    order.promised_eta_minutes = eta_engine.compute_live_eta_from_plan(
                        order_created_at=order.created_at,
                        current_time_minutes=current_time_minutes,
                        estimated_pick_ready_at=current_time_minutes + cur_wait,
                        rider_arrival_at_store_minutes=current_time_minutes + 1.8,
                        route_leg_minutes_to_customer=cur_leg_min,
                        traffic_multiplier=traffic_multiplier,
                    )

        avg_delta = (
            round(sum(eta_deltas) / len(eta_deltas), 2) if eta_deltas else 0.0
        )
        title_map = {
            "rain": "Rain",
            "traffic": "Traffic Spike",
            "stockout": "SKU Stockout",
            "rider_shortage": "Rider Shortage",
        }
        event_title = title_map.get(spec.event_type, spec.event_type.title())
        if replanned_count > 0:
            banner = (
                f"{event_title} · {zone_label} -> {replanned_count} orders re-planned, "
                f"avg ETA {avg_delta:.1f} min lower"
            )
            if sla_saved > 0:
                banner += f" ({sla_saved} SLA-saved)"
        else:
            banner = (
                f"{event_title} · {zone_label} -> {len(affected_orders)} active orders "
                f"assessed (0 re-planned, hysteresis kept {skipped_hysteresis} stable)"
            )
        reason = (
            f"5-stage recovery at t={current_time_minutes:.1f}m: assessed {len(affected_orders)} "
            f"impacted orders, applied net-gain threshold {self.min_net_eta_gain_minutes:.2f}m "
            f"(is_rain={is_rain}, traffic={traffic_multiplier:.2f}x)."
        )
        entry = DecisionLogEntry(
            time_minutes=current_time_minutes,
            event_type=spec.event_type,
            zone_id=zone_id,
            zone_label=zone_label,
            affected_orders=len(affected_orders),
            replanned_orders=replanned_count,
            skipped_hysteresis_orders=skipped_hysteresis,
            avg_eta_delta_minutes=avg_delta,
            sla_saved_count=sla_saved,
            banner=banner,
            reason=reason,
        )
        self.decision_log.append(entry)
        return entry
