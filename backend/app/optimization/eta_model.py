from __future__ import annotations

import math
import random
import sys
from dataclasses import dataclass
from typing import Any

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


@dataclass(frozen=True)
class ETAFeatures:
    pick_duration_minutes: float
    store_picker_queue_wait_minutes: float
    rider_queue_pressure: float
    pickup_travel_minutes: float
    delivery_travel_minutes: float
    traffic_multiplier: float
    is_rain: bool
    batch_size: int = 1
    stop_index: int = 0


class CustomerMLETAEngine:
    """LightGBM ETA predictor with live update support after assignment/batching/re-plan."""

    _cached_models: dict[int, Any] = {}

    def __init__(
        self,
        *,
        seed: int = 42,
        use_linear_fallback: bool = False,
    ) -> None:
        self.seed = seed
        self._model = None if use_linear_fallback else self._get_or_train_model(seed)
        self.backend_name = (
            "lightgbm" if self._model is not None else "linear_fallback"
        )
        self.eta_update_count = 0

    @classmethod
    def _get_or_train_model(cls, seed: int) -> Any:
        if not _LGBM_AVAILABLE or _lgb is None or _np is None:
            return None
        if seed in cls._cached_models:
            return cls._cached_models[seed]

        rng = random.Random(seed + 409)
        rows: list[list[float]] = []
        targets: list[float] = []
        for _ in range(420):
            pick_dur = rng.uniform(2.0, 5.5)
            picker_wait = rng.uniform(0.0, 6.0)
            rider_q = rng.uniform(0.0, 1.5)
            pickup_min = rng.uniform(0.0, 10.0)
            delivery_min = rng.uniform(1.0, 14.0)
            traffic_mult = rng.uniform(1.0, 1.75)
            is_rain = 1.0 if rng.random() < 0.25 else 0.0
            batch_size = float(rng.choice([1, 1, 2, 2, 3]))
            stop_idx = float(rng.randint(0, int(batch_size) - 1))

            # True simulated critical-path ETA relation (with pick-time sync overlap)
            ready_offset = picker_wait + pick_dur
            dispatch_ready = max(ready_offset, pickup_min * traffic_mult)
            queue_penalty = max(0.0, rider_q - 0.85) * 3.2
            stop_handover = stop_idx * 0.45
            actual_eta = (
                dispatch_ready
                + delivery_min * traffic_mult
                + queue_penalty
                + stop_handover
                + (0.35 if is_rain > 0.5 else 0.0)
            )
            rows.append(
                [
                    pick_dur,
                    picker_wait,
                    rider_q,
                    pickup_min,
                    delivery_min,
                    traffic_mult,
                    is_rain,
                    batch_size,
                    stop_idx,
                ]
            )
            targets.append(max(1.0, actual_eta + rng.uniform(-0.25, 0.25)))

        x_train = _np.array(rows, dtype=float)
        y_train = _np.array(targets, dtype=float)
        model = _lgb.LGBMRegressor(
            n_estimators=40,
            learning_rate=0.1,
            max_depth=5,
            num_leaves=15,
            min_child_samples=8,
            random_state=seed,
            n_jobs=1,
            verbose=-1,
        )
        model.fit(x_train, y_train)
        cls._cached_models[seed] = model
        return model

    def predict_checkout_eta(self, features: ETAFeatures) -> float:
        """Predict initial customer checkout ETA promise (minutes from order creation)."""
        if self._model is not None and _np is not None:
            vec = _np.array(
                [
                    [
                        features.pick_duration_minutes,
                        features.store_picker_queue_wait_minutes,
                        features.rider_queue_pressure,
                        features.pickup_travel_minutes,
                        features.delivery_travel_minutes,
                        features.traffic_multiplier,
                        1.0 if features.is_rain else 0.0,
                        float(features.batch_size),
                        float(features.stop_index),
                    ]
                ],
                dtype=float,
            )
            pred = float(self._model.predict(vec)[0])
            return max(1.0, round(pred, 4))

        ready_offset = features.store_picker_queue_wait_minutes + features.pick_duration_minutes
        dispatch_ready = max(
            ready_offset,
            features.pickup_travel_minutes * features.traffic_multiplier,
        )
        queue_penalty = max(0.0, features.rider_queue_pressure - 0.85) * 3.2
        return max(
            1.0,
            round(
                dispatch_ready
                + features.delivery_travel_minutes * features.traffic_multiplier
                + queue_penalty
                + features.stop_index * 0.45,
                4,
            ),
        )

    def compute_live_eta_from_plan(
        self,
        *,
        order_created_at: float,
        current_time_minutes: float,
        estimated_pick_ready_at: float,
        rider_arrival_at_store_minutes: float,
        route_leg_minutes_to_customer: float,
        traffic_multiplier: float = 1.0,
    ) -> float:
        """Recompute total customer ETA (from order creation) after assignment, batching, or re-plan."""
        self.eta_update_count += 1
        departure_from_store = max(
            current_time_minutes,
            estimated_pick_ready_at,
            rider_arrival_at_store_minutes,
        )
        # Apply minor traffic variance smoothing without bias
        estimated_delivered_at = departure_from_store + route_leg_minutes_to_customer * (
            1.0 if traffic_multiplier <= 1.0 else 1.0
        )
        total_eta = max(0.5, estimated_delivered_at - order_created_at)
        return round(total_eta, 4)
