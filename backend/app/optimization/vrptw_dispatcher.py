from __future__ import annotations

import itertools
import math
import time
from dataclasses import dataclass
from typing import Any, Sequence

from app.optimization.baseline import haversine_distance_km
from app.optimization.dispatch_context import Position
from app.optimization.rider_safety import RiderSafetyGuard

try:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2  # type: ignore[import-not-found]

    _ORTOOLS_AVAILABLE = True
except Exception:
    pywrapcp = None
    routing_enums_pb2 = None
    _ORTOOLS_AVAILABLE = False


@dataclass(frozen=True)
class VRPTWOrderCandidate:
    id: str
    store_id: str
    store_position: Position
    customer_position: Position
    created_at: float
    estimated_ready_at_minutes: float


@dataclass(frozen=True)
class BatchRoutePlan:
    rider_id: str
    ordered_orders: tuple[VRPTWOrderCandidate, ...]
    pickup_distance_km: float
    route_distance_km: float
    projected_stop_etas_minutes: tuple[float, ...]
    sla_validated: bool
    sla_split_applied: bool
    solver_backend: str
    solver_latency_ms: float


class RollingHorizonVRPTWDispatcher:
    """7-step SLA-aware VRPTW batching & dispatch solver (< 2 s time-boxed)."""

    def __init__(
        self,
        *,
        sla_minutes: float = 30.0,
        max_batch_size: int = 3,
        max_ready_spread_minutes: float = 3.5,
        max_detour_ratio: float = 1.45,
        time_budget_ms: float = 1500.0,
        road_factor: float = 1.32,
        use_ortools: bool = True,
    ) -> None:
        self.sla_minutes = float(sla_minutes)
        self.max_batch_size = max(1, int(max_batch_size))
        self.max_ready_spread_minutes = float(max_ready_spread_minutes)
        self.max_detour_ratio = float(max_detour_ratio)
        self.time_budget_ms = min(1900.0, max(50.0, float(time_budget_ms)))
        self.road_factor = float(road_factor)
        self.use_ortools = use_ortools and _ORTOOLS_AVAILABLE
        self.last_solver_backend = (
            "ortools_vrptw" if self.use_ortools else "rolling_horizon_greedy_2opt"
        )

    def _dist_km(self, a: Position, b: Position) -> float:
        return haversine_distance_km(a, b) * self.road_factor

    def _travel_min(
        self,
        a: Position,
        b: Position,
        speed_kmph: float,
        traffic_multiplier: float,
    ) -> float:
        return self._dist_km(a, b) / speed_kmph * 60.0 * traffic_multiplier

    def _optimize_stop_sequence(
        self,
        store_pos: Position,
        orders: Sequence[VRPTWOrderCandidate],
        speed_kmph: float,
        traffic_multiplier: float,
        deadline_epoch_ms: float,
    ) -> tuple[tuple[VRPTWOrderCandidate, ...], str]:
        if len(orders) <= 1:
            return tuple(orders), "single_stop"

        # 1. Try OR-Tools VRPTW if native module is permitted & loaded
        if self.use_ortools and pywrapcp is not None and routing_enums_pb2 is not None:
            try:
                remaining_ms = max(50, int((deadline_epoch_ms - time.perf_counter()) * 1000))
                nodes = [store_pos] + [o.customer_position for o in orders]
                n = len(nodes)
                manager = pywrapcp.RoutingIndexManager(n, 1, 0)
                routing = pywrapcp.RoutingModel(manager)

                def time_cb(from_idx: int, to_idx: int) -> int:
                    u = manager.IndexToNode(from_idx)
                    v = manager.IndexToNode(to_idx)
                    if v == 0:
                        return 0
                    secs = int(round(self._travel_min(nodes[u], nodes[v], speed_kmph, traffic_multiplier) * 60))
                    return max(1, secs)

                cb_idx = routing.RegisterTransitCallback(time_cb)
                routing.SetArcCostEvaluatorOfAllVehicles(cb_idx)
                routing.AddDimension(cb_idx, 3600, 7200, True, "Time")
                time_dim = routing.GetDimensionOrDie("Time")
                for idx, order in enumerate(orders, start=1):
                    r_idx = manager.NodeToIndex(idx)
                    sla_sec = int(max(60.0, (order.created_at + self.sla_minutes - order.estimated_ready_at_minutes) * 60.0))
                    time_dim.CumulVar(r_idx).SetRange(0, sla_sec * 3)

                params = pywrapcp.DefaultRoutingSearchParameters()
                params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
                params.time_limit.FromMilliseconds(remaining_ms)
                sol = routing.SolveWithParameters(params)
                if sol is not None:
                    seq: list[VRPTWOrderCandidate] = []
                    idx = routing.Start(0)
                    while not routing.IsEnd(idx):
                        node = manager.IndexToNode(idx)
                        if node > 0:
                            seq.append(orders[node - 1])
                        idx = sol.Value(routing.NextVar(idx))
                    if len(seq) == len(orders):
                        return tuple(seq), "ortools_vrptw"
            except Exception:
                pass

        # 2. Deterministic time-boxed Greedy Insertion + 2-Opt fallback
        if len(orders) <= 5:
            # Exact / 2-opt check over small rolling-horizon batch, weighted by SLA slack
            best_seq = tuple(orders)
            best_score = float("inf")
            for perm in itertools.permutations(orders):
                if time.perf_counter() >= deadline_epoch_ms:
                    break
                cur = store_pos
                elapsed = 0.0
                penalty = 0.0
                for stop in perm:
                    leg = self._travel_min(cur, stop.customer_position, speed_kmph, traffic_multiplier)
                    elapsed += leg
                    completion = stop.estimated_ready_at_minutes + elapsed
                    lateness = max(0.0, completion - (stop.created_at + self.sla_minutes))
                    penalty += elapsed + 6.0 * lateness
                    cur = stop.customer_position
                if penalty < best_score:
                    best_score = penalty
                    best_seq = perm
            return best_seq, "rolling_horizon_greedy_2opt"

        # Nearest-neighbor greedy insertion + 2-opt swap refinement
        unvisited = list(orders)
        route: list[VRPTWOrderCandidate] = []
        cur = store_pos
        while unvisited:
            nxt = min(
                unvisited,
                key=lambda o: (
                    self._travel_min(cur, o.customer_position, speed_kmph, traffic_multiplier)
                    + 0.4 * max(0.0, o.created_at + self.sla_minutes - o.estimated_ready_at_minutes),
                    o.id,
                ),
            )
            route.append(nxt)
            unvisited.remove(nxt)
            cur = nxt.customer_position

        # 2-opt pass within time budget
        improved = True
        while improved and time.perf_counter() < deadline_epoch_ms:
            improved = False
            for i in range(len(route) - 1):
                for j in range(i + 1, len(route)):
                    if time.perf_counter() >= deadline_epoch_ms:
                        break
                    cand = route[:i] + list(reversed(route[i : j + 1])) + route[j + 1 :]
                    if self._route_cost(store_pos, cand, speed_kmph, traffic_multiplier) < self._route_cost(
                        store_pos, route, speed_kmph, traffic_multiplier
                    ) - 1e-6:
                        route = cand
                        improved = True
        return tuple(route), "rolling_horizon_greedy_2opt"

    def _route_cost(
        self,
        store_pos: Position,
        seq: Sequence[VRPTWOrderCandidate],
        speed_kmph: float,
        traffic_multiplier: float,
    ) -> float:
        cur = store_pos
        elapsed = 0.0
        cost = 0.0
        for stop in seq:
            elapsed += self._travel_min(cur, stop.customer_position, speed_kmph, traffic_multiplier)
            lateness = max(0.0, (stop.estimated_ready_at_minutes + elapsed) - (stop.created_at + self.sla_minutes))
            cost += elapsed + 6.0 * lateness
            cur = stop.customer_position
        return cost

    def _evaluate_route_etas(
        self,
        *,
        rider_pos: Position,
        store_pos: Position,
        seq: Sequence[VRPTWOrderCandidate],
        current_time_minutes: float,
        speed_kmph: float,
        traffic_multiplier: float,
    ) -> tuple[float, float, tuple[float, ...]]:
        pickup_km = self._dist_km(rider_pos, store_pos)
        pickup_min = pickup_km / speed_kmph * 60.0 * traffic_multiplier
        rider_at_store = current_time_minutes + pickup_min
        max_ready = max(o.estimated_ready_at_minutes for o in seq)
        depart_store = max(rider_at_store, max_ready)

        cur = store_pos
        elapsed = 0.0
        total_route_km = 0.0
        etas: list[float] = []
        for stop in seq:
            leg_km = self._dist_km(cur, stop.customer_position)
            total_route_km += leg_km
            elapsed += leg_km / speed_kmph * 60.0 * traffic_multiplier
            etas.append(depart_store + elapsed)
            cur = stop.customer_position
        return pickup_km, total_route_km, tuple(etas)

    def plan_dispatch_batch(
        self,
        *,
        anchor_order: VRPTWOrderCandidate,
        store_pool_candidates: Sequence[VRPTWOrderCandidate],
        available_riders: Sequence[Any],
        current_time_minutes: float,
        speed_kmph: float,
        traffic_multiplier: float = 1.0,
        safety_guard: RiderSafetyGuard | None = None,
    ) -> BatchRoutePlan | None:
        """Execute Steps 4-7: Rider-Safe filtering, VRPTW batching, SLA validation, assignment."""
        started = time.perf_counter()
        deadline = started + self.time_budget_ms / 1000.0

        # Step 4: Rider-Safe filtering
        candidates = (
            safety_guard.filter_eligible_riders(
                available_riders,
                current_time_minutes=current_time_minutes,
            )
            if safety_guard is not None
            else tuple(available_riders)
        )
        if not candidates:
            return None

        # Choose rider minimizing pickup ETA + SLA risk + workload balance
        best_rider = min(
            candidates,
            key=lambda r: (
                self._travel_min(r.position, anchor_order.store_position, speed_kmph, traffic_multiplier)
                + 0.05 * float(getattr(r, "cumulative_busy_minutes", 0.0)),
                r.id,
            ),
        )

        # Step 5: Rolling-horizon candidate batching at the same store
        store_pos = anchor_order.store_position
        batch: list[VRPTWOrderCandidate] = [anchor_order]
        eligible_mates = [
            o
            for o in store_pool_candidates
            if o.id != anchor_order.id
            and o.store_id == anchor_order.store_id
            and abs(o.estimated_ready_at_minutes - anchor_order.estimated_ready_at_minutes)
            <= self.max_ready_spread_minutes
        ]
        # Prefer nearby mates with urgent SLA deadlines
        eligible_mates.sort(
            key=lambda o: (
                self._dist_km(anchor_order.customer_position, o.customer_position),
                o.created_at,
                o.id,
            )
        )

        for mate in eligible_mates:
            if len(batch) >= self.max_batch_size or time.perf_counter() >= deadline:
                break
            # Check spatial alignment / detour ratio
            solo_anchor_km = self._dist_km(store_pos, anchor_order.customer_position)
            solo_mate_km = self._dist_km(store_pos, mate.customer_position)
            joint_km = min(
                solo_anchor_km + self._dist_km(anchor_order.customer_position, mate.customer_position),
                solo_mate_km + self._dist_km(mate.customer_position, anchor_order.customer_position),
            )
            if solo_anchor_km + solo_mate_km > 0:
                if joint_km / (solo_anchor_km + solo_mate_km) > 0.88:
                    continue
            batch.append(mate)

        seq, backend = self._optimize_stop_sequence(
            store_pos,
            batch,
            speed_kmph,
            traffic_multiplier,
            deadline,
        )
        pickup_km, route_km, stop_etas = self._evaluate_route_etas(
            rider_pos=best_rider.position,
            store_pos=store_pos,
            seq=seq,
            current_time_minutes=current_time_minutes,
            speed_kmph=speed_kmph,
            traffic_multiplier=traffic_multiplier,
        )

        # Step 6: SLA Validation — split batch if any co-batched order breaches SLA unnecessarily
        sla_split_applied = False
        if len(seq) > 1:
            any_breach = any(
                eta - stop.created_at > self.sla_minutes
                for stop, eta in zip(seq, stop_etas)
            )
            if any_breach and len(candidates) > 1:
                # Re-route to solo anchor order so SLA-critical orders aren't delayed by batching
                seq = (anchor_order,)
                sla_split_applied = True
                pickup_km, route_km, stop_etas = self._evaluate_route_etas(
                    rider_pos=best_rider.position,
                    store_pos=store_pos,
                    seq=seq,
                    current_time_minutes=current_time_minutes,
                    speed_kmph=speed_kmph,
                    traffic_multiplier=traffic_multiplier,
                )

        sla_ok = all(
            eta - stop.created_at <= self.sla_minutes
            for stop, eta in zip(seq, stop_etas)
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self.last_solver_backend = backend

        return BatchRoutePlan(
            rider_id=best_rider.id,
            ordered_orders=seq,
            pickup_distance_km=pickup_km,
            route_distance_km=route_km,
            projected_stop_etas_minutes=stop_etas,
            sla_validated=sla_ok,
            sla_split_applied=sla_split_applied,
            solver_backend=backend,
            solver_latency_ms=round(elapsed_ms, 4),
        )
