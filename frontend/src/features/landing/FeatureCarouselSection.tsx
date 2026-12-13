import CircularCarousel, { type CircularCarouselItem } from '@/components/CircularCarousel.jsx'
import type { WorkspaceTabId } from '@/features/landing/HeroSection'

type FeatureTabKey = 'overview' | 'setup' | 'map' | 'alerts' | 'comparison' | 'journey'

type FeatureCarouselItem = CircularCarouselItem & {
  tabId: FeatureTabKey
  title: string
  subtitle: string
  alt: string
}

const FEATURE_CAROUSEL_ITEMS: FeatureCarouselItem[] = [
  {
    tabId: 'overview',
    title: 'Overview & KPIs',
    subtitle: 'Live Fleet Telemetry',
    alt: 'SwiftOps AI Overview & KPIs telemetry dashboard',
    src: 'https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=900&q=80&auto=format&fit=crop',
  },
  {
    tabId: 'setup',
    title: 'Simulation Setup',
    subtitle: 'Scenarios A–D & Seed Control',
    alt: 'Deterministic simulation configuration controls',
    src: 'https://images.unsplash.com/photo-1518770660439-4636190af475?w=900&q=80&auto=format&fit=crop',
  },
  {
    tabId: 'map',
    title: 'Live Network Map',
    subtitle: 'H3 Heatmap & Disruption Injection',
    alt: 'Bengaluru live dark-store and H3 heatmap view',
    src: 'https://images.unsplash.com/photo-1524661135-423995f22d0b?w=900&q=80&auto=format&fit=crop',
  },
  {
    tabId: 'alerts',
    title: 'Operational Alerts',
    subtitle: 'Explainable Recovery Log',
    alt: 'Operational dispatch alerts and recovery banners',
    src: 'https://images.unsplash.com/photo-1586528116311-ad8dd3c8310d?w=900&q=80&auto=format&fit=crop',
  },
  {
    tabId: 'comparison',
    title: 'Policy Comparison',
    subtitle: 'Baseline vs. SwiftOps AI',
    alt: 'Baseline versus SwiftOps benchmark comparison charts',
    src: 'https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=900&q=80&auto=format&fit=crop',
  },
  {
    tabId: 'journey',
    title: 'Live Order Journey',
    subtitle: 'Grocery Checkout & Moving Rider',
    alt: 'End-to-end live grocery delivery journey on Bengaluru map',
    src: 'https://images.unsplash.com/photo-1542838132-92c53300491e?w=900&q=80&auto=format&fit=crop',
  },
]

type FeatureCarouselSectionProps = {
  onSelectFeature: (tab: WorkspaceTabId) => void
}

function FeatureCarouselSection({ onSelectFeature }: FeatureCarouselSectionProps) {
  const handleSelectItem = (item: FeatureCarouselItem) => {
    const mappedTab: WorkspaceTabId = item.tabId === 'setup' ? 'simulation' : item.tabId
    onSelectFeature(mappedTab)
  }

  return (
    <section
      aria-label="Explore SwiftOps AI Modules"
      className="relative overflow-hidden border-t border-red-500/15 bg-[#070709] py-20 text-zinc-100"
    >
      {/* Subtle crimson radial ambient glow behind the ring */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            'radial-gradient(ellipse 60% 55% at 50% 58%, rgba(220, 38, 38, 0.16) 0%, rgba(153, 27, 27, 0.06) 45%, rgba(7, 7, 9, 0) 75%)',
        }}
      />

      <div className="relative z-10 mx-auto max-w-[1440px] px-6 lg:px-12">
        <div className="mx-auto mb-8 max-w-2xl text-center">
          <span className="inline-flex items-center gap-2 rounded-full border border-red-500/25 bg-red-500/10 px-3.5 py-1 font-mono text-[10px] font-bold uppercase tracking-[0.18em] text-red-400">
            INTERACTIVE COMMAND MODULES
          </span>
          <h2 className="font-display mt-4 text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
            Explore the Platform
          </h2>
          <p className="mt-2.5 text-sm text-zinc-400">
            Drag to spin · Click any module to launch directly inside the workspace
          </p>
        </div>

        <div
          data-swarm-target
          className="relative mx-auto h-[420px] w-full max-w-6xl rounded-3xl border border-red-500/15 bg-[#0f0f13]/40 shadow-[0_24px_60px_-20px_rgba(220,38,38,0.22)] backdrop-blur-sm"
        >
          <CircularCarousel<FeatureCarouselItem>
            items={FEATURE_CAROUSEL_ITEMS}
            preset="cylinder"
            intro="rise"
            cardWidth={260}
            aspectRatio={0.85}
            speed={12}
            fadeColor="#070709"
            captions={true}
            pauseOnHover={true}
            focusOnClick={true}
            onItemClick={handleSelectItem}
          />
        </div>
      </div>
    </section>
  )
}

export default FeatureCarouselSection
