"""Connected warehouse families with independent fleet and mission-concentration axes.

No optimizer-dependent choices. Same geometry for all contention targets at fixed
family/count/seed. Long-distance missions use the shared core; local missions
remain in private receiving spurs. Every AMR has a real, distinct final bay.
"""
from decimal import Decimal as D
import random
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.io.schemas import decode
from .geometry import overlapping_objects, resource_coverage

FAMILIES = ('bottleneck', 'grid', 'bypass', 'multi_zone')
GENERATOR_VERSION = 'scaled-2'
DESIGNS = ('legacy', 'controlled_v1')


def generate_scenario(family: str, robot_count: int, contention_target: str, seed: int, design: str = 'legacy') -> dict:
    if design not in DESIGNS:
        raise ValueError('Unknown scenario design')
    if family not in FAMILIES:
        raise ValueError('Unknown topology family')
    if type(robot_count) is not int or not 2 <= robot_count <= 24:
        raise ValueError('robot_count must be an integer in [2,24]; tested readiness is documented separately')
    if contention_target not in ('low','medium','high') or type(seed) is not int or seed < 0:
        raise ValueError('Invalid contention target or seed')
    rng=random.Random(seed)
    n=robot_count
    # Seed affects physical bay spacing and assignment of AMRs to intake bays.
    spacing=rng.choice((2,3))
    center=rng.randrange(n)
    gate_rows=sorted({center, (center+1)%n})
    vertices={}; edges={}; zones=[]
    def node(name,x,y):
        vertices[name]=dict(id=name,x=str(x),y=str(y),free_radius='0.4',allowed_orientations=[])
        return name
    def edge(a,b,both=False):
        av,bv=vertices[a],vertices[b]
        length=((D(av['x'])-D(bv['x']))**2+(D(av['y'])-D(bv['y']))**2).sqrt()
        eid=f'{a}>{b}'
        edges[eid]=dict(id=eid,source=a,target=b,length=str(length),width='1',speed_limit='1')
        if both:
            edge(b,a)
        return eid
    columns=(0,4,8,12) if family=='multi_zone' else ((0,4,8) if family=='grid' else (0,4))
    for col,x in enumerate(columns):
        for row in range(n):
            node(f'C{col}_{row:02}',x,row*spacing)
        for row in range(n-1):
            edge(f'C{col}_{row:02}',f'C{col}_{row+1:02}',True)
    def gate(eid):
        e=edges[eid]; zid=f'Z{len(zones):02}'
        zones.append(dict(id=zid,edges=[eid],interior_vertices=[],upstream_holding=[e['source']],exit_buffers=[e['target']],resource_id='zone:'+zid))
    if family in ('bottleneck','bypass'):
        gate(edge(f'C0_{center:02}',f'C1_{center:02}'))
        if family=='bypass':
            # Physical, longer detour around the end of the rack block.
            # New profile: preserve a strictly longer physical bypass, but avoid
            # the legacy O(N)-depth detour. For all source/destination rows,
            # extra distance is at least 4 m (by triangle inequality).
            detour_y=-(center*spacing+2) if design=='controlled_v1' else -(n*spacing+2)
            node('detour_L',0,detour_y); node('detour_R',4,detour_y)
            edge('C0_00','detour_L'); edge('detour_L','detour_R'); edge('detour_R','C1_00')
    else:
        for col in range(len(columns)-1):
            for row in range(n):
                # For controlled_v1, only these two rows connect columns.
                # Alternative routes remain through distinct gates, but there are
                # no unlabelled cross-column shortcuts outside the critical zones.
                if design=='legacy' or row in gate_rows:
                    eid=edge(f'C{col}_{row:02}',f'C{col+1}_{row:02}')
                    if row in gate_rows:
                        gate(eid)
    last=len(columns)-1; right=columns[-1]
    for row in range(n):
        y=row*spacing
        for prefix,x in [('S',-2),('LD',-4),('LP',-6),('D',right+2),('P',right+4)]:
            node(f'{prefix}{row:02}',x,y)
        edge(f'S{row:02}',f'C0_{row:02}')
        edge(f'S{row:02}',f'LD{row:02}'); edge(f'LD{row:02}',f'LP{row:02}')
        edge(f'C{last}_{row:02}',f'D{row:02}'); edge(f'D{row:02}',f'P{row:02}')
    # Independent target: fraction of missions required to enter the shared core.
    remote_count={'low':max(1,n//4),'medium':max(1,n//2),'high':n}[contention_target]
    shuffled=list(range(n)); rng.shuffle(shuffled)
    remote=set(shuffled[:remote_count])
    destinations=list(range(n)); rng.shuffle(destinations)
    robots=[];tasks=[];assignments=[]
    for index,row in enumerate(shuffled):
        rid=f'R{index:02}'; qid=f'T{index:02}'; dest=destinations[index]
        far=row in remote
        delivery=f'D{dest:02}' if far else f'LD{row:02}'
        parking=f'P{dest:02}' if far else f'LP{row:02}'
        robots.append(dict(id=rid,specification_id='AMR',parking=parking,vertex=f'S{row:02}',orientation='0' if far else '3.141592653589793',phase='awaiting_pickup',task_id=qid,load='0',plan_version=0))
        tasks.append(dict(id=qid,pickup=f'S{row:02}',delivery=delivery,release_tick=0,pickup_seconds='0',delivery_seconds='1',mass='1'))
        assignments.append(dict(task_id=qid,robot_id=rid))
    holding={r['vertex'] for r in robots}|{v for v in vertices if v.startswith(('LD','LP','D','P'))}
    for z in zones:
        holding.update(z['upstream_holding']); holding.update(z['exit_buffers'])
    variant_version = 'scaled-1' if design == 'legacy' else GENERATOR_VERSION
    rm=dict(resources=[],vertex_bindings=[],edge_bindings=[],holding=sorted(holding),zones=zones,incompatible=[],clearance='0.05',geometry_evidence=f'{variant_version}: Decimal capsule/disc pair coverage; straight corridors in obstacle-free declared envelope; conservative full-edge exclusion',version=variant_version)
    resources={}; vb={}; eb={}
    def resource(rid):
        resources[rid]=dict(id=rid,capacity=1,guard_ticks=0)
    for v in sorted(vertices):
        resource('vertex:'+v); vb[v]={'vertex:'+v}
    for eid,e in sorted(edges.items()):
        # Reverse traversal shares the complete physical passage.
        passage='passage:'+':'.join(sorted((e['source'],e['target'])))
        resource(passage); eb[eid]={passage}
    for z in zones:
        resource(z['resource_id'])
        for eid in z['edges']: eb[eid].add(z['resource_id'])
    def bindings():
        rm['resources']=[resources[k] for k in sorted(resources)]
        rm['vertex_bindings']=[dict(object_id=k,resources=sorted(vb[k])) for k in sorted(vb)]
        rm['edge_bindings']=[dict(object_id=k,resources=sorted(eb[k])) for k in sorted(eb)]
    bindings()
    s=dict(id=f'{variant_version}-{family}-n{n}-{contention_target}-s{seed}',context_version=1,catalog_version=variant_version,assignment_version=1,locked_version=1,timebase=dict(quantum_s='1'),now=0,horizon=16*n+40,known_from=-1,known_until=16*n+41,graph=dict(vertices=[vertices[k] for k in sorted(vertices)],edges=[edges[k] for k in sorted(edges)]),resource_map=rm,specifications=[dict(id='AMR',length='0.4',width='0.4',max_speed='1',acceleration='1',braking_limit='1',angular_speed='1.5707963267948966',angular_acceleration='1.5707963267948966',payload_capacity='20')],robots=robots,tasks=tasks,assignments=assignments,locked_prefixes=[],external_reservations=[])
    snapshot=decode(s,PlanningSnapshot)
    # Fill any capsule overlap not already protected by endpoint/passage claims.
    for a,b in overlapping_objects(snapshot):
        if resource_coverage(snapshot,a)&resource_coverage(snapshot,b): continue
        rid='swept:'+a+'|'+b; resource(rid)
        for key in (a,b):
            (vb if key.startswith('v:') else eb)[key[2:]].add(rid)
    bindings()
    return dict(schema_version=1,snapshot=s)
