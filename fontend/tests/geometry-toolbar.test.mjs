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
  const executed = []
  let phase = {phase:'SELECT_INPUTS'}
  const messages = []
  const state = {
    canvasMode: dimension, canvasObjects: [], isLoading: false, canvasRevision: 4, conversationId:'testing',
    async runGeometryCommand(command) {
      executed.push(command)
      return { results: [{ value: 5, unit: 'length' }] }
    },
  }
  const renderValues = () => [[tool], '', 0, phase, tool.name, 'Cơ bản', '', '', tool.point_range[0], [], [], [], '']
  const jsx = (type, props) => ({ type, props })
  const exports = {}
  let hookIndex, hookValues
  const modules = {
    react: {
      useState: () => {
        const index = hookIndex++
        return [hookValues[index], value => { if (index === 3) phase = value; if (index === 12) messages.push(value) }]
      },
      useRef: () => ({current:undefined}), useEffect: () => {},
    },
    'react/jsx-runtime': { jsx, jsxs: jsx },
    'lucide-react': {},
    './geometryToolCatalog': { groups2D: [], groups3D: [], ToolIcon: () => null, toolGroup: () => 'Cơ bản' },
    '@/services/chatService': {chatService: {async runGeometryCommand(conversation, command, revision, preview) {
      assert.equal(conversation, 'testing')
      assert.equal(revision, 4)
      assert.equal(preview, true)
      submitted.push(command)
      return {results: [{value:5,unit:'length'}]}
    }}},
    '@/store/useAppStore': { useAppStore: Object.assign(selector => selector(state), {getState: () => state}) },
    '@/utils/canvasPointTargets': { getCanvasPointTargets: () => points },
  }
  vm.runInNewContext(outputText, {
    exports, AbortController, require: name => modules[name],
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

  const render = () => {
    hookIndex = 0
    hookValues = renderValues()
    return exports.default({shown:true})
  }
  const form = find(render(), 'form')
  function confirm() {
    const buttons = []
    function collect(node) {
      if (!node) return
      if (Array.isArray(node)) return node.forEach(collect)
      if (node.type === 'button' && node.props.className === 'vm-primary' && node.props.onClick) buttons.push(node)
      collect(node.props?.children)
    }
    collect(render())
    assert.equal(buttons.length,1)
    return buttons[0].props.onClick()
  }
  return {
    submitted, messages, executed, confirm,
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
  assert.equal(toolbar.executed.length, 0)
  await toolbar.confirm()
  assert.deepEqual(toolbar.executed, toolbar.submitted)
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
