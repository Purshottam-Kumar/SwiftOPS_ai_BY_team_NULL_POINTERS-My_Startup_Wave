import { useCallback, useEffect, useRef, useState } from 'react'
import {
  SimulationApiError,
  benchmarkApi,
  comparisonApi,
  type BenchmarkComparisonResponse,
  type ComparisonResultsResponse,
  type DispatchPolicyName,
  type PresetScenarioId,
  type SimulationJobStatus,
  type SimulationRequest,
} from '../api/simulationClient'

export type ComparisonViewStatus = 'idle' | SimulationJobStatus

export const ALL_COMPARISON_POLICIES: DispatchPolicyName[] = [
  'baseline',
  'fairness_aware',
  'adaptive',
  'joint_store_rider',
]

const POLL_INTERVAL_MS = 500

function formatComparisonApiError(err: unknown): string {
  if (err instanceof SimulationApiError) {
    if (err.statusCode === 404) {
      return 'Comparison job not found (404). It may have expired after a server restart.'
    }
    if (err.statusCode === 409) {
      return 'Comparison results are not ready yet (409). Still waiting for completion.'
    }
    if (err.statusCode === 503) {
      return 'Simulation worker queue is at capacity (503). Please wait for active jobs to finish.'
    }
    if (err.statusCode >= 500) {
      return `Comparison failed on the server (500): ${err.message}`
    }
    return err.message
  }
  if (err instanceof Error) {
    return err.message
  }
  return 'An unexpected comparison error occurred.'
}

export function usePolicyComparison() {
  const [selectedPolicies, setSelectedPolicies] = useState<DispatchPolicyName[]>(
    ALL_COMPARISON_POLICIES,
  )
  const [status, setStatus] = useState<ComparisonViewStatus>('idle')
  const [jobId, setJobId] = useState<string | null>(null)
  const [results, setResults] = useState<ComparisonResultsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [validationError, setValidationError] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [presetScenario, setPresetScenario] = useState<PresetScenarioId>('A')
  const [benchmarkReport, setBenchmarkReport] =
    useState<BenchmarkComparisonResponse | null>(null)
  const [isBenchmarkLoading, setIsBenchmarkLoading] = useState(false)
  const [benchmarkError, setBenchmarkError] = useState<string | null>(null)

  const mounted = useRef(false)
  const runSequence = useRef(0)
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

  const togglePolicy = useCallback((policy: DispatchPolicyName) => {
    setValidationError(null)
    setSelectedPolicies((current) => {
      if (current.includes(policy)) {
        return current.filter((item) => item !== policy)
      }
      return ALL_COMPARISON_POLICIES.filter(
        (item) => item === policy || current.includes(item),
      )
    })
  }, [])

  const startComparison = useCallback(
    async (configuration: SimulationRequest) => {
      if (isSubmitting || status === 'queued' || status === 'running') {
        return
      }
      if (selectedPolicies.length < 2) {
        setValidationError('Select at least two dispatch policies to compare.')
        return
      }

      const {
        duration_minutes: durationMinutes,
        arrival_rate_per_hour: arrivalRate,
        seed,
        pickers_per_store: pickersPerStore,
        rider_speed_kmph: riderSpeedKmph,
      } = configuration.config
      const slaMinutes = configuration.sla_minutes

      if (
        ![
          durationMinutes,
          arrivalRate,
          seed,
          pickersPerStore,
          riderSpeedKmph,
          slaMinutes,
        ].every(Number.isFinite)
      ) {
        setValidationError('Enter finite numeric values for all simulation settings.')
        return
      }
      if (
        durationMinutes <= 0
        || arrivalRate < 0
        || slaMinutes <= 0
        || riderSpeedKmph <= 0
        || !Number.isInteger(seed)
        || !Number.isInteger(pickersPerStore)
        || pickersPerStore < 1
      ) {
        setValidationError(
          'Duration, SLA, and rider speed must be positive; seed and pickers must be valid integers.',
        )
        return
      }

      setValidationError(null)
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
      setError(null)
      setIsSubmitting(true)

      const controller = new AbortController()
      submitController.current = controller
      try {
        const accepted = await comparisonApi.start(
          {
            config: configuration.config,
            policies: selectedPolicies,
            sla_minutes: slaMinutes,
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
          setError(formatComparisonApiError(requestError))
        }
      } finally {
        if (mounted.current && sequence === runSequence.current) {
          setIsSubmitting(false)
        }
      }
    },
    [isSubmitting, selectedPolicies, status],
  )

  useEffect(() => {
    if (!jobId) {
      return
    }

    const sequence = runSequence.current
    const controller = new AbortController()
    let disposed = false
    pollController.current = controller

    const poll = async () => {
      let job: Awaited<ReturnType<typeof comparisonApi.getStatus>>
      try {
        job = await comparisonApi.getStatus(jobId, controller.signal)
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
          setError(formatComparisonApiError(pollError))
        }
        return
      }

      if (disposed || sequence !== runSequence.current) {
        return
      }

      if (job.status === 'completed') {
        try {
          const completedResults = await comparisonApi.getResults(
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
            setError(formatComparisonApiError(resultError))
          }
        }
        return
      }

      if (job.status === 'failed') {
        setError(job.error ?? 'The policy comparison job failed.')
        return
      }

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
  }, [jobId])

  const runPresetBenchmark = useCallback(
    async (scenario: PresetScenarioId = presetScenario, seed = 42) => {
      setIsBenchmarkLoading(true)
      setBenchmarkError(null)
      try {
        const report = await benchmarkApi.comparePreset(scenario, seed)
        if (mounted.current) {
          setBenchmarkReport(report)
        }
      } catch (err) {
        if (mounted.current) {
          setBenchmarkError(formatComparisonApiError(err))
        }
      } finally {
        if (mounted.current) {
          setIsBenchmarkLoading(false)
        }
      }
    },
    [presetScenario],
  )

  return {
    selectedPolicies,
    status,
    jobId,
    results,
    error,
    validationError,
    isSubmitting,
    presetScenario,
    benchmarkReport,
    isBenchmarkLoading,
    benchmarkError,
    setPresetScenario,
    togglePolicy,
    startComparison,
    runPresetBenchmark,
  }
}
