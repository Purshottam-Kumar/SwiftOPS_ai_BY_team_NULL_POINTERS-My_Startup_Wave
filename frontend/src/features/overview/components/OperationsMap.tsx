import { useMemo, useState } from 'react'
import { CircleMarker, MapContainer, Marker, Polygon, Polyline, Popup, TileLayer, Tooltip, ZoomControl } from 'react-leaflet'
import L from 'leaflet'
import { Flame, Layers2, MapPin, Maximize2, Minus, Radio, Route, Store, UsersRound } from 'lucide-react'
import { orders, riders, stores } from '../../../data/demoData'
import type { SimulationSnapshot } from '../../../api/simulationClient'

const routeLines: [number, number][][] = [
  [[12.978, 77.64], [12.981, 77.627], [12.981, 77.607]],
  [[12.935, 77.62], [12.948, 77.625], [12.961, 77.601]],
  [[12.972, 77.594], [12.973, 77.588], [12.987, 77.59]],
  [[12.935, 77.62], [12.941, 77.612], [12.93, 77.608]],
]

const storeIcon = L.divIcon({
  className: 'store-marker',
  html: '<span class="store-marker__inner"><span></span></span>',
  iconSize: [34, 34],
  iconAnchor: [17, 17],
})

const riderIcon = L.divIcon({
  className: 'rider-marker',
  html: '<span class="rider-marker__inner">↗</span>',
  iconSize: [24, 24],
  iconAnchor: [12, 12],
})

const snapshotRiderIcons = {
  available: L.divIcon({
    className: 'rider-marker',
    html: '<span class="rider-marker__inner rider-marker__inner--available">↗</span>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  }),
  to_pickup: L.divIcon({
    className: 'rider-marker',
    html: '<span class="rider-marker__inner rider-marker__inner--to-pickup">↗</span>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  }),
  delivering: L.divIcon({
    className: 'rider-marker',
    html: '<span class="rider-marker__inner rider-marker__inner--delivering">↗</span>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  }),
  unavailable: L.divIcon({
    className: 'rider-marker',
    html: '<span class="rider-marker__inner rider-marker__inner--unavailable">↗</span>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  }),
  outage: L.divIcon({
    className: 'rider-marker',
    html: '<span class="rider-marker__inner rider-marker__inner--outage">↗</span>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  }),
  return_pending: L.divIcon({
    className: 'rider-marker',
    html: '<span class="rider-marker__inner rider-marker__inner--return-pending">↗</span>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  }),
  repositioning: L.divIcon({
    className: 'rider-marker',
    html: '<span class="rider-marker__inner rider-marker__inner--repositioning">↗</span>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  }),
}

function formatSimulationTime(minutes: number): string {
  return `${minutes.toFixed(1)} min`
}

function humanize(value: string): string {
  return value.replaceAll('_', ' ')
}

function MapContent() {
  const [layersVisible, setLayersVisible] = useState(true)
  const [showRoutes, setShowRoutes] = useState(true)
  const [showRiders, setShowRiders] = useState(true)
  const [showOrders, setShowOrders] = useState(true)
  const [showStores, setShowStores] = useState(true)
  const [mapType, setMapType] = useState<'dark' | 'street'>('street')
  const tileUrl = 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png'
  const attribution = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  const mapCenter = useMemo<[number, number]>(() => [12.965, 77.611], [])

  return (
    <div className={`leaflet-shell ${mapType === 'dark' ? 'leaflet-shell--dark' : ''}`}>
      <MapContainer
        center={mapCenter}
        zoom={13}
        zoomControl={false}
        scrollWheelZoom
        className="operations-leaflet"
      >
        <TileLayer attribution={attribution} url={tileUrl} />
        <ZoomControl position="bottomright" />

      {showRoutes && routeLines.map((line, index) => (
        <Polyline
          key={`route-${index}`}
          positions={line}
          pathOptions={{
            color: ['#ef4444', '#10b981', '#f59e0b', '#dc2626'][index],
            weight: 3,
            opacity: 0.85,
            dashArray: index === 2 ? '6 7' : undefined,
          }}
        />
      ))}

      {showStores && stores.map((store) => (
        <Marker key={store.id} position={store.position} icon={storeIcon}>
          <Tooltip direction="top" offset={[0, -13]}>{store.id} · {store.name}</Tooltip>
          <Popup><strong>{store.id}</strong><br />{store.name} fulfilment store</Popup>
        </Marker>
      ))}

      {showOrders && orders.map((order) => (
        <CircleMarker
          key={order.id}
          center={order.position}
          radius={5}
          pathOptions={{
            color: '#ffffff',
            weight: 2,
            fillColor: order.status === 'In transit' ? '#ef4444' : order.status === 'Ready' ? '#10b981' : '#f59e0b',
            fillOpacity: 1,
          }}
        >
          <Tooltip direction="top">{order.id} · {order.zone} · ETA {order.eta}</Tooltip>
          <Popup><strong>{order.id}</strong><br />{order.zone}<br />{order.status} · ETA {order.eta}</Popup>
        </CircleMarker>
      ))}

      {showRiders && riders.map((rider) => (
        <Marker key={rider.id} position={rider.position} icon={riderIcon}>
          <Tooltip direction="top" offset={[0, -10]}>{rider.id} · {rider.status}</Tooltip>
          <Popup><strong>{rider.id}</strong><br />{rider.status}</Popup>
        </Marker>
      ))}

      <div className="map-overlay map-overlay--top">
        <div className="map-title">
          <span className="map-live"><Radio size={13} /> STATIC DEMO PREVIEW</span>
          <h2>Bengaluru network preview</h2>
          <p>Illustrative positions, not live simulation data</p>
        </div>
        <button className={`map-control ${layersVisible ? 'map-control--selected' : ''}`} onClick={() => setLayersVisible(!layersVisible)} aria-label="Toggle map layers">
          <Layers2 size={17} />
        </button>
      </div>

      {layersVisible && (
        <div className="map-overlay map-overlay--right">
          <div className="map-layer-menu">
            <p>MAP LAYERS</p>
            <button className={showOrders ? 'layer-toggle layer-toggle--active' : 'layer-toggle'} onClick={() => setShowOrders(!showOrders)}>
              <span className="layer-symbol layer-symbol--orders"><MapPin size={13} /></span> Orders <i />
            </button>
            <button className={showRiders ? 'layer-toggle layer-toggle--active' : 'layer-toggle'} onClick={() => setShowRiders(!showRiders)}>
              <span className="layer-symbol layer-symbol--riders"><UsersRound size={13} /></span> Riders <i />
            </button>
            <button className={showStores ? 'layer-toggle layer-toggle--active' : 'layer-toggle'} onClick={() => setShowStores(!showStores)}>
              <span className="layer-symbol layer-symbol--stores"><Store size={13} /></span> Stores <i />
            </button>
            <button className={showRoutes ? 'layer-toggle layer-toggle--active' : 'layer-toggle'} onClick={() => setShowRoutes(!showRoutes)}>
              <span className="layer-symbol layer-symbol--routes"><Route size={13} /></span> Routes <i />
            </button>
            <button className="map-type-button" onClick={() => setMapType(mapType === 'dark' ? 'street' : 'dark')}>
              <span className="map-type-preview" />{mapType === 'dark' ? 'Dark map' : 'Street map'} <span>↔</span>
            </button>
          </div>
        </div>
      )}

      <div className="map-overlay map-overlay--bottom-left">
        <div className="map-legend">
          <span><i className="legend-order" /> Orders</span>
          <span><i className="legend-rider">↗</i> Riders</span>
          <span><i className="legend-store"><Minus size={9} /></i> Stores</span>
          <span className="legend-route-item"><i className="legend-route" /> Illustrative routes</span>
        </div>
      </div>

        <div className="map-overlay map-overlay--bottom-right">
          <button className="map-control" aria-label="Map view size"><Maximize2 size={16} /></button>
        </div>
      </MapContainer>
    </div>
  )
}

function SnapshotMapContent({
  snapshot,
  snapshots,
  selectedIndex,
  onSelectIndex,
}: {
  snapshot: SimulationSnapshot
  snapshots: SimulationSnapshot[]
  selectedIndex: number
  onSelectIndex: (index: number) => void
}) {
  const [layersVisible, setLayersVisible] = useState(true)
  const [showH3Heatmap, setShowH3Heatmap] = useState(true)
  const [showRiders, setShowRiders] = useState(true)
  const [showOrders, setShowOrders] = useState(true)
  const [showStores, setShowStores] = useState(true)
  const [mapType, setMapType] = useState<'dark' | 'street'>('dark')
  const tileUrl = 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png'
  const attribution = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  const mapCenter = useMemo<[number, number]>(
    () => snapshot.stores[0]?.position
      ?? snapshot.riders[0]?.position
      ?? snapshot.orders[0]?.customer_position
      ?? [12.965, 77.611],
    [snapshot],
  )

  return (
    <div className={`leaflet-shell ${mapType === 'dark' ? 'leaflet-shell--dark' : ''}`}>
      <MapContainer
        center={mapCenter}
        zoom={13}
        zoomControl={false}
        scrollWheelZoom
        className="operations-leaflet"
      >
        <TileLayer attribution={attribution} url={tileUrl} />
        <ZoomControl position="bottomright" />

        {showH3Heatmap && (snapshot.h3_zones ?? []).map((cell) => {
          const pressure = cell.zone_pressure
          const color = pressure >= 1.5
            ? '#ef4444'
            : pressure >= 0.25
              ? '#f59e0b'
              : pressure <= -1.0
                ? '#10b981'
                : '#06b6d4'
          const fillOpacity = Math.min(0.45, Math.max(0.16, 0.18 + Math.abs(pressure) * 0.08))
          return (
            <Polygon
              key={cell.hex_id}
              positions={cell.boundary}
              pathOptions={{
                color,
                weight: 1.25,
                opacity: 0.72,
                fillColor: color,
                fillOpacity,
              }}
            >
              <Tooltip direction="top" sticky>
                <div className="text-xs">
                  <strong>{cell.hex_id}</strong> ({cell.nearest_store_id})<br />
                  Pressure: {pressure > 0 ? `+${pressure.toFixed(2)}` : pressure.toFixed(2)}<br />
                  Expected demand: {cell.expected_demand.toFixed(1)} · Rider supply: {cell.rider_supply}
                </div>
              </Tooltip>
            </Polygon>
          )
        })}

        {showStores && snapshot.stores.map((store) => (
          <Marker key={store.id} position={store.position} icon={storeIcon}>
            <Tooltip direction="top" offset={[0, -13]}>
              {store.name} · {store.id}
            </Tooltip>
            <Popup>
              <strong>{store.name}</strong><br />
              {Object.keys(store.inventory).length} stocked products<br />
              Picker workload: {store.picker_workload.active_work.length} active, {store.picker_workload.queued_work.length} queued
            </Popup>
          </Marker>
        ))}

        {showOrders && snapshot.orders.map((order) => {
          const color = order.state === 'in_transit'
            ? '#ef4444'
            : order.state === 'ready' || order.state === 'assigned'
              ? '#10b981'
              : '#f59e0b'
          return (
            <CircleMarker
              key={order.id}
              center={order.customer_position}
              radius={5}
              pathOptions={{
                color: '#ffffff',
                weight: 2,
                fillColor: color,
                fillOpacity: 1,
              }}
            >
              <Tooltip direction="top">
                {order.id} · {humanize(order.state)}
              </Tooltip>
              <Popup>
                <strong>{order.id}</strong><br />
                {humanize(order.state)}<br />
                Store: {order.store_id ?? 'unassigned'}<br />
                Rider: {order.assigned_rider_id ?? 'unassigned'}
              </Popup>
            </CircleMarker>
          )
        })}

        {showRiders && snapshot.riders.map((rider) => {
          const riderState = humanize(rider.state)
          const outageActive = rider.outage_active === true
          const returnPending = rider.return_pending === true
          const isRepositioning = rider.state === 'repositioning'
          const targetStoreId = rider.repositioning_target_store_id
            ?? snapshot.repositioning?.active_riders.find((item) => item.rider_id === rider.id)?.target_store_id
            ?? null
          const isAvailable = rider.available ?? (rider.state === 'available')
          const availability = isAvailable
            ? 'available for assignment'
            : 'unavailable for assignment'
          const status = outageActive
            ? `Outage active${rider.state === 'available' ? '' : ` · busy, ${riderState}`}`
            : returnPending
              ? `Outage ended · return pending${rider.state === 'available' ? '' : ` · busy, ${riderState}`}`
              : isRepositioning
                ? `Repositioning${targetStoreId ? ` → ${targetStoreId}` : ''}`
                : rider.state === 'available'
                  ? (isAvailable ? 'Available' : 'Unavailable')
                  : `Busy · ${riderState}`
          const icon = outageActive
            ? snapshotRiderIcons.outage
            : returnPending
              ? snapshotRiderIcons.return_pending
              : isRepositioning
                ? snapshotRiderIcons.repositioning
                : rider.state === 'available' && !isAvailable
                  ? snapshotRiderIcons.unavailable
                  : snapshotRiderIcons[rider.state]
          return (
            <Marker key={rider.id} position={rider.position} icon={icon}>
              <Tooltip direction="top" offset={[0, -10]}>
                {rider.id} · {status} · {availability}
              </Tooltip>
              <Popup>
                <strong>{rider.id}</strong><br />
                Status: {status}<br />
                Operational state: {riderState}<br />
                Availability: {availability}<br />
                Order: {rider.active_order_id ?? 'none'}
                {isRepositioning && (
                  <>
                    <br />
                    Target store: {targetStoreId ?? '—'}
                  </>
                )}
                {rider.scheduled_return_time_minutes != null && (
                  <>
                    <br />
                    Scheduled outage return: {formatSimulationTime(rider.scheduled_return_time_minutes)}
                  </>
                )}
              </Popup>
            </Marker>
          )
        })}

        <div className="map-overlay map-overlay--top">
          <div className="map-title">
            <span className="map-live"><Radio size={13} /> SIMULATION SNAPSHOT</span>
            <h2>Simulation network</h2>
            <p>
              {snapshot.orders.length} orders <b>·</b> {snapshot.riders.length} riders <b>·</b> {snapshot.stores.length} stores
            </p>
            <p>Frame {snapshot.sequence} <b>·</b> t = {formatSimulationTime(snapshot.simulation_time_minutes)}</p>
          </div>
          <button
            className={`map-control ${layersVisible ? 'map-control--selected' : ''}`}
            onClick={() => setLayersVisible(!layersVisible)}
            aria-label="Toggle map layers"
          >
            <Layers2 size={17} />
          </button>
        </div>

        {layersVisible && (
          <div className="map-overlay map-overlay--right">
            <div className="map-layer-menu">
              <p>SIMULATION LAYERS</p>
              <button
                className={showH3Heatmap ? 'layer-toggle layer-toggle--active' : 'layer-toggle'}
                onClick={() => setShowH3Heatmap(!showH3Heatmap)}
              >
                <span className="layer-symbol" style={{ background: 'rgba(245, 158, 11, 0.2)', color: '#f59e0b' }}>
                  <Flame size={13} />
                </span>
                H3 Heatmap ({snapshot.h3_zones?.length ?? 0}) <i />
              </button>
              <button
                className={showOrders ? 'layer-toggle layer-toggle--active' : 'layer-toggle'}
                onClick={() => setShowOrders(!showOrders)}
              >
                <span className="layer-symbol layer-symbol--orders"><MapPin size={13} /></span>
                Orders ({snapshot.orders.length}) <i />
              </button>
              <button
                className={showRiders ? 'layer-toggle layer-toggle--active' : 'layer-toggle'}
                onClick={() => setShowRiders(!showRiders)}
              >
                <span className="layer-symbol layer-symbol--riders"><UsersRound size={13} /></span>
                Riders ({snapshot.riders.length}) <i />
              </button>
              <button
                className={showStores ? 'layer-toggle layer-toggle--active' : 'layer-toggle'}
                onClick={() => setShowStores(!showStores)}
              >
                <span className="layer-symbol layer-symbol--stores"><Store size={13} /></span>
                Stores ({snapshot.stores.length}) <i />
              </button>
              <button
                className="map-type-button"
                onClick={() => setMapType(mapType === 'dark' ? 'street' : 'dark')}
              >
                <span className="map-type-preview" />
                {mapType === 'dark' ? 'Dark map' : 'Street map'} <span>↔</span>
              </button>
            </div>
          </div>
        )}

        <div className="map-overlay map-overlay--bottom-left">
          <div className="map-legend">
            <span><i className="legend-order" /> Active orders</span>
            <span><i className="legend-rider">↗</i> Available</span>
            <span><i className="legend-rider legend-rider--busy">↗</i> Busy</span>
            <span><i className="legend-rider legend-rider--repositioning">↗</i> Repositioning</span>
            <span><i className="legend-rider legend-rider--outage">↗</i> Outage</span>
            <span><i className="legend-rider legend-rider--return-pending">↗</i> Return pending</span>
            <span><i className="legend-store"><Minus size={9} /></i> Stores</span>
          </div>
        </div>

        {snapshots.length > 1 && (
          <div className="map-overlay map-overlay--playback">
            <label>
              <span>
                Sampled simulation frame
                <strong>
                  {formatSimulationTime(snapshot.simulation_time_minutes)} · #{snapshot.sequence}
                </strong>
              </span>
              <input
                type="range"
                min={0}
                max={snapshots.length - 1}
                step={1}
                value={selectedIndex}
                aria-label="Sampled simulation frame"
                onChange={(event) => onSelectIndex(Number(event.target.value))}
              />
            </label>
          </div>
        )}

        <div className="map-overlay map-overlay--bottom-right">
          <button className="map-control" aria-label="Map view size">
            <Maximize2 size={16} />
          </button>
        </div>
      </MapContainer>
    </div>
  )
}

function OperationsMap({
  preview,
  snapshot,
  snapshotHistory,
  snapshotRetrievalStatus,
  selectedSequence: controlledSequence,
  onSelectSequence,
}: {
  preview: boolean
  snapshot: SimulationSnapshot | null
  snapshotHistory: SimulationSnapshot[]
  snapshotRetrievalStatus: 'idle' | 'retrieving' | 'complete' | 'error'
  selectedSequence?: number | null
  onSelectSequence?: (sequence: number | null) => void
}) {
  const [uncontrolledSequence, setUncontrolledSequence] = useState<number | null>(null)
  const selectedSequence = controlledSequence !== undefined ? controlledSequence : uncontrolledSequence
  const setSelectedSequence = onSelectSequence ?? setUncontrolledSequence

  if (!preview) {
    if (snapshot) {
      const snapshots = snapshotHistory.length > 0
        ? snapshotHistory
        : [snapshot]
      const latestSnapshot = snapshots[snapshots.length - 1] ?? snapshot
      const selectedIndex = selectedSequence === null
        ? snapshots.length - 1
        : Math.max(
            0,
            snapshots.findIndex((frame) => frame.sequence === selectedSequence),
          )
      const selectedSnapshot = snapshots[selectedIndex] ?? latestSnapshot
      return (
        <section className="map-panel" aria-label="Simulation operations map">
          <SnapshotMapContent
            snapshot={selectedSnapshot}
            snapshots={snapshots}
            selectedIndex={selectedIndex}
            onSelectIndex={(index) => {
              const frame = snapshots[index]
              setSelectedSequence(
                index === snapshots.length - 1 ? null : frame.sequence,
              )
            }}
          />
        </section>
      )
    }

    return (
      <section className="map-panel simulation-map-placeholder" aria-label="Simulation map waiting for snapshot">
        <div>
          <MapPin size={22} />
          <h2>{snapshotRetrievalStatus === 'error' ? 'Snapshot unavailable' : 'Waiting for first snapshot'}</h2>
          <p>
            {snapshotRetrievalStatus === 'error'
              ? 'Snapshot retrieval failed. The dashboard will not substitute preview entities.'
              : 'The simulation map will use the first sampled backend state. Simulation time is not wall-clock time.'}
          </p>
        </div>
      </section>
    )
  }

  return (
    <section className="map-panel" aria-label="Interactive delivery operations map">
      <MapContent />
    </section>
  )
}

export default OperationsMap
