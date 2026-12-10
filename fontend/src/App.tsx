import { useEffect, useRef, useState } from 'react'
import { Box, MessageSquare, Sigma } from 'lucide-react'
import ChatPanel from '@/components/chat/ChatPanel'
import CanvasPanel from '@/components/canvas/CanvasPanel'
import { useAppStore } from '@/store/useAppStore'
import './geometryWorkspace.css'

export default function App() {
  const [showCanvas, setShowCanvas] = useState(true)
  const [showChat, setShowChat] = useState(true)
  const [full, setFull] = useState(false)
  const [mobileTab, setMobileTab] = useState<'canvas' | 'chat'>('canvas')
  const [chatWidth, setChatWidth] = useState(334)
  const root = useRef<HTMLDivElement>(null)
  const nativeFullscreen = useRef(false)
  const exitFull = () => {
    setFull(false)
    if (document.fullscreenElement === root.current) void document.exitFullscreen().catch(() => {})
  }
  const toggleFull = () => {
    if (full) { exitFull(); return }
    setFull(true)
    void root.current?.requestFullscreen?.().catch(() => {})
  }
  useEffect(() => {
    const syncFullscreen = () => {
      if (document.fullscreenElement === root.current) nativeFullscreen.current = true
      else if (nativeFullscreen.current) {
        nativeFullscreen.current = false
        setFull(false)
      }
    }
    document.addEventListener('fullscreenchange',syncFullscreen)
    return () => document.removeEventListener('fullscreenchange',syncFullscreen)
  }, [])
  const highlight = useAppStore(state => state.highlightIds)
  useEffect(() => {
    if (highlight.length) {
      setShowCanvas(true)
      setMobileTab('canvas')
    }
  }, [highlight])

  return <div className="vm-app" ref={root} data-tab={mobileTab} data-full={full}>
    <header className="vm-header">
      <a className="vm-brand" href="#" onClick={event => { event.preventDefault(); setShowCanvas(true); setMobileTab('canvas') }}>
        <span><Sigma /></span>VisualMath
      </a>
      <nav aria-label="Không gian làm việc">
        <button className="vm-header-button" aria-pressed={showCanvas} onClick={() => {
          setShowCanvas(true); setMobileTab('canvas'); exitFull()
        }}><Box /> <span>Hình học</span></button>
        <button className="vm-header-button" aria-pressed={showChat && !full} onClick={() => {
          if (window.matchMedia('(max-width: 900px)').matches) {
            setShowChat(true); setMobileTab(mobileTab === 'chat' ? 'canvas' : 'chat')
          } else {
            setShowChat(!showChat || full || !showCanvas)
            exitFull()
          }
        }}><MessageSquare /> <span>Chat AI</span></button>
      </nav>
    </header>
    <div className="vm-workspace">
      <main className="vm-main" hidden={!showCanvas}>
        <CanvasPanel full={full} onFull={toggleFull} onHideCanvas={() => {
          exitFull(); setShowCanvas(false); setShowChat(true); setMobileTab('chat')
        }} />
      </main>
      <div className="vm-chat-divider" hidden={!showChat || !showCanvas || full}
        role="separator" tabIndex={0} aria-orientation="vertical" aria-label="Thay đổi chiều rộng Chat AI"
        onKeyDown={event => {
          if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
            event.preventDefault()
            setChatWidth(width => Math.max(282, Math.min(520, width + (event.key === 'ArrowLeft' ? 20 : -20))))
          }
        }}
        onPointerDown={event => event.currentTarget.setPointerCapture(event.pointerId)}
        onPointerMove={event => {
          if (event.currentTarget.hasPointerCapture(event.pointerId)) setChatWidth(Math.max(282, Math.min(520, window.innerWidth - event.clientX)))
        }}
      />
      <aside className="vm-chat" aria-label="Chat AI" hidden={!showChat || full}
        style={{width:showCanvas ? chatWidth : '100%', flexGrow:showCanvas ? 0 : 1}}>
        <ChatPanel />
      </aside>
    </div>
  </div>
}
