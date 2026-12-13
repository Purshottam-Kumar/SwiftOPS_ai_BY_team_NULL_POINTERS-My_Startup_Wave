import { useCallback, useEffect, useRef, useState } from 'react'
import {
  SimulationApiError,
  simulationApi,
  type DisruptionInjectionRequest,
  type DisruptionInjectionResponse,
  type SimulationJobStatus,
  type SimulationRequest,
  type SimulationResultsResponse,
  type SimulationSnapshot,
  type SimulationSnapshotsResponse,
} from '../api/simulationClient'

export type SimulationViewStatus = 'idle' | SimulationJobStatus
export type SnapshotRetrievalStatus = 'idle' | 'retrieving' | 'complete' | 'error'

export type SimulationState = {
  status: SimulationViewStatus
  jobId: string | null
  results: SimulationResultsResponse | null
  configuration: SimulationRequest
  submittedConfiguration: SimulationRequest | null
  configurationError: string | null
  snapshotHistory: SimulationSnapshot[]
  latestSnapshot: SimulationSnapshot | null
  snapshotRetrievalStatus: SnapshotRetrievalStatus
  snapshotRetentionGap: boolean
  snapshotError: string | null
  error: string | null
  isSubmitting: boolean
  isInjecting: boolean
  injectionError: string | null
  lastInjection: DisruptionInjectionResponse | null
  setConfiguration: (configuration: SimulationRequest) => void
  startSimulation: () => Promise<void>
  injectDisruption: (request: DisruptionInjectionRequest) => Promise<DisruptionInjectionResponse | null>
}

const DEFAULT_SIMULATION_REQUEST: SimulationRequest = {
  config: {
    duration_minutes: 240,
    seed: 42,
    arrival_rate_per_hour: 72,
    pickers_per_store: 2,
    rider_speed_kmph: 18,
  },
  dispatch_policy: 'adaptive',
  store_selection_policy: 'inventory_aware',
  sla_minutes: 30,
  snapshot_interval_minutes: 5,
  preset_scenario: 'A',
  engine_mode: 'swiftops',
  rider_disruption: {
    enabled: false,
    affected_fleet_percentage: 20,
    start_time_minutes: 60,
    duration_minutes: 30,
  },
  repositioning: {
    enabled: true,
    strategy: 'predictive_h3',
  },
}

const POLL_INTERVAL_MS = 500

function errorMessage(error: unknown): string {
  if (error instanceof SimulationApiError || error instanceof Error) {
    return error.message
  }
  return 'An unexpected simulation error occurred.'
}

export function useSimulation(): SimulationState {
  const [status, setStatus] = useState<SimulationViewStatus>('idle')
  const [jobId, setJobId] = useState<string | null>(null)
  const [results, setResults] = useState<SimulationResultsResponse | null>(null)
  const [configuration, setConfiguration] =
    useState<SimulationRequest>(DEFAULT_SIMULATION_REQUEST)
  const [submittedConfiguration, setSubmittedConfiguration] =
    useState<SimulationRequest | null>(null)
  const [configurationError, setConfigurationError] = useState<string | null>(null)
  const [snapshotHistory, setSnapshotHistory] = useState<SimulationSnapshot[]>([])
  const [latestSnapshot, setLatestSnapshot] = useState<SimulationSnapshot | null>(null)
  const [snapshotRetrievalStatus, setSnapshotRetrievalStatus] =
    useState<SnapshotRetrievalStatus>('idle')
  const [snapshotRetentionGap, setSnapshotRetentionGap] = useState(false)
  const [snapshotError, setSnapshotError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [isInjecting, setIsInjecting] = useState(false)
  const [injectionError, setInjectionError] = useState<string | null>(null)
  const [lastInjection, setLastInjection] = useState<DisruptionInjectionResponse | null>(null)

  const mounted = useRef(false)
  const runSequence = useRef(0)
  const snapshotCursor = useRef(0)
  const snapshotHistoryRef = useRef<SimulationSnapshot[]>([])
  const submitController = useRef<AbortController | null>(null)
  const pollController = useRef<AbortController | null>(null)
  const pollTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      submitController.current?.abort()
      pollController.current?.abort()
      if (pollTimer.current !== null) {
        clearTimeout(pollTimer.current)
      }
    }
  }, [])

  const recordSnapshots = useCallback((page: SimulationSnapshotsResponse) => {
    const bySequence = new Map(
      snapshotHistoryRef.current.map((snapshot) => [snapshot.sequence, snapshot]),
    )
    for (const snapshot of page.snapshots) {
      bySequence.set(snapshot.sequence, snapshot)
    }

    const orderedSnapshots = [...bySequence.values()]
      .sort((left, right) => left.sequence - right.sequence)
    snapshotHistoryRef.current = orderedSnapshots
    setSnapshotHistory(orderedSnapshots)
    setLatestSnapshot(orderedSnapshots.at(-1) ?? null)
    snapshotCursor.current = Math.max(
      snapshotCursor.current,
      page.next_sequence - 1,
      ...page.snapshots.map((snapshot) => snapshot.sequence),
    )
    if (page.retention_gap) {
      setSnapshotRetentionGap(true)
    }
    setSnapshotError(null)
  }, [])

  const startSimulation = useCallback(async () => {
    const request = configuration
    const disruption = request.rider_disruption
    const {
      duration_minutes: durationMinutes,
      arrival_rate_per_hour: arrivalRate,
      seed,
    } = request.config
    const interval = request.snapshot_interval_minutes
    const numericInputsAreValid = [
      durationMinutes,
      arrivalRate,
      seed,
      interval,
    ].every(Number.isFinite)
    if (!numericInputsAreValid) {
      setConfigurationError('Enter finite numeric values for all simulation settings.')
      return
    }
    if (durationMinutes <= 0 || arrivalRate < 0 || interval <= 0) {
      setConfigurationError(
        'Duration and snapshot interval must be greater than zero; arrival rate cannot be negative.',
      )
      return
    }
    if (!Number.isInteger(seed)) {
      setConfigurationError('Random seed must be an integer.')
      return
    }
    if (disruption?.enabled) {
      if (
        !Number.isFinite(disruption.start_time_minutes)
        || !Number.isFinite(disruption.duration_minutes)
      ) {
        setConfigurationError(
          'Enter finite numeric values for the rider disruption window.',
        )
        return
      }
      if (
        disruption.start_time_minutes < 0
        || disruption.duration_minutes <= 0
        || disruption.start_time_minutes + disruption.duration_minutes >= durationMinutes
      ) {
        setConfigurationError(
          'The outage must start at or after 0, have a positive duration, and end strictly before the simulation duration.',
        )
        return
      }
      if (
        disruption.affected_fleet_percentage !== 20
        && disruption.affected_fleet_percentage !== 40
      ) {
        setConfigurationError('Affected fleet must be 20% or 40%.')
        return
      }
    }
    if (Math.ceil(durationMinutes / interval) + 2 > 1000) {
      setConfigurationError(
        'This duration and snapshot interval exceed the backend limit of 1,000 snapshots.',
      )
      return
    }
    const usesJointPolicy =
      request.dispatch_policy === 'joint_store_rider'
      || request.store_selection_policy === 'joint_store_rider'
    if (
      usesJointPolicy
      && !(
        request.dispatch_policy === 'joint_store_rider'
        && request.store_selection_policy === 'joint_store_rider'
      )
    ) {
      setConfigurationError(
        'Joint store-rider dispatch and store selection must be selected together.',
      )
      return
    }

    setConfigurationError(null)
    const sequence = ++runSequence.current
    submitController.current?.abort()
    pollController.current?.abort()
    if (pollTimer.current !== null) {
      clearTimeout(pollTimer.current)
      pollTimer.current = null
    }

    setStatus('queued')
    setJobId(null)
    setResults(null)
    snapshotCursor.current = 0
    snapshotHistoryRef.current = []
    setSnapshotHistory([])
    setLatestSnapshot(null)
    setSnapshotRetrievalStatus('retrieving')
    setSnapshotRetentionGap(false)
    setSnapshotError(null)
    setError(null)
    setInjectionError(null)
    setLastInjection(null)
    setIsSubmitting(true)
    setSubmittedConfiguration(request)

    const controller = new AbortController()
    submitController.current = controller
    try {
      const accepted = await simulationApi.start(
        {
          ...request,
          rider_disruption: disruption?.enabled ? request.rider_disruption : undefined,
          repositioning: request.repositioning?.enabled ? request.repositioning : undefined,
        },
        controller.signal,
      )
      if (!mounted.current || sequence !== runSequence.current) {
        return
      }
      setJobId(accepted.job_id)
      setStatus(accepted.status)
    } catch (requestError) {
      if (
        !controller.signal.aborted
        && mounted.current
        && sequence === runSequence.current
      ) {
        setStatus('failed')
        setSnapshotRetrievalStatus('error')
        setError(errorMessage(requestError))
      }
    } finally {
      if (mounted.current && sequence === runSequence.current) {
        setIsSubmitting(false)
      }
    }
  }, [configuration])

  useEffect(() => {
    if (!jobId) {
      return
    }

    const sequence = runSequence.current
    const controller = new AbortController()
    let disposed = false
    pollController.current = controller

    const poll = async () => {
      let job: Awaited<ReturnType<typeof simulationApi.getStatus>>
      try {
        job = await simulationApi.getStatus(jobId, controller.signal)
        if (disposed || sequence !== runSequence.current) {
          return
        }
        setStatus(job.status)
      } catch (pollError) {
        if (
          !disposed
          && !controller.signal.aborted
          && sequence === runSequence.current
        ) {
          setStatus('failed')
          setSnapshotRetrievalStatus('error')
          setError(errorMessage(pollError))
        }
        return
      }

      if (disposed || sequence !== runSequence.current) {
        return
      }

      let snapshotsRetrieved = false
      try {
        const page = await simulationApi.getSnapshots(
          jobId,
          snapshotCursor.current,
          controller.signal,
        )
        if (disposed || sequence !== runSequence.current) {
          return
        }
        recordSnapshots(page)
        snapshotsRetrieved = true
      } catch (snapshotFetchError) {
        if (!controller.signal.aborted && !disposed) {
          setSnapshotError(errorMessage(snapshotFetchError))
        }
      }

      if (job.status === 'completed') {
        setSnapshotRetrievalStatus(snapshotsRetrieved ? 'complete' : 'error')
        if (job.error) {
          setError(job.error)
        }
        try {
          const completedResults = await simulationApi.getResults(
            jobId,
            controller.signal,
          )
          if (!disposed && sequence === runSequence.current) {
            setResults(completedResults)
            setStatus('completed')
          }
        } catch (resultError) {
          if (
            !disposed
            && !controller.signal.aborted
            && sequence === runSequence.current
          ) {
            setStatus('failed')
            setError(errorMessage(resultError))
          }
        }
        return
      }

      if (job.status === 'failed') {
        setSnapshotRetrievalStatus(snapshotsRetrieved ? 'complete' : 'error')
        setError(job.error ?? 'The simulation failed.')
        return
      }

      setSnapshotRetrievalStatus('retrieving')
      pollTimer.current = setTimeout(() => {
        void poll()
      }, POLL_INTERVAL_MS)
    }

    void poll()
    return () => {
      disposed = true
      controller.abort()
      if (pollTimer.current !== null) {
        clearTimeout(pollTimer.current)
        pollTimer.current = null
      }
    }
  }, [jobId, recordSnapshots])

  const injectDisruption = useCallback(
    async (request: DisruptionInjectionRequest): Promise<DisruptionInjectionResponse | null> => {
      if (!jobId) {
        setInjectionError('Run or select a simulation job before injecting a disruption.')
        return null
      }
      setIsInjecting(true)
      setInjectionError(null)
      try {
        const response = await simulationApi.injectDisruption(jobId, request)
        if (!mounted.current) {
          return null
        }
        setLastInjection(response)
        if (response.status === 'applied') {
          snapshotCursor.current = 0
          snapshotHistoryRef.current = []
          const [page, completedResults] = await Promise.all([
            simulationApi.getSnapshots(jobId, 0),
            simulationApi.getResults(jobId),
          ])
          if (mounted.current) {
            recordSnapshots(page)
            setResults(completedResults)
          }
        }
        return response
      } catch (err) {
        if (mounted.current) {
          setInjectionError(errorMessage(err))
        }
        return null
      } finally {
        if (mounted.current) {
          setIsInjecting(false)
        }
      }
    },
    [jobId, recordSnapshots],
  )

  return {
    status,
    jobId,
    results,
    configuration,
    submittedConfiguration,
    configurationError,
    snapshotHistory,
    latestSnapshot,
    snapshotRetrievalStatus,
    snapshotRetentionGap,
    snapshotError,
    error,
    isSubmitting,
    isInjecting,
    injectionError,
    lastInjection,
    setConfiguration,
    startSimulation,
    injectDisruption,
  }
}
