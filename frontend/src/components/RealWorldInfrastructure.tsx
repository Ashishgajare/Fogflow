import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Background,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  getModeStatus,
  getRealExecutions,
  getRealNodes,
  getRealNetworkInterfaces,
  getRealNetworkLinks,
  getRealSchedulingDecisions,
  getRealTasks,
  refreshLocalRealMonitoring,
  refreshRealNetworkInterfaces,
  refreshRealNodeMetrics,
  runRealBandwidthTest,
  scheduleRealTask,
  testRealNetworkLink,
  type AdaptiveObjective,
  type ModeStatusResponse,
  type RealComputeNode,
  type RealNetworkInterface,
  type RealNetworkLink,
  type RealSchedulingDecision,
  type RealTask,
  type RealSchedulingAlgorithm,
  type RealTaskExecution,
  type RealWorker,
} from '../api'
import {
  EmptyState,
  ErrorState,
  LoadingState,
  MetricCard,
  StatusBadge,
} from './SharedShell'
import './RealWorldInfrastructure.css'

export type RealWorldInfrastructureView =
  | 'Live Overview'
  | 'Physical Workers'
  | 'Network Monitoring'
  | 'Real-World Scheduling'
  | 'Infrastructure Topology'
  | 'Monitoring History'

interface PhysicalGraphNode {
  [key: string]: unknown
  label: string
  nodeId: string
  nodeType: string
  workerStatus: string
  telemetryStatus: string
  isProbeSource: boolean
}

interface PhysicalTopologyCanvasProps {
  graphNodes: Node<PhysicalGraphNode>[]
  graphEdges: Edge[]
  onNodeSelect: (nodeId: string) => void
  onLinkSelect: (linkId: string) => void
  onAutoLayout: () => void
}

interface HistoryPoint {
  nodeId: string
  nodeName: string
  timestamp: string
  cpu: number | null
  ram: number | null
  storage: number | null
  source: string
}

function MetricTrend({ points }: { points: HistoryPoint[] }) {
  const series = [
    { key: 'cpu' as const, label: 'CPU', color: 'var(--cyan-bright)' },
    { key: 'ram' as const, label: 'RAM', color: 'var(--green)' },
    { key: 'storage' as const, label: 'Storage', color: 'var(--amber)' },
  ]
  const lineFor = (key: 'cpu' | 'ram' | 'storage') => {
    let path = ''
    let previous = false
    points.forEach((point, index) => {
      const value = point[key]
      if (value == null || !Number.isFinite(value)) {
        previous = false
        return
      }
      const x = points.length < 2 ? 300 : (index / (points.length - 1)) * 580 + 10
      path += `${previous ? ' L' : ' M'}${x},${110 - Math.max(0, Math.min(100, value))}`
      previous = true
    })
    return path
  }
  const availableCount = Math.max(...series.map(({ key }) => points.filter((point) => point[key] != null).length), 0)
  return (
    <div className="real-infra-trend">
      {availableCount < 2 ? <EmptyState title="Trend unavailable" description="At least two recorded samples are required to draw a trend. Current values are not repeated or interpolated." /> : <>
        <svg viewBox="0 0 600 130" role="img" aria-label="Recorded CPU, RAM, and storage utilization history">
          {[0, 25, 50, 75, 100].map((tick) => <g key={tick}><line x1="10" x2="590" y1={110 - tick} y2={110 - tick} /><text x="0" y={114 - tick}>{tick}</text></g>)}
          {series.map(({ key, color }) => <path key={key} d={lineFor(key)} style={{ stroke: color }} />)}
        </svg>
        <div className="real-infra-trend-legend">{series.map(({ key, label, color }) => <span key={key}><i style={{ background: color }} />{label}</span>)}</div>
      </>}
    </div>
  )
}

function PhysicalTopologyCanvas({
  graphNodes,
  graphEdges,
  onNodeSelect,
  onLinkSelect,
  onAutoLayout,
}: PhysicalTopologyCanvasProps) {
  const { fitView } = useReactFlow()
  return (
    <div className="real-infra-topology-canvas">
      <div className="real-infra-topology-actions">
        <button type="button" className="control-button control-button--secondary" onClick={() => fitView({ padding: 0.25, duration: 250 })}>Fit to view</button>
        <button type="button" className="control-button control-button--secondary" onClick={onAutoLayout}>Auto-layout</button>
      </div>
      <ReactFlow
        nodes={graphNodes}
        edges={graphEdges}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable
        fitView
        fitViewOptions={{ padding: 0.25 }}
        onNodeClick={(_, node) => onNodeSelect(node.id)}
        onEdgeClick={(_, edge) => onLinkSelect(edge.id)}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={18} size={1} />
        <Controls />
        <MiniMap pannable zoomable />
      </ReactFlow>
    </div>
  )
}

const VIEWS: Array<{
  label: RealWorldInfrastructureView
  description: string
}> = [
  {
    label: 'Live Overview',
    description: 'Current physical infrastructure and telemetry health.',
  },
  {
    label: 'Physical Workers',
    description: 'Registered worker health and reported host resources.',
  },
  {
    label: 'Network Monitoring',
    description: 'Measured interface traffic and verified network probes.',
  },
  {
    label: 'Real-World Scheduling',
    description: 'Recorded placement decisions and their eligibility evidence.',
  },
  {
    label: 'Infrastructure Topology',
    description: 'Physical nodes and network links returned by real probes.',
  },
  {
    label: 'Monitoring History',
    description: 'Available worker, network, and scheduling records.',
  },
]

const ALGORITHMS: Array<[RealSchedulingAlgorithm, string]> = [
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

export default function RealWorldInfrastructure({
  activeView,
  onNavigate,
  status,
  initialNodes,
  onNodesChange,
  onStatusChange,
}: {
  activeView: string
  onNavigate: (view: RealWorldInfrastructureView) => void
  status: ModeStatusResponse | null
  initialNodes: RealComputeNode[]
  onNodesChange: (nodes: RealComputeNode[]) => void
  onStatusChange: (status: ModeStatusResponse) => void
}) {
  const view =
    VIEWS.find((item) => item.label === activeView) ?? VIEWS[0]
  const [nodes, setNodes] = useState(initialNodes)
  const [workers, setWorkers] = useState<RealWorker[]>([])
  const [executions, setExecutions] = useState<RealTaskExecution[]>([])
  const [decisions, setDecisions] = useState<RealSchedulingDecision[]>([])
  const [tasks, setTasks] = useState<RealTask[]>([])
  const [links, setLinks] = useState<RealNetworkLink[]>([])
  const [interfaces, setInterfaces] = useState<RealNetworkInterface[]>([])
  const [probeSourceId, setProbeSourceId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [networkBusy, setNetworkBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [workerSearch, setWorkerSearch] = useState('')
  const [workerFilter, setWorkerFilter] = useState('all')
  const [probeDestinationId, setProbeDestinationId] = useState('')
  const [bandwidthDuration, setBandwidthDuration] = useState('3')
  const [selectedTaskId, setSelectedTaskId] = useState('')
  const [selectedDecisionId, setSelectedDecisionId] = useState<number | null>(null)
  const [schedulingAlgorithm, setSchedulingAlgorithm] =
    useState<RealSchedulingAlgorithm>('adaptive_fog_cloud')
  const [adaptiveObjective, setAdaptiveObjective] =
    useState<AdaptiveObjective>('balanced')
  const [requiredDiskMb, setRequiredDiskMb] = useState('0')
  const [networkPayloadMb, setNetworkPayloadMb] = useState('0')
  const [deadlineSeconds, setDeadlineSeconds] = useState('')
  const [selectedTopologyNodeId, setSelectedTopologyNodeId] = useState<string | null>(null)
  const [selectedTopologyLinkId, setSelectedTopologyLinkId] = useState<string | null>(null)
  const [topologyLayout, setTopologyLayout] = useState<'horizontal' | 'grid'>('horizontal')
  const [historyNodeId, setHistoryNodeId] = useState('all')
  const [historyFrom, setHistoryFrom] = useState('')
  const [historyTo, setHistoryTo] = useState('')
  const [hasMoreExecutions, setHasMoreExecutions] = useState(false)
  const [hasMoreDecisions, setHasMoreDecisions] = useState(false)

  const loadData = useCallback(async (monitoringError: string | null = null) => {
    const results = await Promise.allSettled([
      getRealNodes(),
      getRealExecutions(100),
      getRealSchedulingDecisions(100),
      getRealTasks(100),
      getRealNetworkLinks(),
      getRealNetworkInterfaces(),
      getModeStatus(),
    ])
    const errors: string[] = []
    if (results[0].status === 'fulfilled') {
      setNodes(results[0].value.nodes)
      onNodesChange(results[0].value.nodes)
    } else errors.push('Worker telemetry could not be loaded.')
    if (results[1].status === 'fulfilled') {
      const executionPage = results[1].value
      setWorkers(executionPage.workers)
      setExecutions((current) => mergeByKey(
        executionPage.executions,
        current,
        (execution) => execution.task_id,
      ))
      setHasMoreExecutions(executionPage.executions.length === 100)
    } else errors.push('Worker and execution status could not be loaded.')
    if (results[2].status === 'fulfilled') {
      const decisionPage = results[2].value
      setDecisions((current) => mergeByKey(
        decisionPage.decisions,
        current,
        (decision) => decision.decision_id,
      ))
      setHasMoreDecisions(decisionPage.decisions.length === 100)
    }
    else errors.push('Scheduling history could not be loaded.')
    if (results[3].status === 'fulfilled') setTasks(results[3].value.tasks)
    else errors.push('Real-World tasks could not be loaded.')
    if (results[4].status === 'fulfilled') {
      setLinks(results[4].value.links)
      setProbeSourceId(results[4].value.probe_source_node_id)
    }
    else errors.push('Network probe data could not be loaded.')
    if (results[5].status === 'fulfilled') setInterfaces(results[5].value.interfaces)
    else errors.push('Network interface samples could not be loaded.')
    if (results[6].status === 'fulfilled') {
      onStatusChange(results[6].value)
      errors.push(...Object.entries(results[6].value.errors ?? {})
        .filter(([source]) => source !== 'openaq' && source !== 'mqtt')
        .map(([source, message]) => `${source}: ${message}`))
    }
    else errors.push('Integration status could not be loaded.')
    if (monitoringError) errors.push(monitoringError)
    setLoadError(errors.length ? errors.join(' ') : null)
    setLoading(false)
  }, [onNodesChange, onStatusChange])

  useEffect(() => {
    let active = true
    const refresh = async () => {
      let monitoringError: string | null = null
      if (status?.integrations.windows_psutil !== 'not_supported') {
        try {
          await refreshLocalRealMonitoring()
        } catch (error) {
          monitoringError = error instanceof Error
            ? error.message
            : 'Local Windows monitoring refresh failed.'
        }
      }
      if (active) await loadData(monitoringError)
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 15_000)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [loadData, status?.integrations.windows_psutil])

  const nodeById = useMemo(() => new Map(nodes.map((node) => [node.node_id, node])), [nodes])
  const workerByNode = useMemo(() => new Map(workers.map((worker) => [worker.node_id, worker])), [workers])
  const onlineWorkers = workers.filter((worker) => worker.status === 'ONLINE')
  const freshNodes = nodes.filter((node) => node.telemetry_status === 'LIVE')
  const measuredLinks = links.filter((link) =>
    link.latency_ms !== null ||
    link.packet_loss_percent !== null ||
    link.bandwidth_mbps !== null,
  )
  const filteredNodes = nodes.filter((node) => {
    const worker = workers.find((item) => item.node_id === node.node_id)
    const search = workerSearch.trim().toLowerCase()
    const matchesSearch = !search ||
      `${node.name} ${node.node_id} ${worker?.worker_id ?? ''} ${worker?.operating_system ?? ''}`
        .toLowerCase()
        .includes(search)
    const statusValue = worker?.status ?? (worker ? 'UNKNOWN' : 'NOT_REGISTERED')
    return matchesSearch && (
      workerFilter === 'all' ||
      (workerFilter === 'online' && statusValue === 'ONLINE') ||
      (workerFilter === 'offline' && statusValue === 'OFFLINE') ||
      (workerFilter === 'unknown' && statusValue !== 'ONLINE' && statusValue !== 'OFFLINE')
    )
  })
  const selectedNode = nodes.find((node) => node.node_id === selectedNodeId) ?? null
  const selectedWorker = selectedNode ? workerByNode.get(selectedNode.node_id) : undefined
  const selectedTask = tasks.find((task) => task.task_id === selectedTaskId)
  const selectedDecision = decisions.find((decision) => decision.decision_id === selectedDecisionId) ?? decisions[0]
  const selectedTopologyNode = nodes.find((node) => node.node_id === selectedTopologyNodeId) ?? null
  const selectedTopologyLink = links.find((link) => topologyLinkId(link) === selectedTopologyLinkId) ?? null
  const verifiedLinks = useMemo(
    () => links.filter((link) =>
      Boolean(link.timestamp_utc && link.provenance && link.telemetry_status !== 'UNKNOWN'),
    ),
    [links],
  )
  const unknownProbeTargets = links.filter((link) => !verifiedLinks.includes(link))
  const graphNodes = useMemo<Node<PhysicalGraphNode>[]>(() => {
    const source = nodes.find((node) => node.node_id === probeSourceId)
    const rest = nodes.filter((node) => node.node_id !== probeSourceId)
    const ordered = source ? [source, ...rest] : nodes
    return ordered.map((node, index) => {
      const sourceNode = node.node_id === probeSourceId
      const position = topologyLayout === 'horizontal'
        ? sourceNode
          ? { x: 80, y: 180 }
          : { x: source ? 380 : 100 + (index % 2) * 300, y: source ? 70 + (index - (source ? 1 : 0)) * 150 : 90 + Math.floor(index / 2) * 180 }
        : { x: 80 + (index % 3) * 300, y: 80 + Math.floor(index / 3) * 180 }
      const worker = workers.find((item) => item.node_id === node.node_id)
      return {
        id: node.node_id,
        position,
        data: {
          label: sourceNode ? `${node.name} · probe source` : node.name,
          nodeId: node.node_id,
          nodeType: node.node_type,
          workerStatus: worker?.status ?? (worker ? 'UNKNOWN' : 'NO WORKER'),
          telemetryStatus: node.telemetry_status,
          isProbeSource: sourceNode,
        },
        style: {
          background: sourceNode ? 'var(--surface-high)' : 'var(--surface-low)',
          border: `2px solid ${selectedTopologyNodeId === node.node_id ? 'var(--cyan-bright)' : worker?.status === 'ONLINE' ? 'var(--green)' : 'var(--line-strong)'}`,
          borderRadius: 8,
          color: 'var(--text)',
          fontSize: 11,
          padding: 10,
          width: 190,
        },
      }
    })
  }, [nodes, probeSourceId, selectedTopologyNodeId, topologyLayout, workers])
  const graphEdges = useMemo<Edge[]>(() => verifiedLinks.map((link) => ({
    id: topologyLinkId(link),
    source: link.source_node_id,
    target: link.destination_node_id,
    label: `${link.latency_ms == null ? 'RTT unavailable' : `${link.latency_ms.toFixed(1)} ms`} · ${link.telemetry_status}`,
    style: {
      stroke: link.telemetry_status === 'LIVE' ? 'var(--green)' : link.telemetry_status === 'STALE' ? 'var(--amber)' : 'var(--text-dim)',
      strokeWidth: 2,
      strokeDasharray: link.telemetry_status === 'STALE' ? '5 4' : undefined,
    },
    labelStyle: { fill: 'var(--text-muted)', fontSize: 9 },
    labelBgStyle: { fill: 'var(--surface-lowest)' },
    markerEnd: { type: MarkerType.ArrowClosed },
  })), [verifiedLinks])
  const historyPoints = useMemo<HistoryPoint[]>(() => {
    const points: HistoryPoint[] = []
    for (const node of nodes) {
      if (node.sampled_at) points.push({
        nodeId: node.node_id,
        nodeName: node.name,
        timestamp: node.sampled_at,
        cpu: node.cpu_utilization_percent,
        ram: node.memory_utilization_percent,
        storage: node.disk_utilization_percent,
        source: node.metrics_provenance,
      })
    }
    for (const worker of workers) {
      const total = worker.resources.memory_total_bytes
      points.push({
        nodeId: worker.node_id,
        nodeName: worker.node_name ?? worker.node_id,
        timestamp: worker.resources.sampled_at,
        cpu: worker.resources.cpu_percent,
        ram: total > 0 ? ((total - worker.resources.memory_available_bytes) / total) * 100 : null,
        storage: null,
        source: 'worker heartbeat resource report',
      })
    }
    for (const decision of decisions) {
      for (const metric of decision.input_metrics) {
        const nodeId = typeof metric.node_id === 'string' ? metric.node_id : null
        if (!nodeId) continue
        const node = nodes.find((item) => item.node_id === nodeId)
        const memoryTotal = numericField(metric, 'memory_total_bytes')
        const memoryAvailable = numericField(metric, 'memory_available_bytes')
        const diskTotal = numericField(metric, 'disk_total_bytes')
        const diskAvailable = numericField(metric, 'disk_available_bytes')
        points.push({
          nodeId,
          nodeName: node?.name ?? nodeId,
          timestamp: typeof metric.sampled_at === 'string' ? metric.sampled_at : decision.created_at,
          cpu: numericField(metric, 'cpu_utilization_percent'),
          ram: numericField(metric, 'memory_utilization_percent') ??
            (memoryTotal && memoryAvailable != null ? ((memoryTotal - memoryAvailable) / memoryTotal) * 100 : null),
          storage: numericField(metric, 'disk_utilization_percent') ??
            (diskTotal && diskAvailable != null ? ((diskTotal - diskAvailable) / diskTotal) * 100 : null),
          source: typeof metric.metrics_provenance === 'string' ? metric.metrics_provenance : 'scheduling decision input',
        })
      }
    }
    for (const execution of executions) {
      for (const observation of execution.resource_observations) {
        const resources = observation.resources
        const observedAt = observation.observed_at
        if (!isRecord(resources) || typeof observedAt !== 'string') continue
        const total = numericField(resources, 'memory_total_bytes')
        const available = numericField(resources, 'memory_available_bytes')
        points.push({
          nodeId: execution.selected_node_id,
          nodeName: execution.selected_node_name ?? execution.selected_node_id,
          timestamp: observedAt,
          cpu: numericField(resources, 'cpu_percent'),
          ram: total && available != null ? ((total - available) / total) * 100 : null,
          storage: null,
          source: `worker execution ${String(observation.phase ?? 'resource observation')}`,
        })
      }
    }
    return points.filter((point) => !Number.isNaN(new Date(point.timestamp).getTime()))
      .sort((left, right) => left.timestamp.localeCompare(right.timestamp))
  }, [decisions, executions, nodes, workers])
  const filteredHistoryPoints = useMemo(() => historyPoints.filter((point) => {
    const time = new Date(point.timestamp).getTime()
    if (historyNodeId !== 'all' && point.nodeId !== historyNodeId) return false
    if (historyFrom && time < new Date(`${historyFrom}T00:00:00`).getTime()) return false
    if (historyTo && time > new Date(`${historyTo}T23:59:59.999`).getTime()) return false
    return true
  }), [historyFrom, historyNodeId, historyPoints, historyTo])

  const refreshAll = async () => {
    setRefreshing(true)
    try {
      const metrics = await refreshRealNodeMetrics()
      setNodes(metrics.nodes)
      onNodesChange(metrics.nodes)
      await loadData()
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : 'Infrastructure refresh failed.')
    } finally {
      setRefreshing(false)
    }
  }

  const renderWorkerMetrics = (node: RealComputeNode, worker?: RealWorker) => (
    <div className="real-infra-resource-grid">
      <div><span>CPU</span><strong>{node.cpu_utilization_percent == null ? 'Unavailable' : `${node.cpu_utilization_percent.toFixed(1)}%`}</strong><small>{node.cpu_cores == null ? 'Core count unavailable' : `${node.cpu_cores} cores`}</small></div>
      <div><span>RAM</span><strong>{node.memory_utilization_percent == null ? 'Unavailable' : `${node.memory_utilization_percent.toFixed(1)}%`}</strong><small>{node.memory_available_bytes == null ? 'Available memory unavailable' : `${formatBytes(node.memory_available_bytes)} available`}</small></div>
      <div><span>Storage</span><strong>{node.disk_utilization_percent == null ? 'Unavailable' : `${node.disk_utilization_percent.toFixed(1)}%`}</strong><small>{node.disk_available_bytes == null ? 'Free space unavailable' : `${formatBytes(node.disk_available_bytes)} free`}</small></div>
      <div><span>Worker heartbeat</span><strong>{worker?.heartbeat_age_seconds == null ? 'Unknown' : formatAge(worker.heartbeat_age_seconds)}</strong><small>{worker?.heartbeat_at ? `Last report ${formatTimestamp(worker.heartbeat_at)}` : 'No registered worker'}</small></div>
    </div>
  )

  const renderOverview = () => (
    <>
      <div className="real-infra-metrics" aria-label="Infrastructure summary">
        <MetricCard label="Registered workers" value={workers.length} detail="Worker registry records" />
        <MetricCard label="Online workers" value={onlineWorkers.length} detail={`${workers.length - onlineWorkers.length} offline or unknown`} tone={onlineWorkers.length ? 'success' : 'warning'} />
        <MetricCard label="Fresh telemetry" value={freshNodes.length} detail={`${nodes.length - freshNodes.length} stale, unknown, or unavailable`} tone={freshNodes.length ? 'info' : 'warning'} />
        <MetricCard label="Measured links" value={measuredLinks.length} detail="At least one measured network metric" />
      </div>
      <section className="panel real-infra-panel">
        <div className="real-infra-panel-heading">
          <div><span className="section-label">PHYSICAL FLEET</span><h2>Worker and telemetry health</h2></div>
          <button type="button" className="control-button control-button--secondary" onClick={() => void refreshAll()} disabled={refreshing}>{refreshing ? 'Refreshing…' : 'Refresh metrics'}</button>
        </div>
        {nodes.length === 0 ? <EmptyState title="No physical nodes registered" description="No worker or infrastructure telemetry is currently available." /> : (
          <div className="real-infra-worker-grid">
            {nodes.slice(0, 6).map((node) => {
              const worker = workerByNode.get(node.node_id)
              return <button type="button" className="real-infra-worker-card" key={node.node_id} onClick={() => { setSelectedNodeId(node.node_id); onNavigate('Physical Workers') }}>
                <span className="real-infra-worker-card-top"><strong>{node.name}</strong><StatusBadge tone={worker?.status === 'ONLINE' ? 'success' : worker?.status === 'OFFLINE' ? 'danger' : 'warning'}>{worker?.status ?? 'NO WORKER'}</StatusBadge></span>
                <small>{node.node_id} · {node.node_type}</small>
                {renderWorkerMetrics(node, worker)}
                <small className="real-infra-provenance">{node.metrics_provenance} · telemetry {node.telemetry_status} · sampled {node.sampled_at ? formatTimestamp(node.sampled_at) : 'unknown'}</small>
              </button>
            })}
          </div>
        )}
      </section>
      <section className="real-infra-overview-bottom">
        <div className="panel real-infra-panel">
          <span className="section-label">NETWORK</span><h2>Latest measured links</h2>
          {links.length === 0 ? <p className="real-infra-muted">No probe targets or network measurements returned.</p> : links.slice(0, 5).map((link) => <p className="real-infra-list-row" key={`${link.source_node_id}-${link.destination_node_id}`}><strong>{link.source_name} → {link.destination_name}</strong><span>{link.latency_ms == null ? 'Latency unavailable' : `${link.latency_ms.toFixed(1)} ms`} · {link.telemetry_status}</span></p>)}
        </div>
        <div className="panel real-infra-panel">
          <span className="section-label">RECENT SCHEDULING</span><h2>Latest recorded decision</h2>
          {decisions[0] ? <p className="real-infra-list-row"><strong>{decisions[0].status.toUpperCase()} · {decisions[0].selected_node_id ?? 'No eligible node'}</strong><span>{decisions[0].task_id} · {decisions[0].algorithm} · {formatTimestamp(decisions[0].created_at)}</span></p> : <p className="real-infra-muted">No Real-World scheduling decisions recorded.</p>}
        </div>
      </section>
    </>
  )

  const renderWorkers = () => (
    <>
      <section className="real-infra-toolbar">
        <label>Search workers or nodes<input value={workerSearch} onChange={(event) => setWorkerSearch(event.target.value)} placeholder="Name, ID, operating system" /></label>
        <label>Status<select value={workerFilter} onChange={(event) => setWorkerFilter(event.target.value)}><option value="all">All registered nodes</option><option value="online">Online workers</option><option value="offline">Offline workers</option><option value="unknown">Unknown / no worker</option></select></label>
        <button type="button" className="control-button control-button--secondary" onClick={() => void refreshAll()} disabled={refreshing}>{refreshing ? 'Refreshing…' : 'Refresh infrastructure'}</button>
      </section>
      {filteredNodes.length === 0 ? <EmptyState title="No matching physical workers" description="Adjust the search or status filter. Worker data comes from registered physical nodes only." /> : (
        <div className="panel real-infra-panel real-infra-table-scroll"><table className="real-infra-table"><thead><tr><th>Worker / node</th><th>Status</th><th>OS</th><th>CPU</th><th>RAM</th><th>Storage</th><th>Interfaces</th><th>Telemetry / heartbeat</th><th>Provenance</th></tr></thead><tbody>
          {filteredNodes.map((node) => {
            const worker = workerByNode.get(node.node_id)
            const statusText = worker?.status ?? (worker ? 'UNKNOWN' : 'NOT REGISTERED')
            return <tr key={node.node_id} className={selectedNodeId === node.node_id ? 'real-infra-row-selected' : undefined} onClick={() => setSelectedNodeId(node.node_id)} tabIndex={0} onKeyDown={(event) => { if (event.key === 'Enter') setSelectedNodeId(node.node_id) }}>
              <td><strong>{node.name}</strong><small>{worker?.worker_id ?? node.node_id} · {node.node_type}</small></td>
              <td><StatusBadge tone={statusText === 'ONLINE' ? 'success' : statusText === 'OFFLINE' ? 'danger' : 'warning'}>{statusText}</StatusBadge></td>
              <td>{worker?.operating_system ?? 'Unknown'}</td>
              <td>{node.cpu_utilization_percent == null ? 'Unavailable' : `${node.cpu_utilization_percent.toFixed(1)}%`}<small>{node.cpu_cores == null ? 'Core count unavailable' : `${node.cpu_cores} cores`}</small></td>
              <td>{node.memory_utilization_percent == null ? 'Unavailable' : `${node.memory_utilization_percent.toFixed(1)}%`}<small>{node.memory_total_bytes == null ? 'Total unavailable' : `${formatBytes(node.memory_total_bytes)} total`}</small></td>
              <td>{node.disk_utilization_percent == null ? 'Unavailable' : `${node.disk_utilization_percent.toFixed(1)}%`}<small>{node.disk_available_bytes == null ? 'Free space unavailable' : `${formatBytes(node.disk_available_bytes)} free`}</small></td>
              <td>{interfaces.filter((entry) => entry.node_id === node.node_id).map((entry) => entry.interface).join(', ') || 'No interface samples'}</td>
              <td><StatusBadge tone={node.telemetry_status === 'LIVE' ? 'success' : node.telemetry_status === 'STALE' || node.telemetry_status === 'OFFLINE' ? 'danger' : 'warning'}>{node.telemetry_status}</StatusBadge><small>{worker?.heartbeat_at ? formatTimestamp(worker.heartbeat_at) : 'Heartbeat unknown'}</small></td>
              <td>{node.metrics_provenance}<small>{node.sampled_at ? formatTimestamp(node.sampled_at) : 'Sample time unavailable'}</small></td>
            </tr>
          })}
        </tbody></table></div>
      )}
      {selectedNode && <section className="panel real-infra-detail-panel">
        <div className="real-infra-panel-heading"><div><span className="section-label">WORKER DETAIL</span><h2>{selectedNode.name}</h2><p>{selectedNode.node_id} · {selectedWorker?.worker_id ?? 'No registered worker'}</p></div><button type="button" className="control-button control-button--secondary" onClick={() => setSelectedNodeId(null)}>Close</button></div>
        {renderWorkerMetrics(selectedNode, selectedWorker)}
        <div className="real-infra-detail-meta"><span>Operating system <strong>{selectedWorker?.operating_system ?? 'Unknown'}</strong></span><span>Heartbeat timeout <strong>{selectedWorker?.heartbeat_timeout_seconds == null ? 'Unavailable' : `${selectedWorker.heartbeat_timeout_seconds}s`}</strong></span><span>Last metrics collection <strong>{selectedNode.last_successful_collection_at ? formatTimestamp(selectedNode.last_successful_collection_at) : 'Never'}</strong></span><span>Freshness threshold <strong>{selectedNode.freshness_threshold_seconds}s</strong></span><span>Resource provenance <strong>{selectedNode.metrics_provenance}</strong></span><span>Warnings <strong>{selectedNode.telemetry_warnings.length ? selectedNode.telemetry_warnings.join('; ') : 'None reported'}</strong></span></div>
        <p className="real-infra-note">Heartbeat resource reports include CPU and RAM. Storage is shown only when returned by the registered infrastructure telemetry source.</p>
      </section>}
    </>
  )

  const refreshInterfaces = async () => {
    setNetworkBusy(true)
    setLoadError(null)
    try {
      const result = await refreshRealNetworkInterfaces()
      setInterfaces(result.interfaces)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : 'Network interface sampling failed.')
    } finally {
      setNetworkBusy(false)
    }
  }

  const runConnectivityProbe = async () => {
    if (!probeSourceId || !probeDestinationId) return
    setNetworkBusy(true)
    setLoadError(null)
    try {
      const result = await testRealNetworkLink({
        source_node_id: probeSourceId,
        destination_node_id: probeDestinationId,
      })
      setLinks((current) => [
        result.measurement,
        ...current.filter((link) =>
          link.source_node_id !== result.measurement.source_node_id ||
          link.destination_node_id !== result.measurement.destination_node_id,
        ),
      ])
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : 'Connectivity probe failed.')
    } finally {
      setNetworkBusy(false)
    }
  }

  const runBandwidthProbe = async () => {
    if (!probeSourceId || !probeDestinationId) return
    setNetworkBusy(true)
    setLoadError(null)
    try {
      const result = await runRealBandwidthTest({
        source_node_id: probeSourceId,
        destination_node_id: probeDestinationId,
        duration_seconds: Number(bandwidthDuration),
      })
      setLinks((current) => [
        result.measurement,
        ...current.filter((link) =>
          link.source_node_id !== result.measurement.source_node_id ||
          link.destination_node_id !== result.measurement.destination_node_id,
        ),
      ])
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : 'Bandwidth test failed.')
    } finally {
      setNetworkBusy(false)
    }
  }

  const renderNetwork = () => (
    <>
      <section className="real-infra-network-toolbar">
        <div className="real-infra-toolbar">
          <label>Probe destination
            <select value={probeDestinationId} onChange={(event) => setProbeDestinationId(event.target.value)} disabled={!probeSourceId}>
              <option value="">Select a registered target</option>
              {nodes.filter((node) => node.node_id !== probeSourceId).map((node) => <option value={node.node_id} key={node.node_id}>{node.name} · {node.node_id}</option>)}
            </select>
          </label>
          <label>Bandwidth test duration (seconds)
            <input type="number" min="1" max="30" step="1" value={bandwidthDuration} onChange={(event) => setBandwidthDuration(event.target.value)} />
          </label>
          <button type="button" className="control-button control-button--secondary" onClick={() => void runConnectivityProbe()} disabled={networkBusy || !probeSourceId || !probeDestinationId}>{networkBusy ? 'Working…' : 'Test connectivity'}</button>
          <button type="button" className="control-button control-button--secondary" onClick={() => void runBandwidthProbe()} disabled={networkBusy || !probeSourceId || !probeDestinationId || Number(bandwidthDuration) < 1}>{networkBusy ? 'Working…' : 'Measure bandwidth'}</button>
          <button type="button" className="control-button control-button--primary" onClick={() => void refreshInterfaces()} disabled={networkBusy}>{networkBusy ? 'Sampling…' : 'Refresh interfaces'}</button>
        </div>
        <p className="real-infra-note">{probeSourceId ? `Probe source: ${nodeById.get(probeSourceId)?.name ?? probeSourceId}. Tests use the configured physical probe; results are real measurements.` : 'No probe source is configured. Link tests are unavailable.'}</p>
      </section>

      <div className="real-infra-network-columns">
        <section className="panel real-infra-panel">
          <div className="real-infra-panel-heading"><div><span className="section-label">INTERFACE TELEMETRY</span><h2>Latest traffic samples</h2></div><StatusBadge tone={interfaces.some((entry) => entry.telemetry_status === 'LIVE') ? 'success' : 'warning'}>{interfaces.length ? 'REPORTED SAMPLES' : 'UNAVAILABLE'}</StatusBadge></div>
          {interfaces.length === 0 ? <EmptyState title="No interface samples available" description="Refresh interface counters on a supported local host or exporter. No rate or counter is substituted." /> : (
            <div className="real-infra-table-scroll"><table className="real-infra-table real-infra-network-table"><thead><tr><th>Node / interface</th><th>RX rate</th><th>TX rate</th><th>Received</th><th>Sent</th><th>Packets RX / TX</th><th>Sample / source</th></tr></thead><tbody>
              {interfaces.map((entry) => <tr key={`${entry.node_id}-${entry.interface}`}><td><strong>{entry.node_name}</strong><small>{entry.interface}</small></td><td>{entry.bytes_received_per_second == null ? 'Unavailable' : `${formatBytes(entry.bytes_received_per_second)}/s`}</td><td>{entry.bytes_sent_per_second == null ? 'Unavailable' : `${formatBytes(entry.bytes_sent_per_second)}/s`}</td><td>{entry.bytes_received == null ? 'Unavailable' : formatBytes(entry.bytes_received)}</td><td>{entry.bytes_sent == null ? 'Unavailable' : formatBytes(entry.bytes_sent)}</td><td>{entry.packets_received == null ? 'Unavailable' : entry.packets_received.toLocaleString()} / {entry.packets_sent == null ? 'Unavailable' : entry.packets_sent.toLocaleString()}</td><td><StatusBadge tone={entry.telemetry_status === 'LIVE' ? 'success' : entry.telemetry_status === 'STALE' || entry.telemetry_status === 'OFFLINE' ? 'danger' : 'warning'}>{entry.telemetry_status}</StatusBadge><small>{entry.sampled_at ? formatTimestamp(entry.sampled_at) : 'Sample time unavailable'} · {entry.provenance}</small></td></tr>)}
            </tbody></table></div>
          )}
          {interfaces.length > 0 && <div className="real-infra-rate-bars">{interfaces.map((entry) => {
            const max = Math.max(1, ...interfaces.flatMap((item) => [item.bytes_received_per_second ?? 0, item.bytes_sent_per_second ?? 0]))
            return <div key={`${entry.node_id}-${entry.interface}-rates`}><span>{entry.node_name} / {entry.interface}</span><div className="real-infra-rate-row"><i style={{ width: `${((entry.bytes_received_per_second ?? 0) / max) * 100}%` }} /><small>RX</small></div><div className="real-infra-rate-row real-infra-rate-row--tx"><i style={{ width: `${((entry.bytes_sent_per_second ?? 0) / max) * 100}%` }} /><small>TX</small></div></div>
          })}</div>}
        </section>

        <section className="panel real-infra-panel">
          <div className="real-infra-panel-heading"><div><span className="section-label">PROBE MEASUREMENTS</span><h2>Network links</h2></div><span className="real-infra-muted">{links.length} returned</span></div>
          {links.length === 0 ? <EmptyState title="No probe results returned" description="No measured or unknown probe-target records are available." /> : (
            <div className="real-infra-table-scroll"><table className="real-infra-table real-infra-network-table"><thead><tr><th>Source → target</th><th>Status</th><th>Latency</th><th>Packet loss</th><th>Bandwidth</th><th>Measurement time / provenance</th></tr></thead><tbody>
              {links.map((link) => <tr key={`${link.source_node_id}-${link.destination_node_id}`}><td><strong>{link.source_name}</strong><small>→ {link.destination_name}</small></td><td><StatusBadge tone={link.telemetry_status === 'LIVE' ? 'success' : link.telemetry_status === 'STALE' || link.telemetry_status === 'OFFLINE' ? 'danger' : 'warning'}>{link.telemetry_status}</StatusBadge></td><td>{link.latency_ms == null ? 'Unavailable' : `${link.latency_ms.toFixed(2)} ms`}</td><td>{link.packet_loss_percent == null ? 'Unavailable' : `${link.packet_loss_percent.toFixed(2)}%`}</td><td>{link.bandwidth_mbps == null ? 'Unavailable' : `${link.bandwidth_mbps.toFixed(2)} Mbps`}<small>{link.bandwidth_timestamp_utc ? `${link.bandwidth_provenance ?? 'Source unavailable'} · ${formatTimestamp(link.bandwidth_timestamp_utc)}` : ''}</small></td><td>{link.timestamp_utc ? formatTimestamp(link.timestamp_utc) : 'No measurement'}<small>{link.provenance ?? 'No measurement provenance'}</small></td></tr>)}
            </tbody></table></div>
          )}
        </section>
      </div>
      <details className="real-infra-advanced">
        <summary>Advanced monitoring integrations</summary>
        <div className="real-infra-advanced-grid">
          {['prometheus', 'node_exporter', 'windows_exporter', 'cadvisor', 'network_monitor'].map((integration) => <div key={integration}><span>{integration.replaceAll('_', ' ')}</span><StatusBadge tone={status?.integrations[integration] === 'connected' || status?.integrations[integration] === 'configured' ? 'info' : 'neutral'}>{status?.integrations[integration] ?? 'unknown'}</StatusBadge></div>)}
        </div>
        <p className="real-infra-note">Advanced integrations are shown as configured by the backend. No data is inferred when a source is absent or stale.</p>
      </details>
    </>
  )

  const scheduleTask = async () => {
    if (!selectedTask || selectedTask.status !== 'created') return
    setRefreshing(true)
    setLoadError(null)
    try {
      const result = await scheduleRealTask(selectedTask.task_id, {
        algorithm: schedulingAlgorithm,
        adaptive_objective: adaptiveObjective,
        required_disk_mb: Number(requiredDiskMb),
        data_size_mb: Number(networkPayloadMb),
        deadline_seconds: deadlineSeconds ? Number(deadlineSeconds) : null,
      })
      setDecisions((current) => [
        result.decision,
        ...current.filter((decision) => decision.decision_id !== result.decision.decision_id),
      ])
      setSelectedDecisionId(result.decision.decision_id)
      setTasks((current) => current.map((task) => task.task_id === selectedTask.task_id
        ? { ...task, status: result.decision.status, assigned_node_id: result.decision.selected_node_id ?? null, scheduling_decision_id: result.decision.decision_id }
        : task))
      if (result.execution) {
        setExecutions((current) => [result.execution!, ...current.filter((execution) => execution.task_id !== result.execution!.task_id)])
      }
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : 'Real-World scheduling request failed.')
    } finally {
      setRefreshing(false)
    }
  }

  const renderScheduling = () => (
    <>
      <section className="panel real-infra-panel real-infra-schedule-create">
        <div><span className="section-label">REAL TASK QUEUE</span><h2>Schedule a recorded Real-World task</h2><p className="real-infra-note">Tasks and resource estimates are read from existing Real-World records. Scheduling uses the existing eligibility rules and physical telemetry.</p></div>
        {tasks.filter((task) => task.status === 'created').length === 0 ? <EmptyState title="No unscheduled Real-World tasks" description="Create a task from an existing environmental observation in Environmental Sensors. No task or sensor data is generated here." /> : (
          <div className="real-infra-schedule-form">
            <label>Task
              <select value={selectedTaskId} onChange={(event) => setSelectedTaskId(event.target.value)}>
                <option value="">Select a created task</option>
                {tasks.filter((task) => task.status === 'created').map((task) => <option value={task.task_id} key={task.task_id}>{task.task_id} · {task.task_type}</option>)}
              </select>
            </label>
            {selectedTask && <div className="real-infra-task-evidence"><strong>{selectedTask.task_type} · {selectedTask.source_mode}</strong><span>Estimated requirements: {selectedTask.resource_estimate.cpu_cores} CPU cores · {selectedTask.resource_estimate.memory_mb} MB RAM · {selectedTask.resource_estimate.estimated_execution_ms} ms</span><small>{selectedTask.resource_estimate.method} · {selectedTask.resource_estimate.calibration_status}</small>{selectedTask.input_observation && <small>Input: {selectedTask.input_observation.parameter} {selectedTask.input_observation.value} {selectedTask.input_observation.unit} · {selectedTask.input_observation.source} · {formatTimestamp(selectedTask.input_observation.timestamp_utc)}</small>}</div>}
            <div className="real-infra-schedule-fields">
              <label>Algorithm<select value={schedulingAlgorithm} onChange={(event) => setSchedulingAlgorithm(event.target.value as RealSchedulingAlgorithm)}>{ALGORITHMS.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
              {schedulingAlgorithm === 'adaptive' && <label>Adaptive objective<select value={adaptiveObjective} onChange={(event) => setAdaptiveObjective(event.target.value as AdaptiveObjective)}><option value="balanced">Balanced</option><option value="latency">Latency</option><option value="resource_utilization">Resource utilization</option></select></label>}
              <label>Required disk (MB)<input type="number" min="0" step="any" value={requiredDiskMb} onChange={(event) => setRequiredDiskMb(event.target.value)} /></label>
              <label>Network payload (MB)<input type="number" min="0" step="any" value={networkPayloadMb} onChange={(event) => setNetworkPayloadMb(event.target.value)} /></label>
              <label>Deadline (seconds, optional)<input type="number" min="0" step="any" value={deadlineSeconds} onChange={(event) => setDeadlineSeconds(event.target.value)} /></label>
            </div>
            <button type="button" className="control-button control-button--primary" onClick={() => void scheduleTask()} disabled={refreshing || !selectedTask || selectedTask.status !== 'created'}>{refreshing ? 'Scheduling…' : 'Evaluate and schedule'}</button>
            <p className="real-infra-note">The UI submits task requirements to the existing Real-World scheduler. It does not relax freshness, availability, resource, deadline, bandwidth, or verified-link eligibility checks.</p>
          </div>
        )}
      </section>

      <section className="panel real-infra-panel">
        <div className="real-infra-panel-heading"><div><span className="section-label">RECORDED PLACEMENT DECISIONS</span><h2>Scheduling history</h2></div><span className="real-infra-muted">{decisions.length} records loaded</span></div>
        {decisions.length === 0 ? <EmptyState title="No scheduling decisions recorded" description="Real-World decisions will appear here after the scheduler records them." /> : (
          <div className="real-infra-table-scroll"><table className="real-infra-table real-infra-scheduling-table"><thead><tr><th>Decision / time</th><th>Task / requirements</th><th>Result</th><th>Policy</th><th>Eligibility</th><th>Explanation</th></tr></thead><tbody>
            {decisions.map((decision) => <tr key={decision.decision_id} className={selectedDecisionId === decision.decision_id ? 'real-infra-row-selected' : undefined} onClick={() => setSelectedDecisionId(decision.decision_id)}><td>#{decision.decision_id}<small>{formatTimestamp(decision.created_at)}</small></td><td>{decision.task_id}<small>{decision.requirements.cpu_cores} CPU · {decision.requirements.memory_mb} MB RAM · {decision.requirements.disk_mb} MB disk · {decision.requirements.network_payload_mb} MB network</small></td><td><StatusBadge tone={decision.status === 'scheduled' ? 'success' : 'danger'}>{decision.status.toUpperCase()}</StatusBadge><small>{decision.selected_node_id ?? 'No selected node'}</small></td><td>{decision.algorithm}<small>Requested: {decision.requirements.requested_algorithm ?? decision.algorithm}</small></td><td>{decision.candidates.length} eligible · {Object.keys(decision.excluded_nodes).length} excluded</td><td>{decision.explanation}</td></tr>)}
          </tbody></table></div>
        )}
      </section>

      {selectedDecision && <section className="panel real-infra-detail-panel">
        <div className="real-infra-panel-heading"><div><span className="section-label">DECISION INSPECTOR · #{selectedDecision.decision_id}</span><h2>{selectedDecision.status === 'scheduled' ? `Selected ${selectedDecision.selected_node_id}` : 'No eligible node'}</h2><p>{selectedDecision.task_id} · {formatTimestamp(selectedDecision.created_at)} · {selectedDecision.source_mode}</p></div><StatusBadge tone={selectedDecision.status === 'scheduled' ? 'success' : 'danger'}>{selectedDecision.status.toUpperCase()}</StatusBadge></div>
        <p>{selectedDecision.explanation}</p>
        <div className="real-infra-decision-grid">
          <div><h3>Eligible candidates</h3>{selectedDecision.candidates.length ? selectedDecision.candidates.map((candidate, index) => <details key={String(candidate.node_id ?? index)}><summary>{String(candidate.node_id ?? 'Unknown node')}</summary><pre>{JSON.stringify(candidate, null, 2)}</pre></details>) : <p className="real-infra-muted">No candidates were recorded.</p>}</div>
          <div><h3>Excluded nodes</h3>{Object.keys(selectedDecision.excluded_nodes).length ? Object.entries(selectedDecision.excluded_nodes).map(([id, reason]) => <p className="real-infra-exclusion" key={id}><strong>{id}</strong><span>{reason}</span></p>) : <p className="real-infra-muted">No exclusions were recorded.</p>}</div>
          <div><h3>Input telemetry evidence</h3>{selectedDecision.input_metrics.length ? selectedDecision.input_metrics.map((metric, index) => <details key={String(metric.node_id ?? index)}><summary>{String(metric.name ?? metric.node_id ?? `Node ${index + 1}`)} · {String(metric.telemetry_status ?? 'status unknown')}</summary><pre>{JSON.stringify(metric, null, 2)}</pre></details>) : <p className="real-infra-muted">No input metrics were recorded.</p>}</div>
        </div>
        <p className="real-infra-note">Algorithm rationale and exclusions above are the actual persisted decision and input metrics; the interface does not recompute or reinterpret placement.</p>
      </section>}
    </>
  )

  const renderTopology = () => (
    <>
      <section className="real-infra-topology-legend">
        <span><i className="real-infra-legend-dot real-infra-legend-dot--source" /> Probe source (only if configured)</span>
        <span><i className="real-infra-legend-line" /> Verified measured link</span>
        <span><i className="real-infra-legend-line real-infra-legend-line--stale" /> Stale measurement</span>
        <span>Unknown probe targets are listed separately, not drawn as links.</span>
      </section>
      {nodes.length === 0 ? <EmptyState title="No physical topology data" description="No Real-World compute nodes were returned. Simulated nodes are never included in this view." /> : (
        <div className="real-infra-topology-layout">
          <section className="panel real-infra-topology-panel">
            <ReactFlowProvider>
              <PhysicalTopologyCanvas
                graphNodes={graphNodes}
                graphEdges={graphEdges}
                onNodeSelect={(id) => { setSelectedTopologyNodeId(id); setSelectedTopologyLinkId(null) }}
                onLinkSelect={(id) => { setSelectedTopologyLinkId(id); setSelectedTopologyNodeId(null) }}
                onAutoLayout={() => setTopologyLayout((layout) => layout === 'horizontal' ? 'grid' : 'horizontal')}
              />
            </ReactFlowProvider>
          </section>
          <aside className="panel real-infra-topology-inspector">
            {selectedTopologyNode ? <>
              <span className="section-label">PHYSICAL NODE</span>
              <h2>{selectedTopologyNode.name}</h2>
              <p>{selectedTopologyNode.node_id} · {selectedTopologyNode.node_type}</p>
              <p>Worker: {workerByNode.get(selectedTopologyNode.node_id)?.worker_id ?? 'Not registered'}</p>
              <p>Worker status: {workerByNode.get(selectedTopologyNode.node_id)?.status ?? 'Unknown'}</p>
              <p>Telemetry: {selectedTopologyNode.telemetry_status}</p>
              <p>CPU: {selectedTopologyNode.cpu_utilization_percent == null ? 'Unavailable' : `${selectedTopologyNode.cpu_utilization_percent.toFixed(1)}%`}</p>
              <p>RAM: {selectedTopologyNode.memory_utilization_percent == null ? 'Unavailable' : `${selectedTopologyNode.memory_utilization_percent.toFixed(1)}%`}</p>
              <p>Storage: {selectedTopologyNode.disk_utilization_percent == null ? 'Unavailable' : `${selectedTopologyNode.disk_utilization_percent.toFixed(1)}%`}</p>
              <p>Source: {selectedTopologyNode.metrics_provenance}</p>
            </> : selectedTopologyLink ? <>
              <span className="section-label">MEASURED LINK</span>
              <h2>{selectedTopologyLink.source_name} → {selectedTopologyLink.destination_name}</h2>
              <StatusBadge tone={selectedTopologyLink.telemetry_status === 'LIVE' ? 'success' : selectedTopologyLink.telemetry_status === 'STALE' ? 'warning' : 'danger'}>{selectedTopologyLink.telemetry_status}</StatusBadge>
              <p>Latency: {selectedTopologyLink.latency_ms == null ? 'Unavailable' : `${selectedTopologyLink.latency_ms} ms`}</p>
              <p>Packet loss: {selectedTopologyLink.packet_loss_percent == null ? 'Unavailable' : `${selectedTopologyLink.packet_loss_percent}%`}</p>
              <p>Bandwidth: {selectedTopologyLink.bandwidth_mbps == null ? 'Unavailable' : `${selectedTopologyLink.bandwidth_mbps} Mbps`}</p>
              <p>Measured: {selectedTopologyLink.timestamp_utc ? formatTimestamp(selectedTopologyLink.timestamp_utc) : 'Unknown'}</p>
              <p>Provenance: {selectedTopologyLink.provenance ?? 'Unknown'}</p>
            </> : <EmptyState icon="ads_click" title="Select a node or link" description="The graph contains physical nodes and measured links only." />}
          </aside>
        </div>
      )}
      <section className="panel real-infra-panel">
        <div className="real-infra-panel-heading"><div><span className="section-label">UNVERIFIED TARGETS</span><h2>Unknown connections</h2></div><StatusBadge tone="warning">{unknownProbeTargets.length} UNKNOWN</StatusBadge></div>
        {unknownProbeTargets.length === 0 ? <p className="real-infra-muted">No unknown probe targets were returned.</p> : <div className="real-infra-table-scroll"><table className="real-infra-table"><thead><tr><th>Probe source</th><th>Target</th><th>Status</th><th>Measurement</th></tr></thead><tbody>{unknownProbeTargets.map((link) => <tr key={topologyLinkId(link)} onClick={() => { setSelectedTopologyLinkId(topologyLinkId(link)); setSelectedTopologyNodeId(null) }} tabIndex={0} onKeyDown={(event) => { if (event.key === 'Enter') { setSelectedTopologyLinkId(topologyLinkId(link)); setSelectedTopologyNodeId(null) } }}><td>{link.source_name}</td><td>{link.destination_name}</td><td><StatusBadge tone="warning">UNKNOWN · NOT DRAWN</StatusBadge></td><td>No verified measurement returned.</td></tr>)}</tbody></table></div>}
      </section>
      <p className="real-infra-note">Solid lines represent measured probe records returned by the Real-World network API. Registration alone does not create a connection. Unknown targets are not rendered as physical links.</p>
    </>
  )

  const loadOlderHistory = async () => {
    setRefreshing(true)
    setLoadError(null)
    try {
      const [executionResult, decisionResult] = await Promise.all([
        getRealExecutions(100, executions.length),
        getRealSchedulingDecisions(100, decisions.length),
      ])
      setExecutions((current) => [...current, ...executionResult.executions.filter((item) => !current.some((existing) => existing.task_id === item.task_id))])
      setDecisions((current) => [...current, ...decisionResult.decisions.filter((item) => !current.some((existing) => existing.decision_id === item.decision_id))])
      setHasMoreExecutions(executionResult.executions.length === 100)
      setHasMoreDecisions(decisionResult.decisions.length === 100)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : 'Older monitoring history could not be loaded.')
    } finally {
      setRefreshing(false)
    }
  }

  const renderHistory = () => {
    const inRange = (timestamp: string | null | undefined) => {
      if (!timestamp) return false
      const time = new Date(timestamp).getTime()
      if (!Number.isFinite(time)) return false
      if (historyFrom && time < new Date(`${historyFrom}T00:00:00`).getTime()) return false
      if (historyTo && time > new Date(`${historyTo}T23:59:59.999`).getTime()) return false
      return true
    }
    const filteredDecisions = decisions.filter((decision) => inRange(decision.created_at))
    const filteredExecutions = executions.filter((execution) => inRange(execution.created_at))
    const filteredInterfaces = interfaces.filter((entry) => inRange(entry.sampled_at))
    const filteredLinks = links.filter((link) => inRange(link.timestamp_utc) || inRange(link.bandwidth_timestamp_utc))
    const trendNodeIds = historyNodeId === 'all'
      ? [...new Set(filteredHistoryPoints.map((point) => point.nodeId))]
      : [historyNodeId]
    return <>
      <section className="real-infra-history-filters">
        <label>From<input type="date" value={historyFrom} onChange={(event) => setHistoryFrom(event.target.value)} /></label>
        <label>To<input type="date" value={historyTo} onChange={(event) => setHistoryTo(event.target.value)} /></label>
        <label>Node<select value={historyNodeId} onChange={(event) => setHistoryNodeId(event.target.value)}><option value="all">All physical nodes</option>{nodes.map((node) => <option value={node.node_id} key={node.node_id}>{node.name}</option>)}</select></label>
      </section>
      <section className="panel real-infra-panel">
        <div className="real-infra-panel-heading"><div><span className="section-label">RESOURCE SAMPLES</span><h2>CPU, RAM and storage trends</h2></div><span className="real-infra-muted">{filteredHistoryPoints.length} recorded samples</span></div>
        <p className="real-infra-note">Points are actual node telemetry snapshots, worker reports, scheduling input metrics, and execution resource observations. Missing series remain gaps. No samples are generated.</p>
        {trendNodeIds.length ? trendNodeIds.map((nodeId) => <div className="real-infra-node-trend" key={nodeId}><strong>{nodeById.get(nodeId)?.name ?? nodeId}</strong><MetricTrend points={filteredHistoryPoints.filter((point) => point.nodeId === nodeId)} /></div>) : <EmptyState title="No resource samples in range" description="No actual resource samples match the selected date and node filters." />}
        <div className="real-infra-table-scroll"><table className="real-infra-table"><thead><tr><th>Timestamp</th><th>Node</th><th>CPU</th><th>RAM</th><th>Storage</th><th>Recorded source</th></tr></thead><tbody>
          {filteredHistoryPoints.map((point, index) => <tr key={`${point.nodeId}-${point.timestamp}-${index}`}><td>{formatTimestamp(point.timestamp)}</td><td>{point.nodeName}<small>{point.nodeId}</small></td><td>{formatPercent(point.cpu)}</td><td>{formatPercent(point.ram)}</td><td>{formatPercent(point.storage)}</td><td>{point.source}</td></tr>)}
          {filteredHistoryPoints.length === 0 && <tr><td colSpan={6}>No resource samples match the selected date range.</td></tr>}
        </tbody></table></div>
      </section>
      <section className="real-infra-history-columns">
        <section className="panel real-infra-panel">
          <div className="real-infra-panel-heading"><div><span className="section-label">NETWORK INTERFACES</span><h2>Latest stored interface samples</h2></div></div>
          {filteredInterfaces.length ? <div className="real-infra-table-scroll"><table className="real-infra-table"><thead><tr><th>Sampled</th><th>Node / interface</th><th>RX / TX rate</th><th>Counters</th><th>Source / status</th></tr></thead><tbody>{filteredInterfaces.map((entry) => <tr key={`${entry.node_id}-${entry.interface}`}><td>{entry.sampled_at ? formatTimestamp(entry.sampled_at) : 'Unknown'}</td><td>{entry.node_name}<small>{entry.interface}</small></td><td>{entry.bytes_received_per_second == null ? 'Unavailable' : `${formatBytes(entry.bytes_received_per_second)}/s`} / {entry.bytes_sent_per_second == null ? 'Unavailable' : `${formatBytes(entry.bytes_sent_per_second)}/s`}</td><td>{entry.bytes_received == null ? 'Unavailable' : formatBytes(entry.bytes_received)} RX · {entry.bytes_sent == null ? 'Unavailable' : formatBytes(entry.bytes_sent)} TX</td><td>{entry.provenance} · {entry.telemetry_status}</td></tr>)}</tbody></table></div> : <p className="real-infra-muted">No interface record matches this range.</p>}
        </section>
        <section className="panel real-infra-panel">
          <div className="real-infra-panel-heading"><div><span className="section-label">NETWORK PROBES</span><h2>Latest stored link measurements</h2></div></div>
          {filteredLinks.length ? <div className="real-infra-table-scroll"><table className="real-infra-table"><thead><tr><th>Measured</th><th>Link</th><th>Latency / loss</th><th>Bandwidth</th><th>Status / source</th></tr></thead><tbody>{filteredLinks.map((link) => <tr key={topologyLinkId(link)}><td>{link.timestamp_utc ? formatTimestamp(link.timestamp_utc) : link.bandwidth_timestamp_utc ? formatTimestamp(link.bandwidth_timestamp_utc) : 'Unknown'}</td><td>{link.source_name} → {link.destination_name}</td><td>{link.latency_ms == null ? 'Unavailable' : `${link.latency_ms} ms`} / {link.packet_loss_percent == null ? 'Unavailable' : `${link.packet_loss_percent}%`}</td><td>{link.bandwidth_mbps == null ? 'Unavailable' : `${link.bandwidth_mbps} Mbps`}</td><td>{link.telemetry_status} · {link.provenance ?? link.bandwidth_provenance ?? 'Unknown'}</td></tr>)}</tbody></table></div> : <p className="real-infra-muted">No network measurement matches this range.</p>}
        </section>
      </section>
      <section className="real-infra-history-columns">
        <section className="panel real-infra-panel">
          <div className="real-infra-panel-heading"><div><span className="section-label">SCHEDULING HISTORY</span><h2>Recorded decisions</h2></div><span>{filteredDecisions.length}</span></div>
          {filteredDecisions.length ? <div className="real-infra-table-scroll"><table className="real-infra-table"><thead><tr><th>Timestamp</th><th>Task</th><th>Selected node</th><th>Algorithm / outcome</th></tr></thead><tbody>{filteredDecisions.map((decision) => <tr key={decision.decision_id}><td>{formatTimestamp(decision.created_at)}</td><td>{decision.task_id}</td><td>{decision.selected_node_id ?? 'No eligible node'}</td><td>{decision.algorithm} · {decision.status}</td></tr>)}</tbody></table></div> : <p className="real-infra-muted">No decisions match this date range.</p>}
        </section>
        <section className="panel real-infra-panel">
          <div className="real-infra-panel-heading"><div><span className="section-label">EXECUTION HISTORY</span><h2>Physical worker execution records</h2></div><span>{filteredExecutions.length}</span></div>
          {filteredExecutions.length ? <div className="real-infra-table-scroll"><table className="real-infra-table"><thead><tr><th>Created</th><th>Task</th><th>Worker / node</th><th>Status</th><th>Duration</th></tr></thead><tbody>{filteredExecutions.map((execution) => <tr key={execution.task_id}><td>{formatTimestamp(execution.created_at)}</td><td>{execution.task_id}</td><td>{execution.selected_worker_id}<small>{execution.selected_node_name ?? execution.selected_node_id}</small></td><td>{execution.status}</td><td>{execution.duration_ms == null ? 'Unavailable' : `${execution.duration_ms} ms`}</td></tr>)}</tbody></table></div> : <p className="real-infra-muted">No executions match this date range.</p>}
        </section>
      </section>
      {(hasMoreDecisions || hasMoreExecutions) && <button type="button" className="control-button control-button--secondary" onClick={() => void loadOlderHistory()} disabled={refreshing}>{refreshing ? 'Loading…' : 'Load older records'}</button>}
      <p className="real-infra-note">History availability is limited by existing storage: worker/node telemetry and interface samples retain current state, and the network endpoint returns latest link records. Full time-series history is not available from current APIs.</p>
    </>
  }

  const placeholder = <section className="panel real-infra-panel"><EmptyState icon="monitor_heart" title={`${view.label} is being connected to live data`} description="This workspace uses existing Real-World APIs. Missing or stale measurements remain explicitly unavailable." /></section>

  return (
    <div className="dashboard-content real-infrastructure-workspace">
      <section className="workspace-heading real-infra-heading">
        <div>
          <span className="section-label">REAL-WORLD INFRASTRUCTURE</span>
          <h1>{view.label}</h1>
          <p>{view.description}</p>
        </div>
        <StatusBadge tone="info">PHYSICAL DATA · READ-ONLY MONITORING</StatusBadge>
      </section>

      <nav className="real-infra-tabs" aria-label="Real-World Infrastructure views">
        {VIEWS.map((item) => (
          <button
            type="button"
            className={item.label === view.label ? 'real-infra-tab real-infra-tab--active' : 'real-infra-tab'}
            key={item.label}
            aria-current={item.label === view.label ? 'page' : undefined}
            onClick={() => onNavigate(item.label)}
          >
            {item.label}
          </button>
        ))}
      </nav>

      {loadError && <ErrorState title="Some infrastructure data is unavailable" message={loadError} />}
      {loading ? <LoadingState label="Loading physical infrastructure…" /> : (
        <>
          {view.label === 'Live Overview' && renderOverview()}
          {view.label === 'Physical Workers' && renderWorkers()}
          {view.label === 'Network Monitoring' && renderNetwork()}
          {view.label === 'Real-World Scheduling' && renderScheduling()}
          {view.label === 'Infrastructure Topology' && renderTopology()}
          {view.label === 'Monitoring History' && renderHistory()}
          {!['Live Overview', 'Physical Workers', 'Network Monitoring', 'Real-World Scheduling', 'Infrastructure Topology', 'Monitoring History'].includes(view.label) && placeholder}
        </>
      )}
    </div>
  )
}

function formatBytes(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return 'Unavailable'
  if (value < 1024) return `${value.toLocaleString()} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let scaled = value
  let index = -1
  do {
    scaled /= 1024
    index += 1
  } while (scaled >= 1024 && index < units.length - 1)
  return `${scaled.toLocaleString(undefined, { maximumFractionDigits: 1 })} ${units[index]}`
}

function formatTimestamp(value: string): string {
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString()
}

function formatAge(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return 'Unknown'
  return seconds < 60 ? `${Math.floor(seconds)}s ago` : `${Math.floor(seconds / 60)}m ago`
}

function topologyLinkId(link: RealNetworkLink): string {
  return `${link.source_node_id}::${link.destination_node_id}`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function numericField(record: Record<string, unknown>, key: string): number | null {
  const value = record[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function formatPercent(value: number | null): string {
  return value == null ? 'Unavailable' : `${value.toFixed(1)}%`
}

function mergeByKey<T, K extends string | number>(
  latest: T[],
  existing: T[],
  key: (item: T) => K,
): T[] {
  const latestKeys = new Set(latest.map(key))
  return [...latest, ...existing.filter((item) => !latestKeys.has(key(item)))]
}
