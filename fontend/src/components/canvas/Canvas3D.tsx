import { Component, useEffect, useMemo, useRef, useState, type ComponentRef, type ReactNode, type RefObject } from 'react'
import { measurementLabels } from '@/utils/measurementLabels'
import { geometryGuides, guideKey } from '@/utils/geometryGuides'
import type { ToolCanvasInteraction } from './GeometryToolbar'
import { useGeometryDrag } from './useGeometryDrag'
import { Canvas, events, useFrame, useThree, type EventManager, type ThreeEvent } from '@react-three/fiber'
import { OrbitControls, Html, Line } from '@react-three/drei'
import {
  BufferGeometry,
  Float32BufferAttribute,
  Group,
  GreaterDepth,
  type Object3D,
  PerspectiveCamera,
  MOUSE,
  Plane,
  Raycaster,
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
function pickId(object: Object3D | null): string | undefined {
  while (object) {
    if (object.userData.objectId) return object.userData.objectId
    object = object.parent
  }
}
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
  onObjectSelect?: (id: string | null, x?: number, y?: number, additive?: boolean) => void
  selectionIds?: string[]
  interaction?: ToolCanvasInteraction | null
  pointerMode?: 'pan' | 'select'
  viewAction?: {kind:'fit' | 'reset'; token:number}
  selectedObjectId?: string | null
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
const SELECTED = '#2563EB'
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
  if (selected && !obj.display_style?.color) return SELECTED
  const value = obj.display_style?.color ?? obj.style?.color ?? obj.color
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

function FitCamera({ center, radius, controlsRef, action }: {
  center: P3; radius: number; controlsRef: RefObject<ComponentRef<typeof OrbitControls>>; action?: Canvas3DProps['viewAction']
}) {
  const { camera, size } = useThree()
  const lastAction = useRef<number>()
  useEffect(() => {
    const controls = controlsRef.current
    if (!controls || !(camera instanceof PerspectiveCamera) || !size.width || !size.height) return
    const vertical = camera.getEffectiveFOV() * Math.PI / 360
    const horizontal = Math.atan(Math.tan(vertical) * size.width / size.height)
    const distance = radius > 0 ? 1.15 * radius / Math.sin(Math.min(vertical, horizontal)) : 8
    const reset = action?.kind === 'reset' && action.token !== lastAction.current
    lastAction.current = action?.token
    const direction = reset ? CAMERA_DIRECTION : camera.position.clone().sub(controls.target).normalize()
    controls.target.set(...center)
    camera.position.copy(controls.target).addScaledVector(direction.lengthSq() ? direction : CAMERA_DIRECTION, distance)
    camera.far = Math.max(10000, distance + 2 * radius)
    camera.updateProjectionMatrix()
    controls.update()
  }, [camera, center, radius, size.width, size.height, controlsRef, action])
  return null
}

function RenderObject({ item, selected, onSelect, onHover, lineExtensionLength, markedAngles, ghost = false, pointIds }: {
  item: CanvasObjectWithMeta; selected: boolean; onSelect?: (event: ThreeEvent<MouseEvent>) => void
  onHover?: (id: string | null) => void; ghost?: boolean; pointIds?: Set<string>
  lineExtensionLength: number; markedAngles: [P3, P3, P3][]
}) {
  const obj = item.object as unknown as AnyObject
  const color = colorOf(obj, selected, obj.kind === 'point' ? '#DC2626' : '#334155')
  const style = item.object.display_style ?? {}
  const opacity = ghost ? .42 : style.opacity
  const labelVisible = style.label_visible !== false && !ghost
  const standalone = (name: string) => pointIds?.has(item.object.point_ids?.[name] ?? '')
  const width = (regular: number, active: number) => style.stroke_width ?? (selected ? active : regular)
  const appearance = {transparent: opacity !== undefined, opacity: opacity ?? 1}
  const handlers = ghost ? {} : {
    userData:{objectId:item.id},
    onClick:(event: ThreeEvent<MouseEvent>) => { event.stopPropagation(); onSelect?.(event) },
    onPointerOver:(event: ThreeEvent<PointerEvent>) => { event.stopPropagation(); onHover?.(item.id) },
    onPointerOut:() => onHover?.(null),
  }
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
  const solidFaces = useMemo(() => {
    if (!vertices || !['cube','prism','pyramid'].includes(obj.kind)) return []
    const names = Object.keys(vertices)
    const base: string[] = obj.base_order ?? names.slice(0,4)
    const top: string[] = obj.top_order ?? names.slice(4)
    const orders: string[][] = [base]
    if (obj.kind !== 'pyramid') orders.push(top)
    for (let i=0; i<base.length; i++) {
      const j=(i+1)%base.length
      orders.push(obj.kind === 'pyramid' ? [base[i],base[j],obj.apex_name] : [base[i],base[j],top[j],top[i]])
    }
    return orders.flatMap(order => {
      if (order.some(name => !vertices[name])) return []
      const value = planarFace(order.map(name => point3(vertices[name])))
      return value ? [value.geometry] : []
    })
  }, [obj, vertices])
  useEffect(() => () => solidFaces.forEach(geometry => geometry.dispose()), [solidFaces])

  if (obj.kind === 'point') {
    const p = point3(obj.position ?? obj.coordinates?.position)
    const pointName = String(obj.label ?? '')
    return <group {...handlers}>
      <mesh position={p}><sphereGeometry args={[selected ? SELECTED_POINT_RADIUS : POINT_RADIUS, 16, 16]}/><meshStandardMaterial color={color} {...appearance}/></mesh>
      {labelVisible && pointName && <VertexLabel name={pointName} point={p} color={color}/>}
          </group>
  }

  if (obj.kind === 'space_circle' || obj.kind === 'paths') {
    const paths: number[][][] = obj.paths
    return <group {...handlers}>
      {paths.map((path, index) => <Line key={index} points={path.map(position => point3(position))} color={color} lineWidth={width(2.5, 4)} {...appearance} />)}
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
    return <group {...handlers}>
      <Line points={linePoints} color={color} lineWidth={width(3, 5)} {...appearance}
        dashed={obj.geometry_command?.auxiliary || obj.line_style === 'dashed' || obj.line_style === 'dotted'} />
      {obj.arrow && <Line points={[add3(tipBase, wing), b, subtract3(tipBase, wing)]} color={color} lineWidth={width(3, 5)} {...appearance} />}
      {labelVisible && obj.direction && <VertexLabel name={obj.label} point={a} color={color} />}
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
    return <group {...handlers}>
      {face && <mesh geometry={face.geometry}>
        <meshBasicMaterial color={fill} side={2} transparent depthWrite={!hasFill}
          opacity={opacity ?? (hasFill ? .65 : .18)}/>
      </mesh>}
      {!obj.fill_only && edges.map((edge, index) => <Line key={index} points={edge} color={color} lineWidth={width(2.5, 5)} {...appearance}/>)}
      {labelVisible && !obj.fill_only && vertexPositions.filter(([name]) => !standalone(name)).map(([name, position]) => (
        <VertexLabel key={name} name={name} point={position} center={center} color="#111827"/>
      ))}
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
      return <group {...handlers}>
        <RightAngleMark vertex={vertex} first={firstRay} last={lastRay} color={color}
          maximum={Math.min(markerSize, .17 * Math.min(length3(firstRay), length3(lastRay)))} interactive />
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
    return <group {...handlers}>
      <Line points={markerPoints} color={color} lineWidth={width(2.5, 4)} {...appearance}/>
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
    return <group {...handlers}>
      {markLines.map((line, index) => <Line key={index} points={line} color={color} lineWidth={width(2.5, 4)} {...appearance}/>)}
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
    return <group {...handlers}>
      {solidFaces.map((geometry,index) => <mesh key={index} geometry={geometry} renderOrder={-2}>
        <meshBasicMaterial color={color} side={2} transparent opacity={ghost ? .08 : (opacity ?? 1) * .12}
          depthWrite={!ghost && opacity !== 0} polygonOffset polygonOffsetFactor={2} polygonOffsetUnits={2} />
      </mesh>)}
      {edges.map((edge, i) => {
        if (foot && apex && (
          samePoint(edge[0], apex) && samePoint(edge[1], foot) ||
          samePoint(edge[1], apex) && samePoint(edge[0], foot)
        )) return null
        return <group key={i}>
          {!ghost && <Line points={edge} color={color} lineWidth={width(1.6,3)} transparent opacity={(opacity ?? 1)*.45}
            dashed dashSize={.14} gapSize={.11} depthFunc={GreaterDepth} depthWrite={false} renderOrder={1} raycast={() => {}} />}
          <Line points={edge} color={color} lineWidth={width(2.5, 5)} {...appearance}
            transparent depthWrite={false} renderOrder={2} />
        </group>
      })}
      {foot && apex && <Line points={[apex, foot]} color={ALTITUDE_COLOR} lineWidth={width(2.2, 3)} {...appearance}
        dashed dashSize={.16} gapSize={.1} depthTest={false} depthWrite={false} renderOrder={2} />}
      {foot && apex && basePoint && <RightAngleMark vertex={foot} first={subtract3(apex, foot)}
        last={subtract3(basePoint, foot)} color={ALTITUDE_COLOR}
        maximum={.17 * Math.min(Math.abs(height), length3(subtract3(basePoint, foot)))} />}
      {vertexPositions.map(([name, p]) => {
        return <group key={name}>
          <mesh position={p}><sphereGeometry args={[selected ? SELECTED_POINT_RADIUS : POINT_RADIUS, 12, 12]}/><meshStandardMaterial color={color} {...appearance}/></mesh>
          {labelVisible && !standalone(name) && <VertexLabel name={name} point={p} center={center} color="#111827"/>}
        </group>
      })}
          </group>
  }

  if (obj.kind === 'sphere') {
    const center = point3(obj.center ?? obj.coordinates?.center)
    const radius = Number(obj.radius)
    if (!(radius > 0)) return null
    return <group {...handlers}>
      <mesh position={center}><sphereGeometry args={[radius, 32, 20]}/><meshStandardMaterial color={color} wireframe transparent opacity={opacity ?? .65}/></mesh>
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
    return <group {...handlers}>
      <group position={mid} quaternion={orientation}>
        <mesh>
          <cylinderGeometry args={[isCone ? 0 : radius, radius, height, 48]}/>
          <meshStandardMaterial color={color} transparent opacity={opacity ?? .25} depthWrite={false} />
        </mesh>
        <Line points={rim(-height / 2)} color={color} lineWidth={2} />
        {!isCone && <Line points={rim(height / 2)} color={color} lineWidth={2} />}
      </group>
      <Line points={[base, top]} color={color} lineWidth={1.5} dashed dashSize={height / 22} gapSize={height / 35} />
          </group>
  }

  if (obj.kind === 'plane') {
    const origin = point3(obj.coordinates?.origin ?? obj.origin)
    const normal = point3(obj.normal ?? obj.coordinates?.normal, [0, 0, 1])
    const orientation = new Quaternion().setFromUnitVectors(
      new Vector3(0, 0, 1), new Vector3(...normal).normalize(),
    )
    const size = Math.max(6, lineExtensionLength * .4)
    const half = size / 2
    return <group {...handlers}>
      <group position={origin} quaternion={orientation}>
        <mesh>
          <planeGeometry args={[size, size]}/>
          <meshBasicMaterial color={color} side={2} transparent opacity={opacity ?? .16} depthWrite={false} />
        </mesh>
        <Line points={[[-half, -half, 0], [half, -half, 0], [half, half, 0], [-half, half, 0], [-half, -half, 0]]}
          color={color} lineWidth={1.5} />
      </group>
      {labelVisible && obj.label && <VertexLabel name={obj.label} point={origin} color={color} />}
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
  objects: committedObjects,
  onSwitchTo2D,
  showAxes = true,
  showGrid = true,
  onObjectSelect,
  selectedObjectId,
  selectionIds,
  pointerMode,
  interaction,
  viewAction,
  onConnectPoints,
}: Canvas3DProps) {
  const drag = useGeometryDrag(committedObjects, '3d')
  const objects = drag.objects
  const [dragAxis, setDragAxis] = useState<'xy' | 'x' | 'y' | 'z'>('xy')
  const [localSelection, setLocalSelection] = useState<string | null>(null)
  const [selectedStartPoint, setSelectedStartPoint] = useState<CanvasPointTarget | null>(null)
  const [hoverId, setHoverId] = useState<string | null>(null)
  const [overlap, setOverlap] = useState<{x:number; y:number; ids:string[]} | null>(null)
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
  const standalonePoints = useMemo(() => new Set(objects.filter(item => item.object.kind === 'point').map(item => item.id)), [objects])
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
    if (interaction || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) {
      if (point.id) select(point.id, event)
      return
    }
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
    if (point.id) select(point.id, event)
  }

  const view = useMemo(() => {
    const positions: P3[] = []
    for (const item of committedObjects) {
      if (!item.visible || item.object.dimension !== '3d') continue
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
      } else if (Array.isArray(object.paths)) {
        for (const path of object.paths) positions.push(...path.map((position: unknown) => point3(position)))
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
  }, [committedObjects])
  const axisLength = Math.max(2 * view.radius, 4)
  const axisLabelOffset = Math.max(1.45 * view.radius, 2.6)
  const axes: Array<{ label: string; point: P3; color: string }> = [
    { label: 'x', point: [axisLength, 0, 0], color: '#b91c1c' },
    { label: 'y', point: [0, axisLength, 0], color: '#15803d' },
    { label: 'z', point: [0, 0, axisLength], color: '#1d4ed8' },
  ]

  const place = (clientX: number, clientY: number) => {
    const controls = controlsRef.current
    const bounds = canvasRef.current?.getBoundingClientRect()
    if (interaction?.tool !== 'create_point' || !controls || !bounds) return
    const ray = new Raycaster()
    ray.setFromCamera(new Vector2(2 * (clientX-bounds.left)/bounds.width - 1,
      1 - 2 * (clientY-bounds.top)/bounds.height), controls.object)
    const position = ray.ray.intersectPlane(new Plane(new Vector3(0,0,1),0), new Vector3())
    if (position) interaction.place(position.toArray())
  }
  const select = (id: string, event?: ThreeEvent<MouseEvent>) => {
    if (drag.suppressClick()) return
    setOverlap(null)
    if (event?.altKey && canvasRef.current) {
      const ids = [...new Set([id, ...event.intersections.flatMap(hit => {
        const hitId = pickId(hit.object)
        return hitId ? [hitId] : []
      })])]
      if (ids.length > 1) {
        const bounds = canvasRef.current.getBoundingClientRect()
        setOverlap({x:Math.min(event.clientX-bounds.left,bounds.width-140),y:Math.min(event.clientY-bounds.top,bounds.height-100),ids})
        return
      }
    }
    if (interaction) {
      if (interaction.tool === 'create_point' && event) place(event.clientX,event.clientY)
      else interaction.pick(id)
      return
    }
    setLocalSelection(id)
    onObjectSelect?.(id, undefined, undefined, !!(event?.shiftKey || event?.ctrlKey || event?.metaKey))
  }
  const clearSelection = (event: MouseEvent) => {
    if (interaction) { place(event.clientX,event.clientY); return }
    lastPointPress.current = null
    setLocalSelection(null)
    setOverlap(null)
    onObjectSelect?.(null)
    setSelectedStartPoint(null)
    setHoverTarget(null)
  }

  const startPointDrag = (event: ThreeEvent<PointerEvent>, point: CanvasPointTarget) => {
    event.stopPropagation()
    if (interaction || !canvasRef.current || selectedStartPoint) return
    const bounds = canvasRef.current.getBoundingClientRect()
    const anchor = new Vector3(...point3(point.position))
    const normal = new Vector3(0, 0, 1)
    const plane = new Plane().setFromNormalAndCoplanarPoint(normal, anchor)
    const axis = new Vector3(Number(dragAxis === 'x'), Number(dragAxis === 'y'), Number(dragAxis === 'z'))
    const raycaster = new Raycaster()
    const pointerNdc = new Vector2()
    const hit = new Vector3()
    const offset = new Vector3()
    const toWorld = (pointer: PointerEvent) => {
      pointerNdc.set(2 * (pointer.clientX - bounds.left) / bounds.width - 1,
        1 - 2 * (pointer.clientY - bounds.top) / bounds.height)
      raycaster.setFromCamera(pointerNdc, event.camera)
      const { ray } = raycaster
      if (dragAxis === 'xy') return ray.intersectPlane(plane, hit)?.toArray() ?? null
      const direction = ray.direction.dot(axis)
      const denominator = 1 - direction * direction
      if (denominator < 1e-6) return null
      offset.subVectors(ray.origin, anchor)
      const t = (offset.dot(axis) - direction * offset.dot(ray.direction)) / denominator
      return hit.copy(anchor).addScaledVector(axis, t).toArray()
    }
    const initial = toWorld(event.nativeEvent)
    if (!initial) return
    const controls = controlsRef.current
    if (drag.start(event.nativeEvent, point, pointer => {
      const position = toWorld(pointer)
      return position?.map((coordinate, index) => coordinate - initial[index] + point.position[index]) ?? null
    }, () => { if (controls) controls.enabled = true })) {
      if (controls) controls.enabled = false
    }
  }

  return <div style={{width:'100%', height:'100%', position:'relative', background:'#F8FAFC'}}>
    <Canvas ref={canvasRef} events={vertexEvents} camera={CAMERA_SETUP} onPointerMissed={event => { if (!drag.suppressClick()) clearSelection(event) }}>
      <color attach="background" args={['#F8FAFC']}/>
      <ambientLight intensity={0.8}/>
      <directionalLight position={[5,8,5]} intensity={1}/>
      {showGrid && <>
        <mesh position={[0,0,-.002]} raycast={() => {}}>
          <planeGeometry args={[20,20]} />
          <meshBasicMaterial color="#c9d8ed" transparent opacity={.19} depthWrite={false} side={2} />
        </mesh>
        <gridHelper args={[20,20,'#c4d3e7','#d4deed']} rotation={[Math.PI / 2, 0, 0]} raycast={() => {}} />
      </>}
      {showAxes && axes.map(({ label, point, color }) => <group key={label}>
        <Line points={[scale3(point, -1), point]} color={color} lineWidth={1.5} raycast={() => {}} />
        <Html position={scale3(point,axisLabelOffset/axisLength)} style={{ color, fontWeight: 700, pointerEvents: 'none' }}>{label}</Html>
      </group>)}
      {objects3D.map(item => <RenderObject key={item.id} item={item} pointIds={standalonePoints}
        markedAngles={markedAngles}
        selected={activeSelectedId === item.id || !!selectionIds?.includes(item.id) || hoverId === item.id}
        lineExtensionLength={Math.max(30, view.radius * 12)}
        onSelect={event => select(item.id,event)} onHover={setHoverId}/>)}
      {interaction?.preview.map(item => <RenderObject key={item.id} item={item} selected={false} ghost
        markedAngles={[]} lineExtensionLength={Math.max(30, view.radius * 12)}/>)}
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
      {drag.ghost && <mesh position={point3(drag.ghost)} raycast={() => {}}>
        <sphereGeometry args={[.12, 12, 12]} />
        <meshBasicMaterial color="#2563EB" opacity={.6} transparent />
      </mesh>}
      {pointTargets.map(point => (
        <mesh
          key={`point-target-${pointReference(point)}`}
          userData={{ connectionPoint: true, objectId:point.id }}
          position={point3(point.position)}
          onPointerDown={event => startPointDrag(event, point)}
          onPointerOver={(event) => {
            event.stopPropagation()
            setHoverTarget(point)
            setHoverId(point.id ?? null)
          }}
          onPointerOut={() => { setHoverTarget(null); setHoverId(null) }}
          onClick={event => { if (!drag.suppressClick()) handlePointClick(event, point) }}
        >
          <sphereGeometry args={[.16, 12, 12]} />
          <meshBasicMaterial transparent opacity={0} depthWrite={false} />
        </mesh>
      ))}
      <OrbitControls ref={controlsRef} makeDefault mouseButtons={{LEFT:pointerMode === 'select' ? MOUSE.PAN : MOUSE.ROTATE,MIDDLE:MOUSE.DOLLY,RIGHT:MOUSE.PAN}}/>
      <FitCamera center={view.center} radius={view.radius} controlsRef={controlsRef} action={viewAction}/>
    </Canvas>
    {overlap && <div className="vm-overlap" style={{left:overlap.x,top:overlap.y}} aria-label="Đối tượng trùng vùng">
      {overlap.ids.map(id => <button key={id} onClick={() => select(id)}>{objects3D.find(item => item.id === id)?.object.label ?? id}</button>)}
    </div>}
    <label className="absolute bottom-3 right-3 rounded bg-white px-2 py-1 text-sm shadow">
      Kéo theo{' '}
      <select aria-label="Hướng kéo điểm 3D" value={dragAxis}
        onChange={event => setDragAxis(event.target.value as typeof dragAxis)}>
        <option value="xy">Mặt phẳng XY</option>
        <option value="x">Trục X</option>
        <option value="y">Trục Y</option>
        <option value="z">Trục Z</option>
      </select>
    </label>
    {drag.error && <button className="absolute bottom-14 right-3 rounded bg-red-50 px-3 py-2 text-sm text-red-800"
      role="alert" onClick={drag.clearError}>{drag.error} ×</button>}
    {contextLost && <Canvas3DStatus message="Kết nối đồ họa 3D bị gián đoạn." onSwitchTo2D={onSwitchTo2D} />}
    {objects3D.length === 0 && <div style={{position:'absolute',left:0,right:0,top:'50%',textAlign:'center',color:'#94A3B8',pointerEvents:'none'}}>Chưa có đối tượng 3D</div>}
  </div>
}
