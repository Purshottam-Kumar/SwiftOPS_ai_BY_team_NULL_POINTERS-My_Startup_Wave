import { useMemo } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CloudRain,
  Package,
  ShieldCheck,
  Sparkles,
  Timer,
} from 'lucide-react'
import type {
  AssignmentExplanation,
  SimulationResultsResponse,
  SimulationSnapshot,
  StoreSelectionDecision,
  StoreSelectionExplanation,
} from '../../../api/simulationClient'
import { alerts, dispatches } from '../../../data/demoData'
import type { SimulationViewStatus } from '../../../hooks/useSimulation'

type OperationsPanelProps = {
  preview: boolean
  status: SimulationViewStatus
  snapshot: SimulationSnapshot | null
  snapshotHistory: SimulationSnapshot[]
  results: SimulationResultsResponse | null
}

type OperationalEventItem = {
  key: string
  time_minutes: number
  entity_type: string
  entity_id: string
  event_type: string
  details: string
  severity: 'critical' | 'warning' | 'info'
  title: string
}

type HumanDecisionItem = {
  id: string
  timeLabel: string
  title: string
  explanation: string
  tone: 'crimson' | 'emerald' | 'amber' | 'neutral'
}

function formatEventTitle(entityType: string, entityId: string, eventType: string): string {
  if (entityType === 'inventory' && eventType === 'rejected') {
    return `Low stock detected · ${entityId}`
  }
  if (entityType === 'rider_availability') {
    return `Fleet update · ${entityId}`
  }
  if (entityType === 'disruption') {
    return `Recovery executed · ${entityId}`
  }
  if (entityType === 'store_selection') {
    return `Dark store routing · ${entityId}`
  }
  return `${entityId} · ${eventType.replaceAll('_', ' ')}`
}

function classifyEventSeverity(
  entityType: string,
  eventType: string,
  details: string,
): 'critical' | 'warning' | 'info' {
  if (
    (entityType === 'inventory' && eventType === 'rejected')
    || details.includes('out_of_stock')
    || eventType === 'out_of_stock'
  ) {
    return 'critical'
  }
  if (
    entityType === 'disruption'
    || (entityType === 'rider_availability' && eventType === 'became_unavailable')
  ) {
    return 'warning'
  }
  return 'info'
}

function OperationsPanel({
  preview,
  status,
  snapshot,
  snapshotHistory,
  results,
}: OperationsPanelProps) {
  const recentAssignments = useMemo(() => {
    const source = results?.result.dispatch.assignment_decisions
      ?? snapshotHistory.flatMap((frame) => frame.assignments)
    const deduped = new Map<string, (typeof source)[number]>()
    for (const item of source) {
      const key = `${item.order_id}:${item.rider_id}:${item.time_minutes}`
      if (!deduped.has(key)) {
        deduped.set(key, item)
      }
    }
    return [...deduped.values()].sort((left, right) => right.time_minutes - left.time_minutes)
  }, [results, snapshotHistory])

  const operationalEvents = useMemo<OperationalEventItem[]>(() => {
    const byIndex = new Map<number, OperationalEventItem>()
    for (const frame of snapshotHistory) {
      for (const ev of frame.events) {
        if (!byIndex.has(ev.index)) {
          byIndex.set(ev.index, {
            key: `ev-${ev.index}`,
            time_minutes: ev.time_minutes,
            entity_type: ev.entity_type,
            entity_id: ev.entity_id,
            event_type: ev.event_type,
            details: ev.details,
            severity: classifyEventSeverity(ev.entity_type, ev.event_type, ev.details),
            title: formatEventTitle(ev.entity_type, ev.entity_id, ev.event_type),
          })
        }
      }
    }

    let items: OperationalEventItem[] = [...byIndex.values()]
    if (items.length === 0 && results?.result.events) {
      items = results.result.events.map((ev, idx) => ({
        key: `res-${idx}-${ev.entity_id}-${ev.event_type}-${ev.time_minutes}`,
        time_minutes: ev.time_minutes,
        entity_type: ev.entity_type,
        entity_id: ev.entity_id,
        event_type: ev.event_type,
        details: ev.details,
        severity: classifyEventSeverity(ev.entity_type, ev.event_type, ev.details),
        title: formatEventTitle(ev.entity_type, ev.entity_id, ev.event_type),
      }))
    }

    return items.sort((left, right) => right.time_minutes - left.time_minutes)
  }, [snapshotHistory, results])

  const riderTransitions = useMemo(() => {
    const resultTransitions = results?.result.rider_availability?.transitions
    if (resultTransitions && resultTransitions.length > 0) {
      return resultTransitions
        .filter((item) => item.event !== 'simulation_start')
        .map((item, idx) => ({
          key: `tr-${idx}-${item.rider_id ?? 'fleet'}-${item.event}-${item.time_minutes}`,
          time_minutes: item.time_minutes,
          rider_id: item.rider_id ?? 'Fleet',
          event: item.event.replaceAll('_', ' '),
          available_rider_count: item.available_rider_count,
        }))
        .sort((left, right) => right.time_minutes - left.time_minutes)
    }

    const fromSnapshots: Array<{
      key: string
      time_minutes: number
      rider_id: string
      event: string
      available_rider_count?: number
    }> = []
    const seen = new Set<string>()
    for (const frame of snapshotHistory) {
      for (const ev of frame.events) {
        if (ev.entity_type === 'rider_availability') {
          const key = `ev-${ev.index}`
          if (!seen.has(key)) {
            seen.add(key)
            fromSnapshots.push({
              key,
              time_minutes: ev.time_minutes,
              rider_id: ev.entity_id,
              event: ev.event_type.replaceAll('_', ' '),
            })
          }
        }
      }
    }
    return fromSnapshots.sort((left, right) => right.time_minutes - left.time_minutes)
  }, [results, snapshotHistory])

  const assignmentExplanationsByOrder = useMemo(() => {
    const byOrder = new Map<string, AssignmentExplanation>()
    for (const frame of snapshotHistory) {
      for (const item of frame.assignment_explanations ?? []) {
        byOrder.set(item.order_id, item)
      }
    }
    for (const item of results?.result.assignment_explanations ?? []) {
      byOrder.set(item.order_id, item)
    }
    return byOrder
  }, [snapshotHistory, results])

  const storeDetailsByOrder = useMemo(() => {
    const byOrder = new Map<
      string,
      {
        decision?: StoreSelectionDecision
        meta?: StoreSelectionExplanation
      }
    >()
    for (const decision of results?.result.store_selection_decisions ?? []) {
      byOrder.set(decision.order_id, { decision })
    }
    for (const meta of results?.result.store_selection_explanations ?? []) {
      const existing = byOrder.get(meta.order_id) ?? {}
      byOrder.set(meta.order_id, { ...existing, meta })
    }
    return byOrder
  }, [results])

  const notableStoreDecisions = useMemo(() => {
    const items: Array<{
      order_id: string
      decision?: StoreSelectionDecision
      meta?: StoreSelectionExplanation
    }> = []
    for (const [order_id, entry] of storeDetailsByOrder.entries()) {
      const rerouted =
        entry.meta?.preferred_store_id != null
        && entry.meta.selected_store_id !== entry.meta.preferred_store_id
      const hasRejections = (entry.decision?.rejection_reasons.length ?? 0) > 0
      if (rerouted || hasRejections) {
        items.push({ order_id, ...entry })
      }
    }
    return items.reverse()
  }, [storeDetailsByOrder])

  const decisionLogEntries = snapshot?.decision_log ?? results?.result.decision_log ?? []

  if (!preview) {
    const outOfStockCount = results?.metrics.out_of_stock_orders
      ?? operationalEvents.filter((ev) => ev.severity === 'critical').length
    const repositioningCount =
      snapshot?.repositioning?.count ?? results?.result.repositioning?.count ?? 0
    const breaksTaken = results?.result.kpis?.rider_workload.breaks_taken ?? 0
    const activeRidersAvail = snapshot?.riders.filter((r) => r.available).length
      ?? results?.result.riders.length
      ?? 30

    const timelineItems: HumanDecisionItem[] = []
    for (const entry of [...decisionLogEntries].reverse()) {
      timelineItems.push({
        id: `dlog-${entry.time_minutes}-${entry.event_type}`,
        timeLabel: `t = ${entry.time_minutes.toFixed(1)} min`,
        title: `Disruption Auto-Solved (${entry.zone_label})`,
        explanation: entry.banner,
        tone: 'crimson',
      })
    }
    for (const reroute of notableStoreDecisions.slice(0, 3)) {
      const fromStore = reroute.meta?.preferred_store_id ?? 'nearest store'
      const toStore = reroute.meta?.selected_store_id ?? reroute.decision?.selected_store_id ?? 'alternate store'
      timelineItems.push({
        id: `reroute-${reroute.order_id}`,
        timeLabel: 'Checkout routing',
        title: `Smart Store Failover · ${reroute.order_id}`,
        explanation: `Automatically redirected from ${fromStore} to stocked ${toStore} so the customer experiences zero stockouts.`,
        tone: 'emerald',
      })
    }
    for (const tr of riderTransitions.slice(0, 2)) {
      timelineItems.push({
        id: tr.key,
        timeLabel: `t = ${tr.time_minutes.toFixed(1)} min`,
        title: `Fleet Availability Adjustment · ${tr.rider_id}`,
        explanation: `Status shifted (${tr.event}); SwiftOps rebalanced remaining active dispatches cleanly.`,
        tone: 'amber',
      })
    }
    for (const assign of recentAssignments.slice(0, 5)) {
      if (timelineItems.length >= 5) break
      const exp = assignmentExplanationsByOrder.get(assign.order_id)
      timelineItems.push({
        id: `assign-${assign.order_id}-${assign.time_minutes}`,
        timeLabel: `t = ${assign.time_minutes.toFixed(1)} min`,
        title: `Order ${assign.order_id} Dispatched cleanly`,
        explanation: exp
          ? `Paired nearest eligible courier just-in-time with ${assign.pickup_distance_km.toFixed(2)} km store pickup.`
          : `Assigned courier within SLA window (${assign.pickup_distance_km.toFixed(2)} km pickup).`,
        tone: 'neutral',
      })
    }
    const topFiveDecisions = timelineItems.slice(0, 5)

    return (
      <div className="space-y-8" aria-label="Operational intelligence summary">
        {/* 3 Clean Summary Highlight Cards */}
        <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
          <article className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-6">
            <div className="flex items-center justify-between">
              <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
                SMART REROUTES &amp; SAVES
              </span>
              <Package size={16} className="text-emerald-400" />
            </div>
            <div className="font-display mt-3 text-2xl font-bold text-zinc-50">
              {notableStoreDecisions.length > 0
                ? `${notableStoreDecisions.length} Rerouted`
                : `${outOfStockCount} Stockouts`}
            </div>
            <p className="mt-2 text-xs leading-relaxed text-zinc-400">
              {outOfStockCount === 0
                ? 'Inventory-aware dark-store selection prevented customer stockout cancellations across Bengaluru.'
                : `${outOfStockCount} unfulfillable requests occurred when backup stores lacked inventory.`}
            </p>
          </article>

          <article className="rounded-2xl border border-red-500/20 bg-[#0f0f13]/95 p-6">
            <div className="flex items-center justify-between">
              <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
                ACTIVE RECOVERY ACTIONS
              </span>
              <Sparkles size={16} className="text-red-400" />
            </div>
            <div className="font-display mt-3 text-2xl font-bold text-zinc-50">
              {decisionLogEntries.length + riderTransitions.length} Actions
            </div>
            <p className="mt-2 text-xs leading-relaxed text-zinc-400">
              {decisionLogEntries.length > 0
                ? '5-stage disruption pipeline recomputed affected ETAs while gating low-value churn.'
                : 'Fleet remained stable — trigger live shocks in Tab 03 to observe instant AI recovery.'}
            </p>
          </article>

          <article className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-6">
            <div className="flex items-center justify-between">
              <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
                FLEET HEALTH &amp; BREAKS
              </span>
              <ShieldCheck size={16} className="text-emerald-400" />
            </div>
            <div className="font-display mt-3 text-2xl font-bold text-zinc-50">
              {activeRidersAvail} Ready · {breaksTaken} Breaks
            </div>
            <p className="mt-2 text-xs leading-relaxed text-zinc-400">
              {repositioningCount > 0
                ? `${repositioningCount} proactive H3 demand moves executed with Rider-Safe workload limits.`
                : 'Rider-Safe guard enforces rest breaks and balanced urban speeds across every shift.'}
            </p>
          </article>
        </div>

        {/* Top 5 Human-Readable AI Decisions Timeline */}
        <section className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-7">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
            <div>
              <p className="panel-kicker">EXPLAINABLE AI TIMELINE</p>
              <h2 className="font-display text-lg font-bold text-zinc-50">
                Key Operational Decisions
              </h2>
            </div>
            <span className="rounded-full border border-white/10 bg-[#16161d] px-3 py-1 font-mono text-[11px] text-zinc-300">
              Top {topFiveDecisions.length} insights
            </span>
          </div>

          {topFiveDecisions.length > 0 ? (
            <ol className="mt-5 space-y-3.5">
              {topFiveDecisions.map((item) => {
                const style =
                  item.tone === 'crimson'
                    ? 'border-red-500/40 bg-red-500/10'
                    : item.tone === 'emerald'
                      ? 'border-emerald-500/35 bg-emerald-500/10'
                      : item.tone === 'amber'
                        ? 'border-amber-500/35 bg-amber-500/10'
                        : 'border-white/10 bg-[#16161d]/75'
                return (
                  <li key={item.id} className={`rounded-xl border p-4 ${style}`}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-zinc-100">{item.title}</span>
                      <span className="font-mono text-[11px] text-zinc-400">{item.timeLabel}</span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-zinc-300">{item.explanation}</p>
                  </li>
                )
              })}
            </ol>
          ) : (
            <p className="mt-5 text-xs text-zinc-500">
              {status === 'completed'
                ? 'No operational anomalies occurred during this simulation.'
                : 'Start or monitor a simulation to view key plain-English AI decisions.'}
            </p>
          )}
        </section>

        {/* Collapsed Raw Technical Dispatch & Event Drawer */}
        <details className="rounded-2xl border border-white/10 bg-[#0f0f13]/85 p-6">
          <summary className="cursor-pointer select-none text-xs font-semibold uppercase tracking-wider text-zinc-300 hover:text-white">
            Show Full Technical Dispatch Log ({recentAssignments.length} assignments · {operationalEvents.length} events)
          </summary>

          <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-2">
            <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
              <h3 className="font-mono text-[11px] font-bold uppercase tracking-wider text-zinc-400">
                Raw Dispatch Assignments
              </h3>
              {recentAssignments.slice(0, 40).map((assignment) => (
                <div
                  key={`${assignment.order_id}:${assignment.rider_id}:${assignment.time_minutes}`}
                  className="flex items-center justify-between rounded-lg border border-white/10 bg-[#16161d] px-3 py-2 text-xs"
                >
                  <span className="font-mono text-zinc-200">
                    {assignment.order_id} · {assignment.rider_id}
                  </span>
                  <span className="font-mono text-[11px] text-zinc-400">
                    {assignment.pickup_distance_km.toFixed(2)} km · t={assignment.time_minutes.toFixed(1)}m
                  </span>
                </div>
              ))}
            </div>

            <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
              <h3 className="font-mono text-[11px] font-bold uppercase tracking-wider text-zinc-400">
                Raw Twin Events
              </h3>
              {operationalEvents.slice(0, 40).map((ev) => (
                <div
                  key={ev.key}
                  className="flex items-center justify-between gap-2 rounded-lg border border-white/10 bg-[#16161d] px-3 py-2 text-xs"
                >
                  <span className="truncate text-zinc-200">{ev.title}</span>
                  <span className="shrink-0 font-mono text-[11px] text-zinc-400">
                    t={ev.time_minutes.toFixed(1)}m
                  </span>
                </div>
              ))}
            </div>
          </div>
        </details>
      </div>
    )
  }

  return (
    <div className="space-y-8" aria-label="Operational intelligence preview">
      {/* 3 Clean Preview Summary Highlight Cards */}
      <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
        <article className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-6">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
              SMART REROUTES &amp; SAVES
            </span>
            <Package size={16} className="text-emerald-400" />
          </div>
          <div className="font-display mt-3 text-2xl font-bold text-zinc-50">Zero Stockouts</div>
          <p className="mt-2 text-xs leading-relaxed text-zinc-400">
            Inventory-aware dark-store routing automatically shifts orders away from depleted shelves before pick starts.
          </p>
        </article>

        <article className="rounded-2xl border border-red-500/20 bg-[#0f0f13]/95 p-6">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
              ACTIVE RECOVERY ACTIONS
            </span>
            <Sparkles size={16} className="text-red-400" />
          </div>
          <div className="font-display mt-3 text-2xl font-bold text-zinc-50">5-Stage Recovery</div>
          <p className="mt-2 text-xs leading-relaxed text-zinc-400">
            Recomputes impacted ETAs and triggers re-routing only when net savings beat hysteresis thresholds.
          </p>
        </article>

        <article className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-6">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
              FLEET HEALTH &amp; BREAKS
            </span>
            <CloudRain size={16} className="text-amber-400" />
          </div>
          <div className="font-display mt-3 text-2xl font-bold text-zinc-50">Rider-Safe Active</div>
          <p className="mt-2 text-xs leading-relaxed text-zinc-400">
            Weather-adjusted speed caps (20 km/h rain) and mandatory breaks keep courier workloads balanced.
          </p>
        </article>
      </div>

      {/* Preview Top Decisions */}
      <section className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-7">
        <div className="panel-heading border-b border-white/10 pb-4">
          <div>
            <p className="panel-kicker">PREVIEW FEED</p>
            <h2 className="font-display text-lg font-bold text-zinc-50">Recent Operational Alerts</h2>
          </div>
          <span className="dispatch-live"><i /> Preview</span>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2">
          {alerts.map((alert) => (
            <article className={`alert-item alert-item--${alert.severity}`} key={alert.id}>
              <span className="alert-icon">
                {alert.severity === 'critical'
                  ? <Package size={15} />
                  : alert.severity === 'warning'
                    ? <AlertTriangle size={15} />
                    : <Activity size={15} />}
              </span>
              <div className="alert-copy">
                <div className="alert-title-row"><h3>{alert.title}</h3><span>{alert.time}</span></div>
                <p>{alert.detail}</p>
              </div>
            </article>
          ))}
        </div>

        <details className="mt-6 rounded-xl border border-white/10 bg-[#16161d]/60 p-4">
          <summary className="cursor-pointer select-none text-xs font-semibold uppercase tracking-wider text-zinc-300 hover:text-white">
            Show Full Technical Dispatch Log ({dispatches.length} sample assignments)
          </summary>
          <div className="dispatch-list mt-4">
            {dispatches.map((item) => (
              <article className="dispatch-item" key={item.id}>
                <span className="dispatch-icon"><Package size={15} /></span>
                <div className="dispatch-main">
                  <div className="dispatch-title-row">
                    <strong>{item.id}</strong>
                    <span className="dispatch-state">{item.state}</span>
                  </div>
                  <p>{item.rider} <b>·</b> {item.store}</p>
                  <div className="dispatch-meta">
                    <span><Timer size={12} /> {item.time}</span>
                    <span>{item.orders} orders</span>
                  </div>
                </div>
                <ArrowUpRight size={15} className="dispatch-arrow" />
              </article>
            ))}
          </div>
        </details>
      </section>
    </div>
  )
}

export default OperationsPanel
