"""Length Dijkstra, then one exclusion per edge of its initial simple path."""

from heapq import heappush, heappop
from decimal import Decimal


def shortest_path(graph, source, target, allowed_edges, budget, excluded=None):
    budget.charge("route_searches")
    adjacency = {v.id: [] for v in graph.vertices}
    for e in graph.edges:
        budget.consume()
        if e.id in allowed_edges and e.id != excluded:
            adjacency[e.source].append(e)
    for edges in adjacency.values():
        edges.sort(key=lambda e: (e.target, e.id))
    heap = [(Decimal(0), (source,), (), source)]
    best = {}
    while heap:
        budget.charge("route_expansions")
        distance, vertices, edges, node = heappop(heap)
        key = (distance, vertices, edges)
        if node in best and best[node] <= key:
            continue
        best[node] = key
        if node == target:
            return edges
        for e in adjacency[node]:
            budget.consume()
            if e.target not in vertices:
                heappush(
                    heap,
                    (
                        distance + e.length,
                        vertices + (e.target,),
                        edges + (e.id,),
                        e.target,
                    ),
                )
    return None


def path_alternatives(graph, source, target, allowed_edges, budget):
    first = shortest_path(graph, source, target, allowed_edges, budget)
    if first is None:
        return ()
    paths = {first}
    for edge_id in first:
        other = shortest_path(graph, source, target, allowed_edges, budget, edge_id)
        if other is not None:
            paths.add(other)
    return tuple(sorted(paths))
