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
export type VirtualFogEngine = 'python' | 'ifogsim2'
export type AdaptiveObjective = 'balanced' | 'latency' | 'resource_utilization'
export type RealSchedulingAlgorithm = Algorithm | 'adaptive'
export type VirtualFogBenchmarkAlgorithm = Algorithm | 'adaptive'

export interface ModeResponse {
  mode: OperatingMode
  status: 'active'
}

export interface ModeStatusResponse extends ModeResponse {
  provider: string
  integrations: Record<string, string>
  errors?: Record<string, string>
  last_ingested_at?: string | null
  openaq_search_center?: {
    latitude: number
    longitude: number
    radius_meters: number
  } | null
  openaq_last_successful_refresh_at?: string | null
  openaq_last_station_count?: number
  openaq_last_measurement_count?: number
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
  bytes_received?: number | null
  bytes_sent?: number | null
  packets_received?: number | null
  packets_sent?: number | null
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

export type VirtualFogOperation =
  | 'air_quality_classification'
  | 'anomaly_analysis'
  | 'trend_analysis'
  | 'regional_aggregation'
  | 'sensor_data_processing'

export interface VirtualFogNode {
  node_id: string
  name: string
  hardware_profile: 'homogeneous' | 'heterogeneous' | 'edge_cloud'
  experiment_type: 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'
  provenance: 'SIMULATED'
  config: {
    cpu_cores: number
    ram_mb: number
    storage_gb: number
    network_latency_ms: number
    bandwidth_mbps: number
    node_type: 'edge' | 'cloud'
    cpu_utilization_percent: number
    ram_utilization_percent: number
    cpu_available_cores?: number
    ram_available_mb?: number
    storage_used_gb: number
    storage_free_gb?: number
    online: boolean
    availability_percent: number
    failure_probability: number
    recovery_probability: number
    random_seed?: number
    randomized_configuration?: boolean
    metric_provenance?: 'SIMULATED_VIRTUAL_INFRASTRUCTURE'
  }
  created_at: string
  source_mode: 'virtual'
}

export interface VirtualFogTask {
  task_id: string
  measurement_id: number
  operation: VirtualFogOperation
  source_mode: 'virtual'
  provenance: 'SIMULATED'
  experiment_type: 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'
  source_observation: RealMeasurement
  input_observations?: RealMeasurement[]
  input_observation_ids?: number[]
  random_seed?: number | null
  resource_estimate: {
    cpu_cores: number
    memory_mb: number
    storage_mb: number
    network_payload_mb: number
    network_bandwidth_mbps?: number
    estimated_processing_ms?: number
    payload_bytes?: number
    observation_count?: number
    observations_requested_per_task?: number
    resource_profile?: Record<string, unknown>
    method: string
    calibration_status: 'not_calibrated'
    label: string
  }
  synthetic_workload?: {
    label: 'SYNTHETIC'
    profile: string
    task_index: number
    random_seed: number
    feasibility_classification?: 'FEASIBLE' | 'RESOURCE_CONSTRAINED' | 'INFEASIBLE' | 'UNCLASSIFIED'
    limiting_resources?: string[]
    target_infeasible?: boolean
    constraint_dimension?: string
    generation_basis?: string
    calibration_status: 'UNCALIBRATED'
    sensor_observation_included: false
  }
  created_at: string
}

export interface VirtualFogAlgorithm {
  id: Algorithm
  label: string
}

export interface VirtualFogRun {
  engine?: VirtualFogEngine
  algorithm: Algorithm
  algorithm_label: string
  repeat_index: number
  provenance: 'SIMULATED'
  task_count: number
  submitted_task_count?: number
  accepted_task_count?: number
  successful_task_count: number
  completed_task_count?: number
  failed_task_count?: number
  rejected_task_count: number
  pending_task_count?: number
  acceptance_rate_percent?: number | null
  rejection_rate_percent?: number | null
  completion_rate_percent?: number | null
  failure_rate_percent?: number | null
  rejection_reason_counts?: Record<string, number>
  average_scheduling_overhead_ms: number | null
  average_processing_duration_ms?: number | null
  average_simulated_completion_time_ms?: number | null
  measured_wall_duration_ms?: number
  simulated_duration_ms?: number | null
  throughput_tasks_per_second: number | null
  average_cpu_utilization_percent: number | null
  average_ram_utilization_percent: number | null
  average_host_cpu_percent?: number | null
  average_host_memory_percent?: number | null
  node_task_counts: Record<string, number>
  node_cpu_utilization_percent: Record<string, number | null>
  node_ram_utilization_percent: Record<string, number | null>
  timing_provenance?: string
  resource_provenance?: string
  concurrent_tasks?: number
  admission_model?: string
  scheduling_mode?: 'manual' | 'adaptive'
  adaptive_selection?: Record<string, unknown> | null
  fault_history?: Array<Record<string, unknown>>
  placement_source?: string
  simulation_status?: string
  host_java_process_duration_ms?: number | null
  simulated_metrics?: Record<string, number | null>
  metric_availability?: Record<string, {
    available: boolean
    status: 'AVAILABLE' | 'COMPLETE' | 'INCOMPLETE' | 'UNAVAILABLE' | string
    unit?: string | null
    reason?: string | null
    measurement_window?: Record<string, unknown> | null
  }>
  placement_plan?: Array<{
    task_id: string
    selected_node_id: string | null
    selected_device_id: string | null
    scheduling_algorithm: Algorithm
    placement_source: string
    scheduler_accepted: boolean
    scheduler_rejection_reason: string | null
  }>
  native_result?: Record<string, unknown> | null
  errors?: Array<{ code: string; message: string }>
  reservation_history?: Array<{
    event: 'RESERVED' | 'RELEASED'
    reservation_id: string
    task_id: string
    node_id: string
    at: string
    resources: Record<string, number>
    available_before?: Record<string, number | boolean>
    available_after?: Record<string, number | boolean>
  }>
  node_failure_count: number
  node_recovery_count: number
  task_outcomes: Array<{
    task_id: string
    status: 'COMPLETED' | 'REJECTED' | 'FAILED' | 'TIMED_OUT' | 'PENDING' | 'PLANNED' | 'NOT_SIMULATED'
    accepted?: boolean | null
    rejection_reason?: string | null
    rejection_reasons?: string[]
    assigned_node_id: string | null
    selected_node_id?: string | null
    admission_phase?: string | null
    processing_started_at?: string
    processing_completed_at?: string
    processing_duration_ms?: number | null
    scheduling_overhead_ms: number | null
    resource_requirements?: Record<string, number>
    resource_reservation?: {
      reservation_id: string
      resources: Record<string, number>
      reserved_at: string
      available_after_reservation: Record<string, number | boolean>
    }
    resource_release?: {
      event: 'RELEASED'
      reservation_id: string
      task_id: string
      node_id: string
      at: string
      resources: Record<string, number>
      available_after: Record<string, number | boolean>
    }
    excluded_nodes: Record<string, string>
    eligibility_decisions?: Record<string, {
      eligible: boolean
      reason: string
      available_resources_before?: Record<string, number | boolean>
    }>
    source_observation_id: number
    operation: VirtualFogOperation
    result: unknown
    error?: string | null
    input_observation?: {
      source: string
      value: number
      unit: string
      timestamp_utc: string
    }
    sensor_gateway_device_id?: string
    workload_mapping?: Record<string, unknown>
    synthetic_workload?: VirtualFogTask['synthetic_workload'] | null
    simulated_loop_delay_ms?: number | null
    simulated_cpu_execution_ms?: number | null
    host_resource_observations?: Record<string, unknown>
    virtual_node_resource_observations?: Record<string, unknown>
    provenance: 'SIMULATED'
    explanation?: string
  }>
}

export interface VirtualFogAlgorithmSummary {
  engine?: VirtualFogEngine
  algorithm: Algorithm
  algorithm_label: string
  repetition_count: number
  generated_task_count?: number
  task_count: number
  submitted_task_count?: number
  accepted_task_count?: number
  successful_task_count: number
  completed_task_count?: number
  failed_task_count?: number
  rejected_task_count: number
  pending_task_count?: number
  acceptance_rate_percent?: number | null
  rejection_rate_percent?: number | null
  completion_rate_percent?: number | null
  failure_rate_percent?: number | null
  rejection_reason_counts?: Record<string, number>
  success_rate_percent: number | null
  average_scheduling_overhead_ms: number | null
  average_processing_duration_ms?: number | null
  average_simulated_completion_time_ms?: number | null
  average_cpu_utilization_percent: number | null
  average_ram_utilization_percent: number | null
  average_host_cpu_percent?: number | null
  average_host_memory_percent?: number | null
  throughput_tasks_per_second: number | null
  node_failure_count: number
  node_recovery_count: number
  node_task_counts: Record<string, number>
  node_cpu_utilization_percent?: Record<string, number | null>
  node_ram_utilization_percent?: Record<string, number | null>
  load_distribution: Record<string, number>
  provenance: 'SIMULATED'
  admission_model?: string
  placement_source?: string
  workload_calibration?: string
  host_java_process_duration_ms?: number | null
  simulated_metrics?: Record<string, number | null>
  metric_availability?: Record<string, {
    available: boolean
    status: 'AVAILABLE' | 'COMPLETE' | 'INCOMPLETE' | 'UNAVAILABLE' | string
    unit?: string | null
    reason?: string | null
  }>
}

export interface VirtualFogExperiment {
  experiment_id: string
  name: string
  experiment_type: 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'
  status: 'completed' | 'partial' | 'failed'
  engine: VirtualFogEngine
  admission_model?: string | null
  topology?: Record<string, unknown>
  provenance_details?: Record<string, unknown>
  errors?: Array<{
    code: string
    message: string
    algorithm?: Algorithm
    repeat_index?: number
  }>
  source_mode: 'virtual'
  provenance: 'SIMULATED'
  configuration: {
    engine: VirtualFogEngine
    algorithms: Algorithm[]
    scheduling_mode?: 'manual' | 'adaptive'
    candidate_algorithms?: Algorithm[]
    adaptive_objective?: AdaptiveObjective | null
    adaptive_selection?: Record<string, unknown> | null
    prediction?: Record<string, unknown> | null
    fault_injections?: Array<{
      before_task_id: string
      node_id: string
      available: boolean
    }>
    repetitions: number
    processing_repetitions?: number
    concurrent_tasks?: number
    random_seed?: number
    task_ids: string[]
    simulation_timeout_seconds?: number
    ifogsim2_topology_id?: string
    ifogsim2_topology_snapshot?: IFogSim2TopologyConfig
    topology_layout?: IFogSim2Topology['layout']
    ifogsim2_revision?: string
    adapter_revision?: string
    placement_source?: string
    workload_mode?: 'OPENAQ' | 'SYNTHETIC'
    synthetic_profile?: string
    infeasible_task_percentage?: number
    workload_fingerprint?: string
    requirements: Record<string, number>
    failure_probability: number
    recovery_probability: number
    adaptive_weights: Record<string, number>
    virtual_nodes: VirtualFogNode[]
    resource_profile_version?: string
    resource_estimates_are_calibrated: false
    match_policy: string
  }
  source_observations: RealMeasurement[]
  results: {
    algorithms: VirtualFogAlgorithmSummary[]
    runs: VirtualFogRun[]
  }
  started_at: string
  ended_at: string
  created_at: string
}

export interface VirtualFogBenchmarkMetricStats {
  sample_count: number
  mean: number | null
  median: number | null
  minimum: number | null
  maximum: number | null
  standard_deviation: number | null
  confidence_interval_95: [number, number] | null
  unit: string
}

export interface VirtualFogBenchmarkRun {
  run_id: string
  scale_profile_id?: string
  scale_profile?: string
  device_count?: number
  engine_version?: Record<string, unknown> | null
  engine: VirtualFogEngine
  algorithm: VirtualFogBenchmarkAlgorithm
  algorithm_label?: string
  selected_algorithm?: Algorithm | null
  scheduling_mode?: 'manual' | 'adaptive'
  adaptive_objective?: AdaptiveObjective
  adaptive_selection?: Record<string, unknown> | null
  fault_scenario?: 'baseline' | 'fault_injected'
  fault_injections?: Array<Record<string, unknown>>
  fault_history?: Array<Record<string, unknown>>
  repeat_index: number
  random_seed: number
  scheduler_seed?: number
  status: 'completed' | 'partial' | 'failed'
  task_count: number
  accepted_task_count: number | null
  rejected_task_count: number | null
  completed_task_count: number | null
  failed_task_count: number | null
  average_scheduling_overhead_ms?: number | null
  average_processing_duration_ms?: number | null
  measured_wall_duration_ms?: number | null
  host_java_process_duration_ms?: number | null
  simulated_metrics?: Record<string, number | null>
  metric_availability?: Record<string, {
    available: boolean
    status: string
    unit?: string
    source?: string
    reason?: string | null
  }>
  placement_plan_fingerprint?: string | null
  placement_distribution?: Record<string, number>
  placement_plan?: VirtualFogRun['placement_plan']
  topology?: Record<string, unknown> | null
  provenance_details?: Record<string, unknown> | null
  devices_used_count?: number
  scheduling_decision_count?: number
  admission_model?: string
  workload_fingerprint: string
  error?: string | null
  engine_errors?: Array<{ code: string; message: string }>
  task_outcomes?: VirtualFogRun['task_outcomes']
  native_result?: Record<string, unknown> | null
}

export interface VirtualFogBenchmarkSummaryGroup {
  scale_profile_id: string
  scale_profile: string
  configured_task_count: number
  device_count: number
  engine: VirtualFogEngine
  algorithm: VirtualFogBenchmarkAlgorithm
  algorithm_label: string
  scheduling_mode?: 'manual' | 'adaptive'
  adaptive_objective?: AdaptiveObjective | null
  fault_scenario?: 'baseline' | 'fault_injected'
  configured_run_count: number
  successful_run_count: number
  partial_run_count: number
  failed_run_count: number
  valid_run_count: number
  task_count: number | null
  accepted_task_count: number | null
  rejected_task_count: number | null
  completed_task_count: number | null
  failed_task_count: number | null
  pending_task_count?: number | null
  acceptance_rate_percent: number | null
  rejection_rate_percent: number | null
  completion_rate_percent: number | null
  failure_rate_percent?: number | null
  rejection_reason_counts?: Record<string, number>
  placement_distribution: Record<string, number>
  admission_model: string | null
  placement_sources: string[]
  topology_sources: string[]
  workload_calibrations: string[]
  statistics: Record<string, VirtualFogBenchmarkMetricStats>
  metric_availability: Record<string, {
    available: boolean
    status: string
    unit: string
    source: string
    reason: string | null
    sample_count: number
  }>
}

export interface VirtualFogBenchmark {
  benchmark_id: string
  status: 'running' | 'completed' | 'partial' | 'failed'
  configuration: {
    engines: VirtualFogEngine[]
    algorithms: Algorithm[]
    include_adaptive?: boolean
    adaptive_objective?: AdaptiveObjective
    adaptive_candidate_algorithms?: Algorithm[]
    fault_scenarios?: Array<'baseline' | 'fault_injected'>
    fault_injections?: Array<{
      before_task_id: string
      node_id: string
      available: boolean
    }>
    repetitions: number
    random_seed: number
    device_count: number
    task_count: number
    workload_mode?: 'OPENAQ' | 'SYNTHETIC'
    synthetic_profile?: string | null
    infeasible_task_percentage?: number | null
    scale_profiles?: Array<{
      profile_id: string
      name: string
      task_count: number
      device_count: number
      workload_fingerprint: string
      device_configuration_fingerprint: string
    }>
    engine_versions?: Record<string, unknown>
    host_environment?: Record<string, unknown>
    workload_profile: string
    workload_fingerprint: string
    device_configuration_fingerprint: string
    device_configuration_snapshot?: VirtualFogNode[]
    [key: string]: unknown
  }
  summary: {
    algorithm_engine_summaries: VirtualFogBenchmarkSummaryGroup[]
    identical_placement_plans: Array<{
      scale_profile_id?: string
      scale_profile?: string
      engine: VirtualFogEngine
      repeat_index: number
      fault_scenario?: 'baseline' | 'fault_injected'
      placement_plan_fingerprint: string
      algorithms: VirtualFogBenchmarkAlgorithm[]
    }>
    matched_engine_comparisons: Array<{
      scale_profile_id?: string
      scale_profile?: string
      algorithm: VirtualFogBenchmarkAlgorithm
      repeat_index: number
      same_placement_plan: boolean | null
      python_accepted_task_count: number | null
      ifogsim2_accepted_task_count: number | null
      timing_comparison: string
    }>
    run_counts: {
      configured: number
      recorded: number
      successful: number
      partial: number
      failed: number
    }
    limitations: string[]
  }
  total_runs: number
  completed_runs: number
  progress_percent: number
  current_engine: VirtualFogEngine | null
  current_algorithm: VirtualFogBenchmarkAlgorithm | null
  current_repeat_index: number | null
  error: string | null
  started_at: string
  ended_at: string | null
  created_at: string
  updated_at: string
  source_mode: 'virtual'
  provenance: 'SIMULATED'
  runs?: VirtualFogBenchmarkRun[]
  canonical_workload?: VirtualFogTask[]
  source_observations?: RealMeasurement[]
}

export interface RealMonitoringStation {
  station_id: string
  station_name: string
  region: string | null
  latitude: number
  longitude: number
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
    requested_algorithm?: RealSchedulingAlgorithm
    scheduling_mode?: 'manual' | 'adaptive'
    adaptive_objective?: AdaptiveObjective | null
    adaptive_selection?: Record<string, unknown> | null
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

export function setOperatingMode(
  mode: OperatingMode,
): Promise<ModeResponse> {
  return request('/api/mode', {
    method: 'PUT',
    body: JSON.stringify({ mode }),
  })
}

export function getRealMeasurements(
  limit = 100,
  signal?: AbortSignal,
): Promise<RealMeasurementsResponse> {
  const query = new URLSearchParams({ limit: String(limit) })
  return request(`/api/real/sensors/measurements?${query}`, {
    signal,
  })
}

export function getVirtualFogNodes(
  signal?: AbortSignal,
): Promise<{ source_mode: 'virtual'; provenance: 'SIMULATED'; nodes: VirtualFogNode[] }> {
  return request('/api/virtual-fog/nodes', { signal })
}

export function clearVirtualFogNodes(): Promise<{
  source_mode: 'virtual'
  deleted_count: number
}> {
  return request('/api/virtual-fog/nodes', {
    method: 'DELETE',
  })
}

export function generateVirtualFogNodes(configuration: {
  count: number
  hardware_profile: 'homogeneous' | 'heterogeneous' | 'edge_cloud'
  utilization: 'low' | 'variable' | 'high'
  overrides: Partial<VirtualFogNode['config']>
  availability_percent: number
  randomize?: boolean
  random_seed?: number
}): Promise<{ source_mode: 'virtual'; provenance: 'SIMULATED'; random_seed: number; nodes: VirtualFogNode[] }> {
  return request('/api/virtual-fog/nodes/generate', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function regenerateVirtualFogNodes(configuration: {
  node_ids: string[]
  random_seed: number
}): Promise<{ source_mode: 'virtual'; provenance: 'SIMULATED'; random_seed: number; nodes: VirtualFogNode[] }> {
  return request('/api/virtual-fog/nodes/regenerate', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export interface VirtualFogTopology {
  topology_id: string
  name: string
  topology: {
    nodes: VirtualFogNode[]
    links: Array<{
      source: string
      target: string
      bandwidth_mbps: number | null
      latency_ms: number | null
      link_type: string
    }>
  }
  layout: {
    nodes: Record<string, { x: number; y: number }>
    viewport?: { x: number; y: number; zoom: number }
  }
  created_at: string
  updated_at: string
  source_mode: 'virtual'
  engine: 'python'
  provenance: 'SIMULATED'
}

export interface IFogSim2DeviceSpec {
  device_id: string
  device_name: string
  device_type: 'cloud' | 'edge'
  cpu_cores: number
  ram_mb: number
  storage_mb: number
  mips_per_core: number
  uplink_bandwidth: number
  downlink_bandwidth: number
  processing_rate: number
  power_model_parameters: {
    busy_watts: number
    idle_watts: number
  }
}

export interface IFogSim2LinkSpec {
  source_device_id: string
  destination_device_id: string
  bandwidth: number
  latency_ms: number
  link_type: 'parent_child'
}

export interface IFogSim2TopologyConfig {
  devices: IFogSim2DeviceSpec[]
  network_topology: IFogSim2LinkSpec[]
}

export interface IFogSim2Topology {
  topology_id: string
  name: string
  topology: IFogSim2TopologyConfig
  layout: {
    nodes: Record<string, { x: number; y: number }>
    viewport?: { x: number; y: number; zoom: number }
  }
  created_at: string
  updated_at: string
  source_mode: 'virtual'
  engine: 'ifogsim2'
  provenance: 'SIMULATED'
}

export interface IFogSim2Status {
  engine: 'ifogsim2'
  status: 'ready' | 'unavailable'
  revision: string | null
  reason?: string
  placement_source?: string
}

export function getVirtualFogTopologies(): Promise<{
  source_mode: 'virtual'
  engine: 'python'
  provenance: 'SIMULATED'
  topologies: VirtualFogTopology[]
}> {
  return request('/api/virtual-fog/topologies')
}

export function saveVirtualFogTopology(configuration: {
  topology_id?: string
  name: string
  nodes: VirtualFogNode[]
  links: VirtualFogTopology['topology']['links']
  layout: VirtualFogTopology['layout']
}): Promise<{
  source_mode: 'virtual'
  engine: 'python'
  provenance: 'SIMULATED'
  topology: VirtualFogTopology
}> {
  return request('/api/virtual-fog/topologies', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function getVirtualFogTopology(
  topologyId: string,
): Promise<{
  source_mode: 'virtual'
  engine: 'python'
  provenance: 'SIMULATED'
  topology: VirtualFogTopology
}> {
  return request(`/api/virtual-fog/topologies/${encodeURIComponent(topologyId)}`)
}

export function applyVirtualFogTopology(
  topologyId: string,
): Promise<{
  source_mode: 'virtual'
  engine: 'python'
  provenance: 'SIMULATED'
  topology: VirtualFogTopology
  nodes: VirtualFogNode[]
}> {
  return request(`/api/virtual-fog/topologies/${encodeURIComponent(topologyId)}/apply`, {
    method: 'POST',
  })
}

export function deleteVirtualFogTopology(
  topologyId: string,
): Promise<{
  source_mode: 'virtual'
  engine: 'python'
  deleted_count: number
}> {
  return request(`/api/virtual-fog/topologies/${encodeURIComponent(topologyId)}`, {
    method: 'DELETE',
  })
}

export function previewSyntheticVirtualFogWorkload(configuration: {
  count: number
  profile: 'balanced' | 'traffic_monitoring' | 'healthcare_monitoring' | 'industrial_iot'
  random_seed: number
  requirements: Record<string, number>
  selected_node_ids?: string[]
  ifogsim2_topology_id?: string
  infeasible_task_percentage?: number
}): Promise<{
  source_mode: 'virtual'
  provenance: 'SYNTHETIC'
  profile: string
  random_seed: number
  requirements: Record<string, number>
  infeasible_task_percentage: number
  feasibility_counts: Record<string, number>
  workload_fingerprint: string
  tasks: VirtualFogTask[]
}> {
  return request('/api/virtual-fog/workloads/synthetic/preview', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function getIFogSim2Status(
  signal?: AbortSignal,
): Promise<IFogSim2Status> {
  return request('/api/ifogsim2/status', { signal })
}

export function getIFogSim2Topologies(
  signal?: AbortSignal,
): Promise<{ engine: 'ifogsim2'; topologies: IFogSim2Topology[] }> {
  return request('/api/ifogsim2/topologies', { signal })
}

export function saveIFogSim2Topology(configuration: {
  topology_id?: string
  name: string
  devices: IFogSim2DeviceSpec[]
  network_topology: IFogSim2LinkSpec[]
  layout: IFogSim2Topology['layout']
}): Promise<{ engine: 'ifogsim2'; topology: IFogSim2Topology }> {
  return request('/api/ifogsim2/topologies', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function getIFogSim2Topology(
  topologyId: string,
  signal?: AbortSignal,
): Promise<{ engine: 'ifogsim2'; topology: IFogSim2Topology }> {
  return request(`/api/ifogsim2/topologies/${encodeURIComponent(topologyId)}`, {
    signal,
  })
}

export function deleteIFogSim2Topology(topologyId: string): Promise<{
  engine: 'ifogsim2'
  deleted_count: number
}> {
  return request(`/api/ifogsim2/topologies/${encodeURIComponent(topologyId)}`, {
    method: 'DELETE',
  })
}

export function getIFogSim2Tasks(
  signal?: AbortSignal,
  limit = 500,
  offset = 0,
): Promise<{ engine: 'ifogsim2'; tasks: VirtualFogTask[] }> {
  return request(`/api/ifogsim2/tasks?limit=${limit}&offset=${offset}`, { signal })
}

export async function getAllIFogSim2Tasks(
  signal?: AbortSignal,
): Promise<{ engine: 'ifogsim2'; tasks: VirtualFogTask[] }> {
  const limit = 500
  const tasks: VirtualFogTask[] = []
  let offset = 0
  while (true) {
    const page = await getIFogSim2Tasks(signal, limit, offset)
    tasks.push(...page.tasks)
    if (page.tasks.length < limit) return { engine: 'ifogsim2', tasks }
    offset += limit
  }
}

export function runIFogSim2Experiment(configuration: {
  topology_id: string
  algorithms: Algorithm[]
  repetitions: number
  random_seed: number
  concurrent_tasks: number
  simulation_timeout_seconds: number
  requirements: Record<string, number>
  workload_mode: 'openaq' | 'synthetic'
  task_ids?: string[]
  task_count?: number
  synthetic_profile?: 'balanced' | 'traffic_monitoring' | 'healthcare_monitoring' | 'industrial_iot'
  infeasible_task_percentage?: number
}): Promise<{ engine: 'ifogsim2'; experiment: VirtualFogExperiment }> {
  return request('/api/ifogsim2/experiments', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function getIFogSim2Experiments(
  signal?: AbortSignal,
  limit = 100,
  offset = 0,
): Promise<{ engine: 'ifogsim2'; experiments: VirtualFogExperiment[] }> {
  return request(`/api/ifogsim2/experiments?limit=${limit}&offset=${offset}`, { signal })
}

export function getIFogSim2Experiment(
  experimentId: string,
  signal?: AbortSignal,
): Promise<{ engine: 'ifogsim2'; experiment: VirtualFogExperiment }> {
  return request(`/api/ifogsim2/experiments/${encodeURIComponent(experimentId)}`, {
    signal,
  })
}

export function getVirtualFogObservations(
  limit = 500,
  offset = 0,
  signal?: AbortSignal,
): Promise<{
  source_mode: 'virtual'
  provenance: 'REAL_SENSOR_OBSERVATIONS'
  observations: RealMeasurement[]
  total: number
  limit: number
  offset: number
}> {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) })
  return request(`/api/virtual-fog/observations?${query}`, { signal })
}

export function getVirtualFogTasks(
  signal?: AbortSignal,
): Promise<{ source_mode: 'virtual'; tasks: VirtualFogTask[] }> {
  return request('/api/virtual-fog/tasks?limit=500', { signal })
}

export function generateVirtualFogTasks(configuration: {
  count: number
  operations: VirtualFogOperation[]
  measurement_ids?: number[]
  random_seed?: number
  observations_per_task?: number
}): Promise<{
  source_mode: 'virtual'
  provenance: 'SIMULATED'
  tasks: VirtualFogTask[]
  created_count: number
  duplicate_count: number
  random_seed: number | null
}> {
  return request('/api/virtual-fog/tasks/generate', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function clearVirtualFogTasks(): Promise<{
  source_mode: 'virtual'
  deleted_count: number
}> {
  return request('/api/virtual-fog/tasks', {
    method: 'DELETE',
  })
}

export function getVirtualFogAlgorithms(
  signal?: AbortSignal,
): Promise<{ source_mode: 'virtual'; algorithms: VirtualFogAlgorithm[] }> {
  return request('/api/virtual-fog/algorithms', { signal })
}

export function runVirtualFogExperiment(configuration: {
  engine?: VirtualFogEngine
  task_ids?: string[]
  algorithms: Algorithm[]
  repetitions: number
  requirements: Record<string, number>
  selected_node_ids?: string[]
  random_seed?: number
  processing_repetitions?: number
  concurrent_tasks?: number
  scheduling_mode?: 'manual' | 'adaptive'
  adaptive_objective?: AdaptiveObjective
  fault_injections?: Array<{
    before_task_id: string
    node_id: string
    available: boolean
  }>
}): Promise<{ source_mode: 'virtual'; experiment: VirtualFogExperiment }> {
  return request('/api/virtual-fog/experiments', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function getVirtualFogExperiments(
  signal?: AbortSignal,
  limit = 100,
  offset = 0,
): Promise<{ source_mode: 'virtual'; provenance: 'SIMULATED'; experiments: VirtualFogExperiment[] }> {
  return request(`/api/virtual-fog/experiments?limit=${limit}&offset=${offset}`, { signal })
}

export function getVirtualFogExperiment(
  experimentId: string,
  signal?: AbortSignal,
): Promise<{ source_mode: 'virtual'; experiment: VirtualFogExperiment }> {
  return request(`/api/virtual-fog/experiments/${encodeURIComponent(experimentId)}`, { signal })
}

export function getVirtualFogCsvUrl(experimentId: string): string {
  return `${apiBaseUrl}/api/virtual-fog/experiments/${encodeURIComponent(experimentId)}/results.csv`
}

export function startVirtualFogBenchmark(configuration: {
  engines: VirtualFogEngine[]
  algorithms: Algorithm[]
  repetitions: number
  random_seed: number
  selected_node_ids: string[]
  selected_task_ids?: string[]
  device_count?: number
  task_count?: number
  workload_profile: 'selected_mix' | VirtualFogOperation
  workload_mode: 'openaq' | 'synthetic'
  synthetic_profile?: 'balanced' | 'traffic_monitoring' | 'healthcare_monitoring' | 'industrial_iot'
  infeasible_task_percentage?: number
  scale_profiles: Array<{
    name: string
    task_count: number
    device_count: number
  }>
  ifogsim2_parameters: {
    mips_per_core: number
    busy_watts_per_core: number
    idle_watts_per_core: number
    processing_rate: number
  }
  requirements: Record<string, number>
  concurrent_tasks: number
  simulation_timeout_seconds: number
  include_adaptive?: boolean
  adaptive_objective?: AdaptiveObjective
  fault_injections?: Array<{
    before_task_id: string
    node_id: string
    available: boolean
  }>
}): Promise<{ source_mode: 'virtual'; benchmark: VirtualFogBenchmark }> {
  return request('/api/virtual-fog/benchmarks', {
    method: 'POST',
    body: JSON.stringify(configuration),
  })
}

export function getVirtualFogBenchmarks(
  signal?: AbortSignal,
  limit = 100,
  offset = 0,
): Promise<{ source_mode: 'virtual'; benchmarks: VirtualFogBenchmark[] }> {
  return request(`/api/virtual-fog/benchmarks?limit=${limit}&offset=${offset}`, { signal })
}

export function getVirtualFogBenchmark(
  benchmarkId: string,
  signal?: AbortSignal,
): Promise<{ source_mode: 'virtual'; benchmark: VirtualFogBenchmark }> {
  return request(`/api/virtual-fog/benchmarks/${encodeURIComponent(benchmarkId)}`, { signal })
}

export function getVirtualFogBenchmarkResults(
  benchmarkId: string,
  signal?: AbortSignal,
): Promise<{ source_mode: 'virtual'; benchmark: VirtualFogBenchmark }> {
  return request(`/api/virtual-fog/benchmarks/${encodeURIComponent(benchmarkId)}/results`, { signal })
}

export function getVirtualFogBenchmarkSummaryCsvUrl(benchmarkId: string): string {
  return `${apiBaseUrl}/api/virtual-fog/benchmarks/${encodeURIComponent(benchmarkId)}/summary.csv`
}

export function getVirtualFogBenchmarkRunsCsvUrl(benchmarkId: string): string {
  return `${apiBaseUrl}/api/virtual-fog/benchmarks/${encodeURIComponent(benchmarkId)}/runs.csv`
}

export function getRealNodes(
  signal?: AbortSignal,
): Promise<RealComputeNodesResponse> {
  return request('/api/real/nodes', {
    signal,
  })
}

export function registerRealNode(node: {
  node_id: string
  name: string
  node_type: 'physical' | 'cloud'
  node_exporter_instance: string
  exporter_type: 'node_exporter' | 'windows_exporter'
  cadvisor_instance: string | null
}): Promise<{ node: RealComputeNode }> {
  return request('/api/real/nodes', {
    method: 'POST',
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

export function removeRealNode(nodeId: string): Promise<{ removed: boolean }> {
  return request(`/api/real/nodes/${encodeURIComponent(nodeId)}`, {
    method: 'DELETE',
  })
}

export function refreshRealNodeMetrics(): Promise<RealComputeNodesResponse & {
  refreshed_at: string
}> {
  return request('/api/real/nodes/refresh', {
    method: 'POST',
  })
}

export function getRealNetworkLinks(
  signal?: AbortSignal,
): Promise<RealNetworkLinksResponse> {
  return request('/api/real/network/links', {
    signal,
  })
}

export function testRealNetworkLink(input: {
  source_node_id: string
  destination_node_id: string
}): Promise<{ measurement: RealNetworkLink; source_mode: 'real' }> {
  return request('/api/real/network/links/test', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function runRealBandwidthTest(input: {
  source_node_id: string
  destination_node_id: string
  duration_seconds: number
}): Promise<{ measurement: RealNetworkLink; source_mode: 'real' }> {
  return request('/api/real/network/bandwidth-test', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function getRealNetworkInterfaces(
  signal?: AbortSignal,
): Promise<RealNetworkInterfacesResponse> {
  return request('/api/real/network/interfaces', {
    signal,
  })
}

export function refreshRealNetworkInterfaces(): Promise<RealNetworkInterfacesResponse> {
  return request('/api/real/network/interfaces/refresh', {
    method: 'POST',
  })
}

export function refreshRealMeasurements(): Promise<{
  refresh: {
    source: string
    stations: RealMonitoringStation[]
    station_count: number
    fetched: number
    inserted: number
    duplicate_count: number
    status: 'complete' | 'partial'
    refreshed_at: string | null
    failed_station_requests: {
      station_id: string
      station_name: string
      endpoint: 'sensors' | 'latest'
      status_code: number
      message: string
    }[]
    unprocessed_station_ids: string[]
  }
  stations: RealMonitoringStation[]
  station_count: number
  measurements: RealMeasurement[]
  total: number
  limit: number
  offset: number
  source_mode: 'real'
}> {
  return request('/api/real/sensors/refresh', {
    method: 'POST',
  })
}

export function generateRealTask(
  measurementId: number,
  operation: string,
): Promise<{ task: RealTask }> {
  return request('/api/real/tasks/generate', {
    method: 'POST',
    body: JSON.stringify({
      measurement_id: measurementId,
      operation,
    }),
  })
}

export function getRealTasks(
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
    signal,
  })
}

export function scheduleRealTask(
  taskId: string,
  input: {
    algorithm: RealSchedulingAlgorithm
    required_disk_mb?: number
    data_size_mb?: number
    adaptive_objective?: AdaptiveObjective
    deadline_seconds?: number | null
  },
): Promise<{
  decision: RealSchedulingDecision
  execution: RealTaskExecution | null
}> {
  return request(`/api/real/tasks/${encodeURIComponent(taskId)}/schedule`, {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function getRealExecutions(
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
    signal,
  })
}

export function cancelRealExecution(
  taskId: string,
): Promise<{ execution: RealTaskExecution; source_mode: 'real' }> {
  return request(`/api/real/executions/${encodeURIComponent(taskId)}/cancel`, {
    method: 'POST',
  })
}

export function getRealSchedulingDecisions(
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

  const responseText = await response.text()
  let body: unknown
  try {
    body = responseText ? JSON.parse(responseText) : null
  } catch {
    if (!response.ok) {
      throw new Error(`Request failed with status ${response.status}. Check the backend logs for details.`)
    }
    throw new Error('The server returned an invalid response.')
  }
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
): Promise<Blob> {
  const response = await fetch(`${apiBaseUrl}/api/real/benchmarks/${encodeURIComponent(experimentId)}/results.csv`)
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
  signal?: AbortSignal,
): Promise<{ source_mode: 'real'; experiments: RealBenchmarkExperiment[] }> {
  return request('/api/real/benchmarks', {
    signal,
  })
}

export function createRealBenchmark(
  name: string,
  taskIds: string[],
): Promise<{ source_mode: 'real'; experiment: RealBenchmarkExperiment }> {
  return request('/api/real/benchmarks', {
    method: 'POST',
    body: JSON.stringify({ name, task_ids: taskIds }),
  })
}

export function getRealBenchmark(
  experimentId: string,
  signal?: AbortSignal,
): Promise<{ source_mode: 'real'; experiment: RealBenchmarkExperiment }> {
  return request(`/api/real/benchmarks/${encodeURIComponent(experimentId)}`, {
    signal,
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
