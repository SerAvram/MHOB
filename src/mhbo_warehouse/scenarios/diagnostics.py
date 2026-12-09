"""Free-flow demand proxies; never measured utilization or feasibility evidence."""
from collections import defaultdict
from statistics import median


def inspect_catalogs(snapshot, catalogs):
    s=snapshot; users=defaultdict(set); intervals=defaultdict(list)
    for rc in catalogs.robots:
        route=rc.routes[0]  # generator canonical free-time,length,vertices,edges order
        clock=s.now
        used=set()
        for st in route.steps:
            used.update(s.resource_map.for_vertex(st.vertex))
            clock+=sum(t for _,t in st.services)+st.turn_ticks
            if st.edge_id is not None:
                used.update(s.resource_map.for_edge(st.edge_id))
                for z in s.resource_map.zones:
                    if st.edge_id in z.edges:
                        guard=s.resource_map.resource(z.resource_id).guard_ticks
                        intervals[(z.id,rc.robot_id)].append((clock-guard,clock+st.travel_ticks+guard))
                clock+=st.travel_ticks
        for resource in used: users[resource].add(rc.robot_id)
    shared=set().union(*(ids for ids in users.values() if len(ids)>1)) if users else set()
    peaks={}
    zone_users={}
    for z in s.resource_map.zones:
        zone_users[z.id]={rid for zid,rid in intervals if zid==z.id}
        events=[]
        for (zid,rid),spans in intervals.items():
            if zid!=z.id: continue
            merged=[]
            for a,b in sorted(spans):
                if merged and a<=merged[-1][1]: merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
                else: merged.append((a,b))
            for a,b in merged:
                if a<b: events.extend(((a,1),(b,-1)))
        occupancy=peak=0
        for _,delta in sorted(events): # end before start for [a,b)
            occupancy+=delta; peak=max(peak,occupancy)
        peaks[z.id]=peak/s.resource_map.resource(z.resource_id).capacity
    peak=max(peaks.values(),default=0)
    observed='low' if peak<=1 else 'medium' if peak<=2 else 'high'
    zone_user_ids=set().union(*zone_users.values()) if zone_users else set()
    counts=[len(rc.routes) for rc in catalogs.robots]
    return dict(vertices=len(s.graph.vertices),edges=len(s.graph.edges),critical_zones=len(s.resource_map.zones),holding_vertices=len(s.resource_map.holding),active_missions=len(s.assignments),
                alternatives_min=min(counts),alternatives_median=median(counts),alternatives_max=max(counts),fraction_at_least_two=sum(x>=2 for x in counts)/len(counts),
                shared_route_fraction=len(shared)/len(counts),potential_peak=peak,zone_potential_peaks=peaks,observed_contention=observed,
                critical_zone_users_fraction=len(zone_user_ids)/len(counts),critical_zone_distinct_users=len(zone_user_ids),zone_user_counts={z:len(ids) for z,ids in sorted(zone_users.items())},
                nominal_route_rule='catalog index 1; services/turns/moves at earliest free-flow times; union per robot and zone; half-open guards; no inter-robot reservations')
