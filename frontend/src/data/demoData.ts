export type OrderPoint = {
  id: string
  position: [number, number]
  zone: string
  eta: string
  status: 'In transit' | 'Preparing' | 'Ready'
}

export type RiderPoint = {
  id: string
  position: [number, number]
  status: 'Available' | 'On delivery'
}

export const demandByHour = [
  { hour: '08:00', orders: 18 },
  { hour: '09:00', orders: 24 },
  { hour: '10:00', orders: 31 },
  { hour: '11:00', orders: 38 },
  { hour: '12:00', orders: 56 },
  { hour: '13:00', orders: 63 },
  { hour: '14:00', orders: 48 },
  { hour: '15:00', orders: 44 },
  { hour: '16:00', orders: 59 },
  { hour: '17:00', orders: 76 },
  { hour: '18:00', orders: 82 },
  { hour: '19:00', orders: 68 },
]

export const zoneActivity = [
  { zone: 'Indiranagar', orders: 28, color: '#3978e8' },
  { zone: 'Koramangala', orders: 22, color: '#16a085' },
  { zone: 'HSR Layout', orders: 18, color: '#e9a23b' },
  { zone: 'Whitefield', orders: 15, color: '#7ea5e8' },
]

export const orders: OrderPoint[] = [
  { id: 'SW-2048', position: [12.981, 77.607], zone: 'Indiranagar', eta: '6 min', status: 'In transit' },
  { id: 'SW-2051', position: [12.969, 77.616], zone: 'Domlur', eta: '9 min', status: 'In transit' },
  { id: 'SW-2054', position: [12.961, 77.601], zone: 'Koramangala', eta: '11 min', status: 'Preparing' },
  { id: 'SW-2056', position: [12.948, 77.625], zone: 'Koramangala', eta: '14 min', status: 'Ready' },
  { id: 'SW-2060', position: [12.987, 77.59], zone: 'Ulsoor', eta: '8 min', status: 'In transit' },
  { id: 'SW-2064', position: [12.941, 77.612], zone: 'BTM Layout', eta: '12 min', status: 'Preparing' },
  { id: 'SW-2068', position: [12.973, 77.588], zone: 'MG Road', eta: '5 min', status: 'In transit' },
  { id: 'SW-2072', position: [12.956, 77.58], zone: 'Jayanagar', eta: '16 min', status: 'Ready' },
  { id: 'SW-2076', position: [12.993, 77.618], zone: 'Old Airport Rd', eta: '10 min', status: 'In transit' },
  { id: 'SW-2080', position: [12.93, 77.608], zone: 'BTM Layout', eta: '18 min', status: 'Preparing' },
]

export const riders: RiderPoint[] = [
  { id: 'R-014', position: [12.974, 77.602], status: 'On delivery' },
  { id: 'R-008', position: [12.965, 77.609], status: 'Available' },
  { id: 'R-021', position: [12.952, 77.617], status: 'On delivery' },
  { id: 'R-003', position: [12.983, 77.596], status: 'Available' },
  { id: 'R-019', position: [12.944, 77.598], status: 'On delivery' },
  { id: 'R-027', position: [12.979, 77.624], status: 'Available' },
]

export const alerts = [
  {
    id: 'sla',
    severity: 'critical' as const,
    title: 'SLA risk detected',
    detail: '3 orders in Koramangala due within 10 min',
    time: '2 min ago',
  },
  {
    id: 'rain',
    severity: 'warning' as const,
    title: 'Rain reported nearby',
    detail: 'Light rainfall across Indiranagar zone',
    time: '8 min ago',
  },
  {
    id: 'stock',
    severity: 'info' as const,
    title: 'Low stock notice',
    detail: '2 items need replenishment at Store 02',
    time: '14 min ago',
  },
]

export const dispatches = [
  { id: 'DSP-042', store: 'Indiranagar', orders: 4, rider: 'Rider 014', time: '12:42 PM', state: 'Ready' },
  { id: 'DSP-043', store: 'Koramangala', orders: 3, rider: 'Rider 008', time: '12:48 PM', state: 'Packing' },
  { id: 'DSP-044', store: 'HSR Layout', orders: 2, rider: 'Assigning', time: '12:55 PM', state: 'Upcoming' },
]

export const stores = [
  { id: 'Store 01', name: 'Indiranagar', position: [12.978, 77.64] as [number, number] },
  { id: 'Store 02', name: 'Koramangala', position: [12.935, 77.62] as [number, number] },
  { id: 'Store 03', name: 'CBD', position: [12.972, 77.594] as [number, number] },
]
