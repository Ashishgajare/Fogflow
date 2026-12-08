import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import type {
  AdaptiveObjective,
  ModeStatusResponse,
  RealComputeNode,
  RealMeasurement,
  RealMonitoringStation,
  RealSchedulingDecision,
  RealTaskExecution,
  RealTask,
  RealSchedulingAlgorithm,
  RealWorker,
} from './api'
import {
  cancelRealExecution,
  generateRealTask,
  getRealExecutions,
  getRealSchedulingDecisions,
  getModeStatus,
  registerRealNode,
  getRealNodes,
  refreshRealNodeMetrics,
  refreshLocalRealMonitoring,
  refreshRealMeasurements,
  removeRealNode,
  scheduleRealTask,
} from './api'
import {
  Map as MapCN,
  MapControls,
  MapMarker,
  MarkerContent,
  MarkerTooltip,
} from './components/ui/map'
import './RealWorldDashboard.css'

interface RealWorldDashboardProps {
  status: ModeStatusResponse | null
  measurements: RealMeasurement[]
  computeNodes: RealComputeNode[]
  loading: boolean
  error: string | null
  onMeasurementsChange: (measurements: RealMeasurement[]) => void
  onComputeNodesChange: (nodes: RealComputeNode[]) => void
  onStatusChange: (status: ModeStatusResponse) => void
  onError: (message: string | null) => void
}

interface MonitoringStation {
  station_id: string
  station_name: string
  region: string | null
  latitude: number
  longitude: number
  measurement_count: number
}

const OPERATIONS = [
  ['air_quality_classification', 'Air-quality classification'],
  ['anomaly_analysis', 'Anomaly analysis'],
  ['trend_analysis', 'Trend analysis'],
] as const
const SCHEDULING_ALGORITHMS: Array<[RealSchedulingAlgorithm, string]> = [
  ['round_robin', 'Round Robin'],
  ['weighted_round_robin', 'Weighted Round Robin'],
  ['least_loaded', 'Least Loaded'],
  ['adaptive_fog_cloud', 'Weighted Sum Model'],
  ['fuzzy_logic', 'Fuzzy Logic'],
  ['topsis', 'TOPSIS'],
  ['ant_colony', 'Ant Colony Optimization'],
  ['particle_swarm', 'Particle Swarm Optimization'],
  ['adaptive', 'Adaptive orchestration'],
]

const FRESHNESS_WINDOW_MS = 60 * 60 * 1000

function formatTimestamp(timestamp: string): string {
  const parsed = new Date(timestamp)
  return Number.isNaN(parsed.getTime()) ? timestamp : parsed.toLocaleString()
}

function formatBytes(value: number | null): string {
  if (value === null) return '—'
  if (value < 1024) return `${value.toLocaleString()} B`
  const units = ['KB', 'MB', 'GB', 'TB', 'PB']
  let scaled = value
  let unitIndex = -1
  do {
    scaled /= 1024
    unitIndex += 1
  } while (scaled >= 1024 && unitIndex < units.length - 1)
  return `${scaled.toLocaleString(undefined, { maximumFractionDigits: 1 })} ${units[unitIndex]}`
}

function formatNumber(value: number, digits = 1): string {
  return value.toLocaleString(undefined, { maximumFractionDigits: digits })
}

function mergeRecent<T>(
  recent: T[],
  existing: T[],
  key: (item: T) => string | number,
): T[] {
  const recentKeys = new Set(recent.map(key))
  return [...recent, ...existing.filter((item) => !recentKeys.has(key(item)))]
}

function MetricValue({ value, suffix }: { value: number | null; suffix: string }) {
  return (
    <strong className={value === null ? 'real-muted' : undefined}>
      {value === null ? 'No sample' : `${formatNumber(value)}${suffix}`}
    </strong>
  )
}

function AvailabilityBadge({ value }: { value: boolean | null }) {
  const label = value === null ? 'Unknown' : value ? 'Available' : 'Offline'
  const tone = value === null ? 'unknown' : value ? 'online' : 'offline'
  return <span className={`real-availability real-availability--${tone}`}>{label}</span>
}

function TelemetryStatusBadge({
  status,
}: {
  status: RealComputeNode['telemetry_status']
}) {
  return (
    <span className={`real-telemetry-status real-telemetry-status--${status.toLowerCase()}`}>
      {status}
    </span>
  )
}

function getFreshness(timestamp: string): 'fresh' | 'stale' {
  const parsed = new Date(timestamp)
  if (Number.isNaN(parsed.getTime())) return 'stale'
  return Date.now() - parsed.getTime() <= FRESHNESS_WINDOW_MS ? 'fresh' : 'stale'
}

function RealWorldDashboard({
  status,
  measurements,
  computeNodes,
  loading,
  error,
  onMeasurementsChange,
  onComputeNodesChange,
  onStatusChange,
  onError,
}: RealWorldDashboardProps) {
  const [parameter, setParameter] = useState('all')
  const [showAllMeasurements, setShowAllMeasurements] = useState(false)
  const [refreshedStations, setRefreshedStations] = useState<
    RealMonitoringStation[]
  >([])
  const [selectedStationId, setSelectedStationId] = useState<string | null>(null)
  const [operation, setOperation] = useState<string>(OPERATIONS[0][0])
  const [createdTask, setCreatedTask] = useState<RealTask | null>(null)
  const [schedulingAlgorithm, setSchedulingAlgorithm] =
    useState<RealSchedulingAlgorithm>('adaptive_fog_cloud')
  const [adaptiveObjective, setAdaptiveObjective] =
    useState<AdaptiveObjective>('balanced')
  const [requiredDiskMb, setRequiredDiskMb] = useState('0')
  const [networkPayloadMb, setNetworkPayloadMb] = useState('0')
  const [schedulingDecision, setSchedulingDecision] =
    useState<RealSchedulingDecision | null>(null)
  const [workers, setWorkers] = useState<RealWorker[]>([])
  const [executions, setExecutions] = useState<RealTaskExecution[]>([])
  const [schedulingDecisions, setSchedulingDecisions] = useState<
    RealSchedulingDecision[]
  >([])
  const [hasMoreExecutions, setHasMoreExecutions] = useState(false)
  const [hasMoreDecisions, setHasMoreDecisions] = useState(false)
  const [busy, setBusy] = useState(false)
  const [nodeId, setNodeId] = useState('')
  const [nodeName, setNodeName] = useState('')
  const [nodeType, setNodeType] = useState<'physical' | 'cloud'>('physical')
  const [exporterType, setExporterType] =
    useState<'node_exporter' | 'windows_exporter'>('node_exporter')
  const [nodeExporterInstance, setNodeExporterInstance] = useState('')
  const [cadvisorInstance, setCadvisorInstance] = useState('')
  const parameters = useMemo(
    () => [...new Set(measurements.map((measurement) => measurement.parameter))].sort(),
    [measurements],
  )
  const filteredMeasurements = useMemo(
    () =>
      parameter === 'all'
        ? measurements
        : measurements.filter((measurement) => measurement.parameter === parameter),
    [measurements, parameter],
  )
  const visibleMeasurements = showAllMeasurements
    ? filteredMeasurements
    : filteredMeasurements.slice(0, 7)
  const stations = useMemo(() => {
    const byId = new Map<string, MonitoringStation>()
    for (const station of refreshedStations) {
      byId.set(station.station_id, {
        ...station,
        measurement_count: 0,
      })
    }
    for (const measurement of filteredMeasurements) {
      const current = byId.get(measurement.station_id)
      if (current) {
        current.measurement_count += 1
      } else {
        byId.set(measurement.station_id, {
          station_id: measurement.station_id,
          station_name: measurement.station_name,
          region: measurement.region,
          latitude: measurement.latitude,
          longitude: measurement.longitude,
          measurement_count: 1,
        })
      }
    }
    return [...byId.values()].sort((left, right) =>
      left.station_name.localeCompare(right.station_name),
    )
  }, [filteredMeasurements, refreshedStations])
  const selectedStation = stations.find(
    (station) => station.station_id === selectedStationId,
  )
  const selectedReadings = selectedStation
    ? filteredMeasurements.filter(
        (measurement) => measurement.station_id === selectedStation.station_id,
      )
    : []
  const center: [number, number] | null = stations.length
    ? [
        stations.reduce((sum, station) => sum + station.longitude, 0) /
          stations.length,
        stations.reduce((sum, station) => sum + station.latitude, 0) /
          stations.length,
      ]
    : status?.openaq_search_center
      ? [
          status.openaq_search_center.longitude,
          status.openaq_search_center.latitude,
        ]
      : null
  const latestMeasurementTime = measurements.reduce<string | null>(
    (latest, measurement) =>
      latest === null || measurement.timestamp_utc > latest
        ? measurement.timestamp_utc
        : latest,
    null,
  )
  const localNode = computeNodes.find(
    (node) => node.metrics_provider === 'windows_psutil',
  )
  const remoteNodes = computeNodes.filter(
    (node) => node.metrics_provider === 'prometheus',
  )
  const integrationStatus = (
    integration: string,
    configured: boolean,
  ): string => {
    const value = status?.integrations[integration]
    return !configured && (!value || value === 'unknown')
      ? 'not_configured'
      : value ?? 'unknown'
  }
  const workerByNode = useMemo(
    () => new Map(workers.map((worker) => [worker.node_id, worker])),
    [workers],
  )
  const computeNodesRef = useRef(computeNodes)

  useEffect(() => {
    computeNodesRef.current = computeNodes
  }, [computeNodes])

  const refreshLocalMonitoring = useCallback(async () => {
    const result = await refreshLocalRealMonitoring()
    const updatedNodes = [
      ...computeNodesRef.current.filter(
        (node) => node.node_id !== result.node.node_id,
      ),
      result.node,
    ]
    computeNodesRef.current = updatedNodes
    onComputeNodesChange(updatedNodes)
    onStatusChange(await getModeStatus())
  }, [onComputeNodesChange, onStatusChange])

  useEffect(() => {
    if (
      status?.mode !== 'real' ||
      status.integrations.windows_psutil === 'not_supported'
    ) {
      return
    }
    let active = true
    const refresh = async () => {
      try {
        await refreshLocalMonitoring()
      } catch (monitoringError) {
        if (active) {
          onError(
            monitoringError instanceof Error
              ? monitoringError.message
              : 'Could not automatically refresh local Windows monitoring.',
          )
        }
      }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 15_000)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [
    onError,
    refreshLocalMonitoring,
    status?.integrations.windows_psutil,
    status?.mode,
  ])

  const cancelExecution = async (execution: RealTaskExecution) => {
    setBusy(true)
    onError(null)
    try {
      const response = await cancelRealExecution(
        execution.task_id,
      )
      setExecutions((current) =>
        current.map((item) =>
          item.task_id === response.execution.task_id
            ? response.execution
            : item,
        ),
      )
    } catch (cancelError) {
      onError(
        cancelError instanceof Error
          ? cancelError.message
          : 'Could not cancel this queued execution.',
      )
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    let active = true
    const timer = window.setInterval(() => {
      void getRealNodes()
        .then((result) => {
          if (active) onComputeNodesChange(result.nodes)
        })
        .catch((nodesError: unknown) => {
          if (active) {
            onError(
              nodesError instanceof Error
                ? nodesError.message
                : 'Could not refresh infrastructure telemetry status.',
            )
          }
        })
    }, 15_000)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [onComputeNodesChange, onError])

  useEffect(() => {
    let active = true
    const refreshExecutions = async () => {
      try {
        const [result, decisionResult] = await Promise.all([
          getRealExecutions(),
          getRealSchedulingDecisions(),
        ])
        if (active) {
          setWorkers(result.workers)
          setExecutions((current) =>
            mergeRecent(result.executions, current, (item) => item.task_id),
          )
          setSchedulingDecisions((current) =>
            mergeRecent(
              decisionResult.decisions,
              current,
              (item) => item.decision_id,
            ),
          )
          setHasMoreExecutions(result.executions.length === 100)
          setHasMoreDecisions(decisionResult.decisions.length === 100)
          setSchedulingDecision(decisionResult.decisions[0] ?? null)
        }
      } catch (executionError: unknown) {
        if (active) {
          setWorkers([])
          setExecutions([])
          setSchedulingDecisions([])
          setHasMoreExecutions(false)
          setHasMoreDecisions(false)
          onError(
            executionError instanceof Error
              ? executionError.message
              : 'Could not load worker and execution status.',
          )
        }
      }
    }
    void refreshExecutions()
    const timer = window.setInterval(() => void refreshExecutions(), 5_000)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [onError])

  const registerNode = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setBusy(true)
    onError(null)
    try {
      const { node } = await registerRealNode({
        node_id: nodeId.trim(),
        name: nodeName.trim(),
        node_type: nodeType,
        exporter_type: exporterType,
        node_exporter_instance: nodeExporterInstance.trim(),
        cadvisor_instance: cadvisorInstance.trim() || null,
      })
      onComputeNodesChange([
        ...computeNodes.filter((registered) => registered.node_id !== node.node_id),
        node,
      ])
      onStatusChange(await getModeStatus())
      setNodeId('')
      setNodeName('')
      setNodeExporterInstance('')
      setCadvisorInstance('')
      setExporterType('node_exporter')
      onError(null)
    } catch (registrationError) {
      onError(
        registrationError instanceof Error
          ? registrationError.message
          : 'Could not register the infrastructure node.',
      )
    } finally {
      setBusy(false)
    }
  }

  const refreshLocalWindowsNode = async () => {
    setBusy(true)
    onError(null)
    try {
      await refreshLocalMonitoring()
    } catch (monitoringError) {
      onError(
        monitoringError instanceof Error
          ? monitoringError.message
          : 'Could not refresh local Windows monitoring.',
      )
    } finally {
      setBusy(false)
    }
  }

  const refreshNodeMetrics = async () => {
    setBusy(true)
    onError(null)
    try {
      const result = await refreshRealNodeMetrics()
      onComputeNodesChange(result.nodes)
      onStatusChange(await getModeStatus())
      onError(null)
    } catch (refreshError) {
      let message =
        refreshError instanceof Error
          ? refreshError.message
      : 'Infrastructure metrics refresh failed.'
      try {
        onStatusChange(await getModeStatus())
      } catch (statusError) {
        message += ` Provider status update failed: ${
          statusError instanceof Error
            ? statusError.message
            : 'unknown status error'
        }`
      }
      onError(message)
    } finally {
      setBusy(false)
    }
  }

  const unregisterNode = async (node: RealComputeNode) => {
    if (!window.confirm(`Remove ${node.name} from the Real-World registry?`)) return
    setBusy(true)
    onError(null)
    try {
      await removeRealNode(node.node_id)
      onComputeNodesChange(
        computeNodes.filter((registered) => registered.node_id !== node.node_id),
      )
      onStatusChange(await getModeStatus())
    } catch (removeError) {
      onError(
        removeError instanceof Error
          ? removeError.message
          : 'Could not remove the infrastructure node.',
      )
    } finally {
      setBusy(false)
    }
  }

  const refresh = async () => {
    setBusy(true)
    onError(null)
    try {
      const result = await refreshRealMeasurements()
      onMeasurementsChange([
        ...result.measurements,
        ...measurements.filter((measurement) => measurement.source === 'mqtt'),
      ])
      setRefreshedStations(result.stations)
      setSelectedStationId(null)
      onStatusChange(await getModeStatus())
      if (result.refresh.status === 'partial') {
        const failures = result.refresh.failed_station_requests
        const failureDetails = failures
          .slice(0, 5)
          .map(
            (failure) =>
              `${failure.station_name} (${failure.station_id}) ${failure.endpoint}: HTTP ${failure.status_code}`,
          )
        const extraFailures =
          failures.length > failureDetails.length
            ? `; and ${failures.length - failureDetails.length} more failed requests`
            : ''
        onError(
          `OpenAQ refresh was partial: ${failures.length} station requests failed${failureDetails.length ? ` (${failureDetails.join('; ')}${extraFailures})` : ''}; ${result.refresh.unprocessed_station_ids.length} stations were not processed.`,
        )
      } else {
        onError(null)
      }
    } catch (refreshError) {
      let message =
        refreshError instanceof Error
          ? refreshError.message
          : 'OpenAQ refresh failed.'
      try {
        onStatusChange(await getModeStatus())
      } catch (statusError) {
        message += ` Provider status update failed: ${
          statusError instanceof Error
            ? statusError.message
            : 'unknown status error'
        }`
      }
      onError(message)
    } finally {
      setBusy(false)
    }
  }

  const createTask = async (measurement: RealMeasurement) => {
    setBusy(true)
    onError(null)
    try {
      const result = await generateRealTask(
        measurement.measurement_id,
        operation,
      )
      setCreatedTask(result.task)
      setSchedulingDecision(null)
    } catch (taskError) {
      onError(
        taskError instanceof Error
          ? taskError.message
          : 'Could not create a task from this real measurement.',
      )
    } finally {
      setBusy(false)
    }
  }

  const scheduleTask = async () => {
    if (!createdTask) return
    setBusy(true)
    onError(null)
    try {
      const result = await scheduleRealTask(createdTask.task_id, {
        algorithm: schedulingAlgorithm,
        adaptive_objective: adaptiveObjective,
        required_disk_mb: Number(requiredDiskMb),
        data_size_mb: Number(networkPayloadMb),
      })
      setSchedulingDecision(result.decision)
      setSchedulingDecisions((current) => [
        result.decision,
        ...current.filter(
          (decision) => decision.decision_id !== result.decision.decision_id,
        ),
      ])
      if (result.execution) {
        setExecutions((current) => [
          ...mergeRecent(
            [result.execution!],
            current,
            (item) => item.task_id,
          ),
        ])
      }
      onError(null)
    } catch (scheduleError) {
      onError(
        scheduleError instanceof Error
          ? scheduleError.message
          : 'Could not schedule the Real-World task.',
      )
    } finally {
      setBusy(false)
    }
  }

  const loadWorkerDashboard = async () => {
    setBusy(true)
    onError(null)
    try {
      const [result, decisionResult] = await Promise.all([
        getRealExecutions(),
        getRealSchedulingDecisions(),
      ])
      setWorkers(result.workers)
      setExecutions((current) =>
        mergeRecent(result.executions, current, (item) => item.task_id),
      )
      setSchedulingDecisions((current) =>
        mergeRecent(
          decisionResult.decisions,
          current,
          (item) => item.decision_id,
        ),
      )
      setHasMoreExecutions(result.executions.length === 100)
      setHasMoreDecisions(decisionResult.decisions.length === 100)
      setSchedulingDecision(decisionResult.decisions[0] ?? null)
    } catch (executionError) {
      setWorkers([])
      setExecutions([])
      setSchedulingDecisions([])
      setSchedulingDecision(null)
      setHasMoreExecutions(false)
      setHasMoreDecisions(false)
      onError(
        executionError instanceof Error
          ? executionError.message
          : 'Could not load worker and execution status.',
      )
    } finally {
      setBusy(false)
    }
  }

  const loadOlderHistory = async (
    history: 'executions' | 'decisions',
  ) => {
    setBusy(true)
    onError(null)
    try {
      if (history === 'executions') {
        const result = await getRealExecutions(
          100,
          executions.length,
        )
        setExecutions((current) => [
          ...current,
          ...result.executions.filter(
            (execution) =>
              !current.some((item) => item.task_id === execution.task_id),
          ),
        ])
        setHasMoreExecutions(result.executions.length === 100)
      } else {
        const result = await getRealSchedulingDecisions(
          100,
          schedulingDecisions.length,
        )
        setSchedulingDecisions((current) => [
          ...current,
          ...result.decisions.filter(
            (decision) =>
              !current.some(
                (item) => item.decision_id === decision.decision_id,
              ),
          ),
        ])
        setHasMoreDecisions(result.decisions.length === 100)
      }
    } catch (historyError) {
      onError(
        historyError instanceof Error
          ? historyError.message
          : `Could not load older ${history} history.`,
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="dashboard-content real-mode-content">
      <section className="workspace-heading real-world-heading" id="real-overview">
        <div>
          <span className="section-label">Real-World Mode · OpenAQ v3</span>
          <h1>Environmental monitoring</h1>
          <p>
            Monitoring stations and values shown here are returned by external
            data sources. Demo sensors are not included. Infrastructure,
            scheduling, and worker execution below apply to real physical
            nodes and authenticated workers; Virtual Fog Lab runs separately
            against simulated infrastructure.
          </p>
        </div>
        <button
          className="control-button control-button--primary"
          type="button"
          onClick={() => void refresh()}
          disabled={
            busy ||
            status?.integrations.openaq === 'not_configured'
          }
        >
          {busy ? 'Working…' : 'Refresh OpenAQ'}
        </button>
      </section>

      <section className="real-status-grid" aria-label="Real data source status">
        <article className="panel real-status-card">
          <span className="section-label">OpenAQ source</span>
          <strong className={`real-state real-state--${status?.integrations.openaq ?? 'unknown'}`}>
            {(status?.integrations.openaq ?? 'unknown').replaceAll('_', ' ')}
          </strong>
          <small>
            {status?.integrations.openaq === 'connected'
              ? `Provider refresh succeeded${status.openaq_last_successful_refresh_at ? ` at ${formatTimestamp(status.openaq_last_successful_refresh_at)}` : ''}.`
              : status?.integrations.openaq === 'partial'
                ? 'The last OpenAQ refresh was partial. Some stations could not be refreshed; see the provider error details below.'
                : status?.integrations.openaq === 'error'
                  ? 'The latest OpenAQ refresh failed. See the provider error details below.'
              : status?.integrations.openaq === 'configured'
                ? 'Credentials and geographic search are configured; refresh to fetch current data.'
                : 'Set an API key and a search center to enable OpenAQ.'}
            {status?.openaq_search_center && (
              <>
                <br />
                Search centre: {status.openaq_search_center.latitude.toFixed(4)},{' '}
                {status.openaq_search_center.longitude.toFixed(4)} · radius{' '}
                {formatNumber(status.openaq_search_center.radius_meters, 0)} m
                <br />
                Stations found: {status.openaq_last_station_count ?? stations.length}
                {' · '}Latest readings: {status.openaq_last_measurement_count ?? 0}
              </>
            )}
          </small>
        </article>
        <article className="panel real-status-card real-local-status-card">
          <div className="real-local-status-heading">
            <span className="section-label">Local Windows · psutil</span>
            {localNode ? (
                <TelemetryStatusBadge status={localNode.telemetry_status} />
            ) : (
                <strong className={`real-state real-state--${status?.integrations.windows_psutil ?? 'unknown'}`}>
                  {(status?.integrations.windows_psutil ?? 'unknown').replaceAll('_', ' ')}
                </strong>
            )}
          </div>
          <div className="real-local-metrics">
            <span>
              CPU <strong>{localNode?.cpu_utilization_percent == null ? '—' : `${formatNumber(localNode.cpu_utilization_percent)}%`}</strong>
              <small>{localNode?.cpu_cores == null ? 'No core sample' : `${formatNumber(localNode.cpu_cores, 0)} cores`}</small>
            </span>
            <span>
              RAM <strong>{localNode?.memory_utilization_percent == null ? '—' : `${formatNumber(localNode.memory_utilization_percent)}%`}</strong>
              <small>{localNode ? `${formatBytes(localNode.memory_available_bytes)} available` : 'Available memory —'}</small>
            </span>
            <span>
              Disk <strong>{localNode?.disk_utilization_percent == null ? '—' : `${formatNumber(localNode.disk_utilization_percent)}%`}</strong>
              <small>{localNode ? `${formatBytes(localNode.disk_available_bytes)} free` : 'Free space —'}</small>
            </span>
            <span>
              Network
              <strong>{localNode?.network_receive_bytes_per_second == null ? '—' : `${formatBytes(localNode.network_receive_bytes_per_second)}/s RX`}</strong>
              <small>{localNode?.network_transmit_bytes_per_second == null ? 'TX —' : `${formatBytes(localNode.network_transmit_bytes_per_second)}/s TX`}</small>
            </span>
          </div>
          <small>
            {localNode
                ? `${localNode.name} · ${localNode.metrics_provenance} · sampled ${localNode.sampled_at ? formatTimestamp(localNode.sampled_at) : 'not yet'}`
                : 'Local monitoring registers automatically when Windows psutil is available.'}
          </small>
        </article>
        <article className="panel real-status-card">
          <span className="section-label">Saved readings</span>
          <strong>{measurements.length}</strong>
          <small>
            {latestMeasurementTime
              ? `Latest source timestamp: ${formatTimestamp(latestMeasurementTime)}`
              : 'No real measurements stored.'}
          </small>
        </article>
      </section>

      <section className="panel real-infrastructure-panel" id="real-infrastructure">
        <div className="panel-heading">
          <div>
            <h2>Physical &amp; cloud infrastructure</h2>
            <p>
              Local Windows metrics refresh automatically with psutil. Register
              remote infrastructure only when you have an exporter to monitor.
            </p>
          </div>
          <div className="real-infrastructure-actions">
            {status?.integrations.windows_psutil !== 'not_supported' && (
              <button
                className="control-button control-button--secondary"
                type="button"
                onClick={() => void refreshLocalWindowsNode()}
                disabled={busy}
              >
                Refresh local Windows monitoring
              </button>
              )}
            <button
              className="control-button control-button--primary"
              type="button"
              onClick={() => void refreshNodeMetrics()}
              disabled={
                busy ||
                computeNodes.length === 0 ||
                (status?.integrations.prometheus === 'not_configured' &&
                  !computeNodes.some(
                    (node) => node.metrics_provider === 'windows_psutil',
                  ))
              }
            >
              {busy ? 'Working…' : 'Refresh infrastructure'}
            </button>
          </div>
        </div>
        <details className="real-advanced-config">
          <summary>Advanced Remote Infrastructure</summary>
          <div className="real-advanced-content">
            <div className="real-status-grid real-remote-status-grid" aria-label="Remote integration status">
              <article className="panel real-status-card">
                <span className="section-label">Prometheus</span>
                <strong className={`real-state real-state--${integrationStatus('prometheus', remoteNodes.length > 0)}`}>
                  {integrationStatus('prometheus', remoteNodes.length > 0).replaceAll('_', ' ')}
                </strong>
                <small>Required only for remote exporter metrics.</small>
              </article>
              <article className="panel real-status-card">
                <span className="section-label">Linux Node Exporter</span>
                <strong className={`real-state real-state--${integrationStatus('node_exporter', remoteNodes.some((node) => node.exporter_type === 'node_exporter'))}`}>
                  {integrationStatus('node_exporter', remoteNodes.some((node) => node.exporter_type === 'node_exporter')).replaceAll('_', ' ')}
                </strong>
                <small>Remote Linux host metrics.</small>
              </article>
              <article className="panel real-status-card">
                <span className="section-label">Windows Exporter</span>
                <strong className={`real-state real-state--${integrationStatus('windows_exporter', remoteNodes.some((node) => node.exporter_type === 'windows_exporter'))}`}>
                  {integrationStatus('windows_exporter', remoteNodes.some((node) => node.exporter_type === 'windows_exporter')).replaceAll('_', ' ')}
                </strong>
                <small>Optional remote Windows metrics.</small>
              </article>
              <article className="panel real-status-card">
                <span className="section-label">cAdvisor</span>
                <strong className={`real-state real-state--${integrationStatus('cadvisor', remoteNodes.some((node) => Boolean(node.cadvisor_instance)))}`}>
                  {integrationStatus('cadvisor', remoteNodes.some((node) => Boolean(node.cadvisor_instance))).replaceAll('_', ' ')}
                </strong>
                <small>Optional remote container metrics; not required for local monitoring.</small>
              </article>
              <article className="panel real-status-card">
                <span className="section-label">MQTT sensor ingestion</span>
                <strong className={`real-state real-state--${integrationStatus('mqtt', false)}`}>
                  {integrationStatus('mqtt', false).replaceAll('_', ' ')}
                </strong>
                <small>Optional environmental sensor source; configure the backend to enable.</small>
              </article>
            </div>
            <p className="real-remote-caption">
              Register a remote node with its Prometheus instance label. Linux
              Node Exporter and Windows Exporter are supported; cAdvisor is
              optional.
            </p>
            <form className="real-node-form" onSubmit={(event) => void registerNode(event)}>
              <label>
                <span>Node ID</span>
                <input
                  required
                  maxLength={64}
                  pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
                  value={nodeId}
                  onChange={(event) => setNodeId(event.target.value)}
                  placeholder="edge-server-01"
                />
              </label>
              <label>
                <span>Display name</span>
                <input
                  required
                  maxLength={120}
                  value={nodeName}
                  onChange={(event) => setNodeName(event.target.value)}
                  placeholder="Lab edge server"
                />
              </label>
              <label>
                <span>Node type</span>
                <select
                  value={nodeType}
                  onChange={(event) => setNodeType(event.target.value as 'physical' | 'cloud')}
                >
                  <option value="physical">Physical</option>
                  <option value="cloud">Cloud</option>
                </select>
              </label>
              <label>
                <span>Exporter type</span>
                <select
                  value={exporterType}
                  onChange={(event) =>
                    setExporterType(
                      event.target.value as 'node_exporter' | 'windows_exporter',
                    )
                  }
                >
                  <option value="node_exporter">Node Exporter</option>
                  <option value="windows_exporter">Windows Exporter</option>
                </select>
              </label>
              <label>
                <span>Prometheus instance label</span>
                <input
                  required
                  maxLength={255}
                  value={nodeExporterInstance}
                  onChange={(event) => setNodeExporterInstance(event.target.value)}
                  placeholder={
                    exporterType === 'node_exporter'
                      ? '10.0.0.8:9100'
                      : '10.0.0.8:9182'
                  }
                />
              </label>
              <label>
                <span>cAdvisor instance (optional)</span>
                <input
                  maxLength={255}
                  value={cadvisorInstance}
                  onChange={(event) => setCadvisorInstance(event.target.value)}
                  placeholder="10.0.0.8:8080"
                />
              </label>
              <button className="control-button control-button--secondary" type="submit" disabled={busy}>
                Register remote node
              </button>
            </form>
          </div>
        </details>

        {computeNodes.length === 0 ? (
          <div className="real-empty-state">
            No physical or cloud nodes are registered. Local Windows monitoring
            registers automatically; use Advanced Remote Infrastructure to add
            a remote exporter-backed node.
          </div>
        ) : (
          <div className="real-table-scroll">
            <table className="real-readings-table real-node-table">
              <thead>
                <tr>
                  <th>Node</th>
                  <th>Operating system</th>
                  <th>Worker health / heartbeat</th>
                  <th>Current task</th>
                  <th>Telemetry</th>
                  <th>Availability</th>
                  <th>CPU</th>
                  <th>RAM</th>
                  <th>Root disk</th>
                  <th>Network RX / TX</th>
                  <th>cAdvisor</th>
                  <th>Metrics sampled</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {computeNodes.map((node) => (
                  <tr key={node.node_id}>
                    <td>
                      <strong>{node.name}</strong>
                      <small>{node.node_id} · {node.node_type}</small>
                      <small>Provider: {node.metrics_provenance}</small>
                      <small>
                        {node.metrics_provider === 'windows_psutil'
                          ? 'Local Windows machine'
                          : `Prometheus · ${node.node_exporter_instance}`}
                      </small>
                    </td>
                    <td>{workerByNode.get(node.node_id)?.operating_system ?? 'Unknown until a worker reports status'}</td>
                    <td>
                      {workerByNode.has(node.node_id) ? (
                        <>
                          <span className={`real-availability real-availability--${workerByNode.get(node.node_id)?.status === 'ONLINE' ? 'online' : workerByNode.get(node.node_id)?.status === 'OFFLINE' ? 'offline' : 'unknown'}`}>
                            {workerByNode.get(node.node_id)?.status ?? 'UNKNOWN'}
                          </span>
                          <small>
                            Heartbeat:{' '}
                            {workerByNode.get(node.node_id)?.heartbeat_at
                              ? formatTimestamp(workerByNode.get(node.node_id)!.heartbeat_at)
                              : 'Unknown'}
                          </small>
                        </>
                      ) : (
                        <span className="real-muted">
                          No worker registered
                        </span>
                      )}
                    </td>
                    <td>
                      {executions.find(
                        (execution) =>
                          execution.selected_node_id === node.node_id &&
                          ['DISPATCHED', 'RUNNING'].includes(execution.status),
                      )?.task_id ?? 'No active task'}
                    </td>
                    <td>
                      <TelemetryStatusBadge status={node.telemetry_status} />
                      <small>
                        Last successful collection:{' '}
                        {node.last_successful_collection_at
                          ? formatTimestamp(node.last_successful_collection_at)
                          : 'Never'}
                      </small>
                      <small>
                        Freshness threshold: {node.freshness_threshold_seconds}s
                      </small>
                      {node.telemetry_warnings.map((warning) => (
                        <small className="real-node-warning" key={warning}>{warning}</small>
                      ))}
                    </td>
                    <td>
                      <AvailabilityBadge value={node.node_available} />
                    </td>
                    <td>
                      <MetricValue value={node.cpu_utilization_percent} suffix="%" />
                      <small>{node.cpu_cores === null ? 'No core sample' : `${formatNumber(node.cpu_cores, 0)} cores`}</small>
                    </td>
                    <td>
                      <MetricValue value={node.memory_utilization_percent} suffix="%" />
                      <small>Total {formatBytes(node.memory_total_bytes)}</small>
                      <small>Available {formatBytes(node.memory_available_bytes)}</small>
                    </td>
                    <td>
                      <MetricValue value={node.disk_utilization_percent} suffix="%" />
                      <small>Available {formatBytes(node.disk_available_bytes)}</small>
                    </td>
                    <td>
                      <small>RX {node.network_receive_bytes_per_second === null ? 'Unknown' : `${formatBytes(node.network_receive_bytes_per_second)}/s`}</small>
                      <small>TX {node.network_transmit_bytes_per_second === null ? 'Unknown' : `${formatBytes(node.network_transmit_bytes_per_second)}/s`}</small>
                      <small>Source: {node.metrics_provenance}</small>
                    </td>
                    <td>
                      {node.cadvisor_instance ? (
                        <>
                          <AvailabilityBadge value={node.cadvisor_available} />
                          <small>{node.container_count === null ? 'No container sample' : `${node.container_count} containers`}</small>
                          <small>CPU: {node.container_cpu_cores === null ? 'No sample' : `${formatNumber(node.container_cpu_cores)} cores`}</small>
                          <small>RAM: {formatBytes(node.container_memory_bytes)}</small>
                        </>
                      ) : (
                        <span className="real-muted">Not mapped</span>
                      )}
                    </td>
                    <td>
                      {node.sampled_at ? formatTimestamp(node.sampled_at) : 'Unknown'}
                      <small>{node.last_successful_collection_at ? `Collected ${formatTimestamp(node.last_successful_collection_at)}` : 'No successful collection'}</small>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="real-task-button"
                        onClick={() => void unregisterNode(node)}
                        disabled={busy}
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="real-node-caption">
          Prometheus scrape job labels default to <code>node_exporter</code> and
          <code> windows_exporter</code> / <code>cadvisor</code>; local Windows
          metrics use <code>windows_psutil</code>. Missing samples are shown as
          unavailable, never as zero.
          {status?.last_metrics_refresh_at
            ? ` Last refresh: ${formatTimestamp(status.last_metrics_refresh_at)}.`
            : ' No infrastructure metrics have been refreshed yet.'}
        </p>
      </section>

      {error && (
        <p className="feedback-message feedback-message--error" role="alert">
          {error}
        </p>
      )}
      {status?.errors && Object.entries(status.errors).map(([source, message]) => (
        <p className="feedback-message feedback-message--error" role="alert" key={source}>
          {source}: {message}
        </p>
      ))}

      <section className="panel real-map-panel" id="real-sensors-map">
        <div className="panel-heading">
          <div>
            <h2>Real monitoring stations</h2>
            <p>
              {stations.length} station{stations.length === 1 ? '' : 's'} found
              {status?.openaq_search_center
                ? ` within ${formatNumber(status.openaq_search_center.radius_meters, 0)} m of ${status.openaq_search_center.latitude.toFixed(4)}, ${status.openaq_search_center.longitude.toFixed(4)}`
                : '. Markers use coordinates returned by the source provider.'}
            </p>
          </div>
          <label className="real-parameter-filter">
            <span>Pollutant</span>
            <select
              aria-label="Filter by pollutant"
              value={parameter}
              onChange={(event) => {
                setParameter(event.target.value)
                setShowAllMeasurements(false)
              }}
            >
              <option value="all">All returned parameters</option>
              {parameters.map((entry) => (
                <option key={entry} value={entry}>{entry}</option>
              ))}
            </select>
          </label>
        </div>
        {loading ? (
          <div className="real-empty-state" role="status">Loading saved real measurements…</div>
        ) : !center ? (
          <div className="real-empty-state" role="status">
            No search centre is configured. Configure OpenAQ coordinates on the
            backend and refresh. Nothing is substituted with demo readings.
          </div>
        ) : (
          <div className="real-map">
            <MapCN
              center={center}
              zoom={8}
              theme="dark"
              className="real-map-canvas"
            >
              {stations.map((station) => (
                <MapMarker
                  key={station.station_id}
                  longitude={station.longitude}
                  latitude={station.latitude}
                  onClick={() => setSelectedStationId(station.station_id)}
                >
                  <MarkerContent>
                    <button
                      type="button"
                      className={`real-station-marker${selectedStationId === station.station_id ? ' real-station-marker--selected' : ''}`}
                      aria-label={`Select real station ${station.station_name}`}
                      onClick={() => setSelectedStationId(station.station_id)}
                    >
                      <span />
                    </button>
                  </MarkerContent>
                  <MarkerTooltip>
                    <span>{station.station_name}</span>
                    <small>{station.measurement_count} returned readings</small>
                  </MarkerTooltip>
                </MapMarker>
              ))}
              <MapControls position="bottom-right" showZoom showCompass />
            </MapCN>
            <div className="real-map-caption">
              REAL SOURCE COORDINATES · {stations.length} STATIONS
            </div>
          </div>
        )}
        {stations.length === 0 && !loading && center && (
          <div className="real-empty-state" role="status">
            {status?.openaq_last_successful_refresh_at
              ? 'No monitoring stations were found in the configured search area.'
              : 'No station results yet. Refresh OpenAQ to search the configured area.'}
          </div>
        )}
        {stations.length > 0 && (
          <div className="real-table-scroll">
            <table className="real-readings-table real-station-table">
              <thead>
                <tr>
                  <th>Station</th>
                  <th>Station ID</th>
                  <th>Coordinates</th>
                  <th>Readings shown</th>
                </tr>
              </thead>
              <tbody>
                {stations.map((station) => (
                  <tr key={station.station_id}>
                    <td>
                      <strong>{station.station_name}</strong>
                      {station.region && <small>{station.region}</small>}
                    </td>
                    <td>{station.station_id}</td>
                    <td>{station.latitude}, {station.longitude}</td>
                    <td>{station.measurement_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {selectedStation && (
          <div className="real-station-details">
            <div>
              <span className="section-label">Source station {selectedStation.station_id}</span>
              <h3>{selectedStation.station_name}</h3>
              <p>
                {selectedStation.region ? `${selectedStation.region} · ` : ''}
                {selectedStation.latitude}, {selectedStation.longitude}
              </p>
              <p>
                {selectedReadings.map(
                  (reading) => `${reading.parameter}: ${reading.value} ${reading.unit}`,
                ).join(' · ')}
              </p>
            </div>
            <button
              type="button"
              className="control-button control-button--secondary"
              onClick={() => setSelectedStationId(null)}
            >
              Close
            </button>
          </div>
        )}
      </section>

      <section className="panel real-readings-panel" id="real-sensors">
        <div className="panel-heading">
          <div>
            <h2>Returned measurements</h2>
            <p>Values, units, station details, and source timestamps are retained.</p>
          </div>
          {latestMeasurementTime && (
            <span className={`real-freshness real-freshness--${getFreshness(latestMeasurementTime)}`}>
              {getFreshness(latestMeasurementTime) === 'fresh' ? 'FRESH' : 'STALE'}
            </span>
          )}
        </div>
        {filteredMeasurements.length === 0 ? (
          <div className="real-empty-state" role="status">
            {measurements.length
              ? 'No saved readings match this pollutant filter.'
              : status?.openaq_last_successful_refresh_at &&
                  (status.openaq_last_measurement_count ?? 0) === 0
                ? 'Stations were checked, but OpenAQ returned no recent sensor measurements.'
                : 'No measurements are available yet. Refresh OpenAQ to check for current readings.'}
          </div>
        ) : (
          <div className="real-table-scroll">
            <table className="real-readings-table">
              <thead>
                <tr>
                  <th>Station</th>
                  <th>Sensor</th>
                  <th>Parameter</th>
                  <th>Value</th>
                  <th>Source timestamp</th>
                  <th>Freshness</th>
                  <th>Task</th>
                </tr>
              </thead>
              <tbody>
                {visibleMeasurements.map((measurement) => {
                  const freshness = getFreshness(measurement.timestamp_utc)
                  return (
                    <tr key={measurement.measurement_id}>
                      <td>
                        <strong>{measurement.station_name}</strong>
                        <small>
                          {measurement.station_id} · {measurement.latitude},{' '}
                          {measurement.longitude}
                        </small>
                      </td>
                      <td>
                        <strong>{measurement.sensor_id}</strong>
                        <small>Source sensor {measurement.source_sensor_id}</small>
                      </td>
                      <td>{measurement.parameter}<small>Provider: {measurement.source}</small></td>
                      <td>{measurement.value} {measurement.unit}</td>
                      <td>
                        {formatTimestamp(measurement.source_timestamp)}
                        <small>Ingested {formatTimestamp(measurement.ingested_at)}</small>
                        <small>Provenance: {measurement.source}</small>
                      </td>
                      <td>
                        <span className={`real-freshness real-freshness--${freshness}`}>
                          {freshness}
                        </span>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="real-task-button"
                          onClick={() => void createTask(measurement)}
                          disabled={busy}
                        >
                          Create task
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {filteredMeasurements.length > 7 && (
          <button
            type="button"
            className="control-button control-button--secondary"
            onClick={() => setShowAllMeasurements((current) => !current)}
          >
            {showAllMeasurements
              ? 'Show fewer'
              : `Show rest (${filteredMeasurements.length - 7})`}
          </button>
        )}
      </section>

      <section className="panel real-task-panel" id="real-scheduling">
        <div className="settings-field">
          <label htmlFor="real-task-operation">Observation processing operation</label>
          <select
            id="real-task-operation"
            value={operation}
            onChange={(event) => setOperation(event.target.value)}
          >
            {OPERATIONS.map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
          <small>
            Resource figures are explicitly marked uncalibrated operation
            estimates; pollutant concentration is not used as CPU demand.
          </small>
        </div>
        {createdTask && (
          <div className="real-created-task" role="status">
            <strong>{createdTask.task_id}</strong>
            <span>{createdTask.task_type} · source mode {createdTask.source_mode}</span>
            <small>
              Estimate: {createdTask.resource_estimate.cpu_cores} CPU cores ·{' '}
              {createdTask.resource_estimate.memory_mb} MB RAM ·{' '}
              {createdTask.resource_estimate.estimated_execution_ms} ms
              ({createdTask.resource_estimate.calibration_status})
            </small>
            <label className="real-scheduler-field">
              <span>Existing scheduling algorithm</span>
              <select
                value={schedulingAlgorithm}
                onChange={(event) =>
                  setSchedulingAlgorithm(event.target.value as RealSchedulingAlgorithm)
                }
                disabled={busy}
              >
                {SCHEDULING_ALGORITHMS.map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </label>
            {schedulingAlgorithm === 'adaptive' && (
              <label className="real-scheduler-field">
                <span>Adaptive objective</span>
                <select
                  value={adaptiveObjective}
                  onChange={(event) =>
                    setAdaptiveObjective(event.target.value as AdaptiveObjective)
                  }
                  disabled={busy}
                >
                  <option value="balanced">Balanced</option>
                  <option value="latency">Latency</option>
                  <option value="resource_utilization">Resource utilization</option>
                </select>
                <small>
                  Adaptive mode selects among existing schedulers using fresh eligible-node telemetry. It is not a learned predictor; resource prediction is unavailable without historical time-series samples.
                </small>
              </label>
            )}
            <label className="real-scheduler-field">
              <span>Required disk (MB; zero means not required)</span>
              <input
                type="number"
                min="0"
                step="any"
                value={requiredDiskMb}
                onChange={(event) => setRequiredDiskMb(event.target.value)}
                disabled={busy}
              />
            </label>
            <label className="real-scheduler-field">
              <span>Network payload (MB; requires measured bandwidth if positive)</span>
              <input
                type="number"
                min="0"
                step="any"
                value={networkPayloadMb}
                onChange={(event) => setNetworkPayloadMb(event.target.value)}
                disabled={busy}
              />
            </label>
            <button
              type="button"
              className="control-button control-button--secondary"
              onClick={() => void scheduleTask()}
              disabled={busy}
            >
              Schedule using live metrics
            </button>
            {schedulingDecision && (
              <div className="real-scheduling-result">
                <strong>
                  {schedulingDecision.status === 'scheduled'
                    ? `Assigned to ${schedulingDecision.selected_node_id}`
                    : 'No eligible node'}
                </strong>
                <small>{schedulingDecision.explanation}</small>
                <small>
                  Decision #{schedulingDecision.decision_id} ·{' '}
                  {formatTimestamp(schedulingDecision.created_at)} ·{' '}
                  {schedulingDecision.source_mode} · requested {schedulingDecision.requirements.requested_algorithm ?? schedulingDecision.algorithm} · selected {schedulingDecision.algorithm}
                </small>
                {schedulingDecision.requirements.scheduling_mode === 'adaptive' && (
                  <small title="Historical resource time series are not retained, so no future-resource prediction is available.">
                    Adaptive objective: {schedulingDecision.requirements.adaptive_objective ?? 'balanced'} · prediction {String((schedulingDecision.requirements.adaptive_selection?.prediction as Record<string, unknown> | undefined)?.status ?? 'UNAVAILABLE')}
                    {' · '}{String((schedulingDecision.requirements.adaptive_selection?.selection_rationale as string | undefined) ?? '')}
                  </small>
                )}
                <small>
                  Requirements: {schedulingDecision.requirements.cpu_cores} CPU
                  cores and {schedulingDecision.requirements.memory_mb} MB RAM
                  {' '}· {schedulingDecision.requirements.disk_mb} MB disk
                  {' '}· {schedulingDecision.requirements.network_payload_mb} MB network payload
                  {' '}({schedulingDecision.requirements.calibration_status ?? 'calibration unknown'})
                </small>
                {schedulingDecision.candidates.length > 0 && (
                  <>
                    <strong>Eligible candidates</strong>
                    <div className="real-schedule-detail-list">
                      {schedulingDecision.candidates.map((candidate) => (
                        <small key={String(candidate.node_id)}>
                          {String(candidate.node_id)} · projected CPU{' '}
                          {candidate.projected_utilization_percent === undefined
                            ? 'unknown'
                            : `${formatNumber(Number(candidate.projected_utilization_percent))}%`}
                          {' '}· network RTT{' '}
                          {candidate.measured_network_latency_ms === null ||
                          candidate.measured_network_latency_ms === undefined
                            ? 'unknown'
                            : `${formatNumber(Number(candidate.measured_network_latency_ms))} ms`}
                          {' '}· packet loss{' '}
                          {candidate.packet_loss_percent === null ||
                          candidate.packet_loss_percent === undefined
                            ? 'unknown'
                            : `${formatNumber(Number(candidate.packet_loss_percent))}%`}
                          {' '}· bandwidth{' '}
                          {candidate.bandwidth_mbps === null ||
                          candidate.bandwidth_mbps === undefined
                            ? 'unknown'
                            : `${formatNumber(Number(candidate.bandwidth_mbps))} Mbps`}
                          {' '}· source {String(candidate.metrics_provenance ?? 'unknown')}
                        </small>
                      ))}
                    </div>
                  </>
                )}
                {Object.keys(schedulingDecision.excluded_nodes).length > 0 && (
                  <>
                    <strong>Excluded nodes</strong>
                    <div className="real-schedule-detail-list">
                      {Object.entries(schedulingDecision.excluded_nodes).map(([id, reason]) => (
                        <small key={id}>{id}: {reason}</small>
                      ))}
                    </div>
                  </>
                )}
              </div>
            )}
          </div>
        )}
        <h3 className="real-network-subheading">Scheduling decision history</h3>
        {schedulingDecisions.length === 0 ? (
          <p className="real-empty-state">No Real-World scheduling decisions yet.</p>
        ) : (
          <div className="real-table-scroll">
            <table className="real-readings-table real-scheduling-history-table">
              <thead>
                <tr>
                  <th>Decision</th>
                  <th>Task / algorithm</th>
                  <th>Selected node</th>
                  <th>Eligibility</th>
                  <th>Timestamp / provenance</th>
                  <th>Explanation and input metrics</th>
                </tr>
              </thead>
              <tbody>
                {schedulingDecisions.map((decision) => (
                  <tr key={decision.decision_id}>
                    <td>#{decision.decision_id} · {decision.status}</td>
                    <td>{decision.task_id}<small>{decision.algorithm}</small></td>
                    <td>{decision.selected_node_id ?? 'No eligible node'}</td>
                    <td>
                      {decision.candidates.length} eligible ·{' '}
                      {Object.keys(decision.excluded_nodes).length} excluded
                      <details>
                        <summary>Eligibility reasons</summary>
                        {decision.candidates.map((candidate) => (
                          <small key={String(candidate.node_id)}>
                            Eligible: {String(candidate.node_id)} ·{' '}
                            {String(candidate.metrics_provenance ?? 'provenance unknown')}
                          </small>
                        ))}
                        {Object.entries(decision.excluded_nodes).map(([id, reason]) => (
                          <small key={id}>Excluded: {id} · {reason}</small>
                        ))}
                      </details>
                    </td>
                    <td>
                      {formatTimestamp(decision.created_at)}
                      <small>
                        Requirements: {decision.requirements.cpu_cores} CPU ·{' '}
                        {decision.requirements.memory_mb} MB RAM ·{' '}
                        {decision.requirements.resource_profile_provenance ?? 'resource provenance unknown'}
                      </small>
                    </td>
                    <td>
                      {decision.explanation}
                      <details>
                        <summary>Input metrics</summary>
                        <pre>{JSON.stringify(decision.input_metrics, null, 2)}</pre>
                      </details>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {hasMoreDecisions && (
          <button
            type="button"
            className="control-button control-button--secondary"
            onClick={() => void loadOlderHistory('decisions')}
            disabled={busy}
          >
            Load older decisions
          </button>
        )}
      </section>

      <section className="panel real-execution-panel" id="real-workers">
        <div className="panel-heading">
          <div>
            <span className="section-label">Native execution agents</span>
            <h2>Workers and task executions</h2>
          </div>
          <button
            type="button"
            className="control-button control-button--secondary"
            onClick={() => void loadWorkerDashboard()}
            disabled={busy}
          >
            Refresh worker status
          </button>
        </div>
        <p className="real-node-caption">
          Workers execute only FogFlow allowlisted handlers. Resource readings
          below are reported by each worker using psutil; estimated task
          requirements remain explicitly uncalibrated.
        </p>
        {workers.length === 0 ? (
          <p className="real-empty-state">
            No workers registered. Configure worker authentication and start a
            native worker on an already registered node.
          </p>
        ) : (
          <div className="table-scroll">
            <table className="real-worker-table">
              <thead>
                <tr>
                  <th>Worker</th>
                  <th>Registration / authentication</th>
                  <th>Node</th>
                  <th>OS</th>
                  <th>Health</th>
                  <th>Heartbeat</th>
                  <th>CPU</th>
                  <th>Current task</th>
                  <th>Available RAM</th>
                </tr>
              </thead>
              <tbody>
                {workers.map((worker) => (
                  <tr key={worker.worker_id}>
                    <td><strong>{worker.worker_id}</strong></td>
                    <td>Registered · worker-authenticated API</td>
                    <td>{worker.node_name ?? worker.node_id}</td>
                    <td>{worker.operating_system}</td>
                    <td>
                      <span className={`real-availability real-availability--${worker.status === 'ONLINE' ? 'online' : 'offline'}`}>
                        {worker.status ?? 'UNKNOWN'}
                      </span>
                    </td>
                    <td>
                      {formatTimestamp(worker.heartbeat_at)}
                      {worker.heartbeat_age_seconds !== undefined &&
                        ` · ${formatNumber(worker.heartbeat_age_seconds)}s ago`}
                    </td>
                    <td>
                      {worker.resources.cpu_percent}% / {worker.resources.cpu_count} cores
                    </td>
                    <td>
                      {executions.find(
                        (execution) =>
                          execution.selected_worker_id === worker.worker_id &&
                          ['DISPATCHED', 'RUNNING'].includes(execution.status),
                      )?.task_id ?? 'No active task'}
                    </td>
                    <td>
                      {formatBytes(worker.resources.memory_available_bytes)} of{' '}
                      {formatBytes(worker.resources.memory_total_bytes)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <h3 className="real-network-subheading">Execution history</h3>
        {executions.length === 0 ? (
          <p className="real-empty-state">No Real-World task executions yet.</p>
        ) : (
          <div className="table-scroll">
            <table className="real-execution-table">
              <thead>
                <tr>
                  <th>Task</th>
                  <th>Status</th>
                  <th>Execution node</th>
                  <th>Algorithm</th>
                  <th>Attempts</th>
                  <th>Duration</th>
                  <th>Result / error</th>
                  <th>Actions / observations</th>
                </tr>
              </thead>
              <tbody>
                {executions.map((execution) => (
                  <tr key={execution.task_id}>
                    <td>
                      <strong>{execution.task_id}</strong>
                      <small>Decision #{execution.decision_id} · {formatTimestamp(execution.created_at)}</small>
                    </td>
                    <td>
                      <span className={`real-telemetry-status real-telemetry-status--${execution.status === 'COMPLETED' ? 'live' : execution.status === 'FAILED' || execution.status === 'TIMED_OUT' ? 'offline' : 'unknown'}`}>
                        {execution.status}
                      </span>
                    </td>
                    <td>
                      {execution.selected_node_name ?? execution.selected_node_id}
                      <small>{execution.selected_worker_id} · {execution.worker_operating_system ?? 'OS unavailable'}</small>
                    </td>
                    <td>{execution.algorithm}</td>
                    <td>{execution.attempt_count} / {execution.retry_limit + 1}</td>
                    <td>{execution.duration_ms === null ? '—' : `${formatNumber(execution.duration_ms)} ms`}</td>
                    <td>
                      {execution.failure_reason ?? (
                        execution.result === null
                          ? '—'
                          : JSON.stringify(execution.result)
                      )}
                    </td>
                    <td>
                      {['QUEUED', 'DISPATCHED'].includes(execution.status) ? (
                        <button
                          type="button"
                          className="real-task-button"
                          onClick={() => void cancelExecution(execution)}
                          disabled={busy}
                        >
                          Cancel queued task
                        </button>
                      ) : execution.status === 'RUNNING' ? (
                        <small>Running tasks cannot be terminated remotely.</small>
                      ) : (
                        <small>No action available</small>
                      )}
                      {execution.resource_observations.length > 0 && (
                        <details>
                          <summary>Resource observations</summary>
                          <pre>{JSON.stringify(execution.resource_observations, null, 2)}</pre>
                        </details>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {hasMoreExecutions && (
          <button
            type="button"
            className="control-button control-button--secondary"
            onClick={() => void loadOlderHistory('executions')}
            disabled={busy}
          >
            Load older executions
          </button>
        )}
      </section>
    </div>
  )
}

export default RealWorldDashboard
