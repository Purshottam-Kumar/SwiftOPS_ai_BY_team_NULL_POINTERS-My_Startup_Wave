import { useEffect, useMemo, useRef, useState } from 'react'
import {
  CheckCircle2,
  Cpu,
  Route,
  ShieldAlert,
  Sparkles,
  Store,
  UsersRound,
  Zap,
} from 'lucide-react'
import type {
  DispatchPolicyName,
  EngineModeName,
  RepositioningStrategyName,
  SimulationRequest,
  SimulationResultsResponse,
  SimulationSnapshot,
  StoreSelectionPolicyName,
} from '@/api/simulationClient'

type SmartPolicyRecommendation = {
  signature: string
  conditionBadge: string
  conditionTone: 'critical' | 'warning' | 'surge' | 'balanced'
  reason: string
  dispatchPolicy: DispatchPolicyName
  dispatchLabel: string
  storeSelectionPolicy: StoreSelectionPolicyName
  storeLabel: string
  repositioningEnabled: boolean
  repositioningStrategy: RepositioningStrategyName
  repositioningLabel: string
  engineMode: EngineModeName
}

type SmartPolicyChooserProps = {
  configuration: SimulationRequest
  snapshot: SimulationSnapshot | null
  results: SimulationResultsResponse | null
  isSimulationActive: boolean
  onSyncConfiguration: (nextConfiguration: SimulationRequest) => void
  onApplyAndRun: (nextConfiguration: SimulationRequest) => void
}

function evaluateSmartPolicy(
  configuration: SimulationRequest,
  snapshot: SimulationSnapshot | null,
  results: SimulationResultsResponse | null,
): SmartPolicyRecommendation {
  const preset = configuration.preset_scenario ?? null
  const arrivalRate = Number(configuration.config.arrival_rate_per_hour || 0)
  const storeLoads = snapshot?.store_loads ?? []
  const slaRiskOrders = snapshot?.sla_risk_orders ?? []
  const decisionLog = snapshot?.decision_log ?? results?.result.decision_log ?? []
  const metrics = results?.metrics
  const kpis = results?.result.kpis

  const stockAlertDetected =
    preset === 'C'
    || (metrics?.out_of_stock_orders ?? 0) > 0
    || storeLoads.some((s) => s.status === 'stock_alert' || s.low_stock_skus >= 2)
    || decisionLog.some((d) => d.event_type === 'stockout')

  const outageRiders = snapshot?.riders.filter((r) => r.outage_active).length ?? 0
  const busyCv = kpis?.rider_workload.busy_minutes_cv ?? 0
  const riderShortageDetected =
    preset === 'D'
    || Boolean(configuration.rider_disruption?.enabled)
    || outageRiders > 0
    || busyCv >= 0.24
    || decisionLog.some((d) => d.event_type === 'rider_shortage')

  const weatherTrafficDetected =
    preset === 'B'
    || decisionLog.some((d) => d.event_type === 'rain' || d.event_type === 'traffic')

  const criticalSlaCount = slaRiskOrders.filter((o) => o.risk_level === 'critical').length
  const surgeDetected =
    preset === 'A'
    || arrivalRate >= 60
    || criticalSlaCount >= 3

  if (stockAlertDetected) {
    return {
      signature: 'stockout_joint',
      conditionBadge: 'Stockout / Low Inventory Detected',
      conditionTone: 'critical',
      reason:
        'Co-optimizes dark-store stock availability and rider proximity to eliminate out-of-stock failures.',
      dispatchPolicy: 'joint_store_rider',
      dispatchLabel: 'Joint store-rider',
      // Coupled joint_store_rider required alongside joint_store_rider dispatch for API parity
      storeSelectionPolicy: 'joint_store_rider',
      storeLabel: 'Inventory-aware (Joint)',
      repositioningEnabled: true,
      repositioningStrategy: 'predictive_h3',
      repositioningLabel: 'Proactive ON',
      engineMode: 'swiftops',
    }
  }

  if (riderShortageDetected) {
    return {
      signature: 'shortage_fairness',
      conditionBadge: 'Rider Shortage / Fleet Imbalance',
      conditionTone: 'warning',
      reason:
        'Balances fleet workload CV and enforces rider-safe break limits during capacity drops.',
      dispatchPolicy: 'fairness_aware',
      dispatchLabel: 'Fairness-aware',
      storeSelectionPolicy: 'inventory_aware',
      storeLabel: 'Inventory-aware',
      repositioningEnabled: true,
      repositioningStrategy: 'predictive_h3',
      repositioningLabel: 'Proactive ON',
      engineMode: 'swiftops',
    }
  }

  if (weatherTrafficDetected) {
    return {
      signature: 'rain_traffic_adaptive',
      conditionBadge: 'Rain / Traffic Disruption',
      conditionTone: 'warning',
      reason:
        'Protects SLA attainment under urban speed drops with live ETA recompute and selective re-routing.',
      dispatchPolicy: 'adaptive',
      dispatchLabel: 'Adaptive (SwiftOps AI)',
      storeSelectionPolicy: 'inventory_aware',
      storeLabel: 'Inventory-aware',
      repositioningEnabled: true,
      repositioningStrategy: 'predictive_h3',
      repositioningLabel: 'Proactive ON',
      engineMode: 'swiftops',
    }
  }

  if (surgeDetected) {
    return {
      signature: 'surge_adaptive',
      conditionBadge: 'High Demand Surge / Evening Rush',
      conditionTone: 'surge',
      reason:
        'Combines rolling-horizon VRPTW batching with H3 predictive positioning to flatten peak surges.',
      dispatchPolicy: 'adaptive',
      dispatchLabel: 'Adaptive (SwiftOps AI)',
      storeSelectionPolicy: 'inventory_aware',
      storeLabel: 'Inventory-aware',
      repositioningEnabled: true,
      repositioningStrategy: 'predictive_h3',
      repositioningLabel: 'Proactive ON',
      engineMode: 'swiftops',
    }
  }

  return {
    signature: 'balanced_adaptive',
    conditionBadge: 'Normal / Balanced Load',
    conditionTone: 'balanced',
    reason:
      'Minimizes cost per order and delivery time under steady Bengaluru demand.',
    dispatchPolicy: 'adaptive',
    dispatchLabel: 'Adaptive',
    storeSelectionPolicy: 'inventory_aware',
    storeLabel: 'Inventory-aware',
    repositioningEnabled: true,
    repositioningStrategy: 'predictive_h3',
    repositioningLabel: 'Proactive ON',
    engineMode: 'swiftops',
  }
}

function buildRecommendedConfig(
  base: SimulationRequest,
  rec: SmartPolicyRecommendation,
): SimulationRequest {
  return {
    ...base,
    dispatch_policy: rec.dispatchPolicy,
    store_selection_policy: rec.storeSelectionPolicy,
    engine_mode: rec.engineMode,
    repositioning: {
      enabled: rec.repositioningEnabled,
      strategy: rec.repositioningStrategy,
    },
  }
}

function SmartPolicyChooser({
  configuration,
  snapshot,
  results,
  isSimulationActive,
  onSyncConfiguration,
  onApplyAndRun,
}: SmartPolicyChooserProps) {
  const [autoChoose, setAutoChoose] = useState(true)
  const lastAutoSyncedSigRef = useRef<string | null>(null)

  const recommendation = useMemo(
    () => evaluateSmartPolicy(configuration, snapshot, results),
    [configuration, snapshot, results],
  )

  const isSynced =
    configuration.dispatch_policy === recommendation.dispatchPolicy
    && configuration.store_selection_policy === recommendation.storeSelectionPolicy
    && (configuration.repositioning?.enabled ?? false) === recommendation.repositioningEnabled
    && (configuration.engine_mode ?? 'swiftops') === recommendation.engineMode

  useEffect(() => {
    if (!autoChoose || isSimulationActive) {
      return
    }
    if (isSynced) {
      lastAutoSyncedSigRef.current = recommendation.signature
      return
    }
    if (lastAutoSyncedSigRef.current === recommendation.signature) {
      return
    }
    lastAutoSyncedSigRef.current = recommendation.signature
    onSyncConfiguration(buildRecommendedConfig(configuration, recommendation))
  }, [
    autoChoose,
    configuration,
    isSimulationActive,
    isSynced,
    onSyncConfiguration,
    recommendation,
  ])

  const conditionPillStyle =
    recommendation.conditionTone === 'critical'
      ? 'border-red-500/45 bg-red-500/15 text-red-300'
      : recommendation.conditionTone === 'warning'
        ? 'border-amber-500/45 bg-amber-500/15 text-amber-300'
        : recommendation.conditionTone === 'surge'
          ? 'border-red-500/40 bg-red-500/12 text-red-300'
          : 'border-emerald-500/35 bg-emerald-500/12 text-emerald-300'

  const handleApplyAndRun = () => {
    const nextConfig = buildRecommendedConfig(configuration, recommendation)
    lastAutoSyncedSigRef.current = recommendation.signature
    onApplyAndRun(nextConfig)
  }

  return (
    <section
      aria-label="Smart Policy Chooser"
      className="rounded-2xl border border-red-500/25 bg-[#0f0f13]/95 p-7 shadow-[0_20px_54px_-18px_rgba(0,0,0,0.9)] sm:p-8"
    >
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/10 pb-5">
        <div className="space-y-1.5">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-red-500/30 bg-red-500/10 px-3 py-0.5 font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-red-400">
            <Cpu size={11} />
            AUTONOMOUS POLICY ENGINE
          </span>
          <h3 className="font-display text-xl font-bold tracking-tight text-zinc-50 sm:text-2xl">
            Smart Policy Chooser
          </h3>
        </div>

        {/* Auto-Choose Mode Toggle */}
        <label className="inline-flex cursor-pointer items-center gap-3 rounded-full border border-white/10 bg-[#16161d] px-4 py-2 select-none">
          <span className="text-xs font-semibold text-zinc-200">Auto-Choose Mode</span>
          <button
            type="button"
            role="switch"
            aria-checked={autoChoose}
            aria-label="Toggle Auto-Choose Mode"
            onClick={() => setAutoChoose((prev) => !prev)}
            className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors ${
              autoChoose ? 'bg-red-600 shadow-[0_0_12px_rgba(220,38,38,0.65)]' : 'bg-zinc-700'
            }`}
          >
            <span
              className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white transition-transform ${
                autoChoose ? 'translate-x-4.5' : 'translate-x-1'
              }`}
            />
          </button>
        </label>
      </div>

      {/* Main Content Layout: Left Analysis + Right Confidence & Action */}
      <div className="mt-6 flex flex-col justify-between gap-6 lg:flex-row lg:items-center">
        <div className="space-y-4 lg:max-w-2xl">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-xs font-medium text-zinc-400">Detected Condition:</span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 font-mono text-[11px] font-semibold ${conditionPillStyle}`}
            >
              <ShieldAlert size={12} />
              {recommendation.conditionBadge}
            </span>
          </div>

          <p className="text-sm leading-relaxed text-zinc-200">
            {recommendation.reason}
          </p>

          {/* 3 Clean Horizontal Selected Stack Chips */}
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <span className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-[#16161d] px-3.5 py-2 text-xs text-zinc-200">
              <Route size={13} className="text-red-400" />
              <span className="text-zinc-400">Dispatch:</span>
              <strong className="font-semibold text-white">{recommendation.dispatchLabel}</strong>
            </span>

            <span className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-[#16161d] px-3.5 py-2 text-xs text-zinc-200">
              <Store size={13} className="text-red-400" />
              <span className="text-zinc-400">Store:</span>
              <strong className="font-semibold text-white">{recommendation.storeLabel}</strong>
            </span>

            <span className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-[#16161d] px-3.5 py-2 text-xs text-zinc-200">
              <UsersRound size={13} className="text-emerald-400" />
              <span className="text-zinc-400">Repositioning:</span>
              <strong className="font-semibold text-emerald-300">{recommendation.repositioningLabel}</strong>
            </span>
          </div>
        </div>

        {/* Right Side: Confidence Pill + Primary Action Button */}
        <div className="flex shrink-0 flex-col items-start gap-3 lg:items-end">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1 font-mono text-[11px] font-semibold ${
              isSynced
                ? 'border-emerald-500/35 bg-emerald-500/12 text-emerald-300'
                : 'border-red-500/45 bg-red-500/15 text-red-300'
            }`}
          >
            {isSynced ? <CheckCircle2 size={13} /> : <Sparkles size={13} />}
            {isSynced ? 'Synced with Twin' : 'Recommendation Ready'}
          </span>

          <button
            type="button"
            disabled={isSimulationActive}
            onClick={handleApplyAndRun}
            className="primary-button cursor-pointer px-6 py-3 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Zap size={15} />
            Apply &amp; Run Smart Policy
          </button>
        </div>
      </div>
    </section>
  )
}

export default SmartPolicyChooser
