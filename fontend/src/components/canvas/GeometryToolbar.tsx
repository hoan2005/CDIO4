import { useEffect, useState, type FormEvent } from 'react'
import { chatService } from '@/services/chatService'
import { useAppStore } from '@/store/useAppStore'
import { getCanvasPointTargets } from '@/utils/canvasPointTargets'
import type { GeometryCommand, GeometryField, GeometryTool } from '@/types'

const fieldLabels: Record<string, string> = {
  coordinates: 'Tọa độ', direction: 'Vector hướng', normal: 'Pháp tuyến', radius: 'Bán kính',
  length: 'Độ dài hoặc chiều cao theo định nghĩa của phép dựng', height: 'Chiều cao',
  angle: 'Góc (độ)', sweep: 'Số đo cung (độ)', t: 'Tham số trên đường', side: 'Chọn phía',
  sides: 'Số cạnh', top_length: 'Độ dài đáy trên', a: 'Bán trục a', b: 'Bán trục b',
  width: 'Chiều rộng', mode: 'Phép biến đổi',
  orientation: 'Hướng', factor: 'Tỉ số vị tự', visible: 'Hiển thị', x: 'Hoành độ tiếp điểm',
  x_range: 'Khoảng hoành độ', expression: 'Hàm số', index: 'Chỉ số giao điểm (bắt đầu từ 0)',
}
const choices: Record<string, string> = {
  left: 'Trái', right: 'Phải', first: 'Nhánh thứ nhất', second: 'Nhánh thứ hai',
  horizontal: 'Ngang', vertical: 'Dọc',
  translate: 'Tịnh tiến', reflect_line: 'Đối xứng trục', reflect_center: 'Đối xứng tâm',
  reflect_plane: 'Đối xứng qua mặt phẳng', rotate: 'Phép quay', dilate: 'Phép vị tự',
}
const units: Record<string, string> = { length: 'đv', area: 'đv²', volume: 'đv³', deg: '°' }
const common = new Set(['tool', 'key', 'label', 'dimension', 'points', 'objects', 'auxiliary'])
const control = 'w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm'

function FieldInput({ name, field, required, dimension }: {
  name: string; field: GeometryField; required: boolean; dimension: '2d' | '3d'
}) {
  const spec = field.anyOf?.find(value => value.type !== undefined) ?? field
  const label = fieldLabels[name] ?? name
  if (spec.type === 'array') {
    const components = name === 'x_range' ? ['Từ', 'Đến'] : dimension === '3d' ? ['x', 'y', 'z'] : ['x', 'y']
    const mustFill = required || (dimension === '3d' && name === 'normal')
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
      ? <select name={name} required={required} defaultValue={String(field.default ?? '')} className={control}>
          {!required && field.default === undefined && <option value="">Chọn theo điều kiện</option>}
          {spec.type === 'boolean'
            ? <><option value="true">Hiện</option><option value="false">Ẩn</option></>
            : spec.enum?.map(value => <option key={value} value={value}>{choices[value] ?? value}</option>)}
        </select>
      : <input name={name} required={required} className={control} defaultValue={String(field.default ?? '')}
          type={spec.type === 'number' || spec.type === 'integer' ? 'number' : 'text'}
          step={spec.type === 'integer' ? 1 : 'any'} />}
  </label>
}

export default function GeometryToolbar() {
  const dimension = useAppStore(state => state.canvasMode)
  const canvas = useAppStore(state => state.canvasObjects)
  const busy = useAppStore(state => state.isLoading)
  const run = useAppStore(state => state.runGeometryCommand)
  const [open, setOpen] = useState(false)
  const [tools, setTools] = useState<GeometryTool[]>([])
  const [toolName, setToolName] = useState('create_point')
  const [pointCount, setPointCount] = useState(0)
  const [message, setMessage] = useState('')
  const available = tools.filter(tool => tool.dimensions.includes(dimension))
  const tool = available.find(tool => tool.name === toolName) ?? available[0]
  const fields = Object.entries(tool?.input_schema.properties ?? {}).filter(([name]) => !common.has(name))
  const points = getCanvasPointTargets(canvas, dimension).flatMap(point => {
    const id = point.id ?? canvas.find(({ object }) =>
      object.kind === 'point' && object.dimension === dimension && object.label === point.name,
    )?.id
    return id ? [{ ...point, id }] : []
  })

  useEffect(() => {
    if (!open || tools.length) return
    let cancelled = false
    chatService.geometryTools().then(list => {
      if (!cancelled) setTools(list)
    }).catch(error => {
      if (!cancelled) setMessage(error.message)
    })
    return () => { cancelled = true }
  }, [open, tools.length])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!tool) return
    const form = new FormData(event.currentTarget)
    const command: GeometryCommand = { tool: tool.name, dimension }
    const label = String(form.get('label') ?? '').trim()
    if (label) command.label = label
    for (const key of ['points', 'objects']) {
      if (form.has(key)) command[key] = form.getAll(key)
    }
    setMessage('')
    for (const [name, field] of fields) {
      const spec = field.anyOf?.find(candidate => candidate.type !== undefined) ?? field
      const values = form.getAll(name).map(String)
      if (!values.some(value => value !== '')) continue
      if (spec.type === 'array' && values.includes('')) {
        setMessage('Hãy nhập đủ các thành phần của ' + (fieldLabels[name] ?? name) + '.')
        return
      }
      const [value] = values
      command[name] = spec.type === 'array' ? values.map(Number)
        : spec.type === 'number' || spec.type === 'integer' ? Number(value)
        : spec.type === 'boolean' ? value === 'true' : value
    }
    try {
      const result = await run(command)
      const measurement = result.results[0]
      setMessage(measurement.value === undefined ? 'Đã cập nhật hình.'
        : `${new Intl.NumberFormat('vi-VN', { maximumSignificantDigits: 8 }).format(measurement.value)} ${units[measurement.unit ?? ''] ?? ''}`)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error))
    }
  }

  return <div className="relative">
    <button type="button" aria-expanded={open} onClick={() => { setOpen(value => !value); setMessage('') }}
      className="whitespace-nowrap rounded-lg border border-blue-200 bg-white px-2.5 py-2 text-xs font-semibold text-blue-800">
      Dựng hình
    </button>
    {open && <section aria-label="Công cụ dựng hình" className="absolute right-0 top-full z-30 mt-2 max-h-[65vh] w-72 max-w-[80vw] overflow-auto rounded-xl border border-slate-200 bg-white p-3 text-sm shadow-xl">
      {!tool ? <p role="status">{message || 'Đang tải công cụ…'}</p> : <>
        <label>Công cụ
          <select className={control} value={tool.name} onChange={event => {
            setToolName(event.target.value); setPointCount(0); setMessage('')
          }}>
            {available.map(item => <option key={item.name} value={item.name}>{item.label}</option>)}
          </select>
        </label>
        <form key={`${tool.name}-${dimension}`} onSubmit={submit} className="mt-2 space-y-2">
          <p className="text-xs text-slate-600">{tool.preconditions}</p>
          {tool.point_range[0] !== tool.point_range[1] && <label className="block">Số điểm
            <input type="number" min={tool.point_range[0]} max={tool.point_range[1]} className={control}
              value={pointCount || tool.point_range[0]} onChange={event => setPointCount(Number(event.target.value))} />
          </label>}
          {Array.from({ length: Math.min(tool.point_range[1], Math.max(tool.point_range[0], pointCount)) }, (_, i) =>
            <label key={i} className="block">{tool.point_roles?.[i] ?? `Điểm ${i + 1}`}
              <select name="points" required className={control} defaultValue="">
                <option value="">Chọn điểm</option>
                {points.map(p => <option key={p.id} value={p.id}>{p.name} ({p.position.join(', ')})</option>)}
              </select>
            </label>,
          )}
          {tool.required_object_types.map((kinds, i) => <label key={i} className="block">{tool.object_roles?.[i] ?? `Đối tượng ${i + 1}`}
            <select name="objects" required className={control} defaultValue="">
              <option value="">Chọn đối tượng</option>
              {canvas.filter(item => item.object.dimension === dimension && kinds.includes(item.object.kind))
                .map(({ id, object }, index) => <option key={id} value={id}>{object.label || tool.label} · {index + 1}</option>)}
            </select>
          </label>)}
          {fields.filter(([name]) => !(name === 'normal' && dimension === '2d')).map(([name, field]) =>
            <FieldInput key={name} name={name} field={field} dimension={dimension}
              required={tool.input_schema.required.includes(name)} />,
          )}
          {!tool.name.startsWith('measure_') && !['highlight_object', 'set_visibility'].includes(tool.name) &&
            <label className="block">Ký hiệu (tùy chọn)<input name="label" className={control} maxLength={80} /></label>}
          <button disabled={busy} type="submit" className="rounded-lg bg-blue-700 px-3 py-2 font-medium text-white disabled:opacity-50">
            {busy ? 'Đang xử lý…' : 'Thực hiện'}
          </button>
          {message && <p role="status" className="text-sm text-slate-700">{message}</p>}
        </form>
      </>}
    </section>}
  </div>
}
