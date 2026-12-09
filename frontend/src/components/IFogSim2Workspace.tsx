import { useEffect, useMemo, useState } from 'react'
import {
  deleteIFogSim2Topology,
  getIFogSim2Experiments,
  getIFogSim2Status,
  getIFogSim2Tasks,
  getIFogSim2Topologies,
  getIFogSim2Experiment,
  getVirtualFogCsvUrl,
  getVirtualFogObservations,
  generateVirtualFogTasks,
  previewSyntheticVirtualFogWorkload,
  runIFogSim2Experiment,
  saveIFogSim2Topology,
  type Algorithm,
  type IFogSim2Status,
  type IFogSim2Topology,
  type IFogSim2TopologyConfig,
  type VirtualFogExperiment,
  type VirtualFogRun,
  type VirtualFogTask,
} from '../api'
import { EmptyState, ErrorState, LoadingState, MetricCard, StatusBadge } from './SharedShell'
import IFogSim2TopologyEditor from './IFogSim2TopologyEditor'
import {
  createIFogSim2Template,
  validateIFogSim2Topology,
} from './IFogSim2TopologyModel'

type WorkspaceTab =
  | 'overview'
  | 'topology'
  | 'tasks'
  | 'configuration'
  | 'execution'
  | 'results'
  | 'history'

type WorkloadMode = 'openaq' | 'synthetic'
type ResultTab = 'summary' | 'placement' | 'tasks' | 'devices' | 'network' | 'energy' | 'events' | 'export'

const algorithms: Array<{ id: Algorithm; label: string }> = [
  { id: 'round_robin', label: 'Round Robin' },
  { id: 'weighted_round_robin', label: 'Weighted Round Robin' },
  { id: 'least_loaded', label: 'Least Loaded' },
  { id: 'adaptive_fog_cloud', label: 'WSM / Adaptive Fog-Cloud' },
  { id: 'fuzzy_logic', label: 'Fuzzy Logic' },
  { id: 'topsis', label: 'TOPSIS' },
  { id: 'ant_colony', label: 'Ant Colony Optimization' },
  { id: 'particle_swarm', label: 'Particle Swarm Optimization' },
]

const tabs: Array<{ id: WorkspaceTab; label: string; icon: string }> = [
  { id: 'overview', label: 'Overview', icon: 'dashboard' },
  { id: 'topology', label: 'Topology', icon: 'account_tree' },
  { id: 'tasks', label: 'Application / Tasks', icon: 'deployed_code' },
  { id: 'configuration', label: 'Simulation Configuration', icon: 'tune' },
  { id: 'execution', label: 'Execution', icon: 'play_circle' },
  { id: 'results', label: 'Results', icon: 'analytics' },
  { id: 'history', label: 'History', icon: 'history' },
]

const resultTabs: Array<{ id: ResultTab; label: string }> = [
  { id: 'summary', label: 'Summary' },
  { id: 'placement', label: 'Topology & Placement' },
  { id: 'tasks', label: 'Task Results' },
  { id: 'devices', label: 'Device Analysis' },
  { id: 'network', label: 'Network Metrics' },
  { id: 'energy', label: 'Energy' },
  { id: 'events', label: 'Events' },
  { id: 'export', label: 'Export' },
]

const defaultTemplate = createIFogSim2Template('three_tier')

function formatNumber(value: unknown, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : '—'
}

function getEvents(run: VirtualFogRun | null): Array<Record<string, unknown>> {
  const native = run?.native_result
  const events = native && Array.isArray(native.events) ? native.events : []
  return events.filter((item): item is Record<string, unknown> => (
    typeof item === 'object' && item !== null
  ))
}

function metricValue(run: VirtualFogRun, metric: string): unknown {
  return run.simulated_metrics?.[metric] ?? null
}

function availability(run: VirtualFogRun, metric: string) {
  return run.metric_availability?.[metric] ?? {
    available: false,
    status: 'UNAVAILABLE',
    reason: 'The adapter did not provide this metric.',
  }
}

function MetricValue({ run, metric }: { run: VirtualFogRun; metric: string }) {
  const state = availability(run, metric)
  const value = metricValue(run, metric)
  return (
    <div className="ifog-metric-value">
      <strong>{state.available ? formatNumber(value) : 'Unavailable'}</strong>
      <small>{state.unit ?? ''} · {state.status}</small>
      {state.reason && <small>{state.reason}</small>}
    </div>
  )
}

function ResultWorkspace({ experiment }: { experiment: VirtualFogExperiment }) {
  const [tab, setTab] = useState<ResultTab>('summary')
  const [runIndex, setRunIndex] = useState(0)
  const [eventIndex, setEventIndex] = useState(0)
  const [playing, setPlaying] = useState(false)
  const runs = experiment.results.runs
  const run = runs[runIndex] ?? null
  const events = useMemo(() => getEvents(run), [run])
  const topology = experiment.configuration.ifogsim2_topology_snapshot as IFogSim2TopologyConfig | undefined

  useEffect(() => {
    if (!playing || events.length < 2) return
    const timer = window.setInterval(() => {
      setEventIndex((current) => {
        if (current >= events.length - 1) {
          setPlaying(false)
          return current
        }
        return current + 1
      })
    }, 500)
    return () => window.clearInterval(timer)
  }, [playing, events.length])

  if (!run) return <EmptyState title="No iFogSim2 runs" description="This experiment contains no persisted run records." />

  const runEvents = events.slice(0, eventIndex + 1)
  const chosenEvent = events[eventIndex]
  const native = run.native_result ?? {}
  const nodeMetrics = Array.isArray(native.node_metrics)
    ? native.node_metrics.filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null)
    : []

  return (
    <section className="ifog-results panel">
      <div className="ifog-results-heading">
        <div>
          <span className="section-label">Experiment results · iFogSim2</span>
          <h2>{experiment.name}</h2>
          <p>{experiment.experiment_id} · {experiment.status} · {new Date(experiment.created_at).toLocaleString()}</p>
        </div>
        <label className="ifog-run-select">
          <span>Run detail</span>
          <select value={runIndex} onChange={(event) => {
            setRunIndex(Number(event.target.value))
            setEventIndex(0)
            setPlaying(false)
          }}>
            {runs.map((item, index) => (
              <option key={`${item.algorithm}-${item.repeat_index}-${index}`} value={index}>
                {item.algorithm_label} · repeat {item.repeat_index} · {item.simulation_status ?? 'unknown'}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="ifog-result-tabs" role="tablist" aria-label="iFogSim2 result sections">
        {resultTabs.map((item) => (
          <button type="button" role="tab" aria-selected={tab === item.id} key={item.id} onClick={() => setTab(item.id)}>
            {item.label}
          </button>
        ))}
      </div>

      {tab === 'summary' && (
        <>
          <div className="shared-metric-grid">
            <MetricCard label="Tasks" value={run.task_count} detail={`${run.completed_task_count ?? run.successful_task_count} completed · ${run.rejected_task_count} rejected`} />
            <MetricCard label="Java simulation" value={run.simulation_status ?? 'Not run'} detail={run.host_java_process_duration_ms == null ? 'Java process duration unavailable' : `Java process ${formatNumber(run.host_java_process_duration_ms)} ms`} tone={run.simulation_status === 'completed' ? 'success' : 'warning'} />
            <MetricCard label="Scheduling overhead" value={`${formatNumber(run.average_scheduling_overhead_ms)} ms`} detail="FogFlow Python scheduler host time" />
            <MetricCard label="Placement source" value="FogFlow scheduler" detail="Java simulates the supplied placement plan" tone="info" />
          </div>
          <div className="ifog-table-wrap">
            <table className="ifog-table">
              <thead><tr><th>Algorithm</th><th>Status</th><th>Accepted</th><th>Rejected</th><th>Completed</th><th>Simulated makespan</th><th>Simulated loop delay</th></tr></thead>
              <tbody>{runs.map((item, index) => (
                <tr key={`${item.algorithm}-${item.repeat_index}-${index}`}>
                  <td>{item.algorithm_label}</td><td>{item.simulation_status ?? 'not run'}</td>
                  <td>{item.accepted_task_count ?? '—'}</td><td>{item.rejected_task_count}</td><td>{item.completed_task_count ?? item.successful_task_count}</td>
                  <td>{availability(item, 'simulated_makespan_ms').available ? `${formatNumber(metricValue(item, 'simulated_makespan_ms'))} ms` : 'Unavailable'}</td>
                  <td>{availability(item, 'average_loop_delay_ms').available ? `${formatNumber(metricValue(item, 'average_loop_delay_ms'))} ms` : 'Unavailable'}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {experiment.errors?.map((error, index) => <p className="ifog-error" role="alert" key={`${error.code}-${index}`}>{error.algorithm ?? 'Run'}: {error.message}</p>)}
          <p className="ifog-provenance-note">Java timing and energy are simulator outputs. Scheduling overhead and Java process duration are separate host-side measurements. No unavailable metric is treated as zero.</p>
        </>
      )}

      {tab === 'placement' && (
        <>
          <div className="ifog-provenance-note">Placement source: {run.placement_source ?? 'FogFlow Python scheduler'}. The submitted plan is checked against iFogSim2’s actual placements.</div>
          <div className="ifog-table-wrap">
            <table className="ifog-table"><thead><tr><th>Task</th><th>Selected device</th><th>Actual device</th><th>Policy</th><th>Placement verified</th><th>Admission</th></tr></thead>
              <tbody>{run.placement_plan?.map((placement) => {
                const outcome = run.task_outcomes.find((item) => item.task_id === placement.task_id)
                return <tr key={placement.task_id}><td>{placement.task_id}</td><td>{placement.selected_device_id ?? 'Not placed'}</td><td>{outcome?.assigned_node_id ?? '—'}</td><td>{placement.scheduling_algorithm}</td><td>{outcome?.assigned_node_id === placement.selected_device_id ? 'Yes' : outcome?.status === 'NOT_SIMULATED' ? 'Not simulated' : 'No'}</td><td>{outcome?.admission_phase ?? outcome?.status ?? '—'}</td></tr>
              })}</tbody>
            </table>
          </div>
          {topology && <pre className="ifog-json">{JSON.stringify({ devices: topology.devices, network_topology: topology.network_topology }, null, 2)}</pre>}
        </>
      )}

      {tab === 'tasks' && (
        <div className="ifog-table-wrap">
          <table className="ifog-table"><thead><tr><th>Task</th><th>Operation</th><th>Status</th><th>Accepted</th><th>Selected device</th><th>Input</th><th>Reason</th></tr></thead>
            <tbody>{run.task_outcomes.map((item) => <tr key={item.task_id}><td>{item.task_id}</td><td>{item.operation}</td><td>{item.status}</td><td>{item.accepted === null || item.accepted === undefined ? '—' : item.accepted ? 'Yes' : 'No'}</td><td>{item.selected_node_id ?? '—'}</td><td>{item.input_observation ? `${item.input_observation.value} ${item.input_observation.unit} · ${item.input_observation.source}` : 'Synthetic input'}</td><td>{item.error ?? item.explanation ?? '—'}</td></tr>)}</tbody>
          </table>
        </div>
      )}

      {tab === 'devices' && (
        <>
          <div className="ifog-table-wrap"><table className="ifog-table"><thead><tr><th>Device</th><th>Placed tasks</th><th>CPU utilization</th><th>RAM utilization</th></tr></thead>
            <tbody>{Object.entries(run.node_task_counts).map(([id, count]) => <tr key={id}><td>{id}</td><td>{count}</td><td>{formatNumber(run.node_cpu_utilization_percent[id])}{run.node_cpu_utilization_percent[id] == null ? '' : '%'}</td><td>{formatNumber(run.node_ram_utilization_percent[id])}{run.node_ram_utilization_percent[id] == null ? '' : '%'}</td></tr>)}</tbody>
          </table></div>
          {nodeMetrics.length > 0 && <pre className="ifog-json">{JSON.stringify(nodeMetrics, null, 2)}</pre>}
          <p className="ifog-provenance-note">Device load is available only where the adapter reports it; scheduler distribution is not an iFogSim2 telemetry measurement.</p>
        </>
      )}

      {tab === 'network' && (
        <div className="ifog-metric-grid">
          <article className="ifog-metric-card"><span>Latency-weighted network usage</span><MetricValue run={run} metric="network_usage_byte_seconds" /><small>Unit: byte-seconds. This is not transferred bytes or throughput.</small></article>
        </div>
      )}

      {tab === 'energy' && (
        <div className="ifog-metric-grid">
          <article className="ifog-metric-card"><span>Simulated energy</span><MetricValue run={run} metric="simulated_energy_joules" /><small>Configured iFogSim2 power model; not measured physical energy.</small></article>
          <article className="ifog-metric-card"><span>Simulated execution cost</span><MetricValue run={run} metric="simulated_execution_cost" /><small>When present, the adapter’s final execution-cost interval may be incomplete.</small></article>
        </div>
      )}

      {tab === 'events' && (
        <div className="ifog-event-player">
          <div className="ifog-event-controls">
            <button type="button" className="button button-secondary" disabled={!events.length || playing} onClick={() => setPlaying(true)}>Play</button>
            <button type="button" className="button button-secondary" disabled={!events.length || !playing} onClick={() => setPlaying(false)}>Pause</button>
            <button type="button" className="button button-secondary" disabled={!events.length} onClick={() => { setPlaying(false); setEventIndex((current) => Math.min(events.length - 1, current + 1)) }}>Step</button>
            <button type="button" className="button button-secondary" disabled={!events.length} onClick={() => { setPlaying(false); setEventIndex(0) }}>Reset</button>
            <span>{events.length ? `${eventIndex + 1} / ${events.length}` : 'No persisted events'}</span>
          </div>
          <input aria-label="Recorded event timeline" type="range" min="0" max={Math.max(0, events.length - 1)} value={events.length ? eventIndex : 0} disabled={!events.length} onChange={(event) => { setPlaying(false); setEventIndex(Number(event.target.value)) }} />
          {chosenEvent ? <pre className="ifog-json">{JSON.stringify(chosenEvent, null, 2)}</pre> : <p>Playback is disabled because this run contains no persisted adapter events. This is event playback only; there is no packet-level animation.</p>}
          <div className="ifog-event-list">{runEvents.slice(-8).map((event, index) => <div key={`${String(event.type)}-${index}`}><strong>{String(event.type ?? event.event ?? 'Simulation event')}</strong><small>Simulation time: {formatNumber(event.time ?? event.simulation_time_seconds, 4)} s · Task: {String(event.task_id ?? '—')}</small></div>)}</div>
        </div>
      )}

      {tab === 'export' && (
        <div className="ifog-export-card">
          <strong>Raw experiment CSV</strong>
          <p>Exports persisted run-level task, placement, metric availability, units and provenance fields for this experiment.</p>
          <a className="button button-primary" href={getVirtualFogCsvUrl(experiment.experiment_id)} download>Download experiment CSV</a>
          <details><summary>Experiment metadata</summary><pre className="ifog-json">{JSON.stringify({ engine: experiment.engine, configuration: experiment.configuration, topology: experiment.topology, provenance: experiment.provenance_details }, null, 2)}</pre></details>
        </div>
      )}
    </section>
  )
}

export default function IFogSim2Workspace() {
  const [tab, setTab] = useState<WorkspaceTab>('overview')
  const [status, setStatus] = useState<IFogSim2Status | null>(null)
  const [topologies, setTopologies] = useState<IFogSim2Topology[]>([])
  const [tasks, setTasks] = useState<VirtualFogTask[]>([])
  const [observationsCount, setObservationsCount] = useState(0)
  const [history, setHistory] = useState<VirtualFogExperiment[]>([])
  const [experiment, setExperiment] = useState<VirtualFogExperiment | null>(null)
  const [topology, setTopology] = useState<IFogSim2TopologyConfig>(defaultTemplate.topology)
  const [layout, setLayout] = useState<IFogSim2Topology['layout']>(defaultTemplate.layout)
  const [activeTopologyId, setActiveTopologyId] = useState<string | null>(null)
  const [topologyDirty, setTopologyDirty] = useState(true)
  const [workloadMode, setWorkloadMode] = useState<WorkloadMode>('openaq')
  const [syntheticPreview, setSyntheticPreview] = useState<VirtualFogTask[]>([])
  const [selectedTaskIds, setSelectedTaskIds] = useState<string[]>([])
  const [taskCount, setTaskCount] = useState(10)
  const [syntheticProfile, setSyntheticProfile] = useState<'balanced' | 'traffic_monitoring' | 'healthcare_monitoring' | 'industrial_iot'>('balanced')
  const [operations, setOperations] = useState<Array<VirtualFogTask['operation']>>(['air_quality_classification'])
  const [selectedAlgorithms, setSelectedAlgorithms] = useState<Algorithm[]>(['least_loaded'])
  const [repetitions, setRepetitions] = useState(1)
  const [randomSeed, setRandomSeed] = useState('20261209')
  const [concurrentTasks, setConcurrentTasks] = useState(1)
  const [timeoutSeconds, setTimeoutSeconds] = useState(2000)
  const [requirementInputs, setRequirementInputs] = useState({
    cpu_cores: '',
    memory_mb: '',
    storage_mb: '',
    network_payload_mb: '',
  })
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [executionState, setExecutionState] = useState<'idle' | 'submitting' | 'complete' | 'failed'>('idle')
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const selectedTasks = workloadMode === 'openaq'
    ? tasks.filter((task) => selectedTaskIds.includes(task.task_id))
    : syntheticPreview.filter((task) => selectedTaskIds.includes(task.task_id))
  const topologyErrors = useMemo(() => validateIFogSim2Topology(topology), [topology])
  const currentTopology = topologies.find((item) => item.topology_id === activeTopologyId)
  const latestExperiments = history.slice(0, 5)

  const refreshHistory = async () => {
    const response = await getIFogSim2Experiments()
    setHistory(response.experiments)
    return response.experiments
  }

  useEffect(() => {
    let active = true
    Promise.allSettled([
      getIFogSim2Status(),
      getIFogSim2Topologies(),
      getIFogSim2Tasks(),
      getIFogSim2Experiments(),
      getVirtualFogObservations(500, 0),
    ]).then((results) => {
      if (!active) return
      const [statusResult, topologyResult, taskResult, historyResult, observationsResult] = results
      if (statusResult.status === 'fulfilled') setStatus(statusResult.value)
      else setError(statusResult.reason instanceof Error ? statusResult.reason.message : 'Could not verify the Java adapter.')
      if (topologyResult.status === 'fulfilled') setTopologies(topologyResult.value.topologies)
      if (taskResult.status === 'fulfilled') setTasks(taskResult.value.tasks)
      if (historyResult.status === 'fulfilled') setHistory(historyResult.value.experiments)
      if (observationsResult.status === 'fulfilled') setObservationsCount(observationsResult.value.total)
      setLoading(false)
    })
    return () => { active = false }
  }, [])

  const saveTopology = async (name: string, topologyId: string | null) => {
    const response = await saveIFogSim2Topology({
      topology_id: topologyId ?? undefined,
      name,
      devices: topology.devices,
      network_topology: topology.network_topology,
      layout,
    })
    setTopologies((current) => [
      response.topology,
      ...current.filter((item) => item.topology_id !== response.topology.topology_id),
    ])
    setActiveTopologyId(response.topology.topology_id)
    setTopologyDirty(false)
    return response.topology
  }

  const loadTopology = async (topologyId: string) => {
    const record = topologies.find((item) => item.topology_id === topologyId)
    if (!record) throw new Error('Saved topology is no longer available.')
    setTopology(record.topology)
    setLayout(record.layout)
    setActiveTopologyId(record.topology_id)
    setTopologyDirty(false)
    setNotice(`Loaded ${record.name}.`)
  }

  const removeTopology = async (topologyId: string) => {
    await deleteIFogSim2Topology(topologyId)
    setTopologies((current) => current.filter((item) => item.topology_id !== topologyId))
    if (activeTopologyId === topologyId) {
      setActiveTopologyId(null)
      setTopologyDirty(true)
    }
    setNotice('Topology removed. Existing experiment snapshots remain preserved.')
  }

  const generateOpenAqTasks = async () => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const observations = await getVirtualFogObservations(500, 0)
      setObservationsCount(observations.total)
      if (!observations.observations.length) {
        throw new Error('No persisted OpenAQ observations are available. Refresh OpenAQ observations from the Virtual Fog Lab before generating tasks.')
      }
      const generated = await generateVirtualFogTasks({
        count: Math.min(taskCount, 100),
        operations,
        observations_per_task: 1,
      })
      const refreshed = await getIFogSim2Tasks()
      setTasks(refreshed.tasks)
      const generatedIds = generated.tasks.map((task) => task.task_id)
      setSelectedTaskIds(generatedIds)
      setNotice(`${generated.created_count} OpenAQ-derived task(s) added. Observation inputs are persisted real sensor records.`)
    } catch (taskError) {
      setError(taskError instanceof Error ? taskError.message : 'Could not generate tasks from stored OpenAQ observations.')
    } finally {
      setBusy(false)
    }
  }

  const previewSyntheticTasks = async () => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const seed = Number(randomSeed)
      const preview = await previewSyntheticVirtualFogWorkload({
        count: Math.min(taskCount, 100),
        profile: syntheticProfile,
        random_seed: Number.isInteger(seed) && seed >= 0 ? seed : 20261209,
        requirements: Object.fromEntries(
          Object.entries(requirementInputs)
            .filter(([, value]) => value.trim() !== '')
            .map(([key, value]) => [key, Number(value)]),
        ),
      })
      setSyntheticPreview(preview.tasks)
      setSelectedTaskIds(preview.tasks.map((task) => task.task_id))
      setNotice(`Prepared ${preview.tasks.length} synthetic task descriptors (${preview.workload_fingerprint.slice(0, 12)}…). No sensor observations were created or persisted.`)
    } catch (previewError) {
      setError(previewError instanceof Error ? previewError.message : 'Could not prepare synthetic task descriptors.')
    } finally {
      setBusy(false)
    }
  }

  const runExperiment = async () => {
    if (!activeTopologyId || topologyDirty) {
      setError('Save the current valid topology before submitting an experiment.')
      setTab('topology')
      return
    }
    if (topologyErrors.length) {
      setError('Resolve topology validation messages before submitting.')
      setTab('topology')
      return
    }
    if (!status || status.status !== 'ready') {
      setError(status?.reason ?? 'The pinned Java adapter is not ready. No Python engine fallback is used.')
      return
    }
    if (!selectedAlgorithms.length) {
      setError('Select at least one existing FogFlow scheduling policy.')
      setTab('configuration')
      return
    }
    if (!selectedTaskIds.length) {
      setError('Select or prepare at least one task.')
      setTab('tasks')
      return
    }
    const seed = Number(randomSeed)
    if (!Number.isInteger(seed) || seed < 0 || seed > 4_294_967_295) {
      setError('Random seed must be a whole number between 0 and 4,294,967,295.')
      setTab('configuration')
      return
    }
    const requirements = Object.fromEntries(
      Object.entries(requirementInputs)
        .filter(([, value]) => value.trim() !== '')
        .map(([key, value]) => [key, Number(value)]),
    )
    if (Object.values(requirements).some((value) => !Number.isFinite(value) || value < 0)) {
      setError('Task requirement overrides must be finite non-negative numbers.')
      setTab('configuration')
      return
    }
    if (requirements.cpu_cores !== undefined && (requirements.cpu_cores <= 0 || requirements.cpu_cores > 1)) {
      setError('The adapter supports task CPU requirements above 0 and up to 1 core.')
      setTab('configuration')
      return
    }
    setBusy(true)
    setExecutionState('submitting')
    setError(null)
    setNotice(null)
    setTab('execution')
    try {
      const result = await runIFogSim2Experiment({
        topology_id: activeTopologyId,
        algorithms: selectedAlgorithms,
        repetitions,
        random_seed: seed,
        concurrent_tasks: concurrentTasks,
        simulation_timeout_seconds: timeoutSeconds,
        requirements,
        workload_mode: workloadMode,
        ...(workloadMode === 'openaq'
          ? { task_ids: selectedTaskIds }
          : { task_count: selectedTaskIds.length, synthetic_profile: syntheticProfile }),
      })
      setExperiment(result.experiment)
      const refreshed = await refreshHistory()
      setHistory(refreshed)
      setExecutionState(result.experiment.status === 'failed' ? 'failed' : 'complete')
      setNotice(`Experiment ${result.experiment.experiment_id} returned by iFogSim2.`)
      setTab('results')
    } catch (runError) {
      setExecutionState('failed')
      setError(runError instanceof Error ? runError.message : 'iFogSim2 experiment failed.')
      await refreshHistory().catch(() => undefined)
    } finally {
      setBusy(false)
    }
  }

  const loadExperiment = async (experimentId: string) => {
    setBusy(true)
    setError(null)
    try {
      const response = await getIFogSim2Experiment(experimentId)
      setExperiment(response.experiment)
      setExecutionState(response.experiment.status === 'failed' ? 'failed' : 'complete')
      setTab('results')
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : 'Could not load iFogSim2 experiment.')
    } finally {
      setBusy(false)
    }
  }

  const toggleAlgorithm = (algorithm: Algorithm) => {
    setSelectedAlgorithms((current) => current.includes(algorithm)
      ? current.filter((item) => item !== algorithm)
      : [...current, algorithm])
  }

  const toggleTask = (taskId: string) => {
    setSelectedTaskIds((current) => current.includes(taskId)
      ? current.filter((id) => id !== taskId)
      : [...current, taskId])
  }

  if (loading) return <div className="ifog-workspace"><LoadingState label="Loading iFogSim2 workspace state" /></div>

  return (
    <div className="ifog-workspace">
      <header className="ifog-workspace-heading">
        <div>
          <span className="section-label">Simulation engine · Java</span>
          <h1>iFogSim2 Simulator</h1>
          <p>Design an executable fog topology, configure supported task inputs, and inspect persisted simulation results.</p>
        </div>
        <StatusBadge tone={status?.status === 'ready' ? 'success' : 'warning'}>
          {status?.status === 'ready' ? 'Java adapter ready' : 'Java adapter unavailable'}
        </StatusBadge>
      </header>

      <nav className="ifog-workspace-tabs" aria-label="iFogSim2 workspace">
        {tabs.map((item) => (
          <button type="button" key={item.id} className={tab === item.id ? 'is-active' : ''} onClick={() => setTab(item.id)}>
            <span className="material-symbols-outlined" aria-hidden="true">{item.icon}</span>{item.label}
          </button>
        ))}
      </nav>

      {error && <ErrorState message={error} />}
      {notice && <p className="ifog-notice" role="status">{notice}</p>}

      {tab === 'overview' && (
        <div className="ifog-overview">
          <div className="shared-metric-grid">
            <MetricCard label="Engine" value="Official iFogSim2" detail={status?.revision ? `Pinned revision ${status.revision.slice(0, 10)}` : status?.reason ?? 'Build/revision unavailable'} tone={status?.status === 'ready' ? 'success' : 'warning'} />
            <MetricCard label="Saved topologies" value={topologies.length} detail="iFogSim2-only snapshots" />
            <MetricCard label="OpenAQ-derived tasks" value={tasks.length} detail={`${observationsCount} persisted observations available`} />
            <MetricCard label="Saved experiments" value={history.length} detail="Java engine records only" />
          </div>
          <div className="ifog-notice ifog-engine-note">
            <strong>Placement model</strong>
            <p>The existing FogFlow Python scheduler selects eligible devices using the chosen policy. The Java adapter simulates and verifies those supplied placements; iFogSim2 does not independently implement FogFlow’s eight algorithms.</p>
          </div>
          <div className="ifog-overview-grid">
            <section className="panel ifog-overview-card">
              <span className="section-label">Topology-first workflow</span>
              <h2>{currentTopology?.name ?? 'Start with a runnable topology'}</h2>
              <p>{topology.devices.length} devices · {topology.network_topology.length} links · {topologyErrors.length ? `${topologyErrors.length} validation issue(s)` : 'schema-valid configuration'}</p>
              <button type="button" className="button button-primary" onClick={() => setTab('topology')}>Open topology editor</button>
            </section>
            <section className="panel ifog-overview-card">
              <span className="section-label">Adapter capabilities</span>
              <ul>
                <li>1–100 Cloud/edge devices; one connected parent-child tree.</li>
                <li>1–100 tasks per run, with resource and payload inputs.</li>
                <li>One-shot sensors and completion actuator are created internally.</li>
                <li>No configurable application-module graph or packet-level stream.</li>
              </ul>
            </section>
          </div>
          <section className="panel ifog-recent">
            <div className="ifog-section-heading"><div><span className="section-label">Recent Java simulations</span><h2>Latest experiments</h2></div><button type="button" className="button button-secondary" onClick={() => setTab('history')}>View history</button></div>
            {latestExperiments.length ? latestExperiments.map((item) => (
              <button type="button" className="ifog-history-row" key={item.experiment_id} onClick={() => void loadExperiment(item.experiment_id)}>
                <span><strong>{item.experiment_id}</strong><small>{item.configuration.algorithms.length} policy run(s) · {item.configuration.task_ids.length} task(s)</small></span>
                <StatusBadge tone={item.status === 'completed' ? 'success' : item.status === 'failed' ? 'danger' : 'warning'}>{item.status}</StatusBadge>
              </button>
            )) : <EmptyState title="No iFogSim2 history yet" description="Submitted Java simulation records will appear here. Python experiments remain in the Python Simulator workspace." />}
          </section>
        </div>
      )}

      {tab === 'topology' && (
        <>
          <p className="ifog-capability-banner"><strong>Adapter boundary:</strong> Fog devices are represented by supported <code>edge</code> devices. Sensor/actuator nodes are not part of the JSON schema and are generated internally for task execution.</p>
          <IFogSim2TopologyEditor
            topology={topology}
            layout={layout}
            topologies={topologies}
            onTopologyChange={(next) => { setTopology(next); setTopologyDirty(true) }}
            onLayoutChange={(next) => { setLayout(next); setTopologyDirty(true) }}
            onSave={saveTopology}
            onLoad={loadTopology}
            onDelete={removeTopology}
          />
        </>
      )}

      {tab === 'tasks' && (
        <div className="ifog-task-workspace">
          <section className="panel ifog-config-panel">
            <div className="ifog-section-heading"><div><span className="section-label">Application / task configuration</span><h2>Supported workload schema</h2></div></div>
            <p>The adapter generates one application module per task. It does not accept a user-designed module/edge DAG. Task inputs come from real persisted OpenAQ observations or explicitly labeled synthetic descriptors.</p>
            <label className="ifog-field"><span>Input source</span><select value={workloadMode} onChange={(event) => {
              const next = event.target.value as WorkloadMode
              setWorkloadMode(next)
              setSelectedTaskIds(next === 'openaq' ? [] : syntheticPreview.map((task) => task.task_id))
            }}><option value="openaq">Persisted OpenAQ-derived tasks</option><option value="synthetic">Synthetic workload descriptors</option></select></label>
            <label className="ifog-field"><span>Task count (1–100)</span><input type="number" min="1" max="100" step="1" value={taskCount} onChange={(event) => setTaskCount(Number(event.target.value))} /></label>
            {workloadMode === 'openaq' ? (
              <>
                <fieldset className="ifog-operation-list"><legend>Task operation</legend>
                  {([
                    ['air_quality_classification', 'Air-quality classification'],
                    ['anomaly_analysis', 'Anomaly analysis'],
                    ['trend_analysis', 'Trend analysis'],
                    ['regional_aggregation', 'Regional aggregation'],
                    ['sensor_data_processing', 'Sensor data processing'],
                  ] as const).map(([value, label]) => <label key={value}><input type="checkbox" checked={operations.includes(value)} onChange={() => setOperations((current) => current.includes(value) ? current.filter((item) => item !== value) : [...current, value])} />{label}</label>)}
                </fieldset>
                <button type="button" className="button button-primary" disabled={busy || !operations.length || taskCount < 1 || taskCount > 100} onClick={() => void generateOpenAqTasks()}>Generate tasks from stored observations</button>
                <small>{observationsCount} persisted observations available. No sensor values are fabricated by this workspace.</small>
              </>
            ) : (
              <>
                <label className="ifog-field"><span>Synthetic profile</span><select value={syntheticProfile} onChange={(event) => setSyntheticProfile(event.target.value as typeof syntheticProfile)}><option value="balanced">Balanced</option><option value="traffic_monitoring">Traffic monitoring</option><option value="healthcare_monitoring">Healthcare monitoring</option><option value="industrial_iot">Industrial IoT</option></select></label>
                <button type="button" className="button button-primary" disabled={busy || taskCount < 1 || taskCount > 100} onClick={() => void previewSyntheticTasks()}>Prepare synthetic task descriptors</button>
                <small>Preview is deterministic for the selected seed, uncalibrated, and not stored as sensor observations.</small>
              </>
            )}
          </section>
          <section className="panel ifog-task-list">
            <div className="ifog-section-heading"><div><span className="section-label">Available task records</span><h2>{selectedTaskIds.length} selected</h2></div><button type="button" className="button button-secondary" disabled={workloadMode === 'synthetic'} onClick={() => setSelectedTaskIds(selectedTasks.length ? [] : tasks.map((task) => task.task_id))}>Toggle all</button></div>
            {!(workloadMode === 'openaq' ? tasks : syntheticPreview).length ? <EmptyState title="No task inputs prepared" description={workloadMode === 'openaq' ? 'Generate tasks from persisted OpenAQ observations to continue.' : 'Prepare a synthetic preview to continue.'} /> : (
              <div className="ifog-task-records">{(workloadMode === 'openaq' ? tasks : syntheticPreview).map((task) => (
                <label className="ifog-task-record" key={task.task_id}>
                  <input type="checkbox" checked={selectedTaskIds.includes(task.task_id)} disabled={workloadMode === 'synthetic'} onChange={() => toggleTask(task.task_id)} />
                  <span><strong>{task.operation}</strong><small>{task.task_id} · CPU {task.resource_estimate.cpu_cores} core · RAM {task.resource_estimate.memory_mb} MB · payload {task.resource_estimate.network_payload_mb} MB</small>
                    <small>{workloadMode === 'openaq' ? `${task.source_observation.value} ${task.source_observation.unit} · ${task.source_observation.source} · ${task.source_observation.timestamp_utc}` : 'Synthetic · uncalibrated · no sensor observation'}</small>
                  </span>
                </label>
              ))}</div>
            )}
          </section>
          <section className="panel ifog-capability-banner">
            <strong>Not supported by the current adapter</strong>
            <p>General application-module graphs, task deadlines, and per-task network-bandwidth constraints are not accepted. The task CPU limit is one core; CPU/RAM/storage/payload overrides apply uniformly to the selected run.</p>
          </section>
        </div>
      )}

      {tab === 'configuration' && (
        <div className="ifog-config-layout">
          <section className="panel ifog-config-panel">
            <span className="section-label">Placement policy</span><h2>Existing FogFlow scheduler</h2>
            <p>These are the eight existing Python policies. The selected policy computes the plan; Java simulates the resulting placement. No policy logic is reimplemented in iFogSim2.</p>
            <div className="ifog-algorithm-list">{algorithms.map((item) => <label key={item.id}><input type="checkbox" checked={selectedAlgorithms.includes(item.id)} onChange={() => toggleAlgorithm(item.id)} /><span>{item.label}</span></label>)}</div>
            <div className="ifog-config-fields">
              <label><span>Repetitions</span><input type="number" min="1" max="10" value={repetitions} onChange={(event) => setRepetitions(Number(event.target.value))} /><small>Separate Java simulation runs per selected policy.</small></label>
              <label><span>Random seed</span><input type="number" min="0" max="4294967295" value={randomSeed} onChange={(event) => setRandomSeed(event.target.value)} /><small>Recorded metadata; this one-shot adapter model is not stochastic.</small></label>
              <label><span>Scheduler concurrent task batch</span><input type="number" min="1" max="20" value={concurrentTasks} onChange={(event) => setConcurrentTasks(Number(event.target.value))} /><small>Affects FogFlow scheduler planning, not Java process parallelism.</small></label>
              <label><span>Java simulation timeout (seconds)</span><input type="number" min="1" max="1000000" value={timeoutSeconds} onChange={(event) => setTimeoutSeconds(Number(event.target.value))} /><small>Upper bound, not a target simulation duration.</small></label>
            </div>
          </section>
          <section className="panel ifog-config-panel">
            <span className="section-label">Task resource overrides</span><h2>Optional per-run requirements</h2>
            <p>Leave blank to use each task’s stored or generated resource estimate. Entered values replace that resource requirement uniformly for selected tasks.</p>
            <div className="ifog-config-fields">
              <label><span>CPU requirement (cores, max 1)</span><input type="number" min="0.000001" max="1" step="0.1" value={requirementInputs.cpu_cores} onChange={(event) => setRequirementInputs((current) => ({ ...current, cpu_cores: event.target.value }))} /></label>
              <label><span>RAM requirement (MB)</span><input type="number" min="0" step="1" value={requirementInputs.memory_mb} onChange={(event) => setRequirementInputs((current) => ({ ...current, memory_mb: event.target.value }))} /></label>
              <label><span>Storage requirement (MB)</span><input type="number" min="0" step="1" value={requirementInputs.storage_mb} onChange={(event) => setRequirementInputs((current) => ({ ...current, storage_mb: event.target.value }))} /></label>
              <label><span>Network payload (MB)</span><input type="number" min="0" step="0.1" value={requirementInputs.network_payload_mb} onChange={(event) => setRequirementInputs((current) => ({ ...current, network_payload_mb: event.target.value }))} /><small>Adapter converts payload to a tuple size; not a throughput request.</small></label>
            </div>
            <div className="ifog-provenance-note"><strong>Simulation parameters are per-device:</strong> MIPS/core, capacities, link latency/bandwidth, processing-cost rate, and busy/idle watts are configured in Topology and passed in the adapter request.</div>
          </section>
        </div>
      )}

      {tab === 'execution' && (
        <section className="panel ifog-execution">
          <span className="section-label">Execution · Java process</span><h2>Submit a validated experiment</h2>
          <div className="ifog-execution-summary">
            <div><small>Engine</small><strong>Official iFogSim2 adapter</strong></div>
            <div><small>Topology</small><strong>{currentTopology?.name ?? 'No saved topology'}</strong></div>
            <div><small>Tasks</small><strong>{selectedTaskIds.length} · {workloadMode === 'openaq' ? 'OpenAQ-derived' : 'synthetic descriptors'}</strong></div>
            <div><small>Policies</small><strong>{selectedAlgorithms.length}</strong></div>
            <div><small>Placement source</small><strong>FogFlow Python scheduler</strong></div>
            <div><small>Validation</small><strong>{topologyErrors.length ? `${topologyErrors.length} errors` : topologyDirty ? 'Unsaved topology changes' : 'Ready'}</strong></div>
          </div>
          {executionState === 'submitting' && <div className="ifog-execution-status" role="status"><span className="shared-state-spinner" /><span>Waiting for the backend’s actual Java process result. No synthetic progress is shown.</span></div>}
          {executionState === 'complete' && experiment && <div className="ifog-execution-status"><StatusBadge tone="success">Returned by Java adapter</StatusBadge><span>{experiment.experiment_id} · {experiment.status}</span></div>}
          {executionState === 'failed' && <div className="ifog-execution-status"><StatusBadge tone="danger">Execution failed</StatusBadge><span>{experiment?.errors?.[0]?.message ?? error ?? 'No successful Java result was returned.'}</span></div>}
          {status?.status !== 'ready' && <p className="ifog-error">{status?.reason ?? 'Java adapter unavailable. Selecting this engine will not fall back to Python.'}</p>}
          <div className="ifog-execution-actions">
            <button type="button" className="button button-primary" disabled={busy || status?.status !== 'ready' || topologyDirty || !activeTopologyId || topologyErrors.length > 0 || !selectedTaskIds.length || !selectedAlgorithms.length} onClick={() => void runExperiment()}>{busy ? 'Submitting…' : 'Run iFogSim2 simulation'}</button>
            <button type="button" className="button button-secondary" onClick={() => setTab('configuration')}>Review configuration</button>
          </div>
          <p className="ifog-provenance-note">Controlled Python-only fault injection is intentionally absent. Execution failures remain failures and never trigger another engine.</p>
        </section>
      )}

      {tab === 'results' && (
        experiment ? <ResultWorkspace key={experiment.experiment_id} experiment={experiment} /> : <EmptyState title="No iFogSim2 result selected" description="Run a simulation or open an iFogSim2 experiment from History." />
      )}

      {tab === 'history' && (
        <section className="panel ifog-history">
          <div className="ifog-section-heading"><div><span className="section-label">Java-only experiment persistence</span><h2>iFogSim2 history</h2></div><span>{history.length} records</span></div>
          {history.length === 0 ? <EmptyState title="No iFogSim2 experiments saved" description="Existing Python experiments are intentionally excluded from this history list." /> : history.map((item) => (
            <button type="button" className="ifog-history-row" key={item.experiment_id} disabled={busy} onClick={() => void loadExperiment(item.experiment_id)}>
              <span><strong>{item.experiment_id}</strong><small>{item.configuration.ifogsim2_topology_id ?? 'Legacy modeled topology'} · {item.configuration.algorithms.map((algorithm) => algorithms.find((entry) => entry.id === algorithm)?.label ?? algorithm).join(', ')}</small>
                <small>{item.configuration.task_ids.length} tasks · {item.configuration.repetitions} repetition(s) · {item.configuration.placement_source ?? 'FogFlow Python scheduler'}</small>
                <small>Adapter revision: {String(item.configuration.ifogsim2_revision ?? item.configuration.adapter_revision ?? 'not recorded in legacy experiment')}</small>
                {item.errors?.map((failure, index) => <small className="ifog-error" key={`${failure.code}-${index}`}>{failure.code}: {failure.message}</small>)}
              </span>
              <span className="ifog-history-meta"><StatusBadge tone={item.status === 'completed' ? 'success' : item.status === 'failed' ? 'danger' : 'warning'}>{item.status}</StatusBadge><time>{new Date(item.created_at).toLocaleString()}</time><span>{item.results.runs.length} run records</span></span>
            </button>
          ))}
        </section>
      )}
    </div>
  )
}
