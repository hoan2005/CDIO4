import { spawn } from 'node:child_process'
import { setTimeout as wait } from 'node:timers/promises'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import assert from 'node:assert/strict'

const profile = await mkdtemp('/tmp/visualmath04-browser-')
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
const browserErrors = []
chrome.stdio[4].on('data', data => {
  buffer += data.toString()
  const lines = buffer.split('\0')
  buffer = lines.pop()
  for (const line of lines) {
    const message = JSON.parse(line)
    if (message.id) pending.get(message.id)?.(message)
    if (message.method === 'Network.requestWillBeSent') requests.push(message.params.request)
    if (message.method === 'Runtime.exceptionThrown') browserErrors.push(message.params.exceptionDetails.exception?.description ?? message.params.exceptionDetails.text)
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
  const status = await evaluate(`({tool:document.querySelector('.vm-tool-work')?.innerText,
    alerts:[...document.querySelectorAll('[role=alert]')].map(node=>node.innerText)})`)
  throw new Error('Timed out: ' + script + ' · ' + JSON.stringify(status) + ' · ' + browserErrors.join(' | '))
}
const commits = () => requests.filter(req => req.method === 'POST' && req.url.endsWith('/geometry/commands')).length
const chatRequests = () => requests.filter(req => req.method === 'POST' && /\/chat(\/stream)?$/.test(req.url)).length

const button = label => evaluate(`[...document.querySelectorAll('button')].find(el =>
  el.getClientRects().length && (el.getAttribute('aria-label') === ${JSON.stringify(label)} ||
    el.textContent.trim() === ${JSON.stringify(label)}))?.click()`)
const phase = name => until(`!!document.querySelector('[data-phase="${name}"]')`)
const selectedInputs = count => until(`[...document.querySelectorAll('.vm-tool-form select[name=points]')].filter(select=>select.value).length===${count}`)
const ready = () => until('!sceneStore.getState().isLoading')
const store = expression => evaluate(`(state => ${expression})(sceneStore.getState())`)
const pointAt = (x,y) => evaluate(`(() => {
  const rect = document.querySelector('.konvajs-content').getBoundingClientRect()
  return [rect.x+rect.width/2+(${x})*40, rect.y+rect.height/2-(${y})*40]
})()`)
function mouse(type, [x,y], modifiers=0, button='left') {
  return cdp('Input.dispatchMouseEvent', {type,x,y,modifiers,button,buttons:type === 'mouseReleased' ? 0 : button === 'right' ? 2 : 1,clickCount:1})
}
async function click(position, modifiers) {
  await cdp('Input.dispatchMouseEvent',{type:'mouseMoved',x:position[0],y:position[1],modifiers})
  await mouse('mousePressed',position,modifiers)
  await mouse('mouseReleased',position,modifiers)
}
async function drag(position, end, button='left') {
  await mouse('mousePressed',position,0,button)
  for (let i=1; i<=5; i++) {
    await mouse('mouseMoved',position.map((value,j) => value + (end[j]-value)*i/5),0,button)
    await wait(18)
  }
  await mouse('mouseReleased',end,0,button)
}
async function submitTool() {
  await button('Xem trước')
  try { await phase('CONFIRM') } catch (error) {
    throw new Error(await evaluate("document.querySelector('.vm-tool-work')?.innerText") || error.message)
  }
  await button('Xác nhận')
  await phase('COMPLETE')
  await button('Danh mục')
}
async function choosePoints(ids) {
  await evaluate(`document.querySelectorAll('.vm-tool-form select[name=points]').forEach((select,i) => {
    select.value=${JSON.stringify(ids)}[i]; select.dispatchEvent(new Event('change',{bubbles:true}))
  })`)
}
async function changeInput(selector, value) {
  await evaluate(`(() => {
    const input=document.querySelector(${JSON.stringify(selector)})
    const target=input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(target,'value').set.call(input,${JSON.stringify(value)})
    input.dispatchEvent(new Event('input',{bubbles:true}))
  })()`)
}
async function screenshot(name) {
  const directory = process.env.VISUALMATH_SCREENSHOTS
  if (!directory) return
  await wait(300)
  const {data} = await cdp('Page.captureScreenshot',{format:'png'})
  await writeFile(`${directory}/04-browser-${name}.png`,Buffer.from(data,'base64'))
}

try {
  const target = await cdp('Target.createTarget', { url: 'about:blank' })
  sessionId = (await cdp('Target.attachToTarget', { targetId: target.targetId, flatten: true })).sessionId
  await cdp('Network.enable')
  await cdp('Runtime.enable')
  await cdp('Page.bringToFront')
  await cdp('Page.navigate', {url:'http://localhost:5173/'})
  await until("!!document.querySelector('.konvajs-content') && [...document.querySelectorAll('.vm-tool')].some(el=>el.textContent==='Điểm')")
  await evaluate(`(async () => {
    const module = await fetch('/src/components/canvas/CanvasPanel.tsx').then(response=>response.text())
    const storePath = module.split('\"').find(value=>value.startsWith('/src/store/useAppStore.ts'))
    window.sceneStore = (await import(storePath)).useAppStore
    window.object = label => sceneStore.getState().canvasObjects.find(item => item.object.label === label)?.object
    window.run = command => sceneStore.getState().runGeometryCommand(command)
  })()`)
  const origin = await pointAt(0,0)
  for (const [x,y] of [[-4,-2],[2,-2],[-1,3],[4,0]]) {
    await evaluate("[...document.querySelectorAll('.vm-tool')].find(el=>el.textContent.trim()==='Điểm').click()")
    await phase('SELECT_INPUTS')
    await wait(80)
    await click(await pointAt(x,y))
    await until("!!document.querySelector('input[name=coordinates]')?.value")
    await submitTool()
  }
  const [a,b,c,o] = await store('state.canvasObjects.map(item => item.id)')
  assert.deepEqual(await store('state.canvasObjects.map(item => item.object.position)'), [[-4,-2],[2,-2],[-1,3],[4,0]])
  await button('Trung điểm')
  await phase('SELECT_INPUTS')
  await wait(60)
  await click(await pointAt(-4,-2))
  await selectedInputs(1)
  await wait(40)
  await click(await pointAt(2,-2))
  await phase('CONFIRM')
  assert.equal(await store('state.canvasObjects.length'),4)
  assert.ok(await evaluate("Konva.stages[0].find('.vm-preview').length"))
  const cancelCount = commits()
  await cdp('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27})
  await until("!document.querySelector('[data-phase]')")
  assert.equal(commits(),cancelCount)
  await button('Trung điểm')
  await phase('SELECT_INPUTS')
  await wait(60)
  await click(await pointAt(-4,-2))
  await selectedInputs(1)
  await wait(40)
  await click(await pointAt(2,-2))
  await phase('CONFIRM')
  await button('Xác nhận')
  await phase('COMPLETE')
  await button('Danh mục')
  assert.deepEqual(await store('state.canvasObjects[4].object.dependencies'),[a,b])
  await button('Tam giác')
  await phase('SELECT_INPUTS')
  await wait(75)
  for (const [index,[x,y]] of [[-4,-2],[2,-2],[-1,3]].entries()) {
    await click(await pointAt(x,y))
    await selectedInputs(index+1)
    await wait(40)
  }
  await phase('CONFIRM')
  await button('Xác nhận')
  await phase('COMPLETE')
  await button('Danh mục')
  const triangle = await store('state.canvasObjects[5].id')
  await button('Đường tròn biết tâm và bán kính')
  await phase('SELECT_INPUTS')
  await wait(60)
  await click(await pointAt(4,0))
  await changeInput('input[name=radius]','1.4')
  await submitTool()
  const circle = await store('state.canvasObjects[6].id')
  await button('Đường tròn biết tâm và một điểm')
  await phase('SELECT_INPUTS')
  await wait(60)
  await click(await pointAt(4,0))
  const cursor = await pointAt(5,1)
  await cdp('Input.dispatchMouseEvent',{type:'mouseMoved',x:cursor[0],y:cursor[1]})
  await until("Konva.stages[0].find('Circle').some(node => node.dash()?.join(',')==='6,4')")
  await button('Danh mục')
  assert.equal(chatRequests(),0)
  assert.equal(commits(),7)
  assert.ok(requests.some(request => request.url.endsWith('/geometry/preview')))
  await button('Hoàn tác')
  await until(`!sceneStore.getState().canvasObjects.some(item=>item.id==='${circle}')`)
  await button('Làm lại')
  await until(`sceneStore.getState().canvasObjects.some(item=>item.id==='${circle}')`)
  await ready()

  // Pan, wheel, fit, reset, select a region, and disambiguate the vertex on a polygon.
  await drag([origin[0]+15,origin[1]+200],[origin[0]+50,origin[1]+200])
  const marker = `Konva.stages[0].find('.vm-pickable').find(node=>node.getAttr('objectId')==='${o}').getClientRect().x`
  const panned = await evaluate(marker)
  await cdp('Input.dispatchMouseEvent',{type:'mouseWheel',x:origin[0],y:origin[1],deltaY:-180,deltaX:0})
  await until(`${marker} > ${panned}`)
  await button('Đặt lại góc nhìn')
  await button('Chọn & kéo')
  await drag(await pointAt(-5,4),await pointAt(3,-3))
  assert.ok((await store('state.selectionIds')).includes(triangle))
  await click(await pointAt(-4,-2),1)
  await until("document.querySelectorAll('.vm-overlap button').length >= 2")
  await click(await pointAt(0,-4))
  await drag(await pointAt(-4,-2),await pointAt(-4,-1))
  await until(`sceneStore.getState().canvasObjects.find(item=>item.id==='${a}').object.position[1]===-1`)
  assert.deepEqual(await store('state.canvasObjects[4].object.position'),[-1,-1.5])

  // Multi-selection, visual properties, scoped answer, and staleness.
  await evaluate(`sceneStore.getState().selectCanvasObjects(['${triangle}','${circle}'])`)
  await evaluate("document.querySelector('.vm-inspector .vm-outline').click()")
  assert.deepEqual(await store('state.attachedObjectIds'),[triangle,circle])
  await evaluate("document.querySelector('.vm-inspector-section:last-child summary').click()")
  await changeInput('.vm-properties input[type=text]','Đường tròn tâm D')
  await button('Đổi tên')
  await until("!!object('Đường tròn tâm D')")
  await evaluate("document.querySelector('.vm-properties input[type=checkbox]').click()")
  await until("object('Đường tròn tâm D').display_style?.label_visible===false")
  await button('Ẩn Đường tròn tâm D')
  await until("object('Đường tròn tâm D').hidden===true")
  await button('Hiện Đường tròn tâm D')
  await until("object('Đường tròn tâm D').hidden===false")
  await evaluate(`(() => {
    const fetchActual = window.fetch
    window.fetch = async (url, options) => {
      if (!String(url).endsWith('/chat/stream')) return fetchActual(url, options)
      window.scopedRequest = JSON.parse(options.body)
      const message = {id:'answer-04',role:'assistant',content:'Xét Tam giác và các điểm A, B.',timestamp:Date.now()}
      return new Response(JSON.stringify({type:'result',data:{conversation_id:scopedRequest.conversation_id,
        message,canvas:{add:[],update:[],remove:[]}}})+'\\n')
    }
  })()`)
  await changeInput('textarea','Xét hai hình đã chọn')
  await button('Gửi')
  await until("!!document.querySelector('.vm-answer-context')")
  assert.deepEqual(await evaluate('scopedRequest.selected_object_ids'),[triangle,circle])
  await evaluate("document.querySelector('.vm-answer-context .vm-chip').click()")
  assert.equal(await store('state.highlightIds[0]'), triangle)
  await evaluate("document.querySelector('.vm-answer-context details summary').click()")
  await evaluate("document.querySelector('.vm-answer-context details button').click()")
  assert.ok((await store('state.highlightIds')).includes(a))
  await evaluate(`(async () => { await run({tool:'move_point',points:['${b}'],coordinates:[2,-1],dimension:'2d'}) })()`)
  await until("!!document.querySelector('.vm-stale')")
  await evaluate("document.querySelectorAll('.vm-chat-context .vm-chip button')[0].click()")
  await evaluate("document.querySelectorAll('.vm-chat-context .vm-chip button')[0].click()")
  assert.deepEqual(await store('state.attachedObjectIds'),[])
  assert.equal(await evaluate("document.querySelectorAll('.vm-chat-context .vm-chip').length"),0)
  await button('Khung vừa hình')
  await screenshot('2d')

  // Create a 3D solid through its tool, rotate, pan, zoom, reset, and drag a real vertex.
  await button('3D')
  await until("!!document.querySelector('[aria-label=\"Hướng kéo điểm 3D\"]')")
  const solidPoints = await evaluate(`(async () => {
    const ids=[]
    for (const [label,coordinates] of [['P',[-2,-2,0]],['Q',[2,-2,0]],['R',[2,2,0]],['T',[-2,2,0]],['S',[0,0,4]]]) {
      ids.push((await run({tool:'create_point',dimension:'3d',label,coordinates})).canvas.add[0].id)
    }
    return ids
  })()`)
  await button('Hình chóp')
  await changeInput('.vm-tool-form input[type=number]','5')
  await choosePoints(solidPoints)
  await submitTool()
  await evaluate(`(async () => {
    const path = performance.getEntriesByType('resource').map(r=>r.name).find(url=>url.includes('/@react-three_fiber.js'))
    const {_roots} = await import(path)
    window.cameraRoot = () => _roots.get(document.querySelector('.vm-scene canvas')).store.getState()
    window.project = position => {
      const state = cameraRoot()
      const rect = document.querySelector('.vm-scene canvas').getBoundingClientRect()
      const p = state.camera.position.clone().set(...position).project(state.camera)
      return [rect.x+(1+p.x)*rect.width/2,rect.y+(1-p.y)*rect.height/2]
    }
  })()`)
  await button('Xoay')
  const before = await evaluate('cameraRoot().camera.position.toArray()')
  const corner = await evaluate(`(() => {const r=document.querySelector('.vm-scene canvas').getBoundingClientRect();return [r.left+70,r.top+135]})()`)
  await drag(corner,[corner[0]+65,corner[1]+45])
  assert.notDeepEqual(await evaluate('cameraRoot().camera.position.toArray()'),before)
  await drag(corner,[corner[0]+25,corner[1]],'right')
  assert.notDeepEqual(await evaluate('cameraRoot().controls.target.toArray()'),[0,0,2])
  await cdp('Input.dispatchMouseEvent',{type:'mouseWheel',x:corner[0],y:corner[1],deltaY:-110,deltaX:0})
  await button('Đặt lại góc nhìn')
  await wait(400)
  await evaluate(`(() => {
    const axis=document.querySelector('[aria-label="Hướng kéo điểm 3D"]')
    axis.value='z'
    axis.dispatchEvent(new Event('change',{bubbles:true}))
  })()`)
  const apex = await evaluate("project(object('S').position)")
  await drag(apex,[apex[0],apex[1]-30])
  await until("object('S').position[2] > 4.1")
  assert.deepEqual((await evaluate("object('S').position")).slice(0,2),[0,0])
  assert.equal(await store("state.canvasObjects.filter(item => item.object.dimension==='2d').length"),7)
  await button('Mặt phẳng tham chiếu Oxy')
  await button('Mặt phẳng tham chiếu Oxy')
  await button('Canvas toàn màn hình')
  await until("document.querySelector('.vm-app').dataset.full==='true'")
  assert.equal(await evaluate("getComputedStyle(document.querySelector('.vm-chat')).display"),'none')
  await screenshot('3d')
  await button('Thoát toàn màn hình')
  await button('2D')
  await until("!!document.querySelector('.konvajs-content')")
  assert.equal(await store("state.canvasObjects.filter(item => item.object.dimension==='3d').length"),6)
  await button('Khung vừa hình')
  assert.equal(chatRequests(),0)

  for (const [width,height] of [[1024,768],[768,900],[390,844]]) {
    await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:width<500})
    await until(`innerWidth===${width}`)
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"))
    assert.ok(await evaluate("document.querySelector('.vm-scene').getBoundingClientRect().width > 150"))
    if (width<900) {
      await button('Chat AI')
      await until("getComputedStyle(document.querySelector('.vm-chat')).display!=='none'")
      await button('Hình học')
      await until("getComputedStyle(document.querySelector('.vm-main')).display!=='none'")
    }
  }
  for (const label of ['Công cụ hình học','Đối tượng và thuộc tính']) {
    if (await evaluate(`document.querySelector('button[aria-label="${label}"]').getAttribute('aria-pressed')==='true'`)) await button(label)
  }
  await button('Khung vừa hình')
  await screenshot('mobile')
  assert.deepEqual(browserErrors,[])
  console.log('Phase 04 browser OK · tools, preview, 2D/3D drag, camera, selection, styles, multi-object chat context and layout')
} finally {
  chrome.kill('SIGTERM')
  await wait(300)
  await rm(profile,{recursive:true,force:true,maxRetries:2})
}
