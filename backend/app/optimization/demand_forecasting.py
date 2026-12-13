from __future__ import annotations

import math
import random
import sys
from dataclasses import dataclass
from typing import Any, Sequence

from app.optimization.baseline import haversine_distance_km
from app.optimization.dispatch_context import Position

try:
    import h3 as _h3  # type: ignore[import-not-found]

    _H3_AVAILABLE = hasattr(_h3, "latlng_to_cell")
except Exception:
    _h3 = None
    _H3_AVAILABLE = False

try:
    try:
        import pandas as _pd  # type: ignore[import-not-found]
        del _pd
    except Exception:
        sys.modules["pandas"] = None  # type: ignore[assignment]
    import lightgbm as _lgb  # type: ignore[import-not-found]
    import numpy as _np  # type: ignore[import-not-found]

    _LGBM_AVAILABLE = True
except Exception:
    _lgb = None
    _np = None
    _LGBM_AVAILABLE = False

BENGALURU_ORIGIN: Position = (12.965, 77.611)
DEFAULT_HEX_RADIUS_KM = 0.65
_KM_PER_DEG_LAT = 110.574
_KM_PER_DEG_LON = 111.320 * math.cos(math.radians(BENGALURU_ORIGIN[0]))


def _latlon_to_xy_km(pos: Position) -> tuple[float, float]:
    dx = (pos[1] - BENGALURU_ORIGIN[1]) * _KM_PER_DEG_LON
    dy = (pos[0] - BENGALURU_ORIGIN[0]) * _KM_PER_DEG_LAT
    return dx, dy


def _xy_km_to_latlon(x_km: float, y_km: float) -> Position:
    lat = BENGALURU_ORIGIN[0] + y_km / _KM_PER_DEG_LAT
    lon = BENGALURU_ORIGIN[1] + x_km / _KM_PER_DEG_LON
    return (round(lat, 6), round(lon, 6))


def _axial_round(qf: float, rf: float) -> tuple[int, int]:
    sf = -qf - rf
    q = round(qf)
    r = round(rf)
    s = round(sf)
    q_diff = abs(q - qf)
    r_diff = abs(r - rf)
    s_diff = abs(s - sf)
    if q_diff > r_diff and q_diff > s_diff:
        q = -r - s
    elif r_diff > s_diff:
        r = -q - s
    return int(q), int(r)


def latlng_to_hex(
    pos: Position,
    *,
    resolution: int = 8,
    radius_km: float = DEFAULT_HEX_RADIUS_KM,
) -> str:
    if _H3_AVAILABLE and _h3 is not None:
        return str(_h3.latlng_to_cell(pos[0], pos[1], resolution))
    x_km, y_km = _latlon_to_xy_km(pos)
    qf = (math.sqrt(3.0) / 3.0 * x_km - 1.0 / 3.0 * y_km) / radius_km
    rf = (2.0 / 3.0 * y_km) / radius_km
    q, r = _axial_round(qf, rf)
    return f"hex8_{q}_{r}"


def hex_to_center(
    hex_id: str,
    *,
    radius_km: float = DEFAULT_HEX_RADIUS_KM,
) -> Position:
    if _H3_AVAILABLE and _h3 is not None and not hex_id.startswith("hex8_"):
        lat, lng = _h3.cell_to_latlng(hex_id)
        return (round(float(lat), 6), round(float(lng), 6))
    _, q_str, r_str = hex_id.split("_")
    q, r = int(q_str), int(r_str)
    x_km = radius_km * math.sqrt(3.0) * (q + r / 2.0)
    y_km = radius_km * 1.5 * r
    return _xy_km_to_latlon(x_km, y_km)


def hex_to_boundary(
    hex_id: str,
    *,
    radius_km: float = DEFAULT_HEX_RADIUS_KM,
) -> list[list[float]]:
    if _H3_AVAILABLE and _h3 is not None and not hex_id.startswith("hex8_"):
        boundary = _h3.cell_to_boundary(hex_id)
        return [[round(float(lat), 6), round(float(lng), 6)] for lat, lng in boundary]
    center = hex_to_center(hex_id, radius_km=radius_km)
    cx, cy = _latlon_to_xy_km(center)
    vertices: list[list[float]] = []
    for k in range(6):
        angle = math.radians(60 * k - 30)
        vx = cx + radius_km * math.cos(angle)
        vy = cy + radius_km * math.sin(angle)
        lat, lng = _xy_km_to_latlon(vx, vy)
        vertices.append([lat, lng])
    return vertices


def generate_bengaluru_hex_cells(
    store_positions: Sequence[Position],
    *,
    ring_steps: int = 2,
    resolution: int = 8,
    radius_km: float = DEFAULT_HEX_RADIUS_KM,
) -> tuple[str, ...]:
    cells: set[str] = set()
    for pos in store_positions:
        center_hex = latlng_to_hex(pos, resolution=resolution, radius_km=radius_km)
        cells.add(center_hex)
        if _H3_AVAILABLE and _h3 is not None and not center_hex.startswith("hex8_"):
            cells.update(str(c) for c in _h3.grid_disk(center_hex, ring_steps))
        else:
            _, cq_str, cr_str = center_hex.split("_")
            cq, cr = int(cq_str), int(cr_str)
            for dq in range(-ring_steps, ring_steps + 1):
                for dr in range(
                    max(-ring_steps, -dq - ring_steps),
                    min(ring_steps, -dq + ring_steps) + 1,
                ):
                    cells.add(f"hex8_{cq + dq}_{cr + dr}")
    return tuple(sorted(cells))


@dataclass(frozen=True)
class HexZoneForecast:
    hex_id: str
    center: tuple[float, float]
    boundary: list[list[float]]
    expected_demand: float
    rider_supply: float
    zone_pressure: float
    nearest_store_id: str
    model_backend: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "hex_id": self.hex_id,
            "center": [self.center[0], self.center[1]],
            "boundary": self.boundary,
            "expected_demand": round(self.expected_demand, 3),
            "rider_supply": round(self.rider_supply, 3),
            "zone_pressure": round(self.zone_pressure, 3),
            "nearest_store_id": self.nearest_store_id,
            "model_backend": self.model_backend,
        }


class LightGBMDemandForecaster:
    """Forecasts 15-30 min H3 hex demand using LightGBM with heuristic fallback."""

    _cached_models: dict[int, Any] = {}

    def __init__(
        self,
        *,
        seed: int = 42,
        horizon_minutes: float = 20.0,
        use_heuristic_only: bool = False,
    ) -> None:
        self.seed = seed
        self.horizon_minutes = horizon_minutes
        self.use_heuristic_only = use_heuristic_only
        self._model = None if use_heuristic_only else self._get_or_train_model(seed)
        self.backend_name = (
            "lightgbm" if self._model is not None else "heuristic_fallback"
        )

    @classmethod
    def _get_or_train_model(cls, seed: int) -> Any:
        if not _LGBM_AVAILABLE or _lgb is None or _np is None:
            return None
        if seed in cls._cached_models:
            return cls._cached_models[seed]

        rng = random.Random(seed + 101)
        rows: list[list[float]] = []
        targets: list[float] = []
        for _ in range(360):
            t_norm = rng.random()
            count_15m = rng.uniform(0.0, 14.0)
            count_30m = count_15m + rng.uniform(0.0, 14.0)
            count_60m = count_30m + rng.uniform(0.0, 22.0)
            pending = rng.uniform(0.0, 6.0)
            dist_store_km = rng.uniform(0.0, 4.5)
            is_rain = 1.0 if rng.random() < 0.25 else 0.0

            baseline_15m = max(0.2, count_60m / 4.0)
            momentum = count_15m / baseline_15m
            store_decay = math.exp(-dist_store_km / 2.6)
            rush_wave = 1.0 + 0.32 * math.exp(-((t_norm - 0.45) ** 2) / 0.06)
            rain_lift = 1.12 if is_rain > 0.5 else 1.0

            y = (
                (0.55 * count_15m + 0.28 * (count_30m - count_15m) + 0.35 * pending)
                * (0.75 + 0.25 * min(momentum, 2.5))
                * rush_wave
                * rain_lift
                * (0.75 + 0.35 * store_decay)
            )
            noise = rng.uniform(-0.18, 0.18)
            rows.append(
                [
                    t_norm,
                    count_15m,
                    count_30m,
                    count_60m,
                    momentum,
                    pending,
                    dist_store_km,
                    is_rain,
                ]
            )
            targets.append(max(0.0, y + noise))

        x_train = _np.array(rows, dtype=float)
        y_train = _np.array(targets, dtype=float)
        model = _lgb.LGBMRegressor(
            n_estimators=28,
            learning_rate=0.12,
            max_depth=4,
            num_leaves=12,
            min_child_samples=10,
            random_state=seed,
            n_jobs=1,
            verbose=-1,
        )
        model.fit(x_train, y_train)
        cls._cached_models[seed] = model
        return model

    def predict_hex_demand(
        self,
        *,
        current_time_minutes: float,
        duration_minutes: float,
        count_15m: int,
        count_30m: int,
        count_60m: int,
        pending_orders: int,
        nearest_store_distance_km: float,
        weather_condition: str = "clear",
    ) -> float:
        t_norm = min(1.0, max(0.0, current_time_minutes / max(1.0, duration_minutes)))
        baseline_15m = max(0.25, count_60m / 4.0)
        momentum = min(3.0, count_15m / baseline_15m)
        is_rain = 1.0 if weather_condition.lower() == "rain" else 0.0

        if self._model is not None and _np is not None:
            features = _np.array(
                [
                    [
                        t_norm,
                        float(count_15m),
                        float(count_30m),
                        float(count_60m),
                        float(momentum),
                        float(pending_orders),
                        float(nearest_store_distance_km),
                        is_rain,
                    ]
                ],
                dtype=float,
            )
            raw = float(self._model.predict(features)[0])
            scale = self.horizon_minutes / 20.0
            return max(0.0, raw * scale)

        # Calibrated EWMA / surge heuristic fallback
        ewma = 0.65 * count_15m + 0.30 * max(0, count_30m - count_15m) + 0.4 * pending_orders
        rain_boost = 1.10 if is_rain > 0.5 else 1.0
        return max(0.0, ewma * (0.8 + 0.2 * min(momentum, 2.2)) * rain_boost * (self.horizon_minutes / 20.0))

    def forecast_network(
        self,
        *,
        current_time_minutes: float,
        duration_minutes: float,
        stores: Sequence[Any],
        orders: Sequence[Any],
        riders: Sequence[Any],
        unavailable_rider_ids: set[str] | None = None,
        weather_condition: str = "clear",
    ) -> tuple[HexZoneForecast, ...]:
        if not stores:
            return ()
        unavailable = unavailable_rider_ids or set()
        store_positions = [s.position for s in stores]
        base_cells = set(generate_bengaluru_hex_cells(store_positions, ring_steps=2))

        order_hex_counts_15: dict[str, int] = {}
        order_hex_counts_30: dict[str, int] = {}
        order_hex_counts_60: dict[str, int] = {}
        pending_by_hex: dict[str, int] = {}

        for order in orders:
            if order.created_at > current_time_minutes:
                continue
            hex_id = latlng_to_hex(order.customer_position)
            base_cells.add(hex_id)
            age = current_time_minutes - order.created_at
            if age <= 15.0:
                order_hex_counts_15[hex_id] = order_hex_counts_15.get(hex_id, 0) + 1
            if age <= 30.0:
                order_hex_counts_30[hex_id] = order_hex_counts_30.get(hex_id, 0) + 1
            if age <= 60.0:
                order_hex_counts_60[hex_id] = order_hex_counts_60.get(hex_id, 0) + 1
            status_val = getattr(order.status, "value", str(order.status))
            if status_val in {"created", "queued", "picking", "ready"}:
                pending_by_hex[hex_id] = pending_by_hex.get(hex_id, 0) + 1

        supply_by_hex: dict[str, float] = {}
        for rider in riders:
            if rider.id in unavailable:
                continue
            status_val = getattr(rider.status, "value", str(rider.status))
            weight = 1.0 if status_val == "available" else 0.45
            rider_hex = latlng_to_hex(rider.position)
            base_cells.add(rider_hex)
            supply_by_hex[rider_hex] = supply_by_hex.get(rider_hex, 0.0) + weight
            target_store_id = getattr(rider, "repositioning_target_store_id", None)
            if status_val == "repositioning" and target_store_id:
                target_store = next((s for s in stores if s.id == target_store_id), None)
                if target_store is not None:
                    target_hex = latlng_to_hex(target_store.position)
                    supply_by_hex[target_hex] = supply_by_hex.get(target_hex, 0.0) + 0.85

        forecasts: list[HexZoneForecast] = []
        for hex_id in sorted(base_cells):
            center = hex_to_center(hex_id)
            boundary = hex_to_boundary(hex_id)
            nearest_store = min(
                stores,
                key=lambda s: (haversine_distance_km(center, s.position), s.id),
            )
            dist_km = haversine_distance_km(center, nearest_store.position)
            expected = self.predict_hex_demand(
                current_time_minutes=current_time_minutes,
                duration_minutes=duration_minutes,
                count_15m=order_hex_counts_15.get(hex_id, 0),
                count_30m=order_hex_counts_30.get(hex_id, 0),
                count_60m=order_hex_counts_60.get(hex_id, 0),
                pending_orders=pending_by_hex.get(hex_id, 0),
                nearest_store_distance_km=dist_km,
                weather_condition=weather_condition,
            )
            supply = supply_by_hex.get(hex_id, 0.0)
            pressure = expected - supply
            forecasts.append(
                HexZoneForecast(
                    hex_id=hex_id,
                    center=center,
                    boundary=boundary,
                    expected_demand=expected,
                    rider_supply=supply,
                    zone_pressure=pressure,
                    nearest_store_id=nearest_store.id,
                    model_backend=self.backend_name,
                )
            )
        return tuple(forecasts)
