// =============================================
// STYLE
// Backend trả về color (hex) và line_style cho mọi object.
// Cả hai đều tùy chọn: thiếu thì frontend dùng màu mặc định.
// =============================================
export type LineStyle = 'solid' | 'dashed' | 'dotted'

export interface ObjectStyle {
  color?: string
  line_style?: LineStyle
}

// Style mở rộng cho hình phẳng: màu viền, nét vẽ và màu tô bên trong.
export interface PolygonStyle extends ObjectStyle {
  fill?: string
  fill_color?: string
  stroke_width?: number
}


// =============================================
// CANVAS OBJECT TYPES
// =============================================
export interface PointObject extends ObjectStyle {
  id: string
  kind: 'point'
  dimension: '2d' | '3d' | '4d'
  label: string
  position: number[]
}

export interface LineObject extends ObjectStyle {
  id: string
  kind: 'line'
  dimension: '2d'
  extent?: 'segment' | 'infinite' | 'ray'
  arrow?: boolean

  points: [
    [number, number],
    [number, number]
  ]

  label: string
}
export interface Line3DObject extends ObjectStyle {
  id: string
  kind: 'line'
  dimension: '3d'
  extent?: 'segment' | 'infinite' | 'ray'
  arrow?: boolean
  points: [[number, number, number], [number, number, number]]
  label?: string
}

export interface CircleObject extends ObjectStyle {
  id: string
  kind: 'circle'
  dimension: '2d'
  label?: string
  center: [number, number]
  radius: number
}
export interface EllipseObject extends ObjectStyle {
  id: string
  kind: 'ellipse'
  dimension: '2d'
  label?: string
  center: [number, number]
  a: number
  b: number
  rotation?: number
}
export interface HyperbolaObject extends ObjectStyle {
  id: string
  kind: 'hyperbola'
  dimension: '2d'
  label?: string
  center: [number, number]
  a: number
  b: number
  orientation?: 'horizontal' | 'vertical'
}
export interface SphereObject extends ObjectStyle {
  id: string
  kind: 'sphere'
  dimension: '3d'
  label?: string
  center: [number, number, number]
  radius: number
}
export interface ConeObject extends ObjectStyle {
  id: string
  kind: 'cone'
  dimension: '3d'
  label?: string
  coordinates: { apex: [number, number, number]; center: [number, number, number] }
  radius: number
  height: number
}
export interface CylinderObject extends ObjectStyle {
  id: string
  kind: 'cylinder'
  dimension: '3d'
  label: string
  base_center: [number, number, number]
  top_center: [number, number, number]
  radius: number
  height: number
}
export interface PlaneObject extends ObjectStyle {
  id: string
  kind: 'plane'
  dimension: '2d' | '3d'
  label?: string
  coordinates?: { origin?: number[]; normal?: number[] }
  origin?: number[]
  normal?: number[]
}
export interface FunctionObject extends ObjectStyle {
  id: string
  kind: 'function'
  label: string
  dimension: '2d'
  points?: [number, number][]
  segments?: [number, number][][]
  guides?: Array<{ x: number } | { slope: number; intercept: number; role?: 'tangent' }>
  markers?: Array<{ position: [number, number]; label: string; open?: boolean }>
}

export interface AreaBetweenObject extends ObjectStyle {
  id: string
  kind: 'area_between'
  dimension: '2d'
  label: string
  bands: [number, number, number][][]
}

export interface HistogramObject extends ObjectStyle {
  id: string
  kind: 'histogram'
  dimension: '2d'
  label: string
  y_label: string
  bars: Array<{ lower: number; upper: number; frequency: number; height: number }>
}

// Đa giác 2D do backend draw_polygon_2d trả về.
// Dùng chung cho tam giác, hình vuông, chữ nhật, thoi, thang...
export interface PolygonObject {
  id: string
  kind: 'polygon'
  label: string
  dimension: '2d'
  vertices: string[]
  coordinates: Record<string, [number, number]>
  edges?: Array<{
    start: string
    end: string
  }>
  role?: string
  style?: PolygonStyle
  constraints?: unknown[]
}

export interface Polygon3DObject extends ObjectStyle {
  id: string
  kind: 'polygon'
  label: string
  dimension: '3d'
  vertices: Record<string, [number, number, number]>
  vertex_order: string[]
  edges?: Array<{ start: string; end: string }>
  fill_color?: string
  fill_only?: boolean
  role?: string
  constraints?: unknown[]
}

export interface AngleObject extends ObjectStyle {
  id: string
  kind: 'angle'
  label: string
  dimension: '2d' | '3d'
  points: [string, string, string]
  coordinates: Record<string, [number, number] | [number, number, number]>
  angle_degrees: number
  right_angle: boolean
  marker_size: number
}

export interface EqualSegmentsObject extends ObjectStyle {
  id: string
  kind: 'equal_segments'
  label: string
  dimension: '2d' | '3d'
  segments: Array<{ start: string; end: string }>
  coordinates: Record<string, [number, number] | [number, number, number]>
  mark_count: number
}

export interface PyramidObject extends ObjectStyle {
  id: string
  kind: 'pyramid'
  label: string
  dimension: '3d'
  vertices: Record<string, [number, number, number]>

  // Thứ tự các đỉnh quanh mặt đáy và tên đỉnh chóp.
  base_order?: string[]
  apex_name?: string

  // Topology do backend trả về; frontend dùng để render cạnh/mặt.
  edges?: Array<{
    from: string
    to: string
    type: 'base' | 'lateral'
  }>
  faces?: string[][]
}

export interface PrismObject extends ObjectStyle {
  id: string
  kind: 'prism'
  label: string
  dimension: '3d'

  vertices: Record<string, [number, number, number]>

  base_order: string[]
  top_order: string[]
}

export interface CubeObject extends ObjectStyle {
  id: string
  kind: 'cube'
  label: string
  dimension: '3d'
  vertices: { A: [number, number, number] 
    B: [number, number, number] 
    C: [number, number, number] 
    D: [number, number, number] 
    "A'": [number, number, number] 
    "B'": [number, number, number] 
    "C'": [number, number, number] 
    "D'": [number, number, number] }
}


// =============================================
// CANVAS OBJECT
// =============================================

export interface MeasurementLabel {
  kind: 'length' | 'angle' | 'point' | 'radius' | 'diameter' | 'height'
  points: string[]
  text: string
}

export type CanvasObject = {
  display_style?: { color?: string; stroke_width?: number; opacity?: number; label_visible?: boolean }
  dependencies?: string[]
  measurement_labels?: MeasurementLabel[]
  point_ids?: Record<string, string>
  group_ids?: string[]
  hidden?: boolean
  geometry_command?: { tool: string; auxiliary?: boolean; points?: string[]; objects?: string[]; show_extension?: boolean }
} & (
  | FunctionObject
  | AreaBetweenObject
  | HistogramObject
  | CircleObject
  | EllipseObject
  | HyperbolaObject
  | SphereObject
  | ConeObject
  | CylinderObject
  | PlaneObject
  | PolygonObject
  | Polygon3DObject
  | AngleObject
  | EqualSegmentsObject
  | CubeObject
  | PyramidObject
  | PrismObject
  | LineObject
  | Line3DObject
  | PointObject
  | (ObjectStyle & { id: string; kind: 'paths' | 'space_circle'; dimension: '2d' | '3d'; label?: string; paths: number[][][] }))

export type GeometryCommand = { tool: string; dimension?: '2d' | '3d'; [field: string]: unknown }

export interface GeometryField {
  type?: 'null' | 'array' | 'number' | 'integer' | 'string' | 'boolean'
  default?: string | number | boolean
  enum?: Array<string | number>
  anyOf?: GeometryField[]
}

export interface GeometryTool {
  name: string
  label: string
  dimensions: Array<'2d' | '3d'>
  point_range: [number, number]
  required_object_types: string[][]
  point_roles: string[]
  object_roles: string[]
  preconditions: string
  input_schema: { properties: Record<string, GeometryField>; required: string[] }
}

export type PointMode = 'free' | 'fixed' | 'constrained' | 'derived' | 'on_object'

export interface CanvasRevision {
  canvas_revision: number
  point_modes: Record<string, PointMode>
}

export interface GeometryResult extends CanvasRevision {
  canvas: CanvasDelta
  results: Array<{ object_id?: string; value?: number; unit?: string }>
}



// =============================================
// CANVAS DELTA
// =============================================

export interface CanvasDelta {
  add: CanvasObject[]
  update: CanvasObject[]
  remove: string[]
}


// =============================================
// CHAT MESSAGE
// =============================================

export type MessageRole = 'user' | 'assistant'
export type ResponseMode = 'auto' | 'concise' | 'standard' | 'detailed'

export interface ChatAttachments {
  image?: File
  audio?: Blob
}

export interface LLMModel {
  stage: 'image' | 'audio' | 'classify' | 'plan' | 'check' | 'repair' | 'math' | 'explain' | 'answer_review'
  provider: string
  model: string
}

export interface LLMProgress extends LLMModel {
  attempt: number
  limit: number
}

export interface AnswerValidation {
  status: 'not_required' | 'verified' | 'reviewed' | 'partial' | 'failed' | 'unavailable'
  attempts: number
  passed: number
  total: number
  ratio: number | null
  checks: {
    claim: string
    label?: string
    type?: string
    proposed_claim?: string
    status: 'verified' | 'unchecked' | 'failed'
    reason: string
  }[]
  review?: {
    criterion: 'final_formula' | 'expansion' | 'substitution' | 'units' | 'figure_consistency'
    status: 'passed' | 'failed' | 'not_applicable' | 'unchecked'
    reason: string
  }[]
}

export interface Message {
  id: string
  role: MessageRole
  content: string
  timestamp: number

  knowledge?: string[]
  isLoading?: boolean
  llm_progress?: LLMProgress
  llm_models?: LLMModel[]
  answer_validation?: AnswerValidation
  verified_geometry?: string[]
  canvasContext?: {
    revision: number
    references: Array<{id: string; label: string}>
    fingerprints: Record<string, string>
    steps: Array<{id: string; label: string}>
  }
  attachments?: ChatAttachments
}


// =============================================
// API REQUEST & RESPONSE
// =============================================

export interface ChatRequest {
  conversation_id: string
  message: string
  response_mode?: ResponseMode
  selected_object_ids?: string[]
}

export interface ChatResponse extends Partial<CanvasRevision> {
  conversation_id: string
  message: Message
  canvas: CanvasDelta
  selected_object_ids?: string[]
}


// =============================================
// CONVERSATION
// =============================================

export interface Conversation {
  id: string
  title: string
  messages: Message[]
  canvas_objects: CanvasObject[]
  created_at: string
  updated_at: string
}


// =============================================
// CANVAS OBJECT + UI METADATA
// =============================================

export interface CanvasObjectWithMeta {
  id: string
  visible: boolean
  object: CanvasObject
}

// Interface mới để quản lý đối tượng đang được chọn
export interface CanvasObjectSelection {
  id: string | null
  x: number | null // Tọa độ X để hiển thị context menu / nút remove
  y: number | null // Tọa độ Y
}


// =============================================
// APP STATE - ZUSTAND
// =============================================

export interface AppState {
  conversationId: string | null
  messages: Message[]
  canvasObjects: CanvasObjectWithMeta[]
  canvasRevision: number
  pointModes: Record<string, PointMode>
  isLoading: boolean
  sidebarOpen: boolean
  canvasMode: '2d' | '3d'
  
  // Trạng thái chọn đối tượng
  selectedObject: CanvasObjectSelection
  setSelectedObject: (selection: CanvasObjectSelection) => void
  selectionIds: string[]
  selectCanvasObjects: (ids: string[], additive?: boolean) => void
  attachedObjectIds: string[] | null
  setAttachedObjectIds: (ids: string[]) => void
  highlightIds: string[]
  highlightCanvasObjects: (ids: string[]) => void

  sendMessage: (text: string, attachments?: ChatAttachments, responseMode?: ResponseMode) => Promise<void>
  connectCanvasPoints: (startPoint: string, endPoint: string) => Promise<void>
  runGeometryCommand: (command: GeometryCommand, expectedRevision?: number) => Promise<GeometryResult>
  applyCanvasDelta: (delta: CanvasDelta) => void
  addCanvasObjects: (objects: CanvasObject[]) => void
  updateCanvasObjects: (objects: CanvasObject[]) => void
  removeCanvasObjects: (ids: string[]) => void
  toggleObject: (id: string) => void

  // Gửi request xóa lên Backend
  removeObject: (id: string) => Promise<void>
  
  clearCanvas: () => Promise<void>
  deleteConversation: () => Promise<void>
  updatePoint: (id: string, x: number, y: number) => Promise<void>
  toggleSidebar: () => void
  setCanvasMode: (mode: '2d' | '3d') => void
}
