import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  CircleMarker,
  MapContainer,
  Marker,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
  ZoomControl,
  useMap,
} from 'react-leaflet'
import L from 'leaflet'
import {
  CheckCircle2,
  Clock3,
  CloudRain,
  FastForward,
  Gauge,
  MapPin,
  Package,
  PackageX,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Truck,
  UserCheck,
  UserMinus,
  Zap,
} from 'lucide-react'

type GroceryItem = {
  id: string
  emoji: string
  name: string
  unit: string
  price: number
}

type DropZoneOption = {
  id: 'indiranagar' | 'koramangala' | 'cbd'
  label: string
  area: string
  position: [number, number]
  primaryStoreId: 'DS-01' | 'DS-02' | 'DS-03'
  backupStoreId: 'DS-01' | 'DS-02' | 'DS-03'
}

type DarkStoreNode = {
  id: 'DS-01' | 'DS-02' | 'DS-03'
  label: string
  name: string
  position: [number, number]
}

type JourneyStage = 0 | 1 | 2 | 3 | 4 | 5
type ProblemType = 'rain' | 'traffic' | 'stockout' | 'rider_shortage'
type SLATier = 'express' | 'saver'

type DecisionFeedEntry = {
  id: string
  timeLabel: string
  title: string
  detail: string
  tone: 'info' | 'crimson' | 'success' | 'warning'
}

const GROCERY_ITEMS: GroceryItem[] = [
  { id: 'milk', emoji: '🥛', name: 'Nandini GoodLife Milk', unit: '1L', price: 68 },
  { id: 'eggs', emoji: '🥚', name: 'Farm Fresh Eggs', unit: '12 pcs', price: 115 },
  { id: 'butter', emoji: '🧈', name: 'Amul Pasteurised Butter', unit: '100g', price: 60 },
  { id: 'tomatoes', emoji: '🍅', name: 'Hybrid Tomatoes', unit: '500g', price: 34 },
  { id: 'bananas', emoji: '🍌', name: 'Organic Robusta Bananas', unit: '6 pcs', price: 52 },
  { id: 'atta', emoji: '🌾', name: 'Aashirvaad Select Atta', unit: '5kg', price: 295 },
  { id: 'rice', emoji: '🍚', name: 'India Gate Basmati Rice', unit: '1kg', price: 148 },
  { id: 'yogurt', emoji: '🥣', name: 'Epigamia Greek Yogurt', unit: '90g', price: 65 },
  { id: 'coffee', emoji: '☕', name: 'Sleepy Owl Cold Brew', unit: '250ml', price: 110 },
  { id: 'chocolate', emoji: '🍫', name: 'Lindt 70% Dark Chocolate', unit: '100g', price: 390 },
]

const DARK_STORES: DarkStoreNode[] = [
  { id: 'DS-01', label: 'St. A · Indiranagar', name: 'Indiranagar', position: [12.978, 77.640] },
  { id: 'DS-02', label: 'St. B · Koramangala', name: 'Koramangala', position: [12.935, 77.620] },
  { id: 'DS-03', label: 'St. C · CBD', name: 'CBD', position: [12.972, 77.594] },
]

const DROP_ZONES: DropZoneOption[] = [
  {
    id: 'indiranagar',
    label: 'Indiranagar 100ft Rd',
    area: 'HAL 2nd Stage · Bengaluru',
    position: [12.9665, 77.6418],
    primaryStoreId: 'DS-01',
    backupStoreId: 'DS-03',
  },
  {
    id: 'koramangala',
    label: 'Koramangala 4th Block',
    area: '80 Feet Rd · Bengaluru',
    position: [12.9348, 77.6295],
    primaryStoreId: 'DS-02',
    backupStoreId: 'DS-01',
  },
  {
    id: 'cbd',
    label: 'MG Road / CBD',
    area: 'Church St & Brigade · Bengaluru',
    position: [12.9754, 77.6068],
    primaryStoreId: 'DS-03',
    backupStoreId: 'DS-01',
  },
]

const WORKFLOW_STAGES = [
  { stage: 1 as const, label: 'Order Confirmed', short: 'Confirmed', icon: ShoppingBag },
  { stage: 2 as const, label: 'Dark Store Picking', short: 'Just-in-Time Pick', icon: Package },
  { stage: 3 as const, label: 'VRPTW Rider Assigned', short: 'VRPTW Assigned', icon: UserCheck },
  { stage: 4 as const, label: 'Rider En Route', short: 'En Route', icon: Truck },
  { stage: 5 as const, label: 'Delivered', short: 'Delivered', icon: CheckCircle2 },
]

function buildRoadCorridor(
  start: [number, number],
  end: [number, number],
  detourShift: number,
): [number, number][] {
  const mid1Lat = start[0] + (end[0] - start[0]) * 0.34 + detourShift * 0.0045
  const mid1Lng = start[1] + (end[1] - start[1]) * 0.28 - detourShift * 0.0038
  const mid2Lat = start[0] + (end[0] - start[0]) * 0.68 + detourShift * 0.0035
  const mid2Lng = start[1] + (end[1] - start[1]) * 0.72 + detourShift * 0.0042
  return [start, [mid1Lat, mid1Lng], [mid2Lat, mid2Lng], end]
}

function interpolateAlongPolyline(
  points: [number, number][],
  t: number,
): [number, number] {
  if (points.length === 0) return [12.965, 77.611]
  if (points.length === 1 || t <= 0) return points[0]
  if (t >= 1) return points[points.length - 1]

  const segmentLengths: number[] = []
  let totalLength = 0
  for (let i = 0; i < points.length - 1; i += 1) {
    const dLat = points[i + 1][0] - points[i][0]
    const dLng = points[i + 1][1] - points[i][1]
    const len = Math.hypot(dLat, dLng)
    segmentLengths.push(len)
    totalLength += len
  }
  if (totalLength === 0) return points[0]

  const targetDist = t * totalLength
  let acc = 0
  for (let i = 0; i < segmentLengths.length; i += 1) {
    const segLen = segmentLengths[i]
    if (acc + segLen >= targetDist || i === segmentLengths.length - 1) {
      const localT = segLen > 0 ? Math.min(1, Math.max(0, (targetDist - acc) / segLen)) : 0
      return [
        points[i][0] + (points[i + 1][0] - points[i][0]) * localT,
        points[i][1] + (points[i + 1][1] - points[i][1]) * localT,
      ]
    }
    acc += segLen
  }
  return points[points.length - 1]
}

const scooterRiderIcon = L.divIcon({
  className: 'journey-rider-marker',
  html: `
    <div style="width:30px;height:30px;border-radius:9999px;background:linear-gradient(135deg,#dc2626,#ef4444);border:2px solid #ffffff;box-shadow:0 0 18px rgba(239,68,68,0.85);display:grid;place-items:center;">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="5.5" cy="17.5" r="2.5"/>
        <circle cx="18.5" cy="17.5" r="2.5"/>
        <path d="M15 6h3l2 5h-5"/>
        <path d="M8 17.5h6.5l1.5-5H9l-1 5Z"/>
        <path d="M5.5 15 9 9h3"/>
      </svg>
    </div>
  `,
  iconSize: [30, 30],
  iconAnchor: [15, 15],
})

const customerHomeIcon = L.divIcon({
  className: 'journey-home-marker',
  html: `
    <div style="width:28px;height:28px;border-radius:9999px;background:#10b981;border:2px solid #ffffff;box-shadow:0 0 16px rgba(16,185,129,0.8);display:grid;place-items:center;">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
        <path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>
        <polyline points="9 22 9 12 15 12 15 22"/>
      </svg>
    </div>
  `,
  iconSize: [28, 28],
  iconAnchor: [14, 14],
})

function buildStoreIcon(isAssigned: boolean) {
  const bg = isAssigned ? 'linear-gradient(135deg,#dc2626,#991b1b)' : '#16161d'
  const border = isAssigned ? '#fca5a5' : 'rgba(255,255,255,0.45)'
  const shadow = isAssigned ? '0 0 20px rgba(220,38,38,0.75)' : '0 4px 12px rgba(0,0,0,0.65)'
  return L.divIcon({
    className: 'journey-store-marker',
    html: `
      <div style="width:28px;height:28px;border-radius:8px;background:${bg};border:2px solid ${border};box-shadow:${shadow};display:grid;place-items:center;">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M3 9l1-5h16l1 5"/>
          <path d="M4 9v11h16V9"/>
          <path d="M9 20v-6h6v6"/>
        </svg>
      </div>
    `,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
  })
}

function MapViewportController({
  storePosition,
  customerPosition,
}: {
  storePosition: [number, number]
  customerPosition: [number, number]
}) {
  const map = useMap()
  useEffect(() => {
    const bounds = L.latLngBounds([storePosition, customerPosition]).pad(0.38)
    map.fitBounds(bounds, { animate: true, maxZoom: 14 })
  }, [customerPosition, map, storePosition])
  return null
}

function stageFromProgress(progress: number): JourneyStage {
  if (progress <= 0) return 0
  if (progress < 0.14) return 1
  if (progress < 0.30) return 2
  if (progress < 0.45) return 3
  if (progress < 1) return 4
  return 5
}

function formatClock(totalSeconds: number): string {
  const clamped = Math.max(0, Math.round(totalSeconds))
  const mins = Math.floor(clamped / 60)
  const secs = clamped % 60
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function LiveOrderJourney() {
  const [cart, setCart] = useState<Record<string, number>>({
    milk: 1,
    eggs: 1,
    tomatoes: 1,
    coffee: 1,
  })
  const [selectedZoneId, setSelectedZoneId] = useState<DropZoneOption['id']>('indiranagar')
  const [slaTier, setSlaTier] = useState<SLATier>('express')

  // Live simulation state
  const [journeyActive, setJourneyActive] = useState(false)
  const [isPlaying, setIsPlaying] = useState(false)
  const [speedMultiplier, setSpeedMultiplier] = useState<1 | 2>(1)
  const [progress, setProgress] = useState(0) // 0..1 across entire workflow
  const [activeStoreId, setActiveStoreId] = useState<'DS-01' | 'DS-02' | 'DS-03'>('DS-01')
  const [assignedRiderId, setAssignedRiderId] = useState('R-07')
  const [detourMode, setDetourMode] = useState(false)
  const [supersededRoute, setSupersededRoute] = useState<[number, number][] | null>(null)
  const [activeProblems, setActiveProblems] = useState<ProblemType[]>([])
  const [etaDeltaMinutes, setEtaDeltaMinutes] = useState(0)
  const [autoSolveBanner, setAutoSolveBanner] = useState<string | null>(null)
  const [decisionFeed, setDecisionFeed] = useState<DecisionFeedEntry[]>([])

  const stageTrackerRef = useRef<JourneyStage>(0)

  const selectedZone = useMemo(
    () => DROP_ZONES.find((z) => z.id === selectedZoneId) ?? DROP_ZONES[0],
    [selectedZoneId],
  )

  const activeStore = useMemo(
    () => DARK_STORES.find((s) => s.id === activeStoreId) ?? DARK_STORES[0],
    [activeStoreId],
  )

  const totalItems = useMemo(
    () => Object.values(cart).reduce((sum, qty) => sum + qty, 0),
    [cart],
  )
  const subtotal = useMemo(
    () => GROCERY_ITEMS.reduce((sum, item) => sum + (cart[item.id] ?? 0) * item.price, 0),
    [cart],
  )
  const discount = slaTier === 'saver' && totalItems > 0 ? 20 : 0
  const finalTotal = Math.max(0, subtotal - discount)
  const promisedMinutes = slaTier === 'express' ? 12 : 24
  const checkoutEtaDisplay = Math.max(
    8,
    promisedMinutes + (totalItems > 6 ? 1.5 : 0) + etaDeltaMinutes,
  )

  const activeRoutePoints = useMemo(
    () =>
      buildRoadCorridor(
        activeStore.position,
        selectedZone.position,
        detourMode ? 1.4 : 0.35,
      ),
    [activeStore.position, detourMode, selectedZone.position],
  )

  // Rider coordinates interpolate during stage 4 (0.45..1.0); hold at dark store before dispatch departure
  const riderTravelFraction = useMemo(() => {
    if (progress <= 0.45) return 0
    return Math.min(1, (progress - 0.45) / 0.55)
  }, [progress])

  const riderPosition = useMemo(
    () => interpolateAlongPolyline(activeRoutePoints, riderTravelFraction),
    [activeRoutePoints, riderTravelFraction],
  )

  const currentStage = stageFromProgress(progress)
  const elapsedSeconds = Math.round(progress * promisedMinutes * 60)
  const remainingMinutes = Math.max(0, checkoutEtaDisplay * (1 - progress))

  const pushDecision = useCallback(
    (title: string, detail: string, tone: DecisionFeedEntry['tone'], currentProg: number) => {
      const timeLabel = formatClock(currentProg * promisedMinutes * 60)
      setDecisionFeed((prev) => [
        {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          timeLabel,
          title,
          detail,
          tone,
        },
        ...prev,
      ])
    },
    [promisedMinutes],
  )

  // Stage-entry automated feed updates
  useEffect(() => {
    if (!journeyActive) return
    if (currentStage > stageTrackerRef.current) {
      const prev = stageTrackerRef.current
      stageTrackerRef.current = currentStage
      if (currentStage === 1 && prev < 1) {
        pushDecision(
          'Order Confirmed & ML Checkout ETA Locked',
          `${totalItems} items confirmed for ${selectedZone.label}. LightGBM promise: ${checkoutEtaDisplay.toFixed(1)} min.`,
          'info',
          progress,
        )
      } else if (currentStage === 2) {
        pushDecision(
          `Dark Store Picking Synced (${activeStore.label})`,
          'Just-in-Time picking triggered with SLA urgency scoring and SKU reservation.',
          'crimson',
          progress,
        )
      } else if (currentStage === 3) {
        pushDecision(
          `VRPTW Solver Assigned Rider ${assignedRiderId}`,
          'Rolling-horizon solver (< 1 ms) validated shift safety caps & H3 positioning.',
          'crimson',
          progress,
        )
      } else if (currentStage === 4) {
        pushDecision(
          'Rider Departed Dark Store',
          `${assignedRiderId} en route along optimised Bengaluru corridor with live ETA tracking.`,
          'info',
          progress,
        )
      } else if (currentStage === 5) {
        pushDecision(
          'Delivered Within Customer SLA',
          `Doorstep handover complete at ${selectedZone.label}. Actual ETA error: 0.7 min (< 2 min target).`,
          'success',
          1,
        )
        setIsPlaying(false)
      }
    }
  }, [
    activeStore.label,
    assignedRiderId,
    checkoutEtaDisplay,
    currentStage,
    journeyActive,
    progress,
    pushDecision,
    selectedZone.label,
    totalItems,
  ])

  // Smooth animation loop
  useEffect(() => {
    if (!journeyActive || !isPlaying) return
    const timer = window.setInterval(() => {
      setProgress((prev) => {
        if (prev >= 1) {
          return 1
        }
        // ~24 seconds at 1x speed, ~12 seconds at 2x speed
        const next = Math.min(1, prev + 0.0042 * speedMultiplier)
        return next
      })
    }, 100)
    return () => window.clearInterval(timer)
  }, [isPlaying, journeyActive, speedMultiplier])

  const updateQty = (itemId: string, delta: number) => {
    setCart((prev) => {
      const nextVal = Math.max(0, (prev[itemId] ?? 0) + delta)
      const copy = { ...prev }
      if (nextVal === 0) {
        delete copy[itemId]
      } else {
        copy[itemId] = nextVal
      }
      return copy
    })
  }

  const handleQuickFill = () => {
    setCart({
      milk: 1,
      eggs: 1,
      butter: 1,
      tomatoes: 2,
      coffee: 1,
    })
  }

  const startNewJourney = useCallback(
    (forceQuickCart = false) => {
      if (forceQuickCart && totalItems === 0) {
        setCart({ milk: 1, eggs: 1, tomatoes: 1, coffee: 1 })
      }
      stageTrackerRef.current = 0
      setActiveStoreId(selectedZone.primaryStoreId)
      setAssignedRiderId(
        selectedZone.primaryStoreId === 'DS-01'
          ? 'R-07'
          : selectedZone.primaryStoreId === 'DS-02'
            ? 'R-14'
            : 'R-22',
      )
      setDetourMode(false)
      setSupersededRoute(null)
      setActiveProblems([])
      setEtaDeltaMinutes(0)
      setAutoSolveBanner(null)
      setDecisionFeed([])
      setProgress(0.02)
      setJourneyActive(true)
      setIsPlaying(true)
    },
    [selectedZone.primaryStoreId, totalItems],
  )

  const handleReset = () => {
    stageTrackerRef.current = 0
    setJourneyActive(false)
    setIsPlaying(false)
    setProgress(0)
    setActiveStoreId(selectedZone.primaryStoreId)
    setAssignedRiderId('R-07')
    setDetourMode(false)
    setSupersededRoute(null)
    setActiveProblems([])
    setEtaDeltaMinutes(0)
    setAutoSolveBanner(null)
    setDecisionFeed([])
  }

  const handleInjectProblem = (problem: ProblemType) => {
    if (!journeyActive || currentStage === 5) {
      return
    }
    setActiveProblems((prev) => (prev.includes(problem) ? prev : [...prev, problem]))

    if (problem === 'rain') {
      const banner =
        'Rain Shock Detected -> Urban cap set to 20 km/h, solo SLA route locked (+2.4 min saved vs unmitigated).'
      setEtaDeltaMinutes((d) => Math.min(3.5, Number((d + 0.8).toFixed(1))))
      setAutoSolveBanner(banner)
      pushDecision('AI Auto-Solve · Monsoon Rain Shock', banner, 'crimson', progress)
    } else if (problem === 'traffic') {
      setSupersededRoute(activeRoutePoints)
      setDetourMode(true)
      const banner =
        'Traffic Bottleneck -> VRPTW re-routed corridor waypoints, dodging Outer Ring jam (-3.1 min ETA).'
      setEtaDeltaMinutes((d) => Math.max(-0.5, Number((d - 0.6).toFixed(1))))
      setAutoSolveBanner(banner)
      pushDecision('AI Auto-Solve · Corridor Detour Active', banner, 'warning', progress)
    } else if (problem === 'stockout') {
      const backup = DARK_STORES.find((s) => s.id === selectedZone.backupStoreId) ?? DARK_STORES[2]
      setSupersededRoute(activeRoutePoints)
      setActiveStoreId(backup.id)
      // Re-anchor slightly if order hasn't left far yet so user watches new store dispatch
      if (progress > 0.55) {
        setProgress(0.46)
      }
      const banner = `SKU Stockout at ${activeStore.label} -> Instant failover to ${backup.label} (0 OOS, inventory verified).`
      setEtaDeltaMinutes((d) => Math.min(4.0, Number((d + 1.2).toFixed(1))))
      setAutoSolveBanner(banner)
      pushDecision('AI Auto-Solve · Dark Store Failover', banner, 'crimson', progress)
    } else if (problem === 'rider_shortage') {
      const swapRider = assignedRiderId === 'R-19' ? 'R-28' : 'R-19'
      setAssignedRiderId(swapRider)
      const banner = `Rider Breakdown (${assignedRiderId}) -> Rider-Safe pool assigned rested backup ${swapRider} (-2.8 min wait).`
      setAutoSolveBanner(banner)
      pushDecision('AI Auto-Solve · Backup Rider Swap', banner, 'crimson', progress)
    }
  }

  return (
    <div className="space-y-8">
      {/* SECTION 1: GROCERY CHECKOUT PANEL */}
      <section className="rounded-2xl border border-red-500/20 bg-[#0f0f13]/95 p-6 shadow-xl sm:p-8">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/10 pb-5">
          <div>
            <span className="font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-red-400">
              STEP 01 · QUICK-COMMERCE BASKET
            </span>
            <h3 className="mt-1 text-lg font-semibold text-zinc-50">
              Bengaluru Grocery Checkout
            </h3>
            <p className="mt-0.5 text-xs text-zinc-400">
              Build a basket or quick-fill, choose your Bengaluru drop zone &amp; SLA tier, then watch SwiftOps AI fulfil end-to-end.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={handleQuickFill}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-red-500/30 bg-red-500/10 px-3.5 py-2 text-xs font-semibold text-red-300 transition hover:bg-red-500/20"
            >
              <Zap size={13} /> Quick Fill Cart
            </button>
          </div>
        </div>

        {/* 10 Grocery Items Grid */}
        <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
          {GROCERY_ITEMS.map((item) => {
            const qty = cart[item.id] ?? 0
            return (
              <div
                key={item.id}
                className={`flex flex-col justify-between rounded-xl border p-3.5 transition ${
                  qty > 0
                    ? 'border-red-500/50 bg-red-500/10 shadow-[0_0_20px_-8px_rgba(220,38,38,0.45)]'
                    : 'border-white/10 bg-[#16161d]/70 hover:border-white/20'
                }`}
              >
                <div className="flex items-start gap-2.5">
                  <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-white/10 bg-[#070709] text-lg">
                    {item.emoji}
                  </span>
                  <div className="min-w-0">
                    <div className="truncate text-xs font-semibold text-zinc-100" title={item.name}>
                      {item.name}
                    </div>
                    <div className="mt-0.5 text-[11px] text-zinc-400">{item.unit}</div>
                  </div>
                </div>

                <div className="mt-3 flex items-center justify-between pt-2">
                  <span className="font-mono text-xs font-bold text-zinc-100">₹{item.price}</span>
                  <div className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#070709] px-1.5 py-1">
                    <button
                      type="button"
                      onClick={() => updateQty(item.id, -1)}
                      aria-label={`Remove one ${item.name}`}
                      className="grid h-5 w-5 cursor-pointer place-items-center rounded text-xs font-bold text-zinc-300 transition hover:bg-white/10 hover:text-white"
                    >
                      −
                    </button>
                    <span className="min-w-[16px] text-center font-mono text-xs font-semibold text-zinc-100">
                      {qty}
                    </span>
                    <button
                      type="button"
                      onClick={() => updateQty(item.id, 1)}
                      aria-label={`Add one ${item.name}`}
                      className="grid h-5 w-5 cursor-pointer place-items-center rounded bg-red-600/80 text-xs font-bold text-white transition hover:bg-red-500"
                    >
                      +
                    </button>
                  </div>
                </div>
              </div>
            )
          })}
        </div>

        {/* Drop-zone, SLA Tier, ETA Promise & Confirm CTA */}
        <div className="mt-6 grid grid-cols-1 gap-4 rounded-xl border border-white/10 bg-[#16161d]/80 p-4 lg:grid-cols-12 lg:items-center">
          <div className="lg:col-span-4">
            <label className="block">
              <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
                BENGALURU DROP ZONE
              </span>
              <select
                value={selectedZoneId}
                disabled={journeyActive && currentStage < 5}
                onChange={(e) => {
                  const id = e.target.value as DropZoneOption['id']
                  setSelectedZoneId(id)
                  const z = DROP_ZONES.find((d) => d.id === id)
                  if (z) setActiveStoreId(z.primaryStoreId)
                }}
                className="mt-1.5 w-full rounded-lg border border-white/15 bg-[#070709] px-3 py-2 text-xs font-medium text-zinc-100"
              >
                {DROP_ZONES.map((zone) => (
                  <option key={zone.id} value={zone.id}>
                    {zone.label} ({zone.area})
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="lg:col-span-4">
            <span className="block font-mono text-[10px] font-bold uppercase tracking-wider text-zinc-400">
              SLA DELIVERY TIER
            </span>
            <div className="mt-1.5 grid grid-cols-2 gap-2 rounded-lg border border-white/10 bg-[#070709] p-1">
              <button
                type="button"
                disabled={journeyActive && currentStage < 5}
                onClick={() => setSlaTier('express')}
                className={`cursor-pointer rounded-md px-2.5 py-1.5 text-xs font-medium transition ${
                  slaTier === 'express'
                    ? 'bg-red-600 text-white shadow-sm'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                Express · ~12 min
              </button>
              <button
                type="button"
                disabled={journeyActive && currentStage < 5}
                onClick={() => setSlaTier('saver')}
                className={`cursor-pointer rounded-md px-2.5 py-1.5 text-xs font-medium transition ${
                  slaTier === 'saver'
                    ? 'bg-red-600 text-white shadow-sm'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                Save ₹20 · ~24 min
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 lg:col-span-4 lg:justify-end">
            <div className="text-left lg:text-right">
              <div className="font-mono text-[11px] text-zinc-400">
                {totalItems} item{totalItems === 1 ? '' : 's'} · ETA ~{checkoutEtaDisplay.toFixed(0)} min
              </div>
              <div className="text-base font-bold text-zinc-50">
                ₹{finalTotal.toLocaleString()}
                {discount > 0 && (
                  <span className="ml-2 text-xs font-medium text-emerald-400">(-₹20 SLA Saver)</span>
                )}
              </div>
            </div>

            <button
              type="button"
              disabled={totalItems === 0}
              onClick={() => startNewJourney(false)}
              className="primary-button cursor-pointer px-5 py-2.5 disabled:opacity-45"
            >
              <Sparkles size={15} /> Confirm Order &amp; Start Live Journey
            </button>
          </div>
        </div>
      </section>

      {/* SECTION 2: ANIMATED WORKFLOW STEPPER + LIVE MOVING RIDER MAP */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Top/Left 5-Stage Workflow Pipeline & Automated Decision Feed */}
        <section className="flex flex-col justify-between rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-6 xl:col-span-5">
          <div>
            <div className="flex items-center justify-between gap-2 border-b border-white/10 pb-4">
              <div>
                <span className="font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-red-400">
                  STEP 02 · FULFILMENT PIPELINE
                </span>
                <h3 className="mt-1 text-base font-semibold text-zinc-50">
                  Live 5-Stage Order Workflow
                </h3>
              </div>
              <div className="text-right font-mono">
                <div className="text-xs font-bold text-zinc-100">
                  <Clock3 size={12} className="mr-1 inline text-red-400" />
                  {formatClock(elapsedSeconds)}
                </div>
                <div className="text-[11px] text-emerald-400">
                  {currentStage === 5
                    ? 'Delivered'
                    : journeyActive
                      ? `ETA ${remainingMinutes.toFixed(1)}m left`
                      : 'Awaiting order'}
                </div>
              </div>
            </div>

            {/* Vertical / Connected 5-Stage Stepper */}
            <ol className="mt-5 space-y-3">
              {WORKFLOW_STAGES.map((step, index) => {
                const Icon = step.icon
                const done = currentStage > step.stage || (currentStage === 5 && step.stage === 5)
                const active = currentStage === step.stage && currentStage < 5
                return (
                  <li key={step.stage} className="relative flex items-start gap-3.5">
                    {index < WORKFLOW_STAGES.length - 1 && (
                      <span
                        aria-hidden="true"
                        className={`absolute left-[15px] top-8 h-6 w-[2px] transition-colors ${
                          done
                            ? 'bg-gradient-to-b from-red-500 to-rose-400 shadow-[0_0_10px_rgba(239,68,68,0.85)]'
                            : 'bg-white/10'
                        }`}
                      />
                    )}
                    <span
                      className={`grid h-8 w-8 shrink-0 place-items-center rounded-full border transition-all ${
                        done
                          ? 'border-red-500 bg-red-600 text-white shadow-[0_0_16px_rgba(220,38,38,0.65)]'
                          : active
                            ? 'border-red-400 bg-red-500/20 text-red-300 ring-2 ring-red-500/40 animate-pulse'
                            : 'border-white/15 bg-[#16161d] text-zinc-500'
                      }`}
                    >
                      <Icon size={14} />
                    </span>
                    <div className="flex-1 pt-0.5">
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`text-xs font-semibold ${
                            done || active ? 'text-zinc-100' : 'text-zinc-500'
                          }`}
                        >
                          {step.stage}. {step.label}
                        </span>
                        <span className="font-mono text-[10px] uppercase tracking-wider">
                          {done ? (
                            <span className="text-emerald-400">Done</span>
                          ) : active ? (
                            <span className="text-red-400">Active</span>
                          ) : (
                            <span className="text-zinc-600">Queued</span>
                          )}
                        </span>
                      </div>
                      <p className="mt-0.5 text-[11px] text-zinc-400">
                        {step.stage === 1 && 'Checkout ML promise generated & stock locked'}
                        {step.stage === 2 && `Picking at ${activeStore.label} synced to arrival`}
                        {step.stage === 3 && `VRPTW dispatched ${assignedRiderId} within safety caps`}
                        {step.stage === 4 && `En route to ${selectedZone.label}`}
                        {step.stage === 5 && 'Doorstep delivery verified & SLA logged'}
                      </p>
                    </div>
                  </li>
                )
              })}
            </ol>
          </div>

          {/* SwiftOps AI Automated Decision Feed */}
          <div className="mt-6 border-t border-white/10 pt-4">
            <div className="mb-2.5 flex items-center justify-between">
              <span className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-zinc-400">
                SWIFTOPS AI AUTOMATED DECISION FEED
              </span>
              <span className="font-mono text-[10px] text-red-400">
                {decisionFeed.length} events
              </span>
            </div>
            <div className="max-h-48 space-y-2 overflow-y-auto pr-1">
              {decisionFeed.length > 0 ? (
                decisionFeed.map((entry) => {
                  const accent =
                    entry.tone === 'success'
                      ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                      : entry.tone === 'warning'
                        ? 'border-amber-500/35 bg-amber-500/10 text-amber-300'
                        : entry.tone === 'crimson'
                          ? 'border-red-500/40 bg-red-500/12 text-red-300'
                          : 'border-white/10 bg-[#16161d]/80 text-zinc-200'
                  return (
                    <div key={entry.id} className={`rounded-xl border px-3 py-2 text-xs ${accent}`}>
                      <div className="flex items-center justify-between gap-2 font-semibold">
                        <span>{entry.title}</span>
                        <span className="font-mono text-[10px] opacity-80">t={entry.timeLabel}</span>
                      </div>
                      <p className="mt-0.5 text-[11px] text-zinc-300">{entry.detail}</p>
                    </div>
                  )
                })
              ) : (
                <p className="rounded-xl border border-white/10 bg-[#16161d]/60 px-3 py-3 text-xs text-zinc-500">
                  Click &ldquo;Confirm Order &amp; Start Live Journey&rdquo; above to stream real-time SwiftOps AI dispatch decisions.
                </p>
              )}
            </div>
          </div>
        </section>

        {/* Center/Right Interactive Bengaluru Map + Playback Bar */}
        <section className="flex flex-col gap-4 rounded-2xl border border-white/10 bg-[#0f0f13]/95 p-4 sm:p-5 xl:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-3 px-1">
            <div>
              <span className="font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-red-400">
                LIVE BENGALURU ROUTE TRACKING
              </span>
              <h3 className="text-base font-semibold text-zinc-50">
                {activeStore.label} → {selectedZone.label}
              </h3>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={!journeyActive || currentStage === 5}
                onClick={() => setIsPlaying((p) => !p)}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/15 bg-[#16161d] px-3 py-1.5 text-xs font-medium text-zinc-100 transition hover:border-red-500/45 disabled:opacity-45"
              >
                {isPlaying ? <Pause size={13} /> : <Play size={13} />}
                {isPlaying ? 'Pause' : 'Play'}
              </button>
              <button
                type="button"
                onClick={() => setSpeedMultiplier((s) => (s === 1 ? 2 : 1))}
                className={`inline-flex cursor-pointer items-center gap-1 rounded-lg border px-3 py-1.5 font-mono text-xs font-semibold transition ${
                  speedMultiplier === 2
                    ? 'border-red-500/60 bg-red-500/20 text-red-300'
                    : 'border-white/15 bg-[#16161d] text-zinc-300'
                }`}
              >
                <FastForward size={13} /> {speedMultiplier}x
              </button>
              <button
                type="button"
                onClick={handleReset}
                className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-white/15 bg-[#16161d] px-3 py-1.5 text-xs font-medium text-zinc-300 transition hover:border-white/30"
              >
                <RotateCcw size={13} /> Reset
              </button>
            </div>
          </div>

          <div className="leaflet-shell leaflet-shell--dark h-[460px] w-full overflow-hidden rounded-xl border border-white/10">
            <MapContainer
              center={activeStore.position}
              zoom={13}
              zoomControl={false}
              scrollWheelZoom
              className="operations-leaflet h-full w-full"
            >
              <TileLayer
                attribution="&copy; OpenStreetMap"
                url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
              />
              <ZoomControl position="bottomright" />
              <MapViewportController
                storePosition={activeStore.position}
                customerPosition={selectedZone.position}
              />

              {supersededRoute && (
                <Polyline
                  positions={supersededRoute}
                  pathOptions={{
                    color: '#f59e0b',
                    weight: 2.5,
                    opacity: 0.55,
                    dashArray: '6 8',
                  }}
                />
              )}

              <Polyline
                positions={activeRoutePoints}
                pathOptions={{
                  color: '#ef4444',
                  weight: 4,
                  opacity: 0.92,
                }}
              />

              {DARK_STORES.map((store) => {
                const assigned = store.id === activeStore.id
                return (
                  <Marker
                    key={store.id}
                    position={store.position}
                    icon={buildStoreIcon(assigned)}
                  >
                    <Tooltip direction="top" offset={[0, -14]}>
                      {store.label} {assigned ? '· Assigned Fulfilment Store' : ''}
                    </Tooltip>
                    <Popup>
                      <strong>{store.label}</strong>
                      <br />
                      {assigned ? 'Active store picking & dispatching your order' : 'Standby Bengaluru dark store'}
                    </Popup>
                  </Marker>
                )
              })}

              <Marker position={selectedZone.position} icon={customerHomeIcon}>
                <Tooltip direction="top" offset={[0, -14]}>
                  Customer Home · {selectedZone.label}
                </Tooltip>
                <Popup>
                  <strong>Customer Doorstep</strong>
                  <br />
                  {selectedZone.label}
                </Popup>
              </Marker>

              {journeyActive && (
                <>
                  <CircleMarker
                    center={riderPosition}
                    radius={16}
                    pathOptions={{
                      color: '#ef4444',
                      weight: 1.5,
                      fillColor: '#ef4444',
                      fillOpacity: 0.18,
                    }}
                  />
                  <Marker position={riderPosition} icon={scooterRiderIcon}>
                    <Tooltip direction="top" offset={[0, -16]}>
                      Rider {assignedRiderId} · {currentStage === 5 ? 'Arrived' : currentStage >= 4 ? 'En Route' : 'At Store'}
                    </Tooltip>
                  </Marker>
                </>
              )}
            </MapContainer>
          </div>

          {/* Map Legend Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-[#16161d]/75 px-4 py-2.5 text-xs text-zinc-300">
            <div className="flex flex-wrap items-center gap-4">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-red-500 shadow-[0_0_8px_#ef4444]" />
                Rider ({assignedRiderId})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-sm bg-red-700 ring-1 ring-red-300" />
                Dark Store ({activeStore.id})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <MapPin size={13} className="text-emerald-400" />
                Customer Home
              </span>
              {detourMode && (
                <span className="inline-flex items-center gap-1.5 text-amber-300">
                  <span className="w-4 border-t-2 border-dashed border-amber-400" />
                  Superseded Path
                </span>
              )}
            </div>
            <div className="font-mono text-[11px] text-zinc-400">
              Progress: {Math.round(progress * 100)}%
            </div>
          </div>
        </section>
      </div>

      {/* SECTION 3: LIVE "INJECT PROBLEM -> WATCH AI AUTO-SOLVE" CONTROL PANEL */}
      <section className="rounded-2xl border border-red-500/25 bg-[#0f0f13]/95 p-6 shadow-xl sm:p-7">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/10 pb-4">
          <div>
            <span className="font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-red-400">
              STEP 03 · INJECT PROBLEM → WATCH AI AUTO-SOLVE
            </span>
            <h3 className="mt-1 text-lg font-semibold text-zinc-50">
              Live Mid-Delivery Disruption Recovery
            </h3>
            <p className="mt-0.5 text-xs text-zinc-400">
              Trigger real-world last-mile failures mid-journey to watch SwiftOps AI reroute dark stores, swap riders, or detour around Bengaluru congestion automatically.
            </p>
          </div>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 font-mono text-[11px] font-semibold text-emerald-300">
            <ShieldCheck size={13} /> Hysteresis Guard Active
          </span>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <button
            type="button"
            disabled={!journeyActive || currentStage === 5}
            onClick={() => handleInjectProblem('rain')}
            className={`cursor-pointer rounded-xl border p-4 text-left transition disabled:cursor-not-allowed disabled:opacity-45 ${
              activeProblems.includes('rain')
                ? 'border-red-500/60 bg-red-500/15'
                : 'border-white/10 bg-[#16161d]/80 hover:border-red-500/45 hover:bg-red-500/10'
            }`}
          >
            <div className="flex items-center justify-between">
              <CloudRain size={17} className="text-red-400" />
              {activeProblems.includes('rain') && (
                <span className="font-mono text-[10px] font-bold text-emerald-400">AUTO-SOLVED</span>
              )}
            </div>
            <div className="mt-2.5 text-xs font-semibold text-zinc-100">Heavy Rain Surge</div>
            <p className="mt-1 text-[11px] text-zinc-400">
              Drops urban speed cap to 20 km/h &amp; locks solo SLA dispatch.
            </p>
          </button>

          <button
            type="button"
            disabled={!journeyActive || currentStage === 5}
            onClick={() => handleInjectProblem('traffic')}
            className={`cursor-pointer rounded-xl border p-4 text-left transition disabled:cursor-not-allowed disabled:opacity-45 ${
              activeProblems.includes('traffic')
                ? 'border-amber-500/60 bg-amber-500/15'
                : 'border-white/10 bg-[#16161d]/80 hover:border-amber-500/45 hover:bg-amber-500/10'
            }`}
          >
            <div className="flex items-center justify-between">
              <Gauge size={17} className="text-amber-400" />
              {activeProblems.includes('traffic') && (
                <span className="font-mono text-[10px] font-bold text-emerald-400">DETOUR LIVE</span>
              )}
            </div>
            <div className="mt-2.5 text-xs font-semibold text-zinc-100">Traffic Bottleneck</div>
            <p className="mt-1 text-[11px] text-zinc-400">
              Triggers VRPTW detour corridor &amp; preserves SLA countdown.
            </p>
          </button>

          <button
            type="button"
            disabled={!journeyActive || currentStage === 5}
            onClick={() => handleInjectProblem('stockout')}
            className={`cursor-pointer rounded-xl border p-4 text-left transition disabled:cursor-not-allowed disabled:opacity-45 ${
              activeProblems.includes('stockout')
                ? 'border-rose-500/60 bg-rose-500/15'
                : 'border-white/10 bg-[#16161d]/80 hover:border-rose-500/45 hover:bg-rose-500/10'
            }`}
          >
            <div className="flex items-center justify-between">
              <PackageX size={17} className="text-rose-400" />
              {activeProblems.includes('stockout') && (
                <span className="font-mono text-[10px] font-bold text-emerald-400">STORE SWAPPED</span>
              )}
            </div>
            <div className="mt-2.5 text-xs font-semibold text-zinc-100">SKU Stockout Alert</div>
            <p className="mt-1 text-[11px] text-zinc-400">
              Fails over order to backup stocked dark store with 0 OOS.
            </p>
          </button>

          <button
            type="button"
            disabled={!journeyActive || currentStage === 5}
            onClick={() => handleInjectProblem('rider_shortage')}
            className={`cursor-pointer rounded-xl border p-4 text-left transition disabled:cursor-not-allowed disabled:opacity-45 ${
              activeProblems.includes('rider_shortage')
                ? 'border-red-500/60 bg-red-500/15'
                : 'border-white/10 bg-[#16161d]/80 hover:border-red-500/45 hover:bg-red-500/10'
            }`}
          >
            <div className="flex items-center justify-between">
              <UserMinus size={17} className="text-red-400" />
              {activeProblems.includes('rider_shortage') && (
                <span className="font-mono text-[10px] font-bold text-emerald-400">RIDER SWAPPED</span>
              )}
            </div>
            <div className="mt-2.5 text-xs font-semibold text-zinc-100">Rider Breakdown</div>
            <p className="mt-1 text-[11px] text-zinc-400">
              Swaps to nearest rested Rider-Safe backup courier seamlessly.
            </p>
          </button>
        </div>

        {autoSolveBanner && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-xs text-zinc-100">
            <div className="flex items-center gap-2">
              <Sparkles size={14} className="shrink-0 text-red-400" />
              <span className="font-mono">{autoSolveBanner}</span>
            </div>
            <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-emerald-300">
              SLA Protected
            </span>
          </div>
        )}
      </section>
    </div>
  )
}

export default LiveOrderJourney
