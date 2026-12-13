import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  BarChart3,
  CircleHelp,
  Clock3,
  CloudRain,
  Gauge,
  GitCompareArrows,
  Map as MapIcon,
  PackageCheck,
  PackageX,
  ShieldCheck,
  ShoppingBag,
  SlidersHorizontal,
  Sparkles,
  UserMinus,
  UsersRound,
  Zap,
} from 'lucide-react'
import MetricCard from '@/components/MetricCard'
import type {
  DisruptionEventTypeName,
  EngineModeName,
  PresetScenarioId,
  SimulationRequest,
} from '@/api/simulationClient'
import HeroSection, { type WorkspaceTabId } from '@/features/landing/HeroSection'
import FeatureCarouselSection from '@/features/landing/FeatureCarouselSection'
import { usePolicyComparison } from '@/hooks/usePolicyComparison'
import { useSimulation } from '@/hooks/useSimulation'
import OperationsPanel from './components/OperationsPanel'
import PolicyComparisonSection from './components/PolicyComparisonSection'
import SmartPolicyChooser from './components/SmartPolicyChooser'

const OperationsMap = lazy(() => import('./components/OperationsMap'))
const OverviewAnalytics = lazy(() => import('./components/OverviewAnalytics'))
const LiveOrderJourney = lazy(() => import('@/features/demo/LiveOrderJourney'))

const FLEET_BANNER_IMAGE_URL =
  'https://images.unsplash.com/photo-1586528116311-ad8dd3c8310d?auto=format&fit=crop&w=1600&q=80'

type VerticalTabMeta = {
  id: WorkspaceTabId
  index: string
  label: string
  subtitle: string
  icon: typeof BarChart3
}

const WORKSPACE_TABS: VerticalTabMeta[] = [
  {
    id: 'overview',
    index: '01',
    label: 'Overview & KPIs',
    subtitle: 'Metrics, demand charts & fleet summary',
    icon: BarChart3,
  },
  {
    id: 'simulation',
    index: '02',
    label: 'Simulation Setup',
    subtitle: 'Policies, disruption & repositioning',
    icon: SlidersHorizontal,
  },
  {
    id: 'map',
    index: '03',
    label: 'Live Network Map',
    subtitle: 'Bengaluru nodes & frame playback',
    icon: MapIcon,
  },
  {
    id: 'alerts',
    index: '04',
    label: 'Operational Alerts',
    subtitle: 'Events, dispatch & explainability',
    icon: AlertTriangle,
  },
  {
    id: 'comparison',
    index: '05',
    label: 'Policy Comparison',
    subtitle: 'Paired benchmark & baseline deltas',
    icon: GitCompareArrows,
  },
  {
    id: 'journey',
    index: '06',
    label: 'Live Order Journey',
    subtitle: 'Interactive checkout & moving rider',
    icon: ShoppingBag,
  },
]

function formatCount(value: number | undefined): string {
  return value === undefined ? '—' : value.toLocaleString()
}

function formatMinutes(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toFixed(1)} min`
}

function formatPercent(value: number | null | undefined): string {
  return value == null ? '—' : `${(value * 100).toFixed(1)}%`
}

function numberInputValue(value: number): number | '' {
  return Number.isFinite(value) ? value : ''
}

function OverviewDashboard() {
  const {
    status,
    jobId,
    results,
    configuration,
    submittedConfiguration,
    configurationError,
    snapshotHistory,
    latestSnapshot,
    snapshotRetrievalStatus,
    snapshotError,
    error,
    isSubmitting,
    isInjecting,
    injectionError,
    lastInjection,
    setConfiguration,
    startSimulation,
    injectDisruption,
  } = useSimulation()
  const comparison = usePolicyComparison()
  const [activeTab, setActiveTab] = useState<WorkspaceTabId>('overview')
  const [selectedSnapshotSequence, setSelectedSnapshotSequence] = useState<number | null>(null)
  const [injectZoneId, setInjectZoneId] = useState<'DS-01' | 'DS-02' | 'DS-03'>('DS-01')
  const pendingSmartRunRef = useRef(false)

  useEffect(() => {
    if (pendingSmartRunRef.current) {
      pendingSmartRunRef.current = false
      setSelectedSnapshotSequence(null)
      void startSimulation()
    }
  }, [configuration, startSimulation])

  const handleApplyAndRunSmartPolicy = (nextConfig: SimulationRequest) => {
    const alreadyMatches =
      configuration.dispatch_policy === nextConfig.dispatch_policy
      && configuration.store_selection_policy === nextConfig.store_selection_policy
      && (configuration.repositioning?.enabled ?? false) === (nextConfig.repositioning?.enabled ?? false)
      && (configuration.engine_mode ?? 'swiftops') === (nextConfig.engine_mode ?? 'swiftops')
    if (alreadyMatches) {
      setSelectedSnapshotSequence(null)
      void startSimulation()
      return
    }
    pendingSmartRunRef.current = true
    setConfiguration(nextConfig)
  }

  const isPreview = status === 'idle'
  const isSimulationActive = status === 'queued' || status === 'running'
  const displayedConfiguration = submittedConfiguration ?? configuration
  const displayedDisruption = displayedConfiguration.rider_disruption
  const displayedRepositioning = displayedConfiguration.repositioning
  const disruptionResult = results?.result.rider_availability
  const repositioningResult = results?.result.repositioning
  const metrics = results?.metrics

  const activePlaybackSnapshot = useMemo(() => {
    if (!latestSnapshot && snapshotHistory.length === 0) {
      return null
    }
    const frames = snapshotHistory.length > 0 ? snapshotHistory : (latestSnapshot ? [latestSnapshot] : [])
    if (selectedSnapshotSequence === null) {
      return frames[frames.length - 1] ?? latestSnapshot
    }
    return frames.find((frame) => frame.sequence === selectedSnapshotSequence)
      ?? frames[frames.length - 1]
      ?? latestSnapshot
  }, [latestSnapshot, selectedSnapshotSequence, snapshotHistory])

  const statusLabel = status === 'idle'
    ? 'Idle · preview'
    : `${status[0].toUpperCase()}${status.slice(1)}`

  const startLabel = status === 'idle'
    ? 'Start Simulation'
    : status === 'completed'
      ? 'Run Another Simulation'
      : status === 'failed'
        ? 'Try Again'
        : isSubmitting
          ? 'Submitting…'
          : status === 'queued'
            ? 'Queued'
            : 'Simulation Running'

  const dispatchPolicyLabel: Record<typeof configuration.dispatch_policy, string> = {
    baseline: 'Baseline',
    fairness_aware: 'Fairness-aware',
    adaptive: 'Adaptive',
    joint_store_rider: 'Joint store-rider',
  }

  const storeSelectionPolicyLabel: Record<typeof configuration.store_selection_policy, string> = {
    baseline_random: 'Baseline random',
    inventory_aware: 'Inventory-aware',
    joint_store_rider: 'Joint store-rider',
  }

  const activeTabMeta = WORKSPACE_TABS.find((tab) => tab.id === activeTab) ?? WORKSPACE_TABS[0]

  const handleLaunchWorkspace = (tab?: WorkspaceTabId) => {
    if (tab) {
      setActiveTab(tab)
    }
    const workspaceEl = document.getElementById('workspace')
    workspaceEl?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const PRESET_SCENARIO_META: Array<{
    id: PresetScenarioId
    label: string
    title: string
    subtitle: string
    imageUrl: string
    arrivalRate: number
  }> = [
    {
      id: 'A',
      label: 'Scenario A',
      title: 'Evening-rush surge',
      subtitle: 'High evening order wave focused around Indiranagar with peak congestion.',
      imageUrl: 'https://images.unsplash.com/photo-1519501025264-65ba15a82390?w=700&q=80&auto=format&fit=crop',
      arrivalRate: 72,
    },
    {
      id: 'B',
      label: 'Scenario B',
      title: 'Rain + traffic spike',
      subtitle: 'Monsoon rainfall slowing Bengaluru corridors with dynamic traffic delay.',
      imageUrl: 'https://images.unsplash.com/photo-1515694346937-94d85e41e6f0?w=700&q=80&auto=format&fit=crop',
      arrivalRate: 48,
    },
    {
      id: 'C',
      label: 'Scenario C',
      title: 'SKU stockout',
      subtitle: 'Koramangala store runs low on core groceries during peak local demand.',
      imageUrl: 'https://images.unsplash.com/photo-1553413077-190dd305871c?w=700&q=80&auto=format&fit=crop',
      arrivalRate: 42,
    },
    {
      id: 'D',
      label: 'Scenario D',
      title: 'Zone rider shortage',
      subtitle: 'Sudden 40% rider availability drop in Indiranagar mid-shift.',
      imageUrl: 'https://images.unsplash.com/photo-1586528116311-ad8dd3c8310d?w=700&q=80&auto=format&fit=crop',
      arrivalRate: 48,
    },
  ]

  const applyPresetScenario = (presetId: PresetScenarioId | null) => {
    if (!presetId) {
      setConfiguration({
        ...configuration,
        preset_scenario: null,
      })
      return
    }
    const preset = PRESET_SCENARIO_META.find((item) => item.id === presetId)
    setConfiguration({
      ...configuration,
      preset_scenario: presetId,
      engine_mode: configuration.engine_mode ?? 'swiftops',
      config: {
        ...configuration.config,
        duration_minutes: 240,
        arrival_rate_per_hour: preset?.arrivalRate ?? 60,
      },
    })
  }

  const applyEngineMode = (mode: EngineModeName) => {
    const isBaseline = mode === 'baseline'
    setConfiguration({
      ...configuration,
      engine_mode: mode,
      dispatch_policy: isBaseline ? 'baseline' : 'adaptive',
      store_selection_policy: isBaseline ? 'baseline_random' : 'inventory_aware',
      repositioning: {
        enabled: !isBaseline,
        strategy: isBaseline ? 'selective_surge' : 'predictive_h3',
      },
    })
  }

  const decisionLogEntries = activePlaybackSnapshot?.decision_log ?? results?.result.decision_log ?? []
  const storeLoadItems = activePlaybackSnapshot?.store_loads ?? []
  const slaRiskItems = activePlaybackSnapshot?.sla_risk_orders ?? []
  const handleInject = (eventType: DisruptionEventTypeName) => {
    void injectDisruption({
      event_type: eventType,
      zone_id: injectZoneId,
      traffic_multiplier: eventType === 'rain' ? 1.5 : 1.45,
      duration_minutes: 30,
      affected_fraction: 0.4,
    })
  }

  return (
    <div className="min-h-screen bg-[#070709] text-zinc-100">
      <HeroSection
        simulationStatus={status}
        onLaunchWorkspace={handleLaunchWorkspace}
      />

      <FeatureCarouselSection onSelectFeature={handleLaunchWorkspace} />

      <section
        id="workspace"
        aria-label="SwiftOps Operations Workspace"
        className="relative border-t border-red-500/15 bg-[#070709]"
      >
        <div className="mx-auto flex max-w-[1440px] flex-col items-start gap-10 px-6 py-20 lg:flex-row lg:px-12">
          {/* Left Sticky Vertical Tab Rail */}
          <aside className="w-full shrink-0 self-start lg:sticky lg:top-24 lg:w-64">
            <div className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-4 shadow-[0_16px_40px_-14px_rgba(0,0,0,0.9)] backdrop-blur-md">
              <div className="mb-4 flex items-center justify-between gap-2 border-b border-white/10 pb-3.5">
                <span className="font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-slate-400">
                  Command Rail
                </span>
                <span
                  className={`simulation-status simulation-status--${status}`}
                  role="status"
                  aria-live="polite"
                >
                  <i /> {statusLabel}
                </span>
              </div>

              <nav className="flex flex-col gap-1.5" aria-label="Workspace sections">
                {WORKSPACE_TABS.map((tab) => {
                  const Icon = tab.icon
                  const isActive = activeTab === tab.id
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setActiveTab(tab.id)}
                      className={`group flex w-full cursor-pointer items-start gap-3 rounded-xl border px-3.5 py-3 text-left transition-all ${
                        isActive
                          ? 'border-red-500/50 bg-red-500/12 text-white shadow-[0_0_24px_-8px_rgba(220,38,38,0.55)]'
                          : 'border-transparent bg-transparent text-zinc-400 hover:border-white/10 hover:bg-white/[0.04] hover:text-zinc-100'
                      }`}
                    >
                      <span
                        className={`mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-lg border transition-colors ${
                          isActive
                            ? 'border-red-500/45 bg-red-500/20 text-red-400'
                            : 'border-white/10 bg-white/[0.03] text-zinc-400 group-hover:text-zinc-200'
                        }`}
                      >
                        <Icon size={14} />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block text-xs font-semibold tracking-tight">
                          <span className="mr-1.5 font-mono text-[10px] text-red-400/90">
                            {tab.index}.
                          </span>
                          {tab.label}
                        </span>
                        <span className="mt-0.5 block truncate text-[11px] text-zinc-400">
                          {tab.subtitle}
                        </span>
                      </span>
                    </button>
                  )
                })}
              </nav>

              <div className="mt-4 border-t border-white/10 pt-4">
                <div className="mb-3 flex items-center justify-between text-[11px] text-zinc-400">
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.03] px-2.5 py-1 font-mono text-[10px] text-zinc-300">
                    <Activity size={12} className="text-emerald-400" />
                    {status === 'completed' && snapshotHistory.length > 0
                      ? `Completed · ${snapshotHistory.length} frames`
                      : status === 'idle'
                        ? 'Preview · ready'
                        : `${statusLabel}${snapshotHistory.length > 0 ? ` · ${snapshotHistory.length} frames` : ''}`}
                  </span>
                </div>

                <button
                  type="button"
                  className="primary-button w-full"
                  onClick={() => {
                    setSelectedSnapshotSequence(null)
                    void startSimulation()
                  }}
                  disabled={status === 'queued' || status === 'running'}
                  aria-busy={isSubmitting || status === 'queued' || status === 'running'}
                >
                  <Zap size={14} /> {startLabel}
                </button>
              </div>
            </div>
          </aside>

          {/* Right Main Content Stage */}
          <main className="workspace-stage min-w-0 w-full flex-1 space-y-10">
            <header className="flex flex-wrap items-end justify-between gap-4 border-b border-white/10 pb-6">
              <div>
                <div className="eyebrow">
                  <span className="eyebrow-dot" />
                  OPERATIONS CENTER
                  <span className="eyebrow-separator">/</span>
                  {activeTabMeta.index} · {activeTabMeta.label.toUpperCase()}
                </div>
                <h2 className="font-display mt-2 text-2xl font-bold tracking-tight text-zinc-50 sm:text-3xl">
                  {activeTabMeta.label}
                </h2>
                <p className="mt-1.5 text-sm text-zinc-400">
                  {activeTabMeta.subtitle} — powered by the SwiftOps SimPy digital twin.
                </p>
              </div>

              <div className="flex items-center gap-3">
                {activeTab !== 'simulation' && activeTab !== 'journey' && (
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => setActiveTab('simulation')}
                  >
                    <SlidersHorizontal size={14} />
                    Configure Run
                  </button>
                )}
              </div>
            </header>

            {(error || snapshotError) && (
              <p className="simulation-error" role="alert">
                {error ?? snapshotError}
              </p>
            )}

            {/* TAB 01: Overview & KPIs */}
            {activeTab === 'overview' && (
              <div className="space-y-10">
                <section aria-label="Operations key performance indicators">
                  <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 xl:grid-cols-4">
                    {isPreview ? (
                      <>
                        <MetricCard
                          label="Active orders"
                          value="100"
                          numericValue={100}
                          delta="12.8%"
                          trend="up"
                          note="illustrative preview"
                          icon={PackageCheck}
                          tone="cyan"
                        />
                        <MetricCard
                          label="Riders available"
                          value="9"
                          numericValue={9}
                          delta="3.2%"
                          trend="up"
                          note="illustrative preview"
                          icon={UsersRound}
                          tone="green"
                        />
                        <MetricCard
                          label="Riders on delivery"
                          value="17"
                          numericValue={17}
                          delta="2.4%"
                          trend="up"
                          note="illustrative preview"
                          icon={Activity}
                          tone="violet"
                        />
                        <MetricCard
                          label="Orders at SLA risk"
                          value="8"
                          numericValue={8}
                          delta="2 orders"
                          trend="down"
                          note="illustrative preview"
                          icon={ShieldCheck}
                          tone="amber"
                        />
                      </>
                    ) : (
                      <>
                        <MetricCard
                          label="Completed orders"
                          value={formatCount(metrics?.completed_orders)}
                          numericValue={metrics?.completed_orders ?? null}
                          note="delivered in this run"
                          icon={PackageCheck}
                          tone="cyan"
                        />
                        <MetricCard
                          label="Average delivery time"
                          value={formatMinutes(metrics?.average_delivery_time_minutes)}
                          numericValue={metrics?.average_delivery_time_minutes ?? null}
                          decimals={1}
                          suffix=" min"
                          note="completed orders only"
                          icon={Clock3}
                          tone="green"
                        />
                        <MetricCard
                          label="SLA attainment"
                          value={formatPercent(metrics?.sla_achievement_rate)}
                          numericValue={
                            metrics?.sla_achievement_rate != null
                              ? metrics.sla_achievement_rate * 100
                              : null
                          }
                          decimals={1}
                          suffix="%"
                          note="on time / generated orders"
                          icon={ShieldCheck}
                          tone="violet"
                        />
                        <MetricCard
                          label="Unfinished orders"
                          value={formatCount(metrics?.unfinished_orders)}
                          numericValue={metrics?.unfinished_orders ?? null}
                          note="at simulation cutoff"
                          icon={UsersRound}
                          tone="amber"
                        />
                      </>
                    )}
                  </div>
                </section>

                <SmartPolicyChooser
                  configuration={configuration}
                  snapshot={activePlaybackSnapshot}
                  results={results}
                  isSimulationActive={isSimulationActive}
                  onSyncConfiguration={setConfiguration}
                  onApplyAndRun={handleApplyAndRunSmartPolicy}
                />

                {/* Split Editorial Fleet & Dispatch Showcase */}
                <section className="overflow-hidden rounded-2xl border border-red-500/20 bg-[#0f0f13] shadow-[0_20px_54px_-18px_rgba(0,0,0,0.9)]">
                  <div className="grid grid-cols-1 items-stretch lg:grid-cols-12">
                    <div className="flex flex-col justify-center space-y-4 p-8 lg:col-span-7">
                      <div>
                        <span className="inline-flex items-center gap-2 rounded-full border border-red-500/30 bg-red-500/10 px-3 py-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-red-400">
                          Bengaluru Fulfilment Twin · 3 Stores · 30+ Riders
                        </span>
                      </div>
                      <h3 className="font-display text-xl font-bold tracking-tight text-white sm:text-2xl">
                        From order arrival to doorstep SLA, every dispatch decision is visual and auditable.
                      </h3>
                      <p className="text-sm leading-relaxed text-zinc-300">
                        Test LightGBM H3 demand positioning, VRPTW batching, and automated mid-run disruption recovery across Scenarios A–D before deploying to live urban operations.
                      </p>

                      <div className="flex flex-wrap items-center gap-3 pt-2">
                        <button
                          type="button"
                          onClick={() => setActiveTab('simulation')}
                          className="inline-flex cursor-pointer items-center gap-2 rounded-full bg-red-600 px-5 py-2.5 text-xs font-semibold text-white shadow-[0_8px_24px_-6px_rgba(220,38,38,0.68)] transition-all hover:-translate-y-0.5 hover:bg-red-500"
                        >
                          Configure Twin
                          <ArrowUpRight size={14} />
                        </button>
                        <button
                          type="button"
                          onClick={() => setActiveTab('map')}
                          className="inline-flex cursor-pointer items-center gap-2 rounded-full border border-white/15 bg-white/[0.04] px-5 py-2.5 text-xs font-semibold text-zinc-100 transition-all hover:border-red-500/40 hover:bg-red-500/10"
                        >
                          Inspect Live Map
                        </button>
                      </div>
                    </div>

                    <div className="relative min-h-[240px] overflow-hidden lg:col-span-5">
                      <img
                        src={FLEET_BANNER_IMAGE_URL}
                        alt="SwiftOps Bengaluru fulfilment fleet"
                        className="h-full w-full object-cover grayscale contrast-125"
                        onError={(event) => {
                          event.currentTarget.style.display = 'none'
                        }}
                      />
                      <div className="absolute inset-0 bg-gradient-to-t from-[#0f0f13] via-red-950/35 to-transparent lg:bg-gradient-to-r lg:from-[#0f0f13] lg:via-[#0f0f13]/40 lg:to-red-950/35" />
                    </div>
                  </div>
                </section>

                {/* Analytics Charts & Store Capacity */}
                <div className="workspace-analytics-frame">
                  <Suspense fallback={<div className="panel p-8 text-sm text-slate-400">Loading analytics…</div>}>
                    <OverviewAnalytics
                      preview={isPreview}
                      status={status}
                      snapshot={latestSnapshot}
                      results={results}
                    />
                  </Suspense>
                </div>
              </div>
            )}

            {/* TAB 02: Simulation Setup */}
            {activeTab === 'simulation' && (
              <section
                className="workspace-config-panel simulation-config-panel space-y-8 rounded-2xl p-8"
                aria-labelledby="simulation-config-title"
              >
                <div className="simulation-config-heading flex flex-wrap items-center justify-between gap-4 border-b border-white/10 pb-6">
                  <div>
                    <p className="panel-kicker">SIMULATION SETUP</p>
                    <h2 id="simulation-config-title" className="font-display text-xl font-bold text-zinc-50">
                      Choose a Bengaluru Scenario
                    </h2>
                    <p className="mt-1 text-xs text-zinc-400">
                      {isSimulationActive
                        ? 'Simulation running — parameters locked until completion.'
                        : 'Select a realistic day scenario and run SwiftOps AI or Baseline on the identical seeded demand stream.'}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-3">
                    <div className="inline-flex rounded-lg border border-white/10 bg-[#070709] p-1">
                      {(
                        [
                          { id: 'swiftops', label: 'SwiftOps AI' },
                          { id: 'baseline', label: 'Baseline Engine' },
                        ] as Array<{ id: EngineModeName; label: string }>
                      ).map((mode) => {
                        const selected = (configuration.engine_mode ?? 'swiftops') === mode.id
                        return (
                          <button
                            key={mode.id}
                            type="button"
                            disabled={isSimulationActive}
                            onClick={() => applyEngineMode(mode.id)}
                            className={`cursor-pointer rounded-md px-3.5 py-1.5 text-xs font-semibold transition ${
                              selected
                                ? 'bg-red-600 text-white shadow-sm'
                                : 'text-zinc-400 hover:text-zinc-200'
                            }`}
                          >
                            {mode.label}
                          </button>
                        )
                      })}
                    </div>

                    <button
                      type="button"
                      className="primary-button simulation-start-button px-5"
                      onClick={() => {
                        setSelectedSnapshotSequence(null)
                        void startSimulation()
                      }}
                      disabled={status === 'queued' || status === 'running'}
                      aria-busy={isSubmitting || status === 'queued' || status === 'running'}
                    >
                      <Zap size={15} /> {status === 'idle' ? 'Run Simulation' : startLabel}
                    </button>
                  </div>
                </div>

                {/* 4 Spacious Visual Scenario Cards */}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  {PRESET_SCENARIO_META.map((item) => {
                    const active = configuration.preset_scenario === item.id
                    return (
                      <button
                        key={item.id}
                        type="button"
                        disabled={isSimulationActive}
                        onClick={() => applyPresetScenario(item.id)}
                        className={`group relative min-h-[168px] cursor-pointer overflow-hidden rounded-2xl border p-6 text-left transition-all ${
                          active
                            ? 'border-red-500 ring-1 ring-red-500/45 shadow-[0_0_32px_-10px_rgba(220,38,38,0.65)]'
                            : 'border-white/10 hover:border-red-500/35'
                        }`}
                      >
                        <img
                          src={item.imageUrl}
                          alt=""
                          className="pointer-events-none absolute inset-0 h-full w-full object-cover opacity-30 grayscale transition duration-500 group-hover:scale-105 group-hover:opacity-40"
                          onError={(event) => {
                            event.currentTarget.style.display = 'none'
                          }}
                        />
                        <div
                          className={`pointer-events-none absolute inset-0 ${
                            active
                              ? 'bg-gradient-to-r from-[#070709]/95 via-[#0f0f13]/85 to-red-950/55'
                              : 'bg-gradient-to-r from-[#070709]/95 via-[#0f0f13]/88 to-[#0f0f13]/70'
                          }`}
                        />
                        <div className="relative z-10 flex h-full flex-col justify-between gap-3">
                          <div className="flex items-center justify-between">
                            <span className="inline-flex items-center rounded-full border border-red-500/35 bg-red-500/15 px-2.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-red-300">
                              {item.label}
                            </span>
                            <span className="font-mono text-[11px] text-zinc-400">
                              {item.arrivalRate} orders/hr
                            </span>
                          </div>
                          <div>
                            <h3 className="font-display text-lg font-bold text-zinc-50">
                              {item.title}
                            </h3>
                            <p className="mt-1 text-xs leading-relaxed text-zinc-300">
                              {item.subtitle}
                            </p>
                          </div>
                        </div>
                      </button>
                    )
                  })}
                </div>

                {configurationError && (
                  <p className="simulation-config-error" role="alert">{configurationError}</p>
                )}

                {/* Collapsed Advanced Twin Parameters Accordion */}
                <details className="rounded-xl border border-white/10 bg-[#16161d]/60 p-5">
                  <summary className="cursor-pointer select-none text-xs font-semibold uppercase tracking-wider text-zinc-300 hover:text-white">
                    Advanced Twin Parameters
                  </summary>
                  <div className="mt-6 space-y-6">
                <div className="simulation-config-grid">
                  <label>
                    <span>Dispatch policy</span>
                    <select
                      value={configuration.dispatch_policy}
                      disabled={isSimulationActive}
                      onChange={(event) => {
                        const dispatchPolicy = event.target.value as typeof configuration.dispatch_policy
                        setConfiguration({
                          ...configuration,
                          dispatch_policy: dispatchPolicy,
                          store_selection_policy: dispatchPolicy === 'joint_store_rider'
                            ? 'joint_store_rider'
                            : configuration.store_selection_policy === 'joint_store_rider'
                              ? 'baseline_random'
                              : configuration.store_selection_policy,
                        })
                      }}
                    >
                      <option value="baseline">Baseline</option>
                      <option value="fairness_aware">Fairness-aware</option>
                      <option value="adaptive">Adaptive</option>
                      <option value="joint_store_rider">Joint store-rider</option>
                    </select>
                  </label>

                  <label>
                    <span>Store selection</span>
                    <select
                      value={configuration.store_selection_policy}
                      disabled={isSimulationActive}
                      onChange={(event) => {
                        const storeSelectionPolicy = event.target.value as typeof configuration.store_selection_policy
                        setConfiguration({
                          ...configuration,
                          store_selection_policy: storeSelectionPolicy,
                          dispatch_policy: storeSelectionPolicy === 'joint_store_rider'
                            ? 'joint_store_rider'
                            : configuration.dispatch_policy === 'joint_store_rider'
                              ? 'baseline'
                              : configuration.dispatch_policy,
                        })
                      }}
                    >
                      <option value="baseline_random">Baseline random</option>
                      <option value="inventory_aware">Inventory-aware</option>
                      <option value="joint_store_rider">Joint store-rider</option>
                    </select>
                  </label>

                  <label>
                    <span>Duration (minutes)</span>
                    <input
                      type="number"
                      min="0.01"
                      step="1"
                      value={numberInputValue(configuration.config.duration_minutes)}
                      disabled={isSimulationActive}
                      onChange={(event) => setConfiguration({
                        ...configuration,
                        config: {
                          ...configuration.config,
                          duration_minutes: event.target.value === '' ? Number.NaN : Number(event.target.value),
                        },
                      })}
                    />
                  </label>

                  <label>
                    <span>Orders per hour</span>
                    <input
                      type="number"
                      min="0"
                      step="any"
                      value={numberInputValue(configuration.config.arrival_rate_per_hour)}
                      disabled={isSimulationActive}
                      onChange={(event) => setConfiguration({
                        ...configuration,
                        config: {
                          ...configuration.config,
                          arrival_rate_per_hour: event.target.value === '' ? Number.NaN : Number(event.target.value),
                        },
                      })}
                    />
                  </label>

                  <label>
                    <span>Random seed</span>
                    <input
                      type="number"
                      step="1"
                      value={numberInputValue(configuration.config.seed)}
                      disabled={isSimulationActive}
                      onChange={(event) => setConfiguration({
                        ...configuration,
                        config: {
                          ...configuration.config,
                          seed: event.target.value === '' ? Number.NaN : Number(event.target.value),
                        },
                      })}
                    />
                  </label>

                  <label>
                    <span>Snapshot interval (minutes)</span>
                    <input
                      type="number"
                      min="0.01"
                      step="any"
                      value={numberInputValue(configuration.snapshot_interval_minutes)}
                      disabled={isSimulationActive}
                      onChange={(event) => setConfiguration({
                        ...configuration,
                        snapshot_interval_minutes: event.target.value === '' ? Number.NaN : Number(event.target.value),
                      })}
                    />
                  </label>
                </div>

                <div className="rider-disruption-config" aria-label="Rider disruption configuration">
                  <div className="rider-disruption-heading">
                    <div>
                      <strong>Rider disruption</strong>
                      <span>Temporarily remove a deterministic rider cohort from assignment.</span>
                    </div>
                    <label className="rider-disruption-toggle">
                      <input
                        type="checkbox"
                        checked={configuration.rider_disruption?.enabled ?? false}
                        disabled={isSimulationActive}
                        onChange={(event) => setConfiguration({
                          ...configuration,
                          rider_disruption: {
                            enabled: event.target.checked,
                            affected_fleet_percentage:
                              configuration.rider_disruption?.affected_fleet_percentage ?? 20,
                            start_time_minutes:
                              configuration.rider_disruption?.start_time_minutes ?? 60,
                            duration_minutes:
                              configuration.rider_disruption?.duration_minutes ?? 30,
                          },
                        })}
                      />
                      <span>Enable</span>
                    </label>
                  </div>

                  <div className="rider-disruption-grid">
                    <label>
                      <span>Affected fleet</span>
                      <select
                        value={configuration.rider_disruption?.affected_fleet_percentage ?? 20}
                        disabled={isSimulationActive || !configuration.rider_disruption?.enabled}
                        onChange={(event) => setConfiguration({
                          ...configuration,
                          rider_disruption: {
                            enabled: configuration.rider_disruption?.enabled ?? false,
                            affected_fleet_percentage: Number(event.target.value) as 20 | 40,
                            start_time_minutes:
                              configuration.rider_disruption?.start_time_minutes ?? 60,
                            duration_minutes:
                              configuration.rider_disruption?.duration_minutes ?? 30,
                          },
                        })}
                      >
                        <option value={20}>20%</option>
                        <option value={40}>40%</option>
                      </select>
                    </label>
                    <label>
                      <span>Outage start (simulation min)</span>
                      <input
                        type="number"
                        min="0"
                        step="1"
                        value={numberInputValue(configuration.rider_disruption?.start_time_minutes ?? 60)}
                        disabled={isSimulationActive || !configuration.rider_disruption?.enabled}
                        onChange={(event) => setConfiguration({
                          ...configuration,
                          rider_disruption: {
                            enabled: configuration.rider_disruption?.enabled ?? false,
                            affected_fleet_percentage:
                              configuration.rider_disruption?.affected_fleet_percentage ?? 20,
                            start_time_minutes:
                              event.target.value === '' ? Number.NaN : Number(event.target.value),
                            duration_minutes:
                              configuration.rider_disruption?.duration_minutes ?? 30,
                          },
                        })}
                      />
                    </label>
                    <label>
                      <span>Outage duration (simulation min)</span>
                      <input
                        type="number"
                        min="0.01"
                        step="1"
                        value={numberInputValue(configuration.rider_disruption?.duration_minutes ?? 30)}
                        disabled={isSimulationActive || !configuration.rider_disruption?.enabled}
                        onChange={(event) => setConfiguration({
                          ...configuration,
                          rider_disruption: {
                            enabled: configuration.rider_disruption?.enabled ?? false,
                            affected_fleet_percentage:
                              configuration.rider_disruption?.affected_fleet_percentage ?? 20,
                            start_time_minutes:
                              configuration.rider_disruption?.start_time_minutes ?? 60,
                            duration_minutes:
                              event.target.value === '' ? Number.NaN : Number(event.target.value),
                          },
                        })}
                      />
                    </label>
                  </div>
                </div>

                <div className="rider-disruption-config" aria-label="Proactive repositioning configuration">
                  <div className="rider-disruption-heading">
                    <div>
                      <strong>Proactive repositioning</strong>
                      <span>Move idle riders toward stores with localized demand surges.</span>
                    </div>
                    <label className="rider-disruption-toggle">
                      <input
                        type="checkbox"
                        checked={configuration.repositioning?.enabled ?? false}
                        disabled={isSimulationActive}
                        onChange={(event) => setConfiguration({
                          ...configuration,
                          repositioning: {
                            enabled: event.target.checked,
                            strategy: configuration.repositioning?.strategy ?? 'selective_surge',
                          },
                        })}
                      />
                      <span>Enable</span>
                    </label>
                  </div>

                  <div className="rider-disruption-grid">
                    <label>
                      <span>Repositioning strategy</span>
                    <select
                      value={configuration.repositioning?.strategy ?? 'selective_surge'}
                      disabled={isSimulationActive || !configuration.repositioning?.enabled}
                      onChange={(event) => setConfiguration({
                        ...configuration,
                        repositioning: {
                          enabled: configuration.repositioning?.enabled ?? false,
                          strategy: event.target.value as 'selective_surge' | 'balanced_surge' | 'predictive_h3',
                        },
                      })}
                    >
                      <option value="predictive_h3">Predictive H3 LightGBM</option>
                      <option value="selective_surge">Selective surge (recommended)</option>
                      <option value="balanced_surge">Balanced surge</option>
                    </select>
                    </label>
                  </div>
                </div>

                {configurationError && (
                  <p className="simulation-config-error" role="alert">{configurationError}</p>
                )}

                <div className="selected-run-config mt-6 border-t border-white/10 pt-4" aria-live="polite">
                  <strong>{submittedConfiguration ? 'Configuration for this run' : 'Selected configuration'}</strong>
                  <span>{dispatchPolicyLabel[displayedConfiguration.dispatch_policy]} dispatch</span>
                  <span>{storeSelectionPolicyLabel[displayedConfiguration.store_selection_policy]} stores</span>
                  <span>{displayedConfiguration.config.duration_minutes} min</span>
                  <span>{displayedConfiguration.config.arrival_rate_per_hour} orders/hour</span>
                  <span>Seed {displayedConfiguration.config.seed}</span>
                  <span>{displayedConfiguration.snapshot_interval_minutes} min snapshots</span>
                  <span>
                    {displayedDisruption?.enabled
                      ? `${displayedDisruption.affected_fleet_percentage}% rider disruption`
                      : 'Rider disruption off'}
                  </span>
                  <span>
                    {displayedRepositioning?.enabled
                      ? `Repositioning: ${displayedRepositioning.strategy.replaceAll('_', ' ')}`
                      : 'Repositioning off'}
                  </span>
                </div>

                {repositioningResult?.enabled && (
                  <div className="rider-disruption-run" aria-live="polite">
                    <strong>Repositioning summary</strong>
                    <span>
                      Strategy: {repositioningResult.strategy?.replaceAll('_', ' ') ?? '—'}
                    </span>
                    <span>
                      Moves: {repositioningResult.count}
                    </span>
                    <span>
                      Repositioning distance: {repositioningResult.total_distance_km.toFixed(2)} km (separate from delivery distance)
                    </span>
                  </div>
                )}

                {displayedDisruption?.enabled && (
                  <div className="rider-disruption-run" aria-live="polite">
                    <strong>Disruption schedule</strong>
                    <span>
                      {displayedDisruption.affected_fleet_percentage}% cohort · starts at{' '}
                      {displayedDisruption.start_time_minutes} min · ends at{' '}
                      {displayedDisruption.start_time_minutes + displayedDisruption.duration_minutes} min
                    </span>
                    {disruptionResult ? (
                      <>
                        <span>
                          Resolved riders ({disruptionResult.resolved_rider_ids.length}):{' '}
                          {disruptionResult.resolved_rider_ids.join(', ') || 'none'}
                        </span>
                        {disruptionResult.schedule[0] && (
                          <span>
                            Backend schedule: {disruptionResult.schedule[0].requested_start_minutes}–
                            {disruptionResult.schedule[0].scheduled_end_minutes} min per rider
                          </span>
                        )}
                      </>
                    ) : (
                      <span>Resolved rider IDs and the final schedule will be reported by the backend result.</span>
                    )}
                  </div>
                )}
                  </div>
                </details>
              </section>
            )}

            {/* TAB 03: Live Network Map */}
            {activeTab === 'map' && (
              <div className="workspace-map-frame space-y-6">
                {/* Explainable Re-plan Decision Log Banner */}
                {(decisionLogEntries.length > 0 || lastInjection) && (
                  <div className="rounded-2xl border border-red-500/35 bg-red-500/10 px-5 py-3.5 text-xs text-zinc-200 backdrop-blur-md">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 font-semibold text-red-400">
                        <Sparkles size={14} />
                        <span>Explainable Re-Plan Decision Log</span>
                      </div>
                      <span className="font-mono text-[11px] text-zinc-400">
                        {decisionLogEntries.length} recovery event{decisionLogEntries.length === 1 ? '' : 's'}
                      </span>
                    </div>
                    <p className="mt-1.5 font-mono text-xs text-zinc-100">
                      {decisionLogEntries.at(-1)?.banner ?? lastInjection?.banner}
                    </p>
                  </div>
                )}

                <div className="min-h-[580px]">
                  <Suspense fallback={<div className="map-panel map-loading grid place-items-center text-sm text-zinc-400">Loading operations map…</div>}>
                    <OperationsMap
                      key={jobId ?? (isPreview ? 'preview' : 'pending')}
                      preview={isPreview}
                      snapshot={activePlaybackSnapshot}
                      snapshotHistory={snapshotHistory}
                      snapshotRetrievalStatus={snapshotRetrievalStatus}
                      selectedSequence={selectedSnapshotSequence}
                      onSelectSequence={setSelectedSnapshotSequence}
                    />
                  </Suspense>
                </div>

                {/* Live Controls & Telemetry Grid below Map */}
                <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
                  {/* Card 1: Live Inject Disruption */}
                  <section className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-5">
                    <div className="flex items-center justify-between gap-2 border-b border-white/10 pb-3">
                      <div>
                        <span className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-zinc-400">
                          LIVE DISRUPTION INJECTION
                        </span>
                        <h3 className="text-sm font-semibold text-zinc-100">Test Recovery Pipeline</h3>
                      </div>
                      <select
                        value={injectZoneId}
                        onChange={(e) => setInjectZoneId(e.target.value as 'DS-01' | 'DS-02' | 'DS-03')}
                        aria-label="Target dark store zone"
                        className="rounded-lg border border-white/15 bg-[#16161d] px-2.5 py-1.5 text-xs text-zinc-200"
                      >
                        <option value="DS-01">DS-01 · Indiranagar</option>
                        <option value="DS-02">DS-02 · Koramangala</option>
                        <option value="DS-03">DS-03 · CBD</option>
                      </select>
                    </div>
                    <p className="mt-3 text-xs text-zinc-400">
                      {jobId
                        ? 'Trigger a mid-run shock to observe selective re-planning and live ETA updates.'
                        : 'Start a simulation in Tab 02 to enable live disruption injection.'}
                    </p>
                    <div className="mt-4 grid grid-cols-2 gap-2.5">
                      <button
                        type="button"
                        disabled={!jobId || isInjecting}
                        onClick={() => handleInject('rain')}
                        className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-[#16161d] px-3 py-2.5 text-xs font-medium text-zinc-200 transition hover:border-red-500/45 hover:bg-red-500/12 disabled:opacity-45"
                      >
                        <CloudRain size={14} className="text-red-400" /> Rain Shock
                      </button>
                      <button
                        type="button"
                        disabled={!jobId || isInjecting}
                        onClick={() => handleInject('traffic')}
                        className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-[#16161d] px-3 py-2.5 text-xs font-medium text-zinc-200 transition hover:border-amber-500/45 hover:bg-amber-500/10 disabled:opacity-45"
                      >
                        <Gauge size={14} className="text-amber-400" /> Traffic Spike
                      </button>
                      <button
                        type="button"
                        disabled={!jobId || isInjecting}
                        onClick={() => handleInject('stockout')}
                        className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-[#16161d] px-3 py-2.5 text-xs font-medium text-zinc-200 transition hover:border-rose-500/45 hover:bg-rose-500/12 disabled:opacity-45"
                      >
                        <PackageX size={14} className="text-rose-400" /> SKU Stockout
                      </button>
                      <button
                        type="button"
                        disabled={!jobId || isInjecting}
                        onClick={() => handleInject('rider_shortage')}
                        className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-[#16161d] px-3 py-2.5 text-xs font-medium text-zinc-200 transition hover:border-red-500/45 hover:bg-red-500/12 disabled:opacity-45"
                      >
                        <UserMinus size={14} className="text-red-400" /> Rider Shortage
                      </button>
                    </div>
                    {injectionError && (
                      <p className="mt-3 text-xs text-rose-400" role="alert">{injectionError}</p>
                    )}
                  </section>

                  {/* Card 2: Dark Store Status Bars */}
                  <section className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-5">
                    <div className="border-b border-white/10 pb-3">
                      <span className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-zinc-400">
                        DARK STORE PICKER &amp; STOCK LOAD
                      </span>
                      <h3 className="text-sm font-semibold text-zinc-100">Store Status (St. A / B / C)</h3>
                    </div>
                    <div className="mt-4 space-y-3.5">
                      {storeLoadItems.length > 0 ? storeLoadItems.map((store) => {
                        const barColor = store.status === 'stock_alert' || store.status === 'overloaded'
                          ? 'bg-red-500'
                          : store.status === 'busy'
                            ? 'bg-amber-500'
                            : 'bg-emerald-500'
                        return (
                          <div key={store.store_id} className="space-y-1.5">
                            <div className="flex items-center justify-between text-xs">
                              <span className="font-medium text-zinc-200">{store.store_label}</span>
                              <span className="font-mono text-[11px] text-zinc-400">
                                {store.utilization_pct.toFixed(0)}% · {store.active_pickers}/{store.picker_capacity} pickers
                                {store.queued_orders > 0 ? ` (+${store.queued_orders} q)` : ''}
                              </span>
                            </div>
                            <div className="h-2 w-full overflow-hidden rounded-full bg-white/10">
                              <div
                                className={`h-full rounded-full transition-all ${barColor}`}
                                style={{ width: `${Math.min(100, Math.max(6, store.utilization_pct))}%` }}
                              />
                            </div>
                          </div>
                        )
                      }) : (
                        <p className="text-xs text-zinc-500">
                          Run a live simulation snapshot to stream picker utilization and SKU stock alerts across St. A, B, and C.
                        </p>
                      )}
                    </div>
                  </section>

                  {/* Card 3: SLA-Risk Active Orders Countdown */}
                  <section className="rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-5">
                    <div className="border-b border-white/10 pb-3">
                      <span className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-zinc-400">
                        SLA COUNTDOWN WATCHLIST
                      </span>
                      <h3 className="text-sm font-semibold text-zinc-100">SLA-Risk Active Orders</h3>
                    </div>
                    <div className="mt-3 max-h-48 space-y-2 overflow-y-auto pr-1">
                      {slaRiskItems.length > 0 ? slaRiskItems.slice(0, 6).map((item) => {
                        const badgeClass = item.risk_level === 'critical'
                          ? 'border-red-500/50 bg-red-500/20 text-red-300'
                          : item.risk_level === 'warning'
                            ? 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                            : 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                        return (
                          <div
                            key={item.order_id}
                            className="flex items-center justify-between rounded-xl border border-white/10 bg-[#16161d]/75 px-3 py-2 text-xs"
                          >
                            <div>
                              <span className="font-mono font-semibold text-zinc-100">{item.order_id}</span>
                              <span className="ml-2 text-[11px] text-zinc-400">
                                {item.store_id ?? '—'} · {item.state.replaceAll('_', ' ')}
                              </span>
                            </div>
                            <span className={`rounded-full border px-2 py-0.5 font-mono text-[11px] font-semibold ${badgeClass}`}>
                              {item.remaining_sla_minutes >= 0
                                ? `${item.remaining_sla_minutes.toFixed(1)}m left`
                                : `${Math.abs(item.remaining_sla_minutes).toFixed(1)}m over`}
                            </span>
                          </div>
                        )
                      }) : (
                        <p className="pt-1 text-xs text-zinc-500">
                          No urgent active orders in the current snapshot frame.
                        </p>
                      )}
                    </div>
                  </section>
                </div>
              </div>
            )}

            {/* TAB 04: Operational Alerts */}
            {activeTab === 'alerts' && (
              <div className="workspace-ops-frame">
                <OperationsPanel
                  preview={isPreview}
                  status={status}
                  snapshot={activePlaybackSnapshot}
                  snapshotHistory={snapshotHistory}
                  results={results}
                />
              </div>
            )}

            {/* TAB 05: Policy Comparison */}
            {activeTab === 'comparison' && (
              <div className="workspace-comparison-frame">
                <PolicyComparisonSection
                  configuration={configuration}
                  selectedPolicies={comparison.selectedPolicies}
                  status={comparison.status}
                  results={comparison.results}
                  error={comparison.error}
                  validationError={comparison.validationError}
                  isSubmitting={comparison.isSubmitting}
                  presetScenario={comparison.presetScenario}
                  benchmarkReport={comparison.benchmarkReport}
                  isBenchmarkLoading={comparison.isBenchmarkLoading}
                  benchmarkError={comparison.benchmarkError}
                  onSelectPresetScenario={comparison.setPresetScenario}
                  onRunPresetBenchmark={(scenario, seed) => void comparison.runPresetBenchmark(scenario, seed)}
                  onTogglePolicy={comparison.togglePolicy}
                  onStartComparison={() => void comparison.startComparison(configuration)}
                />
              </div>
            )}

            {/* TAB 06: Live Order Journey */}
            {activeTab === 'journey' && (
              <div className="workspace-journey-frame">
                <Suspense fallback={<div className="rounded-2xl border border-white/10 bg-[#0f0f13] p-12 text-center text-sm text-zinc-400">Loading Live Order Journey…</div>}>
                  <LiveOrderJourney />
                </Suspense>
              </div>
            )}

            <footer className="dashboard-footer border-t border-white/10 pt-6">
              <span>
                <CircleHelp size={13} />
                {isPreview
                  ? 'Initial dashboard values and panels are illustrative preview data'
                  : 'All displayed metrics, charts, and operational feeds are backend-derived'}
              </span>
              <span>SwiftOps AI <b>·</b> Operations platform</span>
            </footer>
          </main>
        </div>
      </section>
    </div>
  )
}

export default OverviewDashboard
