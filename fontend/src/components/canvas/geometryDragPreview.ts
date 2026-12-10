import type { CanvasObjectWithMeta, PointMode } from '@/types'
import { getCanvasPointTargets } from '@/utils/canvasPointTargets'

type Recipe = {
  tool: string
  points?: string[]
  objects?: string[]
  side?: string
  length?: number
  t?: number
  angle?: number
  radius?: number
}
type Shape = Record<string, any> & {
  point_ids?: Record<string, string>
  geometry_command?: Recipe
}

const add = (a: number[], b: number[]) => a.map((v, i) => v + b[i])
const subtract = (a: number[], b: number[]) => a.map((v, i) => v - b[i])
const scale = (a: number[], k: number) => a.map(v => v * k)
const dot = (a: number[], b: number[]) => a.reduce((sum, v, i) => sum + v * b[i], 0)
function lineParameter(shape: Shape, position: number[]) {
  const [a, b] = shape.points
  const d = subtract(b, a)
  const squared = dot(d, d)
  if (squared < 1e-16) return null
  const parameter = dot(subtract(position, a), d) / squared
  return shape.extent === 'infinite' ? parameter
    : shape.extent === 'ray' ? Math.max(0, parameter) : Math.max(0, Math.min(1, parameter))
}

function projectOnObject(recipe: Recipe, support: Shape, position: number[]) {
  if (recipe.tool === 'create_point_on_object') {
    const t = lineParameter(support, position)
    return t === null ? null : add(support.points[0], scale(subtract(support.points[1], support.points[0]), t))
  }
  let delta = subtract(position, support.center)
  if (delta.length === 3) delta = subtract(delta, scale(support.normal, dot(delta, support.normal)))
  const length = Math.hypot(...delta)
  return length > 1e-8 ? add(support.center, scale(delta, support.radius / length)) : null
}

function patchPoints(shape: Shape, positions: Map<string, number[]>) {
  const refs = shape.point_ids || {}
  const result = { ...shape }
  const get = (name: string) => positions.get(refs[name])
  if (shape.kind === 'point' && get(shape.label)) result.position = get(shape.label)
  if (shape.center_name && get(shape.center_name)) result.center = get(shape.center_name)
  for (const field of ['coordinates', 'vertices', 'reference_points']) {
    if (shape[field] && !Array.isArray(shape[field])) {
      result[field] = Object.fromEntries(Object.entries(shape[field]).map(([name, value]) => [name, get(name) || value]))
    }
  }
  if (shape.point_names && Array.isArray(shape.points)) {
    result.points = shape.points.map((p: number[], i: number) => get(shape.point_names[i]) || p)
  }
  return result
}

export function buildDragPreview(objects: CanvasObjectWithMeta[], dimension: '2d' | '3d') {
  const byId = new Map(objects.map(item => [item.id, item.object as Shape]))
  const allPoints = getCanvasPointTargets(objects, dimension)
  const coordinates = new Map(allPoints.flatMap(point => point.id ? [[point.id, point.position] as const] : []))
  const uniqueByLabel = new Map<string, string | undefined>()
  for (const point of allPoints) {
    if (point.id) uniqueByLabel.set(point.name, uniqueByLabel.has(point.name) ? undefined : point.id)
  }
  // One recipe node can produce several points, for example a square.
  const forward = new Map<string, string[]>()
  const reverse = new Map<string, Set<string>>()
  const output = new Map<string, string[]>()
  const producers = new Map<string, string>()
  const recipes = new Map<string, Recipe>()
  const uses = new Map<string, Set<string>>()
  const legacyCubes = new Map<string, Set<string>>()
  const bind = (index: Map<string, Set<string>>, ref: string, objectId: string) => {
    if (!index.has(ref)) index.set(ref, new Set())
    index.get(ref)!.add(objectId)
  }

  for (const [id, obj] of byId) {
    if (obj.dimension !== dimension) continue
    if (obj.kind === 'point' && obj.position) coordinates.set(id, obj.position)
    for (const ref of Object.values(obj.point_ids || {})) bind(uses, ref, id)
    if (obj.kind === 'point' && !obj.point_ids?.[obj.label]) bind(uses, id, id)
    const command = obj.geometry_command
    if (obj.kind === 'cube' && obj.vertices) {
      const ids = Object.values(obj.point_ids || {})
      for (const [label, ref] of Object.entries(obj.point_ids || {})) {
        if (Array.isArray(obj.vertices[label])) coordinates.set(ref, obj.vertices[label])
        if (!command) for (const other of ids) bind(legacyCubes, ref, other)
      }
    }
    if (command && command.tool !== 'create_point') {
      recipes.set(id, command)
      output.set(id, obj.kind === 'point' ? [id] : obj.generated_point_ids || [])
    }
    const legacy = obj.construction_refs || Object.fromEntries(Object.entries(obj.constructions || {}).map(
      ([label, spec]) => [obj.point_ids?.[label] || (obj.kind === 'point' && label === obj.label ? id : label), spec],
    ))
    for (const [pointId, value] of Object.entries(legacy)) {
      const spec = value as { construct: string; depends_on: string[] }
      const sources = (spec.depends_on || []).map(ref => obj.point_ids?.[ref] || uniqueByLabel.get(ref) || ref)
      recipes.set(pointId, { tool: `create_${spec.construct}`, points: sources })
      output.set(pointId, [pointId])
    }
  }
  for (const [id, recipe] of recipes) {
    const refs = [...new Set([...(recipe.points || []), ...(recipe.objects || [])])]
    forward.set(id, refs)
    for (const ref of refs) bind(reverse, ref, id)
    for (const ref of output.get(id) || []) {
      if (ref !== id) {
        bind(reverse, id, ref)
        producers.set(ref, id)
      }
    }
  }

  const previewFor = (
    id: string, mode: PointMode, modes: Record<string, PointMode> = {},
  ): ((position: number[]) => { objects: CanvasObjectWithMeta[]; ghost: number[] | null }) => {
    const producer = producers.get(id)
    const producerRecipe = producer ? recipes.get(producer) : undefined
    const producerPoints = producerRecipe?.points
    if (mode === 'constrained' && producerRecipe?.tool === 'create_cube' && producerPoints?.length === 1) {
      const anchorId = producerPoints[0]
      const anchor = coordinates.get(anchorId)
      const corner = coordinates.get(id)
      if (anchor && corner && (modes[anchorId] ?? 'free') === 'free') {
        const previewFromAnchor = previewFor(anchorId, 'free', modes)
        return position => previewFromAnchor(add(anchor, subtract(position, corner)))
      }
    }
    if (mode === 'constrained' && producer && producerRecipe?.tool === 'create_square' && producerPoints?.length === 2) {
      const corner = output.get(producer)?.indexOf(id)
      const anchorId = producerPoints[corner === 0 ? 0 : 1]
      const moving = producerPoints[corner === 0 ? 1 : 0]
      const side = producerRecipe.side === 'right' ? -1 : 1
      const sign = corner === 0 ? -side : side
      const anchor = coordinates.get(anchorId)
      if (anchor && (modes[moving] ?? 'free') === 'free') {
        const previewFromBase = previewFor(moving, 'free', modes)
        return (position: number[]) => {
          const [x, y] = subtract(position, anchor)
          return previewFromBase(add(anchor, [(x - sign * y) / 2, (y + sign * x) / 2]))
        }
      }
      const fixed = coordinates.get(moving)
      if (fixed && modes[moving] === 'fixed' && (modes[anchorId] ?? 'free') === 'free') {
        const previewFromBase = previewFor(anchorId, 'free', modes)
        return (position: number[]) => {
          const [x, y] = subtract(position, fixed)
          return previewFromBase(add(fixed, [sign * y, -sign * x]))
        }
      }
    }
    const lengthAnchor = mode === 'constrained' && producerRecipe?.tool === 'create_segment_with_length'
      && producerPoints?.[0] ? coordinates.get(producerPoints[0]) : undefined
    // Stable for the whole pointer gesture, so each frame visits only the affected recipes.
    const rigidPoints = new Set([id])
    const rigidQueue = [id]
    for (let i = 0; i < rigidQueue.length; i++) {
      for (const point of legacyCubes.get(rigidQueue[i]) || []) {
        if (!rigidPoints.has(point)) {
          rigidPoints.add(point)
          rigidQueue.push(point)
        }
      }
    }
    const dirty = new Set(rigidPoints)
    const pending = [...rigidPoints]
    for (let i = 0; i < pending.length; i++) {
      for (const next of reverse.get(pending[i]) || []) {
        if (!dirty.has(next)) {
          dirty.add(next)
          pending.push(next)
        }
      }
    }
    const sources = new Map(forward)
    for (const [node, refs] of output) {
      for (const ref of refs) if (ref !== node) sources.set(ref, [node])
    }
    const degree = new Map(pending.map(key => [key, (sources.get(key) || []).filter(ref => dirty.has(ref)).length]))
    const ordered = pending.filter(key => degree.get(key) === 0)
    for (let i = 0; i < ordered.length; i++) {
      for (const next of reverse.get(ordered[i]) || []) {
        degree.set(next, degree.get(next)! - 1)
        if (degree.get(next) === 0) ordered.push(next)
      }
    }
    const root = recipes.get(id)
    const support = root?.objects?.[0] ? byId.get(root.objects[0]) : undefined

    return (position: number[]) => {
      if ((mode === 'constrained' && !lengthAnchor) || ordered.length !== pending.length) {
        return { objects, ghost: position }
      }
      let projected = mode === 'on_object' && root && support ? projectOnObject(root, support, position) : position
      if (lengthAnchor && producerRecipe?.length) {
        const direction = subtract(position, lengthAnchor)
        const magnitude = Math.hypot(...direction)
        projected = magnitude > 1e-8 ? add(lengthAnchor, scale(direction, producerRecipe.length / magnitude)) : null
      }
      if (!projected) return { objects, ghost: position }
      const changed = new Map([[id, projected]])
      if (rigidPoints.size > 1) {
        const origin = coordinates.get(id)
        if (!origin || rigidQueue.some(ref => !coordinates.has(ref) || modes[ref] === 'fixed')) {
          return { objects, ghost: position }
        }
        const delta = subtract(projected, origin)
        for (const ref of rigidPoints) changed.set(ref, add(coordinates.get(ref)!, delta))
      }
      const patches = new Map<string, Shape>()
      const preserve = new Set<string>()
      const unresolved = new Set<string>()
      const getPoint = (ref: string) => changed.get(ref) || coordinates.get(ref)
      for (const key of ordered) {
        if (rigidPoints.has(key)) continue
        const recipe = recipes.get(key)
        const results = output.get(key) || []
        const positions = recipe?.points?.map(getPoint) ?? []
        const supportId = recipe?.objects?.[0]
        const support = supportId ? byId.get(supportId) : undefined
        const sourceIds = sources.get(key) || []
        if (sourceIds.some(ref => unresolved.has(ref))) {
          unresolved.add(key)
          results.forEach(ref => unresolved.add(ref))
          preserve.add(key)
          continue
        }
        if (!recipe) continue
        if (recipe.tool === 'create_midpoint' && positions.length === 2 && positions[0] && positions[1]) {
          changed.set(key, scale(add(positions[0], positions[1]), .5))
        } else if (recipe.tool === 'create_projection' && positions[0] && support?.kind === 'plane') {
          const origin = support.origin ?? support.coordinates?.origin
          const normal = support.normal ?? support.coordinates?.normal
          if (origin && normal && dot(normal, normal) > 0) {
            const t = dot(subtract(positions[0], origin), normal) / dot(normal, normal)
            changed.set(key, subtract(positions[0], scale(normal, t)))
          }
        } else if (recipe.tool === 'create_square' && positions[0] && positions[1] && results.length === 2) {
          const [a, b] = positions
          const delta = subtract(b, a)
          const offset = scale([-delta[1], delta[0]], recipe.side === 'right' ? -1 : 1)
          changed.set(results[0], add(b, offset))
          changed.set(results[1], add(a, offset))
        } else if (recipe.tool === 'create_cube' && recipe.points?.length === 1 && positions[0]) {
          const original = coordinates.get(recipe.points[0])
          if (!original) continue
          const delta = subtract(positions[0], original)
          for (const ref of results) {
            const before = coordinates.get(ref)
            if (before) changed.set(ref, add(before, delta))
          }
        } else if (recipe.tool === 'create_circle' && positions[0] && byId.has(key)) {
          patches.set(key, { ...byId.get(key)!, center: positions[0] })
        } else if (recipe.tool === 'create_point_on_object' || recipe.tool === 'create_point_on_circle') {
          if (!supportId || !support) continue
          const obj = patches.get(supportId) || patchPoints(support, changed)
          if (recipe.tool === 'create_point_on_object') {
            changed.set(key, add(obj.points[0], scale(subtract(obj.points[1], obj.points[0]), recipe.t!)))
          } else {
            // A translated center leaves the stored angular parameter unchanged.
            const old = coordinates.get(key)
            if (old) changed.set(key, add(old, subtract(obj.center, support.center)))
          }
        } else if (!['create_triangle', 'create_polygon', 'create_pyramid', 'create_segment', 'create_line',
          'create_ray', 'create_vector', 'mark_right_angle', 'mark_equal_segments'].includes(recipe.tool)) {
          preserve.add(key)
          unresolved.add(key)
          results.forEach(ref => unresolved.add(ref))
        }
      }
      const affected = new Set(patches.keys())
      for (const key of changed.keys()) for (const obj of uses.get(key) || []) affected.add(obj)
      return {
        objects: objects.map(item => {
          if (!affected.has(item.id) || preserve.has(item.id)) return item
          const object = patches.get(item.id) || patchPoints(byId.get(item.id)!, changed)
          if (object.kind === 'point' && changed.has(item.id)) object.position = changed.get(item.id)
          return { ...item, object: object as CanvasObjectWithMeta['object'] }
        }),
        ghost: preserve.size ? position : null,
      }
    }
  }
  return previewFor
}
