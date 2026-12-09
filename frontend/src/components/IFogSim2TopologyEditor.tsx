import { useCallback, useEffect, useMemo, useState, type DragEvent } from 'react'
import {
  Background,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Connection,
  type Edge,
  type Node,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  type IFogSim2DeviceSpec,
  type IFogSim2LinkSpec,
  type IFogSim2Topology,
  type IFogSim2TopologyConfig,
} from '../api'
import {
  createIFogSim2Template,
  layoutIFogSim2Topology,
  makeIFogSim2Device,
  validateIFogSim2Topology,
  type IFogSim2Template,
} from './IFogSim2TopologyModel'

type Layout = IFogSim2Topology['layout']
type GraphNode = Node<{
  label: string
  deviceType: 'cloud' | 'edge'
  cpu: number
  ram: number
}>

const templates: Array<{ id: IFogSim2Template; label: string }> = [
  { id: 'three_tier', label: 'Three-tier Cloud–Fog–Edge' },
  { id: 'smart_city', label: 'Smart City' },
  { id: 'smart_healthcare', label: 'Smart Healthcare' },
  { id: 'smart_traffic', label: 'Smart Traffic' },
  { id: 'distributed_fog', label: 'Distributed Fog' },
]

function graphNodes(topology: IFogSim2TopologyConfig, layout: Layout): GraphNode[] {
  return topology.devices.map((device, index) => ({
    id: device.device_id,
    position: layout.nodes[device.device_id] ?? { x: 100 + index * 230, y: 100 },
    data: {
      label: device.device_name,
      deviceType: device.device_type,
      cpu: device.cpu_cores,
      ram: device.ram_mb,
    },
    style: {
      border: device.device_type === 'cloud' ? '1px solid #62a9ff' : '1px solid #62d6ac',
      background: device.device_type === 'cloud' ? 'rgba(45, 114, 190, .18)' : 'rgba(48, 147, 112, .16)',
      borderRadius: 12,
      color: 'var(--text-primary)',
      padding: 10,
      minWidth: 150,
    },
  }))
}

function graphEdges(topology: IFogSim2TopologyConfig): Edge[] {
  return topology.network_topology.map((link) => ({
    id: `${link.source_device_id}->${link.destination_device_id}`,
    source: link.source_device_id,
    target: link.destination_device_id,
    markerEnd: { type: MarkerType.ArrowClosed },
    label: `${link.latency_ms} ms · ${link.bandwidth} Mbps`,
    data: { ...link },
    style: { stroke: '#71a7d8' },
  }))
}

interface Props {
  topology: IFogSim2TopologyConfig
  layout: Layout
  topologies: IFogSim2Topology[]
  onTopologyChange: (topology: IFogSim2TopologyConfig) => void
  onLayoutChange: (layout: Layout) => void
  onSave: (name: string, topologyId: string | null) => Promise<IFogSim2Topology>
  onLoad: (topologyId: string) => Promise<void>
  onDelete: (topologyId: string) => Promise<void>
}

function TopologyCanvas(props: Props) {
  const { fitView, screenToFlowPosition } = useReactFlow()
  const [nodes, setNodes, onNodesChange] = useNodesState<GraphNode>(
    graphNodes(props.topology, props.layout),
  )
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(
    graphEdges(props.topology),
  )
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null)
  const [topologyName, setTopologyName] = useState('College iFogSim2 topology')
  const [topologyId, setTopologyId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setNodes(graphNodes(props.topology, props.layout))
    setEdges(graphEdges(props.topology))
  }, [props.topology, props.layout, setEdges, setNodes])

  const errors = useMemo(() => validateIFogSim2Topology(props.topology), [props.topology])
  const selectedNode = props.topology.devices.find((device) => device.device_id === selectedNodeId)
  const selectedEdge = edges.find((edge) => edge.id === selectedEdgeId)

  const updateDevice = (patch: Partial<IFogSim2DeviceSpec>) => {
    if (!selectedNode) return
    let updated = props.topology.devices.map((device) => (
      device.device_id === selectedNode.device_id ? { ...device, ...patch } : device
    ))
    if (patch.device_type === 'cloud') {
      updated = updated.map((device) => (
        device.device_id !== selectedNode.device_id && device.device_type === 'cloud'
          ? { ...device, device_type: 'edge' }
          : device
      ))
    }
    props.onTopologyChange({ ...props.topology, devices: updated })
  }

  const updateLink = (patch: Partial<IFogSim2LinkSpec>) => {
    if (!selectedEdge) return
    props.onTopologyChange({
      ...props.topology,
      network_topology: props.topology.network_topology.map((link) => (
        `${link.source_device_id}->${link.destination_device_id}` === selectedEdge.id
          ? { ...link, ...patch }
          : link
      )),
    })
  }

  const addDevice = (deviceType: 'cloud' | 'edge', position?: { x: number; y: number }) => {
    if (props.topology.devices.length >= 100) {
      setError('iFogSim2 supports at most 100 devices per experiment.')
      return
    }
    const name = deviceType === 'cloud'
      ? 'Cloud Device'
      : `Fog Device ${props.topology.devices.filter((device) => device.device_type === 'edge').length + 1}`
    const device = makeIFogSim2Device(name, deviceType)
    props.onTopologyChange({ ...props.topology, devices: [...props.topology.devices, device] })
    props.onLayoutChange({
      ...props.layout,
      nodes: {
        ...props.layout.nodes,
        [device.device_id]: position ?? { x: 120 + props.topology.devices.length * 80, y: 140 },
      },
    })
    setSelectedNodeId(device.device_id)
    setSelectedEdgeId(null)
  }

  const onConnect = useCallback((connection: Connection) => {
    if (!connection.source || !connection.target || connection.source === connection.target) return
    const source = props.topology.devices.find((device) => device.device_id === connection.source)
    const target = props.topology.devices.find((device) => device.device_id === connection.target)
    if (!source || !target) return
    if (props.topology.network_topology.some((link) => link.destination_device_id === target.device_id)) {
      setError('Each device can have only one parent link.')
      return
    }
    const link: IFogSim2LinkSpec = {
      source_device_id: source.device_id,
      destination_device_id: target.device_id,
      bandwidth: Math.min(source.downlink_bandwidth, target.uplink_bandwidth),
      latency_ms: source.device_type === 'cloud' ? 18 : 8,
      link_type: 'parent_child',
    }
    props.onTopologyChange({
      ...props.topology,
      network_topology: [
        ...props.topology.network_topology.filter(
          (existing) => existing.source_device_id !== link.source_device_id
            || existing.destination_device_id !== link.destination_device_id,
        ),
        link,
      ],
    })
    setError(null)
  }, [props])

  const onNodesDelete = useCallback((deleted: GraphNode[]) => {
    const deletedIds = new Set(deleted.map((node) => node.id))
    props.onTopologyChange({
      ...props.topology,
      devices: props.topology.devices.filter((device) => !deletedIds.has(device.device_id)),
      network_topology: props.topology.network_topology.filter(
        (link) => !deletedIds.has(link.source_device_id)
          && !deletedIds.has(link.destination_device_id),
      ),
    })
    const positions = { ...props.layout.nodes }
    deletedIds.forEach((id) => { delete positions[id] })
    props.onLayoutChange({ ...props.layout, nodes: positions })
  }, [props])

  const onEdgesDelete = useCallback((deleted: Edge[]) => {
    const deletedIds = new Set(deleted.map((edge) => edge.id))
    props.onTopologyChange({
      ...props.topology,
      network_topology: props.topology.network_topology.filter(
        (link) => !deletedIds.has(`${link.source_device_id}->${link.destination_device_id}`),
      ),
    })
  }, [props])

  const dropDevice = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    const type = event.dataTransfer.getData('application/ifogsim2-device')
    if (type !== 'cloud' && type !== 'edge') return
    addDevice(type, screenToFlowPosition({ x: event.clientX, y: event.clientY }))
  }

  const removeSelected = () => {
    if (selectedNode) {
      props.onTopologyChange({
        ...props.topology,
        devices: props.topology.devices.filter((device) => device.device_id !== selectedNode.device_id),
        network_topology: props.topology.network_topology.filter(
          (link) => link.source_device_id !== selectedNode.device_id
            && link.destination_device_id !== selectedNode.device_id,
        ),
      })
      const positions = { ...props.layout.nodes }
      delete positions[selectedNode.device_id]
      props.onLayoutChange({ ...props.layout, nodes: positions })
      setSelectedNodeId(null)
    } else if (selectedEdge) {
      props.onTopologyChange({
        ...props.topology,
        network_topology: props.topology.network_topology.filter(
          (link) => `${link.source_device_id}->${link.destination_device_id}` !== selectedEdge.id,
        ),
      })
      setSelectedEdgeId(null)
    }
  }

  const save = async () => {
    if (errors.length) {
      setError('Resolve topology validation messages before saving or running this topology.')
      return
    }
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      const record = await props.onSave(topologyName.trim(), topologyId)
      setTopologyId(record.topology_id)
      setMessage(`Saved ${record.name}.`)
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : 'Could not save topology.')
    } finally {
      setBusy(false)
    }
  }

  const autoLayout = () => {
    const next = layoutIFogSim2Topology(props.topology)
    props.onLayoutChange(next)
    setNodes(graphNodes(props.topology, next))
    window.setTimeout(() => void fitView({ padding: 0.2 }), 0)
  }

  return (
    <div className="ifog-topology-layout">
      <aside className="panel ifog-topology-palette">
        <div className="python-panel-heading">
          <span className="section-label">Node palette</span><strong>iFogSim2 devices</strong>
        </div>
        {(['cloud', 'edge'] as const).map((type) => (
          <button
            type="button"
            className="python-palette-node"
            key={type}
            draggable
            onDragStart={(event) => event.dataTransfer.setData('application/ifogsim2-device', type)}
            onClick={() => addDevice(type)}
          >
            <span className="material-symbols-outlined">{type === 'cloud' ? 'cloud' : 'router'}</span>
            <span>{type === 'cloud' ? 'Cloud device' : 'Fog device'}</span>
            <small>{type === 'edge' ? 'Adapter device_type: edge' : 'Single required root'}</small>
          </button>
        ))}
        <div className="ifog-template-list">
          <span className="section-label">Runnable templates</span>
          {templates.map((template) => (
            <button type="button" className="button button-secondary" key={template.id} onClick={() => {
              const generated = createIFogSim2Template(template.id)
              props.onTopologyChange(generated.topology)
              props.onLayoutChange(generated.layout)
              setTopologyId(null)
              setTopologyName(template.label)
              setError(null)
            }}>{template.label}</button>
          ))}
        </div>
        <p className="ifog-capability-note">The adapter accepts cloud and edge device types only. Sensor sources and completion actuators are created internally per task.</p>
      </aside>

      <div className="ifog-topology-canvas" onDragOver={(event) => event.preventDefault()} onDrop={dropDevice}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onNodesDelete={onNodesDelete}
          onEdgesDelete={onEdgesDelete}
          onConnect={onConnect}
          onNodeClick={(_, node) => { setSelectedNodeId(node.id); setSelectedEdgeId(null) }}
          onEdgeClick={(_, edge) => { setSelectedEdgeId(edge.id); setSelectedNodeId(null) }}
          onPaneClick={() => { setSelectedNodeId(null); setSelectedEdgeId(null) }}
          onNodeDragStop={(_, node) => props.onLayoutChange({
            ...props.layout,
            nodes: { ...props.layout.nodes, [node.id]: node.position },
          })}
          fitView
          nodesDraggable
          nodesConnectable
          elementsSelectable
        >
          <Background gap={20} size={1} /><Controls /><MiniMap />
        </ReactFlow>
        <div className="ifog-canvas-actions">
          <button type="button" className="button button-secondary" onClick={autoLayout}>Auto-layout</button>
          <button type="button" className="button button-secondary" onClick={() => void fitView({ padding: 0.2 })}>Fit to view</button>
          <button type="button" className="button button-secondary" onClick={removeSelected} disabled={!selectedNode && !selectedEdge}>Remove selected</button>
        </div>
      </div>

      <aside className="panel ifog-topology-inspector">
        <div className="python-panel-heading"><span className="section-label">Properties</span><strong>{selectedNode?.device_name ?? selectedEdge?.id ?? 'Select a device or link'}</strong></div>
        {selectedNode && (
          <div className="ifog-inspector-fields">
            <label><span>Device name</span><input value={selectedNode.device_name} maxLength={256} onChange={(event) => updateDevice({ device_name: event.target.value })} /></label>
            <label><span>Adapter device type</span><select value={selectedNode.device_type} onChange={(event) => updateDevice({ device_type: event.target.value as 'cloud' | 'edge' })}><option value="cloud">Cloud root</option><option value="edge">Fog / edge device (`edge`)</option></select></label>
            <label><span>CPU cores</span><input type="number" min="1" max="256" step="1" value={selectedNode.cpu_cores} onChange={(event) => updateDevice({ cpu_cores: Number(event.target.value) })} /></label>
            <label><span>RAM (MB)</span><input type="number" min="1" step="1" value={selectedNode.ram_mb} onChange={(event) => updateDevice({ ram_mb: Number(event.target.value) })} /></label>
            <label><span>Storage (MB)</span><input type="number" min="1" step="1" value={selectedNode.storage_mb} onChange={(event) => updateDevice({ storage_mb: Number(event.target.value) })} /></label>
            <label><span>MIPS per core</span><input type="number" min="1" step="1" value={selectedNode.mips_per_core} onChange={(event) => updateDevice({ mips_per_core: Number(event.target.value) })} /></label>
            <label><span>Uplink (Mbps)</span><input type="number" min="0.000001" step="1" value={selectedNode.uplink_bandwidth} onChange={(event) => updateDevice({ uplink_bandwidth: Number(event.target.value) })} /></label>
            <label><span>Downlink (Mbps)</span><input type="number" min="0.000001" step="1" value={selectedNode.downlink_bandwidth} onChange={(event) => updateDevice({ downlink_bandwidth: Number(event.target.value) })} /></label>
            <label><span>Execution cost rate / MIPS</span><input type="number" min="0" step="0.001" value={selectedNode.processing_rate} onChange={(event) => updateDevice({ processing_rate: Number(event.target.value) })} /></label>
            <label><span>Busy power (W)</span><input type="number" min="0.000001" step="1" value={selectedNode.power_model_parameters.busy_watts} onChange={(event) => updateDevice({ power_model_parameters: { ...selectedNode.power_model_parameters, busy_watts: Number(event.target.value) } })} /></label>
            <label><span>Idle power (W)</span><input type="number" min="0.000001" step="1" value={selectedNode.power_model_parameters.idle_watts} onChange={(event) => updateDevice({ power_model_parameters: { ...selectedNode.power_model_parameters, idle_watts: Number(event.target.value) } })} /></label>
          </div>
        )}
        {selectedEdge && (
          <div className="ifog-inspector-fields">
            <label><span>Parent → child bandwidth (Mbps)</span><input type="number" min="0.000001" max="10000" step="1" value={Number(selectedEdge.data?.bandwidth)} onChange={(event) => updateLink({ bandwidth: Number(event.target.value) })} /></label>
            <label><span>Link latency (ms)</span><input type="number" min="0" max="60000" step="0.5" value={Number(selectedEdge.data?.latency_ms)} onChange={(event) => updateLink({ latency_ms: Number(event.target.value) })} /></label>
            <small>Sibling links from the same parent must use one shared bandwidth in this adapter.</small>
          </div>
        )}
        <div className="ifog-save-controls">
          <label><span>Topology name</span><input value={topologyName} maxLength={120} onChange={(event) => setTopologyName(event.target.value)} /></label>
          <button type="button" className="button button-primary" disabled={busy || errors.length > 0 || !topologyName.trim()} onClick={() => void save()}>{busy ? 'Saving…' : topologyId ? 'Update topology' : 'Save topology'}</button>
          <span className="section-label">Saved iFogSim2 topologies</span>
          {props.topologies.length === 0 ? <small>No saved iFogSim2 topologies.</small> : props.topologies.map((topology) => (
            <div className="ifog-saved-topology" key={topology.topology_id}>
              <button type="button" onClick={() => {
                setTopologyId(topology.topology_id)
                setTopologyName(topology.name)
                void props.onLoad(topology.topology_id)
              }}>{topology.name}</button>
              <button type="button" className="python-saved-delete" disabled={busy} onClick={() => void props.onDelete(topology.topology_id)}>Delete</button>
            </div>
          ))}
          {message && <small role="status">{message}</small>}
          {error && <small className="ifog-error" role="alert">{error}</small>}
        </div>
      </aside>

      <section className="panel ifog-topology-validation">
        <div><span className="section-label">Topology validation</span><strong>{errors.length ? `${errors.length} issue${errors.length === 1 ? '' : 's'} to resolve` : 'Valid adapter topology'}</strong><small>{props.topology.devices.length} devices · {props.topology.network_topology.length} links · {props.topology.devices.filter((device) => device.device_type === 'edge').length} fog/edge</small></div>
        {errors.length ? <ul>{errors.map((item) => <li key={item}>{item}</li>)}</ul> : <p>One connected parent-child tree with a single Cloud root. This configuration matches the adapter’s device and link schema.</p>}
      </section>
    </div>
  )
}

export default function IFogSim2TopologyEditor(props: Props) {
  return <ReactFlowProvider><TopologyCanvas {...props} /></ReactFlowProvider>
}
