import {
  ArrowUpRight, Axis3D, Box, Circle, CircleDot, CircleEllipsis, Cone, Cylinder,
  Eye, FlipHorizontal2, FunctionSquare, GitCommitHorizontal, Goal, Grid2X2,
  Hexagon, Move, Orbit, Pentagon, Plus, Radius, RotateCcw, Ruler, ScanLine,
  Shapes, Spline, Square, RectangleHorizontal, Triangle, Waves, type LucideIcon,
} from 'lucide-react'

export const groups2D = ['Cơ bản', 'Chỉnh sửa', 'Điểm', 'Dựng hình', 'Đo lường', 'Đường', 'Đường tròn', 'Đa giác', 'Conic', 'Biến đổi', 'Hàm số & đồ thị']
export const groups3D = ['Cơ bản', 'Chỉnh sửa', 'Điểm', 'Đường & đa giác', 'Khối hình học', 'Mặt phẳng', 'Đường tròn', 'Giao', 'Đo lường', 'Biến đổi']

const categories: Array<[string, string, LucideIcon, string]> = [
  ['Điểm', 'Điểm', CircleDot, 'point|point_on_object|point_on_circle|midpoint|centroid'],
  ['Dựng hình', 'Giao', Goal, 'intersection|line_intersection|projection|intersect_.*|section'],
  ['Dựng hình', 'Đường & đa giác', Spline, 'parallel_line|perpendicular_line|perpendicular_bisector|angle_bisector|tangent'],
  ['Đường', 'Đường & đa giác', ScanLine, 'segment|segment_with_length|line|ray|vector'],
  ['Đa giác', 'Đường & đa giác', Pentagon, 'polygon|.*triangle|square|rectangle|.*trapez.*|.*parallelogram|.*rhombus|regular_polygon|.*net'],
  ['Đường tròn', 'Đường tròn', Circle, 'circle|circle_through_point|circumcircle|incircle|arc|semicircle|sector'],
  ['Conic', 'Conic', Spline, 'ellipse|hyperbola|parabola'],
  ['Mặt phẳng', 'Mặt phẳng', Axis3D, 'plane|plane_from_normal|parallel_plane|perpendicular_plane'],
  ['Khối hình học', 'Khối hình học', Box, 'pyramid|regular_pyramid|tetrahedron|prism|cuboid|cube|cone|cylinder|sphere'],
  ['Đo lường', 'Đo lường', Ruler, 'measure_.*|mark_.*'],
  ['Biến đổi', 'Biến đổi', RotateCcw, 'translate|reflect_.*|rotate|dilate|transform_object'],
  ['Hàm số & đồ thị', 'Hàm số & đồ thị', FunctionSquare, 'function_graph|graph_.*|integral_region'],
  ['Chỉnh sửa', 'Chỉnh sửa', Eye, 'highlight_object|set_visibility'],
]

const icons: Record<string, LucideIcon> = {
  point: CircleDot, point_on_object: GitCommitHorizontal, point_on_circle: Orbit,
  midpoint: GitCommitHorizontal, centroid: Triangle,
  segment: GitCommitHorizontal, segment_with_length: Ruler, ray: ArrowUpRight, vector: Move,
  circle: Radius, circle_through_point: CircleDot, circumcircle: Orbit, incircle: CircleEllipsis,
  arc: Waves, semicircle: CircleEllipsis, sector: Radius, ellipse: Orbit, hyperbola: Waves,
  parabola: Spline, polygon: Pentagon, triangle: Triangle, square: Square,
  rectangle: RectangleHorizontal, regular_polygon: Hexagon, pyramid: Triangle, regular_pyramid: Triangle,
  tetrahedron: Shapes, prism: Box, cuboid: Box, cube: Box, cone: Cone, cylinder: Cylinder, sphere: Orbit,
  plane: Grid2X2, plane_from_normal: Axis3D, translate: Move, rotate: RotateCcw, dilate: Plus,
  reflect_line: FlipHorizontal2, reflect_center: FlipHorizontal2, reflect_plane: FlipHorizontal2,
}

const paths: Record<string, string> = {
  point: 'M7 12h2m6 0h2m-5-5v2m0 6v2 M12 10a2 2 0 1 0 .01 0',
  midpoint: 'M4 17 20 7M12 9v6M10 13l4-2',
  intersection: 'M4 5 20 19M4 19 20 5M12 10a2 2 0 1 0 .01 0',
  line_intersection: 'M4 6 20 18M4 18 20 6M11 12h2',
  projection: 'M4 18h16M12 5v13m0-4h4v4',
  segment: 'M5 17 19 7M5 15a2 2 0 1 0 .01 0M19 5a2 2 0 1 0 .01 0',
  line: 'M3 19 21 5M3 14v5h5m8-14h5v5',
  parallel_line: 'M4 14 14 4M10 20 20 10',
  perpendicular_line: 'M4 18h16M12 4v14m0-5h5v5',
  perpendicular_bisector: 'M4 14h16M12 4v16m-4-8v4m8-4v4',
  angle_bisector: 'M4 19h16M4 19 15 4M4 19l15-8',
  tangent: 'M4 6h16M12 6a7 7 0 1 0 .01 0',
  pyramid: 'M12 3 3 16l9 5 9-5-9-13v18m-9-5 9-4 9 4',
  regular_pyramid: 'M12 3 2 15l6 5h8l6-5L12 3l-4 17m4-17 4 17',
  tetrahedron: 'M12 3 3 18l17 2-8-17 2 12-11 3m11-3 6 5',
  prism: 'M7 4 3 12l9 2-5-10h9l5 10-9 0m-9-2v6l9 2 9-2v-4m-9 0v6',
  sphere: 'M12 3a9 9 0 1 0 .01 0M3 12c0 4 18 4 18 0S3 8 3 12m9-9c-5 0-5 18 0 18',
  plane: 'M3 17 9 7h12l-6 10H3Zm5-5h10',
  parallel_plane: 'M3 13 8 5h13l-5 8H3Zm0 7 3-5m15-3-5 8H3',
  perpendicular_plane: 'M3 17 8 10h13l-5 7H3Zm7-4V4l6 2v7',
  section: 'M4 7l8-4 8 4v10l-8 4-8-4V7Zm0 4 8 5 8-5M12 7v9',
  measure_vector_angle: 'M4 19h16M4 19 16 5M9 19q0-4-2-5',
  point_on_object: 'M3 17 21 7M10 13a2 2 0 1 0 .01 0',
  point_on_circle: 'M12 4a8 8 0 1 0 .01 0M18 8a2 2 0 1 0 .01 0',
  centroid: 'M12 3 3 20h18L12 3Zm0 0v17M3 20l13-8m5 8L8 12',
  intersect_line_circle: 'M12 4a8 8 0 1 0 .01 0M2 14h20M5 12v4m14-4v4',
  intersect_circles: 'M8 5a7 7 0 1 0 .01 0M16 5a7 7 0 1 0 .01 0',
  segment_with_length: 'M4 7h16M4 4v6m16-6v6M7 13h10m-8-1v4m6-4v4',
  vector: 'M4 19 19 5m-7 0h7v7M4 14a2 2 0 1 0 .01 0',
  right_triangle: 'M5 5v14h15L5 5Zm0 9h5v5',
  isosceles_triangle: 'M12 4 4 20h16L12 4ZM6 11l4 2m4 0 4-2',
  equilateral_triangle: 'M12 4 3 20h18L12 4ZM6 11l4 2m4 0 4-2m-6 6v5',
  parallelogram: 'M7 6h14l-4 12H3L7 6Zm3-2v4m4 8v4',
  rhombus: 'M12 4 21 12 12 20 3 12 12 4Zm0 1v14',
  trapezoid: 'M8 6h8l5 12H3L8 6Zm1 6h6',
  circumcircle: 'M12 2a10 10 0 1 0 .01 0M12 2l-8 16h16L12 2Z',
  incircle: 'M12 3 2 21h20L12 3Zm0 8a5 5 0 1 0 .01 0',
  arc: 'M4 18a9 9 0 0 1 16 0M4 16v4m16-4v4',
  semicircle: 'M3 16a9 9 0 0 1 18 0H3Z',
  sector: 'M12 12V3a9 9 0 0 1 9 9h-9Z',
  ellipse: 'M12 5c5 0 9 3 9 7s-4 7-9 7-9-3-9-7 4-7 9-7ZM8 12h1m6 0h1',
  hyperbola: 'M3 4q11 8 0 16M21 4q-11 8 0 16M9 12h6',
  parabola: 'M4 5c3 19 13 19 16 0M12 11v1M4 21h16',
  plane_from_normal: 'M3 18 8 10h13l-5 8H3Zm9-4V4m-3 3 3-3 3 3',
  intersect_line_plane: 'M3 17 8 9h13l-5 8H3Zm9-13v16m-2-7h4',
  intersect_planes: 'M3 17 8 9h13l-5 8H3Zm5-12 6 1 4 14-6-1-4-14ZM7 13h11',
  cuboid: 'M3 9 9 5h12v10l-6 4H3V9Zm0 0h12l6-4m-6 4v10',
  cube_net: 'M9 3h6v18H9V3Zm0 6H3v6h18V9h-6M9 9h6m-6 6h6',
  cuboid_net: 'M8 4h8v16H8V4Zm0 5H2v6h20V9h-6M8 9h8m-8 6h8',
  measure_length: 'm4 15 11-11 5 5L9 20l-5-5Zm4-4 2 2m1-5 2 2m1-5 2 2',
  measure_distance: 'M4 4v16m16-16v16M5 12h14m-10-3-3 3 3 3m6-6 3 3-3 3',
  measure_point_distance: 'M4 19h16M12 6v13m-2-6 2 2 2-2M11 4h2',
  measure_object_distance: 'M4 5h16M4 19h16M12 6v12m-3-9 3-3 3 3m-6 6 3 3 3-3',
  measure_line_angle: 'M3 19 21 5M3 8l18 10m-7-8q3 3 0 6',
  measure_line_plane_angle: 'M3 19 8 14h13l-5 5H3Zm8-4 6-10m-1 10-3-3',
  measure_plane_angle: 'M3 18h17l-4-5H7l-4 5Zm7-1V5l7 4v5m-4-1-2 4',
  measure_perimeter: 'M12 3 21 10 18 20H6L3 10l9-7ZM9 5l2 1m7 2-1 2M5 13l2-1m9 8v-2',
  measure_area: 'M5 5h14v14H5V5Zm1 8 7-7m-6 12 11-11m-6 12 7-7',
  measure_volume: 'M4 8 12 4l8 4v9l-8 4-8-4V8Zm0 0 8 4 8-4m-8 4v9',
  reflect_line: 'M12 3v18M4 9l4 3-4 3V9Zm16 0-4 3 4 3V9Z',
  reflect_center: 'M4 4 20 20M10 12h4m-2-2v4M5 6h2m10 12h2',
  reflect_plane: 'M4 16 8 8h12l-4 8H4Zm9-12v16m-2-14 2-2 2 2m-4 12 2 2 2-2',
  dilate: 'M5 19 10 10l5 9H5Zm-2 3L12 4l9 18H3Z',
  transform_object: 'M4 4h6v6H4V4Zm10 10h6v6h-6v-6Zm-5 3 7-9m-5 0h5v5',
  graph_tangent: 'M3 19q7 0 10-9t8-6M4 17 21 4',
  graph_asymptotes: 'M3 15h18M12 3v18M4 18q5 0 5 3m6-18q0 8 6 9',
  graph_intersection: 'M3 16q6 0 9-4t9-4M3 8q6 0 9 4t9 4M12 11a1 1 0 1 0 .01 0',
  integral_region: 'M4 18h16M4 15q7-10 16-2m-12-2v7m4-9v9m4-8v8',
  highlight_object: 'M8 7l7-4 5 7-7 5-5-8Zm-1 2-4 6 6 5 4-4m-9 5h16',
  mark_angle: 'M3 19h17M3 19 15 5M10 19q0-4-3-6',
  mark_right_angle: 'M4 5v15h15M4 14h6v6',
  mark_equal_segments: 'M3 9h18M3 16h18m-9-10v6m0 1v6',
}

export function toolGroup(name: string, dimension: '2d' | '3d') {
  const key = name.replace(/^create_/, '')
  const match = categories.find(([, , , pattern]) => new RegExp('^(?:' + pattern + ')$').test(key))
  return match?.[dimension === '2d' ? 0 : 1] ?? 'Dựng hình'
}

export function ToolIcon({ name }: { name: string }) {
  const key = name.replace(/^create_/, '')
  if (paths[key]) return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d={paths[key]} /></svg>
  const Icon = icons[key] ?? categories.find(([, , , pattern]) => new RegExp('^(?:' + pattern + ')$').test(key))?.[2] ?? Shapes
  return <Icon aria-hidden="true" strokeWidth={1.65} />
}
