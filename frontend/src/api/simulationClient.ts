export type DispatchPolicyName =
  | 'baseline'
  | 'fairness_aware'
  | 'adaptive'
  | 'joint_store_rider'

export type StoreSelectionPolicyName =
  | 'baseline_random'
  | 'inventory_aware'
  | 'joint_store_rider'

export type RepositioningStrategyName = 'selective_surge' | 'balanced_surge' | 'predictive_h3'

export type PresetScenarioId = 'A' | 'B' | 'C' | 'D'
export type EngineModeName = 'baseline' | 'swiftops_p2' | 'swiftops_p3' | 'swiftops'
export type DisruptionEventTypeName = 'rain' | 'traffic' | 'stockout' | 'rider_shortage'

export type SimulationJobStatus = 'queued' | 'running' | 'completed' | 'failed'

export type RepositioningConfig = {
  enabled: boolean
  strategy: RepositioningStrategyName
}

export type RepositioningActiveRider = {
  rider_id: string
  target_store_id: string | null
}

export type RepositioningEvent = {
  time_minutes: number
  rider_id: string
  event_type: string
  details: string
}

export type RepositioningSnapshotSummary = {
  enabled: boolean
  count: number
  total_distance_km: number
  active_riders: RepositioningActiveRider[]
}

export type RepositioningResult = RepositioningSnapshotSummary & {
  strategy: RepositioningStrategyName | null
  events: RepositioningEvent[]
}

export type RiderDisruptionConfig = {
  enabled: boolean
  affected_fleet_percentage: 20 | 40
  start_time_minutes: number
  duration_minutes: number
}

export type RiderDisruptionScheduleEntry = {
  rider_id: string
  requested_start_minutes: number
  duration_minutes: number
  scheduled_end_minutes: number
  affected_fraction: number
}

export type RiderAvailabilityResult = {
  enabled: boolean
  affected_fleet_percentage: number
  resolved_rider_ids: string[]
  schedule: RiderDisruptionScheduleEntry[]
  transitions: Array<{
    time_minutes: number
    rider_id?: string
    event: string
    available_rider_count: number
    requested_start_minutes?: number
    scheduled_end_minutes?: number
    active_order_id?: string | null
  }>
}

export type SimulationRequest = {
  config: {
    duration_minutes: number
    seed: number
    arrival_rate_per_hour: number
    pickers_per_store: number
    rider_speed_kmph: number
  }
  dispatch_policy: DispatchPolicyName
  store_selection_policy: StoreSelectionPolicyName
  sla_minutes: number
  snapshot_interval_minutes: number
  rider_disruption?: RiderDisruptionConfig | null
  repositioning?: RepositioningConfig | null
  preset_scenario?: PresetScenarioId | null
  engine_mode?: EngineModeName | null
}

export type SimulationMetrics = {
  generated_orders: number
  completed_orders: number
  unfinished_orders: number
  in_progress_orders: number
  out_of_stock_orders: number
  average_delivery_time_minutes: number | null
  p95_delivery_time_minutes: number | null
  sla_achievement_rate: number | null
  average_delivery_distance_km: number | null
  rider_utilization: number | null
  dispatch_decision_latency_ms: number | null
  dispatch_decision_count: number
}

export type SimulationDispatchSummary = {
  assignment_decisions: Array<{
    order_id: string
    rider_id: string
    time_minutes: number
    pickup_distance_km: number
  }>
  completed_orders: number
  delivery_times_minutes: number[]
  total_delivery_time_minutes: number
  average_delivery_time_minutes: number | null
  total_distance_km: number
  rider_utilization: Record<string, number>
  fleet_utilization: number
}

export type SimulationSummary = {
  duration_minutes: number
  seed: number
  generated_orders: number
  order_counts: Record<string, number>
  rider_counts: Record<string, number>
  deliveries_completed: number
  events_recorded: number
  dispatch: SimulationDispatchSummary
  stores: Array<{
    id: string
    name: string
    inventory_remaining: Record<string, number>
    picker_capacity: number
    peak_picker_utilization: number
  }>
}

export type SimulationStatusResponse = {
  job_id: string
  status: SimulationJobStatus
  submitted_at: string
  started_at: string | null
  completed_at: string | null
  summary: SimulationSummary | null
  repositioning?: RepositioningConfig | null
  error: string | null
}

export type SimulationAcceptedResponse = {
  job_id: string
  status: 'queued'
}

export type AssignmentExplanation = {
  order_id: string
  selected_rider_id: string
  policy_name: string
  reason_codes: string[]
  summary: string
  pickup_distance_km: number
  pickup_eta_minutes: number | null
  eligible_candidate_count: number
  unavailable_rider_counts: Record<string, number>
  unavailable_riders: Array<{
    rider_id: string
    reason: string
    active_order_id: string | null
  }>
  preferred_store_id: string | null
  selected_store_id: string | null
  store_reason_codes: string[]
  selected_delivery_distance_km: number | null
  preferred_delivery_distance_km: number | null
  policy_details: Record<string, unknown>
}

export type StoreSelectionExplanation = {
  order_id: string
  preferred_store_id: string | null
  selected_store_id: string | null
  preferred_delivery_distance_km: number | null
  selected_delivery_distance_km: number | null
}

export type StoreSelectionRejection = {
  store_id?: string
  product_id: string
  requested_quantity: number
  available_quantity: number | null
  reason: string
}

export type StoreSelectionCandidate = {
  store_id: string
  feasible: boolean
  estimated_picker_wait_minutes: number | null
  estimated_fulfillment_time_minutes: number | null
  estimated_rider_response_minutes?: number | null
  preferred_rider_id?: string | null
  selection_reason: string
  rejection_reasons: StoreSelectionRejection[]
}

export type StoreSelectionDecision = {
  order_id: string
  time_minutes: number
  policy_name: string
  selected_store_id: string | null
  rejection_reasons: StoreSelectionRejection[]
  candidates: StoreSelectionCandidate[]
}

export type H3ZoneHeatmapCell = {
  hex_id: string
  center: [number, number]
  boundary: Array<[number, number]>
  expected_demand: number
  rider_supply: number
  zone_pressure: number
  nearest_store_id: string
  active_orders: number
}

export type DecisionLogEntry = {
  time_minutes: number
  event_type: DisruptionEventTypeName
  zone_id: string
  zone_label: string
  affected_orders: number
  replanned_orders: number
  skipped_hysteresis_orders: number
  avg_eta_delta_minutes: number
  sla_saved_count: number
  banner: string
  reason: string
}

export type SLARiskOrder = {
  order_id: string
  store_id: string | null
  state: string
  assigned_rider_id: string | null
  elapsed_minutes: number
  sla_minutes: number
  remaining_sla_minutes: number
  projected_eta_minutes: number | null
  risk_level: 'critical' | 'warning' | 'ok'
}

export type StoreLoadStatus = {
  store_id: string
  store_label: string
  name: string
  active_pickers: number
  picker_capacity: number
  queued_orders: number
  utilization_pct: number
  low_stock_skus: number
  total_inventory_units: number
  status: 'normal' | 'busy' | 'overloaded' | 'stock_alert'
}

export type DisruptionInjectionRequest = {
  event_type: DisruptionEventTypeName
  zone_id?: 'DS-01' | 'DS-02' | 'DS-03' | null
  at_time_minutes?: number | null
  duration_minutes?: number
  traffic_multiplier?: number
  affected_fraction?: number
  sku_ids?: string[]
}

export type DisruptionInjectionResponse = {
  job_id: string
  status: 'applied' | 'queued_live'
  event_type: DisruptionEventTypeName
  applied_at_minutes: number
  banner: string
  affected_orders: number
  replanned_orders: number
  avg_eta_delta_minutes: number
  decision_log_entry: DecisionLogEntry | null
  snapshot_sequence: number | null
}

export type EngineBenchmarkKPIs = {
  generated_orders: number
  completed_orders: number
  unfinished_orders: number
  in_progress_orders: number
  out_of_stock_orders: number
  average_delivery_time_minutes: number | null
  p95_delivery_time_minutes: number | null
  within_sla_rate: number | null
  sla_achievement_rate: number | null
  mean_absolute_eta_error_minutes: number | null
  checkout_eta_mae_minutes?: number | null
  cost_per_order: number | null
  orders_per_rider_hour: number
  total_delivery_distance_km: number
  average_delivery_distance_km: number | null
  rider_utilization: number
  rider_workload: {
    busy_minutes_min: number
    busy_minutes_max: number
    busy_minutes_mean: number
    busy_minutes_stddev: number
    busy_minutes_cv: number
    breaks_taken: number
    total_break_minutes?: number
  }
  solver_decision_latency_ms: {
    mean_ms: number
    max_ms: number
    p95_ms: number
    decision_count: number
  }
  batching_summary?: {
    total_trips: number
    batched_trips: number
    avg_batch_size: number
    max_batch_size: number
    eta_updates_count: number
  }
  repositioning_moves?: number
  decision_log?: DecisionLogEntry[]
  decision_log_count?: number
}

export type BenchmarkComparisonResponse = {
  scenario: {
    id: PresetScenarioId
    name: string
    description: string
    weather_condition: string
    road_factor: number
    sla_minutes: number
  }
  seed: number
  demand_fingerprint: string
  baseline: EngineBenchmarkKPIs
  swiftops: EngineBenchmarkKPIs
  targets: {
    delivery_or_sla_target_met: boolean
    decision_latency_under_2s: boolean
    eta_mae_under_2_min: boolean
    cost_per_order_le_baseline: boolean
    avg_delivery_reduction_pct: number
    within_sla_gain_pp: number
    max_solver_latency_ms: number
    mean_absolute_eta_error_minutes: number
    cost_per_order_change_pct: number
  }
  why_it_improved: Record<string, string>
}

export type SimulationResult = SimulationSummary & {
  rider_availability?: RiderAvailabilityResult
  repositioning?: RepositioningResult
  assignment_explanations?: AssignmentExplanation[]
  store_selection_explanations?: StoreSelectionExplanation[]
  decision_log?: DecisionLogEntry[]
  h3_zones?: H3ZoneHeatmapCell[]
  kpis?: EngineBenchmarkKPIs
  riders: Array<{
    id: string
    home_store_id: string
    status: 'available' | 'to_pickup' | 'delivering'
    active_order_id: string | null
    deliveries_completed: number
    cumulative_busy_minutes: number
    distance_travelled_km: number
    position: [number, number]
  }>
  orders: Array<{
    id: string
    store_id: string | null
    customer_position: [number, number]
    lines: Array<{ product_id: string; quantity: number }>
    created_at: number
    status:
      | 'created'
      | 'queued'
      | 'picking'
      | 'ready'
      | 'assigned'
      | 'in_transit'
      | 'delivered'
      | 'out_of_stock'
    assigned_rider_id: string | null
    delivered_at: number | null
  }>
  events: Array<{
    time_minutes: number
    entity_type: string
    entity_id: string
    event_type: string
    details: string
  }>
  store_selection_decisions: StoreSelectionDecision[]
}

export type SimulationResultsResponse = {
  job_id: string
  status: 'completed'
  result: SimulationResult
  metrics: SimulationMetrics
}

export type ComparisonRequest = {
  config: SimulationRequest['config']
  policies: DispatchPolicyName[]
  sla_minutes: number
}

export type ComparisonAcceptedResponse = {
  job_id: string
  status: 'queued'
}

export type ComparisonStatusResponse = {
  job_id: string
  status: SimulationJobStatus
  submitted_at: string
  started_at: string | null
  completed_at: string | null
  policies: DispatchPolicyName[]
  error: string | null
}

export type ComparisonPolicyMetrics = {
  generated_orders: number
  completed_orders: number
  unfinished_orders: number
  in_progress_orders: number
  out_of_stock_orders: number
  average_delivery_time_minutes: number | null
  p95_delivery_time_minutes: number | null
  sla_achievement_rate: number | null
  total_delivery_distance_km: number
  average_delivery_distance_km: number | null
  rider_utilization: number | null
  rider_busy_time_stddev_minutes: number | null
  rider_busy_time_coefficient_of_variation: number | null
  dispatch_decision_latency_ms: number | null
  dispatch_decision_count: number
}

export type ComparisonMetricDifference = {
  absolute_diff: number | null
  percentage_diff: number | null
}

export type ComparisonPayload = {
  config: SimulationRequest['config'] & { sla_minutes: number }
  policies: DispatchPolicyName[]
  demand_fingerprint: string
  baseline_policy: 'baseline' | null
  results: Record<
    string,
    {
      demand_fingerprint: string
      metrics: ComparisonPolicyMetrics
    }
  >
  differences_vs_baseline: Record<
    string,
    Record<string, ComparisonMetricDifference>
  > | null
}

export type ComparisonResultsResponse = {
  job_id: string
  status: 'completed'
  comparison: ComparisonPayload
}

export type SimulationSnapshot = {
  sequence: number
  simulation_time_minutes: number
  riders: Array<{
    id: string
    position: [number, number]
    state: 'available' | 'to_pickup' | 'delivering' | 'repositioning'
    available: boolean
    outage_active?: boolean
    return_pending?: boolean
    scheduled_return_time_minutes?: number | null
    repositioning_target_store_id?: string | null
    active_order_id: string | null
    travel_leg: {
      start_position: [number, number]
      end_position: [number, number]
      progress: number
    } | null
  }>
  orders: Array<{
    id: string
    state:
      | 'created'
      | 'queued'
      | 'picking'
      | 'ready'
      | 'assigned'
      | 'in_transit'
      | 'delivered'
      | 'out_of_stock'
    store_id: string | null
    customer_position: [number, number]
    created_at_minutes: number
    assigned_rider_id: string | null
  }>
  order_counts: Record<string, number>
  stores: Array<{
    id: string
    name: string
    position: [number, number]
    inventory: Record<string, number>
    picker_workload: {
      capacity: number
      active_work: Array<{
        order_id: string
        work_minutes: number
        started_at_minutes: number | null
      }>
      queued_work: Array<{
        order_id: string
        work_minutes: number
        started_at_minutes: number | null
      }>
    }
  }>
  assignments: Array<{
    order_id: string
    rider_id: string
    time_minutes: number
    pickup_distance_km: number
  }>
  assignment_explanations?: AssignmentExplanation[]
  assignment_cursor: number
  events: Array<{
    index: number
    time_minutes: number
    entity_type: string
    entity_id: string
    event_type: string
    details: string
  }>
  event_cursor: number
  repositioning?: RepositioningSnapshotSummary
  h3_zones?: H3ZoneHeatmapCell[]
  decision_log?: DecisionLogEntry[]
  sla_risk_orders?: SLARiskOrder[]
  store_loads?: StoreLoadStatus[]
}

export type SimulationSnapshotsResponse = {
  job_id: string
  status: SimulationJobStatus
  snapshots: SimulationSnapshot[]
  next_sequence: number
  oldest_available_sequence: number
  evicted_through_sequence: number
  retention_gap: boolean
}

export class SimulationApiError extends Error {
  readonly statusCode: number

  constructor(
    message: string,
    statusCode: number,
  ) {
    super(message)
    this.name = 'SimulationApiError'
    this.statusCode = statusCode
  }
}

const rawApiBase = (
  import.meta.env.VITE_API_BASE_URL?.trim() || ''
).replace(/\/+$/, '')
const apiBaseOrigin = rawApiBase.endsWith('/api')
  ? rawApiBase.slice(0, -4)
  : rawApiBase

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  if (init.body) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(`${apiBaseOrigin}${path}`, {
    ...init,
    headers,
  })
  if (!response.ok) {
    let detail: unknown
    try {
      const body: unknown = await response.json()
      if (
        typeof body === 'object'
        && body !== null
        && 'detail' in body
      ) {
        detail = body.detail
      }
    } catch {
      detail = undefined
    }
    throw new SimulationApiError(
      getErrorMessage(detail) ?? `Request failed (${response.status})`,
      response.status,
    )
  }
  return response.json() as Promise<T>
}

function getErrorMessage(detail: unknown): string | undefined {
  if (typeof detail === 'string') {
    return detail
  }
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (
          typeof item === 'object'
          && item !== null
          && 'msg' in item
          && typeof item.msg === 'string'
        ) {
          return item.msg
        }
        return undefined
      })
      .filter((message): message is string => message !== undefined)
      .join('; ')
  }
  if (
    typeof detail === 'object'
    && detail !== null
    && 'error' in detail
    && typeof detail.error === 'string'
  ) {
    return detail.error
  }
  if (
    typeof detail === 'object'
    && detail !== null
    && 'message' in detail
    && typeof detail.message === 'string'
  ) {
    return detail.message
  }
  return undefined
}

export const simulationApi = {
  start(request: SimulationRequest, signal?: AbortSignal) {
    return requestJson<SimulationAcceptedResponse>('/api/simulations', {
      method: 'POST',
      body: JSON.stringify(request),
      signal,
    })
  },

  getStatus(jobId: string, signal?: AbortSignal) {
    return requestJson<SimulationStatusResponse>(
      `/api/simulations/${encodeURIComponent(jobId)}`,
      { signal },
    )
  },

  getResults(jobId: string, signal?: AbortSignal) {
    return requestJson<SimulationResultsResponse>(
      `/api/simulations/${encodeURIComponent(jobId)}/results`,
      { signal },
    )
  },

  getSnapshots(
    jobId: string,
    afterSequence: number,
    signal?: AbortSignal,
  ) {
    const query = new URLSearchParams({
      after_sequence: String(afterSequence),
    })
    return requestJson<SimulationSnapshotsResponse>(
      `/api/simulations/${encodeURIComponent(jobId)}/snapshots?${query}`,
      { signal },
    )
  },

  injectDisruption(
    jobId: string,
    request: DisruptionInjectionRequest,
    signal?: AbortSignal,
  ) {
    return requestJson<DisruptionInjectionResponse>(
      `/api/simulations/${encodeURIComponent(jobId)}/inject`,
      {
        method: 'POST',
        body: JSON.stringify(request),
        signal,
      },
    )
  },
}

export const benchmarkApi = {
  comparePreset(
    scenario: PresetScenarioId,
    seed: number,
    signal?: AbortSignal,
  ) {
    const query = new URLSearchParams({
      scenario,
      seed: String(seed),
    })
    return requestJson<BenchmarkComparisonResponse>(
      `/api/benchmarks/compare?${query}`,
      { signal },
    )
  },
}

export const comparisonApi = {
  start(request: ComparisonRequest, signal?: AbortSignal) {
    return requestJson<ComparisonAcceptedResponse>('/api/comparisons', {
      method: 'POST',
      body: JSON.stringify(request),
      signal,
    })
  },

  getStatus(jobId: string, signal?: AbortSignal) {
    return requestJson<ComparisonStatusResponse>(
      `/api/comparisons/${encodeURIComponent(jobId)}`,
      { signal },
    )
  },

  getResults(jobId: string, signal?: AbortSignal) {
    return requestJson<ComparisonResultsResponse>(
      `/api/comparisons/${encodeURIComponent(jobId)}/results`,
      { signal },
    )
  },
}
