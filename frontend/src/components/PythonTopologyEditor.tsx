import { useCallback, useEffect, useMemo, useState, type DragEvent } from 'react'
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  MarkerType,
  useNodesState,
  useEdgesState,
  useReactFlow,
  type Connection,
  type Edge,
  type Node,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  applyVirtualFogTopology,
  deleteVirtualFogTopology,
  getVirtualFogTopologies,
  saveVirtualFogTopology,
  type VirtualFogNode,
  type VirtualFogTopology,
} from '../api'

interface PythonTopologyEditorProps {
  nodes: VirtualFogNode[]
  onNodesChange: (nodes: VirtualFogNode[]) => void
  highlightedNodeIds?: string[]
  onAddNode: (nodeType: 'cloud' | 'edge') => Promise<void>
  onGenerateTemplate: (
    template:
      | 'three_tier'
      | 'smart_city'
      | 'smart_healthcare'
      | 'smart_traffic'
      | 'industrial_iot'
      | 'distributed_fog',
  ) => Promise<void>
}

type GraphNodeData = {
  label: string
  nodeId: string
  nodeType: 'edge' | 'cloud'
  cpu: number
  ram: number
  status: string
}

function layoutNodes(
  nodes: VirtualFogNode[],
  highlightedNodeIds: string[] = [],
): Node<GraphNodeData>[] {
  const columns = Math.max(1, Math.ceil(Math.sqrt(nodes.length)))
  return nodes.map((node, index) => ({
    id: node.node_id,
    type: 'default',
    position: {
      x: 80 + (index % columns) * 220,
      y: 80 + Math.floor(index / columns) * 150,
    },
    data: {
      label: node.name,
      nodeId: node.node_id,
      nodeType: node.config.node_type,
      cpu: node.config.cpu_cores,
      ram: node.config.ram_mb,
      status: node.config.online ? 'Available' : 'Offline',
    },
    style: highlightedNodeIds.includes(node.node_id)
      ? {
          border: '2px solid #52d3a2',
          boxShadow: '0 0 18px rgba(82, 211, 162, 0.32)',
        }
      : undefined,
  }))
}

function EditorCanvas({
  nodes,
  onNodesChange,
  highlightedNodeIds = [],
  onAddNode,
  onGenerateTemplate,
}: PythonTopologyEditorProps) {
  const { fitView } = useReactFlow()
  const [graphNodes, setGraphNodes, onGraphNodesChange] = useNodesState<Node<GraphNodeData>>(
    layoutNodes(nodes, highlightedNodeIds),
  )
  const [graphEdges, setGraphEdges, onGraphEdgesChange] = useEdgesState<Edge>([])
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null)
  const [topologies, setTopologies] = useState<VirtualFogTopology[]>([])
  const [topologyName, setTopologyName] = useState('')
  const [topologyId, setTopologyId] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    setGraphNodes(layoutNodes(nodes, highlightedNodeIds))
  }, [nodes, highlightedNodeIds, setGraphNodes])

  useEffect(() => {
    void getVirtualFogTopologies()
      .then((response) => setTopologies(response.topologies))
      .catch((loadError: unknown) => {
        setError(
          loadError instanceof Error
            ? loadError.message
            : 'Could not load saved topologies.',
        )
      })
  }, [])

  const selectedNode = useMemo(
    () => nodes.find((node) => node.node_id === selectedNodeId) ?? null,
    [nodes, selectedNodeId],
  )
  const selectedEdge = useMemo(
    () => graphEdges.find((edge) => edge.id === selectedEdgeId) ?? null,
    [graphEdges, selectedEdgeId],
  )

  const updateNode = (patch: Partial<VirtualFogNode['config']>) => {
    if (!selectedNode) return
    const updated = nodes.map((node) =>
      node.node_id === selectedNode.node_id
        ? { ...node, config: { ...node.config, ...patch } }
        : node,
    )
    onNodesChange(updated)
  }

  const onConnect = useCallback(
    (connection: Connection) => {
      if (!connection.source || !connection.target) return
      const edgeId = `link-${connection.source}-${connection.target}`
      setGraphEdges((current) => [
        ...current.filter((edge) => edge.id !== edgeId),
        {
          id: edgeId,
          source: connection.source,
          target: connection.target,
          markerEnd: { type: MarkerType.ArrowClosed },
          label: 'Configured link',
          data: {
            bandwidth_mbps: 100,
            latency_ms: 10,
          },
        },
      ])
    },
    [setGraphEdges],
  )

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    const nodeType = event.dataTransfer.getData('application/fogflow-node') as 'cloud' | 'edge'
    if (nodeType !== 'cloud' && nodeType !== 'edge') return
    void onAddNode(nodeType)
  }

  const saveTopology = async () => {
    if (!topologyName.trim()) {
      setError('Enter a topology name before saving.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const positions: Record<string, { x: number; y: number }> = {}
      for (const graphNode of graphNodes) {
        positions[graphNode.id] = graphNode.position
      }
      const links = graphEdges.map((edge) => ({
        source: edge.source,
        target: edge.target,
        bandwidth_mbps:
          typeof edge.data?.bandwidth_mbps === 'number'
            ? edge.data.bandwidth_mbps
            : null,
        latency_ms:
          typeof edge.data?.latency_ms === 'number'
            ? edge.data.latency_ms
            : null,
        link_type: 'configured',
      }))
      const viewport = {
        x: 0,
        y: 0,
        zoom: 1,
      }
      const response = await saveVirtualFogTopology({
        topology_id: topologyId ?? undefined,
        name: topologyName.trim(),
        nodes,
        links,
        layout: { nodes: positions, viewport },
      })
      setTopologyId(response.topology.topology_id)
      setTopologies((current) => [
        response.topology,
        ...current.filter((item) => item.topology_id !== response.topology.topology_id),
      ])
      setNotice(`Saved topology ${response.topology.name}.`)
    } catch (saveError: unknown) {
      setError(saveError instanceof Error ? saveError.message : 'Could not save topology.')
    } finally {
      setBusy(false)
    }
  }

  const loadTopology = async (topologyIdToLoad: string) => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const response = await applyVirtualFogTopology(topologyIdToLoad)
      setTopologyId(response.topology.topology_id)
      setTopologyName(response.topology.name)
      onNodesChange(response.nodes)
      const loadedPositions = response.topology.layout.nodes
      setGraphNodes(
        layoutNodes(response.nodes, highlightedNodeIds).map((graphNode) => ({
          ...graphNode,
          position: loadedPositions[graphNode.id] ?? graphNode.position,
        })),
      )
      setGraphEdges(
        response.topology.topology.links.map((link) => ({
          id: `link-${link.source}-${link.target}`,
          source: link.source,
          target: link.target,
          markerEnd: { type: MarkerType.ArrowClosed },
          label:
            link.latency_ms == null && link.bandwidth_mbps == null
              ? 'Configured link'
              : `${link.latency_ms ?? '—'} ms · ${link.bandwidth_mbps ?? '—'} Mbps`,
          data: {
            bandwidth_mbps: link.bandwidth_mbps,
            latency_ms: link.latency_ms,
          },
        })),
      )
      setNotice(`Loaded topology ${response.topology.name}.`)
    } catch (loadError: unknown) {
      setError(loadError instanceof Error ? loadError.message : 'Could not load topology.')
    } finally {
      setBusy(false)
    }
  }

  const removeTopology = async (id: string) => {
    setBusy(true)
    setError(null)
    try {
      await deleteVirtualFogTopology(id)
      setTopologies((current) => current.filter((item) => item.topology_id !== id))
      if (topologyId === id) {
        setTopologyId(null)
        setTopologyName('')
      }
      setNotice('Topology deleted.')
    } catch (deleteError: unknown) {
      setError(deleteError instanceof Error ? deleteError.message : 'Could not delete topology.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="python-topology-grid">
      <aside className="python-topology-palette panel">
        <div className="python-panel-heading">
          <span className="section-label">Node palette</span>
          <strong>Python topology</strong>
        </div>
        {(['cloud', 'edge'] as const).map((nodeType) => (
          <button
            key={nodeType}
            type="button"
            className="python-palette-node"
            draggable
            onDragStart={(event) => event.dataTransfer.setData('application/fogflow-node', nodeType)}
            onClick={() => void onAddNode(nodeType)}
          >
            <span className="material-symbols-outlined">{nodeType === 'cloud' ? 'cloud' : 'router'}</span>
            <span>{nodeType === 'cloud' ? 'Cloud node' : 'Edge node'}</span>
            <small>Generate actual virtual device</small>
          </button>
        ))}
        <div className="python-template-list">
          <span className="section-label">Templates</span>
          {[
            ['three_tier', 'Three-tier'],
            ['smart_city', 'Smart City'],
            ['smart_healthcare', 'Smart Healthcare'],
            ['smart_traffic', 'Smart Traffic'],
            ['industrial_iot', 'Industrial IoT'],
            ['distributed_fog', 'Distributed Fog'],
          ].map(([template, label]) => (
            <button
              type="button"
              key={template}
              className="button button-secondary"
              onClick={() => void onGenerateTemplate(template as Parameters<PythonTopologyEditorProps['onGenerateTemplate']>[0])}
            >
              {label}
            </button>
          ))}
        </div>
      </aside>

      <div
        className="python-topology-canvas"
        onDragOver={(event) => event.preventDefault()}
        onDrop={onDrop}
      >
        <ReactFlow
          nodes={graphNodes}
          edges={graphEdges}
          onNodesChange={onGraphNodesChange}
          onEdgesChange={onGraphEdgesChange}
          onConnect={onConnect}
          onNodeClick={(_, node) => {
            setSelectedNodeId(node.id)
            setSelectedEdgeId(null)
          }}
          onEdgeClick={(_, edge) => {
            setSelectedEdgeId(edge.id)
            setSelectedNodeId(null)
          }}
          onPaneClick={() => {
            setSelectedNodeId(null)
            setSelectedEdgeId(null)
          }}
          fitView
          nodesDraggable
          nodesConnectable
          elementsSelectable
        >
          <Background gap={20} size={1} />
          <Controls />
          <MiniMap />
        </ReactFlow>
      </div>

      <aside className="python-topology-inspector panel">
        <div className="python-panel-heading">
          <span className="section-label">Inspector</span>
          <strong>{selectedNode?.name ?? selectedEdge?.id ?? 'Nothing selected'}</strong>
        </div>
        {selectedNode && (
          <div className="python-inspector-fields">
            <label><span>CPU cores</span><input type="number" min="0.001" step="0.5" value={selectedNode.config.cpu_cores} onChange={(event) => updateNode({ cpu_cores: Number(event.target.value) })} /></label>
            <label><span>RAM (MB)</span><input type="number" min="1" value={selectedNode.config.ram_mb} onChange={(event) => updateNode({ ram_mb: Number(event.target.value) })} /></label>
            <label><span>Storage (GB)</span><input type="number" min="0.001" step="1" value={selectedNode.config.storage_gb} onChange={(event) => updateNode({ storage_gb: Number(event.target.value) })} /></label>
            <label><span>Latency (ms)</span><input type="number" min="0" step="0.5" value={selectedNode.config.network_latency_ms} onChange={(event) => updateNode({ network_latency_ms: Number(event.target.value) })} /></label>
            <label><span>Bandwidth (Mbps)</span><input type="number" min="0" value={selectedNode.config.bandwidth_mbps} onChange={(event) => updateNode({ bandwidth_mbps: Number(event.target.value) })} /></label>
            <label><span>Availability</span><select value={selectedNode.config.online ? 'available' : 'offline'} onChange={(event) => updateNode({ online: event.target.value === 'available' })}><option value="available">Available</option><option value="offline">Offline</option></select></label>
          </div>
        )}
        {selectedEdge && (
          <div className="python-inspector-fields">
            <label><span>Bandwidth (Mbps)</span><input type="number" min="0" defaultValue={typeof selectedEdge.data?.bandwidth_mbps === 'number' ? selectedEdge.data.bandwidth_mbps : 100} onChange={(event) => setGraphEdges((current) => current.map((edge) => edge.id === selectedEdge.id ? { ...edge, data: { ...edge.data, bandwidth_mbps: Number(event.target.value) } } : edge))} /></label>
            <label><span>Latency (ms)</span><input type="number" min="0" step="0.5" defaultValue={typeof selectedEdge.data?.latency_ms === 'number' ? selectedEdge.data.latency_ms : 10} onChange={(event) => setGraphEdges((current) => current.map((edge) => edge.id === selectedEdge.id ? { ...edge, data: { ...edge.data, latency_ms: Number(event.target.value) } } : edge))} /></label>
          </div>
        )}
        <div className="python-save-controls">
          <label>
            <span>Topology name</span>
            <input value={topologyName} onChange={(event) => setTopologyName(event.target.value)} placeholder="e.g. College Smart City" />
          </label>
          <button type="button" className="button button-primary" disabled={busy || nodes.length === 0} onClick={() => void saveTopology()}>
            Save topology
          </button>
          <button type="button" className="button button-secondary" onClick={() => void fitView()}>
            Fit to screen
          </button>
        </div>
        <div className="python-saved-topologies">
          <span className="section-label">Saved topologies</span>
          {topologies.length === 0 ? (
            <small>No saved Python topologies.</small>
          ) : topologies.map((topology) => (
            <div className="python-saved-topology" key={topology.topology_id}>
              <button type="button" onClick={() => void loadTopology(topology.topology_id)}>{topology.name}</button>
              <button type="button" className="python-saved-delete" disabled={busy} onClick={() => void removeTopology(topology.topology_id)}>Delete</button>
            </div>
          ))}
        </div>
      </aside>
      {notice && <p className="python-editor-notice" role="status">{notice}</p>}
      {error && <p className="python-editor-error" role="alert">{error}</p>}
    </div>
  )
}

export default function PythonTopologyEditor(props: PythonTopologyEditorProps) {
  return (
    <ReactFlowProvider>
      <EditorCanvas {...props} />
    </ReactFlowProvider>
  )
}
