import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import {
  clearVirtualFogNodes,
  generateVirtualFogNodes,
  generateVirtualFogTasks,
  getVirtualFogAlgorithms,
  getVirtualFogBenchmarks,
  getVirtualFogExperiment,
  getVirtualFogBenchmarkResults,
  getVirtualFogExperiments,
  getVirtualFogNodes,
  getVirtualFogObservations,
  getVirtualFogTasks,
  previewSyntheticVirtualFogWorkload,
  runVirtualFogExperiment,
  startVirtualFogBenchmark,
  type Algorithm,
  type VirtualFogBenchmark,
  type VirtualFogExperiment,
  type VirtualFogNode,
  type VirtualFogOperation,
  type VirtualFogTask,
} from '../api'
import PythonTopologyEditor from './PythonTopologyEditor'
import {
  EmptyState,
  ErrorState,
  LoadingState,
  MetricCard,
  StatusBadge,
} from './SharedShell'

type PythonTab =
  | 'overview'
  | 'topology'
  | 'workload'
  | 'scheduling'
  | 'execution'
  | 'results'
  | 'benchmarks'
  | 'history'

const operationLabels: Record<VirtualFogOperation, string> = {
  air_quality_classification: 'Air-quality classification',
  anomaly_analysis: 'Anomaly analysis',
  trend_analysis: 'Pollution trend analysis',
  regional_aggregation: 'Regional aggregation',
  sensor_data_processing: 'Sensor data processing',
}

const tabs: Array<{ id: PythonTab; label: string; icon: string }> = [
  { id: 'overview', label: 'Overview', icon: 'grid_view' },
  { id: 'topology', label: 'Topology', icon: 'account_tree' },
  { id: 'workload', label: 'Workload Designer', icon: 'tune' },
  { id: 'scheduling', label: 'Scheduling', icon: 'route' },
  { id: 'execution', label: 'Execution', icon: 'play_circle' },
  { id: 'results', label: 'Results', icon: 'analytics' },
  { id: 'benchmarks', label: 'Benchmarks', icon: 'science' },
  { id: 'history', label: 'History', icon: 'history' },
]

export default function PythonSimulatorWorkspace() {
  const [activeTab, setActiveTab] = useState<PythonTab>('overview')
  const [nodes, setNodes] = useState<VirtualFogNode[]>([])
  const [observations, setObservations] = useState<number>(0)
  const [tasks, setTasks] = useState<VirtualFogTask[]>([])
  const [algorithms, setAlgorithms] = useState<Array<{ id: Algorithm; label: string }>>([])
  const [experiments, setExperiments] = useState<VirtualFogExperiment[]>([])
  const [benchmarks, setBenchmarks] = useState<VirtualFogBenchmark[]>([])
  const [currentExperiment, setCurrentExperiment] = useState<VirtualFogExperiment | null>(null)
  const [currentBenchmark, setCurrentBenchmark] = useState<VirtualFogBenchmark | null>(null)
  const [selectedNodeIds, setSelectedNodeIds] = useState<string[]>([])
  const [selectedObservationIds, setSelectedObservationIds] = useState<number[]>([])
  const [selectedTaskIds, setSelectedTaskIds] = useState<string[]>([])
  const [selectedAlgorithms, setSelectedAlgorithms] = useState<Algorithm[]>([])
  const [schedulingMode, setSchedulingMode] = useState<'manual' | 'adaptive'>('manual')
  const [adaptiveObjective, setAdaptiveObjective] =
    useState<'balanced' | 'latency' | 'resource_utilization'>('balanced')
  const [workloadMode, setWorkloadMode] = useState<'openaq' | 'synthetic'>('openaq')
  const [syntheticProfile, setSyntheticProfile] =
    useState<'balanced' | 'traffic_monitoring' | 'healthcare_monitoring' | 'industrial_iot'>('balanced')
  const [syntheticCount, setSyntheticCount] = useState(20)
  const [syntheticSeed, setSyntheticSeed] = useState(20261207)
  const [infeasibleTaskPercentage, setInfeasibleTaskPercentage] = useState(15)
  const [syntheticPreview, setSyntheticPreview] = useState<
    Awaited<ReturnType<typeof previewSyntheticVirtualFogWorkload>> | null
  >(null)
  const [taskCount, setTaskCount] = useState(8)
  const [observationsPerTask, setObservationsPerTask] = useState(1)
  const [operations, setOperations] = useState<VirtualFogOperation[]>([
    'air_quality_classification',
  ])
  const [randomSeed, setRandomSeed] = useState(20261207)
  const [repetitions, setRepetitions] = useState(1)
  const [concurrentTasks, setConcurrentTasks] = useState(1)
  const [faultJson, setFaultJson] = useState('[]')
  const [requirements] = useState({
    cpu_cores: '',
    memory_mb: '',
    storage_mb: '',
    network_payload_mb: '',
  })
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [playbackIndex, setPlaybackIndex] = useState(0)
  const [playbackRunning, setPlaybackRunning] = useState(false)

  const refresh = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [
        nodesResponse,
        observationsResponse,
        tasksResponse,
        algorithmsResponse,
        experimentsResponse,
        benchmarksResponse,
      ] = await Promise.all([
        getVirtualFogNodes(),
        getVirtualFogObservations(500, 0),
        getVirtualFogTasks(),
        getVirtualFogAlgorithms(),
        getVirtualFogExperiments(),
        getVirtualFogBenchmarks(),
      ])
      setNodes(nodesResponse.nodes)
      setObservations(observationsResponse.total)
      setTasks(tasksResponse.tasks)
      setAlgorithms(algorithmsResponse.algorithms)
      setExperiments(experimentsResponse.experiments)
      setBenchmarks(benchmarksResponse.benchmarks)
      setSelectedNodeIds((current) =>
        current.length
          ? current.filter((id) => nodesResponse.nodes.some((node) => node.node_id === id))
          : nodesResponse.nodes.map((node) => node.node_id),
      )
      setSelectedTaskIds((current) =>
        current.length
          ? current.filter((id) => tasksResponse.tasks.some((task) => task.task_id === id))
          : tasksResponse.tasks.map((task) => task.task_id),
      )
      setSelectedObservationIds((current) =>
        current.length
          ? current
          : observationsResponse.observations
              .slice(0, Math.min(20, observationsResponse.observations.length))
              .map((observation) => observation.measurement_id),
      )
      setSelectedAlgorithms((current) =>
        current.length
          ? current
          : algorithmsResponse.algorithms.map((algorithm) => algorithm.id),
      )
    } catch (loadError: unknown) {
      setError(loadError instanceof Error ? loadError.message : 'Could not load Python Simulator data.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void refresh()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [refresh])

  useEffect(() => {
    if (!playbackRunning || !currentExperiment) return
    const outcomes = currentExperiment.results.runs.flatMap((run) => run.task_outcomes)
    if (outcomes.length === 0) return
    const timer = window.setTimeout(() => {
      if (playbackIndex >= outcomes.length - 1) {
        setPlaybackRunning(false)
        return
      }
      setPlaybackIndex((index) => index + 1)
    }, 700)
    return () => window.clearTimeout(timer)
  }, [playbackIndex, playbackRunning, currentExperiment])

  const highlightedNodeIds = useMemo(() => {
    if (!currentExperiment) return []
    const outcome = currentExperiment.results.runs
      .flatMap((run) => run.task_outcomes)
      .sort((left, right) =>
        (left.processing_started_at ?? '').localeCompare(right.processing_started_at ?? ''),
      )[playbackIndex]
    return outcome?.assigned_node_id ? [outcome.assigned_node_id] : []
  }, [currentExperiment, playbackIndex])

  const addNode = async (nodeType: 'cloud' | 'edge') => {
    setBusy(true)
    setError(null)
    try {
      const response = await generateVirtualFogNodes({
        count: nodeType === 'cloud' ? 2 : 1,
        hardware_profile: 'edge_cloud',
        utilization: 'variable',
        overrides: {},
        availability_percent: 100,
        randomize: true,
        random_seed: randomSeed,
      })
      const matching = nodeType === 'cloud'
        ? response.nodes.filter((node) => node.config.node_type === 'cloud')
        : response.nodes.filter((node) => node.config.node_type === 'edge')
      setNodes(response.nodes)
      setSelectedNodeIds((current) => [
        ...new Set([...current, ...(matching[0] ? [matching[0].node_id] : [])]),
      ])
      setNotice(`Generated one virtual ${nodeType} device.`)
    } catch (nodeError: unknown) {
      setError(nodeError instanceof Error ? nodeError.message : 'Could not generate virtual node.')
    } finally {
      setBusy(false)
    }
  }

  const generateTemplate = async (
    template:
      | 'three_tier'
      | 'smart_city'
      | 'smart_healthcare'
      | 'smart_traffic'
      | 'industrial_iot'
      | 'distributed_fog',
  ) => {
    const profile =
      template === 'three_tier'
        ? { count: 6, hardware_profile: 'edge_cloud' as const, utilization: 'variable' as const }
        : template === 'smart_healthcare'
          ? { count: 5, hardware_profile: 'heterogeneous' as const, utilization: 'low' as const }
          : template === 'smart_traffic'
            ? { count: 7, hardware_profile: 'heterogeneous' as const, utilization: 'variable' as const }
            : template === 'industrial_iot'
              ? { count: 8, hardware_profile: 'edge_cloud' as const, utilization: 'high' as const }
              : template === 'distributed_fog'
                ? { count: 10, hardware_profile: 'heterogeneous' as const, utilization: 'variable' as const }
                : { count: 9, hardware_profile: 'heterogeneous' as const, utilization: 'variable' as const }
    setBusy(true)
    setError(null)
    try {
      await clearVirtualFogNodes()
      const response = await generateVirtualFogNodes({
        count: profile.count,
        hardware_profile: profile.hardware_profile,
        utilization: profile.utilization,
        overrides: {},
        availability_percent: 100,
        randomize: true,
        random_seed: randomSeed,
      })
      setNodes(response.nodes)
      setSelectedNodeIds(response.nodes.map((node) => node.node_id))
      setNotice(`Generated the ${template.replaceAll('_', ' ')} topology template.`)
    } catch (templateError: unknown) {
      setError(templateError instanceof Error ? templateError.message : 'Could not generate topology template.')
    } finally {
      setBusy(false)
    }
  }

  const generateOpenAQTasks = async (event: FormEvent) => {
    event.preventDefault()
    if (selectedObservationIds.length === 0) {
      setError('Select at least one persisted OpenAQ observation.')
      return
    }
    if (operations.length === 0) {
      setError('Select at least one workload operation.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const response = await generateVirtualFogTasks({
        count: taskCount,
        operations,
        measurement_ids: selectedObservationIds,
        random_seed: randomSeed,
        observations_per_task: observationsPerTask,
      })
      setTasks(response.tasks)
      setSelectedTaskIds(response.tasks.map((task) => task.task_id))
      setSyntheticPreview(null)
      setNotice(`Generated ${response.tasks.length} OpenAQ-derived simulated tasks.`)
    } catch (taskError: unknown) {
      setError(taskError instanceof Error ? taskError.message : 'Could not generate workload.')
    } finally {
      setBusy(false)
    }
  }

  const previewSynthetic = async () => {
    if (selectedNodeIds.length === 0) {
      setError('Select at least one virtual node to generate topology-aware task feasibility.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const normalizedRequirements = Object.fromEntries(
        Object.entries(requirements)
          .filter(([, value]) => value.trim() !== '')
          .map(([key, value]) => [key === 'memory_mb' ? 'memory_mb' : key, Number(value)])
          .filter(([, value]) => Number.isFinite(value)),
      )
      const preview = await previewSyntheticVirtualFogWorkload({
        count: syntheticCount,
        profile: syntheticProfile,
        random_seed: syntheticSeed,
        requirements: normalizedRequirements,
        selected_node_ids: selectedNodeIds,
        infeasible_task_percentage: infeasibleTaskPercentage,
      })
      setSyntheticPreview(preview)
      setNotice(
        `Previewed ${preview.tasks.length} synthetic tasks (${preview.feasibility_counts.INFEASIBLE ?? 0} topology-infeasible); no sensor observations were generated.`,
      )
    } catch (previewError: unknown) {
      setError(previewError instanceof Error ? previewError.message : 'Could not preview synthetic workload.')
    } finally {
      setBusy(false)
    }
  }

  const runPythonExperiment = async () => {
    if (selectedNodeIds.length === 0) {
      setError('Select at least one virtual node.')
      return
    }
    if (workloadMode === 'openaq' && selectedTaskIds.length === 0) {
      setError('Select at least one OpenAQ-derived task.')
      return
    }
    if (selectedAlgorithms.length === 0) {
      setError('Select at least one scheduler.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      let parsedFaults: Array<{
        before_task_id: string
        node_id: string
        available: boolean
      }> = []
      if (faultJson.trim()) {
        const parsed = JSON.parse(faultJson)
        if (!Array.isArray(parsed)) throw new Error('Fault schedule must be a JSON array.')
        parsedFaults = parsed
      }
      const normalizedRequirements = Object.fromEntries(
        Object.entries(requirements)
          .filter(([, value]) => value.trim() !== '')
          .map(([key, value]) => [key, Number(value)])
          .filter(([, value]) => Number.isFinite(value)),
      )
      if (workloadMode === 'synthetic') {
        const benchmark = await startVirtualFogBenchmark({
          engines: ['python'],
          algorithms: selectedAlgorithms,
          repetitions,
          random_seed: randomSeed,
          selected_node_ids: selectedNodeIds,
          workload_mode: 'synthetic',
          synthetic_profile: syntheticProfile,
          infeasible_task_percentage: infeasibleTaskPercentage,
          scale_profiles: [{
            name: `synthetic-${syntheticProfile}-${syntheticCount}`,
            task_count: syntheticCount,
            device_count: selectedNodeIds.length,
          }],
          workload_profile: 'selected_mix',
          requirements: normalizedRequirements,
          concurrent_tasks: concurrentTasks,
          simulation_timeout_seconds: 2000,
          include_adaptive: schedulingMode === 'adaptive',
          adaptive_objective: adaptiveObjective,
          fault_injections: parsedFaults,
          ifogsim2_parameters: {
            mips_per_core: 1000,
            busy_watts_per_core: 10,
            idle_watts_per_core: 2,
            processing_rate: 0,
          },
        })
        setCurrentBenchmark(benchmark.benchmark)
        setNotice(`Started synthetic Python benchmark ${benchmark.benchmark.benchmark_id}.`)
        setActiveTab('benchmarks')
      } else {
        const experiment = await runVirtualFogExperiment({
          engine: 'python',
          task_ids: selectedTaskIds,
          algorithms: selectedAlgorithms,
          repetitions,
          selected_node_ids: selectedNodeIds,
          random_seed: randomSeed,
          processing_repetitions: 1,
          concurrent_tasks: concurrentTasks,
          requirements: normalizedRequirements,
          scheduling_mode: schedulingMode,
          adaptive_objective: adaptiveObjective,
          fault_injections: parsedFaults,
        } as Parameters<typeof runVirtualFogExperiment>[0])
        setCurrentExperiment(experiment.experiment)
        setExperiments((current) => [
          experiment.experiment,
          ...current.filter((item) => item.experiment_id !== experiment.experiment.experiment_id),
        ])
        setNotice(`Completed Python experiment ${experiment.experiment.experiment_id}.`)
        setActiveTab('results')
      }
      await refresh()
    } catch (runError: unknown) {
      setError(runError instanceof Error ? runError.message : 'Could not run Python experiment.')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (!currentBenchmark || currentBenchmark.status !== 'running') return
    const timer = window.setInterval(async () => {
      try {
        const response = await getVirtualFogBenchmarks()
        const matched = response.benchmarks.find(
          (benchmark) => benchmark.benchmark_id === currentBenchmark.benchmark_id,
        )
        if (matched) {
          setCurrentBenchmark(matched)
          setBenchmarks(response.benchmarks)
          if (matched.status !== 'running') {
            const detailed = await getVirtualFogBenchmarkResults(matched.benchmark_id)
            setCurrentBenchmark(detailed.benchmark)
          }
        }
      } catch {
        // The benchmark remains accessible in history if this poll fails.
      }
    }, 1000)
    return () => window.clearInterval(timer)
  }, [currentBenchmark])

  const loadExperiment = async (experimentId: string) => {
    try {
      const response = await getVirtualFogExperiment(experimentId)
      setCurrentExperiment(response.experiment)
      setPlaybackIndex(0)
      setPlaybackRunning(false)
      setActiveTab('results')
    } catch (loadError: unknown) {
      setError(loadError instanceof Error ? loadError.message : 'Could not load experiment.')
    }
  }

  const startMatchedBenchmark = async () => {
    if (selectedNodeIds.length === 0) {
      setError('Select at least one virtual node.')
      return
    }
    if (workloadMode === 'openaq' && selectedTaskIds.length === 0) {
      setError('Select at least one OpenAQ-derived task.')
      return
    }
    if (selectedAlgorithms.length === 0) {
      setError('Select at least one scheduler.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const normalizedRequirements = Object.fromEntries(
        Object.entries(requirements)
          .filter(([, value]) => value.trim() !== '')
          .map(([key, value]) => [key, Number(value)])
          .filter(([, value]) => Number.isFinite(value)),
      )
      const response = await startVirtualFogBenchmark({
        engines: ['python'],
        algorithms: selectedAlgorithms,
        repetitions,
        random_seed: randomSeed,
        selected_node_ids: selectedNodeIds,
        selected_task_ids: workloadMode === 'openaq' ? selectedTaskIds : undefined,
        workload_mode: workloadMode,
        synthetic_profile: workloadMode === 'synthetic' ? syntheticProfile : undefined,
        infeasible_task_percentage: workloadMode === 'synthetic' ? infeasibleTaskPercentage : undefined,
        scale_profiles: [{
          name: `${workloadMode}-${workloadMode === 'synthetic' ? syntheticCount : selectedTaskIds.length}-tasks`,
          task_count: workloadMode === 'synthetic' ? syntheticCount : selectedTaskIds.length,
          device_count: selectedNodeIds.length,
        }],
        workload_profile: 'selected_mix',
        requirements: normalizedRequirements,
        concurrent_tasks: concurrentTasks,
        simulation_timeout_seconds: 2000,
        include_adaptive: schedulingMode === 'adaptive',
        adaptive_objective: adaptiveObjective,
        ifogsim2_parameters: {
          mips_per_core: 1000,
          busy_watts_per_core: 10,
          idle_watts_per_core: 2,
          processing_rate: 0,
        },
      })
      setCurrentBenchmark(response.benchmark)
      setBenchmarks((current) => [
        response.benchmark,
        ...current.filter((benchmark) => benchmark.benchmark_id !== response.benchmark.benchmark_id),
      ])
      setNotice(`Started Python benchmark suite ${response.benchmark.benchmark_id}.`)
    } catch (benchmarkError: unknown) {
      setError(benchmarkError instanceof Error ? benchmarkError.message : 'Could not start benchmark.')
    } finally {
      setBusy(false)
    }
  }

  const playbackOutcomes = useMemo(
    () =>
      currentExperiment
        ? currentExperiment.results.runs
            .flatMap((run) =>
              run.task_outcomes.map((outcome) => ({
                ...outcome,
                run_algorithm: run.algorithm_label,
              })),
            )
            .sort((left, right) =>
              (left.processing_started_at ?? '').localeCompare(right.processing_started_at ?? ''),
            )
        : [],
    [currentExperiment],
  )

  const playbackOutcome =
    playbackOutcomes.length > 0
      ? playbackOutcomes[Math.min(playbackIndex, playbackOutcomes.length - 1)]
      : null
  const resultSummaries = currentExperiment?.results.algorithms ?? []
  const categoryDefinitions = [
    {
      label: 'Completion rate',
      metric: 'completion_rate_percent',
      unit: '%',
      higherIsBetter: true,
    },
    {
      label: 'Acceptance rate',
      metric: 'acceptance_rate_percent',
      unit: '%',
      higherIsBetter: true,
    },
    {
      label: 'Rejection rate',
      metric: 'rejection_rate_percent',
      unit: '%',
      higherIsBetter: false,
    },
    {
      label: 'Throughput',
      metric: 'throughput_tasks_per_second',
      unit: 'tasks/s',
      higherIsBetter: true,
    },
    {
      label: 'Host processing duration',
      metric: 'average_processing_duration_ms',
      unit: 'ms',
      higherIsBetter: false,
    },
    {
      label: 'Scheduling overhead',
      metric: 'average_scheduling_overhead_ms',
      unit: 'ms',
      higherIsBetter: false,
    },
  ] as const
  const bestByCategory = categoryDefinitions.flatMap((category) => {
    const candidates = resultSummaries
      .map((summary) => ({
        summary,
        value: summary[category.metric],
      }))
      .filter(
        (candidate): candidate is typeof candidate & { value: number } =>
          typeof candidate.value === 'number' && Number.isFinite(candidate.value),
      )
    if (!candidates.length) return []
    const best = candidates.reduce((selected, candidate) => {
      const better = category.higherIsBetter
        ? candidate.value > selected.value
        : candidate.value < selected.value
      return better ? candidate : selected
    })
    return [{ ...best, label: category.label, unit: category.unit }]
  })

  if (loading) {
    return <LoadingState label="Loading Python Simulator workspace" />
  }

  return (
    <div className="python-simulator dashboard-content">
      <section className="workspace-heading python-simulator-heading">
        <div>
          <span className="section-label">Simulation Lab · Python Simulator</span>
          <h1>Python Experiment Studio</h1>
          <p>Design virtual topology, configure workloads, execute existing schedulers, and understand persisted results.</p>
        </div>
        <StatusBadge tone="info">PYTHON · SIMULATED</StatusBadge>
      </section>

      {error && <ErrorState message={error} />}
      {notice && <div className="python-notice" role="status">{notice}</div>}

      <nav className="python-tab-list" aria-label="Python Simulator sections">
        {tabs.map((tab) => (
          <button
            type="button"
            key={tab.id}
            className={activeTab === tab.id ? 'python-tab python-tab--active' : 'python-tab'}
            onClick={() => setActiveTab(tab.id)}
          >
            <span className="material-symbols-outlined" aria-hidden="true">{tab.icon}</span>
            {tab.label}
          </button>
        ))}
      </nav>

      {activeTab === 'overview' && (
        <section className="python-overview-grid">
          <MetricCard label="Virtual devices" value={nodes.length} detail={`${selectedNodeIds.length} selected`} tone="info" />
          <MetricCard label="Generated tasks" value={tasks.length} detail={`${selectedTaskIds.length} selected`} />
          <MetricCard label="Stored observations" value={observations} detail="OpenAQ measurements" tone="success" />
          <MetricCard label="Saved experiments" value={experiments.length} detail={`${benchmarks.length} benchmark suites`} />
          <article className="python-overview-actions panel">
            <span className="section-label">Experiment workflow</span>
            <div>
              <button type="button" className="button button-primary" onClick={() => setActiveTab('topology')}>Design topology</button>
              <button type="button" className="button button-secondary" onClick={() => setActiveTab('workload')}>Configure workload</button>
              <button type="button" className="button button-secondary" onClick={() => setActiveTab('execution')}>Run experiment</button>
            </div>
          </article>
        </section>
      )}

      {activeTab === 'topology' && (
        <section className="python-topology-workspace">
          <PythonTopologyEditor
            nodes={nodes}
            highlightedNodeIds={highlightedNodeIds}
            onNodesChange={setNodes}
            onAddNode={addNode}
            onGenerateTemplate={generateTemplate}
          />
        </section>
      )}

      {activeTab === 'workload' && (
        <section className="python-workload-grid">
          <article className="panel python-workload-config">
            <div className="python-panel-heading">
              <span className="section-label">Workload source</span>
              <strong>{workloadMode === 'openaq' ? 'Persisted OpenAQ observations' : 'Synthetic workload descriptors'}</strong>
            </div>
            <div className="python-form-grid">
              <label><span>Input mode</span><select value={workloadMode} onChange={(event) => setWorkloadMode(event.target.value as 'openaq' | 'synthetic')}><option value="openaq">OpenAQ observations</option><option value="synthetic">Synthetic (not sensor data)</option></select></label>
              {workloadMode === 'synthetic' ? (
                <>
                  <label><span>Profile</span><select value={syntheticProfile} onChange={(event) => setSyntheticProfile(event.target.value as typeof syntheticProfile)}><option value="balanced">Balanced</option><option value="traffic_monitoring">Traffic monitoring</option><option value="healthcare_monitoring">Healthcare monitoring</option><option value="industrial_iot">Industrial IoT</option></select></label>
                  <label><span>Task count</span><input type="number" min="1" max="500" value={syntheticCount} onChange={(event) => setSyntheticCount(Number(event.target.value))} /></label>
                  <label><span>Seed</span><input type="number" min="0" max="4294967295" value={syntheticSeed} onChange={(event) => setSyntheticSeed(Number(event.target.value))} /></label>
                  <label><span>Target infeasible (%)</span><input type="number" min="0" max="100" value={infeasibleTaskPercentage} onChange={(event) => setInfeasibleTaskPercentage(Number(event.target.value))} /></label>
                  <button type="button" className="button button-primary" disabled={busy} onClick={() => void previewSynthetic()}>Preview synthetic workload</button>
                </>
              ) : (
                <>
                  <label><span>Task count</span><input type="number" min="1" max="500" value={taskCount} onChange={(event) => setTaskCount(Number(event.target.value))} /></label>
                  <label><span>Observations per task</span><input type="number" min="1" max="500" value={observationsPerTask} onChange={(event) => setObservationsPerTask(Number(event.target.value))} /></label>
                  <label><span>Seed</span><input type="number" min="0" max="4294967295" value={randomSeed} onChange={(event) => setRandomSeed(Number(event.target.value))} /></label>
                  <div className="python-operation-list">
                    {(Object.keys(operationLabels) as VirtualFogOperation[]).map((operation) => (
                      <label key={operation}>
                        <input type="checkbox" checked={operations.includes(operation)} onChange={() => setOperations((current) => current.includes(operation) ? current.filter((item) => item !== operation) : [...current, operation])} />
                        <span>{operationLabels[operation]}</span>
                      </label>
                    ))}
                  </div>
                  <button type="button" className="button button-primary" disabled={busy} onClick={(event) => void generateOpenAQTasks(event)}>Generate OpenAQ tasks</button>
                </>
              )}
            </div>
          </article>
          <article className="panel python-workload-preview">
            <div className="python-panel-heading">
              <span className="section-label">Preview</span>
              <strong>{workloadMode === 'synthetic' ? 'Synthetic descriptor preview' : `${tasks.length} generated task(s)`}</strong>
            </div>
            {workloadMode === 'synthetic' ? (
              syntheticPreview ? (
                <>
                  <StatusBadge tone="warning">SYNTHETIC · UNCALIBRATED</StatusBadge>
                  <p>Fingerprint: <code>{syntheticPreview.workload_fingerprint}</code></p>
                  <p>
                    Feasibility: {Object.entries(syntheticPreview.feasibility_counts)
                      .map(([classification, count]) => `${classification.toLowerCase().replaceAll('_', ' ')} ${count}`)
                      .join(' · ')}
                  </p>
                  <div className="python-preview-list">
                    {syntheticPreview.tasks.slice(0, 20).map((task) => (
                      <div key={task.task_id}>
                        <strong>{task.task_id}</strong>
                        <small>{task.resource_estimate.cpu_cores} cores · {task.resource_estimate.memory_mb} MB · {task.resource_estimate.estimated_processing_ms} ms estimate</small>
                      </div>
                    ))}
                  </div>
                </>
              ) : <EmptyState icon="schema" title="No synthetic preview" description="Configure and preview a synthetic workload to inspect uncalibrated task descriptors." />
            ) : tasks.length === 0 ? (
              <EmptyState icon="sensors" title="No generated tasks" description="Select persisted OpenAQ observations and generate simulated task inputs." />
            ) : (
              <div className="python-preview-list">
                {tasks.slice(0, 30).map((task) => (
                  <label key={task.task_id}>
                    <input type="checkbox" checked={selectedTaskIds.includes(task.task_id)} onChange={() => setSelectedTaskIds((current) => current.includes(task.task_id) ? current.filter((id) => id !== task.task_id) : [...current, task.task_id])} />
                    <span><strong>{operationLabels[task.operation]}</strong><small>{task.source_observation.parameter}: {task.source_observation.value} {task.source_observation.unit}</small></span>
                  </label>
                ))}
              </div>
            )}
          </article>
        </section>
      )}

      {activeTab === 'scheduling' && (
        <section className="python-scheduling-grid">
          <article className="panel python-scheduling-policy">
            <div className="python-panel-heading">
              <span className="section-label">Existing schedulers</span>
              <strong>{selectedAlgorithms.length} selected</strong>
            </div>
            <div className="python-algorithm-grid">
              {algorithms.map((algorithm) => (
                <label className="python-algorithm-option" key={algorithm.id}>
                  <input
                    type="checkbox"
                    checked={selectedAlgorithms.includes(algorithm.id)}
                    onChange={() => setSelectedAlgorithms((current) =>
                      current.includes(algorithm.id)
                        ? current.filter((id) => id !== algorithm.id)
                        : [...current, algorithm.id],
                    )}
                  />
                  <span>
                    <strong>{algorithm.label}</strong>
                    <code>{algorithm.id}</code>
                  </span>
                </label>
              ))}
            </div>
          </article>
          <article className="panel python-scheduling-config">
            <div className="python-panel-heading">
              <span className="section-label">Selection mode</span>
              <strong>{schedulingMode === 'adaptive' ? 'Adaptive orchestration' : 'Manual policies'}</strong>
            </div>
            <div className="python-form-grid">
              <label>
                <span>Scheduling mode</span>
                <select value={schedulingMode} onChange={(event) => setSchedulingMode(event.target.value as 'manual' | 'adaptive')}>
                  <option value="manual">Manual scheduler selection</option>
                  <option value="adaptive">Adaptive orchestration</option>
                </select>
              </label>
              {schedulingMode === 'adaptive' && (
                <label>
                  <span>Adaptive objective</span>
                  <select value={adaptiveObjective} onChange={(event) => setAdaptiveObjective(event.target.value as typeof adaptiveObjective)}>
                    <option value="balanced">Balanced</option>
                    <option value="latency">Latency</option>
                    <option value="resource_utilization">Resource utilization</option>
                  </select>
                </label>
              )}
              <label>
                <span>Repetitions</span>
                <input type="number" min="1" max="10" value={repetitions} onChange={(event) => setRepetitions(Number(event.target.value))} />
              </label>
              <label>
                <span>Concurrent tasks</span>
                <input type="number" min="1" max="20" value={concurrentTasks} onChange={(event) => setConcurrentTasks(Number(event.target.value))} />
              </label>
            </div>
            <div className="python-adaptive-explanation">
              <StatusBadge tone={schedulingMode === 'adaptive' ? 'info' : 'neutral'}>
                {schedulingMode === 'adaptive' ? 'DETERMINISTIC META-POLICY' : 'DIRECT POLICY'}
              </StatusBadge>
              <p>
                Adaptive orchestration evaluates plans from the existing scheduler implementations.
                It is not a learned predictor or a reimplementation of the schedulers.
              </p>
            </div>
            <label className="python-fault-input">
              <span>Python-only fault schedule (JSON)</span>
              <textarea
                rows={5}
                value={faultJson}
                onChange={(event) => setFaultJson(event.target.value)}
                placeholder={'[{"before_task_id":"vtask-...","node_id":"vnode-...","available":false}]'}
              />
              <small>Controlled availability transitions occur before task batches. iFogSim2 faults are not supported.</small>
            </label>
          </article>
        </section>
      )}

      {activeTab === 'execution' && (
        <section className="python-execution-grid">
          <article className="panel python-execution-summary">
            <div className="python-panel-heading">
              <span className="section-label">Experiment configuration</span>
              <strong>Python engine</strong>
            </div>
            <dl>
              <div><dt>Virtual nodes</dt><dd>{selectedNodeIds.length}</dd></div>
              <div><dt>Workload tasks</dt><dd>{workloadMode === 'synthetic' ? syntheticCount : selectedTaskIds.length}</dd></div>
              <div><dt>Schedulers</dt><dd>{selectedAlgorithms.length}</dd></div>
              <div><dt>Repetitions</dt><dd>{repetitions}</dd></div>
              <div><dt>Seed</dt><dd>{workloadMode === 'synthetic' ? syntheticSeed : randomSeed}</dd></div>
              <div><dt>Mode</dt><dd>{schedulingMode}</dd></div>
            </dl>
            <button type="button" className="button button-primary" disabled={busy} onClick={() => void runPythonExperiment()}>
              {busy ? 'Running…' : 'Run Python experiment'}
            </button>
          </article>
          <article className="panel python-execution-timeline">
            <div className="python-panel-heading">
              <span className="section-label">Execution / event playback</span>
              <strong>{currentExperiment?.status ?? 'Ready'}</strong>
            </div>
            {currentExperiment ? (
              <>
                <div className="python-playback-controls">
                  <button type="button" className="button button-secondary" onClick={() => { setPlaybackIndex(0); setPlaybackRunning(false) }}>Reset</button>
                  <button type="button" className="button button-primary" onClick={() => setPlaybackRunning((running) => !running)}>{playbackRunning ? 'Pause' : 'Play'}</button>
                  <button type="button" className="button button-secondary" onClick={() => setPlaybackIndex((index) => Math.min(index + 1, Math.max(playbackOutcomes.length - 1, 0)))}>Step</button>
                  <span>{playbackOutcomes.length === 0 ? '0' : `${Math.min(playbackIndex + 1, playbackOutcomes.length)} / ${playbackOutcomes.length}`}</span>
                </div>
                {playbackOutcome ? (
                  <div className="python-playback-event">
                    <StatusBadge tone={playbackOutcome.status === 'COMPLETED' ? 'success' : playbackOutcome.status === 'REJECTED' ? 'warning' : 'danger'}>
                      {playbackOutcome.status}
                    </StatusBadge>
                    <strong>{playbackOutcome.task_id}</strong>
                    <span>Node: {playbackOutcome.assigned_node_id ?? 'Not assigned'}</span>
                    <small>{playbackOutcome.explanation ?? playbackOutcome.error ?? 'Persisted task outcome'}</small>
                  </div>
                ) : (
                  <EmptyState icon="event_note" title="No task events" description="This experiment does not contain task timeline events." />
                )}
              </>
            ) : (
              <EmptyState icon="play_circle" title="No run selected" description="Run a Python experiment to inspect persisted task outcomes and placement." />
            )}
          </article>
        </section>
      )}

      {activeTab === 'results' && (
        <section className="python-results">
          {currentExperiment ? (
            <>
              <div className="python-results-heading">
                <div>
                  <span className="section-label">Python experiment</span>
                  <h2>{currentExperiment.experiment_id}</h2>
                </div>
                <StatusBadge tone={currentExperiment.status === 'completed' ? 'success' : currentExperiment.status === 'failed' ? 'danger' : 'warning'}>
                  {currentExperiment.status}
                </StatusBadge>
              </div>
              <section className="panel python-best-categories">
                <div className="python-panel-heading">
                  <span className="section-label">Best by category</span>
                  <strong>Algorithm leaders for this experiment</strong>
                </div>
                <div className="python-category-grid">
                  {bestByCategory.map((category) => (
                    <article key={category.label}>
                      <span>{category.label}</span>
                      <strong>{category.summary.algorithm_label}</strong>
                      <small>{category.value.toFixed(2)} {category.unit}</small>
                    </article>
                  ))}
                  {bestByCategory.length === 0 && (
                    <p>No comparable metrics are available for this experiment.</p>
                  )}
                </div>
              </section>
              <div className="python-results-grid">
                {currentExperiment.results.algorithms.map((summary) => (
                  <article className="panel python-result-card" key={`${summary.algorithm}-${summary.repetition_count}`}>
                    <strong>{summary.algorithm_label}</strong>
                    {(() => {
                      const total = summary.task_count
                      const completed = summary.completed_task_count ?? summary.successful_task_count
                      const rejected = summary.rejected_task_count
                      const failed = summary.failed_task_count ?? 0
                      const pending = summary.pending_task_count ?? 0
                      return (
                        <>
                          <div
                            className="python-outcome-bar"
                            role="img"
                            aria-label={`Completed ${completed}, rejected ${rejected}, failed ${failed}, pending ${pending} of ${total} tasks`}
                          >
                            <span className="python-outcome-completed" style={{ width: `${total ? completed / total * 100 : 0}%` }} />
                            <span className="python-outcome-rejected" style={{ width: `${total ? rejected / total * 100 : 0}%` }} />
                            <span className="python-outcome-failed" style={{ width: `${total ? failed / total * 100 : 0}%` }} />
                            <span className="python-outcome-pending" style={{ width: `${total ? pending / total * 100 : 0}%` }} />
                          </div>
                          <div className="python-outcome-legend">
                            <span>Completed {completed}</span>
                            <span>Rejected {rejected}</span>
                            <span>Failed {failed}</span>
                            <span>Pending {pending}</span>
                          </div>
                        </>
                      )
                    })()}
                    <dl>
                      <div><dt>Generated</dt><dd>{summary.task_count}</dd></div>
                      <div><dt>Accepted</dt><dd>{summary.accepted_task_count ?? '—'}</dd></div>
                      <div><dt>Completed</dt><dd>{summary.completed_task_count ?? summary.successful_task_count}</dd></div>
                      <div><dt>Rejected</dt><dd>{summary.rejected_task_count}</dd></div>
                      <div><dt>Failed</dt><dd>{summary.failed_task_count ?? 0}</dd></div>
                      <div><dt>Pending</dt><dd>{summary.pending_task_count ?? 0}</dd></div>
                      <div><dt>Acceptance rate</dt><dd>{summary.acceptance_rate_percent?.toFixed(1) ?? '—'}%</dd></div>
                      <div><dt>Rejection rate</dt><dd>{summary.rejection_rate_percent?.toFixed(1) ?? '—'}%</dd></div>
                      <div><dt>Completion rate</dt><dd>{summary.completion_rate_percent?.toFixed(1) ?? '—'}%</dd></div>
                      <div><dt>Failure rate</dt><dd>{summary.failure_rate_percent?.toFixed(1) ?? '—'}%</dd></div>
                      <div><dt>Scheduling overhead</dt><dd>{summary.average_scheduling_overhead_ms?.toFixed(3) ?? '—'} ms</dd></div>
                      <div><dt>Processing duration</dt><dd>{summary.average_processing_duration_ms?.toFixed(3) ?? '—'} ms host</dd></div>
                    </dl>
                    {!!Object.keys(summary.rejection_reason_counts ?? {}).length && (
                      <div className="python-rejection-reasons">
                        <strong>Rejection reasons</strong>
                        {Object.entries(summary.rejection_reason_counts ?? {}).map(([reason, count]) => (
                          <span key={reason}>{reason}: {count}</span>
                        ))}
                      </div>
                    )}
                  </article>
                ))}
              </div>
              <div className="python-placements panel">
                <div className="python-panel-heading">
                  <span className="section-label">Placement analysis</span>
                  <strong>Current playback placement</strong>
                </div>
                {playbackOutcome ? (
                  <p>
                    Task <code>{playbackOutcome.task_id}</code> is assigned to{' '}
                    <strong>{playbackOutcome.assigned_node_id ?? 'no node'}</strong>.
                  </p>
                ) : (
                  <p>No persisted placement outcome is available.</p>
                )}
              </div>
            </>
          ) : (
            <EmptyState icon="analytics" title="No experiment selected" description="Run or load a Python experiment to display persisted results." />
          )}
        </section>
      )}

      {activeTab === 'benchmarks' && (
        <section className="python-benchmark-grid">
          <article className="panel python-benchmark-controls">
            <div className="python-panel-heading">
              <span className="section-label">Matched benchmark</span>
              <strong>Python engine</strong>
            </div>
            <p>Uses the same workload, topology snapshot, seed and repetitions for every selected algorithm.</p>
            <button type="button" className="button button-primary" disabled={busy} onClick={() => void startMatchedBenchmark()}>
              Start matched benchmark
            </button>
          </article>
          <article className="panel python-benchmark-results">
            <div className="python-panel-heading">
              <span className="section-label">Benchmark result</span>
              <strong>{currentBenchmark?.status ?? 'None selected'}</strong>
            </div>
            {currentBenchmark ? (
              <>
                <p><code>{currentBenchmark.benchmark_id}</code></p>
                <StatusBadge tone={currentBenchmark.status === 'completed' ? 'success' : currentBenchmark.status === 'failed' ? 'danger' : 'warning'}>
                  {currentBenchmark.status} · {currentBenchmark.completed_runs}/{currentBenchmark.total_runs}
                </StatusBadge>
                {currentBenchmark.summary?.algorithm_engine_summaries?.length ? (
                  <div className="python-benchmark-summary">
                    {currentBenchmark.summary.algorithm_engine_summaries.map((group) => (
                      <div key={`${group.scale_profile_id}-${group.algorithm}-${group.fault_scenario ?? 'baseline'}`}>
                        <strong>{group.algorithm_label}</strong>
                        <small>
                          {group.accepted_task_count ?? '—'} accepted · {group.rejected_task_count ?? '—'} rejected · {group.completed_task_count ?? '—'} completed · {group.failed_task_count ?? '—'} failed
                        </small>
                        <small>
                          Rejection {group.rejection_rate_percent?.toFixed(1) ?? '—'}% · completion {group.completion_rate_percent?.toFixed(1) ?? '—'}%
                        </small>
                        {Object.entries(group.rejection_reason_counts ?? {}).map(([reason, count]) => (
                          <small key={reason}>{reason}: {count}</small>
                        ))}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p role="status">
                    {currentBenchmark.status === 'running'
                      ? 'Benchmark results are being recorded.'
                      : 'No algorithm comparison summary is available.'}
                  </p>
                )}
              </>
            ) : (
              <EmptyState icon="science" title="No benchmark selected" description="Start a benchmark or select one from history." />
            )}
          </article>
        </section>
      )}

      {activeTab === 'history' && (
        <section className="python-history-grid">
          <article className="panel">
            <div className="python-panel-heading">
              <span className="section-label">Experiments</span>
              <strong>{experiments.length}</strong>
            </div>
            {experiments.length === 0 ? (
              <EmptyState icon="history" title="No experiment history" description="Completed Python experiments will appear here." />
            ) : (
              <div className="python-history-list">
                {experiments.map((experiment) => (
                  <button type="button" key={experiment.experiment_id} onClick={() => void loadExperiment(experiment.experiment_id)}>
                    <strong>{experiment.experiment_id}</strong>
                    <small>{experiment.status} · {experiment.results.runs.length} run(s)</small>
                    {experiment.results.algorithms.map((summary) => (
                      <small key={summary.algorithm}>
                        {summary.algorithm_label}: {summary.rejected_task_count} rejected · {summary.failed_task_count ?? 0} failed · rejection {summary.rejection_rate_percent?.toFixed(1) ?? '—'}%
                      </small>
                    ))}
                  </button>
                ))}
              </div>
            )}
          </article>
          <article className="panel">
            <div className="python-panel-heading">
              <span className="section-label">Benchmark suites</span>
              <strong>{benchmarks.length}</strong>
            </div>
            {benchmarks.length === 0 ? (
              <EmptyState icon="science" title="No benchmark history" description="Python benchmark suites will appear here." />
            ) : (
              <div className="python-history-list">
                {benchmarks.map((benchmark) => (
                  <button type="button" key={benchmark.benchmark_id} onClick={() => {
                    setCurrentBenchmark(benchmark)
                    setActiveTab('benchmarks')
                  }}>
                    <strong>{benchmark.benchmark_id}</strong>
                    <small>{benchmark.status} · {benchmark.completed_runs}/{benchmark.total_runs} runs</small>
                    {benchmark.summary?.algorithm_engine_summaries?.slice(0, 3).map((group) => (
                      <small key={`${group.scale_profile_id}-${group.algorithm}-${group.engine}`}>
                        {group.algorithm_label} ({group.engine}): {group.rejected_task_count ?? '—'} rejected · {group.rejection_rate_percent?.toFixed(1) ?? '—'}%
                      </small>
                    ))}
                  </button>
                ))}
              </div>
            )}
          </article>
        </section>
      )}
    </div>
  )
}
