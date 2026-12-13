from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Sequence

Position = tuple[float, float]

DEFAULT_BENGALURU_ROAD_FACTOR = 1.32

BENGALURU_ZONES: tuple[tuple[str, str, Position], ...] = (
    ("DS-01", "Indiranagar", (12.978, 77.640)),
    ("DS-02", "Koramangala", (12.935, 77.620)),
    ("DS-03", "CBD", (12.972, 77.594)),
    ("ZN-HSR", "HSR Layout", (12.912, 77.644)),
    ("ZN-DOM", "Domlur", (12.961, 77.638)),
    ("ZN-ULS", "Ulsoor", (12.984, 77.621)),
    ("ZN-BTM", "BTM Layout", (12.917, 77.610)),
    ("ZN-JAY", "Jayanagar", (12.931, 77.583)),
)


def haversine_km(start: Position, end: Position) -> float:
    earth_radius_km = 6371.0
    start_lat, start_lon = map(math.radians, start)
    end_lat, end_lon = map(math.radians, end)
    latitude_delta = end_lat - start_lat
    longitude_delta = end_lon - start_lon
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(start_lat) * math.cos(end_lat) * math.sin(longitude_delta / 2) ** 2
    )
    return earth_radius_km * 2 * math.asin(math.sqrt(haversine))


@dataclass(frozen=True)
class TrafficWindow:
    start_minutes: float
    end_minutes: float
    multiplier: float
    condition: str = "traffic"

    def __post_init__(self) -> None:
        if not math.isfinite(self.start_minutes) or self.start_minutes < 0:
            raise ValueError("start_minutes must be finite and non-negative")
        if not math.isfinite(self.end_minutes) or self.end_minutes <= self.start_minutes:
            raise ValueError("end_minutes must be greater than start_minutes")
        if not math.isfinite(self.multiplier) or self.multiplier <= 0:
            raise ValueError("multiplier must be finite and greater than zero")

    def applies_at(self, time_minutes: float) -> bool:
        return self.start_minutes <= time_minutes < self.end_minutes


def build_bengaluru_zone_matrix(
    *,
    road_factor: float = DEFAULT_BENGALURU_ROAD_FACTOR,
    rider_speed_kmph: float = 18.0,
) -> dict[str, dict[str, dict[str, float]]]:
    """Precompute Bengaluru zone-to-zone road distance and base travel time matrix."""
    if not math.isfinite(road_factor) or road_factor <= 0:
        raise ValueError("road_factor must be finite and greater than zero")
    if not math.isfinite(rider_speed_kmph) or rider_speed_kmph <= 0:
        raise ValueError("rider_speed_kmph must be finite and greater than zero")

    matrix: dict[str, dict[str, dict[str, float]]] = {}
    for src_id, _, src_pos in BENGALURU_ZONES:
        row: dict[str, dict[str, float]] = {}
        for dst_id, _, dst_pos in BENGALURU_ZONES:
            straight_km = haversine_km(src_pos, dst_pos)
            road_km = straight_km * road_factor
            base_minutes = road_km / rider_speed_kmph * 60.0
            row[dst_id] = {
                "straight_km": round(straight_km, 4),
                "road_km": round(road_km, 4),
                "base_minutes": round(base_minutes, 4),
            }
        matrix[src_id] = row
    return matrix


class BengaluruTravelModel:
    """Deterministic Haversine x road-factor travel model with optional OSRM hook."""

    def __init__(
        self,
        *,
        road_factor: float = 1.0,
        traffic_windows: Sequence[TrafficWindow] = (),
        osrm_base_url: str | None = None,
        osrm_timeout_seconds: float = 1.5,
    ) -> None:
        if not math.isfinite(road_factor) or road_factor <= 0:
            raise ValueError("road_factor must be finite and greater than zero")
        self.road_factor = road_factor
        self.traffic_windows = tuple(traffic_windows)
        self.osrm_base_url = osrm_base_url.rstrip("/") if osrm_base_url else None
        self.osrm_timeout_seconds = osrm_timeout_seconds
        self.zone_matrix = build_bengaluru_zone_matrix(road_factor=road_factor)

    def distance_km(self, start: Position, end: Position) -> float:
        if self.osrm_base_url:
            osrm_km = self._query_osrm_distance_km(start, end)
            if osrm_km is not None:
                return osrm_km
        return haversine_km(start, end) * self.road_factor

    def traffic_multiplier_at(self, time_minutes: float) -> float:
        multiplier = 1.0
        for window in self.traffic_windows:
            if window.applies_at(time_minutes):
                multiplier = max(multiplier, window.multiplier)
        return multiplier

    def travel_time_minutes(
        self,
        start: Position,
        end: Position,
        rider_speed_kmph: float,
        *,
        at_time_minutes: float = 0.0,
    ) -> float:
        if not math.isfinite(rider_speed_kmph) or rider_speed_kmph <= 0:
            raise ValueError("rider_speed_kmph must be finite and greater than zero")
        dist_km = self.distance_km(start, end)
        base_minutes = dist_km / rider_speed_kmph * 60.0
        return base_minutes * self.traffic_multiplier_at(at_time_minutes)

    def _query_osrm_distance_km(
        self,
        start: Position,
        end: Position,
    ) -> float | None:
        if not self.osrm_base_url:
            return None
        url = (
            f"{self.osrm_base_url}/route/v1/driving/"
            f"{start[1]},{start[0]};{end[1]},{end[0]}?overview=false"
        )
        try:
            with urllib.request.urlopen(url, timeout=self.osrm_timeout_seconds) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            routes = payload.get("routes")
            if isinstance(routes, list) and routes:
                meters = routes[0].get("distance")
                if isinstance(meters, (int, float)) and math.isfinite(meters):
                    return float(meters) / 1000.0
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
            return None
        return None
