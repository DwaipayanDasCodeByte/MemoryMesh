"""NetworkX memory/dependency graph, cycle detection, impact analysis, and compatibility checks."""

import re
import sqlite3
from collections import deque
from typing import Optional

from memorymesh._compat import nx

from memorymesh.db import get_all_dependencies, get_all_entities
from memorymesh.entities import normalize_entity_name

_COMPAT_PATTERN = re.compile(
    r"requires?\s+(?P<tech>[A-Za-z0-9._-]+)\s*(?P<op><=|>=|==|<|>)\s*(?P<ver>v?\d+(?:\.\d+)*)",
    re.IGNORECASE,
)


def build_graph(conn: sqlite3.Connection) -> nx.DiGraph:
    """Build a NetworkX DiGraph with active entities as nodes and active dependencies as edges."""
    graph = nx.DiGraph()
    for ent in get_all_entities(conn):
        graph.add_node(
            ent["canonical_name"],
            entity_id=ent["id"],
            entity_type=ent["type"],
            aliases=ent["aliases"],
        )

    for dep in get_all_dependencies(conn):
        graph.add_edge(
            dep["from_name"],
            dep["to_name"],
            relation=dep["relation"],
            compatibility_note=dep["compatibility_note"],
            source=dep["source"],
            valid_from=dep["valid_from"],
        )
    return graph


def detect_cycle_info(graph: nx.DiGraph) -> tuple[set[str], set[tuple[str, str]]]:
    """Return (nodes_in_cycles, edges_in_cycles) using Tarjan strongly connected components."""
    nodes = [str(n) for n in graph.nodes()]
    adj: dict[str, list[str]] = {n: [] for n in nodes}
    for u, v in graph.edges():
        adj.setdefault(str(u), []).append(str(v))

    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for nxt in adj.get(node, []):
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])

        if lowlink[node] == indices[node]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == node:
                    break
            sccs.append(comp)

    for n in nodes:
        if n not in indices:
            strongconnect(n)

    cycle_nodes: set[str] = set()
    scc_index: dict[str, int] = {}
    for idx, comp in enumerate(sccs):
        for n in comp:
            scc_index[n] = idx
        if len(comp) > 1:
            cycle_nodes.update(comp)

    cycle_edges: set[tuple[str, str]] = set()
    for u, v in graph.edges():
        us, vs = str(u), str(v)
        if us == vs:
            cycle_nodes.add(us)
            cycle_edges.add((us, vs))
        elif scc_index.get(us) == scc_index.get(vs) and us in cycle_nodes:
            cycle_edges.add((us, vs))

    return cycle_nodes, cycle_edges


def impact_of_change(conn: sqlite3.Connection, entity: str) -> list[str]:
    """Return all direct and transitive dependent entities affected if entity changes (cycle-safe)."""
    graph = build_graph(conn)
    target_norm = normalize_entity_name(entity)
    matched_node: Optional[str] = None
    for node in graph.nodes:
        if normalize_entity_name(str(node)) == target_norm:
            matched_node = str(node)
            break

    if matched_node is None:
        return []

    # Edges are stored as dependent (u) -> target (v) ('depends_on').
    # Traverse predecessors with a visited set seeded with matched_node so cycles never loop or include self.
    preds_map: dict[str, list[str]] = {str(n): [] for n in graph.nodes}
    for u, v in graph.edges():
        preds_map.setdefault(str(v), []).append(str(u))

    visited: set[str] = {matched_node}
    impacted: set[str] = set()
    queue = deque(preds_map.get(matched_node, []))
    while queue:
        curr = queue.popleft()
        if curr in visited:
            continue
        visited.add(curr)
        impacted.add(curr)
        for parent in preds_map.get(curr, []):
            if parent not in visited:
                queue.append(parent)

    return sorted(impacted)


def _parse_version(version_str: str) -> tuple[int, ...]:
    parts = [int(p) for p in re.findall(r"\d+", version_str)]
    return tuple(parts)


def _violates_constraint(new_value: str, op: str, req_ver: str) -> bool:
    actual = _parse_version(new_value)
    required = _parse_version(req_ver)
    if not actual or not required:
        return False
    max_len = max(len(actual), len(required))
    actual_p = actual + (0,) * (max_len - len(actual))
    required_p = required + (0,) * (max_len - len(required))

    if op == "<":
        return not (actual_p < required_p)
    if op == "<=":
        return not (actual_p <= required_p)
    if op == ">":
        return not (actual_p > required_p)
    if op == ">=":
        return not (actual_p >= required_p)
    if op == "==":
        return not (actual_p == required_p)
    return False


def check_compatibility_warnings(
    conn: sqlite3.Connection,
    entity: str,
    attribute: str,
    old_value: Optional[str],
    new_value: str,
    action: str,
) -> list[str]:
    """Build dependency impact and version compatibility warnings on REPLACE or FLAG_CONFLICT."""
    if action not in ("REPLACE", "FLAG_CONFLICT"):
        return []

    dependents = impact_of_change(conn, entity)
    if not dependents:
        return []

    warnings: list[str] = []
    if action == "REPLACE":
        change_desc = f"{old_value} -> {new_value}" if old_value else new_value
        warnings.append(
            f"{entity} {attribute} changed {change_desc}; dependents to review: {', '.join(dependents)}."
        )
    else:
        warnings.append(
            f"{entity} {attribute} has a conflict ({old_value} vs {new_value}); dependents to review: {', '.join(dependents)}."
        )

    graph = build_graph(conn)
    target_norm = normalize_entity_name(entity)
    matched_node = next(
        (str(n) for n in graph.nodes if normalize_entity_name(str(n)) == target_norm),
        None,
    )
    if matched_node:
        for dep_name in dependents:
            if graph.has_edge(dep_name, matched_node):
                note = graph.edges[dep_name, matched_node].get("compatibility_note")
                if not note:
                    continue
                m = _COMPAT_PATTERN.search(str(note))
                if m and m.group("tech").lower() in attribute.lower():
                    if _violates_constraint(new_value, m.group("op"), m.group("ver")):
                        warnings.append(
                            f"Compatibility warning: {dep_name} specifies '{note}', violated by {attribute}={new_value}."
                        )
    return warnings
