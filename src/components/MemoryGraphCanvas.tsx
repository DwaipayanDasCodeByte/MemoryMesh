import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDownRight,
  ArrowUpRight,
  Box,
  Building2,
  Cpu,
  Database,
  GitFork,
  Layers,
  Maximize2,
  Minimize2,
  Network,
  RotateCcw,
  Scan,
  Search,
  Server,
  Tag,
  User,
  X,
  Zap,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { formatAttribute, formatAttributeValue, formatEntityType } from '../memoryFormatters';
import {
  ComputedGraphLayout,
  GraphLayoutMode,
  NODE_HEIGHT,
  NODE_WIDTH,
  NodeBox,
  computeGraphBounds,
  computeGraphLayout,
  routeEdgesAndLabels,
  wrapNodeLabel,
} from './graphLayout';

export interface GraphNode {
  id: string;
  label: string;
  type: string;
  dependents: string[];
  in_cycle?: boolean;
}

export interface GraphEdge {
  from: string;
  to: string;
  relation: string;
  compatibility_note?: string | null;
  in_cycle?: boolean;
}

export interface MemoryItemMinimal {
  id: number;
  entity_name: string;
  attribute: string;
  value: string;
  status: string;
}

export interface EntityAliasInfo {
  canonical_name: string;
  type: string;
  aliases: string;
}

interface ViewTransform {
  x: number;
  y: number;
  scale: number;
}

const MIN_SCALE = 0.25;
const MAX_SCALE = 2.4;

function clampScale(s: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, s));
}

function getEntityIcon(type: string) {
  switch (type) {
    case 'server':
      return Server;
    case 'database':
      return Database;
    case 'cache':
      return Zap;
    case 'app':
    case 'service':
      return Layers;
    case 'device':
      return Cpu;
    case 'person':
      return User;
    case 'org':
      return Building2;
    default:
      return Box;
  }
}

function getAllReachable(
  startId: string,
  adjacency: Map<string, string[]>,
): string[] {
  const visited = new Set<string>();
  const queue: string[] = [...(adjacency.get(startId) || [])];
  while (queue.length > 0) {
    const cur = queue.shift()!;
    if (cur === startId || visited.has(cur)) continue;
    visited.add(cur);
    for (const nxt of adjacency.get(cur) || []) {
      if (!visited.has(nxt) && nxt !== startId) {
        queue.push(nxt);
      }
    }
  }
  return Array.from(visited).sort();
}

export function MemoryGraphCanvas({
  nodes,
  edges,
  memories,
  entities,
  selectedNode,
  onSelectNode,
  search,
  onSearchChange,
  zoom,
  onZoomChange,
  onResetView,
  onUpdateEntityType,
  isDark,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  memories: MemoryItemMinimal[];
  entities?: EntityAliasInfo[];
  selectedNode: string;
  onSelectNode: (id: string) => void;
  search: string;
  onSearchChange: (val: string) => void;
  zoom: number;
  onZoomChange: (val: number) => void;
  onResetView: () => void;
  onUpdateEntityType?: (entityName: string, nextType: string) => void;
  isDark: boolean;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const rootSectionRef = useRef<HTMLDivElement | null>(null);

  const [layoutMode, setLayoutMode] = useState<GraphLayoutMode>('hierarchical');
  const [showLabels, setShowLabels] = useState<boolean>(() => edges.length <= 28);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>({
    width: 900,
    height: 540,
  });
  const [transform, setTransform] = useState<ViewTransform>({ x: 0, y: 0, scale: 1 });
  const [dragOffsets, setDragOffsets] = useState<Record<string, { dx: number; dy: number }>>({});
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [hoveredEdgeKey, setHoveredEdgeKey] = useState<string | null>(null);
  const [tooltipPos, setTooltipPos] = useState<{ x: number; y: number } | null>(null);
  const [searchCursor, setSearchCursor] = useState(0);
  const [showMinimap, setShowMinimap] = useState(true);

  // Track pointer interactions for pan, node drag, and pinch-zoom
  const pointerStateRef = useRef<{
    mode: 'none' | 'pan' | 'drag-node';
    pointerId: number | null;
    nodeId: string | null;
    startClientX: number;
    startClientY: number;
    startTx: number;
    startTy: number;
    startNodeDx: number;
    startNodeDy: number;
    moved: boolean;
    activePointers: Map<number, { x: number; y: number }>;
    pinchStartDist: number | null;
    pinchStartScale: number;
  }>({
    mode: 'none',
    pointerId: null,
    nodeId: null,
    startClientX: 0,
    startClientY: 0,
    startTx: 0,
    startTy: 0,
    startNodeDx: 0,
    startNodeDy: 0,
    moved: false,
    activePointers: new Map(),
    pinchStartDist: null,
    pinchStartScale: 1,
  });

  // Base algorithmic layout (memoized — never recalculates on node click or hover)
  const baseLayout: ComputedGraphLayout = useMemo(
    () => computeGraphLayout(nodes, edges, layoutMode),
    [nodes, edges, layoutMode],
  );

  // Effective positions incorporating any manual node dragging
  const effectivePositions = useMemo(() => {
    const keys = Object.keys(dragOffsets);
    if (keys.length === 0) return baseLayout.positions;
    const next: Record<string, NodeBox> = {};
    for (const [id, box] of Object.entries(baseLayout.positions)) {
      const off = dragOffsets[id];
      next[id] = off ? { ...box, x: box.x + off.dx, y: box.y + off.dy } : box;
    }
    return next;
  }, [baseLayout.positions, dragOffsets]);

  const effectiveEdges = useMemo(() => {
    if (Object.keys(dragOffsets).length === 0) return baseLayout.routedEdges;
    const backKeys = new Set(
      baseLayout.routedEdges
        .filter((e) => e.isBackEdge)
        .map((e) => `${e.edge.from}->${e.edge.to}::${e.edge.relation}`),
    );
    return routeEdgesAndLabels(edges, effectivePositions, backKeys);
  }, [baseLayout.routedEdges, dragOffsets, edges, effectivePositions]);

  const effectiveBounds = useMemo(() => {
    if (Object.keys(dragOffsets).length === 0) return baseLayout.bounds;
    return computeGraphBounds(effectivePositions, effectiveEdges);
  }, [baseLayout.bounds, dragOffsets, effectivePositions, effectiveEdges]);

  // Measure viewport via ResizeObserver
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const update = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setViewportSize({ width: rect.width, height: rect.height });
      }
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [isFullscreen, selectedNode]);

  // Escape exits fullscreen cleanly
  useEffect(() => {
    if (!isFullscreen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setIsFullscreen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isFullscreen]);

  const lastEmittedZoomRef = useRef<number>(zoom);

  const emitZoom = useCallback(
    (scale: number) => {
      const rounded = Number(scale.toFixed(2));
      lastEmittedZoomRef.current = rounded;
      onZoomChange(rounded);
    },
    [onZoomChange],
  );

  // Fit graph inside viewport cleanly
  const fitToScreen = useCallback(
    (targetBounds = effectiveBounds, targetViewport = viewportSize) => {
      if (nodes.length === 0 || targetViewport.width <= 0 || targetViewport.height <= 0) return;
      const pad = 28;
      const availW = Math.max(120, targetViewport.width - pad * 2);
      const availH = Math.max(120, targetViewport.height - pad * 2);
      const rawScale = Math.min(
        availW / Math.max(1, targetBounds.width),
        availH / Math.max(1, targetBounds.height),
      );
      const nextScale = clampScale(Math.min(1.15, rawScale));
      const graphCenterX = (targetBounds.minX + targetBounds.maxX) / 2;
      const graphCenterY = (targetBounds.minY + targetBounds.maxY) / 2;
      const nextX = targetViewport.width / 2 - graphCenterX * nextScale;
      const nextY = targetViewport.height / 2 - graphCenterY * nextScale;
      setTransform({ x: nextX, y: nextY, scale: nextScale });
      emitZoom(nextScale);
    },
    [effectiveBounds, viewportSize, nodes.length, emitZoom],
  );

  // Auto-fit when nodes/layoutMode change or initial viewport mounts
  const lastAutoFitSignature = useRef<string>('');
  useEffect(() => {
    const sig = `${nodes.map((n) => n.id).join(',')}::${edges.length}::${layoutMode}`;
    if (nodes.length > 0 && viewportSize.width > 100 && lastAutoFitSignature.current !== sig) {
      lastAutoFitSignature.current = sig;
      fitToScreen(baseLayout.bounds, viewportSize);
    }
  }, [nodes, edges.length, layoutMode, viewportSize, baseLayout.bounds, fitToScreen]);

  // Sync external zoom changes cleanly only when triggered externally
  useEffect(() => {
    if (Math.abs(zoom - lastEmittedZoomRef.current) > 0.02 && viewportSize.width > 0) {
      lastEmittedZoomRef.current = zoom;
      const nextScale = clampScale(zoom);
      const cx = viewportSize.width / 2;
      const cy = viewportSize.height / 2;
      setTransform((prev) => {
        const ratio = nextScale / prev.scale;
        return {
          scale: nextScale,
          x: cx - (cx - prev.x) * ratio,
          y: cy - (cy - prev.y) * ratio,
        };
      });
    }
  }, [zoom, viewportSize.width, viewportSize.height]);

  const zoomAtPoint = useCallback(
    (nextScaleRaw: number, clientOffsetX: number, clientOffsetY: number) => {
      const nextScale = clampScale(nextScaleRaw);
      setTransform((prev) => {
        const ratio = nextScale / prev.scale;
        return {
          scale: nextScale,
          x: clientOffsetX - (clientOffsetX - prev.x) * ratio,
          y: clientOffsetY - (clientOffsetY - prev.y) * ratio,
        };
      });
      emitZoom(nextScale);
    },
    [emitZoom],
  );

  // Non-passive wheel zoom so page does not scroll while zooming graph
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const ox = e.clientX - rect.left;
      const oy = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      setTransform((prev) => {
        const nextScale = clampScale(prev.scale * factor);
        const ratio = nextScale / prev.scale;
        emitZoom(nextScale);
        return {
          scale: nextScale,
          x: ox - (ox - prev.x) * ratio,
          y: oy - (oy - prev.y) * ratio,
        };
      });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [emitZoom]);

  const focusOnNode = useCallback(
    (nodeId: string) => {
      const box = effectivePositions[nodeId];
      if (!box || viewportSize.width <= 0) return;
      const targetScale = Math.max(transform.scale, 0.95);
      setTransform({
        scale: targetScale,
        x: viewportSize.width / 2 - box.x * targetScale,
        y: viewportSize.height / 2 - box.y * targetScale,
      });
      emitZoom(targetScale);
    },
    [effectivePositions, viewportSize, transform.scale, emitZoom],
  );

  // Build fast adjacency maps for upstream/downstream analysis
  const { outgoingAdj, incomingAdj, nodeMap, aliasMap, memoriesByEntity } = useMemo(() => {
    const out = new Map<string, string[]>();
    const inc = new Map<string, string[]>();
    for (const n of nodes) {
      out.set(n.id, []);
      inc.set(n.id, []);
    }
    for (const e of edges) {
      if (out.has(e.from)) out.get(e.from)!.push(e.to);
      if (inc.has(e.to)) inc.get(e.to)!.push(e.from);
    }
    const nm = new Map(nodes.map((n) => [n.id, n]));
    const am = new Map((entities || []).map((ent) => [ent.canonical_name, ent.aliases]));
    const memMap = new Map<string, MemoryItemMinimal[]>();
    for (const m of memories) {
      if (m.status !== 'current') continue;
      if (!memMap.has(m.entity_name)) memMap.set(m.entity_name, []);
      memMap.get(m.entity_name)!.push(m);
    }
    return {
      outgoingAdj: out,
      incomingAdj: inc,
      nodeMap: nm,
      aliasMap: am,
      memoriesByEntity: memMap,
    };
  }, [nodes, edges, entities, memories]);

  // Search matching (highlights matches without removing context)
  const searchMatchedIds = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return new Set<string>();
    const matches = new Set<string>();
    for (const n of nodes) {
      const aliases = aliasMap.get(n.id) || '';
      if (
        n.label.toLowerCase().includes(q) ||
        n.type.toLowerCase().includes(q) ||
        aliases.toLowerCase().includes(q)
      ) {
        matches.add(n.id);
      }
    }
    return matches;
  }, [nodes, search, aliasMap]);

  const searchMatchedList = useMemo(
    () => nodes.filter((n) => searchMatchedIds.has(n.id)),
    [nodes, searchMatchedIds],
  );

  // Selected entity upstream & downstream relationship exploration
  const selectedObj = useMemo(
    () => (selectedNode ? nodeMap.get(selectedNode) || null : null),
    [nodeMap, selectedNode],
  );

  const selectionContext = useMemo(() => {
    if (!selectedObj) {
      return {
        directUpstream: [] as string[],
        allUpstream: new Set<string>(),
        directDownstream: [] as string[],
        allDownstream: new Set<string>(),
        directEdgesOut: [] as GraphEdge[],
        directEdgesIn: [] as GraphEdge[],
        connectedCount: 0,
      };
    }

    // Direct upstream = nodes that `selectedObj` depends on (edges: selectedObj -> target)
    const directEdgesOut = edges.filter((e) => e.from === selectedObj.id);
    const directUpstream = Array.from(new Set(directEdgesOut.map((e) => e.to))).sort();
    const allUpstream = new Set(getAllReachable(selectedObj.id, outgoingAdj));

    // Direct downstream = nodes that depend on `selectedObj` (edges: source -> selectedObj)
    const directEdgesIn = edges.filter((e) => e.to === selectedObj.id);
    const directDownstream = Array.from(new Set(directEdgesIn.map((e) => e.from))).sort();
    // Reuse backend NetworkX `dependents` as primary source of transitive downstream impact
    const allDownstream = new Set<string>(
      selectedObj.dependents.length > 0
        ? selectedObj.dependents
        : getAllReachable(selectedObj.id, incomingAdj),
    );
    directDownstream.forEach((d) => allDownstream.add(d));

    const union = new Set([...allUpstream, ...allDownstream]);
    return {
      directUpstream,
      allUpstream,
      directDownstream,
      allDownstream,
      directEdgesOut,
      directEdgesIn,
      connectedCount: union.size,
    };
  }, [selectedObj, edges, outgoingAdj, incomingAdj]);

  // Pointer handlers on SVG canvas
  function handleCanvasPointerDown(e: React.PointerEvent<SVGSVGElement>) {
    const ps = pointerStateRef.current;
    ps.activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    if (ps.activePointers.size === 2) {
      const pts = Array.from(ps.activePointers.values());
      ps.pinchStartDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      ps.pinchStartScale = transform.scale;
      ps.mode = 'none';
      return;
    }

    if (e.button !== 0 && e.pointerType === 'mouse') return;
    ps.mode = 'pan';
    ps.pointerId = e.pointerId;
    ps.nodeId = null;
    ps.startClientX = e.clientX;
    ps.startClientY = e.clientY;
    ps.startTx = transform.x;
    ps.startTy = transform.y;
    ps.moved = false;
    e.currentTarget.setPointerCapture(e.pointerId);
  }

  function handleNodePointerDown(e: React.PointerEvent<SVGGElement>, nodeId: string) {
    e.stopPropagation();
    if (e.button !== 0 && e.pointerType === 'mouse') return;
    const ps = pointerStateRef.current;
    const off = dragOffsets[nodeId] || { dx: 0, dy: 0 };
    ps.mode = 'drag-node';
    ps.pointerId = e.pointerId;
    ps.nodeId = nodeId;
    ps.startClientX = e.clientX;
    ps.startClientY = e.clientY;
    ps.startNodeDx = off.dx;
    ps.startNodeDy = off.dy;
    ps.moved = false;
    e.currentTarget.setPointerCapture(e.pointerId);
  }

  function handlePointerMove(e: React.PointerEvent<SVGSVGElement>) {
    const ps = pointerStateRef.current;
    if (ps.activePointers.has(e.pointerId)) {
      ps.activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    }

    // Pinch-to-zoom on touch screens
    if (ps.activePointers.size === 2 && ps.pinchStartDist) {
      const pts = Array.from(ps.activePointers.values());
      const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      const midX = (pts[0].x + pts[1].x) / 2;
      const midY = (pts[0].y + pts[1].y) / 2;
      const rect = containerRef.current?.getBoundingClientRect();
      if (rect && ps.pinchStartDist > 0) {
        const nextScale = clampScale(ps.pinchStartScale * (dist / ps.pinchStartDist));
        zoomAtPoint(nextScale, midX - rect.left, midY - rect.top);
      }
      return;
    }

    if (ps.pointerId !== e.pointerId) return;
    const dx = e.clientX - ps.startClientX;
    const dy = e.clientY - ps.startClientY;
    if (Math.hypot(dx, dy) > 4) {
      ps.moved = true;
    }

    if (ps.mode === 'pan') {
      setTransform((prev) => ({
        ...prev,
        x: ps.startTx + dx,
        y: ps.startTy + dy,
      }));
    } else if (ps.mode === 'drag-node' && ps.nodeId) {
      const nodeId = ps.nodeId;
      const worldDx = dx / transform.scale;
      const worldDy = dy / transform.scale;
      setDragOffsets((prev) => ({
        ...prev,
        [nodeId]: {
          dx: ps.startNodeDx + worldDx,
          dy: ps.startNodeDy + worldDy,
        },
      }));
    }
  }

  function handlePointerUp(e: React.PointerEvent<SVGSVGElement>) {
    const ps = pointerStateRef.current;
    ps.activePointers.delete(e.pointerId);
    if (ps.activePointers.size < 2) {
      ps.pinchStartDist = null;
    }
    if (ps.pointerId === e.pointerId) {
      if (ps.mode === 'drag-node' && !ps.moved && ps.nodeId) {
        const clickedId = ps.nodeId;
        onSelectNode(selectedNode === clickedId ? '' : clickedId);
      } else if (ps.mode === 'pan' && !ps.moved) {
        // Clicking empty canvas deselects
        if (selectedNode) onSelectNode('');
      }
      ps.mode = 'none';
      ps.pointerId = null;
      ps.nodeId = null;
      try {
        if (e.currentTarget.hasPointerCapture(e.pointerId)) {
          e.currentTarget.releasePointerCapture(e.pointerId);
        }
      } catch {
        // ignore release errors
      }
    }
  }

  function handleResetLayout() {
    setDragOffsets({});
    onResetView();
    requestAnimationFrame(() => {
      fitToScreen(baseLayout.bounds, viewportSize);
    });
  }

  function handleSearchKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'Enter' && searchMatchedList.length > 0) {
      e.preventDefault();
      const idx = searchCursor % searchMatchedList.length;
      const target = searchMatchedList[idx];
      onSelectNode(target.id);
      focusOnNode(target.id);
      setSearchCursor((idx + 1) % searchMatchedList.length);
    }
  }

  // Palette derived cleanly from MemoryMesh light/dark themes
  const canvasGridColor = isDark ? 'rgba(148, 163, 184, 0.08)' : 'rgba(15, 23, 42, 0.06)';
  const edgeDefault = isDark ? '#64748b' : '#64748b';
  const edgeUpstream = isDark ? '#2dd4bf' : '#0d9488';
  const edgeDownstream = isDark ? '#fbbf24' : '#d97706';
  const labelBg = isDark ? '#0b1220' : '#ffffff';
  const labelBorder = isDark ? '#334155' : '#cbd5e1';
  const labelText = isDark ? '#cbd5e1' : '#334155';

  const hoveredNode = hoveredNodeId ? nodeMap.get(hoveredNodeId) || null : null;
  const hoveredEdge = hoveredEdgeKey
    ? effectiveEdges.find((e) => e.key === hoveredEdgeKey) || null
    : null;

  // Minimap coordinate mapping
  const minimapWidth = 152;
  const minimapHeight = 98;
  const minimapScale = Math.min(
    (minimapWidth - 12) / Math.max(1, effectiveBounds.width),
    (minimapHeight - 12) / Math.max(1, effectiveBounds.height),
  );

  const wrapperClass = isFullscreen
    ? 'fixed inset-0 z-50 bg-white dark:bg-[#090d16] p-4 sm:p-6 flex flex-col gap-3'
    : 'space-y-4';

  const graphHeightClass = isFullscreen ? 'flex-1 min-h-[420px]' : 'h-[520px] sm:h-[580px]';

  return (
    <div ref={rootSectionRef} className={wrapperClass}>
      {/* Header & Interactive Toolbar */}
      <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
            Memory & Dependency Graph
          </h1>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 tabular-nums">
            {nodes.length} {nodes.length === 1 ? 'entity' : 'entities'} · {edges.length}{' '}
            {edges.length === 1 ? 'dependency' : 'dependencies'}
            {baseLayout.hasCycles ? ' · Cycle-safe layering active' : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Search Entities */}
          <div className="relative">
            <Search
              className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5 pointer-events-none"
              strokeWidth={1.75}
            />
            <input
              type="text"
              value={search}
              onChange={(e) => {
                onSearchChange(e.target.value);
                setSearchCursor(0);
              }}
              onKeyDown={handleSearchKeyDown}
              placeholder="Search entities..."
              aria-label="Search entities in graph"
              className="pl-8 pr-14 py-1.5 w-44 sm:w-52 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
            />
            {search.trim() && (
              <div className="absolute right-1.5 top-1.5 flex items-center gap-1">
                <span className="text-[10px] font-mono tabular-nums text-slate-500 dark:text-slate-400">
                  {searchMatchedList.length}
                </span>
                <button
                  type="button"
                  onClick={() => onSearchChange('')}
                  aria-label="Clear entity search"
                  className="p-0.5 rounded text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                >
                  <X className="w-3 h-3" />
                </button>
              </div>
            )}
          </div>

          {/* Layout Selector */}
          <div
            role="group"
            aria-label="Graph layout mode"
            className="inline-flex items-center p-0.5 bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg"
          >
            <button
              type="button"
              onClick={() => {
                setLayoutMode('hierarchical');
                setDragOffsets({});
              }}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium rounded-md whitespace-nowrap shrink-0 transition-colors ${
                layoutMode === 'hierarchical'
                  ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
              }`}
            >
              <GitFork className="w-3.5 h-3.5" strokeWidth={1.75} />
              <span>Hierarchical</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setLayoutMode('force');
                setDragOffsets({});
              }}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium rounded-md whitespace-nowrap shrink-0 transition-colors ${
                layoutMode === 'force'
                  ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 shadow-xs'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
              }`}
            >
              <Network className="w-3.5 h-3.5" strokeWidth={1.75} />
              <span>Force</span>
            </button>
          </div>

          {/* Relationship Labels Toggle */}
          <button
            type="button"
            onClick={() => setShowLabels((v) => !v)}
            aria-pressed={showLabels}
            className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium border rounded-lg whitespace-nowrap shrink-0 transition-colors ${
              showLabels
                ? 'bg-blue-50 dark:bg-blue-950/60 border-blue-200 dark:border-blue-800 text-blue-700 dark:text-blue-300'
                : 'bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800'
            }`}
            title="Show or hide edge relationship labels"
          >
            <Tag className="w-3.5 h-3.5" strokeWidth={1.75} />
            <span>Labels</span>
          </button>

          {/* Zoom + Fit Controls */}
          <div className="inline-flex items-center border border-slate-200 dark:border-slate-700 rounded-lg bg-white dark:bg-slate-900 overflow-hidden">
            <button
              type="button"
              onClick={() =>
                zoomAtPoint(transform.scale - 0.18, viewportSize.width / 2, viewportSize.height / 2)
              }
              className="p-1.5 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 transition-colors"
              title="Zoom out"
              aria-label="Zoom out graph"
            >
              <ZoomOut className="w-4 h-4" strokeWidth={1.75} />
            </button>
            <span className="px-2 text-xs font-mono tabular-nums text-slate-600 dark:text-slate-300 border-x border-slate-200 dark:border-slate-700 min-w-[46px] text-center">
              {Math.round(transform.scale * 100)}%
            </span>
            <button
              type="button"
              onClick={() =>
                zoomAtPoint(transform.scale + 0.18, viewportSize.width / 2, viewportSize.height / 2)
              }
              className="p-1.5 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 transition-colors"
              title="Zoom in"
              aria-label="Zoom in graph"
            >
              <ZoomIn className="w-4 h-4" strokeWidth={1.75} />
            </button>
          </div>

          <button
            type="button"
            onClick={() => fitToScreen(effectiveBounds, viewportSize)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-300 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0 transition-colors"
            title="Fit entire graph into view"
          >
            <Scan className="w-3.5 h-3.5" strokeWidth={1.75} />
            <span>Fit</span>
          </button>

          <button
            type="button"
            onClick={handleResetLayout}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-300 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0 transition-colors"
            title="Restore default layout arrangement"
          >
            <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.75} />
            <span>Reset</span>
          </button>

          <button
            type="button"
            onClick={() => setIsFullscreen((f) => !f)}
            aria-label={isFullscreen ? 'Exit fullscreen' : 'Open graph in fullscreen'}
            title={isFullscreen ? 'Exit fullscreen (Esc)' : 'Fullscreen mode'}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-300 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0 transition-colors"
          >
            {isFullscreen ? (
              <>
                <Minimize2 className="w-3.5 h-3.5" strokeWidth={1.75} />
                <span>Exit</span>
              </>
            ) : (
              <>
                <Maximize2 className="w-3.5 h-3.5" strokeWidth={1.75} />
                <span className="hidden sm:inline">Fullscreen</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Concise Legend & Direction Guide */}
      <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-slate-600 dark:text-slate-400 shrink-0">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-xs border-2 border-blue-600 dark:border-blue-400 bg-blue-500/20 inline-block" />
            Selected Entity
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-xs border-2 border-teal-600 dark:border-teal-400 bg-teal-500/20 inline-block" />
            Upstream Dependency (depends on)
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-xs border-2 border-amber-600 dark:border-amber-400 bg-amber-500/20 inline-block" />
            Downstream Dependent (impacted)
          </span>
          {search.trim() && (
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-xs border-2 border-sky-500 inline-block" />
              Search Match
            </span>
          )}
        </div>
        <div className="text-[11px] text-slate-500 dark:text-slate-400">
          {layoutMode === 'hierarchical'
            ? 'Upstream dependencies positioned above dependents · Arrow points from dependent → dependency'
            : 'Force-directed clustering with automatic collision avoidance · Drag canvas or nodes to inspect'}
        </div>
      </div>

      {nodes.length === 0 ? (
        <div className="py-16 text-center text-sm text-slate-500 dark:text-slate-400 border border-dashed border-slate-200 dark:border-slate-800 rounded-xl">
          No graph entities available yet. Populate sample memories or ingest facts to build the dependency map.
        </div>
      ) : (
        <div
          className={`flex flex-col lg:flex-row gap-4 ${
            isFullscreen ? 'flex-1 min-h-0' : ''
          }`}
        >
          {/* Main Interactive SVG Viewport (Zero Browser Scrollbars) */}
          <div
            ref={containerRef}
            className={`relative flex-1 min-w-0 ${graphHeightClass} border border-slate-200 dark:border-slate-800 rounded-xl bg-slate-50 dark:bg-[#070b14] overflow-hidden select-none touch-none`}
          >
            <svg
              width="100%"
              height="100%"
              onPointerDown={handleCanvasPointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              onPointerCancel={handlePointerUp}
              className="w-full h-full cursor-grab active:cursor-grabbing block"
              role="img"
              aria-label="Interactive MemoryMesh entity dependency graph"
            >
              <defs>
                <pattern
                  id="mm-dot-grid"
                  width="28"
                  height="28"
                  patternUnits="userSpaceOnUse"
                  patternTransform={`translate(${transform.x % 28} ${transform.y % 28})`}
                >
                  <circle cx="1.5" cy="1.5" r="1" fill={canvasGridColor} />
                </pattern>

                <marker
                  id="mm-arrow-default"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="7"
                  markerHeight="7"
                  orient="auto"
                >
                  <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill={edgeDefault} />
                </marker>
                <marker
                  id="mm-arrow-upstream"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="7.5"
                  markerHeight="7.5"
                  orient="auto"
                >
                  <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill={edgeUpstream} />
                </marker>
                <marker
                  id="mm-arrow-downstream"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="7.5"
                  markerHeight="7.5"
                  orient="auto"
                >
                  <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill={edgeDownstream} />
                </marker>
                <marker
                  id="mm-arrow-dim"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="6.5"
                  markerHeight="6.5"
                  orient="auto"
                >
                  <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill={edgeDefault} opacity="0.25" />
                </marker>
              </defs>

              <rect width="100%" height="100%" fill="url(#mm-dot-grid)" />

              <g transform={`translate(${transform.x}, ${transform.y}) scale(${transform.scale})`}>
                {/* Standalone entities section caption when both connected & isolated exist in hierarchical mode */}
                {layoutMode === 'hierarchical' &&
                  (() => {
                    const boxes = Object.values(effectivePositions);
                    const connected = boxes.filter((b) => !b.isolated);
                    const isolated = boxes.filter((b) => b.isolated);
                    if (connected.length === 0 || isolated.length === 0) return null;
                    const minIsoY = Math.min(...isolated.map((b) => b.y - b.height / 2));
                    const minIsoX = Math.min(...isolated.map((b) => b.x - b.width / 2));
                    const maxIsoX = Math.max(...isolated.map((b) => b.x + b.width / 2));
                    const lineY = minIsoY - 42;
                    return (
                      <g pointerEvents="none">
                        <line
                          x1={minIsoX}
                          y1={lineY}
                          x2={maxIsoX}
                          y2={lineY}
                          stroke={isDark ? '#1e293b' : '#e2e8f0'}
                          strokeDasharray="6 6"
                          strokeWidth={1.2}
                        />
                        <text
                          x={(minIsoX + maxIsoX) / 2}
                          y={lineY - 10}
                          textAnchor="middle"
                          fontSize="11"
                          fontWeight="500"
                          fill={isDark ? '#64748b' : '#94a3b8'}
                        >
                          Standalone Entities (no dependency links)
                        </text>
                      </g>
                    );
                  })()}

                {/* 1. Edges */}
                {effectiveEdges.map((re) => {
                  const isEdgeHovered = hoveredEdgeKey === re.key;
                  const isOutFromSelected = selectedObj && re.edge.from === selectedObj.id;
                  const isInToSelected = selectedObj && re.edge.to === selectedObj.id;
                  const isInUpstreamChain =
                    selectedObj &&
                    (isOutFromSelected ||
                      (selectionContext.allUpstream.has(re.edge.from) &&
                        selectionContext.allUpstream.has(re.edge.to)));
                  const isInDownstreamChain =
                    selectedObj &&
                    (isInToSelected ||
                      (selectionContext.allDownstream.has(re.edge.from) &&
                        selectionContext.allDownstream.has(re.edge.to)));

                  const isRelatedToSelected = Boolean(isInUpstreamChain || isInDownstreamChain);
                  const isDimmed = Boolean(selectedObj && !isRelatedToSelected && !isEdgeHovered);

                  const stroke = isInUpstreamChain
                    ? edgeUpstream
                    : isInDownstreamChain
                      ? edgeDownstream
                      : isEdgeHovered
                        ? isDark
                          ? '#93c5fd'
                          : '#2563eb'
                        : edgeDefault;

                  const markerId = isDimmed
                    ? 'url(#mm-arrow-dim)'
                    : isInUpstreamChain
                      ? 'url(#mm-arrow-upstream)'
                      : isInDownstreamChain
                        ? 'url(#mm-arrow-downstream)'
                        : 'url(#mm-arrow-default)';

                  const strokeWidth = isEdgeHovered || isOutFromSelected || isInToSelected ? 2.2 : 1.5;

                  return (
                    <g
                      key={re.key}
                      style={{ opacity: isDimmed ? 0.2 : 1 }}
                      onPointerEnter={(ev) => {
                        setHoveredEdgeKey(re.key);
                        const rect = containerRef.current?.getBoundingClientRect();
                        if (rect) {
                          setTooltipPos({ x: ev.clientX - rect.left, y: ev.clientY - rect.top });
                        }
                      }}
                      onPointerLeave={() => {
                        setHoveredEdgeKey(null);
                        setTooltipPos(null);
                      }}
                    >
                      {/* Invisible wider hit target for easy hover */}
                      <path d={re.path} fill="none" stroke="transparent" strokeWidth={14} />
                      <path
                        d={re.path}
                        fill="none"
                        stroke={stroke}
                        strokeWidth={strokeWidth}
                        strokeDasharray={re.isBackEdge ? '5 4' : undefined}
                        markerEnd={markerId}
                      />
                    </g>
                  );
                })}

                {/* 2. Nodes (rendered above edges so lines never obscure entity text) */}
                {nodes.map((node) => {
                  const box = effectivePositions[node.id];
                  if (!box) return null;

                  const isSelected = node.id === selectedNode;
                  const isUpstream = Boolean(
                    selectedObj && selectionContext.allUpstream.has(node.id),
                  );
                  const isDownstream = Boolean(
                    selectedObj && selectionContext.allDownstream.has(node.id),
                  );
                  const isSearchMatch = searchMatchedIds.has(node.id);
                  const isHovered = hoveredNodeId === node.id;

                  const isRelated = isSelected || isUpstream || isDownstream;
                  const isDimmed = Boolean(
                    (selectedObj && !isRelated && !isHovered && !isSearchMatch) ||
                      (search.trim() && searchMatchedIds.size > 0 && !isSearchMatch && !selectedObj && !isHovered),
                  );

                  const upCount = outgoingAdj.get(node.id)?.length || 0;
                  const downCount = incomingAdj.get(node.id)?.length || 0;
                  const lines = wrapNodeLabel(node.label, 21, 2);
                  const Icon = getEntityIcon(node.type);

                  const cardBg = isSelected
                    ? isDark
                      ? '#13233f'
                      : '#eff6ff'
                    : isUpstream
                      ? isDark
                        ? '#0b2526'
                        : '#f0fdfa'
                      : isDownstream
                        ? isDark
                          ? '#261b08'
                          : '#fffbeb'
                        : isDark
                          ? '#0f172a'
                          : '#ffffff';

                  const cardBorder = isSelected
                    ? isDark
                      ? '#60a5fa'
                      : '#2563eb'
                    : isUpstream
                      ? isDark
                        ? '#2dd4bf'
                        : '#0d9488'
                      : isDownstream
                        ? isDark
                          ? '#fbbf24'
                          : '#d97706'
                        : isHovered
                          ? isDark
                            ? '#60a5fa'
                            : '#3b82f6'
                          : isDark
                            ? '#334155'
                            : '#cbd5e1';

                  const borderWidth = isSelected ? 2.25 : isUpstream || isDownstream || isHovered ? 1.8 : 1.25;
                  const cornerRadius =
                    node.type === 'person' || node.type === 'org' || node.type === 'other' ? 16 : 10;

                  const xLeft = box.x - box.width / 2;
                  const yTop = box.y - box.height / 2;

                  return (
                    <g
                      key={node.id}
                      transform={`translate(${xLeft}, ${yTop})`}
                      style={{ opacity: isDimmed ? 0.24 : 1 }}
                      onPointerDown={(ev) => handleNodePointerDown(ev, node.id)}
                      onPointerEnter={(ev) => {
                        setHoveredNodeId(node.id);
                        const rect = containerRef.current?.getBoundingClientRect();
                        if (rect) {
                          setTooltipPos({ x: ev.clientX - rect.left, y: ev.clientY - rect.top });
                        }
                      }}
                      onPointerLeave={() => {
                        setHoveredNodeId(null);
                        setTooltipPos(null);
                      }}
                      onKeyDown={(ev) => {
                        if (ev.key === 'Enter' || ev.key === ' ') {
                          ev.preventDefault();
                          onSelectNode(selectedNode === node.id ? '' : node.id);
                        }
                      }}
                      className="cursor-pointer"
                      role="button"
                      tabIndex={0}
                      aria-label={`${node.label}, ${formatEntityType(node.type)}`}
                    >
                      <title>
                        {`${node.label} (${formatEntityType(node.type)}) — ${upCount} upstream, ${downCount} direct downstream`}
                      </title>

                      {/* Search highlight halo */}
                      {isSearchMatch && (
                        <rect
                          x={-5}
                          y={-5}
                          width={box.width + 10}
                          height={box.height + 10}
                          rx={cornerRadius + 3}
                          fill="none"
                          stroke={isDark ? '#38bdf8' : '#0284c7'}
                          strokeWidth={2}
                        />
                      )}

                      {/* Main Node Card */}
                      <rect
                        width={box.width}
                        height={box.height}
                        rx={cornerRadius}
                        fill={cardBg}
                        stroke={cardBorder}
                        strokeWidth={borderWidth}
                      />

                      {/* Cycle badge on nodes participating in dependency cycles */}
                      {node.in_cycle && (
                        <g transform={`translate(${box.width - 48}, -8)`} pointerEvents="none">
                          <rect
                            width={40}
                            height={15}
                            rx={4}
                            fill={isDark ? '#451a03' : '#fef3c7'}
                            stroke={isDark ? '#f59e0b' : '#d97706'}
                            strokeWidth={1}
                          />
                          <text
                            x={20}
                            y={10.5}
                            textAnchor="middle"
                            fontSize="9"
                            fontWeight="600"
                            fill={isDark ? '#fcd34d' : '#b45309'}
                          >
                            cycle
                          </text>
                        </g>
                      )}

                      {/* Top metadata row inside node */}
                      <g transform="translate(12, 11)" pointerEvents="none">
                        <g
                          transform="translate(0, 1)"
                          color={
                            isSelected
                              ? isDark
                                ? '#60a5fa'
                                : '#2563eb'
                              : isUpstream
                                ? isDark
                                  ? '#2dd4bf'
                                  : '#0d9488'
                                : isDownstream
                                  ? isDark
                                    ? '#fbbf24'
                                    : '#d97706'
                                  : isDark
                                    ? '#94a3b8'
                                    : '#64748b'
                          }
                        >
                          <Icon width={12} height={12} strokeWidth={2} />
                        </g>
                        <text
                          x={17}
                          y={10.5}
                          fontSize="10"
                          fontWeight="500"
                          fill={isDark ? '#94a3b8' : '#64748b'}
                        >
                          {formatEntityType(node.type)}
                        </text>
                        {(upCount > 0 || downCount > 0) && (
                          <text
                            x={box.width - 24}
                            y={10.5}
                            textAnchor="end"
                            fontSize="10"
                            fontFamily='"JetBrains Mono", monospace'
                            fill={isDark ? '#94a3b8' : '#64748b'}
                          >
                            {upCount > 0 ? `${upCount}↑` : ''}
                            {upCount > 0 && downCount > 0 ? ' · ' : ''}
                            {downCount > 0 ? `${downCount}↓` : ''}
                          </text>
                        )}
                      </g>

                      {/* Wrapped Entity Name */}
                      <text
                        x={12}
                        y={lines.length === 1 ? 44 : 38}
                        fontSize="12.5"
                        fontWeight="600"
                        fill={isDark ? '#f1f5f9' : '#0f172a'}
                        pointerEvents="none"
                      >
                        {lines.map((line, i) => (
                          <tspan key={i} x={12} dy={i === 0 ? 0 : 14}>
                            {line}
                          </tspan>
                        ))}
                      </text>
                    </g>
                  );
                })}

                {/* 3. Relationship Labels (rendered in top layer along non-overlapping segments) */}
                {effectiveEdges.map((re) => {
                  const isEdgeHovered = hoveredEdgeKey === re.key;
                  const isConnectedToSelected = Boolean(
                    selectedObj &&
                      (re.edge.from === selectedObj.id ||
                        re.edge.to === selectedObj.id ||
                        (selectionContext.allUpstream.has(re.edge.from) &&
                          selectionContext.allUpstream.has(re.edge.to)) ||
                        (selectionContext.allDownstream.has(re.edge.from) &&
                          selectionContext.allDownstream.has(re.edge.to))),
                  );

                  const shouldRenderLabel = showLabels || isEdgeHovered || isConnectedToSelected;
                  if (!shouldRenderLabel) return null;

                  const isDimmed = Boolean(selectedObj && !isConnectedToSelected && !isEdgeHovered);
                  if (isDimmed) return null;

                  const isUpstreamEdge = Boolean(
                    selectedObj &&
                      (re.edge.from === selectedObj.id ||
                        (selectionContext.allUpstream.has(re.edge.from) &&
                          selectionContext.allUpstream.has(re.edge.to))),
                  );
                  const isDownstreamEdge = Boolean(
                    selectedObj &&
                      (re.edge.to === selectedObj.id ||
                        (selectionContext.allDownstream.has(re.edge.from) &&
                          selectionContext.allDownstream.has(re.edge.to))),
                  );

                  const activeStroke = isUpstreamEdge
                    ? edgeUpstream
                    : isDownstreamEdge
                      ? edgeDownstream
                      : isEdgeHovered
                        ? isDark
                          ? '#60a5fa'
                          : '#2563eb'
                        : labelBorder;

                  const activeTextColor = isUpstreamEdge
                    ? isDark
                      ? '#5eead4'
                      : '#0f766e'
                    : isDownstreamEdge
                      ? isDark
                        ? '#fcd34d'
                        : '#b45309'
                      : labelText;

                  return (
                    <g
                      key={`lbl-${re.key}`}
                      transform={`translate(${re.labelX}, ${re.labelY})`}
                      pointerEvents="none"
                    >
                      <rect
                        x={-re.labelWidth / 2}
                        y={-re.labelHeight / 2}
                        width={re.labelWidth}
                        height={re.labelHeight}
                        rx={4}
                        fill={labelBg}
                        stroke={activeStroke}
                        strokeWidth={1}
                      />
                      <text
                        x={0}
                        y={3.5}
                        textAnchor="middle"
                        fontSize="10"
                        fontFamily='"JetBrains Mono", monospace'
                        fontWeight="500"
                        fill={activeTextColor}
                      >
                        {re.labelText}
                      </text>
                    </g>
                  );
                })}
              </g>
            </svg>

            {/* Hover Tooltip for Full Names & Edge Compatibility Notes */}
            {(hoveredNode || hoveredEdge) && tooltipPos && (
              <div
                style={{
                  left: Math.min(tooltipPos.x + 14, Math.max(12, viewportSize.width - 250)),
                  top: Math.min(tooltipPos.y + 14, Math.max(12, viewportSize.height - 96)),
                }}
                className="pointer-events-none absolute z-20 max-w-[240px] rounded-lg border border-slate-200 dark:border-slate-700 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xs px-3 py-2 text-xs shadow-md space-y-1"
              >
                {hoveredNode ? (
                  <>
                    <div className="font-semibold text-slate-900 dark:text-slate-100 break-words">
                      {hoveredNode.label}
                    </div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                      {formatEntityType(hoveredNode.type)} · {outgoingAdj.get(hoveredNode.id)?.length || 0} upstream ·{' '}
                      {hoveredNode.dependents.length} impacted
                    </div>
                    {(memoriesByEntity.get(hoveredNode.id) || []).slice(0, 2).map((m) => (
                      <div
                        key={m.id}
                        className="text-[11px] text-slate-600 dark:text-slate-300 truncate"
                      >
                        {formatAttribute(m.attribute)}: {formatAttributeValue(m.attribute, m.value)}
                      </div>
                    ))}
                  </>
                ) : hoveredEdge ? (
                  <>
                    <div className="font-semibold text-slate-900 dark:text-slate-100">
                      {hoveredEdge.edge.from} → {hoveredEdge.edge.to}
                    </div>
                    <div className="text-[11px] font-mono text-blue-600 dark:text-blue-400">
                      {hoveredEdge.labelText}
                    </div>
                    {hoveredEdge.edge.compatibility_note && (
                      <div className="text-[11px] text-amber-700 dark:text-amber-300">
                        Constraint: {hoveredEdge.edge.compatibility_note}
                      </div>
                    )}
                  </>
                ) : null}
              </div>
            )}

            {/* Compact Minimap for Larger Graphs */}
            {nodes.length >= 6 &&
              (showMinimap ? (
                <div className="hidden sm:block absolute bottom-3 right-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-white/90 dark:bg-slate-900/90 backdrop-blur-xs p-1.5 shadow-sm">
                  <div className="flex items-center justify-between px-1 pb-1 text-[10px] font-medium text-slate-500 dark:text-slate-400">
                    <span>Overview</span>
                    <button
                      type="button"
                      onClick={() => setShowMinimap(false)}
                      className="hover:text-slate-800 dark:hover:text-slate-200"
                      aria-label="Hide minimap"
                    >
                      <X className="w-2.5 h-2.5" />
                    </button>
                  </div>
                  <svg
                    width={minimapWidth}
                    height={minimapHeight}
                    className="rounded bg-slate-50 dark:bg-slate-950 cursor-pointer block"
                    onClick={(ev) => {
                      const rect = ev.currentTarget.getBoundingClientRect();
                      const mx = ev.clientX - rect.left - 6;
                      const my = ev.clientY - rect.top - 6;
                      const worldX = effectiveBounds.minX + mx / minimapScale;
                      const worldY = effectiveBounds.minY + my / minimapScale;
                      setTransform((prev) => ({
                        ...prev,
                        x: viewportSize.width / 2 - worldX * prev.scale,
                        y: viewportSize.height / 2 - worldY * prev.scale,
                      }));
                    }}
                  >
                    {Object.values(effectivePositions).map((box) => {
                      const rx = 6 + (box.x - box.width / 2 - effectiveBounds.minX) * minimapScale;
                      const ry = 6 + (box.y - box.height / 2 - effectiveBounds.minY) * minimapScale;
                      const rw = Math.max(4, box.width * minimapScale);
                      const rh = Math.max(3, box.height * minimapScale);
                      const active = box.id === selectedNode;
                      return (
                        <rect
                          key={box.id}
                          x={rx}
                          y={ry}
                          width={rw}
                          height={rh}
                          rx={1}
                          fill={active ? '#2563eb' : isDark ? '#475569' : '#94a3b8'}
                        />
                      );
                    })}
                    {/* Viewport Frame */}
                    <rect
                      x={Math.max(
                        0,
                        6 + (-transform.x / transform.scale - effectiveBounds.minX) * minimapScale,
                      )}
                      y={Math.max(
                        0,
                        6 + (-transform.y / transform.scale - effectiveBounds.minY) * minimapScale,
                      )}
                      width={Math.min(
                        minimapWidth,
                        (viewportSize.width / transform.scale) * minimapScale,
                      )}
                      height={Math.min(
                        minimapHeight,
                        (viewportSize.height / transform.scale) * minimapScale,
                      )}
                      fill="none"
                      stroke="#3b82f6"
                      strokeWidth={1.2}
                    />
                  </svg>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setShowMinimap(true)}
                  className="hidden sm:inline-flex items-center gap-1 absolute bottom-3 right-3 px-2.5 py-1 text-[11px] font-medium rounded-md border border-slate-200 dark:border-slate-700 bg-white/90 dark:bg-slate-900/90 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 shadow-xs"
                >
                  Overview Map
                </button>
              ))}
          </div>

          {/* Entity Details & Dependency Exploration Panel (slides open when a node is selected) */}
          {selectedObj && (
            <aside
              aria-label="Selected entity details"
              className={`w-full lg:w-[360px] shrink-0 border border-slate-200 dark:border-slate-800 rounded-xl bg-white dark:bg-slate-900 p-5 space-y-4 overflow-y-auto ${
                isFullscreen ? 'max-h-[42vh] lg:max-h-full' : 'lg:max-h-[580px]'
              }`}
            >
              {/* Panel Header with Close Button */}
              <div className="flex items-start justify-between gap-3 border-b border-slate-100 dark:border-slate-800 pb-3.5">
                <div className="min-w-0 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
                    <span>{formatEntityType(selectedObj.type)}</span>
                    {selectedObj.in_cycle && (
                      <span className="px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800/70 text-[10px] font-semibold">
                        cycle
                      </span>
                    )}
                    {aliasMap.get(selectedObj.id)
                      ? ` · Aliases: ${aliasMap.get(selectedObj.id)}`
                      : ''}
                  </div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100 break-words">
                    {selectedObj.label}
                  </h2>
                  {onUpdateEntityType && (
                    <div className="flex items-center gap-2 pt-0.5">
                      <label
                        htmlFor="entity-type-override"
                        className="text-[11px] font-medium text-slate-500 dark:text-slate-400"
                      >
                        Entity Type:
                      </label>
                      <select
                        id="entity-type-override"
                        value={selectedObj.type}
                        onChange={(e) => onUpdateEntityType(selectedObj.label, e.target.value)}
                        className="px-2 py-1 text-[11px] bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-md text-slate-800 dark:text-slate-200"
                      >
                        {(['server', 'app', 'service', 'database', 'cache', 'person', 'org', 'device', 'other'] as const).map(
                          (t) => (
                            <option key={t} value={t}>
                              {formatEntityType(t)}
                            </option>
                          ),
                        )}
                      </select>
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => onSelectNode('')}
                  aria-label="Close entity details panel"
                  title="Close panel and return to full graph"
                  className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors shrink-0"
                >
                  <X className="w-4 h-4" strokeWidth={1.75} />
                </button>
              </div>

              {/* Connection Counts */}
              <div className="grid grid-cols-3 gap-2 text-center border-b border-slate-100 dark:border-slate-800 pb-3.5">
                <div>
                  <div className="text-sm font-semibold tabular-nums text-teal-600 dark:text-teal-400">
                    {selectionContext.directUpstream.length}
                  </div>
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">
                    Depends On
                  </div>
                </div>
                <div>
                  <div className="text-sm font-semibold tabular-nums text-amber-600 dark:text-amber-400">
                    {selectionContext.directDownstream.length}
                  </div>
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">
                    Dependents
                  </div>
                </div>
                <div>
                  <div className="text-sm font-semibold tabular-nums text-slate-900 dark:text-slate-100">
                    {selectionContext.connectedCount}
                  </div>
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">
                    Connected
                  </div>
                </div>
              </div>

              {/* Upstream Dependencies */}
              <div className="space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-900 dark:text-slate-100">
                  <ArrowUpRight className="w-3.5 h-3.5 text-teal-600 dark:text-teal-400" strokeWidth={2} />
                  <span>Upstream Dependencies ({selectionContext.allUpstream.size})</span>
                </div>
                {selectionContext.allUpstream.size === 0 ? (
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    No upstream dependencies recorded for {selectedObj.label}.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {Array.from(selectionContext.allUpstream).map((upId) => {
                      const directEdge = selectionContext.directEdgesOut.find((e) => e.to === upId);
                      return (
                        <button
                          key={upId}
                          type="button"
                          onClick={() => {
                            onSelectNode(upId);
                            focusOnNode(upId);
                          }}
                          className="w-full text-left p-2.5 rounded-lg border border-slate-200 dark:border-slate-800 hover:border-teal-400 dark:hover:border-teal-600 bg-slate-50/70 dark:bg-slate-950/60 transition-colors space-y-0.5"
                        >
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <span className="font-medium text-slate-900 dark:text-slate-100 truncate">
                              {upId}
                            </span>
                            <span className="font-mono text-[10px] text-teal-700 dark:text-teal-300 shrink-0">
                              {directEdge
                                ? directEdge.relation.replace(/_/g, ' ')
                                : 'transitive'}
                            </span>
                          </div>
                          {directEdge?.compatibility_note && (
                            <div className="text-[11px] text-slate-500 dark:text-slate-400">
                              {directEdge.compatibility_note}
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Downstream Dependents */}
              <div className="space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-900 dark:text-slate-100">
                  <ArrowDownRight className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" strokeWidth={2} />
                  <span>Downstream Dependents ({selectionContext.allDownstream.size})</span>
                </div>
                {selectionContext.allDownstream.size === 0 ? (
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    No downstream entities depend on {selectedObj.label}.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {Array.from(selectionContext.allDownstream).map((depId) => {
                      const directEdge = selectionContext.directEdgesIn.find((e) => e.from === depId);
                      return (
                        <button
                          key={depId}
                          type="button"
                          onClick={() => {
                            onSelectNode(depId);
                            focusOnNode(depId);
                          }}
                          className="w-full text-left p-2.5 rounded-lg border border-slate-200 dark:border-slate-800 hover:border-amber-400 dark:hover:border-amber-600 bg-slate-50/70 dark:bg-slate-950/60 transition-colors space-y-0.5"
                        >
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <span className="font-medium text-slate-900 dark:text-slate-100 truncate">
                              {depId}
                            </span>
                            <span className="font-mono text-[10px] text-amber-700 dark:text-amber-300 shrink-0">
                              {directEdge
                                ? directEdge.relation.replace(/_/g, ' ')
                                : 'transitive'}
                            </span>
                          </div>
                          {directEdge?.compatibility_note && (
                            <div className="text-[11px] text-slate-500 dark:text-slate-400">
                              {directEdge.compatibility_note}
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Relevant Relationship Descriptions */}
              {(selectionContext.directEdgesOut.length > 0 ||
                selectionContext.directEdgesIn.length > 0) && (
                <div className="space-y-1.5 pt-1 border-t border-slate-100 dark:border-slate-800">
                  <div className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                    Relationship Summary
                  </div>
                  <ul className="space-y-1 text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                    {selectionContext.directEdgesOut.map((e, i) => (
                      <li key={`out-${i}`}>
                        {selectedObj.label} <span className="font-mono">{e.relation.replace(/_/g, ' ')}</span>{' '}
                        {e.to}
                        {e.compatibility_note ? ` (${e.compatibility_note})` : ''}.
                      </li>
                    ))}
                    {selectionContext.directEdgesIn.map((e, i) => (
                      <li key={`in-${i}`}>
                        {e.from} <span className="font-mono">{e.relation.replace(/_/g, ' ')}</span>{' '}
                        {selectedObj.label}
                        {e.compatibility_note ? ` (${e.compatibility_note})` : ''}.
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Current Active Memories */}
              <div className="space-y-2 pt-1 border-t border-slate-100 dark:border-slate-800">
                <div className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                  Current Memories
                </div>
                {(memoriesByEntity.get(selectedObj.id) || []).length === 0 ? (
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    No active attribute memories stored for this entity.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {(memoriesByEntity.get(selectedObj.id) || []).map((m) => (
                      <div
                        key={m.id}
                        className="p-2.5 rounded-lg bg-slate-50 dark:bg-slate-950/60 border border-slate-200 dark:border-slate-800 text-xs flex justify-between gap-3"
                      >
                        <span className="text-slate-500 dark:text-slate-400 truncate">
                          {formatAttribute(m.attribute)}
                        </span>
                        <span className="font-semibold text-slate-900 dark:text-slate-100 text-right">
                          {formatAttributeValue(m.attribute, m.value)}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </aside>
          )}
        </div>
      )}
    </div>
  );
}
