import { GraphEdge, GraphNode } from './MemoryGraphCanvas';

export type GraphLayoutMode = 'hierarchical' | 'force';

export interface NodeBox {
  id: string;
  x: number; // center x
  y: number; // center y
  width: number;
  height: number;
  layer: number;
  isolated: boolean;
}

export interface RoutedEdge {
  key: string;
  edge: GraphEdge;
  path: string;
  startX: number;
  startY: number;
  endX: number;
  endY: number;
  labelX: number;
  labelY: number;
  labelWidth: number;
  labelHeight: number;
  labelText: string;
  isSelfLoop: boolean;
  isBackEdge: boolean;
}

export interface ComputedGraphLayout {
  positions: Record<string, NodeBox>;
  routedEdges: RoutedEdge[];
  bounds: {
    minX: number;
    minY: number;
    maxX: number;
    maxY: number;
    width: number;
    height: number;
  };
  hasCycles: boolean;
}

export const NODE_WIDTH = 192;
export const NODE_HEIGHT = 64;

const H_GAP = 64;
const V_GAP = 128;
const PADDING = 72;

interface Rect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

function nodeToRect(box: { x: number; y: number; width: number; height: number }, margin = 0): Rect {
  const hw = box.width / 2 + margin;
  const hh = box.height / 2 + margin;
  return {
    x1: box.x - hw,
    y1: box.y - hh,
    x2: box.x + hw,
    y2: box.y + hh,
  };
}

function rectsOverlap(a: Rect, b: Rect): boolean {
  return a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1;
}

function rectOverlapArea(a: Rect, b: Rect): number {
  const ox = Math.max(0, Math.min(a.x2, b.x2) - Math.max(a.x1, b.x1));
  const oy = Math.max(0, Math.min(a.y2, b.y2) - Math.max(a.y1, b.y1));
  return ox * oy;
}

function findConnectedComponents(nodes: GraphNode[], edges: GraphEdge[]): string[][] {
  const adj = new Map<string, Set<string>>();
  for (const n of nodes) adj.set(n.id, new Set());
  for (const e of edges) {
    if (adj.has(e.from) && adj.has(e.to)) {
      adj.get(e.from)!.add(e.to);
      adj.get(e.to)!.add(e.from);
    }
  }

  const visited = new Set<string>();
  const components: string[][] = [];
  const sortedNodes = [...nodes].sort((a, b) => a.label.localeCompare(b.label));

  for (const n of sortedNodes) {
    if (visited.has(n.id)) continue;
    const comp: string[] = [];
    const queue: string[] = [n.id];
    visited.add(n.id);
    while (queue.length > 0) {
      const cur = queue.shift()!;
      comp.push(cur);
      const neighbors = Array.from(adj.get(cur) || []).sort();
      for (const nb of neighbors) {
        if (!visited.has(nb)) {
          visited.add(nb);
          queue.push(nb);
        }
      }
    }
    components.push(comp);
  }
  return components;
}

function breakCycles(
  compIds: string[],
  edges: GraphEdge[],
): { dagEdges: GraphEdge[]; backEdgeKeys: Set<string>; hasCycles: boolean } {
  const compSet = new Set(compIds);
  const compEdges = edges.filter(
    (e) => compSet.has(e.from) && compSet.has(e.to) && e.from !== e.to,
  );

  // Order starting traversal from root upstream nodes (fewest outgoing dependencies)
  const outDeg = new Map<string, number>();
  const adjOut = new Map<string, GraphEdge[]>();
  for (const id of compIds) {
    outDeg.set(id, 0);
    adjOut.set(id, []);
  }
  for (const e of compEdges) {
    outDeg.set(e.from, (outDeg.get(e.from) || 0) + 1);
    adjOut.get(e.from)!.push(e);
  }

  // Note: edges point dependent (from) -> upstream (to).
  // For visual layering (upstream at layer 0, downstream below), we traverse from upstream -> dependent
  // using reverse edges so natural upstream sinks stay at layer 0.
  const revAdj = new Map<string, Array<{ target: string; edge: GraphEdge; idx: number }>>();
  for (const id of compIds) revAdj.set(id, []);
  compEdges.forEach((e, idx) => {
    revAdj.get(e.to)!.push({ target: e.from, edge: e, idx });
  });

  const rootsFirst = [...compIds].sort((a, b) => {
    const d = (outDeg.get(a) || 0) - (outDeg.get(b) || 0);
    return d !== 0 ? d : a.localeCompare(b);
  });

  const state = new Map<string, 0 | 1 | 2>(); // 0=unvisited, 1=visiting, 2=done
  for (const id of compIds) state.set(id, 0);
  const backIndices = new Set<number>();

  function dfs(u: string) {
    state.set(u, 1);
    const outgoing = (revAdj.get(u) || []).sort((a, b) => a.target.localeCompare(b.target));
    for (const item of outgoing) {
      const st = state.get(item.target);
      if (st === 1) {
        backIndices.add(item.idx);
      } else if (st === 0) {
        dfs(item.target);
      }
    }
    state.set(u, 2);
  }

  for (const id of rootsFirst) {
    if (state.get(id) === 0) dfs(id);
  }

  const dagEdges: GraphEdge[] = [];
  const backEdgeKeys = new Set<string>();
  compEdges.forEach((e, idx) => {
    if (backIndices.has(idx)) {
      backEdgeKeys.add(`${e.from}->${e.to}::${e.relation}`);
    } else {
      dagEdges.push(e);
    }
  });

  return { dagEdges, backEdgeKeys, hasCycles: backIndices.size > 0 };
}

function computeHierarchicalComponent(
  compIds: string[],
  edges: GraphEdge[],
  nodeMap: Map<string, GraphNode>,
  startX: number,
): { boxes: Record<string, NodeBox>; width: number; backEdgeKeys: Set<string>; hasCycles: boolean } {
  const { dagEdges, backEdgeKeys, hasCycles } = breakCycles(compIds, edges);

  // Downstream children of an upstream node `to` are `from`
  const childrenMap = new Map<string, string[]>();
  const parentsMap = new Map<string, string[]>();
  const inCount = new Map<string, number>(); // number of upstream dependencies of a node
  for (const id of compIds) {
    childrenMap.set(id, []);
    parentsMap.set(id, []);
    inCount.set(id, 0);
  }
  for (const e of dagEdges) {
    // e.from depends on e.to -> e.to is above e.from
    childrenMap.get(e.to)!.push(e.from);
    parentsMap.get(e.from)!.push(e.to);
    inCount.set(e.from, (inCount.get(e.from) || 0) + 1);
  }

  // Topological longest-path layer assignment: upstream at layer 0, dependents below
  const layerOf = new Map<string, number>();
  for (const id of compIds) layerOf.set(id, 0);
  const queue: string[] = compIds.filter((id) => (inCount.get(id) || 0) === 0).sort();
  const remaining = new Map(inCount);

  while (queue.length > 0) {
    const u = queue.shift()!;
    const uLayer = layerOf.get(u) || 0;
    for (const v of childrenMap.get(u) || []) {
      layerOf.set(v, Math.max(layerOf.get(v) || 0, uLayer + 1));
      const rem = (remaining.get(v) || 0) - 1;
      remaining.set(v, rem);
      if (rem === 0) queue.push(v);
    }
  }

  // Group into layers
  const maxLayer = Math.max(0, ...Array.from(layerOf.values()));
  const layers: string[][] = Array.from({ length: maxLayer + 1 }, () => []);
  for (const id of compIds) {
    layers[layerOf.get(id) || 0].push(id);
  }
  for (const l of layers) {
    l.sort((a, b) => (nodeMap.get(a)?.label || a).localeCompare(nodeMap.get(b)?.label || b));
  }

  // Barycenter crossing minimization (4 sweeps top-down & bottom-up)
  const indexInLayer = new Map<string, number>();
  const refreshIndices = () => {
    layers.forEach((layer) => layer.forEach((id, idx) => indexInLayer.set(id, idx)));
  };
  refreshIndices();

  for (let sweep = 0; sweep < 4; sweep++) {
    // Top-down: order by average position of upstream parents
    for (let li = 1; li < layers.length; li++) {
      layers[li].sort((a, b) => {
        const pa = parentsMap.get(a) || [];
        const pb = parentsMap.get(b) || [];
        const ba =
          pa.length > 0
            ? pa.reduce((s, p) => s + (indexInLayer.get(p) ?? 0), 0) / pa.length
            : indexInLayer.get(a) ?? 0;
        const bb =
          pb.length > 0
            ? pb.reduce((s, p) => s + (indexInLayer.get(p) ?? 0), 0) / pb.length
            : indexInLayer.get(b) ?? 0;
        if (Math.abs(ba - bb) > 0.01) return ba - bb;
        return (nodeMap.get(a)?.label || a).localeCompare(nodeMap.get(b)?.label || b);
      });
      refreshIndices();
    }
    // Bottom-up: order by average position of downstream children
    for (let li = layers.length - 2; li >= 0; li--) {
      layers[li].sort((a, b) => {
        const ca = childrenMap.get(a) || [];
        const cb = childrenMap.get(b) || [];
        const ba =
          ca.length > 0
            ? ca.reduce((s, c) => s + (indexInLayer.get(c) ?? 0), 0) / ca.length
            : indexInLayer.get(a) ?? 0;
        const bb =
          cb.length > 0
            ? cb.reduce((s, c) => s + (indexInLayer.get(c) ?? 0), 0) / cb.length
            : indexInLayer.get(b) ?? 0;
        if (Math.abs(ba - bb) > 0.01) return ba - bb;
        return (nodeMap.get(a)?.label || a).localeCompare(nodeMap.get(b)?.label || b);
      });
      refreshIndices();
    }
  }

  const maxPerLayer = Math.max(1, ...layers.map((l) => l.length));
  const compWidth = maxPerLayer * NODE_WIDTH + Math.max(0, maxPerLayer - 1) * H_GAP;
  const centerX = startX + compWidth / 2;

  const boxes: Record<string, NodeBox> = {};
  layers.forEach((layer, li) => {
    const rowWidth = layer.length * NODE_WIDTH + Math.max(0, layer.length - 1) * H_GAP;
    const rowStart = centerX - rowWidth / 2 + NODE_WIDTH / 2;
    const y = PADDING + NODE_HEIGHT / 2 + li * (NODE_HEIGHT + V_GAP);
    layer.forEach((id, idx) => {
      boxes[id] = {
        id,
        x: rowStart + idx * (NODE_WIDTH + H_GAP),
        y,
        width: NODE_WIDTH,
        height: NODE_HEIGHT,
        layer: li,
        isolated: false,
      };
    });
  });

  // Fine alignment pass: gently shift single-parent/single-child layers toward neighbor barycenter
  // while strictly preserving minimum horizontal separation
  for (let pass = 0; pass < 2; pass++) {
    for (let li = 0; li < layers.length; li++) {
      const layer = layers[li];
      if (layer.length === 0) continue;
      const targets = layer.map((id) => {
        const neighbors = [...(parentsMap.get(id) || []), ...(childrenMap.get(id) || [])];
        if (neighbors.length === 0) return boxes[id].x;
        const avg = neighbors.reduce((sum, nb) => sum + boxes[nb].x, 0) / neighbors.length;
        return boxes[id].x * 0.35 + avg * 0.65;
      });
      // Enforce non-overlapping spacing left-to-right
      const minStep = NODE_WIDTH + H_GAP;
      const adjusted = [...targets];
      for (let i = 1; i < adjusted.length; i++) {
        if (adjusted[i] - adjusted[i - 1] < minStep) {
          adjusted[i] = adjusted[i - 1] + minStep;
        }
      }
      // Re-center around component center
      const curCenter = (adjusted[0] + adjusted[adjusted.length - 1]) / 2;
      const shift = centerX - curCenter;
      layer.forEach((id, i) => {
        boxes[id].x = adjusted[i] + shift;
      });
    }
  }

  let minBoxX = Infinity;
  let maxBoxX = -Infinity;
  for (const b of Object.values(boxes)) {
    minBoxX = Math.min(minBoxX, b.x - b.width / 2);
    maxBoxX = Math.max(maxBoxX, b.x + b.width / 2);
  }
  const actualWidth = Number.isFinite(minBoxX) ? maxBoxX - minBoxX : compWidth;

  return { boxes, width: Math.max(compWidth, actualWidth), backEdgeKeys, hasCycles };
}

function computeForcePositions(
  nodes: GraphNode[],
  edges: GraphEdge[],
): { positions: Record<string, NodeBox>; backEdgeKeys: Set<string>; hasCycles: boolean } {
  const sorted = [...nodes].sort((a, b) => a.label.localeCompare(b.label));
  const n = sorted.length;
  const positions: Record<string, NodeBox> = {};

  if (n === 0) {
    return { positions, backEdgeKeys: new Set(), hasCycles: false };
  }

  // Seed deterministically on golden spiral + slight upstream bias
  const nodeIdxMap = new Map<string, number>();
  sorted.forEach((node, i) => {
    nodeIdxMap.set(node.id, i);
  });

  const outCount = new Map<string, number>();
  const inCount = new Map<string, number>();
  for (const node of sorted) {
    outCount.set(node.id, 0);
    inCount.set(node.id, 0);
  }
  for (const e of edges) {
    outCount.set(e.from, (outCount.get(e.from) || 0) + 1);
    inCount.set(e.to, (inCount.get(e.to) || 0) + 1);
  }

  const spread = Math.max(340, Math.sqrt(n) * 210);
  const posX = new Float64Array(n);
  const posY = new Float64Array(n);
  const velX = new Float64Array(n);
  const velY = new Float64Array(n);

  sorted.forEach((node, i) => {
    const angle = i * 2.399963229728653; // golden angle
    const r = spread * 0.42 * Math.sqrt((i + 0.5) / n);
    posX[i] = Math.cos(angle) * r;
    // Gently bias upstream roots higher and dependents lower initially
    const upstreamBias = ((outCount.get(node.id) || 0) - (inCount.get(node.id) || 0)) * 55;
    posY[i] = Math.sin(angle) * r * 0.75 + upstreamBias;
  });

  const validEdges = edges
    .filter((e) => nodeIdxMap.has(e.from) && nodeIdxMap.has(e.to) && e.from !== e.to)
    .map((e) => ({ u: nodeIdxMap.get(e.from)!, v: nodeIdxMap.get(e.to)! }));

  const minBoxX = NODE_WIDTH + 48;
  const minBoxY = NODE_HEIGHT + 46;
  const idealEdgeLen = Math.max(240, minBoxX * 1.12);
  const iterations = Math.min(220, Math.max(110, n * 18));

  for (let step = 0; step < iterations; step++) {
    const cooling = 1 - step / (iterations + 10);
    const fx = new Float64Array(n);
    const fy = new Float64Array(n);

    // Repulsion
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let dx = posX[i] - posX[j];
        let dy = posY[i] - posY[j];
        let distSq = dx * dx + dy * dy;
        if (distSq < 1) {
          dx = ((i % 2 === 0 ? 1 : -1) * (j + 1)) * 0.5;
          dy = ((j % 2 === 0 ? -1 : 1) * (i + 1)) * 0.5;
          distSq = dx * dx + dy * dy;
        }
        const dist = Math.sqrt(distSq);
        const rep = (42000 / Math.max(distSq, 6400)) * (1 + (NODE_WIDTH / Math.max(dist, 40)) * 0.18);
        const ux = dx / dist;
        const uy = dy / dist;
        fx[i] += ux * rep;
        fy[i] += uy * rep;
        fx[j] -= ux * rep;
        fy[j] -= uy * rep;
      }
    }

    // Spring attraction along edges + gentle directional upstream-above-downstream bias
    for (const edge of validEdges) {
      const { u, v } = edge; // u depends on v (so v should gently sit above u)
      const dx = posX[v] - posX[u];
      const dy = posY[v] - posY[u];
      const dist = Math.max(1, Math.sqrt(dx * dx + dy * dy));
      const force = (dist - idealEdgeLen) * 0.045;
      const ux = dx / dist;
      const uy = dy / dist;
      fx[u] += ux * force;
      fy[u] += uy * force;
      fx[v] -= ux * force;
      fy[v] -= uy * force;

      // Gentle directional alignment: push upstream (v) above dependent (u)
      if (posY[v] > posY[u] - 70) {
        fy[v] -= 1.8;
        fy[u] += 1.8;
      }
    }

    // Center gravity
    for (let i = 0; i < n; i++) {
      fx[i] -= posX[i] * 0.015;
      fy[i] -= posY[i] * 0.015;
    }

    // Integrate
    const maxStep = 28 * cooling + 2;
    for (let i = 0; i < n; i++) {
      velX[i] = (velX[i] + fx[i]) * 0.65;
      velY[i] = (velY[i] + fy[i]) * 0.65;
      const speed = Math.sqrt(velX[i] * velX[i] + velY[i] * velY[i]);
      if (speed > maxStep) {
        velX[i] = (velX[i] / speed) * maxStep;
        velY[i] = (velY[i] / speed) * maxStep;
      }
      posX[i] += velX[i];
      posY[i] += velY[i];
    }

    // Rectangular collision resolution every step
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = posX[j] - posX[i];
        const dy = posY[j] - posY[i];
        const overlapX = minBoxX - Math.abs(dx);
        const overlapY = minBoxY - Math.abs(dy);
        if (overlapX > 0 && overlapY > 0) {
          if (overlapX < overlapY) {
            const push = overlapX * 0.52 * (dx >= 0 ? 1 : -1);
            posX[i] -= push;
            posX[j] += push;
          } else {
            const push = overlapY * 0.52 * (dy >= 0 ? 1 : -1);
            posY[i] -= push;
            posY[j] += push;
          }
        }
      }
    }
  }

  // Final deterministic collision-free relaxation pass
  for (let pass = 0; pass < 18; pass++) {
    let moved = false;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = posX[j] - posX[i];
        const dy = posY[j] - posY[i];
        const overlapX = minBoxX - Math.abs(dx);
        const overlapY = minBoxY - Math.abs(dy);
        if (overlapX > 0 && overlapY > 0) {
          moved = true;
          if (overlapX < overlapY) {
            const sign = dx === 0 ? (i % 2 === 0 ? 1 : -1) : dx > 0 ? 1 : -1;
            const push = (overlapX * 0.55 + 1) * sign;
            posX[i] -= push;
            posX[j] += push;
          } else {
            const sign = dy === 0 ? (j % 2 === 0 ? 1 : -1) : dy > 0 ? 1 : -1;
            const push = (overlapY * 0.55 + 1) * sign;
            posY[i] -= push;
            posY[j] += push;
          }
        }
      }
    }
    if (!moved) break;
  }

  // Shift so min coordinates begin at PADDING
  let minX = Infinity;
  let minY = Infinity;
  for (let i = 0; i < n; i++) {
    minX = Math.min(minX, posX[i] - NODE_WIDTH / 2);
    minY = Math.min(minY, posY[i] - NODE_HEIGHT / 2);
  }
  const shiftX = PADDING - minX;
  const shiftY = PADDING - minY;

  sorted.forEach((node, i) => {
    positions[node.id] = {
      id: node.id,
      x: posX[i] + shiftX,
      y: posY[i] + shiftY,
      width: NODE_WIDTH,
      height: NODE_HEIGHT,
      layer: 0,
      isolated: (outCount.get(node.id) || 0) === 0 && (inCount.get(node.id) || 0) === 0,
    };
  });

  // Check cycles cleanly for indicator/routing awareness
  const { backEdgeKeys, hasCycles } = breakCycles(
    sorted.map((s) => s.id),
    edges,
  );

  return { positions, backEdgeKeys, hasCycles };
}

function clipRayToRect(
  cx: number,
  cy: number,
  tx: number,
  ty: number,
  halfW: number,
  halfH: number,
): { x: number; y: number } {
  const dx = tx - cx;
  const dy = ty - cy;
  if (Math.abs(dx) < 1e-6 && Math.abs(dy) < 1e-6) {
    return { x: cx, y: cy - halfH };
  }
  const sx = Math.abs(dx) > 1e-6 ? halfW / Math.abs(dx) : Infinity;
  const sy = Math.abs(dy) > 1e-6 ? halfH / Math.abs(dy) : Infinity;
  const t = Math.min(sx, sy);
  return {
    x: cx + dx * t,
    y: cy + dy * t,
  };
}

function evalCubic(
  p0x: number,
  p0y: number,
  c1x: number,
  c1y: number,
  c2x: number,
  c2y: number,
  p1x: number,
  p1y: number,
  t: number,
): { x: number; y: number } {
  const mt = 1 - t;
  const mt2 = mt * mt;
  const t2 = t * t;
  return {
    x: mt2 * mt * p0x + 3 * mt2 * t * c1x + 3 * mt * t2 * c2x + t2 * t * p1x,
    y: mt2 * mt * p0y + 3 * mt2 * t * c1y + 3 * mt * t2 * c2y + t2 * t * p1y,
  };
}

function segmentIntersectsRect(
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  r: Rect,
): boolean {
  // Sample along chord to detect intermediate node collision quickly
  for (let i = 1; i <= 7; i++) {
    const t = i / 8;
    const x = x1 + (x2 - x1) * t;
    const y = y1 + (y2 - y1) * t;
    if (x >= r.x1 && x <= r.x2 && y >= r.y1 && y <= r.y2) return true;
  }
  return false;
}

export function routeEdgesAndLabels(
  edges: GraphEdge[],
  positions: Record<string, NodeBox>,
  backEdgeKeys: Set<string>,
): RoutedEdge[] {
  const allBoxes = Object.values(positions);
  const nodeRects = allBoxes.map((b) => ({
    id: b.id,
    rect: nodeToRect(b, 8),
  }));

  // Group edges by unordered node pair so parallel / bidirectional edges separate cleanly
  const pairGroups = new Map<string, GraphEdge[]>();
  for (const e of edges) {
    if (!positions[e.from] || !positions[e.to]) continue;
    const key = e.from <= e.to ? `${e.from}||${e.to}` : `${e.to}||${e.from}`;
    if (!pairGroups.has(key)) pairGroups.set(key, []);
    pairGroups.get(key)!.push(e);
  }

  const placedLabelRects: Rect[] = [];
  const routed: RoutedEdge[] = [];

  for (const group of pairGroups.values()) {
    const total = group.length;
    group.forEach((edge, idx) => {
      const fromBox = positions[edge.from];
      const toBox = positions[edge.to];
      const labelText = edge.relation.replace(/_/g, ' ');
      const labelWidth = Math.min(168, Math.max(72, Math.round(labelText.length * 6.4 + 18)));
      const labelHeight = 20;
      const edgeKey = `${edge.from}->${edge.to}::${edge.relation}::${idx}`;
      const isBackEdge = backEdgeKeys.has(`${edge.from}->${edge.to}::${edge.relation}`);

      if (edge.from === edge.to) {
        // Self-loop on right edge
        const startX = fromBox.x + fromBox.width / 2 + 2;
        const startY = fromBox.y - 12;
        const endX = fromBox.x + fromBox.width / 2 + 6;
        const endY = fromBox.y + 12;
        const c1x = startX + 76;
        const c1y = startY - 38;
        const c2x = endX + 76;
        const c2y = endY + 38;
        const mid = evalCubic(startX, startY, c1x, c1y, c2x, c2y, endX, endY, 0.5);
        const labelX = mid.x + 12;
        const labelY = mid.y;
        placedLabelRects.push({
          x1: labelX - labelWidth / 2,
          y1: labelY - labelHeight / 2,
          x2: labelX + labelWidth / 2,
          y2: labelY + labelHeight / 2,
        });
        routed.push({
          key: edgeKey,
          edge,
          path: `M ${startX} ${startY} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${endX} ${endY}`,
          startX,
          startY,
          endX,
          endY,
          labelX,
          labelY,
          labelWidth,
          labelHeight,
          labelText,
          isSelfLoop: true,
          isBackEdge: false,
        });
        return;
      }

      const dx = toBox.x - fromBox.x;
      const dy = toBox.y - fromBox.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      // Canonical normal direction based on sorted pair so bidirectional edges bow symmetrically on opposite sides
      const dirSign = edge.from < edge.to ? 1 : -1;
      const nx = (-dy / dist) * dirSign;
      const ny = (dx / dist) * dirSign;

      let curveOffset = 0;
      if (total > 1) {
        curveOffset = (idx - (total - 1) / 2) * 54 * dirSign;
      } else {
        // Check if straight chord passes through any intermediate node
        const hitsIntermediate = nodeRects.some(
          (nr) =>
            nr.id !== edge.from &&
            nr.id !== edge.to &&
            segmentIntersectsRect(fromBox.x, fromBox.y, toBox.x, toBox.y, nr.rect),
        );
        if (hitsIntermediate) {
          // Pick side (+ or -) that hits fewer nodes
          const sidePlusHits = nodeRects.filter(
            (nr) =>
              nr.id !== edge.from &&
              nr.id !== edge.to &&
              segmentIntersectsRect(
                fromBox.x + nx * 95,
                fromBox.y + ny * 95,
                toBox.x + nx * 95,
                toBox.y + ny * 95,
                nr.rect,
              ),
          ).length;
          const sideMinusHits = nodeRects.filter(
            (nr) =>
              nr.id !== edge.from &&
              nr.id !== edge.to &&
              segmentIntersectsRect(
                fromBox.x - nx * 95,
                fromBox.y - ny * 95,
                toBox.x - nx * 95,
                toBox.y - ny * 95,
                nr.rect,
              ),
          ).length;
          curveOffset = (sidePlusHits <= sideMinusHits ? 1 : -1) * Math.min(130, Math.max(84, dist * 0.24));
        } else if (isBackEdge) {
          curveOffset = 78;
        }
      }

      // Compute cubic Bezier control points
      const midX = (fromBox.x + toBox.x) / 2 + nx * curveOffset;
      const midY = (fromBox.y + toBox.y) / 2 + ny * curveOffset;
      const c1x = (fromBox.x + midX) / 2 + nx * curveOffset * 0.35;
      const c1y = (fromBox.y + midY) / 2 + ny * curveOffset * 0.35;
      const c2x = (toBox.x + midX) / 2 + nx * curveOffset * 0.35;
      const c2y = (toBox.y + midY) / 2 + ny * curveOffset * 0.35;

      // Clip start & end cleanly to node bounding boxes
      const startPt = clipRayToRect(
        fromBox.x,
        fromBox.y,
        Math.abs(curveOffset) > 1 ? c1x : toBox.x,
        Math.abs(curveOffset) > 1 ? c1y : toBox.y,
        fromBox.width / 2 + 2,
        fromBox.height / 2 + 2,
      );
      const endPt = clipRayToRect(
        toBox.x,
        toBox.y,
        Math.abs(curveOffset) > 1 ? c2x : fromBox.x,
        Math.abs(curveOffset) > 1 ? c2y : fromBox.y,
        toBox.width / 2 + 6,
        toBox.height / 2 + 6,
      );

      // Recompute smooth curve between perimeter points
      const segMidX = (startPt.x + endPt.x) / 2 + nx * curveOffset;
      const segMidY = (startPt.y + endPt.y) / 2 + ny * curveOffset;
      const fc1x = Math.abs(curveOffset) > 1 ? (startPt.x + segMidX) / 2 + nx * curveOffset * 0.25 : startPt.x + (endPt.x - startPt.x) * 0.33;
      const fc1y = Math.abs(curveOffset) > 1 ? (startPt.y + segMidY) / 2 + ny * curveOffset * 0.25 : startPt.y + (endPt.y - startPt.y) * 0.33;
      const fc2x = Math.abs(curveOffset) > 1 ? (endPt.x + segMidX) / 2 + nx * curveOffset * 0.25 : startPt.x + (endPt.x - startPt.x) * 0.67;
      const fc2y = Math.abs(curveOffset) > 1 ? (endPt.y + segMidY) / 2 + ny * curveOffset * 0.25 : startPt.y + (endPt.y - startPt.y) * 0.67;

      const path =
        Math.abs(curveOffset) > 1
          ? `M ${startPt.x.toFixed(1)} ${startPt.y.toFixed(1)} C ${fc1x.toFixed(1)} ${fc1y.toFixed(1)}, ${fc2x.toFixed(1)} ${fc2y.toFixed(1)}, ${endPt.x.toFixed(1)} ${endPt.y.toFixed(1)}`
          : `M ${startPt.x.toFixed(1)} ${startPt.y.toFixed(1)} L ${endPt.x.toFixed(1)} ${endPt.y.toFixed(1)}`;

      // Find collision-free label position along curve
      const tCandidates = [0.5, 0.38, 0.62, 0.3, 0.7];
      const perpOffsets = [0, 18, -18, 34, -34];
      let bestX = (startPt.x + endPt.x) / 2;
      let bestY = (startPt.y + endPt.y) / 2;
      let bestPenalty = Infinity;

      outer: for (const pOff of perpOffsets) {
        for (const t of tCandidates) {
          const pt =
            Math.abs(curveOffset) > 1
              ? evalCubic(startPt.x, startPt.y, fc1x, fc1y, fc2x, fc2y, endPt.x, endPt.y, t)
              : {
                  x: startPt.x + (endPt.x - startPt.x) * t,
                  y: startPt.y + (endPt.y - startPt.y) * t,
                };
          const cx = pt.x + nx * pOff;
          const cy = pt.y + ny * pOff;
          const candRect: Rect = {
            x1: cx - labelWidth / 2 - 4,
            y1: cy - labelHeight / 2 - 4,
            x2: cx + labelWidth / 2 + 4,
            y2: cy + labelHeight / 2 + 4,
          };

          let penalty = 0;
          for (const nr of nodeRects) {
            if (rectsOverlap(candRect, nr.rect)) {
              penalty += 5000 + rectOverlapArea(candRect, nr.rect);
            }
          }
          for (const lr of placedLabelRects) {
            if (rectsOverlap(candRect, lr)) {
              penalty += 1000 + rectOverlapArea(candRect, lr);
            }
          }
          if (penalty < bestPenalty) {
            bestPenalty = penalty;
            bestX = cx;
            bestY = cy;
            if (penalty === 0) break outer;
          }
        }
      }

      placedLabelRects.push({
        x1: bestX - labelWidth / 2,
        y1: bestY - labelHeight / 2,
        x2: bestX + labelWidth / 2,
        y2: bestY + labelHeight / 2,
      });

      routed.push({
        key: edgeKey,
        edge,
        path,
        startX: startPt.x,
        startY: startPt.y,
        endX: endPt.x,
        endY: endPt.y,
        labelX: bestX,
        labelY: bestY,
        labelWidth,
        labelHeight,
        labelText,
        isSelfLoop: false,
        isBackEdge,
      });
    });
  }

  return routed;
}

export function computeGraphBounds(
  positions: Record<string, NodeBox>,
  routedEdges: RoutedEdge[],
): ComputedGraphLayout['bounds'] {
  const boxes = Object.values(positions);
  if (boxes.length === 0) {
    return { minX: 0, minY: 0, maxX: 800, maxY: 460, width: 800, height: 460 };
  }

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const b of boxes) {
    minX = Math.min(minX, b.x - b.width / 2);
    minY = Math.min(minY, b.y - b.height / 2);
    maxX = Math.max(maxX, b.x + b.width / 2);
    maxY = Math.max(maxY, b.y + b.height / 2);
  }
  for (const e of routedEdges) {
    minX = Math.min(minX, e.labelX - e.labelWidth / 2);
    minY = Math.min(minY, e.labelY - e.labelHeight / 2);
    maxX = Math.max(maxX, e.labelX + e.labelWidth / 2);
    maxY = Math.max(maxY, e.labelY + e.labelHeight / 2);
  }

  minX -= PADDING;
  minY -= PADDING;
  maxX += PADDING;
  maxY += PADDING;

  return {
    minX,
    minY,
    maxX,
    maxY,
    width: Math.max(320, maxX - minX),
    height: Math.max(240, maxY - minY),
  };
}

export function computeGraphLayout(
  nodes: GraphNode[],
  edges: GraphEdge[],
  mode: GraphLayoutMode,
): ComputedGraphLayout {
  if (nodes.length === 0) {
    return {
      positions: {},
      routedEdges: [],
      bounds: { minX: 0, minY: 0, maxX: 800, maxY: 460, width: 800, height: 460 },
      hasCycles: false,
    };
  }

  const nodeMap = new Map(nodes.map((n) => [n.id, n]));
  const validEdges = edges.filter((e) => nodeMap.has(e.from) && nodeMap.has(e.to));

  if (mode === 'force') {
    const { positions, backEdgeKeys, hasCycles } = computeForcePositions(nodes, validEdges);
    const routedEdges = routeEdgesAndLabels(validEdges, positions, backEdgeKeys);
    const bounds = computeGraphBounds(positions, routedEdges);
    return { positions, routedEdges, bounds, hasCycles };
  }

  // Hierarchical mode:
  // Separate connected dependency components from standalone entities (0 incoming & 0 outgoing edges)
  const degree = new Map<string, number>();
  for (const n of nodes) degree.set(n.id, 0);
  for (const e of validEdges) {
    degree.set(e.from, (degree.get(e.from) || 0) + 1);
    degree.set(e.to, (degree.get(e.to) || 0) + 1);
  }

  const connectedNodes = nodes.filter((n) => (degree.get(n.id) || 0) > 0);
  const isolatedNodes = nodes
    .filter((n) => (degree.get(n.id) || 0) === 0)
    .sort((a, b) => a.label.localeCompare(b.label));

  const positions: Record<string, NodeBox> = {};
  const backEdgeKeys = new Set<string>();
  let hasCycles = false;
  let cursorX = PADDING;
  let maxConnectedY = PADDING;

  if (connectedNodes.length > 0) {
    const components = findConnectedComponents(connectedNodes, validEdges);
    // Largest dependency components first
    components.sort((a, b) => b.length - a.length || a[0].localeCompare(b[0]));

    components.forEach((compIds, cIdx) => {
      const res = computeHierarchicalComponent(compIds, validEdges, nodeMap, cursorX);
      if (res.hasCycles) hasCycles = true;
      for (const bk of res.backEdgeKeys) backEdgeKeys.add(bk);
      for (const [id, box] of Object.entries(res.boxes)) {
        positions[id] = box;
        maxConnectedY = Math.max(maxConnectedY, box.y + box.height / 2);
      }
      cursorX += res.width + (cIdx < components.length - 1 ? 110 : 0);
    });
  }

  // Arrange isolated entities in a clean balanced grid underneath connected hierarchy
  if (isolatedNodes.length > 0) {
    const cols = Math.min(4, Math.max(2, Math.ceil(Math.sqrt(isolatedNodes.length))));
    const gridWidth = cols * NODE_WIDTH + Math.max(0, cols - 1) * H_GAP;
    const totalHierarchyWidth = connectedNodes.length > 0 ? Math.max(gridWidth, cursorX - PADDING) : gridWidth;
    const gridStartX = PADDING + (totalHierarchyWidth - gridWidth) / 2 + NODE_WIDTH / 2;
    const isoStartY =
      connectedNodes.length > 0
        ? maxConnectedY + 115 + NODE_HEIGHT / 2
        : PADDING + NODE_HEIGHT / 2;

    isolatedNodes.forEach((node, idx) => {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      positions[node.id] = {
        id: node.id,
        x: gridStartX + col * (NODE_WIDTH + H_GAP),
        y: isoStartY + row * (NODE_HEIGHT + 44),
        width: NODE_WIDTH,
        height: NODE_HEIGHT,
        layer: -1,
        isolated: true,
      };
    });
  }

  const routedEdges = routeEdgesAndLabels(validEdges, positions, backEdgeKeys);
  const bounds = computeGraphBounds(positions, routedEdges);
  return { positions, routedEdges, bounds, hasCycles };
}

export function wrapNodeLabel(label: string, maxCharsPerLine = 22, maxLines = 2): string[] {
  const words = label.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return ['Entity'];

  const lines: string[] = [];
  let current = '';

  for (const word of words) {
    if (!current) {
      if (word.length > maxCharsPerLine) {
        lines.push(word.slice(0, maxCharsPerLine - 1) + '…');
      } else {
        current = word;
      }
    } else if (current.length + 1 + word.length <= maxCharsPerLine) {
      current = `${current} ${word}`;
    } else {
      lines.push(current);
      current = word.length > maxCharsPerLine ? word.slice(0, maxCharsPerLine - 1) + '…' : word;
    }

    if (lines.length >= maxLines) break;
  }

  if (current && lines.length < maxLines) {
    lines.push(current);
  } else if (current && lines.length === maxLines) {
    const last = lines[maxLines - 1];
    lines[maxLines - 1] =
      last.length >= maxCharsPerLine ? last.slice(0, maxCharsPerLine - 1) + '…' : last + '…';
  }

  return lines.slice(0, maxLines);
}
