import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowLeft, Check, Hand, MousePointer2, Search, X } from 'lucide-react'
import { groups2D, groups3D, ToolIcon, toolGroup } from './geometryToolCatalog'
import { chatService } from '@/services/chatService'
import { useAppStore } from '@/store/useAppStore'
import { getCanvasPointTargets } from '@/utils/canvasPointTargets'
import type { CanvasObjectWithMeta, GeometryCommand, GeometryField, GeometryResult, GeometryTool } from '@/types'

const fieldLabels: Record<string, string> = {
  coordinates: 'Tọa độ', direction: 'Vector hướng', normal: 'Pháp tuyến', radius: 'Bán kính',
  length: 'Độ dài hoặc chiều cao theo định nghĩa của phép dựng', height: 'Chiều cao',
  angle: 'Góc (độ)', sweep: 'Số đo cung (độ)', t: 'Tham số trên đường', side: 'Chọn phía',
  sides: 'Số cạnh', top_length: 'Độ dài đáy trên', a: 'Bán trục a', b: 'Bán trục b',
  width: 'Chiều rộng', mode: 'Phép biến đổi',
  orientation: 'Hướng', factor: 'Tỉ số vị tự', visible: 'Hiển thị', x: 'Hoành độ tiếp điểm',
  origin: 'Tọa độ điểm đi qua', generated_labels: 'Ký hiệu các đỉnh sinh thêm',
  fixed: 'Cố định điểm', auxiliary: 'Đường phụ', show_extension: 'Hiện phần kéo dài',
  endpoint_label: 'Tên đầu mút', lock_anchor: 'Khóa điểm neo',
  x_range: 'Khoảng hoành độ', expression: 'Hàm số', index: 'Chỉ số giao điểm (bắt đầu từ 0)',
}
const choices: Record<string, string> = {
  left: 'Trái', right: 'Phải', first: 'Nhánh thứ nhất', second: 'Nhánh thứ hai',
  horizontal: 'Ngang', vertical: 'Dọc',
  translate: 'Tịnh tiến', reflect_line: 'Đối xứng trục', reflect_center: 'Đối xứng tâm',
  reflect_plane: 'Đối xứng qua mặt phẳng', rotate: 'Phép quay', dilate: 'Phép vị tự',
}
const units: Record<string, string> = { length: 'đv', area: 'đv²', volume: 'đv³', deg: '°' }
const common = new Set(['tool', 'key', 'label', 'dimension', 'points', 'objects'])
const control = 'w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm'

function FieldInput({ name, field, required, dimension, toolName, onValue }: {
  name: string; field: GeometryField; required: boolean; dimension: '2d' | '3d'; toolName: string; onValue?: (value: string) => void
}) {
  const spec = field.anyOf?.find(value => value.type && value.type !== 'null') ?? field
  const label = fieldLabels[name] ?? name
  if (spec.type === 'array') {
    if (name === 'generated_labels') return <label>{label}
      <input name={name} className={control} placeholder={toolName === 'create_cube' ? 'B, C, D, E, F, G, H' : 'C, D'} />
    </label>
    const components = name === 'x_range' ? ['Từ', 'Đến'] : dimension === '3d' ? ['x', 'y', 'z'] : ['x', 'y']
    const mustFill = required
    return <fieldset>
      <legend>{label}</legend>
      <div className="flex gap-2">
        {components.map(axis => <label key={axis} className="min-w-0 flex-1">{axis}
          <input name={name} type="number" step="any" required={mustFill} className={control} />
        </label>)}
      </div>
    </fieldset>
  }
  return <label className="block">{label}
    {spec.enum || spec.type === 'boolean'
      ? <select name={name} required={required} defaultValue={String(field.default ?? '')} className={control} onChange={event => onValue?.(event.target.value)}>
          {!required && field.default === undefined && <option value="">Chọn theo điều kiện</option>}
          {spec.type === 'boolean'
            ? <><option value="true">Hiện</option><option value="false">Ẩn</option></>
            : spec.enum?.filter(value => dimension === '3d' || value !== 'reflect_plane').map(value => <option key={value} value={value}>{choices[value] ?? value}</option>)}
        </select>
      : <input name={name} required={required} className={control} defaultValue={String(field.default ?? '')}
          type={spec.type === 'number' || spec.type === 'integer' ? 'number' : 'text'}
          step={spec.type === 'integer' ? 1 : 'any'} />}
  </label>
}

export interface ToolCanvasInteraction {
  tool: string
  points: number[][]
  inputIds: string[]
  preview: CanvasObjectWithMeta[]
  pick: (id: string) => void
  place: (position: number[]) => void
}

type Step =
  | { phase: 'IDLE' | 'SELECT_INPUTS' | 'PREVIEW' | 'EXECUTE' | 'COMPLETE' }
  | { phase: 'CONFIRM'; command: GeometryCommand; revision: number; result: GeometryResult }

const measurementText = (result: GeometryResult) => {
  const measurement = result.results[0]
  return measurement.value === undefined ? '' :
    `${new Intl.NumberFormat('vi-VN', { maximumSignificantDigits: 8 }).format(measurement.value)} ${units[measurement.unit ?? ''] ?? ''}`
}

export default function GeometryToolbar({ shown, mode, onMode, onInteraction, onClose }: {
  shown: boolean
  mode: 'select' | 'pan'
  onMode: (value: 'select' | 'pan') => void
  onInteraction: (value: ToolCanvasInteraction | null) => void
  onClose: () => void
}) {
  const dimension = useAppStore(state => state.canvasMode)
  const canvas = useAppStore(state => state.canvasObjects)
  const busy = useAppStore(state => state.isLoading)
  const run = useAppStore(state => state.runGeometryCommand)
  const choose = useAppStore(state => state.setSelectedObject)
  const revision = useAppStore(state => state.canvasRevision)
  const [tools, setTools] = useState<GeometryTool[]>([])
  const [loadError, setLoadError] = useState('')
  const [retry, setRetry] = useState(0)
  const [step, setStep] = useState<Step>({phase:'IDLE'})
  const [toolName, setToolName] = useState('')
  const [group, setGroup] = useState('Cơ bản')
  const [query, setQuery] = useState('')
  const [transformMode, setTransformMode] = useState('')
  const [pointCount, setPointCount] = useState(0)
  const [pointIds, setPointIds] = useState<string[]>([])
  const [objectIds, setObjectIds] = useState<string[]>([])
  const [coordinates, setCoordinates] = useState<string[]>([])
  const [message, setMessage] = useState('')
  const request = useRef<AbortController | null>(null)
  const form = useRef<HTMLFormElement>(null)
  const fallbackConversation = useRef<string>()
  const available = tools.filter(item => item.dimensions.includes(dimension))
  const tool = available.find(item => item.name === toolName)
  const fields = Object.entries(tool?.input_schema.properties ?? {}).filter(([name]) => !common.has(name))
  const requiredNormal = dimension === '3d' && ['create_circle', 'create_circle_through_point', 'create_perpendicular_line', 'rotate'].includes(toolName)
  const points = getCanvasPointTargets(canvas, dimension).filter(point => point.id)
  const objectTransform = toolName === 'transform_object'
  const needsAnchor = objectTransform && transformMode !== '' && transformMode !== 'translate'
  const fieldsForMode = fields.filter(([name]) => {
    if (name === 'normal' && dimension === '2d') return false
    if (name === 'generated_labels' && toolName === 'create_cube' && pointCount !== 1) return false
    if (!objectTransform || name === 'mode') return true
    return (['translate','reflect_line'].includes(transformMode) && name === 'direction') ||
      (transformMode === 'reflect_plane' && name === 'normal') ||
      (transformMode === 'rotate' && (name === 'angle' || name === 'normal')) ||
      (transformMode === 'dilate' && name === 'factor')
  })
  const count = objectTransform ? Number(needsAnchor) : tool ? Math.min(tool.point_range[1], Math.max(tool.point_range[0], pointCount)) : 0
  const nextPoint = Array.from({length:count}, (_, i) => i).find(i => !pointIds[i])
  const nextObject = tool?.required_object_types.findIndex((_, i) => !objectIds[i]) ?? -1
  const canPick = step.phase === 'SELECT_INPUTS' && !!tool
  const normalized = (text: string) => text.toLocaleLowerCase('vi').normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/g, 'd')
  const filtered = (query.trim() ? available.filter(item => normalized(item.label).includes(normalized(query.trim())))
    : group === 'Cơ bản' ? ['create_point', 'create_segment', 'create_midpoint', 'create_triangle', 'create_circle_through_point',
      ...(dimension === '3d' ? ['create_pyramid', 'create_cube', 'create_sphere'] : ['create_line', 'create_circle'])]
      .flatMap(name => available.filter(item => item.name === name))
      : available.filter(item => toolGroup(item.name, dimension) === group))

  useEffect(() => {
    if (!shown || tools.length) return
    let cancelled = false
    chatService.geometryTools().then(data => { if (!cancelled) setTools(data) })
      .catch(error => { if (!cancelled) setLoadError(error.message) })
    return () => { cancelled = true }
  }, [retry, shown, tools.length])

  const stop = () => {
    request.current?.abort()
    setStep({phase:'IDLE'})
    setToolName('')
    setMessage('')
  }

  useEffect(() => {
    stop()
    setGroup('Cơ bản')
  }, [dimension])


  useEffect(() => {
    const cancel = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && toolName && step.phase !== 'EXECUTE') {
        event.preventDefault()
        stop()
      }
    }
    window.addEventListener('keydown', cancel)
    return () => window.removeEventListener('keydown', cancel)
  }, [toolName, step.phase])

  useEffect(() => {
    if (step.phase === 'CONFIRM' && step.revision !== revision) {
      setStep({phase:'SELECT_INPUTS'})
      setMessage('Canvas đã đổi. Hãy xem trước lại.')
    }
  }, [revision, step])

  function setInput(setter: React.Dispatch<React.SetStateAction<string[]>>, index: number, value: string) {
    setter(current => Object.assign([...current], {[index]: value}))
    setMessage('')
  }

  useEffect(() => {
    if (!tool || step.phase === 'IDLE' || step.phase === 'COMPLETE') {
      onInteraction(null)
      return
    }
    onInteraction({
      tool: tool.name,
      inputIds: [...pointIds, ...objectIds].filter(Boolean),
      points: pointIds.flatMap(id => points.filter(point => point.id === id).map(point => point.position)),
      preview: step.phase === 'CONFIRM' ? [
        ...step.result.canvas.add.map(object => ({id:object.id, object, visible:true})),
        ...step.result.canvas.update.map(object => ({id:`preview-${object.id}`, object:{...object, hidden:false}, visible:true})),
      ] : [],
      pick: id => {
        if (!canPick) return
        if (nextPoint !== undefined && points.some(point => point.id === id)) {
          setInput(setPointIds, nextPoint, id)
        } else if (nextObject >= 0 && canvas.some(item => item.id === id &&
          tool.required_object_types[nextObject].includes(item.object.kind))) {
          setInput(setObjectIds, nextObject, id)
        } else setMessage('Hãy chọn đầu vào phù hợp với bước dựng hiện tại.')
      },
      place: position => {
        if (canPick && tool.name === 'create_point') {
          setCoordinates(position.map(value => String(Number(value.toPrecision(12)))))
          setMessage('')
        }
      },
    })
  }, [shown, tool, step, canvas, pointIds, objectIds, count, onInteraction])

  // Two-click constructions can go directly to preview once Canvas supplies all their inputs.
  useEffect(() => {
    if (canPick && count > 0 && nextPoint === undefined && !tool.required_object_types.length &&
      ['create_midpoint', 'create_line', 'create_circle_through_point', 'create_triangle'].includes(tool.name) &&
      !(requiredNormal || message)) form.current?.requestSubmit()
  }, [tool, pointIds, count, canPick])

  function activate(item: GeometryTool) {
    request.current?.abort()
    setToolName(item.name)
    setPointCount(item.point_range[0])
    setTransformMode('')
    setPointIds([])
    setObjectIds([])
    setCoordinates([])
    setMessage('')
    setStep({phase:'SELECT_INPUTS'})
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!tool || !canPick || busy) return
    const values = new FormData(event.currentTarget)
    const command: GeometryCommand = {tool: tool.name, dimension}
    const label = String(values.get('label') ?? '').trim()
    if (label) command.label = label
    for (const key of ['points', 'objects']) if (values.has(key)) command[key] = values.getAll(key)
    for (const [name, field] of fieldsForMode) {
      const spec = field.anyOf?.find(candidate => candidate.type && candidate.type !== 'null') ?? field
      const entries = values.getAll(name).map(String)
      if (!entries.some(Boolean)) continue
      if (spec.type === 'array' && entries.includes('')) {
        setMessage('Hãy nhập đủ các thành phần của ' + (fieldLabels[name] ?? name) + '.')
        return
      }
      const [value] = entries
      command[name] = name === 'generated_labels' ? value.split(',').map(label => label.trim()).filter(Boolean)
        : spec.type === 'array' ? entries.map(Number)
        : spec.type === 'number' || spec.type === 'integer' || typeof spec.enum?.[0] === 'number' ? Number(value)
        : spec.type === 'boolean' ? value === 'true' : value
    }
    const controller = new AbortController()
    request.current?.abort()
    request.current = controller
    const conversationId = useAppStore.getState().conversationId ?? (fallbackConversation.current ??= crypto.randomUUID())
    setStep({phase:'PREVIEW'})
    setMessage('')
    try {
      const result = await chatService.runGeometryCommand(conversationId, command, revision, true, controller.signal)
      if (!controller.signal.aborted) setStep({phase:'CONFIRM', command, result, revision})
    } catch (error) {
      if (!controller.signal.aborted) {
        setMessage(error instanceof Error ? error.message : String(error))
        setStep({phase:'SELECT_INPUTS'})
      }
    }
  }

  async function confirm() {
    if (step.phase !== 'CONFIRM' || busy) return
    setStep({phase:'EXECUTE'})
    try {
      const result = await run(step.command, step.revision)
      const id = result.results[0].object_id
      if (id) choose({id, x:null, y:null})
      setMessage(measurementText(result) || 'Đã cập nhật hình.')
      setStep({phase:'COMPLETE'})
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error))
      setStep({phase:'SELECT_INPUTS'})
    }
  }

  const selectedGroup = dimension === '2d' ? groups2D : groups3D
  return <aside className="vm-tools" aria-label="Công cụ dựng hình" hidden={!shown}>
    <div className="vm-panel-title"><strong>Công cụ hình học</strong>
      <button className="vm-icon" type="button" title="Đóng công cụ" aria-label="Đóng công cụ" onClick={() => { stop(); onClose() }}><X /></button>
    </div>
    <div className="vm-tools-body">
      <div className="vm-tool-grid vm-pointer-tools">
        <button className="vm-tool" aria-pressed={mode === 'select' && !tool} title="Chọn, kéo điểm, Shift để chọn nhiều"
          onClick={() => { stop(); onMode('select') }}><MousePointer2 />Chọn & kéo</button>
        <button className="vm-tool" aria-pressed={mode === 'pan' && !tool} title={dimension === '3d' ? 'Xoay, kéo điểm hoặc dùng nút phải để pan' : 'Kéo nền để di chuyển'}
          onClick={() => { stop(); onMode('pan') }}><Hand />{dimension === '3d' ? 'Xoay' : 'Di chuyển'}</button>
      </div>
      {tool ? <section className="vm-tool-work" data-phase={step.phase}>
        <button className="vm-back" disabled={step.phase === 'EXECUTE'} onClick={stop}><ArrowLeft /> Danh mục</button>
        <h3><ToolIcon name={tool.name} />{tool.label}</h3>
        <p className="vm-caption">{tool.preconditions}</p>
        {step.phase === 'SELECT_INPUTS' && <p className="vm-tool-hint">
          {tool.name === 'create_point' ? (dimension === '3d' ? 'Chọn trên mặt phẳng Oxy hoặc nhập tọa độ.' : 'Chọn vị trí trên Canvas hoặc nhập tọa độ.')
            : nextPoint !== undefined ? `Chọn ${(tool.point_roles?.[nextPoint] ?? `điểm thứ ${nextPoint + 1}`).toLocaleLowerCase('vi')}.`
            : nextObject >= 0 ? `Chọn ${(tool.object_roles?.[nextObject] ?? `đối tượng thứ ${nextObject + 1}`).toLocaleLowerCase('vi')}.`
            : 'Kiểm tra đầu vào và xem trước.'}
        </p>}
        <form key={tool.name} ref={form} onSubmit={submit} hidden={step.phase !== 'SELECT_INPUTS'} className="vm-tool-form">
          {!objectTransform && tool.point_range[0] !== tool.point_range[1] && <label>Số điểm
            <input type="number" min={tool.point_range[0]} max={tool.point_range[1]} className={control}
              value={pointCount} onChange={event => setPointCount(event.currentTarget.valueAsNumber || 0)} />
          </label>}
          {Array.from({length:count}, (_, i) => <label key={i}>{tool.point_roles?.[i] ?? `Điểm ${i + 1}`}
            <select name="points" required className={control} value={pointIds[i] ?? ''} onChange={event => setInput(setPointIds, i, event.target.value)}>
              <option value="">Chọn điểm</option>
              {points.map(point => <option key={point.id} value={point.id}>{point.name} ({point.position.join(', ')})</option>)}
            </select>
          </label>)}
          {tool.required_object_types.map((kinds, i) => <label key={i}>{tool.object_roles?.[i] ?? `Đối tượng ${i + 1}`}
            <select name="objects" required className={control} value={objectIds[i] ?? ''} onChange={event => setInput(setObjectIds, i, event.target.value)}>
              <option value="">Chọn đối tượng</option>
              {canvas.filter(item => item.object.dimension === dimension && kinds.includes(item.object.kind)).map(({id, object}, index) =>
                <option key={id} value={id}>{object.label || object.kind} · {index + 1}</option>)}
            </select>
          </label>)}
          {fieldsForMode.map(([name, field]) =>
            name === 'coordinates' && tool.name === 'create_point'
              ? <fieldset key={name}><legend>Tọa độ</legend><div className="flex gap-2">
                  {[...dimension === '2d' ? 'xy' : 'xyz'].map((axis, index) => <label key={axis} className="min-w-0 flex-1">{axis}
                    <input name="coordinates" type="number" step="any" required className={control} value={coordinates[index] ?? ''}
                      onChange={event => setInput(setCoordinates, index, event.target.value)} />
                  </label>)}</div></fieldset>
              : <FieldInput key={name} name={name} field={field} dimension={dimension} toolName={toolName}
                  onValue={name === 'mode' ? setTransformMode : undefined}
                  required={tool.input_schema.required.includes(name) || (name === 'normal' && requiredNormal) ||
                    (toolName === 'create_cube' && pointCount === 1 && name === 'length') || (objectTransform && name !== 'mode')}/>,
          )}
          {!tool.name.startsWith('measure_') && !['highlight_object','set_visibility'].includes(tool.name) &&
            <label>Ký hiệu tùy chọn<input name="label" className={control} maxLength={80} /></label>}
          <button className="vm-primary" disabled={busy} type="submit">Xem trước</button>
        </form>
        {step.phase === 'CONFIRM' && <div className="vm-confirm">
          <p>{measurementText(step.result) || 'Kiểm tra bản xem trước trên Canvas.'}</p>
          <button className="vm-primary" disabled={busy} onClick={confirm}><Check /> Xác nhận</button>
          <button className="vm-back" onClick={() => { setMessage('Sửa đầu vào rồi xem trước lại.'); setStep({phase:'SELECT_INPUTS'}) }}>Sửa đầu vào</button>
        </div>}
        {step.phase === 'PREVIEW' && <p role="status">Đang tính bản xem trước…</p>}
        {step.phase === 'EXECUTE' && <p role="status">Đang cập nhật Canvas…</p>}
        {message && <p className="vm-caption" role="status">{message}</p>}
        {step.phase === 'COMPLETE' && <button className="vm-primary" onClick={() => activate(tool)}>Dựng tiếp</button>}
      </section> : <>
        <label className="vm-search"><Search /><input value={query} placeholder="Tìm công cụ" aria-label="Tìm công cụ"
          onChange={event => setQuery(event.target.value)} /></label>
        {!query.trim() && <div className="vm-categories" aria-label="Nhóm công cụ">
          {selectedGroup.map(name => <button key={name} aria-pressed={group === name} onClick={() => setGroup(name)}>{name}</button>)}
        </div>}
        {!tools.length && <p className="vm-caption" role="status">{loadError || 'Đang tải công cụ…'}
          {loadError && <button className="vm-back" onClick={() => { setLoadError(''); setRetry(value => value + 1) }}>Thử lại</button>}</p>}
        {!!tools.length && !filtered.length && <p className="vm-caption">Không tìm thấy công cụ.</p>}
        <div className="vm-tool-grid">
          {filtered.map(item => <button className="vm-tool" key={item.name} title={`${item.label} · ${item.preconditions}`}
            onClick={() => activate(item)}><ToolIcon name={item.name}/>{item.label}</button>)}
        </div>
      </>}
    </div>
  </aside>
}
