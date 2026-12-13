import { ArrowDown, ArrowUpRight, Command, Compass, Sparkles } from 'lucide-react'
import ShinyText from '@/components/ShinyText'
import SplitText from '@/components/SplitText'
import SwarmCursor from '@/components/SwarmCursor.jsx'
import type { SimulationViewStatus } from '@/hooks/useSimulation'

export type WorkspaceTabId =
  | 'overview'
  | 'simulation'
  | 'map'
  | 'alerts'
  | 'comparison'
  | 'journey'

type HeroSectionProps = {
  simulationStatus: SimulationViewStatus
  onLaunchWorkspace: (tab?: WorkspaceTabId) => void
}

const HERO_AERIAL_HIGHWAY_URL =
  'https://images.unsplash.com/photo-1519501025264-65ba15a82390?auto=format&fit=crop&w=2000&q=80'

const STATUS_DISPLAY: Record<SimulationViewStatus, { label: string; dotClass: string }> = {
  idle: { label: 'Live Digital Twin • Bengaluru Network', dotClass: 'bg-emerald-400 shadow-[0_0_10px_rgba(52,211,153,0.85)]' },
  queued: { label: 'Simulation Queued • Bengaluru Network', dotClass: 'bg-amber-400 shadow-[0_0_10px_rgba(251,191,36,0.85)]' },
  running: { label: 'Simulation Running • Bengaluru Network', dotClass: 'bg-amber-400 animate-pulse shadow-[0_0_10px_rgba(251,191,36,0.9)]' },
  completed: { label: 'Simulation Complete • Bengaluru Network', dotClass: 'bg-emerald-400 shadow-[0_0_10px_rgba(52,211,153,0.85)]' },
  failed: { label: 'Simulation Attention Required', dotClass: 'bg-rose-400 shadow-[0_0_10px_rgba(251,113,133,0.85)]' },
}

function HeroSection({ simulationStatus, onLaunchWorkspace }: HeroSectionProps) {
  const statusMeta = STATUS_DISPLAY[simulationStatus]

  return (
    <section className="relative min-h-screen w-full overflow-hidden bg-[#070709] text-zinc-100">
      <SwarmCursor
        className="min-h-screen w-full"
        count={900}
        size={2.4}
        color="#e4e4e7"
        accentColor="#ef4444"
        spread={100}
        swirl={0.65}
        idle="roam"
        clickEffect="burst"
        targets="a, button, [data-swarm-target]"
      >
        {/* Background aerial highway layer with radial fade into #070709 */}
        <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
          <img
            src={HERO_AERIAL_HIGHWAY_URL}
            alt=""
            className="h-full w-full object-cover object-center opacity-20 grayscale contrast-125"
            onError={(event) => {
              event.currentTarget.style.display = 'none'
            }}
          />
          <div
            className="absolute inset-0"
            style={{
              background:
                'radial-gradient(ellipse 75% 58% at 50% 42%, rgba(220, 38, 38, 0.16) 0%, rgba(7, 7, 9, 0.76) 55%, #070709 100%)',
            }}
          />
          <div className="absolute inset-x-0 bottom-0 h-48 bg-gradient-to-t from-[#070709] via-[#070709]/85 to-transparent" />
        </div>

        {/* Content layer */}
        <div className="relative z-10 mx-auto flex min-h-screen max-w-[1440px] flex-col justify-between px-6 pb-10 pt-6 lg:px-12">
          {/* Top floating glass navbar */}
          <header className="mx-auto flex w-full max-w-6xl items-center justify-between rounded-full border border-red-500/20 bg-[#0f0f13]/75 px-4 py-2.5 shadow-[0_16px_40px_-16px_rgba(0,0,0,0.9)] backdrop-blur-md sm:px-6">
            <a
              href="#workspace"
              onClick={(event) => {
                event.preventDefault()
                onLaunchWorkspace('overview')
              }}
              className="flex items-center gap-2.5 text-sm font-semibold tracking-tight text-white"
            >
              <span className="grid h-8 w-8 place-items-center rounded-full bg-gradient-to-br from-red-600 to-rose-500 text-white shadow-[0_0_20px_rgba(220,38,38,0.5)]">
                <Command size={16} strokeWidth={2.2} />
              </span>
              <span className="text-[15px] font-bold tracking-tight">
                swiftops <span className="font-mono text-xs font-semibold text-red-400">AI</span>
              </span>
            </a>

            <nav className="hidden items-center gap-8 text-sm font-medium text-zinc-300 md:flex" aria-label="Hero navigation">
              <button
                type="button"
                onClick={() => onLaunchWorkspace('overview')}
                className="cursor-pointer transition-colors hover:text-white"
              >
                Overview
              </button>
              <button
                type="button"
                onClick={() => onLaunchWorkspace('simulation')}
                className="cursor-pointer transition-colors hover:text-white"
              >
                Simulation
              </button>
              <button
                type="button"
                onClick={() => onLaunchWorkspace('map')}
                className="cursor-pointer transition-colors hover:text-white"
              >
                Live Map
              </button>
            </nav>

            <button
              type="button"
              onClick={() => onLaunchWorkspace('overview')}
              className="inline-flex cursor-pointer items-center gap-2 rounded-full bg-red-600 px-4 py-2 text-xs font-semibold text-white shadow-[0_8px_24px_-6px_rgba(220,38,38,0.7)] transition-all hover:-translate-y-0.5 hover:bg-red-500 sm:px-5 sm:text-sm"
            >
              Launch Workspace
              <ArrowUpRight size={15} />
            </button>
          </header>

          {/* Center editorial hero content */}
          <div className="mx-auto my-auto flex max-w-4xl flex-col items-center py-20 text-center">
            <div
              data-swarm-target
              className="mb-9 inline-flex items-center gap-2.5 rounded-full border border-red-500/25 bg-[#0f0f13]/85 px-4 py-1.5 text-xs font-medium tracking-wide shadow-[0_0_24px_-8px_rgba(220,38,38,0.45)] backdrop-blur-md"
            >
              <span className={`h-2 w-2 rounded-full ${statusMeta.dotClass}`} />
              <ShinyText
                text={statusMeta.label}
                color="#e4e4e7"
                shineColor="#ef4444"
                speed={2.8}
                shineWidth={35}
                glow={0.35}
              />
            </div>

            <SplitText
              text="AI that runs last-mile logistics."
              tag="h1"
              splitType="words, chars"
              effect="rise"
              delay={28}
              duration={0.95}
              trigger="load"
              className="font-display justify-center text-center text-4xl font-extrabold tracking-tight text-zinc-50 leading-[1.03] sm:text-6xl lg:text-[74px]"
            />

            <p className="mt-8 max-w-2xl text-base leading-relaxed text-zinc-400 sm:text-lg">
              Orchestrate{' '}
              <ShinyText
                text="dark-store inventory, dynamic rider dispatch, and disruption recovery"
                color="#e4e4e7"
                shineColor="#f87171"
                speed={3.4}
                shineWidth={32}
                className="font-medium"
              />{' '}
              inside a deterministic SimPy digital twin—built for precision urban fulfilment.
            </p>

            <div className="mt-12 flex flex-wrap items-center justify-center gap-4">
              <button
                type="button"
                onClick={() => onLaunchWorkspace('simulation')}
                className="inline-flex cursor-pointer items-center gap-2.5 rounded-full bg-red-600 px-7 py-3.5 text-sm font-semibold text-white shadow-[0_12px_32px_-8px_rgba(220,38,38,0.72)] transition-all hover:-translate-y-0.5 hover:bg-red-500"
              >
                <Sparkles size={16} />
                Start Simulation
              </button>
              <button
                type="button"
                onClick={() => onLaunchWorkspace('map')}
                className="inline-flex cursor-pointer items-center gap-2.5 rounded-full border border-red-500/25 bg-[#0f0f13]/75 px-7 py-3.5 text-sm font-semibold text-zinc-100 backdrop-blur-md transition-all hover:-translate-y-0.5 hover:border-red-500/45 hover:bg-red-500/10"
              >
                <Compass size={16} className="text-red-400" />
                Explore Fleet
              </button>
            </div>
          </div>

          {/* Scroll-down indicator */}
          <div className="flex justify-center">
            <button
              type="button"
              onClick={() => onLaunchWorkspace('overview')}
              className="group inline-flex cursor-pointer flex-col items-center gap-2 text-[11px] font-medium uppercase tracking-[0.2em] text-slate-400 transition-colors hover:text-slate-200"
            >
              <span>Scroll to Command Workspace</span>
              <span className="grid h-8 w-8 place-items-center rounded-full border border-white/10 bg-white/[0.03] transition-transform group-hover:translate-y-0.5">
                <ArrowDown size={14} className="animate-bounce" />
              </span>
            </button>
          </div>
        </div>
      </SwarmCursor>
    </section>
  )
}

export default HeroSection
