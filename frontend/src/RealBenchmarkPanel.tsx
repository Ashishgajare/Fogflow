import { useEffect, useMemo, useState } from 'react'
import {
  createRealBenchmark,
  getRealBenchmark,
  getRealBenchmarkCsv,
  getRealBenchmarks,
  type RealBenchmarkExperiment,
  type RealTaskExecution,
} from './api'

interface RealBenchmarkPanelProps {
  adminToken: string
  hasAdminAccess: boolean
  executions: RealTaskExecution[]
  onError: (message: string | null) => void
}

function showMetric(value: number | null, unit: string): string {
  return value === null || !Number.isFinite(value)
    ? 'No measurement'
    : `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${unit}`
}

function mergeExperiments(
  current: RealBenchmarkExperiment[],
  incoming: RealBenchmarkExperiment[],
): RealBenchmarkExperiment[] {
  const byId = new Map(current.map((experiment) => [experiment.experiment_id, experiment]))
  incoming.forEach((experiment) => {
    const previous = byId.get(experiment.experiment_id)
    byId.set(experiment.experiment_id, {
      ...previous,
      ...experiment,
      input_snapshot: experiment.input_snapshot ?? previous?.input_snapshot,
    })
  })
  return [...byId.values()].sort((first, second) =>
    second.created_at.localeCompare(first.created_at),
  )
}

function RealBenchmarkPanel({
  adminToken,
  hasAdminAccess,
  executions,
  onError,
}: RealBenchmarkPanelProps) {
  const [experiments, setExperiments] = useState<RealBenchmarkExperiment[]>([])
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [name, setName] = useState('')
  const [loadedToken, setLoadedToken] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [selectedExperimentId, setSelectedExperimentId] = useState<string | null>(null)

  const currentAdminToken = adminToken.trim()
  const loading = hasAdminAccess && loadedToken !== currentAdminToken
  const authorizedExperiments =
    hasAdminAccess && loadedToken === currentAdminToken ? experiments : []
  const terminalExecutions = useMemo(
    () =>
      executions.filter((execution) =>
        ['COMPLETED', 'FAILED', 'TIMED_OUT', 'CANCELLED'].includes(execution.status),
      ),
    [executions],
  )
  const selectedExperiment =
    authorizedExperiments.find(
      (experiment) => experiment.experiment_id === selectedExperimentId,
    ) ??
    authorizedExperiments[0] ??
    null

  useEffect(() => {
    const token = adminToken.trim()
    if (!hasAdminAccess) return
    const controller = new AbortController()
    void getRealBenchmarks(token, controller.signal)
      .then((response) => {
        setExperiments((current) => mergeExperiments(current, response.experiments))
        setSelectedExperimentId((current) =>
          response.experiments.some(
            (experiment) => experiment.experiment_id === current,
          )
            ? current
            : response.experiments[0]?.experiment_id ?? null,
        )
        onError(null)
      })
      .catch((requestError: unknown) => {
        if (!controller.signal.aborted) {
          onError(
            requestError instanceof Error
              ? requestError.message
              : 'Could not load Real-World benchmark reports.',
          )
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadedToken(token)
      })
    return () => controller.abort()
  }, [adminToken, hasAdminAccess, onError])

  useEffect(() => {
    if (
      !hasAdminAccess ||
      loadedToken !== adminToken.trim() ||
      !selectedExperimentId
    ) {
      return
    }
    const controller = new AbortController()
    void getRealBenchmark(selectedExperimentId, adminToken.trim(), controller.signal)
      .then((response) =>
        setExperiments((current) =>
          mergeExperiments(current, [response.experiment]),
        ),
      )
      .catch((requestError: unknown) => {
        if (!controller.signal.aborted) {
          onError(
            requestError instanceof Error
              ? requestError.message
              : 'Could not load the experiment input snapshot.',
          )
        }
      })
    return () => controller.abort()
  }, [adminToken, hasAdminAccess, loadedToken, onError, selectedExperimentId])

  const createReport = async () => {
    if (!hasAdminAccess || !name.trim() || selectedIds.length === 0 || creating) return
    setCreating(true)
    onError(null)
    try {
      const response = await createRealBenchmark(name.trim(), selectedIds, adminToken.trim())
      setExperiments((current) => mergeExperiments(current, [response.experiment]))
      setSelectedExperimentId(response.experiment.experiment_id)
      setName('')
      setSelectedIds([])
    } catch (requestError) {
      onError(
        requestError instanceof Error
          ? requestError.message
          : 'Could not create an execution benchmark report.',
      )
    } finally {
      setCreating(false)
    }
  }

  const exportReport = async (experimentId: string) => {
    if (!hasAdminAccess || exporting) return
    setExporting(true)
    onError(null)
    try {
      const csv = await getRealBenchmarkCsv(experimentId, adminToken.trim())
      const url = URL.createObjectURL(csv)
      const link = document.createElement('a')
      link.href = url
      link.download = `fogflow-real-benchmark-${experimentId}.csv`
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (requestError) {
      onError(
        requestError instanceof Error
          ? requestError.message
          : 'Could not export the Real-World benchmark report.',
      )
    } finally {
      setExporting(false)
    }
  }

  return (
    <section className="panel real-benchmark-panel" id="real-benchmarks">
      <div className="panel-heading">
        <div>
          <h2>Real-World execution reports</h2>
          <p>
            Reports are snapshots of actual terminal worker executions. They do
            not launch tasks, fabricate load, or claim controlled algorithm
            comparisons.
          </p>
        </div>
        <span className="real-telemetry-status real-telemetry-status--live">REAL DATA</span>
      </div>

      <div className="real-benchmark-create">
        <label>
          <span>Experiment report name</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
            placeholder="e.g. Edge worker executions · December"
            disabled={!hasAdminAccess || creating}
          />
        </label>
        <div className="real-benchmark-task-picker">
          <strong>Include persisted terminal task executions</strong>
          {!hasAdminAccess ? (
            <p>Enter the operator token above to load protected execution records.</p>
          ) : terminalExecutions.length === 0 ? (
            <p>No terminal Real-World worker executions are available yet.</p>
          ) : (
            terminalExecutions.map((execution) => (
              <label key={execution.task_id}>
                <input
                  type="checkbox"
                  checked={selectedIds.includes(execution.task_id)}
                  disabled={creating}
                  onChange={(event) =>
                    setSelectedIds((current) =>
                      event.target.checked
                        ? [...current, execution.task_id]
                        : current.filter((taskId) => taskId !== execution.task_id),
                    )
                  }
                />
                <span>
                  {execution.task_id} · {execution.algorithm} · {execution.status} ·{' '}
                  {showMetric(execution.duration_ms, 'ms')}
                </span>
              </label>
            ))
          )}
        </div>
        <button
          type="button"
          className="control-button control-button--generate"
          onClick={() => void createReport()}
          disabled={
            !hasAdminAccess ||
            !name.trim() ||
            selectedIds.length === 0 ||
            creating
          }
        >
          {creating ? 'Saving snapshot…' : `Save measured report (${selectedIds.length})`}
        </button>
      </div>

      <div className="real-benchmark-history">
        <label>
          <span>Saved Real-World experiment</span>
          <select
            value={selectedExperiment?.experiment_id ?? ''}
            onChange={(event) => setSelectedExperimentId(event.target.value)}
            disabled={loading || authorizedExperiments.length === 0}
          >
            {authorizedExperiments.map((experiment) => (
              <option key={experiment.experiment_id} value={experiment.experiment_id}>
                {new Date(experiment.created_at).toLocaleString()} · {experiment.name}
              </option>
            ))}
          </select>
        </label>
        {loading && <p>Loading saved Real-World reports…</p>}
        {!loading && authorizedExperiments.length === 0 && (
          <p>No measured reports saved. Reports require actual terminal executions.</p>
        )}
      </div>

      {selectedExperiment && (
        <>
          <div className="real-benchmark-report-heading">
            <div>
              <strong>{selectedExperiment.name}</strong>
              <small>
                {selectedExperiment.task_ids.length} task records · persisted at{' '}
                {new Date(selectedExperiment.created_at).toLocaleString()} · Real-World mode
              </small>
            </div>
            <button
              type="button"
              className="control-button control-button--secondary"
              onClick={() => void exportReport(selectedExperiment.experiment_id)}
              disabled={exporting || !hasAdminAccess}
            >
              {exporting ? 'Preparing CSV…' : 'Export CSV'}
            </button>
          </div>
          <p className="real-benchmark-caveat">
            Observational results are grouped by the scheduler used for each
            recorded execution. Infrastructure snapshots, requirements, and
            workloads may differ, so this report does not rank algorithms.
            Scheduling overhead was not persisted and is shown as unavailable.
          </p>
          <div className="table-wrap">
            <table className="real-benchmark-table">
              <thead>
                <tr>
                  <th>Algorithm</th>
                  <th>Executions</th>
                  <th>Success</th>
                  <th>Average · min · max execution</th>
                  <th>CPU observed</th>
                  <th>RAM observed</th>
                  <th>Latency</th>
                  <th>Packet loss</th>
                  <th>Bandwidth</th>
                  <th>Scheduling overhead</th>
                </tr>
              </thead>
              <tbody>
                {selectedExperiment.results.map((result) => (
                  <tr key={result.algorithm}>
                    <th scope="row">{result.algorithm_label}</th>
                    <td>
                      {result.execution_count} · {result.completed_count} completed ·{' '}
                      {result.failed_count} failed · {result.timed_out_count} timed out
                    </td>
                    <td>{showMetric(result.success_rate_percent, '%')}</td>
                    <td>
                      {showMetric(result.average_execution_time_ms, 'ms')}
                      <small>
                        min {showMetric(result.minimum_execution_time_ms, 'ms')} · max{' '}
                        {showMetric(result.maximum_execution_time_ms, 'ms')}
                      </small>
                    </td>
                    <td>{showMetric(result.average_cpu_utilization_percent, '%')}</td>
                    <td>{showMetric(result.average_memory_utilization_percent, '%')}</td>
                    <td>{showMetric(result.average_network_latency_ms, 'ms')}</td>
                    <td>{showMetric(result.average_packet_loss_percent, '%')}</td>
                    <td>{showMetric(result.average_bandwidth_mbps, 'Mbps')}</td>
                    <td>Not recorded</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {selectedExperiment.input_snapshot && (
            <details className="real-benchmark-snapshot">
              <summary>Experiment configuration and provenance snapshot</summary>
              <pre>{JSON.stringify(selectedExperiment.input_snapshot, null, 2)}</pre>
            </details>
          )}
        </>
      )}
    </section>
  )
}

export default RealBenchmarkPanel
