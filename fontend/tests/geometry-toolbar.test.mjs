import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import ts from 'typescript'

function renderToolbar({ tool, values, dimension = '2d', points = [] }) {
  const source = readFileSync(new URL('../src/components/canvas/GeometryToolbar.tsx', import.meta.url), 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  })

  const submitted = []
  const messages = []
  const state = {
    canvasMode: dimension, canvasObjects: [], isLoading: false,
    async runGeometryCommand(command) {
      submitted.push(command)
      return { results: [{ value: 5, unit: 'length' }] }
    },
  }
  const hookValues = [true, [tool], tool.name, 0, '']
  const jsx = (type, props) => ({ type, props })
  const exports = {}
  const modules = {
    react: { useState: () => [hookValues.shift(), message => messages.push(message)], useEffect: () => {} },
    'react/jsx-runtime': { jsx, jsxs: jsx },
    '@/services/chatService': {},
    '@/store/useAppStore': { useAppStore: selector => selector(state) },
    '@/utils/canvasPointTargets': { getCanvasPointTargets: () => points },
  }
  vm.runInNewContext(outputText, {
    exports, require: name => modules[name],
    FormData: class {
      get(name) { return values[name]?.[0] ?? null }
      getAll(name) { return values[name] ?? [] }
      has(name) { return name in values }
    },
  })

  function find(node, type) {
    if (node?.type === type) return node
    const children = Array.isArray(node) ? node.flat(Infinity) : [node?.props?.children]
    for (const child of children) {
      if (!child) continue
      const match = find(child, type)
      if (match) return match
    }
  }

  const form = find(exports.default(), 'form')
  return {
    submitted, messages,
    submit: () => form.props.onSubmit({ preventDefault() {}, currentTarget: {} }),
  }
}

test('toolbar sends ordered IDs for a measurement without sending chat text', async () => {
  const toolbar = renderToolbar({
    tool: {
      name: 'measure_distance', label: 'Khoảng cách', dimensions: ['2d', '3d'],
      point_range: [2, 2], required_object_types: [],
      input_schema: { properties: {}, required: ['points'] },
    },
    points: [
      { id: 'pt_second', name: 'A', position: [3, 4] },
      { id: 'pt_first', name: 'A', position: [0, 0] },
    ],
    values: { points: ['pt_second', 'pt_first'] },
  })
  await toolbar.submit()
  assert.deepEqual(JSON.parse(JSON.stringify(toolbar.submitted)), [
    { tool: 'measure_distance', dimension: '2d', points: ['pt_second', 'pt_first'] },
  ])
  assert.equal(toolbar.messages.at(-1), '5 đv')
})

test('toolbar converts 3D vector components to numbers and rejects missing components', async () => {
  const tool = {
    name: 'translate', label: 'Tịnh tiến', dimensions: ['2d', '3d'],
    point_range: [1, 1], required_object_types: [],
    input_schema: { properties: { direction: { type: 'array' } }, required: ['points', 'direction'] },
  }
  const good = renderToolbar({ tool, dimension: '3d', values: {
    points: ['pt_origin'], direction: ['0', '-1.25', '7'], label: ['P'],
  } })
  await good.submit()
  assert.deepEqual(JSON.parse(JSON.stringify(good.submitted[0])), {
    tool: 'translate', dimension: '3d', label: 'P', points: ['pt_origin'], direction: [0, -1.25, 7],
  })

  const missing = renderToolbar({ tool, dimension: '3d', values: {
    points: ['pt_origin'], direction: ['0', '', '7'],
  } })
  await missing.submit()
  assert.deepEqual(missing.submitted, [])
  assert.match(missing.messages.at(-1), /Hãy nhập đủ/)
})
