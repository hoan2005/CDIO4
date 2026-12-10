import { useEffect, useState } from 'react'
import { Axis3D, Box, Focus, Grid2X2, Layers, Maximize2, Minimize2, PanelTopClose, Redo2, RotateCcw, Shapes, Undo2 } from 'lucide-react'
import { useAppStore } from '@/store/useAppStore'
import type { GeometryCommand } from '@/types'
import Canvas2D from './Canvas2D'
import Canvas3D from './Canvas3D'
import CanvasInspector from './CanvasInspector'
import GeometryToolbar, { type ToolCanvasInteraction } from './GeometryToolbar'

export default function CanvasPanel({ onHideCanvas, full, onFull }: {
  onHideCanvas: () => void; full: boolean; onFull: () => void
}) {
  const [toolsOpen, setToolsOpen] = useState(() => window.innerWidth > 680)
  const [inspectorOpen, setInspectorOpen] = useState(() => window.innerWidth > 1120)
  const [pointerMode, setPointerMode] = useState<'select' | 'pan'>('pan')
  const [axes2D, setAxes2D] = useState(false)
  const [axes3D, setAxes3D] = useState(true)
  const [grid2D, setGrid2D] = useState(false)
  const [grid3D, setGrid3D] = useState(true)
  const [viewAction, setViewAction] = useState<{kind:'fit' | 'reset'; token:number}>()
  const [action, setAction] = useState<ToolCanvasInteraction | null>(null)
  const [error, setError] = useState('')
  const objects = useAppStore(state => state.canvasObjects)
  const mode = useAppStore(state => state.canvasMode)
  const setMode = useAppStore(state => state.setCanvasMode)
  const run = useAppStore(state => state.runGeometryCommand)
  const busy = useAppStore(state => state.isLoading)
  const ids = useAppStore(state => state.selectionIds)
  const highlight = useAppStore(state => state.highlightIds)
  const select = useAppStore(state => state.selectCanvasObjects)
  const primary = useAppStore(state => state.selectedObject.id)
  const connect = useAppStore(state => state.connectCanvasPoints)
  const plot = objects.some(item => item.visible && item.object.dimension === '2d' && ['function','histogram','area_between'].includes(item.object.kind))
  const [plotAxes, setPlotAxes] = useState<boolean | null>(null)
  const [plotGrid, setPlotGrid] = useState<boolean | null>(null)
  const [savedPanels, savePanels] = useState<{tools:boolean; inspector:boolean} | null>(null)
  useEffect(() => {
    if (full && !savedPanels) {
      savePanels({tools:toolsOpen,inspector:inspectorOpen})
      setToolsOpen(false)
      setInspectorOpen(false)
    } else if (!full && savedPanels) {
      setToolsOpen(savedPanels.tools)
      setInspectorOpen(savedPanels.inspector)
      savePanels(null)
    }
  }, [full, savedPanels])
  const togglePanels = (panel: 'tools' | 'inspector') => {
    const overlay = window.innerWidth <= 1120
    if (panel === 'tools') {
      setToolsOpen(!toolsOpen)
      if (!toolsOpen && overlay) setInspectorOpen(false)
    } else {
      setInspectorOpen(!inspectorOpen)
      if (!inspectorOpen && overlay) setToolsOpen(false)
    }
  }
  const mutate = (command: GeometryCommand) => {
    setError('')
    void run(command).catch(error => setError(error.message))
  }
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || busy || (event.target as HTMLElement)?.closest('input,textarea,select,[contenteditable]')) return
      if ((event.ctrlKey || event.metaKey) && ['z','y'].includes(event.key.toLowerCase())) {
        event.preventDefault()
        mutate({tool:event.shiftKey || event.key.toLowerCase() === 'y' ? 'redo' : 'undo'})
      } else if (event.key === 'Delete' && primary && !action && (event.target as HTMLElement)?.closest('.vm-geometry')) {
        event.preventDefault()
        mutate({tool:'delete_object', target_id:primary})
      } else if (event.key === 'Escape' && full && !action) onFull()
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  }, [busy, full, action, onFull, primary])

  const pick = (id: string | null, additive = false) => {
    if (action) {
      if (id) action.pick(id)
      return
    }
    select(id ? [id] : [], additive)
  }
  const view = (kind: 'fit' | 'reset') => setViewAction(previous => ({kind, token:(previous?.token ?? 0) + 1}))
  const scene = {
    objects,
    selectedObjectId: primary,
    selectionIds: [...new Set([...ids, ...highlight, ...(action?.inputIds ?? [])])],
    onObjectSelect: (id: string | null, _x?: number, _y?: number, additive?: boolean) => pick(id, additive),
    onSelectArea: select,
    onConnectPoints: connect,
    interaction: action,
    pointerMode,
    viewAction,
  }
  const button = (title: string, Icon: typeof Shapes, onClick: () => void, pressed?: boolean, disabled?: boolean) =>
    <button className="vm-icon" type="button" title={title} aria-label={title} aria-pressed={pressed}
      disabled={disabled} onClick={onClick}><Icon /></button>

  return <div className="vm-geometry">
    <div className="vm-canvas-bar">
      <div className="vm-mode" aria-label="Chế độ hình học">
        <button disabled={busy} aria-pressed={mode === '2d'} onClick={() => setMode('2d')}>2D</button>
        <button disabled={busy} aria-pressed={mode === '3d'} onClick={() => setMode('3d')}>3D</button>
      </div>
      <div className="vm-bar-group">
        {button('Công cụ hình học', Shapes, () => togglePanels('tools'), toolsOpen)}
        {button('Đối tượng và thuộc tính', Layers, () => togglePanels('inspector'), inspectorOpen)}
      </div>
      <div className="vm-bar-group">
        {button('Hoàn tác', Undo2, () => mutate({tool:'undo'}), undefined, busy)}
        {button('Làm lại', Redo2, () => mutate({tool:'redo'}), undefined, busy)}
      </div>
      <div className="vm-bar-group vm-view-options">
        {button('Trục tọa độ', Axis3D, () => mode === '3d' ? setAxes3D(!axes3D) : plot ? setPlotAxes(!(plotAxes ?? true)) : setAxes2D(!axes2D),
          mode === '3d' ? axes3D : plot ? plotAxes ?? true : axes2D)}
        {button(mode === '3d' ? 'Mặt phẳng tham chiếu Oxy' : 'Lưới tọa độ', Grid2X2,
          () => mode === '3d' ? setGrid3D(!grid3D) : plot ? setPlotGrid(!(plotGrid ?? true)) : setGrid2D(!grid2D),
          mode === '3d' ? grid3D : plot ? plotGrid ?? true : grid2D)}
        {button('Khung vừa hình', Focus, () => view('fit'))}
        {button('Đặt lại góc nhìn', RotateCcw, () => view('reset'))}
      </div>
      <div className="vm-bar-group vm-bar-end">
        {button(full ? 'Thoát toàn màn hình' : 'Canvas toàn màn hình', full ? Minimize2 : Maximize2, onFull, full)}
        {button('Thu Canvas', PanelTopClose, onHideCanvas)}
      </div>
    </div>
    <div className="vm-canvas-work">
      <GeometryToolbar shown={toolsOpen} mode={pointerMode} onMode={setPointerMode} onInteraction={setAction} onClose={() => setToolsOpen(false)} />
      <section className="vm-scene" tabIndex={0} aria-label={`Canvas ${mode.toUpperCase()}`}>
        <div className="vm-scene-tag"><Box />{mode === '2d' ? 'Mặt phẳng' : 'Không gian'}</div>
        {mode === '2d'
          ? <Canvas2D {...scene} onFit={() => view('fit')} showAxes={plot ? plotAxes ?? true : axes2D} showGrid={plot ? plotGrid ?? true : grid2D}/>
          : <Canvas3D {...scene} onSwitchTo2D={() => setMode('2d')} showAxes={axes3D} showGrid={grid3D}/>}
        {error && <button className="vm-scene-error" type="button" role="alert" onClick={() => setError('')}>{error} ×</button>}
      </section>
      {inspectorOpen && <CanvasInspector run={mutate} onClose={() => setInspectorOpen(false)} onPick={pick} />}
    </div>
  </div>
}
