import type { CanvasObjectWithMeta } from '@/types'

export const objectName = ({ object }: CanvasObjectWithMeta) => object.label || ({
  point: 'Điểm', line: 'Đường', polygon: 'Đa giác', circle: 'Đường tròn', space_circle: 'Đường tròn',
  angle: 'Góc', equal_segments: 'Đoạn bằng nhau', plane: 'Mặt phẳng', pyramid: 'Hình chóp',
  cube: 'Lập phương', prism: 'Lăng trụ', cylinder: 'Hình trụ', cone: 'Hình nón', sphere: 'Mặt cầu',
  function: 'Đồ thị', area_between: 'Miền tích phân', paths: 'Đường dựng', histogram: 'Biểu đồ',
  ellipse: 'Elip', hyperbola: 'Hyperbol',
})[object.kind]

export function relatedObjects(canvas: CanvasObjectWithMeta[], selected: string[]) {
  const ids = new Set(selected)
  const groups = new Set(canvas.filter(item => ids.has(item.id)).flatMap(item => item.object.group_ids ?? []))
  for (const item of canvas) {
    if (item.object.group_ids?.some(id => groups.has(id))) ids.add(item.id)
  }
  const byId = new Map(canvas.map(item => [item.id, item]))
  for (const id of ids) {
    const object = byId.get(id)?.object
    const dependencies = [...(object?.dependencies ?? []), ...Object.values(object?.point_ids ?? {})]
    for (const dependency of dependencies) if (byId.has(dependency)) ids.add(dependency)
  }
  return canvas.filter(item => ids.has(item.id))
}

type CanvasObjectWithPresentation = CanvasObjectWithMeta['object'] & {
  style?: unknown
  color?: string
  line_style?: string
  highlighted?: boolean
}

export function geometryFingerprint({object}: CanvasObjectWithMeta) {
  const {display_style, hidden, style, color, line_style, highlighted, ...geometry} =
    object as CanvasObjectWithPresentation
  return JSON.stringify(geometry, (_, value) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([left],[right]) => left.localeCompare(right))) : value)
}

export function mentionedObjects(text: string, items: CanvasObjectWithMeta[]) {
  const names = new Map<string, CanvasObjectWithMeta[]>()
  for (const item of items) {
    const label = item.object.label
    if (label) names.set(label, [...(names.get(label) ?? []), item])
  }
  return Array.from(names).flatMap(([name, matches]) => {
    const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    return matches.length === 1 && new RegExp(`(?:^|[^\\p{L}\\p{N}_])${escaped}(?=$|[^\\p{L}\\p{N}_])`, 'u').test(text) ? matches : []
  })
}
