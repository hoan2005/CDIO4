import { useEffect, useMemo, useRef, useState } from 'react'
import type { CanvasObjectWithMeta } from '@/types'
import type { CanvasPointTarget } from '@/utils/canvasPointTargets'
import { useAppStore } from '@/store/useAppStore'
import { buildDragPreview } from './geometryDragPreview'

export function useGeometryDrag(objects: CanvasObjectWithMeta[], dimension: '2d' | '3d') {
  const buildPreview = useMemo(() => buildDragPreview(objects, dimension), [objects, dimension])
  const [preview, setPreview] = useState<ReturnType<ReturnType<typeof buildPreview>> | null>(null)
  const [error, setError] = useState('')
  const gesture = useRef<(() => void) | null>(null)
  const blockClick = useRef(0)
  const committing = useRef(false)
  useEffect(() => () => gesture.current?.(), [])
  useEffect(() => () => gesture.current?.(), [objects])

  const start = (
    event: PointerEvent,
    point: CanvasPointTarget,
    toWorld: (event: PointerEvent) => number[] | null,
    onRelease?: () => void,
  ) => {
    const { isLoading, canvasRevision, pointModes, runGeometryCommand } = useAppStore.getState()
    const id = point.id
    if (event.button !== 0 || !id || isLoading || committing.current || gesture.current) return false
    const mode = pointModes[id]
    if (mode === 'fixed' || mode === 'derived') return false

    setError('')
    const previewMove = buildPreview(id, mode || 'free', pointModes)
    const startX = event.clientX
    const startY = event.clientY
    let moved = false
    let frame: number | null = null
    let pending: number[] | null = null
    const cleanup = () => {
      window.removeEventListener('pointermove', move, true)
      window.removeEventListener('pointerup', end, true)
      window.removeEventListener('pointercancel', cancel, true)
      window.removeEventListener('blur', cancel)
      if (frame !== null) cancelAnimationFrame(frame)
      gesture.current = null
      onRelease?.()
    }
    const move = (pointer: PointerEvent) => {
      if (pointer.pointerId !== event.pointerId) return
      if (!moved && Math.hypot(pointer.clientX - startX, pointer.clientY - startY) < 4) return
      moved = true
      pending = toWorld(pointer)
      if (frame === null) {
        frame = requestAnimationFrame(() => {
          frame = null
          if (pending) setPreview(previewMove(pending))
        })
      }
    }
    const cancel = () => {
      cleanup()
      setPreview(null)
    }
    const end = (pointer: PointerEvent) => {
      if (pointer.pointerId !== event.pointerId) return
      cleanup()
      if (!moved) return
      blockClick.current = performance.now() + 250
      const position = toWorld(pointer) ?? pending
      if (!position) {
        setPreview(null)
        return
      }
      committing.current = true
      void runGeometryCommand({ tool: 'move_point', points: [id], coordinates: position, dimension }, canvasRevision)
        .catch((reason: Error) => setError(reason.message))
        .finally(() => {
          committing.current = false
          setPreview(null)
        })
    }

    gesture.current = cancel
    window.addEventListener('pointermove', move, true)
    window.addEventListener('pointerup', end, true)
    window.addEventListener('pointercancel', cancel, true)
    window.addEventListener('blur', cancel)
    return true
  }

  return {
    start,
    error,
    clearError: () => setError(''),
    objects: preview?.objects ?? objects,
    ghost: preview?.ghost,
    suppressClick: () => performance.now() < blockClick.current,
  }
}
