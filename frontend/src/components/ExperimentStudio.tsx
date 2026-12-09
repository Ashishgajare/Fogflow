import { useEffect, useMemo, useState } from 'react'
import {
  getIFogSim2Experiment,
  getIFogSim2Experiments,
  getVirtualFogAlgorithms,
  getVirtualFogBenchmarkResults,
  getVirtualFogBenchmarks,
  getVirtualFogCsvUrl,
  getVirtualFogExperiment,
  getVirtualFogExperiments,
  getVirtualFogBenchmarkRunsCsvUrl,
  getVirtualFogBenchmarkSummaryCsvUrl,
  type Algorithm,
  type VirtualFogBenchmark,
  type VirtualFogExperiment,
  type VirtualFogRun,
} from '../api'
import {
  EmptyState,
  ErrorState,
  LoadingState,
  MetricCard,
  StatusBadge,
} from './SharedShell'
import './ExperimentStudio.css'

export type ExperimentStudioView =
  | 'overview'
  | 'experiments'
  | 'results'
  | 'comparisons'
  | 'benchmarks'
  | 'history'
  | 'reproducibility'

type Engine = 'python' | 'ifogsim2'
type ExperimentStatus = 'completed' | 'partial' | 'failed' | 'running' | string

const viewTabs: Array<{ id: ExperimentStudioView; label: string; icon: string }> = [
  { id: 'overview', label: 'Overview', icon: 'dashboard' },
  { id: 'experiments', label: 'Experiments', icon: 'science' },
  { id: 'results', label: 'Results', icon: 'analytics' },
  { id: 'comparisons', label: 'Algorithm Comparisons', icon: 'compare_arrows' },
  { id: 'benchmarks', label: 'Benchmarks', icon: 'monitoring' },
  { id: 'history', label: 'History', icon: 'history' },
  { id: 'reproducibility', label: 'Reproducibility & Reports', icon: 'fact_check' },
]

const algorithmLabels: Record<string, string> = {
  round_robin: 'Round Robin',
  weighted_round_robin: 'Weighted Round Robin',
  least_loaded: 'Least Loaded',
  adaptive_fog_cloud: 'WSM / Adaptive Fog-Cloud',
  fuzzy_logic: 'Fuzzy Logic',
  topsis: 'TOPSIS',
  ant_colony: 'Ant Colony Optimization',
  particle_swarm: 'Particle Swarm Optimization',
  adaptive: 'Adaptive',
}

const statusTone = (status: ExperimentStatus): 'success' | 'warning' | 'danger' | 'neutral' => {
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'partial' || status === 'running') return 'warning'
  return 'neutral'
}

const formatNumber = (value: unknown, digits = 2): string => (
  typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : 'Unavailable'
)

const formatDate = (value: string | null | undefined): string => {
  if (!value) return 'Not recorded'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

const engineName = (engine: Engine): string => engine === 'python' ? 'Python Simulator' : 'iFogSim2 (Java)'

function experimentAlgorithms(experiment: VirtualFogExperiment): string[] {
  return experiment.configuration.algorithms ?? []
}

function algorithmsLabel(experiment: VirtualFogExperiment, catalog: Array<{ id: Algorithm; label: string }>): string {
  const labels = experimentAlgorithms(experiment).map((algorithm) =>
    catalog.find((item) => item.id === algorithm)?.label ?? algorithmLabels[algorithm] ?? algorithm,
  )
  return labels.length ? labels.join(', ') : 'Not recorded'
}

function taskCount(experiment: VirtualFogExperiment): number | null {
  const count = experiment.configuration.task_ids?.length
  return typeof count === 'number' ? count : null
}

async function loadAllPages<T>(loadPage: (offset: number) => Promise<T[]>): Promise<T[]> {
  const records: T[] = []
  for (let offset = 0; ; offset += 500) {
    const page = await loadPage(offset)
    records.push(...page)
    if (page.length < 500) return records
  }
}

function jsonObject(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function downloadJson(filename: string, value: unknown): void {
  const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

function ExperimentRows({
  experiments,
  algorithms,
  onOpen,
}: {
  experiments: VirtualFogExperiment[]
  algorithms: Array<{ id: Algorithm; label: string }>
  onOpen: (experiment: VirtualFogExperiment) => void
}) {
  if (experiments.length === 0) {
    return <EmptyState icon="science" title="No matching experiments" description="No recorded experiment matches these filters." />
  }
  return (
    <div className="es-table-wrap">
      <table className="es-table">
        <thead>
          <tr><th>Experiment</th><th>Engine</th><th>Algorithm</th><th>Tasks</th><th>Status</th><th>Created</th><th>Results</th></tr>
        </thead>
        <tbody>
          {experiments.map((experiment) => (
            <tr key={`${experiment.engine}-${experiment.experiment_id}`}>
              <td>
                <button className="es-link-button" type="button" onClick={() => onOpen(experiment)}>
                  <strong>{experiment.name || experiment.experiment_id}</strong>
                  <small>{experiment.experiment_id}</small>
                </button>
              </td>
              <td><span className={`es-engine es-engine--${experiment.engine}`}>{engineName(experiment.engine)}</span></td>
              <td>{algorithmsLabel(experiment, algorithms)}</td>
              <td>{taskCount(experiment) ?? 'Unavailable'}</td>
              <td><StatusBadge tone={statusTone(experiment.status)}>{experiment.status}</StatusBadge></td>
              <td>{formatDate(experiment.created_at)}</td>
              <td>{experiment.results?.runs?.length ? 'Available' : 'Open details'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ExperimentFilters({
  search,
  setSearch,
  engine,
  setEngine,
  algorithm,
  setAlgorithm,
  status,
  setStatus,
  algorithms,
}: {
  search: string
  setSearch: (value: string) => void
  engine: 'all' | Engine
  setEngine: (value: 'all' | Engine) => void
  algorithm: string
  setAlgorithm: (value: string) => void
  status: string
  setStatus: (value: string) => void
  algorithms: Array<{ id: Algorithm; label: string }>
}) {
  return (
    <div className="es-filters">
      <label>
        <span>Search</span>
        <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Name or experiment ID" />
      </label>
      <label>
        <span>Engine</span>
        <select value={engine} onChange={(event) => setEngine(event.target.value as 'all' | Engine)}>
          <option value="all">All engines</option>
          <option value="python">Python Simulator</option>
          <option value="ifogsim2">iFogSim2</option>
        </select>
      </label>
      <label>
        <span>Algorithm</span>
        <select value={algorithm} onChange={(event) => setAlgorithm(event.target.value)}>
          <option value="all">All algorithms</option>
          {algorithms.map((item) => <option value={item.id} key={item.id}>{item.label}</option>)}
        </select>
      </label>
      <label>
        <span>Status</span>
        <select value={status} onChange={(event) => setStatus(event.target.value)}>
          <option value="all">All statuses</option>
          <option value="completed">Completed</option>
          <option value="partial">Partial</option>
          <option value="failed">Failed</option>
          <option value="running">Running</option>
        </select>
      </label>
    </div>
  )
}

function ExperimentDetail({ experiment }: { experiment: VirtualFogExperiment }) {
  const configuration = experiment.configuration
  const runs = experiment.results?.runs ?? []
  const outcomes = runs.flatMap((run) => run.task_outcomes ?? [])
  const events = runs.flatMap((run) => {
    const native = jsonObject(run.native_result)
    return Array.isArray(native.events)
      ? native.events
          .filter((event): event is Record<string, unknown> => typeof event === 'object' && event !== null)
          .map((event, index) => ({ algorithm: run.algorithm_label, event, index }))
      : []
  })

  return (
    <div className="es-detail">
      <section className="es-detail-heading panel">
        <div>
          <span className={`es-engine es-engine--${experiment.engine}`}>{engineName(experiment.engine)}</span>
          <h2>{experiment.name || experiment.experiment_id}</h2>
          <code>{experiment.experiment_id}</code>
        </div>
        <div className="es-detail-actions">
          <StatusBadge tone={statusTone(experiment.status)}>{experiment.status}</StatusBadge>
          <a className="button button-secondary" href={getVirtualFogCsvUrl(experiment.experiment_id)} download>Experiment CSV</a>
        </div>
      </section>

      <div className="shared-metric-grid">
        <MetricCard label="Task outcomes" value={outcomes.length || taskCount(experiment) || 0} detail={`${outcomes.filter((item) => item.status === 'COMPLETED').length} completed · ${outcomes.filter((item) => item.status === 'REJECTED').length} rejected`} />
        <MetricCard label="Algorithm runs" value={runs.length} detail={algorithmsLabel(experiment, [])} />
        <MetricCard label="Recorded events" value={events.length} detail={events.length ? 'Persisted event records' : 'No event records returned'} />
        <MetricCard label="Created" value={formatDate(experiment.created_at)} detail={formatDate(experiment.started_at)} />
      </div>

      <section className="panel es-section">
        <div className="es-section-heading"><div><span className="section-label">Engine-specific measurements</span><h3>Run metrics</h3></div><p>Units and provenance are taken from the saved run. Missing values are not interpreted as zero.</p></div>
        {runs.length === 0 ? (
          <EmptyState icon="analytics" title="No detailed result payload" description="This history entry has no run-level detail in the response. Open the engine workspace to inspect the saved experiment." />
        ) : runs.map((run, index) => <RunMetrics key={`${run.algorithm}-${run.repeat_index}-${index}`} run={run} engine={experiment.engine} />)}
      </section>

      <section className="panel es-section">
        <div className="es-section-heading"><div><span className="section-label">Actual placement data</span><h3>Task placement and outcomes</h3></div><span>{outcomes.length} task records</span></div>
        {outcomes.length === 0 ? <p className="es-muted">Task placement details are unavailable in this record.</p> : (
          <div className="es-table-wrap">
            <table className="es-table"><thead><tr><th>Algorithm</th><th>Task</th><th>Status</th><th>Selected node</th><th>Actual node</th><th>Timing</th><th>Reason</th></tr></thead>
              <tbody>{runs.flatMap((run, runIndex) => run.task_outcomes.map((outcome) => (
                <tr key={`${runIndex}-${outcome.task_id}`}>
                  <td>{run.algorithm_label}</td><td>{outcome.task_id}</td><td>{outcome.status}</td>
                  <td>{outcome.selected_node_id ?? run.placement_plan?.find((placement) => placement.task_id === outcome.task_id)?.selected_device_id ?? 'Not recorded'}</td>
                  <td>{outcome.assigned_node_id ?? 'Not assigned'}</td>
                  <td>{outcome.processing_duration_ms == null ? 'Unavailable' : `${formatNumber(outcome.processing_duration_ms)} ms`}</td>
                  <td>{outcome.error ?? outcome.explanation ?? 'Not recorded'}</td>
                </tr>
              )))}</tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel es-section">
        <div className="es-section-heading"><div><span className="section-label">Persisted execution events</span><h3>Events</h3></div><span>{events.length} event records</span></div>
        {events.length === 0 ? <p className="es-muted">No event records were returned for this experiment.</p> : (
          <div className="es-table-wrap">
            <table className="es-table"><thead><tr><th>Algorithm</th><th>Event</th><th>Simulation time</th><th>Task</th><th>Recorded payload</th></tr></thead>
              <tbody>{events.map(({ algorithm, event, index }, eventIndex) => (
                <tr key={`${algorithm}-${index}-${eventIndex}`}>
                  <td>{algorithm}</td>
                  <td>{String(event.type ?? event.event ?? 'Simulation event')}</td>
                  <td>{event.time == null && event.simulation_time_seconds == null ? 'Not recorded' : `${formatNumber(event.time ?? event.simulation_time_seconds)} s`}</td>
                  <td>{String(event.task_id ?? 'Not recorded')}</td>
                  <td><details><summary>Inspect</summary><pre>{JSON.stringify(event, null, 2)}</pre></details></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </section>

      <details className="panel es-json">
        <summary>Saved configuration and provenance</summary>
        <pre>{JSON.stringify({
          engine: experiment.engine,
          experiment_type: experiment.experiment_type,
          configuration,
          topology: experiment.topology,
          provenance: experiment.provenance_details,
          source_observations: experiment.source_observations,
        }, null, 2)}</pre>
      </details>
    </div>
  )
}

function RunMetrics({ run, engine }: { run: VirtualFogRun; engine: Engine }) {
  const metrics = run.simulated_metrics ?? {}
  const availability = run.metric_availability ?? {}
  const metricNames = new Set([...Object.keys(metrics), ...Object.keys(availability)])
  const expectedMetrics = engine === 'ifogsim2'
    ? ['simulated_makespan_ms', 'average_loop_delay_ms', 'network_usage_byte_seconds', 'simulated_energy_joules', 'simulated_execution_cost']
    : ['simulated_energy_joules', 'network_usage_byte_seconds', 'simulated_execution_cost']
  const keys = [...new Set([...expectedMetrics, ...metricNames])]
  const directMetrics: Array<[string, number | null | undefined, string]> = [
    ['Average processing duration', run.average_processing_duration_ms, 'ms'],
    ['Average scheduling overhead', run.average_scheduling_overhead_ms, 'ms'],
    ['Measured host wall duration', run.measured_wall_duration_ms, 'ms'],
    ...(engine === 'python' ? [
      ['Average simulated completion time', run.average_simulated_completion_time_ms, 'ms'] as [string, number | null | undefined, string],
      ['Simulated duration', run.simulated_duration_ms, 'ms'] as [string, number | null | undefined, string],
      ['Throughput', run.throughput_tasks_per_second, 'tasks/s'] as [string, number | null | undefined, string],
    ] : [
      ['Java process wall time', run.host_java_process_duration_ms, 'ms'] as [string, number | null | undefined, string],
    ]),
    ['Average CPU utilization', run.average_cpu_utilization_percent, '%'],
    ['Average RAM utilization', run.average_ram_utilization_percent, '%'],
  ]

  return (
    <article className="es-run">
      <div className="es-run-heading">
        <div><strong>{run.algorithm_label || algorithmLabels[run.algorithm] || run.algorithm}</strong><small>Repeat {run.repeat_index} · {run.simulation_status ?? 'Recorded run'}</small></div>
        <span>{run.completed_task_count ?? run.successful_task_count} completed / {run.task_count} tasks</span>
      </div>
      <div className="es-metric-table-wrap">
        <table className="es-metric-table"><thead><tr><th>Metric</th><th>Value</th><th>Unit</th><th>Availability / provenance</th></tr></thead>
          <tbody>
            {directMetrics.map(([label, value, unit]) => (
              <tr key={label}><td>{label}</td><td>{value == null ? 'Unavailable' : formatNumber(value)}</td><td>{value == null ? 'Not recorded' : unit}</td><td>{value == null ? 'Not reported for this run' : run.timing_provenance ?? run.resource_provenance ?? 'Run record'}</td></tr>
            ))}
            {keys.map((key) => {
              const state = availability[key]
              const value = metrics[key]
              const available = state?.available !== false && value != null
              const label = key.replaceAll('_', ' ')
              const provenance = state?.reason ?? state?.status ?? (available ? 'Recorded simulated metric; availability metadata not saved' : 'Not reported by this engine')
              return <tr key={key}><td>{label}</td><td>{available ? formatNumber(value) : 'Unavailable'}</td><td>{state?.unit ?? 'Not recorded'}</td><td>{provenance}</td></tr>
            })}
          </tbody>
        </table>
      </div>
    </article>
  )
}

function BenchmarkSummary({ benchmark }: { benchmark: VirtualFogBenchmark }) {
  const groups = benchmark.summary?.algorithm_engine_summaries ?? []
  const engines = [...new Set(groups.map((group) => group.engine))]
  if (groups.length === 0) {
    return <EmptyState icon="monitoring" title="No benchmark summary groups" description="This benchmark does not include comparable recorded metric groups." />
  }
  return (
    <div className="es-benchmark-groups">
      {engines.map((engine) => {
        const engineGroups = groups.filter((group) => group.engine === engine)
        const dimensions = [...new Set(engineGroups.map((group) => `${group.scale_profile_id}|${group.fault_scenario ?? 'baseline'}`))]
        return (
          <section key={engine} className="panel es-section">
            <div className="es-section-heading"><div><span className={`es-engine es-engine--${engine}`}>{engineName(engine)}</span><h3>Matched benchmark groups</h3></div></div>
            {dimensions.map((dimension) => {
              const [profileId, scenario] = dimension.split('|')
              const profileGroups = engineGroups.filter((group) => group.scale_profile_id === profileId && (group.fault_scenario ?? 'baseline') === scenario)
              const metricKeys = [...new Set(profileGroups.flatMap((group) => Object.keys(group.statistics ?? {})))]
              return (
                <div className="es-profile-group" key={dimension}>
                  <div className="es-profile-heading"><strong>{profileGroups[0]?.scale_profile ?? profileId}</strong><span>{scenario.replaceAll('_', ' ')} · same benchmark workload/configuration</span></div>
                  {metricKeys.length === 0 ? <p className="es-muted">No metric statistics were recorded for this group.</p> : (
                    <div className="es-table-wrap">
                      <table className="es-table"><thead><tr><th>Algorithm</th><th>Valid runs</th>{metricKeys.map((key) => <th key={key}>{key.replaceAll('_', ' ')}</th>)}</tr></thead>
                        <tbody>{profileGroups.map((group) => (
                          <tr key={`${group.algorithm}-${group.algorithm_label}`}>
                            <td>{group.algorithm_label || algorithmLabels[group.algorithm] || group.algorithm}</td>
                            <td>{group.valid_run_count}</td>
                            {metricKeys.map((key) => {
                              const stat = group.statistics[key]
                              const state = group.metric_availability[key]
                              return <td key={key} title={state?.reason ?? undefined}>
                                {stat?.mean == null ? 'Unavailable' : `${formatNumber(stat.mean)} ${stat.unit}`}
                                <small>{stat ? `n=${stat.sample_count}` : state?.reason ?? 'No sample'}</small>
                              </td>
                            })}
                          </tr>
                        ))}</tbody>
                      </table>
                    </div>
                  )}
                </div>
              )
            })}
          </section>
        )
      })}
      {benchmark.summary.limitations.length > 0 && <div className="es-notice">{benchmark.summary.limitations.join(' ')}</div>}
      <p className="es-muted">Comparisons are kept within the same engine, scale profile, and fault scenario. Python host timing and iFogSim2 simulated timing are not ranked against each other.</p>
    </div>
  )
}

export default function ExperimentStudio({
  view,
  onViewChange,
}: {
  view: ExperimentStudioView
  onViewChange: (view: ExperimentStudioView, label: string) => void
}) {
  const [experiments, setExperiments] = useState<VirtualFogExperiment[]>([])
  const [benchmarks, setBenchmarks] = useState<VirtualFogBenchmark[]>([])
  const [algorithms, setAlgorithms] = useState<Array<{ id: Algorithm; label: string }>>([])
  const [selectedExperiment, setSelectedExperiment] = useState<VirtualFogExperiment | null>(null)
  const [selectedBenchmark, setSelectedBenchmark] = useState<VirtualFogBenchmark | null>(null)
  const [loading, setLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [engineFilter, setEngineFilter] = useState<'all' | Engine>('all')
  const [algorithmFilter, setAlgorithmFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState('all')
  const [comparisonExperimentId, setComparisonExperimentId] = useState('')

  useEffect(() => {
    let active = true
    const load = async () => {
      setLoading(true)
      setError(null)
      try {
        const [pythonRecords, javaRecords, benchmarkRecords, algorithmRecords] = await Promise.all([
          loadAllPages((offset) => getVirtualFogExperiments(undefined, 500, offset).then((response) => response.experiments)),
          loadAllPages((offset) => getIFogSim2Experiments(undefined, 500, offset).then((response) => response.experiments)),
          loadAllPages((offset) => getVirtualFogBenchmarks(undefined, 500, offset).then((response) => response.benchmarks)),
          getVirtualFogAlgorithms(),
        ])
        if (!active) return
        const pythonOnly = pythonRecords.filter((experiment) => experiment.engine === 'python')
        const byId = new Map<string, VirtualFogExperiment>()
        for (const experiment of [...pythonOnly, ...javaRecords]) {
          byId.set(`${experiment.engine}:${experiment.experiment_id}`, experiment)
        }
        const ordered = [...byId.values()].sort((left, right) => right.created_at.localeCompare(left.created_at))
        setExperiments(ordered)
        setBenchmarks(benchmarkRecords)
        setAlgorithms(algorithmRecords.algorithms)
        setComparisonExperimentId(ordered[0]?.experiment_id ?? '')
      } catch (loadError: unknown) {
        if (active) setError(loadError instanceof Error ? loadError.message : 'Could not load Experiment Studio records.')
      } finally {
        if (active) setLoading(false)
      }
    }
    void load()
    return () => { active = false }
  }, [])

  const filteredExperiments = useMemo(() => experiments.filter((experiment) => {
    const query = search.trim().toLowerCase()
    const matchesSearch = !query
      || experiment.name.toLowerCase().includes(query)
      || experiment.experiment_id.toLowerCase().includes(query)
    const matchesEngine = engineFilter === 'all' || experiment.engine === engineFilter
    const matchesAlgorithm = algorithmFilter === 'all' || experimentAlgorithms(experiment).includes(algorithmFilter as Algorithm)
    const matchesStatus = statusFilter === 'all' || experiment.status === statusFilter
    return matchesSearch && matchesEngine && matchesAlgorithm && matchesStatus
  }), [experiments, search, engineFilter, algorithmFilter, statusFilter])

  const changeView = (nextView: ExperimentStudioView) => {
    const tab = viewTabs.find((item) => item.id === nextView)
    if (tab) onViewChange(nextView, tab.label)
  }

  const loadExperiment = async (item: VirtualFogExperiment, navigateToResults: boolean) => {
    setDetailLoading(true)
    setError(null)
    try {
      const response = item.engine === 'ifogsim2'
        ? await getIFogSim2Experiment(item.experiment_id)
        : await getVirtualFogExperiment(item.experiment_id)
      if (response.experiment.engine !== item.engine) {
        throw new Error(`The requested ${engineName(item.engine)} record returned a different engine identity.`)
      }
      setSelectedExperiment(response.experiment)
      if (navigateToResults) changeView('results')
    } catch (loadError: unknown) {
      setError(loadError instanceof Error ? loadError.message : 'Could not load the experiment detail.')
    } finally {
      setDetailLoading(false)
    }
  }

  const loadBenchmark = async (benchmarkId: string) => {
    setDetailLoading(true)
    setError(null)
    try {
      const response = await getVirtualFogBenchmarkResults(benchmarkId)
      setSelectedBenchmark(response.benchmark)
    } catch (loadError: unknown) {
      setError(loadError instanceof Error ? loadError.message : 'Could not load benchmark results.')
    } finally {
      setDetailLoading(false)
    }
  }

  const reportReadiness = useMemo(() => {
    if (!selectedExperiment) return null
    const config = selectedExperiment.configuration
    const hasConfiguration = Object.keys(config).length > 0
    const hasTopology = selectedExperiment.engine === 'ifogsim2'
      ? Array.isArray(config.ifogsim2_topology_snapshot?.devices) && config.ifogsim2_topology_snapshot.devices.length > 0
      : Array.isArray(config.virtual_nodes) && config.virtual_nodes.length > 0
    const hasWorkloadFingerprint = Boolean(config.workload_fingerprint)
    const hasSourceInputs = selectedExperiment.source_observations.length > 0
      || (config.synthetic_profile != null && typeof config.random_seed === 'number')
    const hasEngineRevision = selectedExperiment.engine === 'ifogsim2'
      ? Boolean(config.ifogsim2_revision || config.adapter_revision)
      : false
    const fullyReproducible = hasConfiguration && hasTopology && hasWorkloadFingerprint && hasSourceInputs && hasEngineRevision
    return {
      fullyReproducible,
      fields: [
        ['Configuration saved', hasConfiguration],
        ['Topology/device snapshot saved', hasTopology],
        ['Workload fingerprint saved', hasWorkloadFingerprint],
        ['Source inputs or seeded synthetic workload saved', hasSourceInputs],
        ['Engine/adapter revision saved', hasEngineRevision],
        ['Placement results present', selectedExperiment.results.runs.some((run) => (run.placement_plan?.length ?? 0) > 0 || run.task_outcomes.some((outcome) => outcome.assigned_node_id !== null))],
      ] as Array<[string, boolean]>,
    }
  }, [selectedExperiment])

  const latestExperiments = experiments.slice(0, 5)
  const latestBenchmarks = benchmarks.slice(0, 5)
  const completedCount = experiments.filter((item) => item.status === 'completed').length
  const failedCount = experiments.filter((item) => item.status === 'failed').length
  const recentStatus = selectedExperiment?.status ?? 'not selected'

  return (
    <div className="experiment-studio">
      <section className="workspace-heading es-workspace-heading">
        <div>
          <span className="section-label">Unified analysis · Python and iFogSim2 remain separate engines</span>
          <h1>Experiment Studio</h1>
          <p>Inspect saved experiments, engine-specific results, matched benchmarks, and the inputs available for reproduction.</p>
        </div>
        <div className="es-heading-meta"><span>{experiments.length} recorded experiment(s)</span><span>{benchmarks.length} virtual benchmark(s)</span></div>
      </section>

      <nav className="es-tabs" aria-label="Experiment Studio views">
        {viewTabs.map((tab) => (
          <button key={tab.id} type="button" className={view === tab.id ? 'is-active' : ''} aria-current={view === tab.id ? 'page' : undefined} onClick={() => changeView(tab.id)}>
            <span className="material-symbols-outlined" aria-hidden="true">{tab.icon}</span>{tab.label}
          </button>
        ))}
      </nav>

      {error && <ErrorState message={error} />}
      {loading ? <LoadingState label="Loading persisted experiment and benchmark records" /> : (
        <>
          {view === 'overview' && (
            <div className="es-view">
              <div className="shared-metric-grid">
                <MetricCard label="Recorded experiments" value={experiments.length} detail="Python and iFogSim2 records, engine-filtered" />
                <MetricCard label="Completed" value={completedCount} detail="Saved experiment status" tone="success" />
                <MetricCard label="Failed" value={failedCount} detail="Saved experiment status" tone={failedCount ? 'danger' : 'neutral'} />
                <MetricCard label="Pending / running" value="Not tracked" detail="Experiment history records terminal states" />
              </div>
              <div className="es-overview-grid">
                <section className="panel es-section">
                  <div className="es-section-heading"><div><span className="section-label">Latest activity</span><h2>Recent experiments</h2></div><button type="button" className="button button-secondary" onClick={() => changeView('experiments')}>All experiments</button></div>
                  {latestExperiments.length ? <ExperimentRows experiments={latestExperiments} algorithms={algorithms} onOpen={(item) => void loadExperiment(item, true)} /> : <EmptyState icon="science" title="No experiments recorded" description="Python Simulator and iFogSim2 records will appear here after an engine run." />}
                </section>
                <section className="panel es-section">
                  <div className="es-section-heading"><div><span className="section-label">Scheduling policies</span><h2>Available algorithms</h2></div></div>
                  {algorithms.length ? <ul className="es-algorithm-list">{algorithms.map((item) => <li key={item.id}><span>{item.label}</span><code>{item.id}</code></li>)}</ul> : <p className="es-muted">Algorithm catalog unavailable.</p>}
                  <div className="es-engine-list"><strong>Integrated simulation engines</strong><span>Python Simulator</span><span>iFogSim2 Java adapter (placement supplied by FogFlow scheduler; readiness is shown in its workspace)</span></div>
                </section>
              </div>
              <section className="panel es-section">
                <div className="es-section-heading"><div><span className="section-label">Saved benchmark activity</span><h2>Recent virtual benchmarks</h2></div><button type="button" className="button button-secondary" onClick={() => changeView('benchmarks')}>View benchmarks</button></div>
                {latestBenchmarks.length ? <div className="es-benchmark-list">{latestBenchmarks.map((benchmark) => <button type="button" key={benchmark.benchmark_id} onClick={() => { void loadBenchmark(benchmark.benchmark_id); changeView('benchmarks') }}><span><strong>{benchmark.benchmark_id}</strong><small>{benchmark.configuration.engines.join(' + ')} · {benchmark.configuration.algorithms.length} algorithms · {benchmark.configuration.repetitions} repeat(s)</small></span><StatusBadge tone={statusTone(benchmark.status)}>{benchmark.status}</StatusBadge></button>)}</div> : <EmptyState icon="monitoring" title="No virtual benchmarks" description="Existing Python/iFogSim2 benchmark runs will appear here. Dashboard live/Demo benchmarks are intentionally separate." />}
              </section>
            </div>
          )}

          {(view === 'experiments' || view === 'history') && (
            <div className="es-view">
              <section className="panel es-section">
                <div className="es-section-heading">
                  <div><span className="section-label">{view === 'history' ? 'Persisted run history' : 'Engine-aware experiment registry'}</span><h2>{view === 'history' ? 'Experiment history' : 'Experiments'}</h2></div>
                  <span>{filteredExperiments.length} of {experiments.length} records</span>
                </div>
                <ExperimentFilters search={search} setSearch={setSearch} engine={engineFilter} setEngine={setEngineFilter} algorithm={algorithmFilter} setAlgorithm={setAlgorithmFilter} status={statusFilter} setStatus={setStatusFilter} algorithms={algorithms} />
                <ExperimentRows
                  experiments={view === 'history' ? [...filteredExperiments].sort((a, b) => b.created_at.localeCompare(a.created_at)) : filteredExperiments}
                  algorithms={algorithms}
                  onOpen={(item) => void loadExperiment(item, true)}
                />
              </section>
            </div>
          )}

          {view === 'results' && (
            <div className="es-view">
              {detailLoading && <LoadingState label="Loading engine-specific result payload" />}
              {selectedExperiment ? <ExperimentDetail experiment={selectedExperiment} /> : (
                <section className="panel es-section">
                  <div className="es-section-heading"><div><span className="section-label">Recorded results</span><h2>Select an experiment</h2></div></div>
                  <ExperimentRows experiments={filteredExperiments} algorithms={algorithms} onOpen={(item) => void loadExperiment(item, false)} />
                </section>
              )}
            </div>
          )}

          {view === 'comparisons' && (
            <div className="es-view">
              <section className="panel es-section">
                <div className="es-section-heading"><div><span className="section-label">Existing benchmark data</span><h2>Algorithm comparisons</h2></div></div>
                <p className="es-muted">Benchmark summaries compare recorded repetitions within the same engine, workload scale and fault scenario. Metric names, units, sample counts and availability come from the benchmark service; no cross-engine ranking is inferred.</p>
                <div className="es-select-row">
                  <label><span>Benchmark</span><select value={selectedBenchmark?.benchmark_id ?? ''} onChange={(event) => { if (event.target.value) void loadBenchmark(event.target.value) }}><option value="">Select a saved benchmark</option>{benchmarks.map((item) => <option key={item.benchmark_id} value={item.benchmark_id}>{item.benchmark_id} · {item.status}</option>)}</select></label>
                  <label><span>Recorded experiment</span><select value={comparisonExperimentId} onChange={(event) => setComparisonExperimentId(event.target.value)}><option value="">Select an experiment</option>{experiments.map((item) => <option key={`${item.engine}:${item.experiment_id}`} value={`${item.engine}:${item.experiment_id}`}>{engineName(item.engine)} · {item.experiment_id}</option>)}</select></label>
                  <button type="button" className="button button-secondary" disabled={!comparisonExperimentId || detailLoading} onClick={() => {
                    const item = experiments.find((record) => `${record.engine}:${record.experiment_id}` === comparisonExperimentId)
                    if (item) void loadExperiment(item, false)
                  }}>Load experiment runs</button>
                </div>
                {detailLoading && <LoadingState label="Loading comparison data" />}
                {selectedBenchmark && <BenchmarkSummary benchmark={selectedBenchmark} />}
                {selectedExperiment && selectedExperiment.results.runs.length > 0 && (
                  <section className="es-experiment-comparison">
                    <div className="es-profile-heading"><strong>Algorithms recorded in {selectedExperiment.experiment_id}</strong><span>{engineName(selectedExperiment.engine)} · one saved experiment configuration</span></div>
                    <RunComparisonTable runs={selectedExperiment.results.runs} engine={selectedExperiment.engine} />
                  </section>
                )}
                {!selectedBenchmark && !selectedExperiment && <EmptyState icon="compare_arrows" title="No comparable data selected" description="Choose a saved benchmark or an experiment with multiple algorithm runs. Incompatible engines and metric definitions remain separate." />}
              </section>
            </div>
          )}

          {view === 'benchmarks' && (
            <div className="es-view">
              <section className="panel es-section">
                <div className="es-section-heading"><div><span className="section-label">Existing virtual benchmark service</span><h2>Benchmarks</h2></div><span>{benchmarks.length} record(s)</span></div>
                <p className="es-muted">Benchmark execution and calculations remain in the existing virtual-fog service. This view does not include dashboard Demo or physical benchmark records.</p>
                {benchmarks.length ? <div className="es-benchmark-list">{benchmarks.map((benchmark) => <button type="button" key={benchmark.benchmark_id} className={selectedBenchmark?.benchmark_id === benchmark.benchmark_id ? 'is-selected' : ''} onClick={() => void loadBenchmark(benchmark.benchmark_id)}><span><strong>{benchmark.benchmark_id}</strong><small>{benchmark.configuration.engines.join(' + ')} · {benchmark.configuration.task_count} tasks · {benchmark.configuration.device_count} devices · seed {benchmark.configuration.random_seed}</small></span><span><StatusBadge tone={statusTone(benchmark.status)}>{benchmark.status}</StatusBadge><small>{benchmark.completed_runs}/{benchmark.total_runs} runs</small></span></button>)}</div> : <EmptyState icon="monitoring" title="No benchmark history" description="No saved Python/iFogSim2 benchmark records were returned." />}
              </section>
              {detailLoading && <LoadingState label="Loading saved benchmark results" />}
              {selectedBenchmark && (
                <section className="panel es-section">
                  <div className="es-section-heading"><div><span className="section-label">Benchmark detail</span><h2>{selectedBenchmark.benchmark_id}</h2></div><StatusBadge tone={statusTone(selectedBenchmark.status)}>{selectedBenchmark.status}</StatusBadge></div>
                  <div className="shared-metric-grid">
                    <MetricCard label="Recorded runs" value={selectedBenchmark.summary.run_counts.recorded} detail={`${selectedBenchmark.summary.run_counts.successful} successful · ${selectedBenchmark.summary.run_counts.failed} failed`} />
                    <MetricCard label="Configured runs" value={selectedBenchmark.summary.run_counts.configured} detail={`${selectedBenchmark.configuration.repetitions} repetition(s)`} />
                    <MetricCard label="Workload" value={selectedBenchmark.configuration.workload_mode ?? 'Not recorded'} detail={selectedBenchmark.configuration.synthetic_profile ?? selectedBenchmark.configuration.workload_profile} />
                    <MetricCard label="Seed" value={selectedBenchmark.configuration.random_seed} detail="Recorded benchmark seed" />
                  </div>
                  <details className="es-json"><summary>Benchmark configuration and engine versions</summary><pre>{JSON.stringify({ configuration: selectedBenchmark.configuration, engine_versions: selectedBenchmark.configuration.engine_versions, limitations: selectedBenchmark.summary.limitations }, null, 2)}</pre></details>
                  <div className="es-export-links">
                    <a className="button button-secondary" href={getVirtualFogBenchmarkSummaryCsvUrl(selectedBenchmark.benchmark_id)} download>Summary CSV</a>
                    <a className="button button-secondary" href={getVirtualFogBenchmarkRunsCsvUrl(selectedBenchmark.benchmark_id)} download>Run details CSV</a>
                    <button className="button button-secondary" type="button" onClick={() => downloadJson(`${selectedBenchmark.benchmark_id}-report.json`, selectedBenchmark)}>Download JSON report</button>
                  </div>
                  <BenchmarkSummary benchmark={selectedBenchmark} />
                </section>
              )}
            </div>
          )}

          {view === 'reproducibility' && (
            <div className="es-view">
              <section className="panel es-section">
                <div className="es-section-heading"><div><span className="section-label">Configuration completeness</span><h2>Reproducibility & Reports</h2></div></div>
                <div className="es-select-row">
                  <label><span>Experiment</span><select value={selectedExperiment ? `${selectedExperiment.engine}:${selectedExperiment.experiment_id}` : ''} onChange={(event) => {
                    const item = experiments.find((record) => `${record.engine}:${record.experiment_id}` === event.target.value)
                    if (item) void loadExperiment(item, false)
                  }}><option value="">Select a recorded experiment</option>{experiments.map((item) => <option key={`${item.engine}:${item.experiment_id}`} value={`${item.engine}:${item.experiment_id}`}>{engineName(item.engine)} · {item.experiment_id}</option>)}</select></label>
                  {selectedExperiment && <a className="button button-secondary" href={getVirtualFogCsvUrl(selectedExperiment.experiment_id)} download>Download experiment CSV</a>}
                  {selectedExperiment && <button className="button button-primary" type="button" onClick={() => downloadJson(`${selectedExperiment.experiment_id}-reproducibility.json`, { generated_at: new Date().toISOString(), reproducibility: reportReadiness, experiment: selectedExperiment })}>Download reproducibility JSON</button>}
                </div>
                {detailLoading && <LoadingState label="Loading saved configuration and results" />}
                {selectedExperiment && reportReadiness ? (
                  <div className="es-repro-report">
                    <div className="es-repro-status">
                      <StatusBadge tone={reportReadiness.fullyReproducible ? 'success' : 'warning'}>{reportReadiness.fullyReproducible ? 'Fully reproducible inputs recorded' : 'Partially available configuration'}</StatusBadge>
                      <span>{engineName(selectedExperiment.engine)} · {selectedExperiment.experiment_id} · {recentStatus}</span>
                    </div>
                    <ul className="es-checklist">{reportReadiness.fields.map(([label, complete]) => <li key={label}><span className={complete ? 'is-present' : 'is-missing'}>{complete ? 'Recorded' : 'Missing'}</span>{label}</li>)}</ul>
                    {!reportReadiness.fullyReproducible && <p className="es-notice">Required historical inputs are missing. This report preserves the available configuration but does not claim the experiment can be exactly rerun.</p>}
                    <details className="es-json" open><summary>Stored experiment snapshot</summary><pre>{JSON.stringify(selectedExperiment, null, 2)}</pre></details>
                  </div>
                ) : <EmptyState icon="fact_check" title="Select an experiment" description="The report will assess saved configuration, topology, workload input, engine revision and placement records." />}
              </section>
            </div>
          )}
        </>
      )}
    </div>
  )
}

function RunComparisonTable({ runs, engine }: { runs: VirtualFogRun[]; engine: Engine }) {
  const algorithms = [...new Set(runs.map((run) => run.algorithm))]
  if (algorithms.length < 2) {
    return <p className="es-muted">This experiment contains fewer than two algorithms; it cannot provide an algorithm comparison.</p>
  }
  return (
    <div className="es-table-wrap">
      <table className="es-table"><thead><tr><th>Algorithm</th><th>Task count</th><th>Completed</th><th>Rejected</th>{engine === 'ifogsim2' ? <><th>Simulated makespan</th><th>Average simulated loop delay</th></> : <><th>Average processing duration</th><th>Average simulated completion</th></>}</tr></thead>
        <tbody>{runs.map((run, index) => {
          const simulatedMetric = (key: string) => {
            const value = run.simulated_metrics?.[key]
            const metric = run.metric_availability?.[key]
            return metric?.available === true && value != null ? `${formatNumber(value)} ${metric.unit ?? ''}` : 'Unavailable'
          }
          return <tr key={`${run.algorithm}-${run.repeat_index}-${index}`}><td>{run.algorithm_label || algorithmLabels[run.algorithm] || run.algorithm}</td><td>{run.task_count}</td><td>{run.completed_task_count ?? run.successful_task_count}</td><td>{run.rejected_task_count}</td>{engine === 'ifogsim2' ? <><td>{simulatedMetric('simulated_makespan_ms')}</td><td>{simulatedMetric('average_loop_delay_ms')}</td></> : <><td>{run.average_processing_duration_ms == null ? 'Unavailable' : `${formatNumber(run.average_processing_duration_ms)} ms`}</td><td>{run.average_simulated_completion_time_ms == null ? 'Unavailable' : `${formatNumber(run.average_simulated_completion_time_ms)} ms`}</td></>}</tr>
        })}</tbody>
      </table>
      <p className="es-muted">Timing columns retain their recorded labels and do not imply that different engine-specific timing definitions are interchangeable.</p>
    </div>
  )
}
