"""ID-based graph shared by construction refresh and cascading deletion."""
from collections import defaultdict, deque

from .geometry_registry import dependency_closure
from .geometry_tool_math import GeometryCommandError


class GeometryDependencyGraph:
    def __init__(self, state):
        registry = state["geometry_registry"]
        self.nodes = set(registry["points"]) | set(state["canvas_objects"])
        self.forward = defaultdict(set)
        self.reverse = defaultdict(set)
        for target, spec in registry["constructions"].items():
            refs = list(spec.get("depends_on", []))
            plane = spec.get("params", {}).get("plane")
            if isinstance(plane, str):
                refs.append(plane)
            self._bind(target, refs)
        for object_id, obj in state["canvas_objects"].items():
            self._bind(object_id, obj.get("dependencies", []))
            for point_id in obj.get("generated_point_ids", []):
                self._bind(point_id, [object_id])

    def _bind(self, target, sources):
        self.forward[target].update(sources)
        for source in sources:
            self.reverse[source].add(target)

    def dirty_order(self, roots):
        dirty = dependency_closure(self.reverse, roots)
        # Ancestors participate in validation, even if they have cached coordinates.
        relevant = dependency_closure(self.forward, dirty)
        for node in relevant:
            if node not in self.nodes:
                raise GeometryCommandError("invalid_dependency", f"Thiếu đối tượng phụ thuộc {node}.")
        counts = {node: len(self.forward.get(node, ())) for node in relevant}
        ready = deque(sorted(node for node, count in counts.items() if count == 0))
        order = []
        while ready:
            node = ready.popleft()
            order.append(node)
            for target in sorted(self.reverse.get(node, ())):
                if target in counts:
                    counts[target] -= 1
                    if counts[target] == 0:
                        ready.append(target)
        if len(order) != len(relevant):
            raise GeometryCommandError("invalid_dependency", "Phát hiện vòng lặp trong phép dựng hình.")
        return [node for node in order if node in dirty]
