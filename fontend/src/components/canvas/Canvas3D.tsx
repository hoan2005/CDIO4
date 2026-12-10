import { Component, useEffect, useMemo, useRef, useState, type ComponentRef, type ReactNode, type RefObject } from 'react'
import { measurementLabels } from '@/utils/measurementLabels'
import { geometryGuides, guideKey } from '@/utils/geometryGuides'
import { Canvas, events, useFrame, useThree, type EventManager } from '@react-three/fiber'
import { OrbitControls, Html, Line } from '@react-three/drei'
import {
  BufferGeometry,
  Float32BufferAttribute,
  Group,
  PerspectiveCamera,
  Quaternion,
  ShapeUtils,
  Vector2,
  Vector3,
} from 'three'
import type { CanvasObjectWithMeta } from '@/types'
import {
  getCanvasPointTargets,
  pointReference,
  type CanvasPointTarget,
} from '@/utils/canvasPointTargets'

// R3F normally dispatches to the nearest surface first. A grid line or
// cube edge can intersect the ray before the vertex at the same location.
const vertexEvents: typeof events = store => ({
  ...events(store),
  filter: prioritizePointHits,
})

const prioritizePointHits: NonNullable<EventManager<HTMLElement>['filter']> = hits =>
  hits.sort((a, b) =>
    Number(b.object.userData.connectionPoint === true) -
    Number(a.object.userData.connectionPoint === true),
  )

interface Canvas3DProps {
  objects: CanvasObjectWithMeta[]
  onSwitchTo2D: () => void
  showAxes?: boolean
  showGrid?: boolean
  onObjectSelect?: (id: string | null, x?: number, y?: number) => void
  selectedObjectId?: string | null
  // Parent should forward the supplied natural-language message to sendMessage().
  onRemoveObject?: (id: string, message?: string) => void
  onSendMessage?: (message: string) => void
  onConnectPoints?: (start: string, end: string) => void
}

function Canvas3DStatus({ message, onSwitchTo2D }: { message: string; onSwitchTo2D: () => void }) {
  return (
    <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-3 bg-slate-50 p-4 text-center">
      <p role="status" className="text-sm text-slate-700">{message}</p>
      <button
        type="button"
        onClick={onSwitchTo2D}
        className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700"
      >
        Quay về 2D
      </button>
    </div>
  )
}

class Canvas3DErrorBoundary extends Component<
  { children: ReactNode; onSwitchTo2D: () => void },
  { error: Error | null }
> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children

    const message = /WebGL/i.test(error.message)
      ? 'Trình duyệt chưa khởi tạo được WebGL để hiển thị hình 3D.'
      : 'Đã xảy ra lỗi khi hiển thị hình 3D.'
    return <Canvas3DStatus message={message} onSwitchTo2D={this.props.onSwitchTo2D} />
  }
}

type P3 = [number, number, number]
type AnyObject = Record<string, any>
const SELECTED = '#9CA3AF'
const DEFAULT = '#334155'
const POINT_RADIUS = 0.022
const SELECTED_POINT_RADIUS = 0.028
const ALTITUDE_COLOR = '#7C3AED'
const CAMERA_DIRECTION = new Vector3(1, -1.35, .9).normalize()
const CAMERA_SETUP = { position: [8, -10.8, 7.2] as P3, up: [0, 0, 1] as P3, fov: 50 }

function point3(value: unknown, fallback: P3 = [0, 0, 0]): P3 {
  if (!Array.isArray(value) || value.length < 3) return fallback
  // Camera, axes, and grid already use the same Z-up coordinates as the geometry.
  return [Number(value[0]) || 0, Number(value[1]) || 0, Number(value[2]) || 0]
}
function colorOf(obj: AnyObject, selected: boolean, fallback = DEFAULT) {
  if (selected) return SELECTED
  const value = obj.style?.color ?? obj.color
  return typeof value === 'string' && /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(value) ? value : fallback
}
function edgePairs(obj: AnyObject): Array<[P3, P3]> {
  const vertices = obj.vertices as Record<string, P3> | undefined
  if (!vertices) return []
  const pairs: Array<[string, string]> = []
  if (obj.kind === 'cube') {
    const names = Object.keys(vertices)
    const sets: Array<[string, string]> = [
      ['A','B'],['B','C'],['C','D'],['D','A'],
      ['A1','B1'],['B1','C1'],['C1','D1'],['D1','A1'],
      ['A','A1'],['B','B1'],['C','C1'],['D','D1'],
      ["A'","B'"],["B'","C'"],["C'","D'"],["D'","A'"],
      ['A',"A'"],['B',"B'"],['C',"C'"],['D',"D'"],
    ]
    for (const [a,b] of sets) if (vertices[a] && vertices[b]) pairs.push([a,b])
    // Custom names can partially match a conventional set. Use the full
    // vertex order in that case to render all twelve edges.
    if (pairs.length !== 12 && names.length === 8) {
      pairs.length = 0
      const v = names
      for (let i=0;i<4;i++) pairs.push([v[i],v[(i+1)%4]], [v[i+4],v[((i+1)%4)+4]], [v[i],v[i+4]])
    }
  } else if (obj.kind === 'pyramid') {
    const supplied = Array.isArray(obj.edges) ? obj.edges : []
    for (const e of supplied) {
      const a = e?.start ?? e?.from, b = e?.end ?? e?.to
      if (vertices[a] && vertices[b]) pairs.push([a,b])
    }
    if (!pairs.length) {
      const base = (obj.base_order ?? Object.keys(vertices).filter(k => k !== obj.apex_name))
      const apex = obj.apex_name ?? Object.keys(vertices).find(k => !base.includes(k))
      for (let i=0;i<base.length;i++) {
        pairs.push([base[i], base[(i+1)%base.length]])
        if (apex && vertices[apex]) pairs.push([apex,base[i]])
      }
    }
  } else if (obj.kind === 'prism') {
    const base = obj.base_order ?? []
    const top = obj.top_order ?? []
    for (let i=0;i<Math.min(base.length, top.length);i++) {
      const j=(i+1)%base.length
      if (vertices[base[i]] && vertices[base[j]]) pairs.push([base[i],base[j]])
      if (vertices[top[i]] && vertices[top[j]]) pairs.push([top[i],top[j]])
      if (vertices[base[i]] && vertices[top[i]]) pairs.push([base[i],top[i]])
    }
  } else if (obj.kind === 'polygon') {
    const order = obj.vertex_order ?? Object.keys(vertices)
    for (let i = 0; i < order.length; i++) {
      const current = order[i]
      const next = order[(i + 1) % order.length]
      if (vertices[current] && vertices[next]) pairs.push([current, next])
    }
  }
  return pairs.map(([a,b]) => [point3(vertices[a]), point3(vertices[b])])
}

function add3(a: P3, b: P3): P3 {
  return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
}
function scale3(point: P3, scale: number): P3 {
  return [point[0] * scale, point[1] * scale, point[2] * scale]
}
function subtract3(a: P3, b: P3): P3 {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}
function length3(point: P3): number {
  return Math.hypot(point[0], point[1], point[2])
}
function dot3(a: P3, b: P3): number {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
function normalize3(point: P3): P3 {
  const length = length3(point)
  return length ? scale3(point, 1 / length) : [0, 0, 0]
}
function vertexLabelPosition(point: P3, center: P3): P3 {
  const direction = normalize3(subtract3(point, center))
  const offset: P3 = length3(direction) ? direction : [1, 1, 1]
  return add3(point, scale3(offset, .24))
}
function cross3(a: P3, b: P3): P3 {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ]
}

function planarFace(positions: P3[]) {
  if (positions.length < 3) return null
  const origin = positions[0]
  const offsets = positions.map(point => subtract3(point, origin))
  const first = offsets.find(offset => length3(offset) > 0)
  if (!first) return null
  const planeNormal = offsets.map(offset => cross3(first, offset)).find(normal => length3(normal) > 0)
  if (!planeNormal) return null
  const normal = new Vector3(...planeNormal).normalize()
  const scale = Math.max(...offsets.map(length3))
  if (offsets.some(offset => Math.abs(normal.dot(new Vector3(...offset))) > 1e-6 * scale)) return null
  const axisU = new Vector3(...first).normalize()
  const axisV = normal.clone().cross(axisU)
  const contour = offsets.map(offset => {
    const vector = new Vector3(...offset)
    return new Vector2(vector.dot(axisU), vector.dot(axisV))
  })
  const geometry = new BufferGeometry()
  geometry.setAttribute('position', new Float32BufferAttribute(positions.flat(), 3))
  geometry.setIndex(ShapeUtils.triangulateShape(contour, []).flat())
  geometry.computeVertexNormals()
  return { geometry, normal, positions }
}

function RightAngleMark({ vertex, first, last, color, maximum, interactive = false }: {
  vertex: P3; first: P3; last: P3; color: string; maximum: number; interactive?: boolean
}) {
  const group = useRef<Group>(null)
  const vertexInCamera = useMemo(() => new Vector3(), [])
  const u = normalize3(first)
  const v = normalize3(subtract3(last, scale3(u, dot3(last, u))))
  useFrame(({ camera, size }) => {
    if (!group.current || !(camera instanceof PerspectiveCamera) || !size.height) return
    const depth = -vertexInCamera.set(...vertex).applyMatrix4(camera.matrixWorldInverse).z
    const unitsPerPixel = 2 * depth * Math.tan(camera.getEffectiveFOV() * Math.PI / 360) / size.height
    group.current.scale.setScalar(Math.min(maximum, Math.max(0, 13 * unitsPerPixel)))
  })
  return <group position={vertex} ref={group} scale={Math.min(maximum, .12)}>
    <Line points={[u, add3(u, v), v]} color={color} lineWidth={2}
      depthTest={false} depthWrite={false} renderOrder={4}
      raycast={interactive ? undefined : () => {}} />
  </group>
}

function VertexLabel({ name, point, center, color }: {
  name: string
  point: P3
  center?: P3
  color: string
}) {
  return <Html
    position={center ? vertexLabelPosition(point, center) : add3(point, [.2, .2, .2])}
    center
    occlude={false}
    style={{ pointerEvents: 'none', whiteSpace: 'nowrap' }}
  >
    <span style={{
      display: 'inline-block',
      padding: '3px 8px',
      border: '1px solid #CBD5E1',
      borderRadius: 7,
      background: 'rgba(255,255,255,.96)',
      boxShadow: '0 2px 6px rgba(15,23,42,.16)',
      color,
      fontSize: 12,
      fontWeight: 700,
      lineHeight: 1.2,
    }}>
      {name}
    </span>
  </Html>
}

function DeleteMenu({ position, onDelete }: { position: P3; onDelete: (e: any) => void }) {
  return <Html position={position} center occlude={false} zIndexRange={[100,0]}>
    <button onPointerDown={e => e.stopPropagation()} onClick={onDelete} style={{
      background:'#EF4444', color:'#fff', border:0, borderRadius:6, padding:'6px 10px',
      cursor:'pointer', fontSize:12, fontWeight:600, whiteSpace:'nowrap',
      boxShadow:'0 4px 12px rgba(0,0,0,.2)', pointerEvents:'auto'
    }}>🗑️ Xóa đối tượng</button>
  </Html>
}

function FitCamera({ center, radius, controlsRef }: {
  center: P3; radius: number; controlsRef: RefObject<ComponentRef<typeof OrbitControls>>
}) {
  const { camera, size } = useThree()
  useEffect(() => {
    const controls = controlsRef.current
    if (!controls || !(camera instanceof PerspectiveCamera) || !size.width || !size.height) return
    const vertical = camera.getEffectiveFOV() * Math.PI / 360
    const horizontal = Math.atan(Math.tan(vertical) * size.width / size.height)
    const distance = radius > 0 ? 1.15 * radius / Math.sin(Math.min(vertical, horizontal)) : 8
    const direction = camera.position.clone().sub(controls.target).normalize()
    controls.target.set(...center)
    camera.position.copy(controls.target).addScaledVector(direction.lengthSq() ? direction : CAMERA_DIRECTION, distance)
    camera.far = Math.max(10000, distance + 2 * radius)
    camera.updateProjectionMatrix()
    controls.update()
  }, [camera, center, radius, size.width, size.height, controlsRef])
  return null
}

function RenderObject({ item, selected, onSelect, onRemove, lineExtensionLength, markedAngles }: {
  item: CanvasObjectWithMeta; selected: boolean; onSelect: () => void; onRemove: () => void
  lineExtensionLength: number; markedAngles: [P3, P3, P3][]
}) {
  const obj = item.object as unknown as AnyObject
  const color = colorOf(obj, selected, obj.kind === 'point' ? '#DC2626' : '#334155')
  const stop = (e: any) => { e.stopPropagation(); onSelect() }
  const vertices = obj.vertices as Record<string, P3> | undefined
  const edges = useMemo(() => edgePairs(obj), [obj])
  const face = useMemo(() => {
    if (!vertices) return null
    const order: string[] = obj.kind === 'polygon' ? obj.vertex_order ?? Object.keys(vertices)
      : obj.kind === 'pyramid' || obj.kind === 'prism' ? obj.base_order ?? []
      : obj.kind === 'cube' ? Object.keys(vertices).slice(0, 4) : []
    if (order.some(name => !vertices[name])) return null
    return planarFace(order.map(name => point3(vertices[name])))
  }, [obj, vertices])
  useEffect(() => () => face?.geometry.dispose(), [face])
  const anchor: P3 = vertices && Object.keys(vertices).length
    ? point3(vertices[obj.apex_name] ?? Object.values(vertices)[0])
    : obj.kind === 'point' ? point3(obj.position) :
      obj.kind === 'sphere' ? point3(obj.center) :
      obj.kind === 'cone' ? point3(obj.coordinates?.apex) :
      obj.kind === 'plane' ? point3(obj.coordinates?.origin ?? obj.origin) : [0,0,0]

  if (obj.kind === 'point') {
    const p = point3(obj.position ?? obj.coordinates?.position)
    const pointName = String(obj.label ?? '')
    return <group onClick={stop}>
      <mesh position={p}><sphereGeometry args={[selected ? SELECTED_POINT_RADIUS : POINT_RADIUS, 16, 16]}/><meshStandardMaterial color={color}/></mesh>
      {pointName && <VertexLabel name={pointName} point={p} color={color}/>}
      {selected && <DeleteMenu position={p} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'space_circle' || obj.kind === 'paths') {
    const paths: number[][][] = obj.paths
    return <group onClick={stop}>
      {paths.map((path, index) => <Line key={index} points={path.map(position => point3(position))} color={color} lineWidth={selected ? 4 : 2.5} />)}
      {selected && paths[0]?.[0] && <DeleteMenu position={point3(paths[0][0])} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'line') {
    const ps = obj.points
    if (!Array.isArray(ps) || ps.length < 2) return null
    const a = point3(ps[0]), b = point3(ps[1])
    const direction = normalize3(subtract3(b, a))
    const linePoints: [P3, P3] = obj.extent === 'infinite'
      ? [
          subtract3(a, scale3(direction, lineExtensionLength)),
          add3(b, scale3(direction, lineExtensionLength)),
        ]
      : obj.extent === 'ray' ? [a, add3(b, scale3(direction, lineExtensionLength))] : [a, b]
    const tipLength = Math.min(.4, length3(subtract3(b, a)) * .24)
    const tipBase = subtract3(b, scale3(direction, tipLength))
    const wing = scale3(normalize3(cross3(direction, Math.abs(direction[1]) < .9 ? [0, 1, 0] : [1, 0, 0])), tipLength * .4)
    return <group onClick={stop}>
      <Line points={linePoints} color={color} lineWidth={selected ? 5 : 3}
        dashed={obj.line_style === 'dashed' || obj.line_style === 'dotted'} />
      {obj.arrow && <Line points={[add3(tipBase, wing), b, subtract3(tipBase, wing)]} color={color} lineWidth={selected ? 5 : 3} />}
      {obj.direction && <VertexLabel name={obj.label} point={a} color={color} />}
      {selected && <DeleteMenu position={a} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'polygon' && vertices) {
    const fillColor = obj.style?.fill_color ?? obj.fill_color
    const hasFill = typeof fillColor === 'string'
    const fill = hasFill ? fillColor : color
    const vertexPositions = Object.entries(vertices).map(([name, raw]) => [name, point3(raw)] as const)
    const center = vertexPositions.reduce(
      (sum, [, position]) => add3(sum, scale3(position, 1 / vertexPositions.length)),
      [0, 0, 0] as P3,
    )
    return <group onClick={stop}>
      {face && <mesh geometry={face.geometry}>
        <meshBasicMaterial color={fill} side={2} transparent depthWrite={!hasFill}
          opacity={hasFill ? (selected ? .75 : .65) : (selected ? .32 : .18)}/>
      </mesh>}
      {!obj.fill_only && edges.map((edge, index) => <Line key={index} points={edge} color={color} lineWidth={selected ? 5 : 2.5}/>)}
      {!obj.fill_only && vertexPositions.map(([name, position]) => (
        <VertexLabel key={name} name={name} point={position} center={center} color="#111827"/>
      ))}
      {selected && <DeleteMenu position={anchor} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'angle') {
    const [firstName, vertexName, lastName] = obj.points ?? []
    const coordinates = obj.coordinates ?? {}
    if (!coordinates[firstName] || !coordinates[vertexName] || !coordinates[lastName]) return null
    const first = point3(coordinates[firstName])
    const vertex = point3(coordinates[vertexName])
    const last = point3(coordinates[lastName])
    const firstRay = subtract3(first, vertex), lastRay = subtract3(last, vertex)
    const u = normalize3(firstRay)
    const v = normalize3(lastRay)
    const dot = Math.max(-1, Math.min(1, u[0] * v[0] + u[1] * v[1] + u[2] * v[2]))
    const radians = Math.acos(dot)
    if (!radians || Math.abs(Math.PI - radians) < 1e-6) return null
    const inPlane = normalize3(subtract3(v, scale3(u, dot)))
    const markerSize = Number(obj.marker_size) || .35
    if (obj.right_angle) {
      return <group onClick={stop}>
        <RightAngleMark vertex={vertex} first={firstRay} last={lastRay} color={color}
          maximum={Math.min(markerSize, .17 * Math.min(length3(firstRay), length3(lastRay)))} interactive />
        {selected && <DeleteMenu position={vertex} onDelete={onRemove}/>}
      </group>
    }
    const markerPoints: P3[] = []
    for (let step = 0; step <= 24; step++) {
      const theta = radians * step / 24
      markerPoints.push(add3(
        vertex,
        scale3(add3(scale3(u, Math.cos(theta)), scale3(inPlane, Math.sin(theta))), markerSize),
      ))
    }
    return <group onClick={stop}>
      <Line points={markerPoints} color={color} lineWidth={selected ? 4 : 2.5}/>
      {selected && <DeleteMenu position={vertex} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'equal_segments') {
    const coordinates = obj.coordinates ?? {}
    const count = Math.max(1, Math.min(3, Number(obj.mark_count) || 1))
    const markLines: Array<[P3, P3]> = []
    for (const segment of obj.segments ?? []) {
      const startRaw = coordinates[segment.start]
      const endRaw = coordinates[segment.end]
      if (!startRaw || !endRaw) continue
      const start = point3(startRaw)
      const end = point3(endRaw)
      const direction = normalize3(subtract3(end, start))
      const reference: P3 = Math.abs(direction[1]) < .9 ? [0, 1, 0] : [1, 0, 0]
      const perpendicular = normalize3(cross3(direction, reference))
      for (let index = 0; index < count; index++) {
        const offset = (index - (count - 1) / 2) * .12
        const middle = add3(start, scale3(subtract3(end, start), .5 + offset))
        markLines.push([
          add3(middle, scale3(perpendicular, -.18)),
          add3(middle, scale3(perpendicular, .18)),
        ])
      }
    }
    return <group onClick={stop}>
      {markLines.map((line, index) => <Line key={index} points={line} color={color} lineWidth={selected ? 4 : 2.5}/>)}
      {selected && markLines.length > 0 && <DeleteMenu position={markLines[0][0]} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'cube' || obj.kind === 'pyramid' || obj.kind === 'prism') {
    if (!vertices) return null
    const vertexPositions = Object.entries(vertices).map(([name, raw]) => [name, point3(raw)] as const)
    const center = vertexPositions.reduce(
      (sum, [, position]) => add3(sum, scale3(position, 1 / vertexPositions.length)),
      [0, 0, 0] as P3,
    )
    const apex = obj.kind === 'pyramid' ? vertices[obj.apex_name] : undefined
    const height = apex && face ? new Vector3(...subtract3(apex, face.positions[0])).dot(face.normal) : 0
    const foot = apex && face && Math.abs(height) > 1e-9
      ? new Vector3(...apex).addScaledVector(face.normal, -height).toArray()
      : null
    const tolerance = Math.max(1e-9, Math.abs(height) * 1e-6)
    const samePoint = (a: P3, b: P3) => length3(subtract3(a, b)) <= tolerance
    const hasMark = foot && apex && markedAngles.some(([first, vertex, last]) =>
      samePoint(foot, vertex) && (samePoint(apex, first) || samePoint(apex, last)),
    )
    const basePoint = foot && !hasMark && face?.positions.find(point => !samePoint(foot, point))
    return <group onClick={stop}>
      {face && <mesh geometry={face.geometry}>
        <meshBasicMaterial color="#38BDF8" side={2} transparent opacity={selected ? .3 : .22}
          depthWrite={false} polygonOffset polygonOffsetFactor={1} polygonOffsetUnits={1} />
      </mesh>}
      {edges.map((edge, i) => {
        if (foot && apex && (
          samePoint(edge[0], apex) && samePoint(edge[1], foot) ||
          samePoint(edge[1], apex) && samePoint(edge[0], foot)
        )) return null
        return <Line key={i} points={edge} color={color} lineWidth={selected ? 5 : 2.5} />
      })}
      {foot && apex && <Line points={[apex, foot]} color={ALTITUDE_COLOR} lineWidth={selected ? 4.5 : 3.5}
        depthTest={false} depthWrite={false} renderOrder={2} />}
      {foot && apex && basePoint && <RightAngleMark vertex={foot} first={subtract3(apex, foot)}
        last={subtract3(basePoint, foot)} color={ALTITUDE_COLOR}
        maximum={.17 * Math.min(Math.abs(height), length3(subtract3(basePoint, foot)))} />}
      {vertexPositions.map(([name, p]) => {
        return <group key={name}>
          <mesh position={p}><sphereGeometry args={[selected ? SELECTED_POINT_RADIUS : POINT_RADIUS, 12, 12]}/><meshStandardMaterial color={color}/></mesh>
          <VertexLabel name={name} point={p} center={center} color="#111827"/>
        </group>
      })}
      {selected && <DeleteMenu position={anchor} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'sphere') {
    const center = point3(obj.center ?? obj.coordinates?.center)
    const radius = Number(obj.radius)
    if (!(radius > 0)) return null
    return <group onClick={stop}>
      <mesh position={center}><sphereGeometry args={[radius, 32, 20]}/><meshStandardMaterial color={color} wireframe transparent opacity={selected ? .9 : .65}/></mesh>
      {selected && <DeleteMenu position={center} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'cone' || obj.kind === 'cylinder') {
    const isCone = obj.kind === 'cone'
    const top = point3(isCone ? obj.coordinates?.apex ?? obj.apex : obj.top_center)
    const base = point3(isCone ? obj.coordinates?.center ?? obj.center : obj.base_center)
    const radius = Number(obj.radius), height = length3(subtract3(top, base))
    if (!(radius > 0) || !(height > 0)) return null
    const mid = scale3(add3(top, base), .5)
    const orientation = new Quaternion().setFromUnitVectors(
      new Vector3(0, 1, 0), new Vector3(...normalize3(subtract3(top, base))),
    )
    const rim = (y: number): P3[] => Array.from({ length: 65 }, (_, index) => {
      const radians = index * Math.PI / 32
      return [radius * Math.cos(radians), y, radius * Math.sin(radians)]
    })
    return <group onClick={stop}>
      <group position={mid} quaternion={orientation}>
        <mesh>
          <cylinderGeometry args={[isCone ? 0 : radius, radius, height, 48]}/>
          <meshStandardMaterial color={color} transparent opacity={selected ? .45 : .25} depthWrite={false} />
        </mesh>
        <Line points={rim(-height / 2)} color={color} lineWidth={2} />
        {!isCone && <Line points={rim(height / 2)} color={color} lineWidth={2} />}
      </group>
      <Line points={[base, top]} color={color} lineWidth={1.5} dashed dashSize={height / 22} gapSize={height / 35} />
      {selected && <DeleteMenu position={top} onDelete={onRemove}/>}
    </group>
  }

  if (obj.kind === 'plane') {
    const origin = point3(obj.coordinates?.origin ?? obj.origin)
    const normal = point3(obj.coordinates?.normal, [0, 0, 1])
    const orientation = new Quaternion().setFromUnitVectors(
      new Vector3(0, 0, 1), new Vector3(...normal).normalize(),
    )
    const size = Math.max(6, lineExtensionLength * .4)
    const half = size / 2
    return <group onClick={stop}>
      <group position={origin} quaternion={orientation}>
        <mesh>
          <planeGeometry args={[size, size]}/>
          <meshBasicMaterial color={color} side={2} transparent opacity={selected ? .35 : .16} depthWrite={false} />
        </mesh>
        <Line points={[[-half, -half, 0], [half, -half, 0], [half, half, 0], [-half, half, 0], [-half, -half, 0]]}
          color={color} lineWidth={1.5} />
      </group>
      {obj.label && <VertexLabel name={obj.label} point={origin} color={color} />}
      {selected && <DeleteMenu position={origin} onDelete={onRemove}/>}
    </group>
  }

  return null
}

export default function Canvas3D(props: Canvas3DProps) {
  return (
    <Canvas3DErrorBoundary onSwitchTo2D={props.onSwitchTo2D}>
      <Canvas3DView {...props} />
    </Canvas3DErrorBoundary>
  )
}

function Canvas3DView({
  objects,
  onSwitchTo2D,
  showAxes = true,
  showGrid = true,
  onObjectSelect,
  selectedObjectId,
  onRemoveObject,
  onSendMessage,
  onConnectPoints,
}: Canvas3DProps) {
  const [localSelection, setLocalSelection] = useState<string | null>(null)
  const [selectedStartPoint, setSelectedStartPoint] = useState<CanvasPointTarget | null>(null)
  const [hoverTarget, setHoverTarget] = useState<CanvasPointTarget | null>(null)
  const [contextLost, setContextLost] = useState(false)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const lastPointPress = useRef<{ name: string; time: number } | null>(null)
  const controlsRef = useRef<ComponentRef<typeof OrbitControls>>(null)
  const activeSelectedId = selectedObjectId !== undefined ? selectedObjectId : localSelection
  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return

    const handleContextLost = (event: Event) => {
      event.preventDefault()
      setContextLost(true)
    }
    const handleContextRestored = () => setContextLost(false)
    canvas.addEventListener('webglcontextlost', handleContextLost)
    canvas.addEventListener('webglcontextrestored', handleContextRestored)
    return () => {
      canvas.removeEventListener('webglcontextlost', handleContextLost)
      canvas.removeEventListener('webglcontextrestored', handleContextRestored)
    }
  }, [])

  const objects3D = useMemo(() => objects.filter(item => item.visible && item.object.dimension === '3d'), [objects])
  const guides = useMemo(() => {
    const drawnEdges = new Set<string>()
    const drawnFaces = new Set<string>()
    const scene = objects3D.map(item => item.object as unknown as AnyObject)
    for (const obj of scene) {
      for (const edge of edgePairs(obj)) drawnEdges.add(guideKey(edge))
      if (obj.kind === 'polygon' && obj.vertices && Object.keys(obj.vertices).length === 3) {
        drawnFaces.add(guideKey(Object.values(obj.vertices).map(p => point3(p))))
      }
    }
    return geometryGuides(objects3D, '3d', point3, drawnEdges, drawnFaces)
  }, [objects3D])
  const pointTargets = useMemo(
    () => getCanvasPointTargets(objects, '3d'),
    [objects],
  )
  const markedAngles = useMemo(() => objects3D.flatMap(({ object }) => {
    if (object.kind !== 'angle' || !object.right_angle) return []
    const [first, vertex, last] = object.points.map(name => object.coordinates[name])
    return first && vertex && last ? [[point3(first), point3(vertex), point3(last)] as [P3, P3, P3]] : []
  }), [objects3D])

  const handlePointClick = (event: any, point: CanvasPointTarget) => {
    // Stop the click itself so neither the grid nor objects behind the
    // point can clear the connection selected by this gesture.
    event.stopPropagation()
    if (selectedStartPoint) {
      // Already have a start point selected
      if (pointReference(selectedStartPoint) === pointReference(point)) {
        // Keep the start point selected when a double click emits another click.
        return
      } else {
        // Clicked a different point - connect them
        event.stopPropagation()
        onConnectPoints?.(pointReference(selectedStartPoint), pointReference(point))
        setSelectedStartPoint(null)
        setHoverTarget(null)
        setLocalSelection(null)
        lastPointPress.current = null
      }
      return
    }

    // No start point selected yet - check for double-click
    const now = Date.now()
    const previous = lastPointPress.current
    if (previous?.name === pointReference(point) && now - previous.time <= 600) {
      event.stopPropagation()
      setSelectedStartPoint(point)
      setLocalSelection(null)
      lastPointPress.current = null
      return
    }
    lastPointPress.current = { name: pointReference(point), time: now }
  }

  const view = useMemo(() => {
    const positions: P3[] = []
    for (const item of objects3D) {
      const object = item.object as unknown as AnyObject
      const includeRadius = (p: P3, r: number) => {
        const delta: P3 = [r, r, r]
        positions.push(subtract3(p, delta), add3(p, delta))
      }
      if (object.vertices && typeof object.vertices === 'object') {
        positions.push(...Object.values(object.vertices).map(value => point3(value)))
      } else if (object.kind === 'point' && object.position) {
        positions.push(point3(object.position))
      } else if (object.kind === 'sphere' && object.center) {
        includeRadius(point3(object.center), object.radius)
      } else if (object.kind === 'plane') {
        includeRadius(point3(object.coordinates?.origin ?? object.origin), 2)
      } else if (object.kind === 'cone') {
        includeRadius(point3(object.coordinates?.center ?? object.center), object.radius)
        positions.push(point3(object.coordinates?.apex ?? object.apex))
      } else if (object.kind === 'cylinder') {
        includeRadius(point3(object.base_center), object.radius)
        includeRadius(point3(object.top_center), object.radius)
      } else if (object.kind === 'line' && Array.isArray(object.points)) {
        positions.push(...object.points.slice(0, 2).map((position: unknown) => point3(position)))
      }
    }
    if (!positions.length) return { center: [0, 0, 0] as P3, radius: 0 }
    const minimum: P3 = [0, 1, 2].map(axis => Math.min(...positions.map(point => point[axis]))) as P3
    const maximum: P3 = [0, 1, 2].map(axis => Math.max(...positions.map(point => point[axis]))) as P3
    const center = scale3(add3(minimum, maximum), .5)
    const radius = Math.max(.1, length3(scale3(subtract3(maximum, minimum), .5)))
    return { center, radius }
  }, [objects3D])
  const axisLength = Math.max(2 * view.radius, 4)
  const axes: Array<{ label: string; point: P3; color: string }> = [
    { label: 'x', point: [axisLength, 0, 0], color: '#b91c1c' },
    { label: 'y', point: [0, axisLength, 0], color: '#15803d' },
    { label: 'z', point: [0, 0, axisLength], color: '#1d4ed8' },
  ]

  const select = (id: string) => {
    setLocalSelection(id)
    onObjectSelect?.(id)
  }
  const clearSelection = () => {
    lastPointPress.current = null
    setLocalSelection(null)
    onObjectSelect?.(null)
    setSelectedStartPoint(null)
    setHoverTarget(null)
  }
  const remove = (id: string) => {
    const message = `hãy xóa đối tượng "${id}" khỏi canvas`
    if (onSendMessage) onSendMessage(message)
    else onRemoveObject?.(id, message)
    setLocalSelection(null)
    onObjectSelect?.(null)
  }

  return <div style={{width:'100%', height:'100%', position:'relative', background:'#F8FAFC'}}>
    <Canvas ref={canvasRef} events={vertexEvents} camera={CAMERA_SETUP} onPointerMissed={clearSelection}>
      <color attach="background" args={['#F8FAFC']}/>
      <ambientLight intensity={0.8}/>
      <directionalLight position={[5,8,5]} intensity={1}/>
      {showGrid && <gridHelper args={[20,20,'#CBD5E1','#E2E8F0']} rotation={[Math.PI / 2, 0, 0]} raycast={() => {}} />}
      {showAxes && axes.map(({ label, point, color }) => <group key={label}>
        <Line points={[scale3(point, -1), point]} color={color} lineWidth={1.5} raycast={() => {}} />
        <Html position={point} style={{ color, fontWeight: 700, pointerEvents: 'none' }}>{label}</Html>
      </group>)}
      {objects3D.map(item => <RenderObject key={item.id} item={item}
        markedAngles={markedAngles}
        selected={activeSelectedId === item.id}
        lineExtensionLength={Math.max(view.radius * 6, 10)}
        onSelect={() => select(item.id)} onRemove={() => remove(item.id)}/>)}
      {guides.flatMap(({faces}) => faces).map(face =>
        <mesh key={guideKey(face)} raycast={() => {}}>
          <bufferGeometry>
            <bufferAttribute attach="attributes-position" args={[new Float32Array(face.flat()), 3]} />
          </bufferGeometry>
          <meshBasicMaterial color="#38BDF8" side={2} transparent opacity={0.18} depthWrite={false} />
        </mesh>)}
      {guides.flatMap(({edges}) => edges).map(edge =>
        <Line key={guideKey(edge)} points={edge} color="#0E7490" lineWidth={2.5} raycast={() => {}} />)}
      {measurementLabels(objects3D, '3d').map(({key, text, position}) =>
        <Html key={key} position={point3(position)} style={{pointerEvents:'none', whiteSpace:'nowrap'}}>
          <span style={{display:'block', transform:'translate(4px,-100%)', color:'#1E40AF',
            background:'rgba(255,255,255,.9)', fontSize:13}}>{text}</span>
        </Html>)}
      {selectedStartPoint && (
        <>
          {pointTargets.map(point => {
            const isStart = pointReference(point) === pointReference(selectedStartPoint)
            return (
              <mesh
                key={`connection-target-${pointReference(point)}`}
                position={point3(point.position)}
                renderOrder={10}
                raycast={() => {}}
              >
                <sphereGeometry args={[isStart ? SELECTED_POINT_RADIUS : POINT_RADIUS, 16, 16]} />
                <meshBasicMaterial
                  color={isStart ? '#2563EB' : '#F59E0B'}
                  transparent
                  opacity={.5}
                  depthTest={false}
                  depthWrite={false}
                />
              </mesh>
            )
          })}
          <Line
            points={[point3(selectedStartPoint.position), hoverTarget ? point3(hoverTarget.position) : point3(selectedStartPoint.position)]}
            color={hoverTarget ? '#16A34A' : '#2563EB'}
            lineWidth={3}
            dashed
            dashSize={.15}
            gapSize={.1}
          />
          <Html position={point3(selectedStartPoint.position)} center style={{ pointerEvents: 'none' }}>
            <span style={{
              whiteSpace: 'nowrap',
              padding: '4px 8px',
              borderRadius: 6,
              background: 'rgba(255,255,255,.95)',
              color: '#1D4ED8',
              fontSize: 12,
            }}>
              Nhấp vào điểm khác để vẽ đường thẳng
            </span>
          </Html>
        </>
      )}
      {pointTargets.map(point => (
        <mesh
          key={`point-target-${pointReference(point)}`}
          userData={{ connectionPoint: true }}
          position={point3(point.position)}
          onPointerDown={(event) => event.stopPropagation()}
          onPointerOver={(event) => {
            event.stopPropagation()
            setHoverTarget(point)
          }}
          onPointerOut={() => setHoverTarget(null)}
          onClick={(event) => handlePointClick(event, point)}
        >
          <sphereGeometry args={[.16, 12, 12]} />
          <meshBasicMaterial transparent opacity={0} depthWrite={false} />
        </mesh>
      ))}
      <OrbitControls ref={controlsRef} makeDefault/>
      <FitCamera center={view.center} radius={view.radius} controlsRef={controlsRef}/>
    </Canvas>
    {contextLost && <Canvas3DStatus message="Kết nối đồ họa 3D bị gián đoạn." onSwitchTo2D={onSwitchTo2D} />}
    {!selectedStartPoint && pointTargets.length > 0 && (
      <div style={{
        position: 'absolute',
        top: 12,
        left: 12,
        zIndex: 5,
        padding: '5px 8px',
        borderRadius: 6,
        background: 'rgba(255,255,255,.9)',
        color: '#64748B',
        fontSize: 12,
        pointerEvents: 'none',
      }}>
        Nhấp đúp vào một điểm để chọn điểm đầu, sau đó nhấp vào điểm khác để nối
      </div>
    )}
    {objects3D.length === 0 && <div style={{position:'absolute',left:0,right:0,top:'50%',textAlign:'center',color:'#94A3B8',pointerEvents:'none'}}>Chưa có đối tượng 3D</div>}
  </div>
}
