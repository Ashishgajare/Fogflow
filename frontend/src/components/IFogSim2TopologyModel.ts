import type {
  IFogSim2DeviceSpec,
  IFogSim2LinkSpec,
  IFogSim2Topology,
  IFogSim2TopologyConfig,
} from '../api'

export type IFogSim2Template =
  | 'three_tier'
  | 'smart_city'
  | 'smart_healthcare'
  | 'smart_traffic'
  | 'distributed_fog'

type Layout = IFogSim2Topology['layout']

export function makeIFogSim2Device(name: string, type: 'cloud' | 'edge'): IFogSim2DeviceSpec {
  const cloud = type === 'cloud'
  return {
    device_id: `ifog-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
    device_name: name,
    device_type: type,
    cpu_cores: cloud ? 16 : 4,
    ram_mb: cloud ? 32768 : 8192,
    storage_mb: cloud ? 102400 : 32768,
    mips_per_core: 1000,
    uplink_bandwidth: cloud ? 1000 : 100,
    downlink_bandwidth: cloud ? 1000 : 100,
    processing_rate: 0.001,
    power_model_parameters: {
      busy_watts: cloud ? 130 : 60,
      idle_watts: cloud ? 90 : 20,
    },
  }
}

export function layoutIFogSim2Topology(topology: IFogSim2TopologyConfig): Layout {
  const children = new Map<string, string[]>()
  for (const link of topology.network_topology) {
    const list = children.get(link.source_device_id) ?? []
    list.push(link.destination_device_id)
    children.set(link.source_device_id, list)
  }
  const root = topology.devices.find((device) => device.device_type === 'cloud')
  const positions: Layout['nodes'] = {}
  if (!root) return { nodes: positions, viewport: { x: 0, y: 0, zoom: 1 } }
  const rows = new Map<number, string[]>()
  const depths = new Map([[root.device_id, 0]])
  const queue = [root.device_id]
  while (queue.length) {
    const id = queue.shift()!
    const depth = depths.get(id)!
    const row = rows.get(depth) ?? []
    row.push(id)
    rows.set(depth, row)
    for (const child of children.get(id) ?? []) {
      if (!depths.has(child)) {
        depths.set(child, depth + 1)
        queue.push(child)
      }
    }
  }
  for (const [depth, ids] of rows) {
    const width = ids.length * 240
    ids.forEach((id, index) => {
      positions[id] = {
        x: 100 + (index * 240) - width / 2 + 120,
        y: 80 + depth * 190,
      }
    })
  }
  return { nodes: positions, viewport: { x: 0, y: 0, zoom: 1 } }
}

export function createIFogSim2Template(
  template: IFogSim2Template,
): { topology: IFogSim2TopologyConfig; layout: Layout } {
  const cloud = makeIFogSim2Device('Cloud Root', 'cloud')
  const devices = [cloud]
  const links: IFogSim2LinkSpec[] = []
  const addChild = (parent: IFogSim2DeviceSpec, name: string) => {
    const child = makeIFogSim2Device(name, 'edge')
    devices.push(child)
    links.push({
      source_device_id: parent.device_id,
      destination_device_id: child.device_id,
      bandwidth: Math.min(parent.downlink_bandwidth, child.uplink_bandwidth),
      latency_ms: parent.device_type === 'cloud' ? 18 : 8,
      link_type: 'parent_child',
    })
    return child
  }

  if (template === 'three_tier') {
    const fog = addChild(cloud, 'Regional Fog')
    addChild(fog, 'Edge Gateway')
  } else if (template === 'smart_city') {
    for (const region of ['North', 'South']) {
      const fog = addChild(cloud, `${region} City Fog`)
      for (let index = 1; index <= 2; index += 1) addChild(fog, `${region} Edge ${index}`)
    }
  } else if (template === 'smart_healthcare') {
    const hospitalFog = addChild(cloud, 'Hospital Fog')
    for (const ward of ['Emergency', 'Ward', 'Laboratory']) addChild(hospitalFog, `${ward} Edge`)
  } else if (template === 'smart_traffic') {
    const cityFog = addChild(cloud, 'Traffic Control Fog')
    for (const junction of ['Junction A', 'Junction B', 'Junction C', 'Junction D']) {
      addChild(cityFog, `${junction} Edge`)
    }
  } else {
    for (const region of ['West', 'Central', 'East']) {
      const regionalFog = addChild(cloud, `${region} Fog`)
      addChild(regionalFog, `${region} Edge 1`)
      addChild(regionalFog, `${region} Edge 2`)
    }
  }

  const topology = { devices, network_topology: links }
  return { topology, layout: layoutIFogSim2Topology(topology) }
}

export function validateIFogSim2Topology(
  topology: IFogSim2TopologyConfig,
): string[] {
  const errors: string[] = []
  const devices = topology.devices
  const links = topology.network_topology
  const ids = new Set(devices.map((device) => device.device_id))
  const names = new Set(devices.map((device) => device.device_name.trim().toLowerCase()))
  const roots = devices.filter((device) => device.device_type === 'cloud')
  if (devices.length < 1 || devices.length > 100) errors.push('Use between 1 and 100 devices.')
  if (roots.length !== 1) errors.push('Configure exactly one Cloud device.')
  if (ids.size !== devices.length || names.size !== devices.length) errors.push('Device IDs and names must be unique.')
  const parents = new Map<string, string>()
  const children = new Map<string, string[]>()
  const parentBandwidth = new Map<string, number>()

  devices.forEach((device) => {
    const integers: Array<[number, number, string]> = [
      [device.cpu_cores, 1, 'CPU cores'],
      [device.ram_mb, 1, 'RAM'],
      [device.storage_mb, 1, 'Storage'],
      [device.mips_per_core, 1, 'MIPS per core'],
    ]
    for (const [value, min, label] of integers) {
      if (!Number.isInteger(value) || value < min) errors.push(`${device.device_name}: ${label} must be a positive whole number.`)
    }
    const positives: Array<[number, string]> = [
      [device.uplink_bandwidth, 'Uplink bandwidth'],
      [device.downlink_bandwidth, 'Downlink bandwidth'],
      [device.power_model_parameters.busy_watts, 'Busy power'],
      [device.power_model_parameters.idle_watts, 'Idle power'],
    ]
    for (const [value, label] of positives) {
      if (!Number.isFinite(value) || value <= 0) errors.push(`${device.device_name}: ${label} must be positive.`)
    }
    if (!Number.isFinite(device.processing_rate) || device.processing_rate < 0) {
      errors.push(`${device.device_name}: execution cost rate must be zero or greater.`)
    }
    if (device.power_model_parameters.busy_watts < device.power_model_parameters.idle_watts) {
      errors.push(`${device.device_name}: busy watts must be at least idle watts.`)
    }
    if (
      device.cpu_cores > 256
      || device.ram_mb > 2_147_483_647
      || device.storage_mb > 2_147_483_647
      || device.mips_per_core > 2_147_483_647
      || device.uplink_bandwidth > 10_000
      || device.downlink_bandwidth > 10_000
    ) errors.push(`${device.device_name}: one or more capacities exceed adapter limits.`)
  })

  if (links.length > Math.max(0, devices.length - 1)) errors.push('A connected tree can have at most devices − 1 links.')
  links.forEach((link) => {
    const source = devices.find((device) => device.device_id === link.source_device_id)
    const destination = devices.find((device) => device.device_id === link.destination_device_id)
    if (!source || !destination || source.device_id === destination.device_id) {
      errors.push('Every link must connect two different configured devices.')
      return
    }
    if (parents.has(destination.device_id)) errors.push(`${destination.device_name} has more than one parent.`)
    parents.set(destination.device_id, source.device_id)
    const siblings = children.get(source.device_id) ?? []
    siblings.push(destination.device_id)
    children.set(source.device_id, siblings)
    if (!Number.isFinite(link.bandwidth) || link.bandwidth <= 0 || link.bandwidth > 10_000) {
      errors.push('Link bandwidth must be between 0 and 10,000 Mbps.')
    }
    if (!Number.isFinite(link.latency_ms) || link.latency_ms < 0 || link.latency_ms > 60_000) {
      errors.push('Link latency must be between 0 and 60,000 ms.')
    }
    if (link.bandwidth > source.downlink_bandwidth || link.bandwidth > destination.uplink_bandwidth) {
      errors.push(`Link ${source.device_name} → ${destination.device_name} exceeds device bandwidth.`)
    }
    const existing = parentBandwidth.get(source.device_id)
    if (existing !== undefined && Math.abs(existing - link.bandwidth) > 1e-9) {
      errors.push(`Sibling links from ${source.device_name} must share bandwidth.`)
    } else {
      parentBandwidth.set(source.device_id, link.bandwidth)
    }
  })

  const root = roots[0]
  if (root && parents.has(root.device_id)) errors.push('The Cloud device must be the topology root.')
  if (root && links.length === devices.length - 1) {
    const visited = new Set<string>()
    const pending = [root.device_id]
    while (pending.length) {
      const id = pending.pop()!
      if (visited.has(id)) {
        errors.push('Topology contains a cycle.')
        break
      }
      visited.add(id)
      pending.push(...(children.get(id) ?? []))
    }
    if (visited.size !== devices.length) errors.push('Every device must be connected to the Cloud root.')
  } else if (root && devices.length === 1 && links.length === 0) {
    return errors
  } else if (root && links.length !== devices.length - 1) {
    errors.push('Connect every device in one parent-child tree.')
  }
  return [...new Set(errors)]
}
