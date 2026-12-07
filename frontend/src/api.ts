export type Algorithm =
  | 'round_robin'
  | 'weighted_round_robin'
  | 'least_loaded'
  | 'adaptive_fog_cloud'
  | 'fuzzy_logic'
  | 'topsis'
  | 'ant_colony'
  | 'particle_swarm'
export type Workload = 'light' | 'normal' | 'heavy' | 'extreme' | 'manual'
export type SimulationState = 'idle' | 'running' | 'paused' | 'reset'
export type TaskStatus =
  | 'pending'
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'rejected'
export type BenchmarkStatus = 'running' | 'completed' | 'failed' | 'cancelled'
export type OperatingMode = 'demo' | 'real'

export interface ModeResponse {
  mode: OperatingMode
  status: 'active'
}

export interface ModeStatusResponse extends ModeResponse {
  local_trust_mode: boolean
  provider: string
  integrations: Record<string, string>
  errors?: Record<string, string>
  last_ingested_at?: string | null
  last_metrics_refresh_at?: string | null
  freshness_threshold_seconds?: number
}

export interface RealComputeNode {
  node_id: string
  name: string
  node_type: 'physical' | 'cloud'
  node_exporter_instance: string
  cadvisor_instance: string | null
  exporter_type: 'node_exporter' | 'windows_exporter'
  metrics_provider: 'prometheus' | 'windows_psutil'
  metrics_provenance: string
  source_mode: 'real'
  telemetry_status: 'LIVE' | 'STALE' | 'OFFLINE' | 'UNKNOWN'
  last_successful_collection_at: string | null
  freshness_threshold_seconds: number
  telemetry_warnings: string[]
  node_available: boolean | null
  cadvisor_available: boolean | null
  cpu_utilization_percent: number | null
  cpu_cores: number | null
  memory_total_bytes: number | null
  memory_available_bytes: number | null
  memory_used_bytes: number | null
  memory_utilization_percent: number | null
  disk_total_bytes: number | null
  disk_available_bytes: number | null
  disk_used_bytes: number | null
  disk_utilization_percent: number | null
  network_receive_bytes_per_second: number | null
  network_transmit_bytes_per_second: number | null
  container_cpu_cores: number | null
  container_memory_bytes: number | null
  container_count: number | null
  sampled_at: string | null
  refreshed_at: string | null
}

export interface RealComputeNodesResponse {
  source_mode: 'real'
  nodes: RealComputeNode[]
}

export interface RealNetworkLink {
  source_node_id: string
  source_name: string
  destination_node_id: string
  destination_name: string
  latency_ms: number | null
  packet_loss_percent: number | null
  bandwidth_mbps: number | null
  timestamp_utc: string | null
  bandwidth_timestamp_utc?: string | null
  provenance: string | null
  bandwidth_provenance?: string | null
  telemetry_status: 'LIVE' | 'STALE' | 'OFFLINE' | 'UNKNOWN'
  freshness_threshold_seconds: number
  source_mode: 'real'
}

export interface RealNetworkLinksResponse {
  source_mode: 'real'
  probe_source_node_id: string | null
  freshness_threshold_seconds: number
  links: RealNetworkLink[]
}

export interface RealNetworkInterface {
  node_id: string
  node_name: string
  interface: string
  bytes_received?: number
  bytes_sent?: number
  bytes_received_per_second: number | null
  bytes_sent_per_second: number | null
  sampled_at: string | null
  provenance: string
  telemetry_status: 'LIVE' | 'STALE' | 'OFFLINE' | 'UNKNOWN'
  source_mode: 'real'
}

export interface RealNetworkInterfacesResponse {
  source_mode: 'real'
  provenance: 'psutil' | 'windows_psutil' | 'prometheus'
  interfaces: RealNetworkInterface[]
}

export interface RealMeasurement {
  measurement_id: number
  sensor_id: string
  source: 'openaq' | 'mqtt'
  source_sensor_id: string
  station_id: string
  station_name: string
  region: string | null
  latitude: number
  longitude: number
  parameter: string
  value: number
  unit: string
  timestamp_utc: string
  source_timestamp: string
  ingested_at: string
  source_mode: 'real'
}

export interface RealMeasurementsResponse {
  source_mode: 'real'
  measurements: RealMeasurement[]
  total: number
  limit: number
  offset: number
}

export interface RealTask {
  task_id: string
  source_sensor_id: string
  source_mode: 'real'
  task_type: string
  input_measurement_id: number
  resource_estimate: {
    cpu_cores: number
    memory_mb: number
    estimated_execution_ms: number
    method: string
    calibration_status: string
  }
  status: string
  assigned_node_id?: string | null
  scheduling_decision_id?: number
  input_observation?: {
    parameter: string
    value: number
    unit: string
    timestamp_utc: string
    sensor_id: string
    station_id: string
    station_name: string
    latitude: number
    longitude: number
    source: 'openaq' | 'mqtt'
  }
}

export interface RealSchedulingDecision {
  decision_id: number
  task_id: string
  algorithm: Algorithm
  selected_node_id: string | null
  status: 'scheduled' | 'rejected'
  explanation: string
  requirements: {
    cpu_cores: number
    memory_mb: number
    disk_mb: number
    network_payload_mb: number
    deadline_seconds: number | null
    resource_profile_provenance: string | null
    calibration_status: string | null
  }
  input_metrics: Array<Record<string, unknown>>
  excluded_nodes: Record<string, string>
  candidates: Array<Record<string, unknown>>
  created_at: string
  source_mode: 'real'
}

export interface RealWorker {
  worker_id: string
  node_id: string
  node_name?: string
  operating_system: 'Windows' | 'Linux'
  registered_at: string
  heartbeat_at: string
  heartbeat_age_seconds?: number
  heartbeat_timeout_seconds?: number
  status?: 'ONLINE' | 'OFFLINE'
  resources: {
    cpu_count: number
    cpu_percent: number
    memory_total_bytes: number
    memory_available_bytes: number
    sampled_at: string
  }
}

export type RealExecutionStatus =
  | 'QUEUED'
  | 'DISPATCHED'
  | 'RUNNING'
  | 'COMPLETED'
  | 'FAILED'
  | 'TIMED_OUT'
  | 'CANCELLED'

export interface RealTaskExecution {
  task_id: string
  source_mode: 'real'
  decision_id: number
  selected_node_id: string
  selected_node_name?: string
  selected_worker_id: string
  worker_operating_system?: 'Windows' | 'Linux'
  algorithm: Algorithm
  status: RealExecutionStatus
  attempt_count: number
  retry_limit: number
  timeout_seconds: number
  created_at: string
  dispatched_at: string | null
  started_at: string | null
  completed_at: string | null
  duration_ms: number | null
  result: unknown
  failure_reason: string | null
  resource_observations: Array<Record<string, unknown>>
  provenance: Record<string, unknown>
  updated_at: string
}

export type BenchmarkAlgorithm =
  | 'round_robin'
  | 'weighted_round_robin'
  | 'least_loaded'
  | 'min_min'
  | 'adaptive_fog_cloud'
  | 'fuzzy_logic'
  | 'topsis'
  | 'ant_colony'
  | 'particle_swarm'

export interface BenchmarkConfiguration {
  duration_seconds: number
  workload: Workload
  manual_tasks_per_minute?: number | null
  task_count: number
  algorithm_order: BenchmarkAlgorithm[]
  repeats?: number
  task_requirements?: {
    cpu_demand?: number
    data_size_mb?: number
    priority?: number
    deadline_seconds?: number
  }
  adaptive_weights: Record<string, number>
  failure_model?: {
    name: string
    mean_node_uptime_seconds: number
    mean_node_repair_seconds: number
    seed: number
  }
  min_min_batch_seconds: number
  workload_generator: string
  node_configs: Array<{
    id: string
    name: string
    node_type: 'fog' | 'cloud'
    processing_capacity: number
    processing_rate: number
    network_latency_ms: number
    online: boolean
  }>
}

export interface BenchmarkTaskOutcome {
  task_id: string
  source_sensor_id: string
  assigned_node_id: string | null
  status: TaskStatus
  arrival_clock: number
  completion_clock: number | null
  actual_response_time_ms: number | null
  deadline_seconds: number | null
  allocation_explanation: string
}

export interface BenchmarkResult {
  source_mode?: 'demo'
  provenance?: 'SIMULATED'
  run_index?: number
  algorithm: BenchmarkAlgorithm
  algorithm_label: string
  duration_seconds: number
  task_count: number
  completed_count: number
  failed_count: number
  success_rate_percent?: number | null
  failure_rate_percent?: number | null
  deadline_misses: number
  average_response_time_ms: number | null
  median_response_time_ms: number | null
  minimum_response_time_ms?: number | null
  maximum_response_time_ms?: number | null
  throughput_tasks_per_second: number
  average_node_utilization_percent: number | null
  load_imbalance_percent: number | null
  cloud_offloading_rate_percent: number | null
  makespan_seconds: number | null
  scheduling_overhead_ms?: number | null
  average_network_latency_ms?: number | null
  packet_loss_percent?: number | null
  bandwidth_mbps?: number | null
  node_task_counts?: Record<string, number>
  node_utilization_percent: Record<string, number | null>
  task_outcomes: BenchmarkTaskOutcome[]
}

export interface BenchmarkRecord {
  benchmark_id: string
  status: BenchmarkStatus
  duration_seconds: number
  workload: Workload
  configuration: BenchmarkConfiguration
  current_algorithm: BenchmarkAlgorithm | null
  completed_experiments: number
  progress_percent: number
  simulated_seconds: number
  elapsed_seconds: number
  result_count: number
  error: string | null
  created_at: string
  updated_at: string
}

export interface BenchmarkResultsResponse {
  benchmark_id: string
  configuration: BenchmarkConfiguration
  results: BenchmarkResult[]
}

export interface RealBenchmarkResult {
  algorithm: Algorithm
  algorithm_label: string
  execution_count: number
  completed_count: number
  failed_count: number
  timed_out_count: number
  cancelled_count: number
  success_rate_percent: number
  average_execution_time_ms: number | null
  minimum_execution_time_ms: number | null
  maximum_execution_time_ms: number | null
  average_cpu_utilization_percent: number | null
  average_memory_utilization_percent: number | null
  scheduling_overhead_ms: number | null
  scheduling_overhead_status: 'NOT_RECORDED'
  average_network_latency_ms: number | null
  average_packet_loss_percent: number | null
  average_bandwidth_mbps: number | null
  network_sample_count: number
  node_task_counts: Record<string, number>
  provenance: string
}

export interface RealBenchmarkExperiment {
  experiment_id: string
  name: string
  source_mode: 'real'
  task_ids: string[]
  created_at: string
  results: RealBenchmarkResult[]
  input_snapshot?: Array<Record<string, unknown>>
}

export interface HealthResponse {
  status: string
}

export interface NodeTelemetry {
  id: string
  name: string
  node_type: 'fog' | 'cloud'
  processing_capacity: number
  processing_rate: number
  network_latency_ms: number
  current_workload: number
  projected_workload: number
  projected_utilization: number
  queue_length: number
  online: boolean
  faulted?: boolean
  active_task_id: string | null
}

export interface TaskRecord {
  task_id: string
  source_sensor_id: string
  task_type: string
  cpu_demand: number
  data_size_mb: number
  priority: number
  deadline_seconds: number | null
  arrival_time: string
  assigned_node_id: string | null
  estimated_network_latency_ms: number | null
  estimated_processing_time_ms: number | null
  estimated_response_time_ms: number | null
  actual_response_time_ms: number | null
  completion_time: string | null
  status: TaskStatus
  allocation_explanation: string
}

export interface NodesResponse {
  nodes: NodeTelemetry[]
}

export interface TasksResponse {
  run_id: string
  tasks: TaskRecord[]
  total: number
  limit: number
  offset: number
}

export interface MetricsResponse {
  run_id: string
  state: SimulationState
  algorithm: Algorithm
  workload: Workload
  manual_tasks_per_minute: number | null
  simulation_clock_seconds: number
  task_count: number
  tasks_completed: number
  tasks_running: number
  tasks_queued: number
  tasks_failed: number
  tasks_rejected: number
  average_response_time_ms: number | null
  task_counts_by_sensor: Record<string, number>
  nodes: NodeTelemetry[]
}

export interface SimulationResponse {
  simulation: {
    run_id: string
    state: SimulationState
    algorithm: Algorithm
    workload: Workload
    manual_tasks_per_minute: number | null
    simulation_clock_seconds: number
  }
}

export interface GenerateTasksResponse {
  run_id: string
  generated: number
  tasks: TaskRecord[]
}

export interface TaskSpecification {
  source_sensor_id: string
  task_type: string
  cpu_demand: number
  data_size_mb: number
  priority: number
  deadline_seconds: number | null
}

export function getModeStatus(
  signal?: AbortSignal,
): Promise<ModeStatusResponse> {
  return request('/api/mode/status', { signal })
}

function operatorHeaders(token: string): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export function setOperatingMode(
  mode: OperatingMode,
  adminToken: string,
): Promise<ModeResponse> {
  return request('/api/mode', {
    method: 'PUT',
    headers: operatorHeaders(adminToken),
    body: JSON.stringify({ mode }),
  })
}

export function getRealMeasurements(
  adminToken: string,
  limit = 100,
  signal?: AbortSignal,
): Promise<RealMeasurementsResponse> {
  const query = new URLSearchParams({ limit: String(limit) })
  return request(`/api/real/sensors/measurements?${query}`, {
    signal,
    headers: operatorHeaders(adminToken),
  })
}

export function getRealNodes(
  adminToken: string,
  signal?: AbortSignal,
): Promise<RealComputeNodesResponse> {
  return request('/api/real/nodes', {
    signal,
    headers: operatorHeaders(adminToken),
  })
}

export function registerRealNode(node: {
  node_id: string
  name: string
  node_type: 'physical' | 'cloud'
  node_exporter_instance: string
  exporter_type: 'node_exporter' | 'windows_exporter'
  cadvisor_instance: string | null
}, adminToken: string): Promise<{ node: RealComputeNode }> {
  return request('/api/real/nodes', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
    body: JSON.stringify(node),
  })
}

export function refreshLocalRealMonitoring(): Promise<{
  node: RealComputeNode
  refreshed_at: string
  warnings: string[]
  probe_source_node_id: string | null
}> {
  return request('/api/real/nodes/local/monitor', {
    method: 'POST',
  })
}

export function removeRealNode(nodeId: string, adminToken: string): Promise<{ removed: boolean }> {
  return request(`/api/real/nodes/${encodeURIComponent(nodeId)}`, {
    method: 'DELETE',
    headers: operatorHeaders(adminToken),
  })
}

export function refreshRealNodeMetrics(adminToken: string): Promise<RealComputeNodesResponse & {
  refreshed_at: string
}> {
  return request('/api/real/nodes/refresh', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
  })
}

export function getRealNetworkLinks(
  adminToken: string,
  signal?: AbortSignal,
): Promise<RealNetworkLinksResponse> {
  return request('/api/real/network/links', {
    signal,
    headers: operatorHeaders(adminToken),
  })
}

export function testRealNetworkLink(input: {
  source_node_id: string
  destination_node_id: string
}, adminToken: string): Promise<{ measurement: RealNetworkLink; source_mode: 'real' }> {
  return request('/api/real/network/links/test', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
    body: JSON.stringify(input),
  })
}

export function runRealBandwidthTest(input: {
  source_node_id: string
  destination_node_id: string
  duration_seconds: number
}, adminToken: string): Promise<{ measurement: RealNetworkLink; source_mode: 'real' }> {
  return request('/api/real/network/bandwidth-test', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
    body: JSON.stringify(input),
  })
}

export function getRealNetworkInterfaces(
  adminToken: string,
  signal?: AbortSignal,
): Promise<RealNetworkInterfacesResponse> {
  return request('/api/real/network/interfaces', {
    signal,
    headers: operatorHeaders(adminToken),
  })
}

export function refreshRealNetworkInterfaces(adminToken: string): Promise<RealNetworkInterfacesResponse> {
  return request('/api/real/network/interfaces/refresh', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
  })
}

export function refreshRealMeasurements(adminToken: string): Promise<{
  refresh: {
    source: string
    fetched: number
    inserted: number
    duplicate_count: number
  }
  measurements: RealMeasurement[]
  total: number
  limit: number
  offset: number
  source_mode: 'real'
}> {
  return request('/api/real/sensors/refresh', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
  })
}

export function generateRealTask(
  measurementId: number,
  operation: string,
  adminToken: string,
): Promise<{ task: RealTask }> {
  return request('/api/real/tasks/generate', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
    body: JSON.stringify({
      measurement_id: measurementId,
      operation,
    }),
  })
}

export function getRealTasks(
  adminToken: string,
  limit = 100,
  offset = 0,
  signal?: AbortSignal,
): Promise<{
  source_mode: 'real'
  tasks: RealTask[]
  limit: number
  offset: number
}> {
  const query = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })
  return request(`/api/real/tasks?${query}`, {
    headers: operatorHeaders(adminToken),
    signal,
  })
}

export function scheduleRealTask(
  taskId: string,
  input: {
    algorithm: Algorithm
    required_disk_mb?: number
    data_size_mb?: number
    deadline_seconds?: number | null
  },
  adminToken: string,
): Promise<{
  decision: RealSchedulingDecision
  execution: RealTaskExecution | null
}> {
  return request(`/api/real/tasks/${encodeURIComponent(taskId)}/schedule`, {
    method: 'POST',
    headers: operatorHeaders(adminToken),
    body: JSON.stringify(input),
  })
}

export function getRealExecutions(
  adminToken: string,
  limit = 100,
  offset = 0,
  signal?: AbortSignal,
): Promise<{
  source_mode: 'real'
  executions: RealTaskExecution[]
  workers: RealWorker[]
  limit: number
  offset: number
}> {
  const query = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })
  return request(`/api/real/executions?${query}`, {
    headers: operatorHeaders(adminToken),
    signal,
  })
}

export function cancelRealExecution(
  taskId: string,
  adminToken: string,
): Promise<{ execution: RealTaskExecution; source_mode: 'real' }> {
  return request(`/api/real/executions/${encodeURIComponent(taskId)}/cancel`, {
    method: 'POST',
    headers: operatorHeaders(adminToken),
  })
}

export function getRealSchedulingDecisions(
  adminToken: string,
  limit = 100,
  offset = 0,
  signal?: AbortSignal,
): Promise<{
  source_mode: 'real'
  decisions: RealSchedulingDecision[]
  limit: number
  offset: number
}> {
  const query = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })
  return request(`/api/real/scheduling/decisions?${query}`, {
    headers: operatorHeaders(adminToken),
    signal,
  })
}

const apiBaseUrl = (
  import.meta.env.PROD
    ? ''
    : import.meta.env.VITE_API_BASE_URL || ''
).replace(/\/+$/, '')

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    ...init,
    headers: {
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...init.headers,
    },
  })

  const body: unknown = await response.json()
  if (!response.ok) {
    const message =
      typeof body === 'object' &&
      body !== null &&
      'error' in body &&
      typeof body.error === 'object' &&
      body.error !== null &&
      'message' in body.error &&
      typeof body.error.message === 'string'
        ? body.error.message
        : `Request failed with status ${response.status}`
    throw new Error(message)
  }

  return body as T
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const health = await request<HealthResponse>('/api/health', { signal })
  if (health.status !== 'ok') {
    throw new Error('The API returned an unexpected health status')
  }
  return health
}

export function getNodes(signal?: AbortSignal): Promise<NodesResponse> {
  return request('/api/nodes', { signal })
}

export function configureFogNodes(fogNodeCount: number): Promise<NodesResponse> {
  return request('/api/nodes/configure', {
    method: 'POST',
    body: JSON.stringify({ fog_node_count: fogNodeCount }),
  })
}

export function getTasks(
  limit = 50,
  offset = 0,
  signal?: AbortSignal,
): Promise<TasksResponse> {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) })
  return request(`/api/tasks?${query}`, { signal })
}

export function getMetrics(signal?: AbortSignal): Promise<MetricsResponse> {
  return request('/api/metrics', { signal })
}

export function generateTasks(
  count = 6,
  signal?: AbortSignal,
): Promise<GenerateTasksResponse> {
  return request('/api/tasks/generate', {
    method: 'POST',
    body: JSON.stringify({ count }),
    signal,
  })
}

export function generateTask(
  task: TaskSpecification,
): Promise<GenerateTasksResponse> {
  return request('/api/tasks/generate', {
    method: 'POST',
    body: JSON.stringify({ tasks: [task] }),
  })
}

export function startSimulation(
  workload: Workload,
  algorithm: Algorithm,
  manualTasksPerMinute?: number,
): Promise<SimulationResponse> {
  return request('/api/simulation/start', {
    method: 'POST',
    body: JSON.stringify({
      workload,
      algorithm,
      ...(workload === 'manual'
        ? { manual_tasks_per_minute: manualTasksPerMinute }
        : {}),
    }),
  })
}

export function pauseSimulation(): Promise<SimulationResponse> {
  return request('/api/simulation/pause', { method: 'POST' })
}

export function resumeSimulation(): Promise<SimulationResponse> {
  return request('/api/simulation/resume', { method: 'POST' })
}

export function resetSimulation(): Promise<SimulationResponse> {
  return request('/api/simulation/reset', { method: 'POST' })
}

export function startBenchmark(
  durationSeconds: number,
  workload: Workload,
  manualTasksPerMinute?: number,
  configuration?: {
    algorithms: BenchmarkAlgorithm[]
    repeats: number
    task_requirements: NonNullable<BenchmarkConfiguration['task_requirements']>
  },
): Promise<{ benchmark: BenchmarkRecord }> {
  return request('/api/benchmarks', {
    method: 'POST',
    body: JSON.stringify({
      duration_seconds: durationSeconds,
      workload,
      ...(workload === 'manual'
        ? { manual_tasks_per_minute: manualTasksPerMinute }
        : {}),
      ...(configuration ?? {}),
    }),
  })
}

export function getBenchmarkCsvUrl(benchmarkId: string): string {
  return `${apiBaseUrl}/api/benchmarks/${encodeURIComponent(benchmarkId)}/results.csv`
}

export async function getRealBenchmarkCsv(
  experimentId: string,
  adminToken: string,
): Promise<Blob> {
  const response = await fetch(
    `${apiBaseUrl}/api/real/benchmarks/${encodeURIComponent(experimentId)}/results.csv`,
    { headers: operatorHeaders(adminToken) },
  )
  if (!response.ok) {
    const body: unknown = await response.json()
    const message =
      typeof body === 'object' &&
      body !== null &&
      'error' in body &&
      typeof body.error === 'object' &&
      body.error !== null &&
      'message' in body.error &&
      typeof body.error.message === 'string'
        ? body.error.message
        : `Request failed with status ${response.status}`
    throw new Error(message)
  }
  return response.blob()
}

export function getRealBenchmarks(
  adminToken: string,
  signal?: AbortSignal,
): Promise<{ source_mode: 'real'; experiments: RealBenchmarkExperiment[] }> {
  return request('/api/real/benchmarks', {
    signal,
    headers: operatorHeaders(adminToken),
  })
}

export function createRealBenchmark(
  name: string,
  taskIds: string[],
  adminToken: string,
): Promise<{ source_mode: 'real'; experiment: RealBenchmarkExperiment }> {
  return request('/api/real/benchmarks', {
    method: 'POST',
    headers: operatorHeaders(adminToken),
    body: JSON.stringify({ name, task_ids: taskIds }),
  })
}

export function getRealBenchmark(
  experimentId: string,
  adminToken: string,
  signal?: AbortSignal,
): Promise<{ source_mode: 'real'; experiment: RealBenchmarkExperiment }> {
  return request(`/api/real/benchmarks/${encodeURIComponent(experimentId)}`, {
    signal,
    headers: operatorHeaders(adminToken),
  })
}

export function getBenchmarks(
  signal?: AbortSignal,
): Promise<{ benchmarks: BenchmarkRecord[] }> {
  return request('/api/benchmarks', { signal })
}

export function getBenchmark(
  benchmarkId: string,
  signal?: AbortSignal,
): Promise<{ benchmark: BenchmarkRecord }> {
  return request(`/api/benchmarks/${encodeURIComponent(benchmarkId)}`, { signal })
}

export function getBenchmarkResults(
  benchmarkId: string,
  signal?: AbortSignal,
): Promise<BenchmarkResultsResponse> {
  return request(
    `/api/benchmarks/${encodeURIComponent(benchmarkId)}/results`,
    { signal },
  )
}

export function cancelBenchmark(
  benchmarkId: string,
): Promise<{ benchmark: BenchmarkRecord }> {
  return request(
    `/api/benchmarks/${encodeURIComponent(benchmarkId)}/cancel`,
    { method: 'POST' },
  )
}
