import React, { useEffect, useMemo, useRef, useState } from 'react'
import { measurementLabels } from '@/utils/measurementLabels'
import { geometryGuides, guideKey } from '@/utils/geometryGuides'

import {
  Stage,
  Layer,
  Line,
  Arrow,
  Circle,
  Text,
  Rect,
} from 'react-konva'

import type {
  AngleObject,
  CanvasObjectWithMeta,
  EqualSegmentsObject,
  FunctionObject,
  ObjectStyle,
} from '@/types'
import {
  canvasPointMarkerKey,
  getCanvasPointMarkerOwners,
  getCanvasPointTargets,
  pointReference,
  type CanvasPointTarget,
} from '@/utils/canvasPointTargets'

// ============================================================
// STYLE: màu và kiểu nét do backend trả về
// ============================================================

const HEX_COLOR_PATTERN = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/
const MIN_SCALE = 1e-9
const MAX_SCALE = 200
const formatNumber = new Intl.NumberFormat('vi-VN', { maximumSignificantDigits: 6, useGrouping: false })

type GraphMarker = NonNullable<FunctionObject['markers']>[number]

function isExtremum({ label, open }: GraphMarker) {
  return !open && (label === 'Cực đại' || label === 'Cực tiểu')
}

function gridTicks(start: number, end: number, scale: number): number[] {
  const target = 38 / scale
  const power = 10 ** Math.floor(Math.log10(target))
  const multiple = [1, 2, 5, 10].find(value => value * power >= target) ?? 10
  const step = multiple * power
  const first = Math.ceil(start / step)
  if (!Number.isSafeInteger(first)) return []
  const count = Math.min(200, Math.floor(end / step) - first + 1)
  return Array.from({ length: count }, (_, index) => (first + index) * step).filter(value => value !== 0)
}

function resolveColor(
  color: string | undefined,
  fallback: string
): string {
  return typeof color === 'string' &&
    HEX_COLOR_PATTERN.test(color.trim())
    ? color.trim()
    : fallback
}

function getDash(
  lineStyle: string | undefined,
  strokeWidth: number
): number[] | undefined {
  if (lineStyle === 'dashed') {
    return [strokeWidth * 4, strokeWidth * 3]
  }

  if (lineStyle === 'dotted') {
    return [0.1, strokeWidth * 3]
  }

  return undefined
}

function clipInfiniteLine(
  first: [number, number],
  second: [number, number],
  width: number,
  height: number,
  ray = false,
): [[number, number], [number, number]] | null {
  const [x, y] = first
  const dx = second[0] - x
  const dy = second[1] - y
  if (![x, y, dx, dy].every(Number.isFinite)) return null
  const intersections: Array<[number, number]> = []
  const addIfInside = (candidateX: number, candidateY: number) => {
    if (ray && (candidateX - x) * dx + (candidateY - y) * dy < -1e-6) return
    if (
      candidateX < -1e-6 || candidateX > width + 1e-6
      || candidateY < -1e-6 || candidateY > height + 1e-6
    ) return
    const point: [number, number] = [
      Math.min(width, Math.max(0, candidateX)),
      Math.min(height, Math.max(0, candidateY)),
    ]
    if (!intersections.some(([px, py]) => Math.hypot(px - point[0], py - point[1]) < 1e-6)) {
      intersections.push(point)
    }
  }

  if (ray) addIfInside(x, y)
  if (dx !== 0) {
    for (const edgeX of [0, width]) {
      const t = (edgeX - x) / dx
      addIfInside(edgeX, y + t * dy)
    }
  }
  if (dy !== 0) {
    for (const edgeY of [0, height]) {
      const t = (edgeY - y) / dy
      addIfInside(x + t * dx, edgeY)
    }
  }

  return intersections.length >= 2
    ? [intersections[0], intersections[1]]
    : null
}

// ============================================================
// PROPS
// ============================================================

interface Canvas2DProps {
  objects: CanvasObjectWithMeta[]
  width?: number
  height?: number
  showAxes?: boolean
  // Props truyền từ state global (Zustand)
  onObjectSelect?: (id: string | null, x: number, y: number) => void
  selectedObjectId?: string | null
  onRemoveObject?: (id: string, message?: string) => void
  onSendMessage?: (message: string) => void
  onConnectPoints?: (start: string, end: string) => void
}

// ============================================================
// OBJECT INTERFACES
// ============================================================

interface LineObject extends ObjectStyle {
  id: string
  kind: 'line'
  dimension: '2d'
  points: [number, number][]
  extent?: 'segment' | 'infinite' | 'ray'
  arrow?: boolean
  label?: string
  style?: ObjectStyle
}

interface PolygonObject {
  id: string
  kind: 'polygon'
  dimension: '2d'
  label?: string
  vertices: string[]
  coordinates: Record<string, [number, number] | number[]>
  edges?: { start: string; end: string }[]
  role?: string
  style?: {
    color?: string
    line_style?: 'solid' | 'dashed' | 'dotted'
    fill?: string
    fill_color?: string
    stroke_width?: number
  }
  constraints?: unknown[]
}

// ============================================================
// CANVAS 2D
// ============================================================

export default function Canvas2D({
  objects,
  width = 800,
  height = 600,
  showAxes = true,
  onObjectSelect,
  selectedObjectId,
  onRemoveObject,
  onSendMessage,
  onConnectPoints,
}: Canvas2DProps) {

  const containerRef = useRef<HTMLDivElement>(null)
  const [viewportSize, setViewportSize] = useState({ width, height })

  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    const observer = new ResizeObserver(([entry]) => {
      const { width: nextWidth, height: nextHeight } = entry.contentRect
      if (nextWidth <= 0 || nextHeight <= 0) return
      setViewportSize(current =>
        current.width === nextWidth && current.height === nextHeight
          ? current
          : { width: nextWidth, height: nextHeight },
      )
    })

    observer.observe(container)
    return () => observer.disconnect()
  }, [])

  const canvasWidth = viewportSize.width
  const canvasHeight = viewportSize.height

  // Local state dự phòng (nếu không dùng Zustand cho việc selection UI point)
  const [localSelection, setLocalSelection] = useState<{id: string, x: number, y: number} | null>(null)
  
  const activeSelectedId = selectedObjectId !== undefined ? selectedObjectId : localSelection?.id
  const menuPosition = localSelection?.id === activeSelectedId ? localSelection : null

  const [scale, setScale] = useState(40)
  const [verticalRatio, setVerticalRatio] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [isDragging, setIsDragging] = useState(false)
  const [dragStart, setDragStart] = useState({ x: 0, y: 0 })
  const [selectedStartPoint, setSelectedStartPoint] = useState<CanvasPointTarget | null>(null)
  const lastPointPress = useRef<{ name: string; time: number } | null>(null)

  const objects2D = useMemo(() => {
    return objects.filter(
      item =>
        item.visible &&
        item.object.dimension === '2d'
    )
  }, [objects])
  const extrema = useMemo(() => objects2D.flatMap(({ object }) =>
    object.kind === 'function' ? (object.markers ?? []).filter(isExtremum) : []
  ), [objects2D])
  const pointTargets = useMemo(
    () => getCanvasPointTargets(objects, '2d'),
    [objects],
  )

  const pointMarkerOwners = useMemo(() => getCanvasPointMarkerOwners(objects2D), [objects2D])

  const plotView = useMemo(() => {
    const latest = [...objects2D].reverse().find(({ object }) =>
      object.kind === 'function' || object.kind === 'area_between' || object.kind === 'histogram')
    if (!latest) return null
    const histogram = latest.object.kind === 'histogram'
    const stretch = histogram && objects2D.every(({ object }) => object.kind === 'histogram')
    const xs: number[] = []
    const ys: number[] = []
    for (const { object } of objects2D) {
      if (histogram && object.kind === 'histogram') {
        for (const bar of object.bars) {
          xs.push(bar.lower, bar.upper)
          ys.push(0, bar.height)
        }
      } else if (!histogram && object.kind === 'area_between') {
        for (const band of object.bands) {
          for (const [x, y, otherY] of band) {
            xs.push(x)
            ys.push(y, otherY)
          }
        }
      } else if (!histogram && object.kind === 'function') {
        const points = object.segments?.flat() ?? object.points ?? []
        const markers = object.markers ?? []
        if (objects2D.length === 1 && (object.segments?.length ?? 1) === 1 && !object.guides?.length) {
          const lower = Math.min(...extrema.map(({ position }) => position[1]))
          const upper = Math.max(...extrema.map(({ position }) => position[1]))
          if (lower < upper) {
            const margin = (upper - lower) / 2
            for (const [x, y] of points) {
              if (y >= lower - margin && y <= upper + margin) xs.push(x)
            }
            for (const { position: [x, y] } of markers) {
              xs.push(x)
              ys.push(y)
            }
            continue
          }
        }
        const orderedY = points.map(([, y]) => y).sort((a, b) => a - b)
        const low = Math.floor(orderedY.length * .12)
        if (orderedY.length) ys.push(orderedY[low], orderedY[orderedY.length - 1 - low])
        for (const [x] of points) xs.push(x)
        for (const marker of markers) ys.push(marker.position[1])
      }
    }
    const xBounds = xs.reduce(([low, high], x) => [Math.min(low, x), Math.max(high, x)], [Infinity, -Infinity])
    const yBounds = ys.reduce(([low, high], y) => [Math.min(low, y), Math.max(high, y)], [Infinity, -Infinity])
    if (![...xBounds, ...yBounds].every(Number.isFinite)) return null
    return { id: latest.id, xBounds, yBounds, stretch }
  }, [objects2D, extrema])

  const fitPlot = React.useCallback(() => {
    if (!plotView) {
      setScale(40)
      setVerticalRatio(1)
      setPan({ x: 0, y: 0 })
      return
    }
    const { xBounds: [left, right], yBounds: [bottom, top], stretch } = plotView
    const fitX = canvasWidth * .8 / Math.max(1e-6, right - left)
    const fitY = canvasHeight * .74 / Math.max(stretch ? 1e-6 : 2, top - bottom)
    const nextScale = Math.max(MIN_SCALE, Math.min(stretch ? fitX : Math.min(fitX, fitY), MAX_SCALE))
    const nextScaleY = stretch ? Math.max(MIN_SCALE, Math.min(fitY, 1e7)) : nextScale
    setScale(nextScale)
    setVerticalRatio(nextScaleY / nextScale)
    setPan({ x: -(left / 2 + right / 2) * nextScale, y: (bottom / 2 + top / 2) * nextScaleY })
  }, [plotView, canvasWidth, canvasHeight])

  const lastPlot = useRef<string | null>(null)
  useEffect(() => {
    const key = plotView ? `${plotView.id}:${plotView.stretch}:${canvasWidth}:${canvasHeight}` : null
    if (lastPlot.current === key) return
    lastPlot.current = key
    fitPlot()
  }, [plotView, fitPlot, canvasWidth, canvasHeight])

  const originX = canvasWidth / 2 + pan.x
  const guideEdges = useMemo(() => geometryGuides(objects2D, '2d', ([x,y]) => [x,y,0])
    .flatMap(layer => layer.edges), [objects2D])
  const originY = canvasHeight / 2 + pan.y
  const scaleY = scale * verticalRatio

  const toCanvasPoint = (x: number, y: number): [number, number] => {
    return [originX + x * scale, originY - y * scaleY]
  }

  // ==========================================================
  // XỬ LÝ CHỌN ĐỐI TƯỢNG (CLICK VÀO SHAPE)
  // ==========================================================
  const handleObjectClick = (e: any, id: string) => {
    e.cancelBubble = true; // Ngăn chặn sự kiện click lan ra nền (stage)
    const stage = e.target.getStage();
    const pointer = stage.getPointerPosition();
    
    if (pointer) {
      if (onObjectSelect) {
        onObjectSelect(id, pointer.x, pointer.y);
      }
      setLocalSelection({ id, x: pointer.x, y: pointer.y });
    }
  }

  // Bấm vào nền -> Bỏ chọn
  const handleStageClick = (_e: any) => {
    // Mọi click không bị shape chặn đều được xem là click vùng trống.
    if (onObjectSelect) onObjectSelect(null, 0, 0)
    setLocalSelection(null)
    setSelectedStartPoint(null)
  }

  // Grid
  const gridLines = useMemo(() => {
    const lines: React.ReactNode[] = []
    for (const x of gridTicks(-originX / scale, (canvasWidth - originX) / scale, scale)) {
      const [canvasX] = toCanvasPoint(x, 0)
      lines.push(
        <Line key={`grid-x-${x}`} points={[canvasX, 0, canvasX, canvasHeight]} stroke="#E2E8F0" strokeWidth={1} />
      )
    }

    for (const y of gridTicks((originY - canvasHeight) / scaleY, originY / scaleY, scaleY)) {
      const [, canvasY] = toCanvasPoint(0, y)
      lines.push(
        <Line key={`grid-y-${y}`} points={[0, canvasY, canvasWidth, canvasY]} stroke="#E2E8F0" strokeWidth={1} />
      )
    }
    return lines
  }, [canvasWidth, canvasHeight, originX, originY, scale, scaleY])


  const axisLabels = useMemo(() => {
    const labels: React.ReactNode[] = []
    const labelX = Math.max(4, Math.min(canvasWidth - 55, originX + 8))
    const labelY = Math.max(4, Math.min(canvasHeight - 42, originY + 6))
    const projectedX = new Map<number, { x: number; labelY: number }>()
    const projectedY = new Map<number, { y: number; labelOnLeft: boolean }>()
    for (const { position: [x, y] } of extrema) {
      const [canvasX, canvasY] = toCanvasPoint(x, y)
      if (canvasX < 0 || canvasX > canvasWidth || canvasY < 0 || canvasY > canvasHeight) continue
      const projectionLabelY = y < 0 ? originY - 18 : originY + 6
      if (x !== 0 && originY >= 0 && originY <= canvasHeight
          && projectionLabelY >= 0 && projectionLabelY + 12 <= canvasHeight) {
        projectedX.set(x, { x: canvasX, labelY: projectionLabelY })
      }
      if (y !== 0 && originX >= 0 && originX <= canvasWidth) {
        projectedY.set(y, { y: canvasY, labelOnLeft: originX >= 74 && (x >= 0 || originX > canvasWidth - 74) })
      }
    }
    for (const x of gridTicks(-originX / scale, (canvasWidth - originX) / scale, scale)) {
      const [canvasX] = toCanvasPoint(x, 0)
      if (canvasX < 10 || canvasX > canvasWidth - 25) continue
      if ([...projectedX.values()].some(({ x, labelY: y }) =>
        Math.abs(x - canvasX) < 24 && Math.abs(y - labelY) < 12)) continue
      if (projectedX.has(x)) continue
      labels.push(<Text key={`label-x-${x}`} x={canvasX + 4} y={labelY} text={formatNumber.format(x)} fontSize={11} fill="#64748B" />)
    }

    for (const y of gridTicks((originY - canvasHeight) / scaleY, originY / scaleY, scaleY)) {
      const [, canvasY] = toCanvasPoint(0, y)
      if (canvasY < 15 || canvasY > canvasHeight - 15) continue
      if ([...projectedY.values()].some(({ y }) => Math.abs(y - canvasY) < 13)) continue
      labels.push(<Text key={`label-y-${y}`} x={labelX} y={canvasY - 7} text={formatNumber.format(y)} fontSize={11} fill="#64748B" />)
    }

    for (const [value, { x, labelY: y }] of projectedX) {
      labels.push(<Text key={`extremum-x-${value}`} x={Math.max(0, Math.min(canvasWidth - 68, x - 34))}
        y={y} width={68} align="center" text={formatNumber.format(value)} fontSize={12}
        fontStyle="bold" fill="#334155" listening={false} />)
    }
    for (const [value, { y, labelOnLeft }] of projectedY) {
      labels.push(<Text key={`extremum-y-${value}`} x={labelOnLeft ? originX - 74 : originX + 6}
        y={Math.max(0, Math.min(canvasHeight - 12, y - 6))} width={68} align={labelOnLeft ? 'right' : 'left'}
        text={formatNumber.format(value)} fontSize={12} fontStyle="bold" fill="#334155" listening={false} />)
    }

    return labels
  }, [canvasWidth, canvasHeight, originX, originY, scale, scaleY, extrema])


  const handleWheel = (event: any) => {
    event.evt.preventDefault()
    const stage = event.target.getStage()
    if (!stage) return
    const pointer = stage.getPointerPosition()
    if (!pointer) return

    const oldScale = scale
    const zoomFactor = event.evt.deltaY < 0 ? 1.1 : 1 / 1.1
    const newScale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, oldScale * zoomFactor))
    const mathX = (pointer.x - originX) / oldScale
    const mathY = (originY - pointer.y) / oldScale
    const newOriginX = pointer.x - mathX * newScale
    const newOriginY = pointer.y + mathY * newScale

    setScale(newScale)
    setPan({ x: newOriginX - canvasWidth / 2, y: newOriginY - canvasHeight / 2 })
    
    // Nếu đang chọn menu, cuộn chuột làm mất vị trí => bỏ chọn
    setLocalSelection(null);
    setSelectedStartPoint(null);
  }

  const handleMouseDown = (event: any) => {
    const target = event.target
    const stage = target.getStage()

    if (
      target !== stage &&
      target.getClassName?.() !== 'Line' &&
      target.getClassName?.() !== 'Rect'
    ) {
      return
    }
    const pointer = stage.getPointerPosition()
    if (!pointer) return

    setIsDragging(true)
    setDragStart({ x: pointer.x, y: pointer.y })
  }

  const handleMouseMove = (event: any) => {
    const stage = event.target.getStage()
    if (!stage) return
    const pointer = stage.getPointerPosition()
    if (!pointer) return

    if (!isDragging) return
    const dx = pointer.x - dragStart.x
    const dy = pointer.y - dragStart.y
    setPan(current => ({ x: current.x + dx, y: current.y + dy }))
    setDragStart({ x: pointer.x, y: pointer.y })
    
    setLocalSelection(null); // Kéo di chuyển -> ẩn menu
  }

  const handlePointTargetClick = (
    event: any,
    point: CanvasPointTarget,
  ) => {
    // Consume the completed click as well as pointer-down: otherwise the
    // stage clears the start point immediately after the second press.
    event.cancelBubble = true
    if (selectedStartPoint) {
      // Already have a start point selected
      if (pointReference(selectedStartPoint) === pointReference(point)) {
        // Repeated clicks on the start point must not cancel the connection.
        return
      } else {
        // Clicked a different point - connect them
        event.cancelBubble = true
        onConnectPoints?.(pointReference(selectedStartPoint), pointReference(point))
        setSelectedStartPoint(null)
        setLocalSelection(null)
        lastPointPress.current = null
      }
      return
    }

    // No start point selected yet - check for double-click
    const now = Date.now()
    const previous = lastPointPress.current
    if (previous?.name === pointReference(point) && now - previous.time <= 600) {
      event.cancelBubble = true
      setSelectedStartPoint(point)
      setLocalSelection(null)
      lastPointPress.current = null
      return
    }
    lastPointPress.current = { name: pointReference(point), time: now }
  }

  const handleMouseUp = (_event: any) => {
    setIsDragging(false)
  }

  const resetView = () => {
    fitPlot()
    onObjectSelect?.(null, 0, 0)
    setLocalSelection(null)
    setSelectedStartPoint(null)
  }

  const hasObjects = objects2D.length > 0
  
  // Hàm trợ giúp để quyết định màu khi vẽ
  const getRenderColor = (objId: string, originalColor: string, fallback: string) => {
    if (activeSelectedId === objId) {
      return '#9CA3AF' // Trạng thái xám khi được chọn
    }
    return resolveColor(originalColor, fallback)
  }

  return (
    <div
      style={{
        width: '100%',
        height: '100%',
        position: 'relative',
        overflow: 'hidden',
        background: '#F8FAFC',
      }}
      ref={containerRef}
    >
      <Stage
        width={canvasWidth}
        height={canvasHeight}
        onWheel={handleWheel}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseUp}
        onClick={handleStageClick}
        style={{ cursor: selectedStartPoint ? 'crosshair' : isDragging ? 'grabbing' : 'grab' }}
      >
        <Layer>
          <Rect name="canvas-background" x={0} y={0} width={canvasWidth} height={canvasHeight} fill="#F8FAFC" />
          {gridLines}

          {showAxes && (
            <>
              <Line points={[0, originY, canvasWidth, originY]} stroke="#000000" strokeWidth={1.8} />
              <Line points={[canvasWidth - 12, originY - 6, canvasWidth, originY, canvasWidth - 12, originY + 6]} stroke="#000000" strokeWidth={2} lineCap="round" lineJoin="round" />
              <Line points={[originX, 0, originX, canvasHeight]} stroke="#000000" strokeWidth={1.8} />
              <Line points={[originX - 6, 12, originX, 0, originX + 6, 12]} stroke="#000000" strokeWidth={2} lineCap="round" lineJoin="round" />

              <Text x={Math.min(canvasWidth - 25, Math.max(8, originX + 10))} y={8} text="Y" fontSize={16} fontStyle="bold" fill="#475569" />
              <Text x={canvasWidth - 30} y={Math.min(canvasHeight - 22, Math.max(8, originY - 24))} text="X" fontSize={16} fontStyle="bold" fill="#475569" />
              {axisLabels}

              {originX >= 0 && originX <= canvasWidth && originY >= 0 && originY <= canvasHeight && (
                <Text x={originX + 7} y={originY + 7} text="0" fontSize={11} fill="#475569" />
              )}
            </>
          )}

          {/* OBJECTS */}
          {objects2D.map(item => {
            const isSelected = activeSelectedId === item.id;
            
            // ---------------- FUNCTION ----------------
            if (item.object.kind === 'function') {
              const graph = item.object
              const segments = graph.segments ?? (graph.points ? [graph.points] : [])
              const currentColor = getRenderColor(item.id, graph.color || '', '#4F46E5')

              return (
                <React.Fragment key={item.id}>
                  {graph.guides?.map((guide, index) => {
                    const tangent = 'role' in guide && guide.role === 'tangent'
                    const ends = 'x' in guide
                      ? [toCanvasPoint(guide.x, 0), toCanvasPoint(guide.x, 1)] as const
                      : [toCanvasPoint(0, guide.intercept), toCanvasPoint(1, guide.intercept + guide.slope)] as const
                    const clipped = clipInfiniteLine(...ends, canvasWidth, canvasHeight)
                    if (!clipped) return null
                    const color = tangent ? '#b45309' : '#64748b'
                    const [start] = clipped
                    const label = tangent ? 'Tiếp tuyến' : 'x' in guide
                      ? `x = ${formatNumber.format(guide.x)}`
                      : guide.slope === 0 ? `y = ${formatNumber.format(guide.intercept)}` : 'Tiệm cận xiên'
                    return <React.Fragment key={index}>
                      <Line points={clipped.flat()} stroke={color} dash={tangent ? undefined : [7, 5]}
                        strokeWidth={2} listening={false} />
                      <Text x={Math.min(start[0] + 5, canvasWidth - 90)} y={Math.max(4, start[1] - 15)}
                        text={label} fontSize={12} fill={color} listening={false} />
                    </React.Fragment>
                  })}
                  {showAxes && graph.markers?.filter(isExtremum).map(({ position }) => {
                    if (position.includes(0)) return null
                    const [x, y] = toCanvasPoint(...position)
                    if (x < 0 || x > canvasWidth || y < 0 || y > canvasHeight) return null
                    return <Line key={`projection-${position.join(',')}`} points={[x, originY, x, y, originX, y]}
                      stroke="#64748b" strokeWidth={1.3} dash={[5, 4]} listening={false} />
                  })}
                  {segments.filter(segment => segment.length >= 2).map((segment, index) => (
                    <Line key={index}
                      points={segment.flatMap(([x, y]) => toCanvasPoint(x, y))}
                      stroke={currentColor} dash={getDash(graph.line_style, 2.5)}
                      strokeWidth={isSelected ? 4 : 2.5}
                      lineCap="round" lineJoin="round" hitStrokeWidth={10}
                      onClick={(e) => handleObjectClick(e, item.id)}
                      onTap={(e) => handleObjectClick(e, item.id)}
                    />
                  ))}
                  {graph.markers?.map(marker => {
                    const { position, label, open } = marker
                    const [x, y] = toCanvasPoint(...position)
                    const extremum = isExtremum(marker)
                    if (extremum && (x < 0 || x > canvasWidth || y < 0 || y > canvasHeight)) return null
                    const preferredLabelY = label === 'Cực tiểu' ? y + 8 : y - 20
                    const labelY = preferredLabelY < 4 ? y + 8
                      : preferredLabelY > canvasHeight - 16 ? y - 20 : preferredLabelY
                    const showCoordinates = !showAxes || !extremum || originX < 0 || originX > canvasWidth
                      || originY < 18 || originY > canvasHeight - 18
                    return <React.Fragment key={label + position.join(',')}>
                      <Circle x={x} y={y} radius={extremum ? 5 : 4} fill={open ? '#F8FAFC' : currentColor}
                        stroke={open ? currentColor : 'white'} strokeWidth={open ? 2 : 1}
                        onClick={e => handleObjectClick(e, item.id)} onTap={e => handleObjectClick(e, item.id)} />
                      {!showCoordinates ? (
                        <Text x={Math.max(0, Math.min(canvasWidth - 76, x - 38))}
                          y={Math.max(4, Math.min(canvasHeight - 16, labelY))} width={76} align="center"
                          text={label} fill="#1e293b" fontSize={12} fontStyle="bold" listening={false} />
                      ) : (
                        <Text x={x + 6} y={y - 16} fill="#1e293b" fontSize={12} listening={false}
                          text={`${label} (${position.map(value => formatNumber.format(value)).join('; ')})`} />
                      )}
                    </React.Fragment>
                  })}
                </React.Fragment>
              )
            }

            if (item.object.kind === 'area_between') {
              const area = item.object
              const color = getRenderColor(item.id, area.color || '', '#0f766e')
              return <React.Fragment key={item.id}>
                {area.bands.map((band, index) => {
                  const first = band.flatMap(([x, y]) => toCanvasPoint(x, y))
                  const second = band.flatMap(([x, , y]) => toCanvasPoint(x, y))
                  const outline = first.concat([...band].reverse().flatMap(([x, , y]) => toCanvasPoint(x, y)))
                  return <React.Fragment key={index}>
                    <Line points={outline} closed fill={color} opacity={isSelected ? .3 : .2}
                      onClick={e => handleObjectClick(e, item.id)} onTap={e => handleObjectClick(e, item.id)} />
                    <Line points={first} stroke={color} strokeWidth={2.5} listening={false} />
                    <Line points={second} stroke="#b45309" strokeWidth={2.5} listening={false} />
                  </React.Fragment>
                })}
              </React.Fragment>
            }

            if (item.object.kind === 'histogram') {
              const histogram = item.object
              const color = getRenderColor(item.id, histogram.color || '', '#2563eb')
              return <React.Fragment key={item.id}>
                <Text x={12} y={12} text={histogram.y_label} fontSize={13} fill="#1e293b" listening={false} />
                {histogram.bars.map(({ lower, upper, frequency, height }) => {
                  const [x, y] = toCanvasPoint(lower, height)
                  const width = (upper - lower) * scale
                  return <React.Fragment key={lower}>
                    <Rect x={x} y={y} width={width} height={originY - y}
                      fill={color} stroke={color} strokeWidth={1} opacity={isSelected ? .6 : .4}
                      onClick={e => handleObjectClick(e, item.id)} onTap={e => handleObjectClick(e, item.id)} />
                    {width >= 24 && <Text x={x} y={y - 16} width={width}
                      align="center" text={String(frequency)} fill="#1e293b" fontSize={12} listening={false} />}
                  </React.Fragment>
                })}
              </React.Fragment>
            }

            // ---------------- POLYGON ----------------
            if (item.object.kind === 'polygon') {
              const polygon = item.object as unknown as PolygonObject
              if (!Array.isArray(polygon.vertices) || polygon.vertices.length < 3 || !polygon.coordinates) return null

              const polygonPoints: number[] = []
              const vertexCoordinates: Array<{ name: string; x: number; y: number }> = []

              for (const vertex of polygon.vertices) {
                const coordinate = polygon.coordinates[vertex]
                if (!Array.isArray(coordinate) || coordinate.length < 2) return null
                const [canvasX, canvasY] = toCanvasPoint(coordinate[0], coordinate[1])
                polygonPoints.push(canvasX, canvasY)
                vertexCoordinates.push({ name: vertex, x: coordinate[0], y: coordinate[1] })
              }
              const centroid = vertexCoordinates.reduce(
                (sum, vertex) => ({
                  x: sum.x + vertex.x / vertexCoordinates.length,
                  y: sum.y + vertex.y / vertexCoordinates.length,
                }),
                { x: 0, y: 0 },
              )

              const currentColor = getRenderColor(item.id, polygon.style?.color || '', '#64748B')
              const polygonLineWidth = Math.max(1, polygon.style?.stroke_width ?? 2.5)
              let polygonFill = resolveColor(polygon.style?.fill_color ?? polygon.style?.fill, '#64748B')
              if (isSelected) polygonFill = '#D1D5DB' // Xám nhạt cho nền khối đa giác khi bị chọn
              const hasFill = Boolean(polygon.style?.fill_color || polygon.style?.fill)

              return (
                <React.Fragment key={item.id}>
                  <Line
                    points={polygonPoints}
                    closed
                    stroke={currentColor}
                    strokeWidth={isSelected ? polygonLineWidth + 2 : polygonLineWidth}
                    dash={getDash(polygon.style?.line_style, polygonLineWidth)}
                    lineCap="round"
                    lineJoin="round"
                    fill={hasFill || isSelected ? polygonFill : undefined} // Fill xám mờ để dễ nhìn
                    opacity={isSelected && !hasFill ? 0.3 : 1}
                    hitStrokeWidth={10}
                    onClick={(e) => handleObjectClick(e, item.id)}
                    onTap={(e) => handleObjectClick(e, item.id)}
                  />
                  {vertexCoordinates.map(vertex => {
                    const key = canvasPointMarkerKey(vertex.name, [vertex.x, vertex.y], item.object.point_ids?.[vertex.name])
                    if (pointMarkerOwners.get(key) !== item.id) return null
                    const [pointX, pointY] = toCanvasPoint(vertex.x, vertex.y)
                    const directionX = vertex.x - centroid.x
                    const directionY = vertex.y - centroid.y
                    const directionLength = Math.hypot(directionX, directionY) || 1
                    const labelWidth = Math.max(26, vertex.name.length * 8 + 12)
                    const labelX = pointX + directionX / directionLength * 22 - labelWidth / 2
                    const labelY = pointY - directionY / directionLength * 22 - 11

                    return (
                      <React.Fragment key={`${item.id}-${vertex.name}`}>
                        <Circle
                          x={pointX}
                          y={pointY}
                          radius={5}
                          fill={currentColor}
                          stroke="#FFFFFF"
                          strokeWidth={2}
                          onClick={(e) => handleObjectClick(e, item.id)}
                          onTap={(e) => handleObjectClick(e, item.id)}
                        />
                        <Rect
                          x={labelX}
                          y={labelY}
                          width={labelWidth}
                          height={22}
                          cornerRadius={7}
                          fill="#FFFFFF"
                          stroke="#CBD5E1"
                          strokeWidth={1}
                          shadowColor="#0F172A"
                          shadowBlur={4}
                          shadowOpacity={0.12}
                          onClick={(e) => handleObjectClick(e, item.id)}
                          onTap={(e) => handleObjectClick(e, item.id)}
                        />
                        <Text
                          x={labelX}
                          y={labelY}
                          width={labelWidth}
                          height={22}
                          text={vertex.name}
                          align="center"
                          verticalAlign="middle"
                          fontSize={12}
                          fontStyle="bold"
                          fill={currentColor}
                          onClick={(e) => handleObjectClick(e, item.id)}
                          onTap={(e) => handleObjectClick(e, item.id)}
                        />
                      </React.Fragment>
                    )
                  })}
                </React.Fragment>
              )
            }

            if (item.object.kind === 'angle') {
              const angle = item.object as AngleObject
              const [firstName, vertexName, lastName] = angle.points
              const first = angle.coordinates[firstName]
              const vertex = angle.coordinates[vertexName]
              const last = angle.coordinates[lastName]
              if (!first || !vertex || !last || first.length < 2 || vertex.length < 2 || last.length < 2) return null

              const ax = first[0] - vertex[0]
              const ay = first[1] - vertex[1]
              const cx = last[0] - vertex[0]
              const cy = last[1] - vertex[1]
              const firstLength = Math.hypot(ax, ay)
              const lastLength = Math.hypot(cx, cy)
              if (!firstLength || !lastLength) return null
              const ux = ax / firstLength
              const uy = ay / firstLength
              const vx = cx / lastLength
              const vy = cy / lastLength
              const markerSize = angle.marker_size ?? 0.35
              const radius = angle.right_angle
                ? Math.min(markerSize, 12 / Math.max(scale, scaleY), .15 * Math.min(firstLength, lastLength))
                : markerSize
              const marker: number[] = []

              if (angle.right_angle) {
                const corners = [
                  [vertex[0], vertex[1]],
                  [vertex[0] + ux * radius, vertex[1] + uy * radius],
                  [vertex[0] + (ux + vx) * radius, vertex[1] + (uy + vy) * radius],
                  [vertex[0] + vx * radius, vertex[1] + vy * radius],
                ]
                corners.forEach(([x, y]) => marker.push(...toCanvasPoint(x, y)))
              } else {
                const start = Math.atan2(uy, ux)
                let delta = Math.atan2(vy, vx) - start
                while (delta > Math.PI) delta -= 2 * Math.PI
                while (delta < -Math.PI) delta += 2 * Math.PI
                for (let step = 0; step <= 24; step++) {
                  const theta = start + delta * step / 24
                  marker.push(...toCanvasPoint(
                    vertex[0] + radius * Math.cos(theta),
                    vertex[1] + radius * Math.sin(theta),
                  ))
                }
              }

              const color = getRenderColor(item.id, angle.color || '', '#2563EB')
              return <React.Fragment key={item.id}>
                <Line points={marker} stroke={color} strokeWidth={isSelected ? 3.5 : 2}
                  lineCap="round" lineJoin="round" hitStrokeWidth={12}
                  onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />
              </React.Fragment>
            }

            if (item.object.kind === 'equal_segments') {
              const marks = item.object as EqualSegmentsObject
              const color = getRenderColor(item.id, marks.color || '', '#2563EB')
              return <React.Fragment key={item.id}>
                {marks.segments.map((segment, segmentIndex) => {
                  const start = marks.coordinates[segment.start]
                  const end = marks.coordinates[segment.end]
                  if (!start || !end || start.length < 2 || end.length < 2) return null
                  const dx = end[0] - start[0]
                  const dy = end[1] - start[1]
                  const length = Math.hypot(dx, dy)
                  if (!length) return null
                  const perpendicular: [number, number] = [-dy / length, dx / length]
                  const ticks: number[] = []
                  const count = Math.max(1, Math.min(3, marks.mark_count || 1))
                  for (let index = 0; index < count; index++) {
                    const along = 0.5 + (index - (count - 1) / 2) * 0.12
                    const middleX = start[0] + dx * along
                    const middleY = start[1] + dy * along
                    const halfTick = 0.16
                    ticks.push(
                      ...toCanvasPoint(middleX - perpendicular[0] * halfTick, middleY - perpendicular[1] * halfTick),
                      ...toCanvasPoint(middleX + perpendicular[0] * halfTick, middleY + perpendicular[1] * halfTick),
                    )
                  }
                  return <Line key={`${segment.start}-${segment.end}-${segmentIndex}`} points={ticks}
                    stroke={color} strokeWidth={isSelected ? 3.5 : 2.25}
                    hitStrokeWidth={12} onClick={(e) => handleObjectClick(e, item.id)}
                    onTap={(e) => handleObjectClick(e, item.id)} />
                })}
              </React.Fragment>
            }

            // ---------------- CIRCLE ----------------
            if (item.object.kind === 'circle') {
              const obj = item.object as any
              const center = obj.center ?? obj.coordinates?.center ?? [0, 0]
              const radius = Number(obj.radius)
              if (!Array.isArray(center) || !Number.isFinite(radius) || radius <= 0) return null
              const [cx, cy] = toCanvasPoint(Number(center[0]), Number(center[1]))
              const color = getRenderColor(item.id, obj.color || obj.style?.color, '#2563EB')
              return <Circle key={item.id} x={cx} y={cy} radius={radius * scale}
                stroke={color} strokeWidth={isSelected ? 4 : 2.5}
                fill={isSelected ? '#9CA3AF22' : undefined} hitStrokeWidth={12}
                onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />
            }

            // ---------------- ELLIPSE ----------------
            if (item.object.kind === 'ellipse') {
              const obj = item.object as any
              const center = obj.center ?? obj.coordinates?.center ?? [0, 0]
              const a = Number(obj.a ?? obj.semi_major_axis ?? obj.major_radius ?? obj.radius_x)
              const b = Number(obj.b ?? obj.semi_minor_axis ?? obj.minor_radius ?? obj.radius_y)
              const angle = Number(obj.rotation ?? obj.angle ?? 0) * Math.PI / 180
              if (!Array.isArray(center) || !Number.isFinite(a) || !Number.isFinite(b) || a <= 0 || b <= 0) return null
              const pts: number[] = []
              for (let i = 0; i <= 120; i++) {
                const t = i * Math.PI * 2 / 120
                const x = Number(center[0]) + a * Math.cos(t) * Math.cos(angle) - b * Math.sin(t) * Math.sin(angle)
                const y = Number(center[1]) + a * Math.cos(t) * Math.sin(angle) + b * Math.sin(t) * Math.cos(angle)
                pts.push(...toCanvasPoint(x, y))
              }
              const color = getRenderColor(item.id, obj.color || obj.style?.color, '#2563EB')
              return <Line key={item.id} points={pts} closed stroke={color} strokeWidth={isSelected ? 4 : 2.5}
                hitStrokeWidth={12} onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />
            }

            // ---------------- HYPERBOLA ----------------
            if (item.object.kind === 'hyperbola') {
              const obj = item.object as any
              const center = obj.center ?? obj.coordinates?.center ?? [0, 0]
              const a = Number(obj.a), b = Number(obj.b)
              const orientation = obj.orientation ?? 'horizontal'
              if (!Array.isArray(center) || !Number.isFinite(a) || !Number.isFinite(b) || a <= 0 || b <= 0) return null
              const color = getRenderColor(item.id, obj.color || obj.style?.color, '#2563EB')
              return <React.Fragment key={item.id}>
                {[-1, 1].map(sign => {
                  const pts: number[] = []
                  for (let t = -2.5; t <= 2.5001; t += 0.05) {
                    const x = orientation === 'vertical' ? Number(center[0]) + sign * b * Math.sinh(t) : Number(center[0]) + sign * a * Math.cosh(t)
                    const y = orientation === 'vertical' ? Number(center[1]) + a * Math.cosh(t) : Number(center[1]) + b * Math.sinh(t)
                    pts.push(...toCanvasPoint(x, y))
                  }
                  return <Line key={sign} points={pts} stroke={color} strokeWidth={isSelected ? 4 : 2.5}
                    hitStrokeWidth={12} onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />
                })}
              </React.Fragment>
            }

            // ---------------- POINT ----------------
            if (item.object.kind === 'point') {
              const obj = item.object as any
              const pos = obj.position ?? obj.coordinates?.position ?? (obj.coordinates && Object.values(obj.coordinates)[0])
              if (!Array.isArray(pos) || pos.length < 2) return null
              if (typeof obj.label === 'string') {
                const key = canvasPointMarkerKey(obj.label, pos, item.object.point_ids?.[obj.label])
                const owner = pointMarkerOwners.get(key)
                if (owner && owner !== item.id) return null
              }
              const [x, y] = toCanvasPoint(Number(pos[0]), Number(pos[1]))
              const color = getRenderColor(item.id, obj.color || obj.style?.color, '#DC2626')
              return <React.Fragment key={item.id}>
                <Circle x={x} y={y} radius={isSelected ? 7 : 5} fill={color}
                  onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />
                {obj.label && (() => {
                  const labelWidth = Math.max(26, String(obj.label).length * 8 + 12)
                  const labelX = x + 12
                  const labelY = y - 32
                  return <React.Fragment key={item.id}>
                    <Rect x={labelX} y={labelY} width={labelWidth} height={22} cornerRadius={7}
                      fill="#FFFFFF" stroke="#CBD5E1" strokeWidth={1} shadowColor="#0F172A"
                      shadowBlur={4} shadowOpacity={0.12} />
                    <Text x={labelX} y={labelY} width={labelWidth} height={22} text={String(obj.label)}
                      align="center" verticalAlign="middle" fontSize={12} fontStyle="bold" fill={color}
                      onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />
                  </React.Fragment>
                })()}
              </React.Fragment>
            }

            if (item.object.kind === 'paths') {
              const color = getRenderColor(item.id, item.object.color ?? '', '#2563EB')
              return <React.Fragment key={item.id}>
                {item.object.paths.map((path, index) =>
                  <Line key={index} points={path.flatMap(([x, y]) => toCanvasPoint(x, y))}
                    stroke={color} strokeWidth={isSelected ? 4 : 2.5} hitStrokeWidth={12}
                    onClick={event => handleObjectClick(event, item.id)}
                    onTap={event => handleObjectClick(event, item.id)} />,
                )}
              </React.Fragment>
            }

            // ---------------- LINE ----------------
            if (item.object.kind === 'line') {
              const lineObject = item.object as unknown as LineObject
              const [point1, point2] = lineObject.points
              if (!point1 || !point2) return null

              const [canvasX1, canvasY1] = toCanvasPoint(point1[0], point1[1])
              const [canvasX2, canvasY2] = toCanvasPoint(point2[0], point2[1])
              const currentColor = getRenderColor(item.id, lineObject.style?.color ?? lineObject.color ?? '', '#2563EB')
              const isInfinite = lineObject.extent === 'infinite'
              const isRay = lineObject.extent === 'ray'
              const renderedLine = isInfinite || isRay
                ? clipInfiniteLine(
                    [canvasX1, canvasY1],
                    [canvasX2, canvasY2],
                    canvasWidth,
                    canvasHeight,
                    isRay,
                  )
                : [[canvasX1, canvasY1], [canvasX2, canvasY2]] as [[number, number], [number, number]]
              if (!renderedLine) return null
              const Stroke = lineObject.arrow ? Arrow : Line

              return (
                <React.Fragment key={item.id}>
                  <Stroke
                    points={renderedLine.flat()}
                    stroke={currentColor}
                    fill={currentColor}
                    dash={getDash(lineObject.style?.line_style ?? lineObject.line_style, 3)}
                    strokeWidth={isSelected ? 5 : 3}
                    lineCap="round"
                    hitStrokeWidth={15}
                    onClick={(e) => handleObjectClick(e, item.id)}
                    onTap={(e) => handleObjectClick(e, item.id)}
                  />
                  {isInfinite && lineObject.label && !lineObject.label.startsWith('Đường thẳng') && (
                    <Text
                      x={(2 * renderedLine[0][0] + renderedLine[1][0]) / 3 + 8}
                      y={(2 * renderedLine[0][1] + renderedLine[1][1]) / 3 - 18}
                      text={lineObject.label}
                      fill={currentColor}
                      fontSize={13}
                      listening={false}
                    />
                  )}
                  {!isInfinite && <>
                    <Circle x={canvasX1} y={canvasY1} radius={5} fill={currentColor} onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />
                    {!isRay && !lineObject.arrow && <Circle x={canvasX2} y={canvasY2} radius={5} fill={currentColor} onClick={(e) => handleObjectClick(e, item.id)} onTap={(e) => handleObjectClick(e, item.id)} />}
                  </>}
                </React.Fragment>
              )
            }
            return null
          })}

          {/* EMPTY STATE */}
          {!hasObjects && (
            <Text x={canvasWidth / 2 - 120} y={canvasHeight / 2 - 10} text="Chưa có đối tượng trên mặt phẳng" fontSize={15} fill="#94A3B8" />
          )}

          {guideEdges.map(edge => <Line key={guideKey(edge)}
            points={edge.flatMap(([x,y]) => toCanvasPoint(x,y))}
            stroke="#0E7490" strokeWidth={2} listening={false} />)}
          {measurementLabels(objects2D, '2d').map(({key, text, position}) => {
            const [x, y] = toCanvasPoint(position[0], position[1])
            return <Text key={key} x={x + 4} y={y - 16} text={text} fontSize={13}
              fill="#1E40AF" listening={false} />
          })}
          {!selectedStartPoint && pointTargets.length > 0 && (
            <Text
              x={12}
              y={12}
              text="Nhấp đúp vào một điểm để chọn điểm đầu, sau đó nhấp vào điểm khác để nối"
              fontSize={13}
              fill="#64748B"
              listening={false}
            />
          )}

          {selectedStartPoint && (
            <>
              {pointTargets.map(point => {
                const [x, y] = toCanvasPoint(point.position[0], point.position[1])
                const isStart = pointReference(point) === pointReference(selectedStartPoint)
                return (
                  <Circle
                    key={`connection-target-${pointReference(point)}`}
                    x={x}
                    y={y}
                    radius={isStart ? 10 : 9}
                    fill={isStart ? '#2563EB' : '#F59E0B'}
                    opacity={isStart ? 0.7 : 0.55}
                    stroke="#FFFFFF"
                    strokeWidth={2}
                    listening={false}
                  />
                )
              })}
              <Line
                points={[
                  ...toCanvasPoint(selectedStartPoint.position[0], selectedStartPoint.position[1]),
                  ...toCanvasPoint(selectedStartPoint.position[0], selectedStartPoint.position[1]),
                ]}
                stroke="#2563EB"
                strokeWidth={3}
                dash={[8, 5]}
                listening={false}
              />
              <Text
                x={12}
                y={12}
                text="Nhấp vào điểm khác để nối đường thẳng"
                fontSize={13}
                fill="#1D4ED8"
                listening={false}
              />
            </>
          )}

          {pointTargets.map(point => {
            const [x, y] = toCanvasPoint(point.position[0], point.position[1])
            return (
              <Circle
                key={`point-target-${pointReference(point)}`}
                x={x}
                y={y}
                radius={10}
                fill="transparent"
                onMouseDown={(event) => { event.cancelBubble = true }}
                onTouchStart={(event) => { event.cancelBubble = true }}
                onClick={(event) => handlePointTargetClick(event, point)}
                onTap={(event) => handlePointTargetClick(event, point)}
              />
            )
          })}
        </Layer>
      </Stage>

      {/* ======================================================
          CONTEXT MENU - REMOVE
      ====================================================== */}
      {activeSelectedId && menuPosition && (
        <div
          style={{
            position: 'absolute',
            left: menuPosition.x + 10, // Lệch ra một chút để khỏi vướng con trỏ
            top: menuPosition.y + 10,
            background: 'white',
            padding: '4px',
            borderRadius: '6px',
            boxShadow: '0 4px 12px rgba(0,0,0,0.15)',
            border: '1px solid #E5E7EB',
            zIndex: 10,
          }}
        >
          <button
            onClick={() => {
               const message = `hãy xóa đối tượng "${activeSelectedId}" khỏi canvas`;
                if (onSendMessage) onSendMessage(message);
                else if (onRemoveObject) onRemoveObject(activeSelectedId, message);
               setLocalSelection(null);
            }}
            style={{
              background: '#EF4444',
              color: 'white',
              border: 'none',
              padding: '6px 12px',
              borderRadius: '4px',
              cursor: 'pointer',
              fontSize: '13px',
              fontWeight: 500,
            }}
          >
            🗑️ Xóa đối tượng
          </button>
        </div>
      )}

      {/* TOOLBAR */}
      <div style={{ position: 'absolute', bottom: 12, right: 12, display: 'flex', gap: 6, padding: '6px 8px', background: 'rgba(255,255,255,0.94)', borderRadius: 10, boxShadow: '0 2px 8px rgba(15,23,42,0.08)' }}>
        <button onClick={() => setScale(c => Math.min(MAX_SCALE, c * 1.15))} style={{ width: 30, height: 28, border: 'none', borderRadius: 6, background: '#F1F5F9', cursor: 'pointer' }}>+</button>
        <span style={{ minWidth: 58, textAlign: 'center', fontSize: 12, color: '#475569', alignSelf: 'center' }}>{formatNumber.format(Number(scale.toPrecision(3)))} px/u</span>
        <button onClick={() => setScale(c => Math.max(MIN_SCALE, c / 1.15))} style={{ width: 30, height: 28, border: 'none', borderRadius: 6, background: '#F1F5F9', cursor: 'pointer' }}>−</button>
        <button onClick={resetView} style={{ height: 28, padding: '0 9px', border: 'none', borderRadius: 6, background: '#EEF2FF', color: '#3730A3', cursor: 'pointer', fontSize: 12, fontWeight: 600 }}>Vừa khung</button>
      </div>

      <div style={{ position: 'absolute', left: 14, bottom: 12, padding: '6px 9px', background: 'rgba(255,255,255,0.88)', border: '1px solid #E2E8F0', borderRadius: 8, fontSize: 11, color: '#64748B' }}>
        Kéo để di chuyển • Cuộn chuột để zoom • Nhấn vào hình để xóa
      </div>
    </div>
  )
}
