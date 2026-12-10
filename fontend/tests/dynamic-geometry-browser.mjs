import { spawn } from 'node:child_process'
import { setTimeout as wait } from 'node:timers/promises'
import { mkdtemp, rm } from 'node:fs/promises'
import assert from 'node:assert/strict'

const profile = await mkdtemp('/tmp/visualmath03-browser-')
const chrome = spawn(process.env.CHROME_BIN || 'google-chrome', [
  '--headless', '--no-sandbox', '--disable-background-networking', '--disable-component-update',
  '--disable-sync', '--disable-extensions', '--disable-default-apps', '--no-first-run',
  '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows',
  '--proxy-server=http://127.0.0.1:9', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost',
  '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--window-size=1360,850',
  '--remote-debugging-pipe', '--user-data-dir=' + profile,
], { stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'], cwd: '/tmp' })
let id = 0
let buffer = ''
let sessionId
const pending = new Map()
const requests = []
chrome.stdio[4].on('data', data => {
  buffer += data.toString()
  const lines = buffer.split('\0')
  buffer = lines.pop()
  for (const line of lines) {
    const message = JSON.parse(line)
    if (message.id) pending.get(message.id)?.(message)
    if (message.method === 'Network.requestWillBeSent') requests.push(message.params.request)
    if (message.method === 'Runtime.exceptionThrown') console.error('Browser exception', message.params.exceptionDetails.text)
  }
})
function cdp(method, params = {}) {
  return new Promise((resolve, reject) => {
    const messageId = ++id
    const timer = setTimeout(() => reject(new Error('CDP timeout: ' + method)), 15000)
    pending.set(messageId, msg => {
      clearTimeout(timer); pending.delete(messageId)
      if (msg.error) reject(new Error(JSON.stringify(msg.error)))
      else resolve(msg.result)
    })
    chrome.stdio[3].write(JSON.stringify({ id: messageId, method, params, sessionId }) + '\0')
  })
}
async function evaluate(expression) {
  const result = await cdp('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description)
  return result.result.value
}
async function until(script) {
  for (let time = 0; time < 70; time++) {
    const value = await evaluate(script)
    if (value) return value
    await wait(100)
  }
  throw new Error('Timed out: ' + script)
}
const geometry = () => requests.filter(req => req.method === 'POST' && req.url.endsWith('/geometry/commands')).length
const chat = () => requests.filter(req => req.method === 'POST' && /\/chat(\/stream)?$/.test(req.url)).length
function report(times) {
  const sorted = times.slice(1).map((t, i) => t - times[i]).sort((a, b) => a - b)
  return { frames: times.length, fps: +(1000 * sorted.length / sorted.reduce((sum, x) => sum + x, 0)).toFixed(1),
    median_ms: sorted[Math.floor(sorted.length / 2)], p95_ms: sorted[Math.floor(sorted.length * .95)] }
}
async function drag(p, vector, capture, previewCheck) {
  const [x, y] = p
  const [dx, dy] = vector
  const send = (type, x, y) => cdp('Input.dispatchMouseEvent', {
    type, x, y, button: type === 'mouseMoved' ? 'none' : 'left', buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1,
  })
  await evaluate(`window.events03 = []; for(const type of ['pointerdown','pointerup','mousedown']) addEventListener(type, e=>events03.push([e.type,e.clientX,e.clientY,e.pointerId,e.target.className]), true)`)
  const before = geometry()
  const beforeMove = await capture()
  const beforeChat = chat()
  await send('mousePressed', x, y)
  await evaluate(`window.frames03 = []; window.capture03 = true;
    requestAnimationFrame(function tick(timestamp) {
      frames03.push(timestamp);
      if (capture03) requestAnimationFrame(tick);
    })`)
  for (let i = 1; i <= 16; i++) {
    await send('mouseMoved', x + dx * i / 16, y + dy * i / 16)
    await wait(12)
  }
  if (previewCheck) await until(previewCheck)
  const times = await evaluate('capture03 = false; frames03')
  const during = geometry() - before
  assert.equal(during, 0)
  assert.equal(chat() - beforeChat, 0)
  assert.deepEqual(await capture(), beforeMove)
  await send('mouseReleased', x + dx, y + dy)
  await until('!store03.getState().isLoading')
  await wait(100)
  const committed = await capture()
  if (JSON.stringify(committed) === JSON.stringify(beforeMove)) console.log('drag diagnostics', 
    JSON.stringify(await evaluate(`({ events: events03, alerts: Array.from(document.querySelectorAll('[role=alert]'),x=>x.textContent),
      konva: window.Konva?.stages?.map(stage=>({ width:stage.width(), height:stage.height(),
        circles:stage.find('Circle').map(c=>[c.x(),c.y(),c.radius(),c.fill()]) })) })`)), geometry() - before)
  assert.notDeepEqual(committed, beforeMove)
  assert.equal(geometry() - before, 1)
  assert.equal(chat() - beforeChat, 0)
  return { ...report(times), during, after: geometry() - before, LLM_chat_requests: chat() - beforeChat,
    before: beforeMove, afterPosition: committed }
}

try {
  const target = await cdp('Target.createTarget', { url: 'about:blank' })
  sessionId = (await cdp('Target.attachToTarget', { targetId: target.targetId, flatten: true })).sessionId
  await cdp('Network.enable')
  await cdp('Runtime.enable')
  await cdp('Page.bringToFront')
  await cdp('Page.navigate', { url: 'http://localhost:5173/' })
  await until("Boolean(document.querySelector('canvas'))")
  await evaluate(`(async () => {
    window.store03 = (await import('/src/store/useAppStore.ts')).useAppStore
    window.seed03 = async (commands, expected_revision) => {
      const { canvas, canvas_revision, point_modes } = await fetch('http://localhost:8000/geometry/commands', {
        method:'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({
          conversation_id:'phase03-browser', expected_revision, commands,
        })
      }).then(r=>r.json())
      store03.setState({conversationId:'phase03-browser',canvasRevision:canvas_revision,pointModes:point_modes})
      store03.getState().applyCanvasDelta(canvas)
      return canvas.add.length
    }
    window.find03 = label => store03.getState().canvasObjects.find(item=>item.object.label===label).object.position
    return true
  })()`)
  assert.equal(await evaluate(`seed03([
    ...[[0,0],[4,0],[-3,4],[3,4]].map((coordinates,index) =>
      ({tool:'create_point', key:'p'+index, coordinates, label:'ABCD'[index]})),
    {tool:'create_midpoint', points:['@p0','@p1'], label:'M'},
    {tool:'create_midpoint', points:['@p2','@p3'], label:'N'},
  ], 0)`), 6)
  await evaluate("store03.getState().setCanvasMode('2d')")
  await until("Boolean(document.querySelector('.konvajs-content'))")
  await until(`(() => {
    const stage = window.Konva?.stages[0]
    return stage?.getIntersection({ x: stage.width() / 2, y: stage.height() / 2 })?.getClassName() === 'Circle'
  })()`)
  const origin = await evaluate(`(() => {
    const r = document.querySelector('.konvajs-content').getBoundingClientRect()
    return [r.x + r.width / 2, r.y + r.height / 2]
  })()`)
  const liveMidpoint = `(() => {
    const stage = window.Konva.stages[0]
    return stage.find('Circle').some(node => node.radius() === 10
      && Math.abs(node.x() - stage.width() / 2 - 80) < 1
      && node.y() < stage.height() / 2 - 30)
  })()`
  const planar = await drag(origin, [0, -100],
    () => evaluate("[find03('A'),find03('M'),find03('N')]"), liveMidpoint)
  const [a, m, n] = planar.afterPosition
  assert.ok(Math.abs(a[1] - 2.5) < 1e-5)
  assert.ok(Math.abs(m[1] - a[1] / 2) < 1e-5)
  assert.deepEqual(n, planar.before[2])
  console.log('2D', JSON.stringify(planar))
  const dependency = await evaluate(`(async () => {
    const { buildDragPreview } = await import('/src/components/canvas/geometryDragPreview.ts')
    const objects = store03.getState().canvasObjects
    const id = objects.find(item => item.object.label==='A').id
    const apply = buildDragPreview(objects, '2d')(id, 'free')
    const time = performance.now()
    for(let i=0;i<10000;i++) apply([0, i/1000])
    return {  calls: 10000, mean_ms: (performance.now()-time)/10000 }
  })()`)
  console.log('dependency', JSON.stringify(dependency))
  assert.equal(await evaluate(`seed03([
    {tool:'create_point', key:'e', label:'E', coordinates:[0,0,0]},
    {tool:'create_point', key:'f', label:'F', coordinates:[4,0,0]},
    {tool:'create_midpoint', points:['@e','@f'], label:'P'},
  ], store03.getState().canvasRevision)`), 3)
  await evaluate("store03.getState().setCanvasMode('3d')")
  await until("Boolean(document.querySelector('select[aria-label=\"Hướng kéo điểm 3D\"]'))")
  await wait(900)
  const three = await evaluate(`(async () => {
    const url = performance.getEntriesByType('resource').map(r=>r.name).find(u=>u.includes('/@react-three_fiber.js'))
    const { _roots } = await import(url)
    const element = document.querySelector('canvas')
    const state = _roots.get(element).store.getState()
    const rect = element.getBoundingClientRect()
    const ndc = state.camera.position.clone().set(0,0,0).project(state.camera)
    return [rect.x + (1 + ndc.x) * rect.width / 2, rect.y + (1 - ndc.y) * rect.height / 2]
  })()`)
  await evaluate(`(() => {
    const axis = document.querySelector('select[aria-label="Hướng kéo điểm 3D"]')
    axis.value='z'; axis.dispatchEvent(new Event('change', { bubbles:true }))
  })()`)
  const spatial = await drag(three, [0, -70], () => evaluate("[find03('E'),find03('P')]"))
  const [e, p] = spatial.afterPosition
  assert.deepEqual(e.slice(0, 2), [0, 0])
  assert.ok(Math.abs(p[2] - e[2] / 2) < 1e-5)
  console.log('3D', JSON.stringify(spatial))
} finally {
  chrome.kill('SIGTERM')
  await wait(300)
  await rm(profile, {recursive:true,force:true,maxRetries:2})
}
