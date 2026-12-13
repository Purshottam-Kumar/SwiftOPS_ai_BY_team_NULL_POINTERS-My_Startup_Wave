import { useMemo } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ChevronDown, Clock3, TrendingUp } from 'lucide-react'
import type { SimulationResultsResponse, SimulationSnapshot } from '../../../api/simulationClient'
import { demandByHour, zoneActivity } from '../../../data/demoData'
import type { SimulationViewStatus } from '../../../hooks/useSimulation'

type OverviewAnalyticsProps = {
  preview: boolean
  status: SimulationViewStatus
  snapshot: SimulationSnapshot | null
  results: SimulationResultsResponse | null
}

const ORDER_STATUS_SERIES: Array<{ key: string; label: string }> = [
  { key: 'queued', label: 'Queue' },
  { key: 'picking', label: 'Pick' },
  { key: 'ready', label: 'Ready' },
  { key: 'assigned', label: 'Assign' },
  { key: 'in_transit', label: 'Transit' },
  { key: 'delivered', label: 'Done' },
  { key: 'out_of_stock', label: 'OOS' },
]

const DELIVERY_BUCKETS = [
  { label: '0–10m', min: 0, max: 10 },
  { label: '10–15m', min: 10, max: 15 },
  { label: '15–20m', min: 15, max: 20 },
  { label: '20–25m', min: 20, max: 25 },
  { label: '25–30m', min: 25, max: 30 },
  { label: '30m+', min: 30, max: Number.POSITIVE_INFINITY },
]

const STORE_COLORS = ['#3978e8', '#16a085', '#7c6cf0']

function OverviewAnalytics({ preview, status, snapshot, results }: OverviewAnalyticsProps) {
  const orderCounts = snapshot?.order_counts ?? results?.result.order_counts ?? null

  const orderStatusData = useMemo(() => {
    if (!orderCounts) {
      return []
    }
    const items = ORDER_STATUS_SERIES.map((entry) => ({
      status: entry.label,
      count: orderCounts[entry.key] ?? 0,
    }))
    if ((orderCounts.created ?? 0) > 0) {
      items.unshift({ status: 'New', count: orderCounts.created })
    }
    return items
  }, [orderCounts])

  const totalOrders = useMemo(() => {
    if (!orderCounts) {
      return results?.metrics.generated_orders ?? null
    }
    return Object.values(orderCounts).reduce((sum, count) => sum + count, 0)
  }, [orderCounts, results])

  const deliveryDistribution = useMemo(() => {
    const times = results?.result.dispatch.delivery_times_minutes
    if (!times || times.length === 0) {
      return []
    }
    return DELIVERY_BUCKETS.map((bucket) => ({
      bucket: bucket.label,
      orders: times.filter((time) => time >= bucket.min && time < bucket.max).length,
    }))
  }, [results])

  if (!preview) {
    const snapshotStores = snapshot?.stores ?? []
    const resultStores = results?.result.stores ?? []
    const isCompleted = status === 'completed' && results !== null
    const storeCount = snapshotStores.length || resultStores.length
    const riderCount = snapshot?.riders.length ?? results?.result.riders.length ?? 0

    return (
      <aside className="analytics-column" aria-label="Order analytics">
        <section className="panel analytics-panel">
          <div className="panel-heading">
            <div>
              <p className="panel-kicker">
                {isCompleted ? 'FINAL RESULTS' : 'ACTIVE SIMULATION'}
              </p>
              <h2>Order status &amp; delivery</h2>
            </div>
            <span className="sim-badge">
              {isCompleted
                ? 'Completed'
                : snapshot
                  ? `t = ${snapshot.simulation_time_minutes.toFixed(1)}m`
                  : 'Waiting'}
            </span>
          </div>

          <div className="activity-summary">
            <div>
              <span className="summary-value">
                {totalOrders === null ? '—' : totalOrders.toLocaleString()}
              </span>
              <span className="summary-label">orders generated</span>
            </div>
            {snapshot && (
              <span className="summary-trend">
                Frame #{snapshot.sequence}
              </span>
            )}
          </div>

          <div className="chart-caption">
            <span><i className="legend-dot" /> Orders by status</span>
            <span>{snapshot ? 'Latest snapshot' : isCompleted ? 'Final counts' : 'Pending'}</span>
          </div>
          {orderStatusData.length > 0 ? (
            <div className="activity-chart activity-chart--compact">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={orderStatusData} margin={{ top: 6, right: 0, left: -24, bottom: 0 }}>
                  <CartesianGrid vertical={false} stroke="#E2E8F0" strokeDasharray="3 5" />
                  <XAxis dataKey="status" tickLine={false} axisLine={false} tick={{ fill: '#64748B', fontSize: 9 }} interval={0} />
                  <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fill: '#64748B', fontSize: 9 }} />
                  <Tooltip
                    cursor={{ fill: 'rgba(57, 120, 232, 0.06)' }}
                    contentStyle={{ background: '#FFFFFF', border: '1px solid #E2E8F0', borderRadius: 5, color: '#172033', fontSize: 11 }}
                    labelStyle={{ color: '#64748B' }}
                  />
                  <Bar dataKey="count" fill="#3978E8" radius={[3, 3, 0, 0]} maxBarSize={18} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="sim-empty-note">Waiting for first snapshot…</p>
          )}

          <div className="chart-caption">
            <span><i className="legend-dot legend-dot--green" /> Delivery time distribution</span>
            <span>{isCompleted ? 'Final results' : 'On completion'}</span>
          </div>
          {isCompleted ? (
            deliveryDistribution.length > 0 ? (
              <div className="activity-chart activity-chart--compact">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={deliveryDistribution} margin={{ top: 6, right: 0, left: -24, bottom: 0 }}>
                    <CartesianGrid vertical={false} stroke="#E2E8F0" strokeDasharray="3 5" />
                    <XAxis dataKey="bucket" tickLine={false} axisLine={false} tick={{ fill: '#64748B', fontSize: 9 }} interval={0} />
                    <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fill: '#64748B', fontSize: 9 }} />
                    <Tooltip
                      cursor={{ fill: 'rgba(22, 160, 133, 0.06)' }}
                      contentStyle={{ background: '#FFFFFF', border: '1px solid #E2E8F0', borderRadius: 5, color: '#172033', fontSize: 11 }}
                      labelStyle={{ color: '#64748B' }}
                    />
                    <Bar dataKey="orders" fill="#16A085" radius={[3, 3, 0, 0]} maxBarSize={18} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <p className="sim-empty-note">No completed deliveries in this run.</p>
            )
          ) : (
            <p className="sim-empty-note">
              <Clock3 size={12} /> Delivery-time distribution appears after simulation completes.
            </p>
          )}
        </section>

        <section className="panel zones-panel">
          <div className="panel-heading">
            <div>
              <p className="panel-kicker">STORE CAPACITY &amp; STOCK</p>
              <h2>Inventory &amp; pickers</h2>
            </div>
            <span className="sim-subtle-meta">
              {snapshot ? 'Snapshot' : isCompleted ? 'Final' : '—'}
            </span>
          </div>
          {snapshotStores.length > 0 ? (
            <div className="zone-list">
              {snapshotStores.map((store, index) => {
                const inventoryEntries = Object.entries(store.inventory)
                const totalUnits = inventoryEntries.reduce((sum, [, qty]) => sum + qty, 0)
                const stockoutSkus = inventoryEntries.filter(([, qty]) => qty <= 0).length
                const activePickers = store.picker_workload.active_work.length
                const queuedPickers = store.picker_workload.queued_work.length
                const capacity = store.picker_workload.capacity
                const utilizationPct = capacity > 0 ? Math.min(100, (activePickers / capacity) * 100) : 0
                const color = STORE_COLORS[index % STORE_COLORS.length]

                return (
                  <div className="sim-store-row" key={store.id}>
                    <div className="zone-row">
                      <div className="zone-row__label">
                        <span className="zone-dot" style={{ backgroundColor: color }} />
                        <span>{store.name} <small className="sim-store-id">{store.id}</small></span>
                      </div>
                      <div className="zone-row__metrics">
                        <span>{totalUnits} <small>units</small></span>
                        <div className="zone-meter">
                          <i style={{ width: `${utilizationPct}%`, backgroundColor: color }} />
                        </div>
                      </div>
                    </div>
                    <div className="sim-store-subrow">
                      <span>Pickers: {activePickers}/{capacity} active · {queuedPickers} queued</span>
                      {stockoutSkus > 0 && (
                        <span className="sim-stockout-tag">{stockoutSkus} SKU out</span>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          ) : resultStores.length > 0 ? (
            <div className="zone-list">
              {resultStores.map((store, index) => {
                const totalUnits = Object.values(store.inventory_remaining).reduce((sum, qty) => sum + qty, 0)
                const color = STORE_COLORS[index % STORE_COLORS.length]
                const peakPct = store.picker_capacity > 0
                  ? Math.min(100, (store.peak_picker_utilization / store.picker_capacity) * 100)
                  : 0
                return (
                  <div className="sim-store-row" key={store.id}>
                    <div className="zone-row">
                      <div className="zone-row__label">
                        <span className="zone-dot" style={{ backgroundColor: color }} />
                        <span>{store.name} <small className="sim-store-id">{store.id}</small></span>
                      </div>
                      <div className="zone-row__metrics">
                        <span>{totalUnits} <small>units</small></span>
                        <div className="zone-meter">
                          <i style={{ width: `${peakPct}%`, backgroundColor: color }} />
                        </div>
                      </div>
                    </div>
                    <div className="sim-store-subrow">
                      <span>Peak pickers: {store.peak_picker_utilization}/{store.picker_capacity}</span>
                    </div>
                  </div>
                )
              })}
            </div>
          ) : (
            <p className="sim-empty-note">Waiting for store inventory snapshot…</p>
          )}
        </section>

        <section className="coverage-card">
          <span className="coverage-icon"><TrendingUp size={16} /></span>
          <div>
            <p>Simulated network</p>
            <strong>{storeCount > 0 ? `${storeCount} stores · ${riderCount} riders` : 'Initializing network'}</strong>
          </div>
          <span className="coverage-status">
            <i /> {isCompleted ? 'Final' : status}
          </span>
        </section>
      </aside>
    )
  }

  return (
    <aside className="analytics-column" aria-label="Order analytics">
      <section className="panel analytics-panel">
        <div className="panel-heading">
          <div>
            <p className="panel-kicker">NETWORK PULSE</p>
            <h2>Order activity</h2>
          </div>
          <button className="subtle-select">Today <ChevronDown size={13} /></button>
        </div>

        <div className="activity-summary">
          <div>
            <span className="summary-value">684</span>
            <span className="summary-label">orders today</span>
          </div>
          <span className="summary-trend"><TrendingUp size={13} /> 8.4%</span>
        </div>

        <div className="chart-caption"><span><i className="legend-dot" /> Orders per hour</span><span>Illustrative</span></div>
        <div className="activity-chart">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={demandByHour} margin={{ top: 8, right: 0, left: -24, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="#E2E8F0" strokeDasharray="3 5" />
              <XAxis dataKey="hour" tickLine={false} axisLine={false} tick={{ fill: '#64748B', fontSize: 9 }} interval={2} />
              <YAxis tickLine={false} axisLine={false} tick={{ fill: '#64748B', fontSize: 9 }} />
              <Tooltip
                cursor={{ fill: 'rgba(57, 120, 232, 0.06)' }}
                contentStyle={{ background: '#FFFFFF', border: '1px solid #E2E8F0', borderRadius: 5, color: '#172033', fontSize: 11 }}
                labelStyle={{ color: '#64748B' }}
              />
              <Bar dataKey="orders" fill="#3978E8" radius={[3, 3, 0, 0]} maxBarSize={17} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </section>

      <section className="panel zones-panel">
        <div className="panel-heading">
          <div>
            <p className="panel-kicker">GEOGRAPHIC MIX</p>
            <h2>Busy zones</h2>
          </div>
          <button className="text-button">View map <span>→</span></button>
        </div>
        <div className="zone-list">
          {zoneActivity.map((zone, index) => (
            <div className="zone-row" key={zone.zone}>
              <div className="zone-row__label">
                <span className="zone-rank">{String(index + 1).padStart(2, '0')}</span>
                <span className="zone-dot" style={{ backgroundColor: zone.color }} />
                <span>{zone.zone}</span>
              </div>
              <div className="zone-row__metrics">
                <span>{zone.orders} <small>orders</small></span>
                <div className="zone-meter"><i style={{ width: `${(zone.orders / 28) * 100}%`, backgroundColor: zone.color }} /></div>
              </div>
            </div>
          ))}
        </div>
        <p className="panel-footnote">Illustrative live zone activity</p>
      </section>

      <section className="coverage-card">
        <span className="coverage-icon"><TrendingUp size={16} /></span>
        <div>
          <p>Network coverage</p>
          <strong>4 active zones</strong>
        </div>
        <span className="coverage-status"><i /> Stable</span>
      </section>
    </aside>
  )
}

export default OverviewAnalytics
