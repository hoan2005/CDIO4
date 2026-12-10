import { useState } from 'react'
import { ChevronDown, Eye, EyeOff, Layers, Link2, Paperclip, SlidersHorizontal, Trash2, X } from 'lucide-react'
import { useAppStore } from '@/store/useAppStore'
import type { CanvasObjectWithMeta, GeometryCommand } from '@/types'
import { objectName } from '@/utils/canvasChatContext'
import { ToolIcon } from './geometryToolCatalog'

function Properties({ item, run, busy }: {
  item: CanvasObjectWithMeta; run: (command: GeometryCommand) => void; busy: boolean
}) {
  const {id, object} = item
  const style = object.display_style ?? {}
  const originalColor = 'color' in object ? object.color : undefined
  const [label, setLabel] = useState(object.label ?? '')
  const setStyle = (styles: NonNullable<typeof object.display_style>) => run({tool:'set_object_style', target_id:id, ...styles})
  return <div className="vm-properties">
    <form onSubmit={event => { event.preventDefault(); if (label.trim()) run({tool:'rename_object', target_id:id, label:label.trim()}) }}>
      <label>Tên đối tượng<input type="text" disabled={busy} value={label} maxLength={80} onChange={event => setLabel(event.target.value)}/></label>
      <button className="vm-outline" disabled={busy || !label.trim() || label.trim() === object.label}>Đổi tên</button>
    </form>
    <form onSubmit={event => {
      event.preventDefault()
      const data = new FormData(event.currentTarget)
      setStyle({color:String(data.get('color')),stroke_width:Number(data.get('width')),opacity:Number(data.get('opacity')) / 100})
    }}>
      <label className="vm-property-row">Màu
        <input name="color" type="color" disabled={busy}
          defaultValue={style.color || (/^#[\da-f]{6}$/i.test(originalColor ?? '') ? originalColor : '#2563eb')} />
      </label>
      <label>Độ dày nét <input name="width" type="number" min={1} max={8} step={.5} defaultValue={style.stroke_width ?? 2.5} disabled={busy} /></label>
      <label>Độ đậm (%) <input name="opacity" type="number" min={0} max={100} defaultValue={Math.round((style.opacity ?? 1) * 100)} disabled={busy} /></label>
      <button className="vm-outline" disabled={busy}>Áp dụng kiểu</button>
    </form>
    <label className="vm-property-row">Hiện nhãn <input type="checkbox" checked={style.label_visible !== false} disabled={busy}
      onChange={event => setStyle({label_visible:event.target.checked})} /></label>
  </div>
}

export default function CanvasInspector({ run, onClose, onPick }: {
  run: (command: GeometryCommand) => void
  onClose: () => void
  onPick: (id: string, additive: boolean) => void
}) {
  const canvas = useAppStore(state => state.canvasObjects)
  const dimension = useAppStore(state => state.canvasMode)
  const ids = useAppStore(state => state.selectionIds)
  const explicitScope = useAppStore(state => state.attachedObjectIds)
  const attached = explicitScope ?? []
  const setAttached = useAppStore(state => state.setAttachedObjectIds)
  const selected = [...ids].reverse().flatMap(id => canvas.filter(item => item.id === id && item.object.dimension === dimension))[0]
  const busy = useAppStore(state => state.isLoading)
  const revision = useAppStore(state => state.canvasRevision)
  const objects = canvas.filter(({object}) => object.dimension === dimension)
  const scopedIds = explicitScope ?? ids
  const visibleScope = scopedIds.flatMap(id => canvas.filter(item => item.id === id))
  return <aside className="vm-inspector" aria-label="Bảng đối tượng và thuộc tính">
    <div className="vm-panel-title"><strong><Layers /> Đối tượng</strong>
      <button className="vm-icon" aria-label="Đóng bảng đối tượng" title="Đóng bảng đối tượng" onClick={onClose}><X /></button>
    </div>
    <div className="vm-inspector-scroll">
      {objects.length === 0 && <p className="vm-caption vm-inspector-empty">Các đối tượng {dimension.toUpperCase()} sẽ xuất hiện tại đây.</p>}
      <ul className="vm-objects">
        {objects.map(item => <li key={item.id} data-selected={ids.includes(item.id)}>
          <button className="vm-object-name" aria-pressed={ids.includes(item.id)} title={objectName(item)} onClick={event => onPick(item.id, event.shiftKey || event.ctrlKey || event.metaKey)}>
            <ToolIcon name={item.object.kind}/><span>{objectName(item)}</span>
          </button>
          <button className="vm-icon" disabled={busy} title={item.visible ? 'Ẩn đối tượng' : 'Hiện đối tượng'}
            aria-label={`${item.visible ? 'Ẩn' : 'Hiện'} ${objectName(item)}`}
            onClick={() => run({tool:'set_visibility', dimension, objects:[item.id], visible:!item.visible})}>
            {item.visible ? <Eye /> : <EyeOff />}
          </button>
        </li>)}
      </ul>
      <details className="vm-inspector-section" open>
        <summary><Link2 /> Ngữ cảnh bài toán<ChevronDown className="vm-chevron" /></summary>
        <div className="vm-section-body">
          <p className="vm-caption">Canvas · phiên bản {revision}</p>
          {visibleScope.length ? <div className="vm-chips">{visibleScope.map(item =>
            <span className="vm-chip" key={item.id} title={item.object.dimension.toUpperCase()}>{objectName(item)}
              {attached.includes(item.id) && <button title="Gỡ đính kèm" aria-label={`Gỡ ${objectName(item)}`}
                onClick={() => setAttached(attached.filter(id => id !== item.id))}><X /></button>}
            </span>)}</div> : <p className="vm-caption">Chọn hình để áp dụng cho câu hỏi.</p>}
          <button className="vm-outline" disabled={!ids.length} onClick={() => setAttached([...attached, ...ids])}>
            <Paperclip /> Đính kèm hình đã chọn
          </button>
        </div>
      </details>
      <details className="vm-inspector-section">
        <summary><SlidersHorizontal /> Thuộc tính<ChevronDown className="vm-chevron" /></summary>
        {selected ? <Properties key={JSON.stringify([selected.id, selected.object.label, selected.object.display_style])}
          item={selected} run={run} busy={busy} />
          : <p className="vm-caption vm-inspector-empty">Chọn một đối tượng.</p>}
        {selected && <div className="vm-section-body"><button className="vm-outline vm-delete" disabled={busy}
          onClick={() => run({tool:'delete_object', target_id:selected.id})}><Trash2 /> Xóa {objectName(selected)}</button></div>}
      </details>
    </div>
  </aside>
}
