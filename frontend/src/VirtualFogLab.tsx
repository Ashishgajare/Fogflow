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
  getVirtualFogNodes,
  getVirtualFogObservations,
  getVirtualFogTasks,
  getVirtualFogCsvUrl,
  runVirtualFogExperiment,
  type Algorithm,
  type RealMeasurement,
  type VirtualFogAlgorithmSummary,
  type VirtualFogExperiment,
  type VirtualFogNode,
  type VirtualFogOperation,
  type VirtualFogTask,
} from './api'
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
}: {
  label: string
  name: string
  defaultValue?: number
  value?: string
  onChange?: (event: ChangeEvent<HTMLInputElement>) => void
  min?: number
  max?: number
  step?: number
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

export default function VirtualFogLab() {
  const [nodes, setNodes] = useState<VirtualFogNode[]>([])
  const [observations, setObservations] = useState<RealMeasurement[]>([])
  const [observationTotal, setObservationTotal] = useState(0)
  const [tasks, setTasks] = useState<VirtualFogTask[]>([])
  const [algorithms, setAlgorithms] = useState<Array<{ id: Algorithm; label: string }>>([])
  const [experiments, setExperiments] = useState<VirtualFogExperiment[]>([])
  const [current, setCurrent] = useState<VirtualFogExperiment | null>(null)
  const [selectedObservations, setSelectedObservations] = useState<number[]>([])
  const [selectedNodes, setSelectedNodes] = useState<string[]>([])
  const [selectedTasks, setSelectedTasks] = useState<string[]>([])
  const [selectedOperations, setSelectedOperations] = useState<VirtualFogOperation[]>([
    'air_quality_classification',
  ])
  const [selectedAlgorithms, setSelectedAlgorithms] = useState<Algorithm[]>([])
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
    const [nodesResponse, observationsResponse, tasksResponse, algorithmsResponse, experimentsResponse] =
      await Promise.all([
        getVirtualFogNodes(),
        loadLatestObservations(),
        getVirtualFogTasks(),
        getVirtualFogAlgorithms(),
        getVirtualFogExperiments(),
      ])
    setNodes(nodesResponse.nodes)
    setObservations(observationsResponse.observations)
    setObservationTotal(observationsResponse.total)
    setTasks(tasksResponse.tasks)
    setAlgorithms(algorithmsResponse.algorithms)
    setExperiments(experimentsResponse.experiments)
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
    ])
      .then(([nodesResponse, observationsResponse, tasksResponse, algorithmsResponse, experimentsResponse]) => {
        if (!active) return
        setNodes(nodesResponse.nodes)
        setObservations(observationsResponse.observations)
        setObservationTotal(observationsResponse.total)
        setTasks(tasksResponse.tasks)
        setAlgorithms(algorithmsResponse.algorithms)
        setExperiments(experimentsResponse.experiments)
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
      const taskLimit = 100
      if (selectedTasks.length > taskLimit) {
        throw new Error(`Select at most ${taskLimit} tasks per experiment. Currently selected: ${selectedTasks.length}.`)
      }
      const processingRepetitions = Number(data.get('processing_repetitions'))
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
        algorithms: selectedAlgorithms,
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
      setNotice(`Saved virtual experiment ${response.experiment.name} (seed ${response.experiment.configuration.random_seed}).`)
    })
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
          <span className="section-label">Isolated simulation workspace</span>
          <h1>Virtual Fog Lab</h1>
          <p>Benchmark existing schedulers against real OpenAQ observations on simulated infrastructure. Results are not physical execution measurements.</p>
        </div>
        <span className="vfl-simulated-badge">SIMULATED · REAL SENSOR INPUT</span>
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
          <NumberField label="Repetitions (1–10)" name="repetitions" defaultValue={1} min={1} />
          <NumberField label="Actual processing repetitions per task (1–1000)" name="processing_repetitions" defaultValue={1} min={1} />
          <NumberField label="Concurrent tasks (1–20)" name="concurrent_tasks" defaultValue={1} min={1} max={20} />
          <p className="vfl-help">Each batch reserves CPU, RAM, storage, and requested network capacity before dispatch. Reservations release when measured handler execution completes. Dynamic random node failures are disabled; use a device’s configured availability status.</p>
          <label className="vfl-field"><span>Experiment random seed</span><input name="random_seed" type="number" min="0" max="4294967295" value={randomSeed} onChange={(event) => setRandomSeed(Number(event.target.value))} required /></label>
          <NumberField label="CPU requirement override (cores, optional)" name="required_cpu_cores" min={0.001} step={0.001} value={workloadValues.required_cpu_cores} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, required_cpu_cores: event.target.value }))} />
          <NumberField label="RAM requirement override (MB, optional)" name="required_memory_mb" min={0} value={workloadValues.required_memory_mb} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, required_memory_mb: event.target.value }))} />
          <NumberField label="Storage requirement override (MB, optional)" name="required_storage_mb" min={0} value={workloadValues.required_storage_mb} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, required_storage_mb: event.target.value }))} />
          <NumberField label="Network payload override (MB, optional)" name="network_payload_mb" min={0} step={0.001} value={workloadValues.network_payload_mb} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, network_payload_mb: event.target.value }))} />
          <NumberField label="Required network bandwidth (Mbps, optional)" name="network_bandwidth_mbps" min={0} step={0.1} value={workloadValues.network_bandwidth_mbps} onChange={(event) => setWorkloadValues((previous) => ({ ...previous, network_bandwidth_mbps: event.target.value }))} />
          <NumberField label="Deadline (seconds, optional)" name="deadline_seconds" min={0.001} step={0.1} />
          <button className="button button-primary" type="submit" disabled={busy || selectedNodes.length === 0 || selectedTasks.length === 0 || selectedTasks.length > 100 || selectedAlgorithms.length === 0}>{busy ? 'Running…' : `Run ${selectedAlgorithms.length || 0} algorithm(s)`}</button>
          {(selectedNodes.length === 0 || selectedTasks.length === 0 || selectedTasks.length > 100 || selectedAlgorithms.length === 0) && <p className="vfl-help vfl-run-requirements">{selectedTasks.length > 100 ? 'Select at most 100 tasks per experiment.' : 'Select at least one virtual device, generated task, and scheduling algorithm to enable Run.'}</p>}
        </form>
        <p className="vfl-help">Only selected devices and tasks are used. Estimated CPU/RAM/storage/network requirements are eligibility inputs; host processing durations are measured with a monotonic clock. Virtual-node utilization is simulated.</p>
      </section>

      <section className="vfl-results">
        <div className="vfl-section-heading"><div><span className="section-label">05 · Virtual Experiment Reports</span><h2>{current?.name ?? 'Experiment results'}</h2></div>{current && <a className="button button-secondary" href={getVirtualFogCsvUrl(current.experiment_id)} download={`${current.experiment_id}.csv`}>Export Results (CSV)</a>}</div>
        {!current ? <div className="panel vfl-empty">Run or select a saved experiment to view its simulated results.</div> : (
          <>
            <div className="vfl-results-note">VIRTUAL FOG LAB · {current.experiment_type} · {current.configuration.repetitions} matched repetition(s) · {current.configuration.concurrent_tasks ?? 1} concurrent task(s) · seed {current.configuration.random_seed ?? 'legacy'} · {current.configuration.virtual_nodes.length} virtual node(s) · {current.configuration.task_ids.length} generated task(s) · {current.provenance}</div>
            <div className="vfl-summary-grid">
              {summaries.map((summary) => <article className="panel vfl-summary-card" key={summary.algorithm}>
                <strong>{summary.algorithm_label}</strong>
                <span>Generated {summary.generated_task_count ?? summary.task_count} · Accepted {summary.accepted_task_count ?? summary.successful_task_count + summary.rejected_task_count} · Completed {summary.completed_task_count ?? summary.successful_task_count}</span>
                <span>Rejected {summary.rejected_task_count} · Failed {summary.failed_task_count ?? 0}</span>
                <small>{(summary.average_processing_duration_ms ?? null)?.toFixed(3) ?? '—'} ms measured processing · {summary.average_scheduling_overhead_ms?.toFixed(3) ?? '—'} ms scheduling overhead</small>
                <small>{summary.throughput_tasks_per_second.toFixed(3)} completed tasks/s · virtual CPU {summary.average_cpu_utilization_percent?.toFixed(1) ?? '—'}% · virtual RAM {summary.average_ram_utilization_percent?.toFixed(1) ?? '—'}%</small>
                <small>Host-observed CPU {summary.average_host_cpu_percent?.toFixed(1) ?? '—'}% · host-observed RAM {summary.average_host_memory_percent?.toFixed(1) ?? '—'}%</small>
              </article>)}
            </div>
            <details className="vfl-collapsible vfl-result-details">
              <summary>Performance and node charts (8)</summary>
            <div className="vfl-chart-grid">
              <MetricChart title="Algorithm vs measured processing duration" values={chartValues('average_processing_duration_ms')} suffix=" ms" />
              <MetricChart title="Algorithm vs measured scheduling overhead" values={chartValues('average_scheduling_overhead_ms')} suffix=" ms" />
              <MetricChart title="Algorithm vs measured throughput" values={chartValues('throughput_tasks_per_second')} suffix=" tasks/s" />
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
            <div className="panel vfl-table-wrap"><table className="vfl-table"><thead><tr><th>Algorithm</th><th>Generated</th><th>Accepted</th><th>Completed</th><th>Rejected</th><th>Failed</th><th>Processing</th><th>Overhead</th><th>Throughput</th></tr></thead><tbody>{summaries.map((summary) => <tr key={summary.algorithm}><td>{summary.algorithm_label}</td><td>{summary.generated_task_count ?? summary.task_count}</td><td>{summary.accepted_task_count ?? summary.successful_task_count + summary.rejected_task_count}</td><td>{summary.completed_task_count ?? summary.successful_task_count}</td><td>{summary.rejected_task_count}</td><td>{summary.failed_task_count ?? 0}</td><td>{(summary.average_processing_duration_ms ?? null)?.toFixed(3) ?? '—'} ms</td><td>{summary.average_scheduling_overhead_ms?.toFixed(3) ?? '—'} ms</td><td>{summary.throughput_tasks_per_second.toFixed(3)} tasks/s</td></tr>)}</tbody></table></div>
            <details className="vfl-collapsible vfl-result-details">
              <summary>Task-level virtual execution history ({current.results.runs.reduce((count, run) => count + run.task_outcomes.length, 0)} records)</summary>
              <div className="panel vfl-table-wrap">
              <table className="vfl-table"><thead><tr><th>Algorithm / run</th><th>Task / operation</th><th>Status</th><th>Assigned virtual node</th><th>Estimated requirements / reservation</th><th>Measured processing</th><th>Scheduling overhead</th><th>Host CPU / RAM observations</th><th>Eligibility / rejection explanation</th><th>Result / failure</th></tr></thead><tbody>
                {current.results.runs.flatMap((run) => run.task_outcomes.map((outcome) => (
                  <tr key={`${run.algorithm}-${run.repeat_index}-${outcome.task_id}`}>
                    <td>{run.algorithm_label} · repeat {run.repeat_index}</td>
                    <td>{outcome.task_id}<small>{operationLabels[outcome.operation]}</small></td>
                    <td>{outcome.status}</td>
                    <td>{nodes.find((node) => node.node_id === outcome.assigned_node_id)?.name ?? outcome.assigned_node_id ?? '—'}</td>
                    <td>
                      {outcome.resource_requirements
                        ? `${outcome.resource_requirements.cpu_cores} CPU · ${outcome.resource_requirements.memory_mb} MB RAM · ${outcome.resource_requirements.storage_mb} MB storage · ${outcome.resource_requirements.network_payload_mb} MB payload · ${outcome.resource_requirements.network_bandwidth_mbps} Mbps required`
                        : '—'}
                      {outcome.resource_reservation && <details><summary>Reservation / release</summary><pre>{JSON.stringify({ reservation: outcome.resource_reservation, release: outcome.resource_release }, null, 2)}</pre></details>}
                      {outcome.eligibility_decisions && <details><summary>Candidate capacity</summary><pre>{JSON.stringify(outcome.eligibility_decisions, null, 2)}</pre></details>}
                    </td>
                    <td>{outcome.processing_duration_ms == null ? '—' : `${outcome.processing_duration_ms.toFixed(3)} ms`}<small>{outcome.processing_started_at ?? ''}</small></td>
                    <td>{outcome.scheduling_overhead_ms.toFixed(3)} ms</td>
                    <td>{outcome.host_resource_observations ? JSON.stringify(outcome.host_resource_observations) : '—'}</td>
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
          </>
        )}
      </section>

      <section className="panel vfl-section">
        <div className="vfl-section-heading"><div><span className="section-label">06 · Saved Experiments</span><h2>Experiment history</h2></div><span>{experiments.length} saved</span></div>
        {experiments.length === 0 ? <p className="vfl-empty">Completed Virtual Fog Lab experiments will appear here.</p> : <details className="vfl-collapsible"><summary>Saved experiment history ({experiments.length})</summary><div className="vfl-history-list">{experiments.map((experiment) => <button key={experiment.experiment_id} className={`vfl-history-item${current?.experiment_id === experiment.experiment_id ? ' vfl-history-item--active' : ''}`} type="button" onClick={() => { void getVirtualFogExperiment(experiment.experiment_id).then((response) => setCurrent(response.experiment)).catch((loadError: unknown) => setError(loadError instanceof Error ? loadError.message : 'Unable to load saved experiment.')) }}><span><strong>{experiment.name}</strong><small>{experiment.configuration.algorithms.length} algorithms · {experiment.configuration.task_ids.length} tasks · {experiment.configuration.repetitions} repetition(s)</small></span><time>{new Date(experiment.created_at).toLocaleString()}</time></button>)}</div></details>}
      </section>
      <section className="panel vfl-best-results" aria-labelledby="vfl-best-results-title">
        <div className="vfl-section-heading">
          <div><span className="section-label">07 · Algorithm Winners</span><h2 id="vfl-best-results-title">Best algorithm by category</h2></div>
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
