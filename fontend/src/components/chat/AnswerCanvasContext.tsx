import { Focus, Workflow } from 'lucide-react'
import { useAppStore } from '@/store/useAppStore'
import type { Message } from '@/types'
import { geometryFingerprint } from '@/utils/canvasChatContext'

export default function AnswerCanvasContext({ context }: {context: NonNullable<Message['canvasContext']>}) {
  const objects = useAppStore(state => state.canvasObjects)
  const highlight = useAppStore(state => state.highlightCanvasObjects)
  const byId = new Map(objects.map(object => [object.id, object]))
  const entries = Object.entries(context.fingerprints)
  if (!entries.length && !context.references.length && !context.steps.length) return null
  const stale = entries.some(([id, original]) => {
    const current = byId.get(id)
    return !current || geometryFingerprint(current) !== original
  })
  return <div className="vm-answer-context" aria-label="Canvas dùng cho lời giải">
    <p className="vm-caption">Canvas lúc gửi · phiên bản {context.revision}</p>
    {stale && <p className="vm-stale" role="status">Dữ kiện đã thay đổi. Cần tính lại lời giải.</p>}
    <div className="vm-chips">
      {context.references.map(({id,label}) => <button type="button" className="vm-chip" key={id}
        disabled={!byId.has(id)} title={`Làm nổi bật ${label}`} onClick={() => highlight([id])}><Focus />{label}</button>)}
    </div>
    {context.steps.length > 0 && <details>
      <summary>Các bước dựng liên quan</summary>
      <div className="vm-chips">
        {context.steps.map(({id,label}) => <button className="vm-chip" type="button" key={id} disabled={!byId.has(id)} onClick={() => {
          const object = byId.get(id)?.object
          highlight([id, ...(object?.dependencies ?? []), ...(object?.geometry_command?.points ?? []), ...(object?.geometry_command?.objects ?? [])])
        }}><Workflow />{label}</button>)}
      </div>
    </details>}
  </div>
}
