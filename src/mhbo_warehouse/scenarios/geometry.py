"""Conservative disc/capsule coverage for straight-line synthetic maps.

Uses Decimal predicates. The circumscribed robot disc covers every orientation;
its Minkowski sum with a line covers the swept body. Obstacles are not inferred.
"""
from decimal import Decimal
from itertools import combinations
from mhbo_warehouse.errors import ModelError


def point_distance2(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    q = dx*dx + dy*dy
    if not q:
        return (p[0]-a[0])**2 + (p[1]-a[1])**2
    t = max(Decimal(0), min(Decimal(1), ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/q))
    return (p[0]-a[0]-t*dx)**2 + (p[1]-a[1]-t*dy)**2


def segment_distance2(a, b, c, d):
    def cross(p, q, r):
        return (q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
    if cross(a,b,c)*cross(a,b,d) < 0 and cross(c,d,a)*cross(c,d,b) < 0:
        return Decimal(0)
    return min(point_distance2(a,c,d), point_distance2(b,c,d),
               point_distance2(c,a,b), point_distance2(d,a,b))


def overlapping_objects(snapshot):
    """Yield all intersecting conservative envelopes; deterministic ordering."""
    s = snapshot
    points = {v.id: (v.x,v.y) for v in s.graph.vertices}
    spec = s.specifications[0]
    radius = (spec.length**2+spec.width**2).sqrt()/2 + s.resource_map.clearance
    threshold = (2*radius)**2
    objects = [('v:'+v.id, points[v.id], points[v.id]) for v in s.graph.vertices]
    objects += [('e:'+e.id, points[e.source], points[e.target]) for e in s.graph.edges]
    for (ka,a,b),(kb,c,d) in combinations(objects,2):
        if segment_distance2(a,b,c,d) <= threshold:
            yield ka,kb


def resource_coverage(snapshot, key):
    if key.startswith('v:'):
        return set(snapshot.resource_map.for_vertex(key[2:]))
    e = snapshot.graph.edge(key[2:])
    return set(snapshot.resource_map.for_edge(e.id)) | set(snapshot.resource_map.for_vertex(e.source)) | set(snapshot.resource_map.for_vertex(e.target))


def validate_geometry(snapshot, budget):
    """Additional generator gate; does not change the core VALIDATE contract."""
    s = snapshot
    specs = s.specifications
    radius = max((r.length*r.length+r.width*r.width).sqrt()/2 for r in specs)+s.resource_map.clearance
    if any(v.free_radius < radius for v in s.graph.vertices):
        raise ModelError('GENERATOR_GEOMETRY: insufficient turning disc')
    if any(e.width < 2*radius for e in s.graph.edges):
        raise ModelError('GENERATOR_GEOMETRY: corridor smaller than conservative swept disc')
    exclusive = {r.id for r in s.resource_map.resources if r.capacity == 1}
    for a,b in overlapping_objects(s):
        budget.consume()
        if not (resource_coverage(s,a) & resource_coverage(s,b) & exclusive):
            raise ModelError(f'GENERATOR_GEOMETRY: uncovered swept envelopes {a}, {b}')
    positions = [r.vertex for r in s.robots]
    if len(set(positions)) != len(positions):
        raise ModelError('GENERATOR_GEOMETRY: overlapping initial vertices')
    points = {v.id:(v.x,v.y) for v in s.graph.vertices}
    for a,b in combinations(positions,2):
        budget.consume()
        if point_distance2(points[a],points[b],points[b]) <= (2*radius)**2:
            raise ModelError('GENERATOR_GEOMETRY: overlapping initial robot footprints')
    for z in s.resource_map.zones:
        # This generator uses one-edge zones with an immediately reachable buffer.
        for eid in z.edges:
            budget.consume()
            e=s.graph.edge(eid)
            if e.target not in z.exit_buffers or e.source not in z.upstream_holding:
                raise ModelError('GENERATOR_GEOMETRY: zone missing immediate upstream/buffer')
