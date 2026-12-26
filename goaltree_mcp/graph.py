"""Generic dependency graph operations extracted from Almanac composition."""

def connection_index(edges, origin):
    """Stable adjacency index shared by itinerary and dependency graphs."""
    from collections import defaultdict
    index=defaultdict(list)
    for edge in edges:index[origin(edge)].append(edge)
    return index


def missing_prerequisites(required, satisfied):
    """All incoming acceptance edges must be satisfied, not just one path."""
    return sorted(set(required)-set(satisfied))


def dependency_order(graph):
    """Flight-style dead-end/cycle checks on *acceptance* edges only.
    Operational recurrence and feedback graphs must not be passed here.
    """
    from graphlib import TopologicalSorter, CycleError
    known=set(graph)
    for node,deps in graph.items():
        if len(deps)!=len(set(deps)) or missing_prerequisites(deps,known):
            raise ValueError('unknown or duplicate dependency: '+node)
    try:return tuple(TopologicalSorter({k:sorted(v) for k,v in sorted(graph.items())}).static_order())
    except CycleError as exc:raise ValueError('cyclic acceptance prerequisites') from exc
