import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from 'react'
import {
  generateVirtualFogNodes,
  generateVirtualFogTasks,
  clearVirtualFogNodes,
  clearVirtualFogTasks,
  regenerateVirtualFogNodes,
  getVirtualFogAlgorithms,
  getVirtualFogExperiments,
  getVirtualFogExperiment,
  getVirtualFogBenchmark,
  getVirtualFogBenchmarkResults,
  getVirtualFogBenchmarks,
  getVirtualFogNodes,
  getVirtualFogObservations,
  getVirtualFogTasks,
  getVirtualFogBenchmarkRunsCsvUrl,
  getVirtualFogBenchmarkSummaryCsvUrl,
  getVirtualFogCsvUrl,
  runVirtualFogExperiment,
  startVirtualFogBenchmark,
  type Algorithm,
  type AdaptiveObjective,
  type RealMeasurement,
  type VirtualFogAlgorithmSummary,
  type VirtualFogBenchmark,
  type VirtualFogBenchmarkRun,
  type VirtualFogEngine,
  type VirtualFogExperiment,
  type VirtualFogNode,
  type VirtualFogOperation,
  type VirtualFogTask,
} from './api'
import { StatusBadge } from './components/SharedShell'
import './VirtualFogLab.css'

const operationLabels: Record<VirtualFogOperation, string> = {
  air_quality_classification: 'Air-quality classification',
  anomaly_analysis: 'Anomaly analysis',
  trend_analysis: 'Pollution trend analysis',
  regional_aggregation: 'Regional aggregation',
  sensor_data_processing: 'Sensor data processing',
}
const chartColors = ['#52d3a2', '#5da9ff', '#f3bd62', '#c08bff', '#ff7a91', '#69d3dc', '#f68c55', '#8fa4bf']

function seededRandom(seed: number) {
  let state = seed >>> 0
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0
    return state / 0x100000000
  }
}

function seededShuffle<T>(values: T[], seed: number): T[] {
  const random = seededRandom(seed)
  const shuffled = [...values]
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const target = Math.floor(random() * (index + 1))
    ;[shuffled[index], shuffled[target]] = [shuffled[target], shuffled[index]]
  }
  return shuffled
}

function NumberField({
  label,
  name,
  defaultValue,
  value,
  onChange,
  min = 0,
  max,
  step = 1,
  disabled = false,
}: {
  label: string
  name: string
  defaultValue?: number
  value?: string
  onChange?: (event: ChangeEvent<HTMLInputElement>) => void
  min?: number
  max?: number
  step?: number
  disabled?: boolean
}) {
  return (
    <label className="vfl-field">
      <span>{label}</span>
      <input
        name={name}
        type="number"
        defaultValue={value === undefined ? defaultValue ?? '' : undefined}
        value={value}
        onChange={onChange}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
      />
    </label>
  )
}

function MetricChart({
  title,
  values,
  suffix = '',
}: {
  title: string
  values: Array<{ label: string; value: number | null; color?: string }>
  suffix?: string
}) {
  const maximum = Math.max(1, ...values.map((entry) => entry.value ?? 0))
  return (
    <article className="vfl-chart panel">
      <h3>{title}</h3>
      {values.length === 0 ? (
        <p className="vfl-empty">Run an experiment to populate this chart.</p>
      ) : (
        <div className="vfl-bars">
          {values.map((entry) => (
            <div className="vfl-bar-row" key={`${entry.label}-${title}`}>
              <span className="vfl-bar-label" title={entry.label}>{entry.label}</span>
              <div className="vfl-bar-track">
                <span
                  className="vfl-bar-fill"
                  style={{
                    width: `${entry.value === null ? 0 : Math.max(2, (entry.value / maximum) * 100)}%`,
                    background: entry.color,
                  }}
                />
              </div>
              <strong>{entry.value === null ? '—' : `${entry.value.toFixed(2)}${suffix}`}</strong>
            </div>
          ))}
        </div>
      )}
    </article>
  )
}

function CollapsibleMetricChart({
  title,
  values,
  suffix = '',
}: {
  title: string
  values: Array<{ label: string; value: number | null; color?: string }>
  suffix?: string
}) {
  return (
    <details className="vfl-collapsible vfl-chart-collapsible">
      <summary>{title} ({values.length} series)</summary>
      <MetricChart title={title} values={values} suffix={suffix} />
    </details>
  )
}

function algorithmSummaries(experiment: VirtualFogExperiment): VirtualFogAlgorithmSummary[] {
  return experiment.results.algorithms
}

function SimulationMetric({
  summary,
  metric,
  label,
}: {
  summary: VirtualFogAlgorithmSummary
  metric: string
  label: string
}) {
  const value = summary.simulated_metrics?.[metric]
  const availability = summary.metric_availability?.[metric]
  return (
    <small title={availability?.reason ?? undefined}>
      {label}: {typeof value === 'number' && Number.isFinite(value)
        ? `${value.toFixed(3)} ${availability?.unit ?? ''}`
        : '—'}
      {' · '}{availability?.status ?? 'UNAVAILABLE'}
      {availability?.reason ? ` · ${availability.reason}` : ''}
    </small>
  )
}

export default function VirtualFogLab({
  initialEngine,
}: {
  initialEngine?: VirtualFogEngine
} = {}) {
  const [nodes, setNodes] = useState<VirtualFogNode[]>([])
  const [observations, setObservations] = useState<RealMeasurement[]>([])
  const [observationTotal, setObservationTotal] = useState(0)
  const [tasks, setTasks] = useState<VirtualFogTask[]>([])
  const [algorithms, setAlgorithms] = useState<Array<{ id: Algorithm; label: string }>>([])
  const [experiments, setExperiments] = useState<VirtualFogExperiment[]>([])
  const [benchmarks, setBenchmarks] = useState<VirtualFogBenchmark[]>([])
  const [current, setCurrent] = useState<VirtualFogExperiment | null>(null)
  const [currentBenchmark, setCurrentBenchmark] = useState<VirtualFogBenchmark | null>(null)
  const [selectedBenchmarkId, setSelectedBenchmarkId] = useState<string | null>(null)
  const [benchmarkEngine, setBenchmarkEngine] = useState<'python' | 'ifogsim2' | 'both'>('python')
  const [benchmarkWorkloadMode, setBenchmarkWorkloadMode] = useState<'openaq' | 'synthetic'>('openaq')
  const [benchmarkIncludeAdaptive, setBenchmarkIncludeAdaptive] = useState(false)
  const [benchmarkAdaptiveObjective, setBenchmarkAdaptiveObjective] =
    useState<AdaptiveObjective>('balanced')
  const [benchmarkFaultScenario, setBenchmarkFaultScenario] = useState(false)
  const [benchmarkFaultNodeId, setBenchmarkFaultNodeId] = useState('')
  const [benchmarkFaultTaskIndex, setBenchmarkFaultTaskIndex] = useState('1')
  const [benchmarkBusy, setBenchmarkBusy] = useState(false)
  const [selectedObservations, setSelectedObservations] = useState<number[]>([])
  const [selectedNodes, setSelectedNodes] = useState<string[]>([])
  const [selectedTasks, setSelectedTasks] = useState<string[]>([])
  const [selectedOperations, setSelectedOperations] = useState<VirtualFogOperation[]>([
    'air_quality_classification',
  ])
  const [selectedAlgorithms, setSelectedAlgorithms] = useState<Algorithm[]>([])
  const [selectedEngine, setSelectedEngine] = useState<VirtualFogEngine>(
    initialEngine ?? 'python',
  )
  const [schedulingMode, setSchedulingMode] = useState<'manual' | 'adaptive'>('manual')
  const [adaptiveObjective, setAdaptiveObjective] =
    useState<AdaptiveObjective>('balanced')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [randomSeed, setRandomSeed] = useState(20261207)
  const [workloadValues, setWorkloadValues] = useState({
    required_cpu_cores: '',
    required_memory_mb: '',
    required_storage_mb: '',
    network_payload_mb: '',
    network_bandwidth_mbps: '',
  })
  const [randomObservationCount, setRandomObservationCount] = useState(10)

  const loadLatestObservations = useCallback(async () => {
    return getVirtualFogObservations(500, 0)
  }, [])

  const refresh = useCallback(async () => {
    const [nodesResponse, observationsResponse, tasksResponse, algorithmsResponse, experimentsResponse, benchmarksResponse] =
      await Promise.all([
        getVirtualFogNodes(),
        loadLatestObservations(),
        getVirtualFogTasks(),
        getVirtualFogAlgorithms(),
        getVirtualFogExperiments(),
        getVirtualFogBenchmarks(),
      ])
    setNodes(nodesResponse.nodes)
    setObservations(observationsResponse.observations)
    setObservationTotal(observationsResponse.total)
    setTasks(tasksResponse.tasks)
    setAlgorithms(algorithmsResponse.algorithms)
    setExperiments(experimentsResponse.experiments)
    setBenchmarks(benchmarksResponse.benchmarks)
    setSelectedNodes((previous) =>
      previous.length > 0
        ? previous.filter((id) => nodesResponse.nodes.some((node) => node.node_id === id))
        : nodesResponse.nodes.map((node) => node.node_id),
    )
    setSelectedAlgorithms((previous) =>
      previous.length > 0 ? previous.filter((id) => algorithmsResponse.algorithms.some((item) => item.id === id)) : algorithmsResponse.algorithms.map((item) => item.id),
    )
    setSelectedTasks((previous) =>
      previous.filter((id) => tasksResponse.tasks.some((task) => task.task_id === id)),
    )
  }, [loadLatestObservations])

  useEffect(() => {
    let active = true
    void Promise.all([
      getVirtualFogNodes(),
      loadLatestObservations(),
      getVirtualFogTasks(),
      getVirtualFogAlgorithms(),
      getVirtualFogExperiments(),
      getVirtualFogBenchmarks(),
    ])
      .then(([nodesResponse, observationsResponse, tasksResponse, algorithmsResponse, experimentsResponse, benchmarksResponse]) => {
        if (!active) return
        setNodes(nodesResponse.nodes)
        setObservations(observationsResponse.observations)
        setObservationTotal(observationsResponse.total)
        setTasks(tasksResponse.tasks)
        setAlgorithms(algorithmsResponse.algorithms)
        setExperiments(experimentsResponse.experiments)
        setBenchmarks(benchmarksResponse.benchmarks)
        setSelectedNodes(nodesResponse.nodes.map((node) => node.node_id))
        setSelectedAlgorithms(algorithmsResponse.algorithms.map((item) => item.id))
        setSelectedTasks(tasksResponse.tasks.map((task) => task.task_id))
        const latestExperiment = experimentsResponse.experiments[0]
        if (latestExperiment) {
          void getVirtualFogExperiment(latestExperiment.experiment_id)
            .then((response) => {
              if (active) setCurrent(response.experiment)
            })
            .catch((loadError: unknown) => {
              if (active) {
                setError(
                  loadError instanceof Error
                    ? loadError.message
                    : 'Unable to load the latest saved experiment.',
                )
              }
            })
        }
      })
      .catch((loadError: unknown) => {
        if (active) setError(loadError instanceof Error ? loadError.message : 'Unable to load Virtual Fog Lab.')
      })
    return () => {
      active = false
    }
  }, [loadLatestObservations])

  useEffect(() => {
    if (!selectedBenchmarkId || currentBenchmark?.status !== 'running') return
    let active = true
    let timer: number | undefined
    const poll = async () => {
      try {
        const response = await getVirtualFogBenchmark(selectedBenchmarkId)
        if (!active) return
        setCurrentBenchmark(response.benchmark)
        if (response.benchmark.status === 'running') {
          timer = window.setTimeout(() => void poll(), 1000)
          return
        }
        const detailed = await getVirtualFogBenchmarkResults(selectedBenchmarkId)
        if (!active) return
        setCurrentBenchmark(detailed.benchmark)
        setBenchmarks((previous) => [
          detailed.benchmark,
          ...previous.filter((item) => item.benchmark_id !== selectedBenchmarkId),
        ])
      } catch (pollError) {
        if (active) {
          setError(pollError instanceof Error ? pollError.message : 'Unable to refresh benchmark progress.')
          timer = window.setTimeout(() => void poll(), 3000)
        }
      }
    }
    timer = window.setTimeout(() => void poll(), 1000)
    return () => {
      active = false
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [selectedBenchmarkId, currentBenchmark?.status, currentBenchmark?.completed_runs])

  const perform = async (action: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await action()
      await refresh()
    } catch (actionError) {
      setError(actionError instanceof Error ? actionError.message : 'Virtual Fog Lab request failed.')
    } finally {
      setBusy(false)
    }
  }

  const handleGenerateNodes = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const overrides = Object.fromEntries(
      ['cpu_cores', 'ram_mb', 'storage_gb', 'network_latency_ms', 'bandwidth_mbps']
        .filter((name) => String(data.get(name) ?? '').trim() !== '')
        .map((name) => [name, Number(data.get(name))]),
    )
    void perform(async () => {
      const response = await generateVirtualFogNodes({
        count: Number(data.get('count')),
        hardware_profile: String(data.get('hardware_profile')) as 'homogeneous' | 'heterogeneous' | 'edge_cloud',
        utilization: String(data.get('utilization')) as 'low' | 'variable' | 'high',
        overrides,
        availability_percent: Number(data.get('availability_percent')),
        randomize: data.get('randomize') === 'on',
        random_seed: Number(data.get('random_seed')),
      })
      setNodes(response.nodes)
      setSelectedNodes(response.nodes.map((node) => node.node_id))
      setNotice(`Generated and saved virtual devices with random seed ${response.random_seed}.`)
    })
  }

  const handleGenerateTasks = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void perform(async () => {
      if (observations.length === 0) {
        throw new Error('No stored OpenAQ observations are available. Refresh OpenAQ in Environmental Sensors first.')
      }
      if (selectedObservations.length === 0) {
        throw new Error('Select one or more actual OpenAQ observations, or use Select All observations.')
      }
      if (selectedOperations.length === 0) {
        throw new Error('Select at least one processing operation.')
      }
      const response = await generateVirtualFogTasks({
        count: Number(new FormData(event.currentTarget).get('task_count')),
        operations: selectedOperations,
        measurement_ids: selectedObservations,
        random_seed: Number(new FormData(event.currentTarget).get('random_seed')),
        observations_per_task: Number(
          new FormData(event.currentTarget).get('observations_per_task'),
        ),
      })
      setTasks(response.tasks)
      setSelectedTasks(response.tasks.map((task) => task.task_id))
      setNotice(`${response.created_count} new task(s) created; ${response.duplicate_count} duplicate(s) reused.`)
    })
  }

  const handleRun = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void perform(async () => {
      if (selectedAlgorithms.length === 0) throw new Error('Select at least one scheduling algorithm.')
      if (selectedTasks.length === 0) throw new Error('Select one or more generated tasks to run.')
      const data = new FormData(event.currentTarget)
      const taskLimit = selectedEngine === 'ifogsim2' ? 500 : 100
      if (selectedTasks.length > taskLimit) {
        throw new Error(`Select at most ${taskLimit} tasks per experiment. Currently selected: ${selectedTasks.length}.`)
      }
      const processingRepetitions =
        selectedEngine === 'ifogsim2'
          ? 1
          : Number(data.get('processing_repetitions'))
      const repetitions = Number(data.get('repetitions'))
      const operationCount =
        selectedTasks.length * selectedAlgorithms.length * processingRepetitions * repetitions
      if (operationCount > 100_000) {
        throw new Error('This run exceeds the 100,000-operation safety limit. Reduce tasks, algorithms, or repetitions.')
      }
      const seed = Number(data.get('random_seed'))
      const requirements = {
        ...(String(data.get('required_cpu_cores') ?? '').trim()
          ? { cpu_cores: Number(data.get('required_cpu_cores')) }
          : {}),
        ...(String(data.get('required_memory_mb') ?? '').trim()
          ? { memory_mb: Number(data.get('required_memory_mb')) }
          : {}),
        ...(String(data.get('required_storage_mb') ?? '').trim()
          ? { storage_mb: Number(data.get('required_storage_mb')) }
          : {}),
        ...(String(data.get('network_payload_mb') ?? '').trim()
          ? { network_payload_mb: Number(data.get('network_payload_mb')) }
          : {}),
        ...(String(data.get('network_bandwidth_mbps') ?? '').trim()
          ? { network_bandwidth_mbps: Number(data.get('network_bandwidth_mbps')) }
          : {}),
      }
      const response = await runVirtualFogExperiment({
        engine: selectedEngine,
        algorithms: selectedAlgorithms,
        scheduling_mode: schedulingMode,
        adaptive_objective: adaptiveObjective,
        repetitions,
        processing_repetitions: processingRepetitions,
        concurrent_tasks: Number(data.get('concurrent_tasks')),
        selected_node_ids: selectedNodes,
        random_seed: seed,
        task_ids: selectedTasks,
        requirements: {
          ...requirements,
          ...(String(data.get('deadline_seconds') ?? '').trim()
            ? { deadline_seconds: Number(data.get('deadline_seconds')) }
            : {}),
        },
      })
      setCurrent(response.experiment)
      if (response.experiment.status === 'failed') {
        setError(
          response.experiment.errors?.[0]?.message
            ?? 'The iFogSim2 experiment failed; no Python fallback was used.',
        )
      } else {
        setNotice(
          `Saved ${response.experiment.engine} virtual experiment ${response.experiment.name} (seed ${response.experiment.configuration.random_seed}).`,
        )
        if (response.experiment.errors?.length) {
          setError(
            `Some iFogSim2 runs failed: ${response.experiment.errors[0].message}`,
          )
        }
      }
    })
  }

  const handleStartBenchmark = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    if (selectedAlgorithms.length === 0) {
      setError('Select at least one existing scheduling algorithm for the benchmark.')
      return
    }
    if (selectedNodes.length === 0 || (benchmarkWorkloadMode === 'openaq' && selectedTasks.length === 0)) {
      setError('Select at least one virtual device template and, for OpenAQ mode, one persisted task.')
      return
    }
    const parseCounts = (value: FormDataEntryValue | null, label: string, maximum: number) => {
      const entries = String(value ?? '')
        .split(',')
        .map((item) => item.trim())
      if (entries.length === 0 || entries.some((item) => !/^\d+$/.test(item))) {
        throw new Error(`${label} must be a comma-separated list of positive integers.`)
      }
      const counts = [...new Set(entries.map(Number))]
      if (counts.some((count) => count < 1 || count > maximum)) {
        throw new Error(`${label} values must be between 1 and ${maximum}.`)
      }
      return counts
    }
    let taskCounts: number[]
    let deviceCounts: number[]
    try {
      taskCounts = parseCounts(
        data.get('benchmark_task_counts'),
        'Task counts',
        benchmarkWorkloadMode === 'synthetic' ? 500 : 100,
      )
      deviceCounts = parseCounts(data.get('benchmark_device_counts'), 'Device counts', 50)
    } catch (validationError) {
      setError(validationError instanceof Error ? validationError.message : 'Invalid scale profile.')
      return
    }
    const scaleProfiles = taskCounts.flatMap((taskCount) =>
      deviceCounts.map((deviceCount) => ({
        name: `tasks-${taskCount}-devices-${deviceCount}`,
        task_count: taskCount,
        device_count: deviceCount,
      })),
    )
    if (scaleProfiles.length > 20) {
      setError('A scale matrix may contain no more than 20 task/device combinations.')
      return
    }
    const repetitions = Number(data.get('benchmark_repetitions'))
    const concurrentTasks = Number(data.get('benchmark_concurrent_tasks'))
    const timeoutSeconds = Number(data.get('benchmark_timeout_seconds'))
    if (benchmarkWorkloadMode === 'openaq' && Math.max(...taskCounts) > selectedTasks.length) {
      setError('OpenAQ task counts cannot exceed the selected persisted tasks.')
      return
    }
    const requirements = {
      ...(workloadValues.required_cpu_cores.trim()
        ? { cpu_cores: Number(workloadValues.required_cpu_cores) }
        : {}),
      ...(workloadValues.required_memory_mb.trim()
        ? { memory_mb: Number(workloadValues.required_memory_mb) }
        : {}),
      ...(workloadValues.required_storage_mb.trim()
        ? { storage_mb: Number(workloadValues.required_storage_mb) }
        : {}),
      ...(workloadValues.network_payload_mb.trim()
        ? { network_payload_mb: Number(workloadValues.network_payload_mb) }
        : {}),
      ...(workloadValues.network_bandwidth_mbps.trim()
        ? { network_bandwidth_mbps: Number(workloadValues.network_bandwidth_mbps) }
        : {}),
    }
    const engines = benchmarkEngine === 'both'
      ? ['python', 'ifogsim2'] as const
      : [benchmarkEngine] as const
    let faultInjections: Array<{
      before_task_id: string
      node_id: string
      available: boolean
    }> = []
    if (benchmarkFaultScenario) {
      if (benchmarkEngine !== 'python' || scaleProfiles.length !== 1) {
        setError('Controlled fault comparisons require Python only and exactly one scale profile.')
        return
      }
      const taskBoundary = Number(benchmarkFaultTaskIndex)
      if (
        !Number.isInteger(taskBoundary)
        || taskBoundary < 0
        || taskBoundary >= taskCounts[0]
        || taskBoundary % concurrentTasks !== 0
      ) {
        setError(`Choose a task boundary between 0 and ${taskCounts[0] - 1} that starts a batch of ${concurrentTasks}.`)
        return
      }
      const profileTasks = benchmarkWorkloadMode === 'openaq'
        ? selectedTasks
          .map((taskId) => tasks.find((task) => task.task_id === taskId))
          .filter((task): task is VirtualFogTask => task !== undefined)
          .filter((task) => {
            const profile = String(data.get('benchmark_workload_profile'))
            return profile === 'selected_mix' || task.operation === profile
          })
          .slice(0, taskCounts[0])
        : []
      const beforeTaskId = benchmarkWorkloadMode === 'openaq'
        ? profileTasks[taskBoundary]?.task_id
        : `synthetic-${String(randomSeed).padStart(10, '0')}-${String(taskBoundary + 1).padStart(4, '0')}`
      const faultNodeId = selectedNodes.includes(benchmarkFaultNodeId)
        ? benchmarkFaultNodeId
        : selectedNodes[0]
      const faultNode = nodes.find((node) => node.node_id === faultNodeId)
      if (!beforeTaskId || !faultNode || !faultNode.config.online) {
        setError('Select an online device and a task boundary in the canonical workload for the controlled outage.')
        return
      }
      faultInjections = [{
        before_task_id: beforeTaskId,
        node_id: faultNodeId,
        available: false,
      }]
    }
    setBenchmarkBusy(true)
    setError(null)
    setNotice(null)
    void startVirtualFogBenchmark({
      engines: [...engines],
      algorithms: selectedAlgorithms,
      repetitions,
      random_seed: randomSeed,
      selected_node_ids: selectedNodes,
      ...(benchmarkWorkloadMode === 'openaq' ? { selected_task_ids: selectedTasks } : {}),
      workload_mode: benchmarkWorkloadMode,
      ...(benchmarkWorkloadMode === 'synthetic'
        ? { synthetic_profile: String(data.get('benchmark_synthetic_profile')) as 'balanced' | 'traffic_monitoring' | 'healthcare_monitoring' | 'industrial_iot' }
        : {}),
      scale_profiles: scaleProfiles,
      workload_profile: String(data.get('benchmark_workload_profile')) as 'selected_mix' | VirtualFogOperation,
      requirements,
      concurrent_tasks: concurrentTasks,
      simulation_timeout_seconds: timeoutSeconds,
      include_adaptive: benchmarkIncludeAdaptive,
      adaptive_objective: benchmarkAdaptiveObjective,
      ...(faultInjections.length ? { fault_injections: faultInjections } : {}),
      ifogsim2_parameters: {
        mips_per_core: Number(data.get('benchmark_mips_per_core')),
        busy_watts_per_core: Number(data.get('benchmark_busy_watts')),
        idle_watts_per_core: Number(data.get('benchmark_idle_watts')),
        processing_rate: Number(data.get('benchmark_processing_rate')),
      },
    })
      .then(async ({ benchmark }) => {
        setSelectedBenchmarkId(benchmark.benchmark_id)
        setCurrentBenchmark(benchmark)
        setBenchmarks((previous) => [
          benchmark,
          ...previous.filter((item) => item.benchmark_id !== benchmark.benchmark_id),
        ])
        setNotice(`Started benchmark ${benchmark.benchmark_id} with ${benchmark.total_runs} run(s).`)
        if (benchmark.status !== 'running') {
          const detailed = await getVirtualFogBenchmarkResults(benchmark.benchmark_id)
          setCurrentBenchmark(detailed.benchmark)
        }
      })
      .catch((benchmarkError: unknown) => {
        setError(benchmarkError instanceof Error ? benchmarkError.message : 'Unable to start the benchmark.')
      })
      .finally(() => setBenchmarkBusy(false))
  }

  const loadBenchmark = async (benchmarkId: string) => {
    setError(null)
    try {
      const response = await getVirtualFogBenchmark(benchmarkId)
      setSelectedBenchmarkId(benchmarkId)
      if (response.benchmark.status === 'running') {
        setCurrentBenchmark(response.benchmark)
      } else {
        const detailed = await getVirtualFogBenchmarkResults(benchmarkId)
        setCurrentBenchmark(detailed.benchmark)
      }
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : 'Unable to load benchmark history.')
    }
  }

  const handleClearTasks = () => {
    if (tasks.length === 0 || busy) return
    if (!window.confirm(`Clear all ${tasks.length} generated Virtual Fog Lab tasks? Saved experiment reports and virtual devices will be kept.`)) return
    void perform(async () => {
      const response = await clearVirtualFogTasks()
      setTasks([])
      setSelectedTasks([])
      setNotice(`Cleared ${response.deleted_count} Virtual Fog Lab task(s). Saved experiments and virtual devices were kept.`)
    })
  }

  const handleClearNodes = () => {
    if (nodes.length === 0 || busy) return
    if (!window.confirm(`Clear all ${nodes.length} virtual devices? Saved experiments and generated tasks will be kept.`)) return
    void perform(async () => {
      const response = await clearVirtualFogNodes()
      setNodes([])
      setSelectedNodes([])
      setNotice(`Cleared ${response.deleted_count} virtual device(s). Saved experiments and generated tasks were kept.`)
    })
  }

  const summaries = current ? algorithmSummaries(current) : []
  const bestByMetric = current
    ? [
        {
          label: 'Lowest virtual CPU utilization',
          direction: 'min' as const,
          value: (summary: VirtualFogAlgorithmSummary) => summary.average_cpu_utilization_percent,
          format: (value: number) => `${value.toFixed(2)}%`,
        },
        {
          label: 'Lowest virtual RAM utilization',
          direction: 'min' as const,
          value: (summary: VirtualFogAlgorithmSummary) => summary.average_ram_utilization_percent,
          format: (value: number) => `${value.toFixed(2)}%`,
        },
        {
          label: 'Fastest measured processing',
          direction: 'min' as const,
          value: (summary: VirtualFogAlgorithmSummary) => summary.average_processing_duration_ms ?? null,
          format: (value: number) => `${value.toFixed(3)} ms`,
        },
        {
          label: 'Lowest scheduling overhead',
          direction: 'min' as const,
          value: (summary: VirtualFogAlgorithmSummary) => summary.average_scheduling_overhead_ms,
          format: (value: number) => `${value.toFixed(3)} ms`,
        },
        {
          label: 'Highest throughput',
          direction: 'max' as const,
          value: (summary: VirtualFogAlgorithmSummary) => summary.throughput_tasks_per_second,
          format: (value: number) => `${value.toFixed(3)} tasks/s`,
        },
        {
          label: 'Highest task completion rate',
          direction: 'max' as const,
          value: (summary: VirtualFogAlgorithmSummary) => summary.success_rate_percent,
          format: (value: number) => `${value.toFixed(2)}%`,
        },
        {
          label: 'Fewest rejected tasks',
          direction: 'min' as const,
          value: (summary: VirtualFogAlgorithmSummary) => summary.rejected_task_count,
          format: (value: number) => `${value} rejected`,
        },
      ]
        .map((metric) => {
          const candidates = summaries
            .map((summary) => ({ summary, value: metric.value(summary) }))
            .filter(
              (item): item is { summary: VirtualFogAlgorithmSummary; value: number } =>
                typeof item.value === 'number' && Number.isFinite(item.value),
            )
          const bestValue = candidates.length
            ? candidates.reduce(
                (best, item) =>
                  metric.direction === 'min'
                    ? Math.min(best, item.value)
                    : Math.max(best, item.value),
                candidates[0].value,
              )
            : null
          return {
            label: metric.label,
            result: bestValue === null
              ? null
              : {
                  value: metric.format(bestValue),
                  algorithms: candidates
                    .filter((item) => item.value === bestValue)
                    .map((item) => item.summary.algorithm_label),
                },
          }
        })
    : []
  const chartValues = (field: keyof VirtualFogAlgorithmSummary) =>
    summaries.map((summary, index) => ({
      label: summary.algorithm_label,
      value: (summary[field] as number | null | undefined) ?? null,
      color: chartColors[index % chartColors.length],
    }))
  const nodeDistribution = summaries.flatMap((summary, index) =>
    Object.entries(summary.node_task_counts).map(([nodeId, count]) => ({
      label: `${summary.algorithm_label} · ${nodes.find((node) => node.node_id === nodeId)?.name ?? nodeId}`,
      value: count,
      color: chartColors[index % chartColors.length],
    })),
  )
  const nodeResources = summaries.flatMap((summary, index) =>
    Object.entries(summary.node_cpu_utilization_percent ?? {}).flatMap(([nodeId, cpu]) => {
      const ram = summary.node_ram_utilization_percent?.[nodeId]
      const name = nodes.find((node) => node.node_id === nodeId)?.name ?? nodeId
      return [
        { label: `${summary.algorithm_label} · ${name} · CPU`, value: cpu ?? null, color: chartColors[index % chartColors.length] },
        { label: `${summary.algorithm_label} · ${name} · RAM`, value: ram ?? null, color: '#c08bff' },
      ]
    }),
  )
  const benchmarkGroups = currentBenchmark?.summary.algorithm_engine_summaries ?? []
  const benchmarkMetricValues = (engine: VirtualFogEngine, metric: string) =>
    benchmarkGroups
      .filter((group) => group.engine === engine)
      .map((group, index) => ({
        label: `${group.scale_profile} · ${group.algorithm_label} · ${group.fault_scenario ?? 'baseline'}`,
        value: group.statistics[metric]?.mean ?? null,
        color: chartColors[index % chartColors.length],
      }))
  const benchmarkPlacementValues = benchmarkGroups.flatMap((group, index) =>
    Object.entries(group.placement_distribution).map(([nodeId, count]) => ({
      label: `${group.scale_profile} · ${group.engine} · ${group.algorithm_label} · ${group.fault_scenario ?? 'baseline'} · ${nodes.find((node) => node.node_id === nodeId)?.name ?? nodeId}`,
      value: count,
      color: chartColors[index % chartColors.length],
    })),
  )
  const benchmarkRuns = currentBenchmark?.runs ?? []
  const benchmarkMetricStatus = (group: (typeof benchmarkGroups)[number], metric: string) =>
    group.metric_availability[metric]?.status ?? 'UNAVAILABLE'
  const benchmarkMetric = (
    group: (typeof benchmarkGroups)[number],
    metric: string,
  ) => group.statistics[metric]

  const selectionRandom = (values: number[], count: number) => {
    return seededShuffle(values, randomSeed).slice(0, count)
  }
  const randomizeSelectedDeviceConfigs = () => {
    void perform(async () => {
      if (selectedNodes.length === 0) throw new Error('Select one or more virtual devices first.')
      const response = await regenerateVirtualFogNodes({
        node_ids: selectedNodes,
        random_seed: randomSeed,
      })
      setNodes(response.nodes)
      setNotice(`Regenerated selected device configurations using seed ${response.random_seed}.`)
    })
  }
  const selectRandomAlgorithms = () => {
    const shuffled = seededShuffle(algorithms, randomSeed)
    setSelectedAlgorithms(shuffled.slice(0, Math.max(1, Math.ceil(shuffled.length / 2))).map((item) => item.id))
  }

  const toggleSelection = <T extends string | number>(
    values: T[],
    value: T,
    setValues: (next: T[]) => void,
  ) => setValues(values.includes(value) ? values.filter((item) => item !== value) : [...values, value])

  return (
    <div className="dashboard-content vfl-content">
      <section className="workspace-heading">
        <div>
          <span className="section-label">Simulation Lab · {selectedEngine === 'python' ? 'Python Simulator' : 'iFogSim2 Simulator'}</span>
          <h1>{selectedEngine === 'python' ? 'Python Simulator' : 'iFogSim2 Simulator'}</h1>
          <p>Benchmark existing schedulers against real OpenAQ observations on simulated infrastructure. Results are not physical execution measurements.</p>
        </div>
        <StatusBadge tone="info">SIMULATED · REAL SENSOR INPUT</StatusBadge>
      </section>

      {error && <div className="vfl-message vfl-message--error" role="alert">{error}</div>}
      {notice && <div className="vfl-message vfl-message--notice" role="status">{notice}</div>}

      <section className="panel vfl-section">
        <div className="vfl-section-heading">
          <div><span className="section-label">01 · Virtual Devices</span><h2>Virtual fog infrastructure</h2></div>
          <span>{nodes.length} saved device(s)</span>
        </div>
        <form className="vfl-form-grid" onSubmit={handleGenerateNodes}>
          <label className="vfl-field"><span>Devices to generate</span><input name="count" type="number" min="1" max="20" defaultValue="4" required /></label>
          <label className="vfl-field"><span>Hardware profile</span><select name="hardware_profile" defaultValue="heterogeneous"><option value="homogeneous">Homogeneous</option><option value="heterogeneous">Heterogeneous</option><option value="edge_cloud">Edge–cloud</option></select></label>
          <label className="vfl-field"><span>Initial utilization</span><select name="utilization" defaultValue="medium"><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
          <label className="vfl-field"><span>Configuration seed</span><input name="random_seed" type="number" min="0" max="4294967295" value={randomSeed} onChange={(event) => setRandomSeed(Number(event.target.value))} required /></label>
          <label className="vfl-check-row"><input name="randomize" type="checkbox" /><span>Randomize device configuration within hardware bounds</span></label>
          <NumberField label="Initial node availability (%)" name="availability_percent" defaultValue={100} min={0} />
          <details className="vfl-advanced">
            <summary>Configure hardware profile values (optional overrides)</summary>
            <div className="vfl-form-grid">
              <NumberField label="CPU cores" name="cpu_cores" min={0.001} step={0.5} />
              <NumberField label="RAM (MB)" name="ram_mb" min={1} />
              <NumberField label="Storage (GB)" name="storage_gb" min={0.001} />
              <NumberField label="Network latency (ms)" name="network_latency_ms" min={0} step={0.5} />
              <NumberField label="Bandwidth (Mbps)" name="bandwidth_mbps" min={0} />
              <p className="vfl-help">Leave a field blank to preserve each profile’s hardware value.</p>
            </div>
          </details>
          <button className="button button-primary" type="submit" disabled={busy}>Generate virtual devices</button>
        </form>
        <div className="vfl-selection-controls">
          <button className="button button-secondary" type="button" onClick={() => setSelectedNodes(nodes.map((node) => node.node_id))} disabled={nodes.length === 0}>Select All Devices</button>
          <button className="button button-secondary" type="button" onClick={randomizeSelectedDeviceConfigs} disabled={busy || selectedNodes.length === 0}>Randomize / Regenerate Selected Configurations</button>
          <button className="button button-danger" type="button" onClick={handleClearNodes} disabled={busy || nodes.length === 0}>Clear All Virtual Devices</button>
          <span>Selected {selectedNodes.length} of {nodes.length}; seed {randomSeed}</span>
        </div>
        {nodes.length === 0 ? <p className="vfl-empty">No virtual devices yet. Generate a profile to begin; physical nodes are not changed.</p> : (
          <details className="vfl-collapsible">
            <summary>Virtual device configurations ({nodes.length})</summary>
            <div className="vfl-table-wrap"><table className="vfl-table"><thead><tr><th>Select</th><th>Device</th><th>Stable virtual ID</th><th>Profile</th><th>CPU / available</th><th>RAM total / available</th><th>Storage total / free</th><th>Latency / bandwidth</th><th>Availability</th></tr></thead><tbody>
            {nodes.map((node) => <tr key={node.node_id}><td><input aria-label={`Select ${node.name}`} type="checkbox" checked={selectedNodes.includes(node.node_id)} onChange={() => toggleSelection(selectedNodes, node.node_id, setSelectedNodes)} /></td><td>{node.name}</td><td><code>{node.node_id}</code></td><td>{node.hardware_profile}</td><td>{node.config.cpu_cores} / {node.config.cpu_available_cores?.toFixed(2) ?? '—'} cores</td><td>{node.config.ram_mb.toLocaleString()} / {(node.config.ram_available_mb ?? node.config.ram_mb * (1 - node.config.ram_utilization_percent / 100)).toLocaleString()} MB</td><td>{node.config.storage_gb} / {node.config.storage_free_gb ?? node.config.storage_gb} GB free</td><td>{node.config.network_latency_ms} ms / {node.config.bandwidth_mbps} Mbps</td><td>{node.config.online ? 'Available' : 'Offline'}</td></tr>)}
            </tbody></table></div>
          </details>
        )}
        {nodes.length > 0 && <p className="vfl-help">CPU, RAM, disk and network values are virtual/simulated configuration, not physical measurements.</p>}
      </section>

      <section className="panel vfl-section">
        <div className="vfl-section-heading">
          <div><span className="section-label">02 · Real Data Task Generator</span><h2>Use stored OpenAQ observations</h2></div>
          <span>Showing the {observations.length} newest of {observationTotal} stored observations (up to 500)</span>
        </div>
        {observations.length === 0 ? <p className="vfl-empty">No actual OpenAQ observations are available. Refresh OpenAQ in Environmental Sensors; the lab does not substitute demo or synthetic readings.</p> : (
          <>
            <div className="vfl-selection-controls">
              <button className="button button-secondary" type="button" onClick={() => setSelectedObservations(observations.map((observation) => observation.measurement_id))}>Select All Observations</button>
              <label className="vfl-field vfl-random-count"><span>Random sample size</span><input type="number" min="1" max={observations.length} value={randomObservationCount} onChange={(event) => setRandomObservationCount(Number(event.target.value))} /></label>
              <button className="button button-secondary" type="button" onClick={() => setSelectedObservations(selectionRandom(observations.map((observation) => observation.measurement_id), randomObservationCount))}>Randomly Select Observations</button>
              <span>{selectedObservations.length} selected of {observations.length} stored observations · seed {randomSeed}</span>
            </div>
            <div className="vfl-observation-list">
              {observations.map((observation) => (
                <label key={observation.measurement_id} className="vfl-check-row">
                  <input type="checkbox" checked={selectedObservations.includes(observation.measurement_id)} onChange={() => toggleSelection(selectedObservations, observation.measurement_id, setSelectedObservations)} />
                  <span><strong>{observation.station_name}</strong> · {observation.parameter.toUpperCase()} {observation.value} {observation.unit}<small>Station {observation.station_id} · Sensor {observation.sensor_id} · {new Date(observation.timestamp_utc).toLocaleString()}</small></span>
                </label>
              ))}
            </div>
            <form className="vfl-task-generator" onSubmit={handleGenerateTasks}>
              <NumberField label="Maximum tasks to generate" name="task_count" defaultValue={8} min={1} />
              <NumberField label="Observations per task (max 500, available matching observations used)" name="observations_per_task" defaultValue={1} min={1} max={500} />
              <label className="vfl-field"><span>Task selection seed</span><input name="random_seed" type="number" min="0" max="4294967295" value={randomSeed} onChange={(event) => setRandomSeed(Number(event.target.value))} required /></label>
              <div className="vfl-operation-list">
                {(Object.keys(operationLabels) as VirtualFogOperation[]).map((operation) => (
                  <label key={operation} className="vfl-check-row"><input type="checkbox" checked={selectedOperations.includes(operation)} onChange={() => toggleSelection(selectedOperations, operation, setSelectedOperations)} /><span>{operationLabels[operation]}</span></label>
                ))}
              </div>
              <button className="button button-primary" type="submit" disabled={busy || observations.length === 0 || selectedObservations.length === 0}>Generate task preview from selected real readings</button>
            </form>
          </>
        )}
        {tasks.length > 0 && <>
          <div className="vfl-selection-controls">
            <button className="button button-secondary" type="button" onClick={() => setSelectedTasks(tasks.map((task) => task.task_id))}>Select All Generated Tasks</button>
            <button className="button button-danger" type="button" onClick={handleClearTasks} disabled={busy}>Clear All Tasks</button>
          </div>
          <details className="vfl-collapsible vfl-task-list">
            <summary>Generated task preview ({tasks.length}) · {selectedTasks.length} selected</summary>
            {tasks.map((task) => <label key={task.task_id} className="vfl-check-row"><input type="checkbox" checked={selectedTasks.includes(task.task_id)} onChange={() => toggleSelection(selectedTasks, task.task_id, setSelectedTasks)} /><span><strong>{operationLabels[task.operation]}</strong> · {task.source_observation.station_name} · {task.source_observation.parameter.toUpperCase()} {task.source_observation.value} {task.source_observation.unit}<small>{task.resource_estimate.cpu_cores} CPU cores / {task.resource_estimate.memory_mb.toFixed(2)} MB estimated · {task.resource_estimate.observation_count ?? 1} actual observation(s) · {task.resource_estimate.method} · {task.resource_estimate.payload_bytes ?? 'legacy'} bytes serialized · not calibrated</small></span></label>)}
          </details>
        </>}
      </section>

      <section className="panel vfl-section">
        <div className="vfl-section-heading"><div><span className="section-label">03 · Algorithm Selection</span><h2>Existing scheduling algorithms</h2></div><span>Discovered from backend registry</span></div>
        <div className="vfl-selection-controls">
          <button className="button button-secondary" type="button" onClick={() => setSelectedAlgorithms(algorithms.map((item) => item.id))}>Select All Algorithms</button>
          <button className="button button-secondary" type="button" onClick={selectRandomAlgorithms}>Random Algorithm Selection</button>
          <span>{selectedAlgorithms.length} selected of {algorithms.length} · seed {randomSeed}</span>
        </div>
        <div className="vfl-algorithms">{algorithms.map((algorithm) => <label key={algorithm.id} className="vfl-check-row"><input type="checkbox" checked={selectedAlgorithms.includes(algorithm.id)} onChange={() => toggleSelection(selectedAlgorithms, algorithm.id, setSelectedAlgorithms)} /><span>{algorithm.label}<small>{algorithm.id}</small></span></label>)}</div>
      </section>

      <section className="panel vfl-section">
        <div className="vfl-section-heading"><div><span className="section-label">04 · Run Experiment</span><h2>Matched algorithm comparison</h2></div><span>Same selected workload and virtual-node state per algorithm</span></div>
        <form className="vfl-form-grid" onSubmit={handleRun}>
          <label className="vfl-field">
            <span>Simulation engine</span>
            <select
              name="engine"
              value={selectedEngine}
              onChange={(event) => setSelectedEngine(event.target.value as VirtualFogEngine)}
            >
              <option value="python">Python Engine (default)</option>
              <option value="ifogsim2">iFogSim2 Engine</option>
            </select>
          </label>
          <label className="vfl-field">
            <span>Scheduling mode</span>
            <select value={schedulingMode} onChange={(event) => setSchedulingMode(event.target.value as 'manual' | 'adaptive')}>
              <option value="manual">Manual scheduler selection</option>
              <option value="adaptive">Adaptive orchestration</option>
            </select>
          </label>
          {schedulingMode === 'adaptive' && (
            <label className="vfl-field">
              <span>Adaptive objective</span>
              <select value={adaptiveObjective} onChange={(event) => setAdaptiveObjective(event.target.value as AdaptiveObjective)}>
                <option value="balanced">Balanced</option>
                <option value="latency">Latency</option>
                <option value="resource_utilization">Resource utilization</option>
              </select>
            </label>
          )}
          <NumberField label="Repetitions (1–10)" name="repetitions" defaultValue={1} min={1} />
          {selectedEngine === 'python' ? (
            <NumberField label="Actual processing repetitions per task (1–1000)" name="processing_repetitions" defaultValue={1} min={1} />
          ) : (
            <NumberField label="Simulation workloads per task" name="processing_repetitions" value="1" disabled />
          )}
          <NumberField label="Concurrent tasks (1–20)" name="concurrent_tasks" defaultValue={1} min={1} max={20} />
          <p className="vfl-help">
            {selectedEngine === 'python'
              ? schedulingMode === 'adaptive'
                ? 'Adaptive orchestration evaluates the selected existing policies on independent plan-only state, then executes the selected policy once. It is a deterministic meta-policy, not a learned predictor; resource prediction remains unavailable without historical time-series samples.'
                : 'Each batch reserves CPU, RAM, storage, and requested network capacity before dispatch. Reservations release when measured handler execution completes. Dynamic random node failures are disabled; use a device’s configured availability status.'
              : 'The existing FogFlow scheduler creates the placement plan without running Python handlers. iFogSim2 then admits submitted tasks in request order; this is not the Python engine’s batch-release admission model. Workload lengths are uncalibrated simulation inputs.'}
          </p>
          <label className="vfl-field"><span>Experiment random seed</span><input name="random_seed" type="number" min="0" max="4294967295" value={randomSeed} onChange={(event) => setRandomSeed(Number(event.target.value))} required /></label>
          <NumberField label="CPU requirement override (cores, optional)" name="required_cpu_cores" min={0.001} step={0.001} value={workloadValues.required_cpu_cores} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, required_cpu_cores: event.target.value }))} />
          <NumberField label="RAM requirement override (MB, optional)" name="required_memory_mb" min={0} value={workloadValues.required_memory_mb} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, required_memory_mb: event.target.value }))} />
          <NumberField label="Storage requirement override (MB, optional)" name="required_storage_mb" min={0} value={workloadValues.required_storage_mb} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, required_storage_mb: event.target.value }))} />
          <NumberField label="Network payload override (MB, optional)" name="network_payload_mb" min={0} step={0.001} value={workloadValues.network_payload_mb} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, network_payload_mb: event.target.value }))} />
          <NumberField label="Required network bandwidth (Mbps, optional)" name="network_bandwidth_mbps" min={0} step={0.1} value={workloadValues.network_bandwidth_mbps} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, network_bandwidth_mbps: event.target.value }))} />
          <NumberField label="Deadline (seconds, optional)" name="deadline_seconds" min={0.001} step={0.1} />
          <button className="button button-primary" type="submit" disabled={busy || selectedNodes.length === 0 || selectedTasks.length === 0 || selectedTasks.length > (selectedEngine === 'ifogsim2' ? 500 : 100) || selectedAlgorithms.length === 0}>{busy ? 'Running…' : schedulingMode === 'adaptive' ? 'Run adaptive orchestration' : `Run ${selectedAlgorithms.length || 0} algorithm(s)`}</button>
          {(selectedNodes.length === 0 || selectedTasks.length === 0 || selectedTasks.length > (selectedEngine === 'ifogsim2' ? 500 : 100) || selectedAlgorithms.length === 0) && <p className="vfl-help vfl-run-requirements">{selectedTasks.length > (selectedEngine === 'ifogsim2' ? 500 : 100) ? `Select at most ${selectedEngine === 'ifogsim2' ? 500 : 100} tasks per experiment.` : 'Select at least one virtual device, generated task, and scheduling algorithm to enable Run.'}</p>}
        </form>
        <p className="vfl-help">
          {selectedEngine === 'python'
            ? 'Only selected devices and tasks are used. Estimated CPU/RAM/storage/network requirements are eligibility inputs; host processing durations are measured with a monotonic clock. Virtual-node utilization is simulated.'
            : 'iFogSim2 uses a modeled connected topology. Its simulated delay, makespan, energy, and network usage are not host measurements; Java process duration is shown separately. Configured links are modeled from virtual-device settings, not measured physical links.'}
        </p>
      </section>

      <section className="vfl-results">
        <div className="vfl-section-heading"><div><span className="section-label">05 · Virtual Experiment Reports</span><h2>{current?.name ?? 'Experiment results'}</h2></div>{current && <a className="button button-secondary" href={getVirtualFogCsvUrl(current.experiment_id)} download={`${current.experiment_id}.csv`}>Export Results (CSV)</a>}</div>
        {!current ? <div className="panel vfl-empty">Run or select a saved experiment to view its simulated results.</div> : (
          <>
            <div className="vfl-results-note">VIRTUAL FOG LAB · {current.engine.toUpperCase()} · {current.experiment_type} · {current.configuration.repetitions} matched repetition(s) · {current.configuration.concurrent_tasks ?? 1} concurrent task(s) · seed {current.configuration.random_seed ?? 'legacy'} · {current.configuration.virtual_nodes.length} virtual node(s) · {current.configuration.task_ids.length} generated task(s) · {current.provenance}</div>
            {current.configuration.scheduling_mode === 'adaptive' && (
              <details className="vfl-collapsible">
                <summary>Adaptive policy selection · {String(current.configuration.adaptive_objective ?? 'balanced')} objective</summary>
                <p className="vfl-help">
                  This deterministic meta-policy evaluates existing scheduler plans; it is not a learned prediction. Resource prediction: {String(current.configuration.prediction?.status ?? 'UNAVAILABLE')} · {String(current.configuration.prediction?.reason ?? 'No historical resource series are retained.')}
                </p>
                <pre>{JSON.stringify(current.configuration.adaptive_selection, null, 2)}</pre>
              </details>
            )}
            <div className="vfl-summary-grid">
              {summaries.map((summary) => <article className="panel vfl-summary-card" key={summary.algorithm}>
                <strong>{summary.algorithm_label}</strong>
                <span>Generated {summary.generated_task_count ?? summary.task_count} · Accepted {summary.accepted_task_count ?? summary.successful_task_count + summary.rejected_task_count} · Completed {summary.completed_task_count ?? summary.successful_task_count}</span>
                <span>Rejected {summary.rejected_task_count} · Failed {summary.failed_task_count ?? 0}</span>
                {current.engine === 'ifogsim2' ? (
                  <>
                    <SimulationMetric summary={summary} metric="average_loop_delay_ms" label="Simulated loop delay" />
                    <SimulationMetric summary={summary} metric="simulated_makespan_ms" label="Simulated makespan" />
                    <SimulationMetric summary={summary} metric="simulated_energy_joules" label="Simulated energy" />
                    <SimulationMetric summary={summary} metric="network_usage_byte_seconds" label="Network usage (byte-seconds)" />
                    <SimulationMetric summary={summary} metric="simulated_execution_cost" label="Simulated execution cost" />
                    <small>Host Java process: {summary.host_java_process_duration_ms == null ? '—' : `${summary.host_java_process_duration_ms.toFixed(3)} ms`}</small>
                    <small>FogFlow scheduling overhead (host): {summary.average_scheduling_overhead_ms?.toFixed(3) ?? '—'} ms</small>
                    <small title={summary.admission_model}>{summary.admission_model}</small>
                  </>
                ) : (
                  <>
                    <small>{(summary.average_processing_duration_ms ?? null)?.toFixed(3) ?? '—'} ms measured Python handler · {summary.average_scheduling_overhead_ms?.toFixed(3) ?? '—'} ms scheduling overhead</small>
                    <small>{summary.throughput_tasks_per_second?.toFixed(3) ?? '—'} completed tasks/s · virtual CPU {summary.average_cpu_utilization_percent?.toFixed(1) ?? '—'}% · virtual RAM {summary.average_ram_utilization_percent?.toFixed(1) ?? '—'}%</small>
                    <small>Host-observed CPU {summary.average_host_cpu_percent?.toFixed(1) ?? '—'}% · host-observed RAM {summary.average_host_memory_percent?.toFixed(1) ?? '—'}%</small>
                  </>
                )}
              </article>)}
            </div>
            {current.engine === 'ifogsim2' && current.topology && (
              <details className="vfl-collapsible">
                <summary>Modeled iFogSim2 topology and resource mapping</summary>
                <p className="vfl-help" title="Topology values are simulation configuration, not measured physical links.">
                  {String(current.topology.root_label ?? 'Modeled cloud root')} · {String(current.topology.rule ?? '')}
                </p>
                <p className="vfl-help" title="Task work lengths derive from uncalibrated FogFlow estimates and are simulation inputs.">
                  Workload calibration: {String(current.provenance_details?.workload_calibration ?? 'UNCALIBRATED_SIMULATION_INPUT')}
                </p>
                <pre>{JSON.stringify(current.topology, null, 2)}</pre>
              </details>
            )}
            <details className="vfl-collapsible vfl-result-details">
              <summary>Performance and node charts (8)</summary>
            <div className="vfl-chart-grid">
              <MetricChart title={current.engine === 'ifogsim2' ? 'Python scheduler overhead (host)' : 'Algorithm vs measured scheduling overhead'} values={chartValues('average_scheduling_overhead_ms')} suffix=" ms" />
              <MetricChart title={current.engine === 'ifogsim2' ? 'Python handler duration (not run by iFogSim2)' : 'Algorithm vs measured processing duration'} values={chartValues('average_processing_duration_ms')} suffix=" ms" />
              <MetricChart title={current.engine === 'ifogsim2' ? 'Derived simulated throughput' : 'Algorithm vs measured throughput'} values={chartValues('throughput_tasks_per_second')} suffix=" tasks/s" />
              <MetricChart title="Algorithm vs virtual CPU utilization" values={chartValues('average_cpu_utilization_percent')} suffix="%" />
              <MetricChart title="Algorithm vs virtual RAM utilization" values={chartValues('average_ram_utilization_percent')} suffix="%" />
              <CollapsibleMetricChart title="Node-wise task distribution" values={nodeDistribution} />
              <MetricChart title="Accepted vs rejected tasks" values={summaries.flatMap((summary, index) => [
                { label: `${summary.algorithm_label} · accepted`, value: summary.accepted_task_count ?? summary.successful_task_count + summary.rejected_task_count, color: chartColors[index % chartColors.length] },
                { label: `${summary.algorithm_label} · rejected`, value: summary.rejected_task_count, color: '#ff7a91' },
              ])} />
              <CollapsibleMetricChart title="Virtual resource utilization per node" values={nodeResources} suffix="%" />
            </div>
            </details>
            <div className="panel vfl-table-wrap"><table className="vfl-table"><thead><tr><th>Algorithm</th><th>Generated</th><th>Accepted</th><th>Completed</th><th>Rejected</th><th>Failed</th><th>{current.engine === 'ifogsim2' ? 'Simulated loop / Python handler' : 'Processing'}</th><th>{current.engine === 'ifogsim2' ? 'FogFlow scheduler overhead' : 'Overhead'}</th><th>{current.engine === 'ifogsim2' ? 'Derived simulated throughput' : 'Throughput'}</th></tr></thead><tbody>{summaries.map((summary) => <tr key={summary.algorithm}><td>{summary.algorithm_label}</td><td>{summary.generated_task_count ?? summary.task_count}</td><td>{summary.accepted_task_count ?? summary.successful_task_count + summary.rejected_task_count}</td><td>{summary.completed_task_count ?? summary.successful_task_count}</td><td>{summary.rejected_task_count}</td><td>{summary.failed_task_count ?? 0}</td><td>{current.engine === 'ifogsim2' ? (summary.simulated_metrics?.average_loop_delay_ms?.toFixed(3) ?? '—') + ' ms simulated' : (summary.average_processing_duration_ms ?? null)?.toFixed(3) ?? '—'} </td><td>{summary.average_scheduling_overhead_ms?.toFixed(3) ?? '—'} ms</td><td>{summary.throughput_tasks_per_second?.toFixed(3) ?? '—'} tasks/s</td></tr>)}</tbody></table></div>
            <details className="vfl-collapsible vfl-result-details">
              <summary>Task-level virtual execution history ({current.results.runs.reduce((count, run) => count + run.task_outcomes.length, 0)} records)</summary>
              <div className="panel vfl-table-wrap">
              <table className="vfl-table"><thead><tr><th>Algorithm / run</th><th>Task / operation</th><th>Status / admission phase</th><th>{current.engine === 'ifogsim2' ? 'Planned / assigned device' : 'Assigned virtual node'}</th><th>Estimated requirements / reservation</th><th>{current.engine === 'ifogsim2' ? 'Simulated loop / Python handler' : 'Python handler duration'}</th><th>{current.engine === 'ifogsim2' ? 'FogFlow scheduler overhead' : 'Scheduling overhead'}</th><th>{current.engine === 'ifogsim2' ? 'Java process duration (run-level)' : 'Host CPU / RAM observations'}</th><th>Eligibility / rejection explanation</th><th>Result / failure</th></tr></thead><tbody>
                {current.results.runs.flatMap((run) => run.task_outcomes.map((outcome) => (
                  <tr key={`${run.algorithm}-${run.repeat_index}-${outcome.task_id}`}>
                    <td>{run.algorithm_label} · repeat {run.repeat_index}</td>
                    <td>{outcome.task_id}<small>{operationLabels[outcome.operation]}</small></td>
                    <td>{outcome.status}<small>{outcome.admission_phase ?? ''}</small></td>
                    <td>{current.engine === 'ifogsim2' && outcome.selected_node_id
                      ? `Plan: ${nodes.find((node) => node.node_id === outcome.selected_node_id)?.name ?? outcome.selected_node_id} · Actual: ${nodes.find((node) => node.node_id === outcome.assigned_node_id)?.name ?? outcome.assigned_node_id ?? '—'}`
                      : nodes.find((node) => node.node_id === outcome.assigned_node_id)?.name ?? outcome.assigned_node_id ?? '—'}</td>
                    <td>
                      {outcome.resource_requirements
                        ? `${outcome.resource_requirements.cpu_cores} CPU · ${outcome.resource_requirements.memory_mb} MB RAM · ${outcome.resource_requirements.storage_mb} MB storage · ${outcome.resource_requirements.network_payload_mb} MB payload · ${outcome.resource_requirements.network_bandwidth_mbps} Mbps required`
                        : '—'}
                      {outcome.resource_reservation && <details><summary>Reservation / release</summary><pre>{JSON.stringify({ reservation: outcome.resource_reservation, release: outcome.resource_release }, null, 2)}</pre></details>}
                      {outcome.eligibility_decisions && <details><summary>Candidate capacity</summary><pre>{JSON.stringify(outcome.eligibility_decisions, null, 2)}</pre></details>}
                    </td>
                    <td>{current.engine === 'ifogsim2'
                      ? `${outcome.simulated_loop_delay_ms?.toFixed(3) ?? '—'} ms simulated loop`
                      : outcome.processing_duration_ms == null ? '—' : `${outcome.processing_duration_ms.toFixed(3)} ms`}<small>{outcome.processing_started_at ?? ''}</small></td>
                    <td>{outcome.scheduling_overhead_ms?.toFixed(3) ?? '—'} ms</td>
                    <td>{current.engine === 'ifogsim2'
                      ? (run.host_java_process_duration_ms == null ? '—' : `${run.host_java_process_duration_ms.toFixed(3)} ms`)
                      : outcome.host_resource_observations ? JSON.stringify(outcome.host_resource_observations) : '—'}</td>
                    <td>{outcome.explanation ?? Object.values(outcome.excluded_nodes ?? {}).join('; ')}</td>
                    <td>{outcome.error ?? (outcome.result == null ? '—' : JSON.stringify(outcome.result))}</td>
                  </tr>
                )))}
              </tbody></table>
              </div>
            </details>
            <details className="vfl-collapsible vfl-result-details">
              <summary>Resource reservation history ({current.results.runs.reduce((count, run) => count + (run.reservation_history?.length ?? 0), 0)} events)</summary>
              <div className="panel vfl-table-wrap"><pre>{JSON.stringify(current.results.runs.map((run) => ({ algorithm: run.algorithm_label, repeat: run.repeat_index, events: run.reservation_history ?? [] })), null, 2)}</pre></div>
            </details>
            {current.results.runs.some((run) => run.fault_history?.length) && (
              <details className="vfl-collapsible vfl-result-details">
                <summary>Controlled availability transitions</summary>
                <p className="vfl-help">Fault injection is simulation-only. Transitions occur before task batches; already-started work is not replayed.</p>
                <pre>{JSON.stringify(current.results.runs.map((run) => ({ algorithm: run.algorithm_label, repeat: run.repeat_index, fault_history: run.fault_history ?? [] })), null, 2)}</pre>
              </details>
            )}
          </>
        )}
      </section>

      <section className="panel vfl-section vfl-benchmark" aria-labelledby="vfl-benchmark-title">
        <div className="vfl-section-heading">
          <div><span className="section-label">06 · Reproducible Benchmark Suite</span><h2 id="vfl-benchmark-title">Compare existing schedulers</h2></div>
          <span>Canonical OpenAQ workload · independent resource reset per run</span>
        </div>
        <p className="vfl-help">
          Every algorithm in each scale profile receives the same canonical task input and initial device snapshot. OpenAQ and synthetic suites are separate modes; synthetic descriptors are labeled SYNTHETIC and contain no observation values. Matched-engine runs report distinct admission models; host time is not simulator time.
        </p>
        <form className="vfl-form-grid" onSubmit={handleStartBenchmark}>
          <label className="vfl-field">
            <span>Benchmark engine</span>
            <select value={benchmarkEngine} onChange={(event) => {
              const nextEngine = event.target.value as 'python' | 'ifogsim2' | 'both'
              setBenchmarkEngine(nextEngine)
              if (nextEngine !== 'python') setBenchmarkFaultScenario(false)
            }}>
              <option value="python">Python only</option>
              <option value="ifogsim2">iFogSim2 only</option>
              <option value="both">Matched Python + iFogSim2</option>
            </select>
          </label>
          <label className="vfl-field">
            <span>Workload input mode</span>
            <select value={benchmarkWorkloadMode} onChange={(event) => setBenchmarkWorkloadMode(event.target.value as 'openaq' | 'synthetic')}>
              <option value="openaq">Persisted OpenAQ tasks</option>
              <option value="synthetic">Synthetic non-sensor workload</option>
            </select>
          </label>
          {benchmarkWorkloadMode === 'openaq' ? (
            <label className="vfl-field">
              <span>OpenAQ task profile</span>
              <select name="benchmark_workload_profile" defaultValue="selected_mix">
                <option value="selected_mix">Selected task mix</option>
                {(Object.keys(operationLabels) as VirtualFogOperation[]).map((operation) => (
                  <option key={operation} value={operation}>{operationLabels[operation]}</option>
                ))}
              </select>
            </label>
          ) : (
            <label className="vfl-field">
              <span>Synthetic compute profile (not sensor data)</span>
              <select name="benchmark_synthetic_profile" defaultValue="balanced">
                <option value="balanced">Balanced</option>
                <option value="traffic_monitoring">Traffic-monitoring compute envelope</option>
                <option value="healthcare_monitoring">Healthcare-monitoring compute envelope</option>
                <option value="industrial_iot">Industrial-IoT compute envelope</option>
              </select>
            </label>
          )}
          <label className="vfl-field">
            <span>Task counts for scale matrix (comma-separated)</span>
            <input name="benchmark_task_counts" type="text" defaultValue="1" inputMode="numeric" />
          </label>
          <label className="vfl-field">
            <span>Device counts for scale matrix (comma-separated)</span>
            <input name="benchmark_device_counts" type="text" defaultValue="1" inputMode="numeric" />
          </label>
          <NumberField label="Repetitions (1–10)" name="benchmark_repetitions" defaultValue={1} min={1} max={10} />
          <NumberField label="Concurrent tasks (1–20)" name="benchmark_concurrent_tasks" defaultValue={1} min={1} max={20} />
          <label className="vfl-check-row">
            <input type="checkbox" checked={benchmarkIncludeAdaptive} onChange={(event) => setBenchmarkIncludeAdaptive(event.target.checked)} />
            <span>Include adaptive orchestration<small>Evaluates all eight existing policies, then runs the selected policy once per matched configuration.</small></span>
          </label>
          {benchmarkIncludeAdaptive && (
            <label className="vfl-field">
              <span>Adaptive objective</span>
              <select value={benchmarkAdaptiveObjective} onChange={(event) => setBenchmarkAdaptiveObjective(event.target.value as AdaptiveObjective)}>
                <option value="balanced">Balanced</option>
                <option value="latency">Latency</option>
                <option value="resource_utilization">Resource utilization</option>
              </select>
            </label>
          )}
          <label className="vfl-check-row">
            <input type="checkbox" checked={benchmarkFaultScenario} onChange={(event) => setBenchmarkFaultScenario(event.target.checked)} disabled={benchmarkEngine !== 'python'} />
            <span>Pair baseline with a controlled outage scenario<small>Python-only; requires one scale profile. Simulated transitions do not model worker disconnects or retry started work.</small></span>
          </label>
          {benchmarkFaultScenario && (
            <>
              <label className="vfl-field">
                <span>Device to mark unavailable</span>
                <select value={benchmarkFaultNodeId || selectedNodes[0] || ''} onChange={(event) => setBenchmarkFaultNodeId(event.target.value)}>
                  {selectedNodes.map((nodeId) => {
                    const node = nodes.find((item) => item.node_id === nodeId)
                    return <option key={nodeId} value={nodeId}>{node?.name ?? nodeId}{node?.config.online ? '' : ' (offline)'}</option>
                  })}
                </select>
              </label>
              <NumberField label="Task batch index before outage (zero-based)" name="benchmark_fault_task_index" value={benchmarkFaultTaskIndex} onChange={(event) => setBenchmarkFaultTaskIndex(event.target.value)} min={0} max={499} />
              <p className="vfl-help">The index must identify the start of a configured batch. This creates a paired baseline and fault-injected run for the same canonical workload and initial device state.</p>
            </>
          )}
          <NumberField label="iFogSim2 timeout (seconds)" name="benchmark_timeout_seconds" defaultValue={2000} min={1} max={3600} />
          <NumberField label="iFogSim2 MIPS per core" name="benchmark_mips_per_core" defaultValue={1000} min={1} max={1000000} />
          <NumberField label="iFogSim2 busy watts per core" name="benchmark_busy_watts" defaultValue={10} min={0.001} step={0.1} />
          <NumberField label="iFogSim2 idle watts per core" name="benchmark_idle_watts" defaultValue={2} min={0.001} step={0.1} />
          <NumberField label="iFogSim2 configured cost rate" name="benchmark_processing_rate" defaultValue={0} min={0} step={0.001} />
          <label className="vfl-field">
            <span>Benchmark random seed</span>
            <input name="benchmark_seed" type="number" min="0" max="4294967295" value={randomSeed} onChange={(event) => setRandomSeed(Number(event.target.value))} required />
          </label>
          <p className="vfl-help">
            {benchmarkWorkloadMode === 'openaq'
              ? `${selectedNodes.length} selected device template(s), ${selectedTasks.length} persisted task(s), and persisted OpenAQ observation values.`
              : `${selectedNodes.length} selected device template(s). Synthetic tasks contain only deterministic resource/work descriptors and no sensor observations.`}
            {' '}Virtual devices above 20 are deterministic in-memory copies of selected templates (up to 50). Benchmark workload profiles support up to 500 tasks per run; adapter failures are recorded without Python fallback. Configure CPU/RAM/storage/network on the selected virtual device templates above. Per-core power, MIPS conversion, and cost rate are recorded per suite.
          </p>
          <button className="button button-primary" type="submit" disabled={benchmarkBusy || busy || selectedNodes.length === 0 || (benchmarkWorkloadMode === 'openaq' && selectedTasks.length === 0) || selectedAlgorithms.length === 0}>
            {benchmarkBusy ? 'Starting…' : `Run ${selectedAlgorithms.length} algorithm(s)${benchmarkIncludeAdaptive ? ' + adaptive' : ''} × ${benchmarkEngine === 'both' ? '2 engines' : '1 engine'}${benchmarkFaultScenario ? ' × 2 scenarios' : ''}`}
          </button>
        </form>

        {currentBenchmark && (
          <div className="vfl-benchmark-progress panel">
            <div className="vfl-section-heading">
              <strong>{currentBenchmark.status.toUpperCase()} · {currentBenchmark.benchmark_id}</strong>
              <span>{currentBenchmark.completed_runs} / {currentBenchmark.total_runs} runs · {currentBenchmark.progress_percent.toFixed(1)}%</span>
            </div>
            <progress value={currentBenchmark.progress_percent} max={100} aria-label="Benchmark suite progress" />
            {currentBenchmark.status === 'running' && (
              <p className="vfl-help">Current: {currentBenchmark.current_engine ?? '—'} · {currentBenchmark.current_algorithm ?? '—'} · repetition {currentBenchmark.current_repeat_index ?? '—'}</p>
            )}
            {currentBenchmark.error && <p className="vfl-message vfl-message--error" role="alert">{currentBenchmark.error}</p>}
            <p className="vfl-help">
              Workload SHA-256: <code>{currentBenchmark.configuration.workload_fingerprint}</code><br />
              Device configuration SHA-256: <code>{currentBenchmark.configuration.device_configuration_fingerprint}</code><br />
              Workload mode: <strong>{currentBenchmark.configuration.workload_mode ?? 'OPENAQ'}</strong> · {currentBenchmark.configuration.scale_profiles?.length ?? 1} scale profile(s)<br />
              Successful {currentBenchmark.summary.run_counts.successful} · partial {currentBenchmark.summary.run_counts.partial} · failed {currentBenchmark.summary.run_counts.failed}
            </p>
            {currentBenchmark.status !== 'running' && (
              <div className="vfl-selection-controls">
                <a className="button button-secondary" href={getVirtualFogBenchmarkSummaryCsvUrl(currentBenchmark.benchmark_id)} download={`${currentBenchmark.benchmark_id}-summary.csv`}>Download summary CSV</a>
                <a className="button button-secondary" href={getVirtualFogBenchmarkRunsCsvUrl(currentBenchmark.benchmark_id)} download={`${currentBenchmark.benchmark_id}-runs.csv`}>Download raw runs CSV</a>
              </div>
            )}
          </div>
        )}

        {currentBenchmark && currentBenchmark.status !== 'running' && (
          <>
            <div className="vfl-table-wrap">
              <table className="vfl-table">
                <thead><tr><th>Scale profile</th><th>Scenario</th><th>Engine</th><th>Algorithm</th><th>Runs valid / failed</th><th>Tasks accepted / rejected / completed</th><th>Acceptance / completion</th><th>Scheduler overhead (ms)</th><th>Energy (J)</th><th>Network (byte-seconds)</th></tr></thead>
                <tbody>
                  {benchmarkGroups.map((group) => {
                    const energy = benchmarkMetric(group, 'simulated_energy_joules')
                    const network = benchmarkMetric(group, 'network_usage_byte_seconds')
                    const overhead = benchmarkMetric(group, 'average_scheduling_overhead_ms')
                    return (
                      <tr key={`${group.scale_profile_id}-${group.engine}-${group.algorithm}-${group.fault_scenario ?? 'baseline'}`}>
                        <td>{group.scale_profile}<small>{group.configured_task_count} tasks · {group.device_count} devices</small></td>
                        <td>{group.fault_scenario ?? 'baseline'}</td>
                        <td>{group.engine}<small>{group.admission_model ?? 'Admission model not supplied'}</small><small>{group.topology_sources.join(', ')}</small></td>
                        <td>{group.algorithm_label}</td>
                        <td>{group.successful_run_count + group.partial_run_count} / {group.failed_run_count}</td>
                        <td>{group.accepted_task_count ?? '—'} / {group.rejected_task_count ?? '—'} / {group.completed_task_count ?? '—'}</td>
                        <td>{group.acceptance_rate_percent == null ? '—' : `${group.acceptance_rate_percent.toFixed(2)}%`} / {group.completion_rate_percent == null ? '—' : `${group.completion_rate_percent.toFixed(2)}%`}</td>
                        <td title={`n=${overhead?.sample_count ?? 0}`}>{overhead?.mean == null ? `— · ${benchmarkMetricStatus(group, 'average_scheduling_overhead_ms')}` : overhead.mean.toFixed(3)}</td>
                        <td title={`n=${energy?.sample_count ?? 0}`}>{energy?.mean == null ? `— · ${benchmarkMetricStatus(group, 'simulated_energy_joules')}` : `${energy.mean.toFixed(3)} · ${benchmarkMetricStatus(group, 'simulated_energy_joules')}`}</td>
                        <td title={`n=${network?.sample_count ?? 0}`}>{network?.mean == null ? `— · ${benchmarkMetricStatus(group, 'network_usage_byte_seconds')}` : `${network.mean.toFixed(3)} · ${benchmarkMetricStatus(group, 'network_usage_byte_seconds')}`}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <div className="vfl-chart-grid">
              <MetricChart title="Task acceptance / rejection rate" values={benchmarkGroups.flatMap((group, index) => [
                { label: `${group.scale_profile} · ${group.engine} · ${group.algorithm_label} · accepted`, value: group.acceptance_rate_percent, color: chartColors[index % chartColors.length] },
                { label: `${group.scale_profile} · ${group.engine} · ${group.algorithm_label} · rejected`, value: group.rejection_rate_percent, color: '#ff7a91' },
              ])} suffix="%" />
              <MetricChart title="Placement distribution by device (task counts, not utilization)" values={benchmarkPlacementValues} />
              <MetricChart title="Scheduling overhead (FogFlow scheduler, host ms)" values={benchmarkGroups.map((group, index) => ({ label: `${group.scale_profile} · ${group.engine} · ${group.algorithm_label}`, value: group.statistics.average_scheduling_overhead_ms?.mean ?? null, color: chartColors[index % chartColors.length] }))} suffix=" ms" />
              {currentBenchmark.configuration.engines.includes('python') && <MetricChart title="Python handler processing duration (host ms)" values={benchmarkMetricValues('python', 'average_processing_duration_ms')} suffix=" ms" />}
              {currentBenchmark.configuration.engines.includes('ifogsim2') && <>
                <MetricChart title="iFogSim2 simulated loop delay" values={benchmarkMetricValues('ifogsim2', 'simulated_loop_delay_ms')} suffix=" ms" />
                <MetricChart title="iFogSim2 simulated makespan" values={benchmarkMetricValues('ifogsim2', 'simulated_makespan_ms')} suffix=" ms" />
                <MetricChart title="Simulated energy (J; availability qualified)" values={benchmarkMetricValues('ifogsim2', 'simulated_energy_joules')} suffix=" J" />
                <MetricChart title="Latency-weighted network usage (byte-seconds)" values={benchmarkMetricValues('ifogsim2', 'network_usage_byte_seconds')} suffix=" byte-s" />
                <MetricChart title="Java process duration (host ms)" values={benchmarkMetricValues('ifogsim2', 'host_java_process_duration_ms')} suffix=" ms" />
              </>}
            </div>
            <details className="vfl-collapsible">
              <summary>Repetition statistics and metric availability</summary>
              <div className="vfl-table-wrap"><table className="vfl-table"><thead><tr><th>Scale profile / engine / algorithm</th><th>Metric</th><th>Availability</th><th>n</th><th>Mean</th><th>Median</th><th>Min–max</th><th>Std dev</th><th>95% CI</th><th>Unit</th></tr></thead><tbody>
                {benchmarkGroups.flatMap((group) => Object.entries(group.statistics).map(([metric, stats]) => (
                  <tr key={`${group.scale_profile_id}-${group.engine}-${group.algorithm}-${group.fault_scenario ?? 'baseline'}-${metric}`}>
                    <td>{group.scale_profile} · {group.engine} · {group.algorithm_label} · {group.fault_scenario ?? 'baseline'}</td>
                    <td>{metric}</td>
                    <td title={group.metric_availability[metric]?.reason ?? undefined}>{benchmarkMetricStatus(group, metric)}</td>
                    <td>{stats.sample_count}</td>
                    <td>{stats.mean?.toFixed(4) ?? '—'}</td>
                    <td>{stats.median?.toFixed(4) ?? '—'}</td>
                    <td>{stats.minimum == null || stats.maximum == null ? '—' : `${stats.minimum.toFixed(4)}–${stats.maximum.toFixed(4)}`}</td>
                    <td>{stats.standard_deviation?.toFixed(4) ?? '—'}</td>
                    <td>{stats.confidence_interval_95?.map((value) => value.toFixed(4)).join('–') ?? '—'}</td>
                    <td>{stats.unit}</td>
                  </tr>
                )))}
              </tbody></table></div>
            </details>
            {currentBenchmark.summary.identical_placement_plans.length > 0 && (
              <details className="vfl-collapsible">
                <summary>Algorithms with identical placement plans ({currentBenchmark.summary.identical_placement_plans.length} group(s))</summary>
                {currentBenchmark.summary.identical_placement_plans.map((item) => (
                  <p className="vfl-help" key={`${item.scale_profile_id}-${item.engine}-${item.repeat_index}-${item.placement_plan_fingerprint}`}>
                {item.scale_profile} · {item.engine} · {item.fault_scenario ?? 'baseline'} · repetition {item.repeat_index}: {item.algorithms.join(', ')} · {item.placement_plan_fingerprint}
                  </p>
                ))}
              </details>
            )}
            {currentBenchmark.summary.matched_engine_comparisons.length > 0 && (
              <details className="vfl-collapsible">
                <summary>Matched Python / iFogSim2 plan and admission comparison</summary>
                <div className="vfl-table-wrap"><table className="vfl-table"><thead><tr><th>Scale profile / algorithm</th><th>Repetition</th><th>Same placement plan</th><th>Python accepted</th><th>iFogSim2 accepted</th><th>Timing interpretation</th></tr></thead><tbody>
                  {currentBenchmark.summary.matched_engine_comparisons.map((item) => (
                    <tr key={`${item.scale_profile_id}-${item.algorithm}-${item.repeat_index}`}><td>{item.scale_profile} · {item.algorithm}</td><td>{item.repeat_index}</td><td>{item.same_placement_plan == null ? 'Unavailable' : item.same_placement_plan ? 'Yes' : 'No'}</td><td>{item.python_accepted_task_count ?? '—'}</td><td>{item.ifogsim2_accepted_task_count ?? '—'}</td><td>{item.timing_comparison}</td></tr>
                  ))}
                </tbody></table></div>
              </details>
            )}
            {benchmarkRuns.length > 0 && (
              <details className="vfl-collapsible">
                <summary>Individual run details ({benchmarkRuns.length}) · {currentBenchmark.source_observations?.length ?? 0} persisted source observation(s)</summary>
                {benchmarkRuns.map((run: VirtualFogBenchmarkRun) => (
                  <details className="vfl-collapsible vfl-benchmark-run" key={run.run_id}>
                    <summary>{run.scale_profile} · {run.engine} · {run.algorithm_label ?? run.algorithm} · {run.fault_scenario ?? 'baseline'} · repetition {run.repeat_index} · {run.status}</summary>
                    <p className="vfl-help">Accepted {run.accepted_task_count ?? '—'} · rejected {run.rejected_task_count ?? '—'} · completed {run.completed_task_count ?? '—'} · plan {run.placement_plan_fingerprint ?? 'unavailable'}{run.selected_algorithm ? ` · selected existing policy ${run.selected_algorithm}` : ''}</p>
                    {run.error && <p className="vfl-message vfl-message--error">{run.error}</p>}
                    <pre>{JSON.stringify({ workload_mode: currentBenchmark.configuration.workload_mode, scale_profile: run.scale_profile, scheduling_mode: run.scheduling_mode, adaptive_objective: run.adaptive_objective, adaptive_selection: run.adaptive_selection, prediction: run.adaptive_selection?.prediction, fault_scenario: run.fault_scenario, fault_injections: run.fault_injections, fault_history: run.fault_history, engine_version: run.engine_version, admission_model: run.admission_model, provenance_details: run.provenance_details, topology: run.topology, metric_availability: run.metric_availability, placement_plan: run.placement_plan, task_outcomes: run.task_outcomes }, null, 2)}</pre>
                  </details>
                ))}
              </details>
            )}
            <details className="vfl-collapsible">
              <summary>Benchmark limitations</summary>
              <ul>{currentBenchmark.summary.limitations.map((limitation) => <li key={limitation}>{limitation}</li>)}</ul>
            </details>
          </>
        )}

        {benchmarks.length > 0 && (
          <details className="vfl-collapsible">
            <summary>Saved benchmark suites ({benchmarks.length})</summary>
            <div className="vfl-history-list">
              {benchmarks.map((benchmark) => (
                <button key={benchmark.benchmark_id} className={`vfl-history-item${currentBenchmark?.benchmark_id === benchmark.benchmark_id ? ' vfl-history-item--active' : ''}`} type="button" onClick={() => void loadBenchmark(benchmark.benchmark_id)}>
                  <span><strong>{benchmark.status.toUpperCase()} · {benchmark.benchmark_id}</strong><small>{benchmark.configuration.engines.join(' + ')} · {benchmark.configuration.algorithms.length} algorithms{benchmark.configuration.include_adaptive ? ' + adaptive' : ''} · {benchmark.completed_runs}/{benchmark.total_runs} runs</small></span>
                  <time>{new Date(benchmark.created_at).toLocaleString()}</time>
                </button>
              ))}
            </div>
          </details>
        )}
      </section>

      <section className="panel vfl-section">
        <div className="vfl-section-heading"><div><span className="section-label">07 · Saved Experiments</span><h2>Experiment history</h2></div><span>{experiments.length} saved</span></div>
        {experiments.length === 0 ? <p className="vfl-empty">Completed Virtual Fog Lab experiments will appear here.</p> : <details className="vfl-collapsible"><summary>Saved experiment history ({experiments.length})</summary><div className="vfl-history-list">{experiments.map((experiment) => <button key={experiment.experiment_id} className={`vfl-history-item${current?.experiment_id === experiment.experiment_id ? ' vfl-history-item--active' : ''}`} type="button" onClick={() => { void getVirtualFogExperiment(experiment.experiment_id).then((response) => setCurrent(response.experiment)).catch((loadError: unknown) => setError(loadError instanceof Error ? loadError.message : 'Unable to load saved experiment.')) }}><span><strong>{experiment.name}</strong><small>{experiment.configuration.algorithms.length} algorithms · {experiment.configuration.task_ids.length} tasks · {experiment.configuration.repetitions} repetition(s)</small></span><time>{new Date(experiment.created_at).toLocaleString()}</time></button>)}</div></details>}
      </section>
      <section className="panel vfl-best-results" aria-labelledby="vfl-best-results-title">
        <div className="vfl-section-heading">
          <div><span className="section-label">08 · Algorithm Winners</span><h2 id="vfl-best-results-title">Best algorithm by category</h2></div>
          <span>{current ? current.name : 'Select or run an experiment to compare algorithms'}</span>
        </div>
        {current ? <>
          <div className="vfl-best-grid">
            {bestByMetric.map((metric) => (
              <article className="vfl-best-card" key={metric.label}>
                <span>{metric.label}</span>
                {metric.result ? <><strong>{metric.result.algorithms.join(', ')}</strong><small>{metric.result.value}</small></> : <small>Not available for this experiment</small>}
              </article>
            ))}
          </div>
          <p className="vfl-help">CPU and RAM rankings use simulated virtual-node utilization, not physical host measurements. Processing and scheduling rankings use measured durations.</p>
        </> : <p className="vfl-empty">The best-performing algorithm by metric will appear here after you select or run a saved experiment.</p>}
      </section>
    </div>
  )
}
