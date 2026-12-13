import { useMemo } from 'react'
import { CheckCircle2, Download, GitCompareArrows, Sparkles, Trophy, XCircle } from 'lucide-react'
import type {
  BenchmarkComparisonResponse,
  ComparisonPolicyMetrics,
  ComparisonResultsResponse,
  DispatchPolicyName,
  PresetScenarioId,
  SimulationRequest,
} from '../../../api/simulationClient'
import {
  ALL_COMPARISON_POLICIES,
  type ComparisonViewStatus,
} from '../../../hooks/usePolicyComparison'

type PolicyComparisonSectionProps = {
  configuration: SimulationRequest
  selectedPolicies: DispatchPolicyName[]
  status: ComparisonViewStatus
  results: ComparisonResultsResponse | null
  error: string | null
  validationError: string | null
  isSubmitting: boolean
  presetScenario: PresetScenarioId
  benchmarkReport: BenchmarkComparisonResponse | null
  isBenchmarkLoading: boolean
  benchmarkError: string | null
  onSelectPresetScenario: (scenario: PresetScenarioId) => void
  onRunPresetBenchmark: (scenario?: PresetScenarioId, seed?: number) => void
  onTogglePolicy: (policy: DispatchPolicyName) => void
  onStartComparison: () => void
}

const SCENARIO_OPTIONS: Array<{ id: PresetScenarioId; title: string; subtitle: string }> = [
  { id: 'A', title: 'Scenario A', subtitle: 'Evening-rush surge' },
  { id: 'B', title: 'Scenario B', subtitle: 'Rain + traffic spike' },
  { id: 'C', title: 'Scenario C', subtitle: 'SKU stockout' },
  { id: 'D', title: 'Scenario D', subtitle: 'Zone rider shortage' },
]

function downloadTextFile(filename: string, content: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

type MetricColumn = {
  key: keyof ComparisonPolicyMetrics
  label: string
  direction: 'higher' | 'lower' | 'neutral'
  format: (value: number) => string
  formatDiff: (diff: number) => string
}

const POLICY_LABELS: Record<DispatchPolicyName, string> = {
  baseline: 'Baseline',
  fairness_aware: 'Fairness-aware',
  adaptive: 'Adaptive',
  joint_store_rider: 'Joint store-rider',
}

const METRIC_COLUMNS: MetricColumn[] = [
  {
    key: 'completed_orders',
    label: 'Completed',
    direction: 'higher',
    format: (v) => v.toLocaleString(),
    formatDiff: (d) => `${d > 0 ? '+' : ''}${Math.round(d)}`,
  },
  {
    key: 'unfinished_orders',
    label: 'Unfinished',
    direction: 'lower',
    format: (v) => v.toLocaleString(),
    formatDiff: (d) => `${d > 0 ? '+' : ''}${Math.round(d)}`,
  },
  {
    key: 'average_delivery_time_minutes',
    label: 'Avg delivery',
    direction: 'lower',
    format: (v) => `${v.toFixed(2)}m`,
    formatDiff: (d) => `${d > 0 ? '+' : ''}${d.toFixed(2)}m`,
  },
  {
    key: 'p95_delivery_time_minutes',
    label: 'P95 delivery',
    direction: 'lower',
    format: (v) => `${v.toFixed(2)}m`,
    formatDiff: (d) => `${d > 0 ? '+' : ''}${d.toFixed(2)}m`,
  },
  {
    key: 'sla_achievement_rate',
    label: 'SLA attainment',
    direction: 'higher',
    format: (v) => `${(v * 100).toFixed(1)}%`,
    formatDiff: (d) => `${d > 0 ? '+' : ''}${(d * 100).toFixed(1)}pp`,
  },
  {
    key: 'total_delivery_distance_km',
    label: 'Total distance',
    direction: 'lower',
    format: (v) => `${v.toFixed(1)} km`,
    formatDiff: (d) => `${d > 0 ? '+' : ''}${d.toFixed(1)} km`,
  },
  {
    key: 'rider_utilization',
    label: 'Rider util',
    direction: 'neutral',
    format: (v) => `${(v * 100).toFixed(1)}%`,
    formatDiff: (d) => `${d > 0 ? '+' : ''}${(d * 100).toFixed(1)}pp`,
  },
  {
    key: 'rider_busy_time_coefficient_of_variation',
    label: 'Busy-time CV',
    direction: 'lower',
    format: (v) => v.toFixed(3),
    formatDiff: (d) => `${d > 0 ? '+' : ''}${d.toFixed(3)}`,
  },
]

function PolicyComparisonSection({
  configuration,
  selectedPolicies,
  status,
  results,
  error,
  validationError,
  isSubmitting,
  presetScenario,
  benchmarkReport,
  isBenchmarkLoading,
  benchmarkError,
  onSelectPresetScenario,
  onRunPresetBenchmark,
  onTogglePolicy,
  onStartComparison,
}: PolicyComparisonSectionProps) {
  const isBusy = isSubmitting || status === 'queued' || status === 'running'
  const comparison = results?.comparison ?? null

  const bestValues = useMemo(() => {
    const best = new Map<keyof ComparisonPolicyMetrics, number>()
    if (!comparison) {
      return best
    }
    for (const column of METRIC_COLUMNS) {
      if (column.direction === 'neutral') {
        continue
      }
      const values = comparison.policies
        .map((policy) => comparison.results[policy]?.metrics[column.key])
        .filter((value): value is number => typeof value === 'number' && Number.isFinite(value))
      if (values.length === 0) {
        continue
      }
      best.set(
        column.key,
        column.direction === 'higher' ? Math.max(...values) : Math.min(...values),
      )
    }
    return best
  }, [comparison])

  const buttonLabel = isSubmitting
    ? 'Submitting…'
    : status === 'queued'
      ? 'Queued…'
      : status === 'running'
        ? 'Comparing…'
        : 'Compare Policies'

  const handleExportJson = () => {
    const payload = benchmarkReport ?? results
    if (!payload) {
      return
    }
    const label = benchmarkReport ? `scenario-${benchmarkReport.scenario.id}-seed-${benchmarkReport.seed}` : 'policy-comparison'
    downloadTextFile(`swiftops-${label}.json`, JSON.stringify(payload, null, 2), 'application/json')
  }

  const handleExportCsv = () => {
    if (benchmarkReport) {
      const b = benchmarkReport.baseline
      const s = benchmarkReport.swiftops
      const rows = [
        ['Metric', 'Baseline', 'SwiftOps AI'],
        ['Avg Delivery Time (min)', String(b.average_delivery_time_minutes ?? ''), String(s.average_delivery_time_minutes ?? '')],
        ['Within SLA (%)', String(((b.within_sla_rate ?? 0) * 100).toFixed(2)), String(((s.within_sla_rate ?? 0) * 100).toFixed(2))],
        ['Mean Abs ETA Error (min)', String(b.mean_absolute_eta_error_minutes ?? ''), String(s.mean_absolute_eta_error_minutes ?? '')],
        ['Cost per Order', String(b.cost_per_order ?? ''), String(s.cost_per_order ?? '')],
        ['Orders / Rider-Hr', String(b.orders_per_rider_hour), String(s.orders_per_rider_hour)],
        ['Out of Stock Orders', String(b.out_of_stock_orders), String(s.out_of_stock_orders)],
        ['Max Solver Latency (ms)', String(b.solver_decision_latency_ms.max_ms), String(s.solver_decision_latency_ms.max_ms)],
        ['Mandatory Rider Breaks', String(b.rider_workload.breaks_taken), String(s.rider_workload.breaks_taken)],
      ]
      downloadTextFile(
        `swiftops-scenario-${benchmarkReport.scenario.id}-seed-${benchmarkReport.seed}.csv`,
        rows.map((r) => r.join(',')).join('\n'),
        'text/csv;charset=utf-8;',
      )
      return
    }
    if (comparison) {
      const headers = ['Policy', ...METRIC_COLUMNS.map((c) => c.label)]
      const lines = comparison.policies.map((p) => {
        const m = comparison.results[p]?.metrics
        return [p, ...METRIC_COLUMNS.map((c) => String(m?.[c.key] ?? ''))].join(',')
      })
      downloadTextFile('swiftops-policy-comparison.csv', [headers.join(','), ...lines].join('\n'), 'text/csv;charset=utf-8;')
    }
  }

  const targetBadges = benchmarkReport
    ? [
        {
          label: '>= 15% Faster or >= 20% SLA',
          met: benchmarkReport.targets.delivery_or_sla_target_met,
          detail: `${benchmarkReport.targets.avg_delivery_reduction_pct.toFixed(1)}% faster · +${benchmarkReport.targets.within_sla_gain_pp.toFixed(1)}pp SLA`,
        },
        {
          label: '< 2 s Decision Latency',
          met: benchmarkReport.targets.decision_latency_under_2s,
          detail: `Max ${benchmarkReport.targets.max_solver_latency_ms.toFixed(2)} ms`,
        },
        {
          label: '< 2 min ETA MAE',
          met: benchmarkReport.targets.eta_mae_under_2_min,
          detail: `${benchmarkReport.targets.mean_absolute_eta_error_minutes.toFixed(2)} min MAE`,
        },
        {
          label: '<= Baseline Cost / Order',
          met: benchmarkReport.targets.cost_per_order_le_baseline,
          detail: `${benchmarkReport.targets.cost_per_order_change_pct.toFixed(1)}% vs baseline`,
        },
      ]
    : []

  return (
    <div className="space-y-8">
      {/* SwiftOps AI vs Baseline Benchmark Proof Panel */}
      <section className="rounded-2xl border border-red-500/20 bg-[#0f0f13]/95 p-7 shadow-lg">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/10 pb-5">
          <div>
            <p className="panel-kicker">LOCKSTEP DIGITAL TWIN PROOF</p>
            <h2 className="font-display text-xl font-bold text-zinc-50">
              Baseline vs. SwiftOps AI Benchmark
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              Exact same seeded Bengaluru demand stream (Seed {configuration.config.seed}). Validates speed, SLA, latency, ETA error, and unit cost.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            {(benchmarkReport || comparison) && (
              <>
                <button
                  type="button"
                  onClick={handleExportJson}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-3 py-2 text-xs font-medium text-slate-200 transition hover:bg-white/10"
                >
                  <Download size={13} /> Export JSON
                </button>
                <button
                  type="button"
                  onClick={handleExportCsv}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-3 py-2 text-xs font-medium text-slate-200 transition hover:bg-white/10"
                >
                  <Download size={13} /> Export CSV
                </button>
              </>
            )}
            <button
              type="button"
              disabled={isBenchmarkLoading}
              onClick={() => onRunPresetBenchmark(presetScenario, configuration.config.seed)}
              className="primary-button"
            >
              <Sparkles size={14} /> {isBenchmarkLoading ? 'Running…' : `Run Scenario ${presetScenario} Proof`}
            </button>
          </div>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {SCENARIO_OPTIONS.map((opt) => {
            const active = presetScenario === opt.id
            return (
              <button
                key={opt.id}
                type="button"
                disabled={isBenchmarkLoading}
                onClick={() => onSelectPresetScenario(opt.id)}
                className={`rounded-xl border px-4 py-3 text-left transition ${
                  active
                    ? 'border-red-500/60 bg-red-500/15 text-zinc-100 shadow-[0_0_20px_-6px_rgba(220,38,38,0.45)]'
                    : 'border-white/10 bg-[#16161d]/75 text-zinc-300 hover:border-red-500/30 hover:bg-[#16161d]'
                }`}
              >
                <div className="text-xs font-semibold uppercase tracking-wider text-red-400">
                  {opt.title}
                </div>
                <div className="mt-0.5 text-sm font-medium">{opt.subtitle}</div>
              </button>
            )
          })}
        </div>

        {benchmarkError && (
          <p className="simulation-error mt-4" role="alert">{benchmarkError}</p>
        )}

        {benchmarkReport && (
          <div className="mt-6 space-y-6">
            {/* 4 Presentation Target Badges */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
              {targetBadges.map((badge) => (
                <div
                  key={badge.label}
                  className={`rounded-xl border p-4 ${
                    badge.met
                      ? 'border-emerald-500/35 bg-emerald-500/10'
                      : 'border-rose-500/35 bg-rose-500/10'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-200">{badge.label}</span>
                    {badge.met ? (
                      <CheckCircle2 size={16} className="shrink-0 text-emerald-400" />
                    ) : (
                      <XCircle size={16} className="shrink-0 text-rose-400" />
                    )}
                  </div>
                  <p className="mt-1.5 font-mono text-xs text-slate-300">{badge.detail}</p>
                </div>
              ))}
            </div>

            {/* Side-by-Side Metrics Comparison */}
            <div className="overflow-x-auto rounded-xl border border-white/10 bg-[#16161d]/85">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-white/10 text-[11px] uppercase tracking-wider text-zinc-400">
                  <tr>
                    <th className="px-4 py-3">KPI</th>
                    <th className="px-4 py-3">Baseline</th>
                    <th className="px-4 py-3 text-red-400">SwiftOps AI</th>
                    <th className="px-4 py-3">Delta / Target</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/5 text-slate-200">
                  <tr>
                    <td className="px-4 py-3 font-medium">Average Delivery Time</td>
                    <td className="px-4 py-3">{benchmarkReport.baseline.average_delivery_time_minutes?.toFixed(2) ?? '—'} min</td>
                    <td className="px-4 py-3 font-semibold text-emerald-300">{benchmarkReport.swiftops.average_delivery_time_minutes?.toFixed(2) ?? '—'} min</td>
                    <td className="px-4 py-3 text-emerald-400">-{benchmarkReport.targets.avg_delivery_reduction_pct.toFixed(1)}% faster</td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Within-SLA Rate</td>
                    <td className="px-4 py-3">{((benchmarkReport.baseline.within_sla_rate ?? 0) * 100).toFixed(1)}%</td>
                    <td className="px-4 py-3 font-semibold text-emerald-300">{((benchmarkReport.swiftops.within_sla_rate ?? 0) * 100).toFixed(1)}%</td>
                    <td className="px-4 py-3 text-emerald-400">+{benchmarkReport.targets.within_sla_gain_pp.toFixed(1)} pp</td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Mean Absolute ETA Error</td>
                    <td className="px-4 py-3">{benchmarkReport.baseline.mean_absolute_eta_error_minutes?.toFixed(2) ?? '—'} min</td>
                    <td className="px-4 py-3 font-semibold text-red-300">{benchmarkReport.swiftops.mean_absolute_eta_error_minutes?.toFixed(2) ?? '—'} min</td>
                    <td className="px-4 py-3 text-emerald-400">&lt; 2.0 min target</td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Cost per Order</td>
                    <td className="px-4 py-3">Rs. {benchmarkReport.baseline.cost_per_order?.toFixed(2) ?? '—'}</td>
                    <td className="px-4 py-3 font-semibold text-emerald-300">Rs. {benchmarkReport.swiftops.cost_per_order?.toFixed(2) ?? '—'}</td>
                    <td className="px-4 py-3 text-emerald-400">{benchmarkReport.targets.cost_per_order_change_pct.toFixed(1)}%</td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Orders / Rider-Hour &amp; Batches</td>
                    <td className="px-4 py-3">{benchmarkReport.baseline.orders_per_rider_hour.toFixed(2)} (0 batches)</td>
                    <td className="px-4 py-3 font-semibold text-slate-100">{benchmarkReport.swiftops.orders_per_rider_hour.toFixed(2)} ({benchmarkReport.swiftops.batching_summary?.batched_trips ?? 0} batches)</td>
                    <td className="px-4 py-3 text-slate-300">Breaks: {benchmarkReport.swiftops.rider_workload.breaks_taken} · Max solver {benchmarkReport.targets.max_solver_latency_ms.toFixed(2)} ms</td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Out-of-Stock Failures</td>
                    <td className="px-4 py-3">{benchmarkReport.baseline.out_of_stock_orders}</td>
                    <td className="px-4 py-3 font-semibold text-emerald-300">{benchmarkReport.swiftops.out_of_stock_orders}</td>
                    <td className="px-4 py-3 text-slate-400">Fingerprint {benchmarkReport.demand_fingerprint.slice(0, 10)}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            {/* Why It Improved Panel */}
            <div>
              <h3 className="mb-3 text-xs font-bold uppercase tracking-wider text-slate-400">
                Why It Improved
              </h3>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {Object.entries(benchmarkReport.why_it_improved).map(([pillar, explanation]) => (
                  <div
                    key={pillar}
                    className="rounded-xl border border-white/10 bg-[#16161d]/75 p-4"
                  >
                    <div className="text-xs font-semibold text-red-400">{pillar}</div>
                    <p className="mt-1.5 text-xs leading-relaxed text-zinc-300">{explanation}</p>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Collapsed Advanced Multi-Policy Matrix Accordion */}
      <details className="rounded-2xl border border-white/10 bg-[#0f0f13]/85 p-6">
        <summary className="cursor-pointer select-none text-xs font-semibold uppercase tracking-wider text-zinc-300 hover:text-white">
          Advanced Multi-Policy Matrix (4-Way Dispatch Comparison)
        </summary>
        <div className="mt-6">
      <section className="panel comparison-panel" aria-labelledby="policy-comparison-title">
      <div className="comparison-header">
        <div>
          <p className="panel-kicker">PAIRED BENCHMARKING</p>
          <h2 id="policy-comparison-title">Compare Policies</h2>
          <p className="comparison-subtitle">
            Reuses Seed {configuration.config.seed} · {configuration.config.duration_minutes} min ·{' '}
            {configuration.config.arrival_rate_per_hour} orders/hr · SLA {configuration.sla_minutes} min
            (disruptions not included).
          </p>
        </div>

        <div className="comparison-actions">
          <span className={`simulation-status simulation-status--${status}`} role="status" aria-live="polite">
            <i /> {status === 'idle' ? 'Ready' : `${status[0].toUpperCase()}${status.slice(1)}`}
          </span>
          <button
            type="button"
            className="primary-button comparison-run-button"
            disabled={isBusy || selectedPolicies.length < 2}
            aria-busy={isBusy}
            onClick={onStartComparison}
          >
            <GitCompareArrows size={15} /> {buttonLabel}
          </button>
        </div>
      </div>

      <div className="comparison-policy-bar" role="group" aria-label="Select policies to compare">
        {ALL_COMPARISON_POLICIES.map((policy) => {
          const checked = selectedPolicies.includes(policy)
          return (
            <label
              key={policy}
              className={`comparison-policy-chip ${checked ? 'comparison-policy-chip--selected' : ''}`}
            >
              <input
                type="checkbox"
                checked={checked}
                disabled={isBusy}
                onChange={() => onTogglePolicy(policy)}
              />
              <span>{POLICY_LABELS[policy]}</span>
            </label>
          )
        })}
        <span className="comparison-selection-hint">
          {selectedPolicies.length < 2
            ? 'Select at least 2 policies'
            : `${selectedPolicies.length} policies selected`}
        </span>
      </div>

      {validationError && (
        <p className="simulation-config-error" role="alert">{validationError}</p>
      )}
      {error && (
        <p className="simulation-error comparison-error" role="alert">{error}</p>
      )}

      {comparison && (
        <div className="comparison-results">
          <div className="comparison-meta-strip">
            <span>Seed <strong>{comparison.config.seed}</strong></span>
            <span>Duration <strong>{comparison.config.duration_minutes} min</strong></span>
            <span>Arrival <strong>{comparison.config.arrival_rate_per_hour}/hr</strong></span>
            <span>SLA <strong>{comparison.config.sla_minutes} min</strong></span>
            <span>Fingerprint <strong>{comparison.demand_fingerprint.slice(0, 12)}</strong></span>
          </div>

          <div className="comparison-table-wrap">
            <table className="comparison-table">
              <thead>
                <tr>
                  <th scope="col">Policy</th>
                  {METRIC_COLUMNS.map((column) => (
                    <th scope="col" key={column.key}>
                      {column.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {comparison.policies.map((policy) => {
                  const metrics = comparison.results[policy]?.metrics
                  const diffs = comparison.differences_vs_baseline?.[policy]
                  const isBaseline = policy === comparison.baseline_policy

                  return (
                    <tr key={policy}>
                      <th scope="row" className="comparison-policy-cell">
                        <span>{POLICY_LABELS[policy]}</span>
                        {isBaseline && <small className="comparison-baseline-tag">Baseline</small>}
                      </th>
                      {METRIC_COLUMNS.map((column) => {
                        const raw = metrics?.[column.key]
                        const value = typeof raw === 'number' && Number.isFinite(raw) ? raw : null
                        const bestVal = bestValues.get(column.key)
                        const isBest =
                          value !== null
                          && bestVal !== undefined
                          && Math.abs(value - bestVal) < 1e-9
                        const diffEntry = !isBaseline ? diffs?.[column.key] : undefined
                        const absDiff = diffEntry?.absolute_diff ?? null
                        const pctDiff = diffEntry?.percentage_diff ?? null

                        return (
                          <td
                            key={column.key}
                            className={isBest ? 'comparison-cell comparison-cell--best' : 'comparison-cell'}
                          >
                            <div className="comparison-cell-value">
                              <span>{value !== null ? column.format(value) : '—'}</span>
                              {isBest && (
                                <span className="comparison-best-badge" title="Best measured value">
                                  <Trophy size={10} />
                                </span>
                              )}
                            </div>
                            {!isBaseline && absDiff !== null && (
                              <div className="comparison-cell-diff">
                                <span>{column.formatDiff(absDiff)}</span>
                                {pctDiff !== null && (
                                  <small> ({pctDiff > 0 ? '+' : ''}{pctDiff.toFixed(1)}%)</small>
                                )}
                              </div>
                            )}
                          </td>
                        )
                      })}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
        </div>
      </details>
    </div>
  )
}

export default PolicyComparisonSection
