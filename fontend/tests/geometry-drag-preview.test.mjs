import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import assert from 'node:assert/strict'
import test from 'node:test'
import ts from 'typescript'

function load(path, dependencies = {}) {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8')
  const js = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
  } }).outputText
  const exports = {}
  runInNewContext(js, { exports, require: name => dependencies[name] })
  return exports
}

const targets = load('../src/utils/canvasPointTargets.ts')
const { buildDragPreview } = load('../src/components/canvas/geometryDragPreview.ts', {
  '@/utils/canvasPointTargets': targets,
})

const wrap = (id, fields) => ({ id, visible: true, object: { id, dimension: '2d', ...fields } })
const point = (id, position, geometry_command) => wrap(id, {
  label: id, kind: 'point', position, geometry_command, point_ids: { [id]: id },
})

test('midpoint preview updates only affected positions across multiple frames', () => {
  const a = point('A', [0, 0])
  const b = point('B', [4, 0])
  const c = point('C', [0, 4])
  const d = point('D', [4, 4])
  const m = point('M', [2, 0], { tool: 'create_midpoint', points: ['A', 'B'] })
  const n = point('N', [2, 4], { tool: 'create_midpoint', points: ['C', 'D'] })
  const preview = buildDragPreview([a, b, c, d, m, n], '2d')('A', 'free')
  for (const y of [1, 2, 3, 4]) {
    const { objects } = preview([0, y])
    assert.deepEqual(Array.from(objects[4].object.position), [2, y / 2])
    assert.equal(objects[5], n)
  }
  assert.deepEqual(m.object.position, [2, 0])
})

test('circle drag preview stays on the circumference and hard constraints show a ghost', () => {
  const center = point('A', [0, 0])
  const circle = wrap('circle', { kind: 'circle', center: [0, 0], radius: 2,
    geometry_command: { tool: 'create_circle', points: ['A'] } })
  const p = point('B', [2, 0], { tool: 'create_point_on_circle', objects: ['circle'], angle: 0 })
  const objects = [center, circle, p]
  const preview = buildDragPreview(objects, '2d')
  assert.deepEqual(Array.from(preview('B', 'on_object')([0, 8]).objects[2].object.position), [0, 2])
  assert.equal(preview('A', 'constrained')([3, 4]).objects, objects)
  assert.deepEqual(preview('A', 'constrained')([3, 4]).ghost, [3, 4])
})

test('dragging an apex on a vertical line previews the pyramid and its altitude', () => {
  const spatial = (id, fields) => wrap(id, { dimension: '3d', ...fields })
  const axis = { ...spatial('axis', { kind: 'line', extent: 'infinite', points: [[2, 2, 0], [2, 2, 1]] }),
    visible: false }
  const apex = spatial('S', { kind: 'point', label: 'S', position: [2, 2, 5], point_ids: { S: 'S' },
    geometry_command: { tool: 'create_point_on_object', objects: ['axis'], t: 5 } })
  const vertices = { A: [0, 0, 0], B: [4, 0, 0], C: [4, 4, 0], D: [0, 4, 0], S: [2, 2, 5] }
  const pyramid = spatial('pyramid', { kind: 'pyramid', vertices, apex_name: 'S', base_order: ['A', 'B', 'C', 'D'],
    point_ids: { A: 'A', B: 'B', C: 'C', D: 'D', S: 'S' },
    geometry_command: { tool: 'create_pyramid', points: ['A', 'B', 'C', 'D', 'S'] } })
  const height = spatial('height', { kind: 'line', points: [[2, 2, 5], [2, 2, 0]],
    point_names: ['S', 'O'], point_ids: { S: 'S', O: 'O' },
    geometry_command: { tool: 'create_segment', points: ['S', 'O'] } })
  const preview = buildDragPreview([axis, apex, pyramid, height], '3d')('S', 'on_object')([8, 9, 7])
  assert.deepEqual(Array.from(preview.objects[2].object.vertices.S), [2, 2, 7])
  assert.deepEqual(Array.from(preview.objects[3].object.points[0]), [2, 2, 7])
  assert.equal(preview.ghost, null)
})

test('square preview follows a free vertex and preserves its generated point identities', () => {
  const a = point('A', [0, 0])
  const b = point('B', [2, 0])
  const square = wrap('square', {
    kind: 'polygon', point_ids: { A: 'A', B: 'B', C: 'C', D: 'D' },
    vertices: ['A', 'B', 'C', 'D'], coordinates: { A: [0, 0], B: [2, 0], C: [2, 2], D: [0, 2] },
    generated_point_ids: ['C', 'D'], geometry_command: { tool: 'create_square', points: ['A', 'B'], side: 'left' },
  })
  const moved = buildDragPreview([a, b, square], '2d')('B', 'free')([3, 1]).objects[2]
  assert.deepEqual(Array.from(moved.object.coordinates.C), [2, 4])
  assert.deepEqual(Array.from(moved.object.coordinates.D), [-1, 3])
  assert.equal(moved.object.point_ids, square.object.point_ids)
})

test('altitude projection adds only the finite extension beyond the opposite side', () => {
  const { projectionExtensions2D } = load('../src/utils/geometryGuides.ts', {
    './canvasPointTargets': targets,
  })
  const side = { ...wrap('side', { kind: 'line', points: [[0, 0], [4, 0]] }), visible: false }
  const recipe = { tool: 'create_projection', objects: ['side'], show_extension: true }
  const edges = position => JSON.parse(JSON.stringify(projectionExtensions2D([side, point('D', position, recipe)])))
  assert.deepEqual(edges([2, 0]), [])
  assert.deepEqual(edges([-1, 0]), [[[0, 0, 0], [-1, 0, 0]]])
  assert.deepEqual(edges([5, 0]), [[[4, 0, 0], [5, 0, 0]]])
})

test('dragging a free point previews its projection onto a fixed plane', () => {
  const spatial = (id, fields) => wrap(id, { dimension: '3d', ...fields })
  const plane = spatial('P', { kind: 'plane', origin: [2, 3, 0], normal: [0, 0, 1] })
  const source = spatial('M', { kind: 'point', label: 'M', position: [2, 3, 5], point_ids: { M: 'M' } })
  const foot = spatial('H', { kind: 'point', label: 'H', position: [2, 3, 0], point_ids: { H: 'H' },
    geometry_command: { tool: 'create_projection', points: ['M'], objects: ['P'] } })
  const segment = spatial('MH', { kind: 'line', points: [[2, 3, 5], [2, 3, 0]],
    point_names: ['M', 'H'], point_ids: { M: 'M', H: 'H' },
    geometry_command: { tool: 'create_segment', points: ['M', 'H'] } })
  const preview = buildDragPreview([plane, source, foot, segment], '3d')('M', 'free')([0, 1, 7])
  assert.deepEqual(Array.from(preview.objects[2].object.position), [0, 1, 0])
  assert.deepEqual(Array.from(preview.objects[3].object.points[1]), [0, 1, 0])
  assert.equal(preview.objects[0], plane)
  assert.equal(preview.ghost, null)
})

test('dragging a generated square corner updates the square and the diagonal', () => {
  const a = point('A', [0, 0])
  const b = point('B', [4, 0])
  const square = wrap('square', {
    kind: 'polygon',
    vertices: ['A', 'B', 'C', 'D'],
    point_ids: { A: 'A', B: 'B', C: 'C', D: 'D' },
    coordinates: { A: [0, 0], B: [4, 0], C: [4, 4], D: [0, 4] },
    generated_point_ids: ['C', 'D'],
    geometry_command: { tool: 'create_square', points: ['A', 'B'] },
  })
  const diagonal = wrap('diagonal', {
    kind: 'line', point_names: ['A', 'C'], point_ids: { A: 'A', C: 'C' }, points: [[0, 0], [4, 4]],
    geometry_command: { tool: 'create_segment', points: ['A', 'C'] },
  })
  const moved = buildDragPreview([a, b, square, diagonal], '2d')('C', 'constrained')([6, 4])
  assert.deepEqual(JSON.parse(JSON.stringify(moved.objects[3].object.points)), [[0, 0], [6, 4]])
  assert.deepEqual(Array.from(moved.objects[1].object.position), [5, -1])
  assert.equal(moved.ghost, null)
  const withFixedA = buildDragPreview([a, b, square, diagonal], '2d')('D', 'constrained', { A: 'fixed', B: 'free' })([-1, 4])
  assert.deepEqual(Array.from(withFixedA.objects[2].object.coordinates.D), [-1, 4])
  assert.equal(withFixedA.objects[0], a)
})

test('drag preview keeps a generated endpoint at the specified length', () => {
  const a = point('A', [0, 0])
  const segment = wrap('segment', {
    kind: 'line', point_names: ['A', 'B'], point_ids: { A: 'A', B: 'B' }, points: [[0, 0], [4, 0]],
    generated_point_ids: ['B'], geometry_command: { tool: 'create_segment_with_length', points: ['A'], length: 4 },
  })
  const moved = buildDragPreview([a, segment], '2d')('B', 'constrained')([0, 20])
  assert.deepEqual(JSON.parse(JSON.stringify(moved.objects[1].object.points)), [[0, 0], [0, 4]])
  assert.equal(moved.ghost, null)
})

test('cube corner drag translates the cube and its diagonal without deformation', () => {
  const names = ['A', 'B', 'C', 'D', "A'", "B'", "C'", "D'"]
  const vertices = Object.fromEntries(names.map((name, i) => [
    name, [[0, 0], [4, 0], [4, 4], [0, 4]][i % 4].concat(i >= 4 ? 4 : 0),
  ]))
  const a = { ...point('A', [0, 0, 0]), object: { ...point('A', [0, 0, 0]).object, dimension: '3d' } }
  const cube = {
    ...wrap('cube', {}), object: {
      id: 'cube', kind: 'cube', dimension: '3d', vertices,
      point_ids: Object.fromEntries(names.map(name => [name, name])),
      generated_point_ids: names.slice(1),
      geometry_command: { tool: 'create_cube', points: ['A'], length: 4 },
    },
  }
  const diagonal = {
    ...wrap('diagonal', {}), object: {
      id: 'diagonal', kind: 'line', dimension: '3d', points: [vertices.A, vertices["C'"]],
      point_ids: { A: 'A', "C'": "C'" }, point_names: ['A', "C'"],
      geometry_command: { tool: 'create_segment', points: ['A', "C'"] },
    },
  }
  const preview = buildDragPreview([a, cube, diagonal], '3d')("C'", 'constrained')([6, 3, 7])
  assert.deepEqual(Array.from(preview.objects[0].object.position), [2, -1, 3])
  assert.deepEqual(Array.from(preview.objects[1].object.vertices.D), [2, 3, 3])
  assert.deepEqual(JSON.parse(JSON.stringify(preview.objects[2].object.points)), [[2, -1, 3], [6, 3, 7]])

  const { geometry_command, generated_point_ids, ...legacy } = cube.object
  const oldPreview = buildDragPreview([{ ...cube, object: legacy }, diagonal], '3d')("C'", 'free')([6, 3, 7])
  assert.deepEqual(Array.from(oldPreview.objects[0].object.vertices.D), [2, 3, 3])
  assert.deepEqual(JSON.parse(JSON.stringify(oldPreview.objects[1].object.points)), [[2, -1, 3], [6, 3, 7]])
})
