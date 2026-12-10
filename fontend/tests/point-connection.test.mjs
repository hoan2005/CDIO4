import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import ts from 'typescript'

// Exercise the canvas handlers with the browser's down -> click ordering.
// Any unconsumed click is delivered to the background, as in the UI.
function canvasHarness(dimension) {
  const source = readFileSync(new URL(`../src/components/canvas/Canvas${dimension}.tsx`, import.meta.url), 'utf8')
  const handler = dimension === '2D' ? 'handlePointTargetClick' : 'handlePointClick'
  const end = dimension === '2D' ? '  const handleMouseUp' : '  const view ='
  const body = source.slice(source.indexOf(`  const ${handler} =`), source.indexOf(end))
  const pointTargets = readFileSync(new URL('../src/utils/canvasPointTargets.ts', import.meta.url), 'utf8')
  const connections = []
  const state = {
    selectedStartPoint: null,
    interaction: null,
    pick() {},
    select() {},
    lastPointPress: { current: null },
    setSelectedStartPoint(point) { state.selectedStartPoint = point },
    setLocalSelection() {},
    setHoverTarget() {},
    onConnectPoints(a, b) { connections.push([a, b]) },
  }
  const context = vm.createContext(state)
  const js = ts.transpile(pointTargets.replace(/^import[^\n]*\n/m, '').replaceAll('export ', '') + body + `\nglobalThis.click = ${handler}`, {
    target: ts.ScriptTarget.ES2020,
  })
  vm.runInContext(js, context)
  return {
    state, connections, source,
    targets: context.getCanvasPointTargets,
    markerOwners: context.getCanvasPointMarkerOwners,
    click(name, id) {
      const event = { evt: {}, cancelBubble: false, stopPropagation() { this.cancelBubble = true } }
      context.click(event, { name, id, position: [0, 0] })
      if (!event.cancelBubble) state.selectedStartPoint = null
    },
  }
}

for (const dimension of ['2D', '3D']) {
  test(`${dimension}: double click retains start; next point connects exactly once`, () => {
    const canvas = canvasHarness(dimension)
    canvas.click('A')
    assert.equal(canvas.state.selectedStartPoint, null)
    canvas.click('A')
    assert.equal(canvas.state.selectedStartPoint?.name, 'A')
    canvas.click('A')
    assert.equal(canvas.state.selectedStartPoint?.name, 'A')
    assert.equal(canvas.connections.length, 0)
    canvas.click('B')
    assert.deepEqual(canvas.connections, [['A', 'B']])
    assert.equal(canvas.state.selectedStartPoint, null)
    assert.equal(canvas.state.lastPointPress.current, null)
  })
}

test('Canvas keeps points with the same label and different IDs selectable', () => {
  const canvas = canvasHarness('2D')
  const objects = ['pt_left', 'pt_right'].map((id, index) => ({
    visible: true,
    object: { kind: 'point', dimension: '2d', label: 'A', position: [index, 0], point_ids: { A: id } },
  }))
  assert.deepEqual(Array.from(canvas.targets(objects, '2d'), point => point.id), ['pt_left', 'pt_right'])
  canvas.click('A', 'pt_left')
  canvas.click('A', 'pt_left')
  canvas.click('A', 'pt_right')
  assert.deepEqual(canvas.connections, [['pt_left', 'pt_right']])
})


test('2D renders four markers for two triangles sharing A and B and a standalone D', () => {
  const canvas = canvasHarness('2D')
  const objects = [
    { id: 'abc', visible: true, object: { kind: 'polygon', dimension: '2d', vertices: ['A', 'B', 'C'],
      coordinates: { A: [0, 0], B: [4, 0], C: [2, 3] }, point_ids: { A: 'a', B: 'b', C: 'c' } } },
    { id: 'abd', visible: true, object: { kind: 'polygon', dimension: '2d', vertices: ['A', 'B', 'D'],
      coordinates: { A: [0, 0], B: [4, 0], D: [2, -3] }, point_ids: { A: 'a', B: 'b', D: 'd' } } },
    { id: 'd', visible: true, object: { kind: 'point', dimension: '2d', label: 'D', position: [2, -3],
      point_ids: { D: 'd' } } },
  ]
  assert.deepEqual(Object.fromEntries(canvas.markerOwners(objects)), { a: 'abc', b: 'abc', c: 'abc', d: 'd' })
  objects[0].visible = false
  assert.deepEqual(Object.fromEntries(canvas.markerOwners(objects)), { a: 'abd', b: 'abd', d: 'd' })
})
