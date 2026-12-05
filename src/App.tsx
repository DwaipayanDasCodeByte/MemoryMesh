import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  ClipboardList,
  Clock,
  Download,
  GitMerge,
  History,
  LayoutDashboard,
  Menu,
  MessageSquare,
  Moon,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Plug,
  RotateCcw,
  Search,
  Send,
  ShieldCheck,
  StepForward,
  Sun,
  Upload,
  UserCheck,
  X,
} from 'lucide-react';
import {
  DEFAULT_SOURCES,
  actionBadgeStyle,
  buildHumanDecisionExplanation,
  formatAction,
  formatAttribute,
  formatAttributeValue,
  formatDateOnly,
  formatDateTime,
  formatEntityType,
  formatScope,
  formatSource,
  formatStatus,
  statusBadgeStyle,
} from './memoryFormatters';
import { DecisionSummaryCard, IngestDecision } from './components/DecisionSummaryCard';
import {
  EvalReport,
  EvaluationMode,
  EvaluationSuiteView,
  MyDataFilterKind,
} from './components/EvaluationSuiteView';
import { GraphEdge, GraphNode, MemoryGraphCanvas } from './components/MemoryGraphCanvas';
import { ManualEntryPrefill, ManualEntryView } from './components/ManualEntryView';
import { IntegrationsView, McpStatusPayload } from './components/IntegrationsView';
import { UndoOverrideModal, UndoTargetMemory } from './components/UndoOverrideModal';
import {
  AdvancedTechnicalDrawer,
  ConfidenceMeter,
  ConfirmModal,
  InfoTooltip,
} from './components/UiPrimitives';
import { ThemeMode, applyTheme, getInitialTheme } from './theme';

interface EntityRow {
  id: number;
  canonical_name: string;
  type: string;
  aliases: string;
}

interface MemoryRow {
  id: number;
  entity_id: number;
  entity_name: string;
  attribute: string;
  value: string;
  scope: string;
  valid_from: string;
  valid_to: string | null;
  recorded_at: string;
  status: string;
  confidence: number;
  system_confidence?: number | null;
  asserted_by?: string | null;
  source: string;
  source_trust: number;
  extractor: string;
  supersedes_id: number | null;
  previous_value?: string | null;
  source_count?: number;
  decision_id?: number | null;
  override_decision_id?: number | null;
  override_reason?: string | null;
  later_superseded?: boolean;
  rule_id: string | null;
  reason: string;
}

interface DecisionRow {
  id: number;
  timestamp: string;
  input_text: string;
  action: string;
  rule_id: string;
  reason: string;
  memory_id: number | null;
  affected_memory_ids: number[];
  extractor: string;
  warnings: string[];
  entity_name: string | null;
  attribute: string | null;
  value: string | null;
  previous_value?: string | null;
  previous_source?: string | null;
  confidence?: number | null;
  system_confidence?: number | null;
  asserted_by?: string | null;
  source_trust?: number | null;
  valid_from?: string | null;
  valid_to?: string | null;
  scope: string | null;
  source: string | null;
  status: string | null;
  metadata?: Record<string, any> | null;
}

interface ConflictItem {
  id: number;
  entity_id: number;
  entity_name: string;
  attribute: string;
  scope: string;
  status: string;
  resolution?: string | null;
  resolved_at?: string | null;
  memory_a: MemoryRow | null;
  memory_b: MemoryRow | null;
}

interface ScenarioStep {
  raw_input: string;
  source: string;
  timestamp: string;
  expected_action: string;
}

interface ScenarioDef {
  id: number;
  title: string;
  steps: ScenarioStep[];
}

interface OverviewStats {
  total_memories: number;
  total_entities: number;
  active_memories: number;
  historical_memories: number;
  uncertain_memories: number;
  rejected_memories: number;
  detected_conflicts: number;
  open_conflicts: number;
  resolved_conflicts: number;
  memory_updates: number;
  status_breakdown: Record<string, number>;
  action_breakdown: Record<string, number>;
  recent_activity: DecisionRow[];
}

interface AliasSuggestionRow {
  id: number;
  entity_id: number;
  entity_name: string;
  entity_type: string;
  suggested_entity_id: number;
  suggested_entity_name: string;
  suggested_entity_type: string;
  score: number;
  status: string;
  created_at: string;
}

interface MemoryMeshState {
  geminiActive: boolean;
  geminiModel: string;
  overview?: OverviewStats;
  entities: EntityRow[];
  attributesByEntity: Record<string, string[]>;
  memories: MemoryRow[];
  dependencies: Array<{
    id: number;
    from_name: string;
    to_name: string;
    relation: string;
    compatibility_note?: string | null;
  }>;
  decisions: DecisionRow[];
  conflicts: ConflictItem[];
  allConflicts?: ConflictItem[];
  aliasSuggestions?: AliasSuggestionRow[];
  graph: {
    nodes: GraphNode[];
    edges: GraphEdge[];
    hasCycles?: boolean;
  };
  sources: Record<string, number>;
  scenarios: ScenarioDef[];
}

interface ChatTurn {
  id: number;
  question: string;
  response: {
    intent: string;
    entity?: string;
    attribute?: string;
    status: string;
    summary: string;
    narrative?: string;
    previous_value?: string | null;
    answers: Array<{
      entity?: string;
      attribute?: string;
      attribute_label?: string;
      value: string;
      display_value?: string;
      scope: string;
      status: string;
      source: string;
      source_label?: string;
      source_trust: number;
      confidence: number;
      valid_from: string;
      valid_to: string | null;
      recorded_at?: string;
      previous_value?: string | null;
      extractor: string;
      reason: string;
    }>;
    dependents: string[];
  };
}

type PageId =
  | 'overview'
  | 'ingest'
  | 'manual'
  | 'timeline'
  | 'ask'
  | 'graph'
  | 'conflicts'
  | 'decisions'
  | 'evaluation'
  | 'integrations';

export interface AppProps {
  onReturnToLanding?: () => void;
}

export default function App({ onReturnToLanding }: AppProps = {}) {
  const [theme, setTheme] = useState<ThemeMode>(getInitialTheme);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [confirmResetOpen, setConfirmResetOpen] = useState(false);
  const [toast, setToast] = useState<{ message: string; kind: 'success' | 'info' } | null>(null);

  const [state, setState] = useState<MemoryMeshState | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState<PageId>('overview');

  // Demo step-by-step runner
  const [demoIndex, setDemoIndex] = useState<number>(-1);
  const [demoStepOutput, setDemoStepOutput] = useState<IngestDecision[]>([]);

  // 1. Ingest & Alias Merge
  const [rawInput, setRawInput] = useState('Server A uses Python 3.10');
  const [source, setSource] = useState('config_file');
  const [inputType, setInputType] = useState<'text' | 'log' | 'json' | 'csv'>('text');
  const [timestamp, setTimestamp] = useState('2026-01-10T09:00');
  const [useLlm, setUseLlm] = useState(true);
  const [lastDecisions, setLastDecisions] = useState<IngestDecision[]>([]);
  const [manualPrefill, setManualPrefill] = useState<ManualEntryPrefill | null>(null);
  const [undoTarget, setUndoTarget] = useState<UndoTargetMemory | null>(null);
  const [aliasInput, setAliasInput] = useState('');
  const [aliasTarget, setAliasTarget] = useState('');

  // 2. Entity Timeline
  const [entitySearch, setEntitySearch] = useState('');
  const [selectedEntity, setSelectedEntity] = useState('');
  const [selectedAttr, setSelectedAttr] = useState('');
  const [queryScope, setQueryScope] = useState('global');
  const [asOfDate, setAsOfDate] = useState('');
  const [scopedMatches, setScopedMatches] = useState<MemoryRow[]>([]);
  const [expandedTimelineId, setExpandedTimelineId] = useState<number | null>(null);

  // 3. Ask Memory
  const [question, setQuestion] = useState('Which Python version does Server A currently use?');
  const [askScope, setAskScope] = useState('global');
  const [includePlans, setIncludePlans] = useState(false);
  const [chatHistory, setChatHistory] = useState<ChatTurn[]>([]);

  // 4. Memory Graph
  const [selectedGraphNode, setSelectedGraphNode] = useState<string>('');
  const [graphSearch, setGraphSearch] = useState('');
  const [graphZoom, setGraphZoom] = useState(1);

  // 5. Conflicts
  const [conflictTab, setConflictTab] = useState<'open' | 'resolved'>('open');

  // 6. Decision Log
  const [decisionSearch, setDecisionSearch] = useState('');
  const [decisionActionFilter, setDecisionActionFilter] = useState('ALL');
  const [decisionEntityFilter, setDecisionEntityFilter] = useState('ALL');
  const [decisionStatusFilter, setDecisionStatusFilter] = useState('ALL');
  const [decisionDateFilter, setDecisionDateFilter] = useState('');
  const [expandedDecisionId, setExpandedDecisionId] = useState<number | null>(null);

  // 7. Evaluation
  const [evalReport, setEvalReport] = useState<EvalReport | null>(null);
  const [evalMode, setEvalMode] = useState<EvaluationMode>('my_data');
  const [evalFilter, setEvalFilter] = useState<MyDataFilterKind>('recent');
  const [evalDateFrom, setEvalDateFrom] = useState('');
  const [evalDateTo, setEvalDateTo] = useState('');
  const [evalAll, setEvalAll] = useState(false);
  const [isEvalStale, setIsEvalStale] = useState(false);

  // 8. MCP Integrations
  const [mcpStatus, setMcpStatus] = useState<McpStatusPayload | null>(null);
  const [mcpLoading, setMcpLoading] = useState(false);
  const [mcpOneTimeToken, setMcpOneTimeToken] = useState<string | null>(null);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const notify = useCallback((message: string, kind: 'success' | 'info' = 'success') => {
    setToast({ message, kind });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const fetchState = useCallback(async () => {
    try {
      setError(null);
      const res = await fetch('/api/state');
      if (!res.ok) throw new Error(await res.text());
      const data: MemoryMeshState = await res.json();
      setState(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to reach MemoryMesh server.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchState();
  }, [fetchState]);

  useEffect(() => {
    if (!state || state.entities.length === 0) {
      setSelectedEntity('');
      setSelectedAttr('');
      return;
    }
    const names = state.entities.map((e) => e.canonical_name);
    const activeEntity = names.includes(selectedEntity) ? selectedEntity : names[0];
    if (activeEntity !== selectedEntity) {
      setSelectedEntity(activeEntity);
    }
    const attrs = state.attributesByEntity[activeEntity] || [];
    if (attrs.length > 0 && !attrs.includes(selectedAttr)) {
      setSelectedAttr(attrs[0]);
    } else if (attrs.length === 0) {
      setSelectedAttr('');
    }
  }, [state, selectedEntity, selectedAttr]);

  useEffect(() => {
    if (!selectedEntity || !selectedAttr) {
      setScopedMatches([]);
      return;
    }
    const params = new URLSearchParams({
      entity: selectedEntity,
      attribute: selectedAttr,
      scope: queryScope,
    });
    if (asOfDate.trim()) params.set('as_of', asOfDate.trim());
    fetch(`/api/query?${params.toString()}`)
      .then((r) => r.json())
      .then((data) => setScopedMatches(data.matches || []))
      .catch(() => setScopedMatches([]));
  }, [selectedEntity, selectedAttr, queryScope, asOfDate, state]);

  async function ingestSingleFact(payload: {
    raw_input: string;
    source: string;
    timestamp: string;
    input_type: string;
    use_llm: boolean;
  }) {
    const res = await fetch('/api/ingest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Ingestion failed');
    setLastDecisions(data.decisions || []);
    setState(data.state);
    setIsEvalStale(true);
    return data;
  }

  async function handleIngest(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = rawInput.trim();
    if (!trimmed) {
      setError('Please enter a statement, deployment log line, JSON configuration, or CSV rows before analyzing.');
      return;
    }
    if (new Blob([trimmed]).size > 256 * 1024) {
      setError('Input payload exceeds the 256 KB limit. Split large configurations into smaller batches.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const normalizedTs = timestamp.length === 16 ? `${timestamp}:00` : timestamp;
      const data = await ingestSingleFact({
        raw_input: trimmed,
        source,
        timestamp: normalizedTs,
        input_type: inputType,
        use_llm: useLlm,
      });
      const decs: IngestDecision[] = data?.decisions || [];
      if (decs.length > 0 && decs.every((d) => d.rule_id === 'INPUT_ERROR')) {
        notify('Input format validation failed — see Processing Result below.', 'info');
      } else {
        notify('Information analyzed and processed.');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Ingestion failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleRunGuidedCoreDemo() {
    setBusy(true);
    setError(null);
    try {
      const resetRes = await fetch('/api/reset', { method: 'POST' });
      const resetData = await resetRes.json();
      if (!resetRes.ok) throw new Error(resetData.error || 'Reset failed');

      await ingestSingleFact({
        raw_input: 'Server A uses Python 3.10',
        source: 'config_file',
        timestamp: '2026-01-10T09:00:00',
        input_type: 'text',
        use_llm: false,
      });
      await ingestSingleFact({
        raw_input: 'Server A migrated to Python 3.12',
        source: 'deploy_log',
        timestamp: '2026-06-10T10:00:00',
        input_type: 'text',
        use_llm: false,
      });
      setSelectedEntity('Server A');
      setSelectedAttr('python_version');
      setPage('ingest');
      setMobileNavOpen(false);
      notify('Guided Python 3.10 → 3.12 demonstration loaded.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Guided demo failed');
    } finally {
      setBusy(false);
    }
  }

  function handleOpenStoreAnyway(decision: IngestDecision) {
    const ef = decision.extracted_fact;
    const rawEntity = (ef?.entity || '').trim();
    const safeEntity = rawEntity && rawEntity.toLowerCase() !== 'unknown' ? rawEntity : '';
    const sysConf =
      typeof ef?.confidence === 'number'
        ? ef.confidence
        : typeof decision.system_confidence === 'number'
          ? decision.system_confidence
          : null;
    setManualPrefill({
      entity: safeEntity,
      attribute: ef?.attribute || '',
      value: ef?.value || '',
      scope: ef?.scope || 'global',
      timestamp: (ef?.timestamp || timestamp || new Date().toISOString().slice(0, 16)).slice(0, 16),
      systemConfidence: sysConf,
      originalDecisionId: decision.decision_id ?? null,
      originalMemoryId: decision.memory_id ?? null,
      originalReason: decision.reason,
      originalInput: rawInput.trim(),
    });
    setPage('manual');
    setMobileNavOpen(false);
  }

  async function handleSubmitManualOverride(payload: {
    entity: string;
    attribute: string;
    value: string;
    scope: string;
    timestamp: string;
    asserted_by: string;
    reason: string;
    force_replace: boolean;
    system_confidence: number | null;
    original_decision_id?: number | null;
    original_memory_id?: number | null;
  }): Promise<IngestDecision | null> {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/manual-override', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (data?.state) setState(data.state);
      if (!res.ok) throw new Error(data.error || 'Manual override failed');
      setIsEvalStale(true);
      notify('Human-asserted memory recorded in MemoryMesh.');
      return data.decision as IngestDecision;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Manual override failed');
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmUndoOverride(payload: {
    memory_id: number;
    undone_by: string;
    reason: string;
  }) {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/manual-override/undo', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (data?.state) setState(data.state);
      if (!res.ok) {
        setIsEvalStale(true);
        setUndoTarget(null);
        throw new Error(data.error || 'Undo override blocked');
      }
      setIsEvalStale(true);
      setUndoTarget(null);
      notify(data.result?.reason || 'Manual override undone and prior memory restored.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Undo override failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleMergeAlias(e: React.FormEvent) {
    e.preventDefault();
    if (!aliasInput.trim() || !aliasTarget.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/aliases/merge', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ alias_name: aliasInput.trim(), target_name: aliasTarget.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Alias merge failed');
      setState(data.state);
      setIsEvalStale(true);
      notify(`Linked "${aliasInput.trim()}" to "${aliasTarget.trim()}".`);
      setAliasInput('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Alias merge failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleMergeSuggestion(suggestion: AliasSuggestionRow) {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/aliases/merge', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          alias_name: suggestion.entity_name,
          target_name: suggestion.suggested_entity_name,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Alias merge failed');
      setState(data.state);
      setIsEvalStale(true);
      notify(`Merged "${suggestion.entity_name}" into "${suggestion.suggested_entity_name}".`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Alias merge failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleDismissSuggestion(suggestion: AliasSuggestionRow) {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/aliases/suggestions/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ suggestion_id: suggestion.id }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to keep entities separate');
      setState(data.state);
      setIsEvalStale(true);
      notify(
        `Kept "${suggestion.entity_name}" and "${suggestion.suggested_entity_name}" separate.`,
        'info',
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to dismiss suggestion');
    } finally {
      setBusy(false);
    }
  }

  async function handleUpdateEntityType(entityName: string, nextType: string) {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/entities/type', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entity: entityName, entity_type: nextType }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to update entity type');
      setState(data.state);
      setIsEvalStale(true);
      notify(`Updated "${entityName}" type to ${formatEntityType(nextType)}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update entity type');
    } finally {
      setBusy(false);
    }
  }

  async function handleNextDemoStep() {
    if (!state || demoIndex < 0 || demoIndex >= state.scenarios.length) return;
    const scenario = state.scenarios[demoIndex];
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/demo/step', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scenario_id: scenario.id, use_llm: useLlm }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Demo step failed');
      setState(data.state);
      setIsEvalStale(true);
      const decs = (data.results || []).map((r: any) => r.decision);
      setDemoStepOutput(decs);
      if (decs.length > 0) setLastDecisions(decs);
      setDemoIndex((prev) => prev + 1);
      notify(`Executed scenario step ${scenario.id}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Demo step failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleRunAllDemo() {
    setBusy(true);
    setError(null);
    try {
      await fetch('/api/reset', { method: 'POST' });
      const res = await fetch('/api/demo', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ use_llm: false }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Demo run failed');
      setState(data.state);
      setIsEvalStale(true);
      setDemoIndex(state?.scenarios.length ?? 13);
      const last = (data.results || []).slice(-1).map((r: any) => r.decision);
      setDemoStepOutput(last);
      notify('Populated sample memories across all scenarios.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Demo run failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleResetConfirmed() {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/reset', { method: 'POST' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Reset failed');
      setState(data.state);
      setIsEvalStale(true);
      setLastDecisions([]);
      setDemoIndex(-1);
      setDemoStepOutput([]);
      setChatHistory([]);
      setSelectedGraphNode('');
      setConfirmResetOpen(false);
      notify('All stored memories cleared.', 'info');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reset failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleAskQuestion(promptText?: string) {
    const q = (promptText ?? question).trim();
    if (!q) return;
    if (promptText) setQuestion(promptText);
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/answer', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question: q,
          scope: askScope,
          include_plans: includePlans,
          use_llm: useLlm,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Question answering failed');
      setChatHistory((prev) => [{ id: Date.now(), question: q, response: data }, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Question answering failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleResolveConflict(
    conflictId: number,
    choice: 'A' | 'B' | 'both_valid_different_scopes',
  ) {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/conflicts/resolve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          conflict_id: conflictId,
          choice,
          scope_a: 'prod',
          scope_b: 'staging',
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Resolution failed');
      setState(data.state);
      setIsEvalStale(true);
      notify('Conflict resolved and recorded in audit history.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Resolution failed');
    } finally {
      setBusy(false);
    }
  }

  const runEvaluationRequest = useCallback(
    async (opts?: { forceRefresh?: boolean; silent?: boolean }) => {
      setBusy(true);
      setError(null);
      try {
        const params = new URLSearchParams({
          mode: evalMode,
          filter: evalFilter,
          evaluate_all: String(evalAll),
          refresh: String(Boolean(opts?.forceRefresh)),
        });
        if (evalDateFrom) params.set('date_from', evalDateFrom);
        if (evalDateTo) params.set('date_to', evalDateTo);

        const res = await fetch(`/api/evaluate?${params.toString()}`);
        const data: EvalReport = await res.json();
        if (!res.ok) throw new Error((data as any).error || 'Evaluation failed');
        setEvalReport(data);
        setIsEvalStale(false);
        if (!opts?.silent) {
          if (data.empty_state) {
            notify('No matching stored records found to evaluate.', 'info');
          } else if (data.mode === 'my_data') {
            notify(
              `My Data Evaluation: ${data.passed}/${data.verifiable_count ?? data.total} verifiable records passed.`,
            );
          } else {
            notify(`Regression Suite finished: ${data.passed}/${data.total} scenarios passed.`);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Evaluation failed');
      } finally {
        setBusy(false);
      }
    },
    [evalMode, evalFilter, evalAll, evalDateFrom, evalDateTo, notify],
  );

  useEffect(() => {
    if (page !== 'evaluation') return;
    if (!evalReport || (evalReport.mode || 'regression') !== evalMode || isEvalStale) {
      runEvaluationRequest({ silent: true });
    }
  }, [
    page,
    evalMode,
    evalFilter,
    evalAll,
    evalDateFrom,
    evalDateTo,
    isEvalStale,
    evalReport,
    runEvaluationRequest,
  ]);

  const fetchMcpStatus = useCallback(async () => {
    setMcpLoading(true);
    try {
      const res = await fetch('/api/mcp/status');
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to load MCP status');
      setMcpStatus(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load MCP status');
    } finally {
      setMcpLoading(false);
    }
  }, []);

  useEffect(() => {
    if (page === 'integrations') {
      fetchMcpStatus();
    }
  }, [page, fetchMcpStatus]);

  const handleUpdateMcpSettings = useCallback(
    async (patch: { allow_writes?: boolean; remote_enabled?: boolean }) => {
      setBusy(true);
      setError(null);
      try {
        const res = await fetch('/api/mcp/settings', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(patch),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Failed to update MCP settings');
        setMcpStatus(data);
        notify('MCP integration settings updated.');
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to update MCP settings');
      } finally {
        setBusy(false);
      }
    },
    [notify],
  );

  const handleGenerateMcpToken = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/mcp/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: 'generate' }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to generate MCP bearer token');
      if (data.mcp) setMcpStatus(data.mcp);
      if (data.token) setMcpOneTimeToken(data.token);
      notify('Generated remote MCP bearer token.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate MCP bearer token');
    } finally {
      setBusy(false);
    }
  }, [notify]);

  const handleRevokeMcpToken = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/mcp/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: 'revoke' }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to revoke MCP bearer token');
      if (data.mcp) setMcpStatus(data.mcp);
      setMcpOneTimeToken(null);
      notify('Revoked remote MCP bearer token.', 'info');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to revoke MCP bearer token');
    } finally {
      setBusy(false);
    }
  }, [notify]);

  const handleClearMcpActivity = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/mcp/activity/clear', { method: 'POST' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to clear MCP activity log');
      setMcpStatus(data);
      notify('Cleared MCP activity log.', 'info');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to clear MCP activity log');
    } finally {
      setBusy(false);
    }
  }, [notify]);

  function handleExportCsv() {
    if (!filteredDecisions.length) return;
    const headers = [
      'timestamp',
      'entity_name',
      'attribute',
      'previous_value',
      'value',
      'action',
      'source',
      'status',
      'reason',
    ];
    const csvLines = [
      headers.join(','),
      ...filteredDecisions.map((row) =>
        headers.map((h) => `"${String((row as any)[h] ?? '').replace(/"/g, '""')}"`).join(','),
      ),
    ];
    const blob = new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'memorymesh_audit_log.csv';
    a.click();
    URL.revokeObjectURL(url);
    notify('Decision audit log exported as CSV.');
  }

  const overview: OverviewStats = useMemo(() => {
    if (state?.overview) return state.overview;
    const memories = state?.memories || [];
    const decisions = state?.decisions || [];
    const openConflicts = state?.conflicts || [];
    return {
      total_memories: memories.length,
      total_entities: state?.entities.length ?? 0,
      active_memories: memories.filter((m) => m.status === 'current').length,
      historical_memories: memories.filter((m) => m.status === 'historical').length,
      uncertain_memories: memories.filter((m) => m.status === 'plan').length,
      rejected_memories: memories.filter((m) => m.status === 'rejected').length,
      detected_conflicts: openConflicts.length,
      open_conflicts: openConflicts.length,
      resolved_conflicts: 0,
      memory_updates: decisions.filter((d) => d.action === 'REPLACE' || d.action === 'MODIFY').length,
      status_breakdown: {
        current: memories.filter((m) => m.status === 'current').length,
        historical: memories.filter((m) => m.status === 'historical').length,
        plan: memories.filter((m) => m.status === 'plan').length,
        conflict: memories.filter((m) => m.status === 'conflict').length,
        rejected: memories.filter((m) => m.status === 'rejected').length,
      },
      action_breakdown: {},
      recent_activity: decisions.slice(0, 8),
    };
  }, [state]);

  const filteredEntities = useMemo(() => {
    if (!state) return [];
    const q = entitySearch.trim().toLowerCase();
    if (!q) return state.entities;
    return state.entities.filter(
      (e) =>
        e.canonical_name.toLowerCase().includes(q) ||
        e.aliases.toLowerCase().includes(q) ||
        e.type.toLowerCase().includes(q),
    );
  }, [state, entitySearch]);

  const timelineRows = useMemo(() => {
    if (!state || !selectedEntity || !selectedAttr) return [];
    return state.memories.filter(
      (m) => m.entity_name === selectedEntity && m.attribute === selectedAttr && m.status !== 'rejected',
    );
  }, [state, selectedEntity, selectedAttr]);

  const filteredDecisions = useMemo(() => {
    if (!state) return [];
    const q = decisionSearch.trim().toLowerCase();
    return state.decisions.filter((row) => {
      if (decisionActionFilter !== 'ALL' && row.action !== decisionActionFilter) return false;
      if (decisionEntityFilter !== 'ALL' && row.entity_name !== decisionEntityFilter) return false;
      if (decisionStatusFilter !== 'ALL' && (row.status || '') !== decisionStatusFilter) return false;
      if (decisionDateFilter && !row.timestamp.startsWith(decisionDateFilter)) return false;
      if (!q) return true;
      return (
        (row.entity_name || '').toLowerCase().includes(q) ||
        (row.value || '').toLowerCase().includes(q) ||
        (row.previous_value || '').toLowerCase().includes(q) ||
        row.reason.toLowerCase().includes(q) ||
        formatSource(row.source).toLowerCase().includes(q)
      );
    });
  }, [
    state,
    decisionSearch,
    decisionActionFilter,
    decisionEntityFilter,
    decisionStatusFilter,
    decisionDateFilter,
  ]);

  const openConflicts = state?.conflicts || [];
  const resolvedConflicts = useMemo(
    () => (state?.allConflicts || []).filter((c) => c.status === 'resolved'),
    [state],
  );
  const sourcesMap = state?.sources || DEFAULT_SOURCES;
  const automatedSourceEntries = useMemo(
    () => Object.entries(sourcesMap).filter(([key]) => key !== 'manual_override'),
    [sourcesMap],
  );
  const openConflictCount = openConflicts.length;
  const currentDemoScenario =
    state && demoIndex >= 0 && demoIndex < state.scenarios.length
      ? state.scenarios[demoIndex]
      : null;

  const navItems: Array<{ id: PageId; label: string; shortLabel: string; icon: any; count?: number }> = [
    { id: 'overview', label: 'Overview', shortLabel: 'Overview', icon: LayoutDashboard },
    { id: 'ingest', label: 'Ingest', shortLabel: 'Ingest', icon: Upload },
    { id: 'manual', label: 'Manual Entry', shortLabel: 'Manual', icon: UserCheck },
    { id: 'timeline', label: 'Entity Timeline', shortLabel: 'Timeline', icon: History },
    { id: 'ask', label: 'Ask Memory', shortLabel: 'Ask', icon: MessageSquare },
    { id: 'graph', label: 'Memory Graph', shortLabel: 'Graph', icon: Network },
    { id: 'conflicts', label: 'Conflicts', shortLabel: 'Conflicts', icon: GitMerge, count: openConflictCount },
    { id: 'decisions', label: 'Decision Log', shortLabel: 'Log', icon: ClipboardList },
    { id: 'evaluation', label: 'Evaluation', shortLabel: 'Evaluate', icon: Activity },
    { id: 'integrations', label: 'Integrations', shortLabel: 'MCP', icon: Plug },
  ];

  const uniqueDecisionEntities = useMemo(() => {
    if (!state) return [];
    return Array.from(
      new Set(state.decisions.map((d) => d.entity_name).filter((x): x is string => Boolean(x))),
    ).sort();
  }, [state]);

  function selectPage(next: PageId) {
    setPage(next);
    setMobileNavOpen(false);
  }

  const sidebarNavContent = (isCollapsed: boolean) => (
    <div className="flex flex-col h-full">
      <div
        className={`h-14 flex items-center border-b border-slate-200 dark:border-slate-800 shrink-0 ${
          isCollapsed ? 'px-2 justify-center gap-1' : 'px-4 justify-between'
        }`}
      >
        {onReturnToLanding ? (
          <button
            type="button"
            onClick={onReturnToLanding}
            title="Return to MemoryMesh home"
            aria-label="Return to MemoryMesh home"
            className={`flex items-center gap-2.5 overflow-hidden transition-all duration-200 ease-in-out rounded-md text-left hover:opacity-85 ${
              isCollapsed ? 'w-0 opacity-0' : 'w-auto opacity-100'
            }`}
          >
            <div className="w-7 h-7 rounded-md bg-blue-600 text-white flex items-center justify-center font-bold text-xs shrink-0">
              M
            </div>
            <span className="text-sm font-bold tracking-tight text-slate-900 dark:text-slate-100 whitespace-nowrap">
              MemoryMesh
            </span>
          </button>
        ) : (
          <div
            className={`flex items-center gap-2.5 overflow-hidden transition-all duration-200 ease-in-out ${
              isCollapsed ? 'w-0 opacity-0' : 'w-auto opacity-100'
            }`}
          >
            <div className="w-7 h-7 rounded-md bg-blue-600 text-white flex items-center justify-center font-bold text-xs shrink-0">
              M
            </div>
            <span className="text-sm font-bold tracking-tight text-slate-900 dark:text-slate-100 whitespace-nowrap">
              MemoryMesh
            </span>
          </div>
        )}

        {isCollapsed && (
          <button
            type="button"
            onClick={onReturnToLanding}
            disabled={!onReturnToLanding}
            title={onReturnToLanding ? 'Return to MemoryMesh home' : undefined}
            aria-label="MemoryMesh home"
            className="w-6 h-6 rounded-md bg-blue-600 text-white flex items-center justify-center font-bold text-[11px] shrink-0 disabled:cursor-default"
          >
            M
          </button>
        )}

        <button
          type="button"
          onClick={() => setSidebarCollapsed((c) => !c)}
          className="hidden md:inline-flex p-1.5 rounded-md text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors shrink-0"
          aria-label={isCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={isCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          {isCollapsed ? (
            <PanelLeftOpen className="w-4 h-4" strokeWidth={1.75} />
          ) : (
            <PanelLeftClose className="w-4 h-4" strokeWidth={1.75} />
          )}
        </button>

        <button
          type="button"
          onClick={() => setMobileNavOpen(false)}
          className="md:hidden p-1.5 rounded-md text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100"
          aria-label="Close navigation menu"
        >
          <X className="w-4 h-4" strokeWidth={1.75} />
        </button>
      </div>

      <nav className="p-2.5 space-y-1 flex-1 overflow-y-auto" aria-label="Primary navigation">
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = page === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => selectPage(item.id)}
              title={isCollapsed ? item.label : undefined}
              className={`group relative w-full flex items-center ${
                isCollapsed ? 'justify-center px-2' : 'justify-between px-3'
              } py-2.5 text-[13px] font-medium rounded-lg transition-all duration-150 ease-in-out whitespace-nowrap ${
                active
                  ? 'bg-blue-50 text-blue-700 dark:bg-blue-950/70 dark:text-blue-300'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100 hover:bg-slate-100/80 dark:hover:bg-slate-800/70'
              }`}
            >
              <span className="flex items-center gap-2.5 min-w-0">
                <Icon
                  className={`w-[17px] h-[17px] shrink-0 transition-transform duration-150 ${
                    active
                      ? 'text-blue-600 dark:text-blue-400'
                      : 'text-slate-500 dark:text-slate-400 group-hover:translate-x-0.5'
                  }`}
                  strokeWidth={1.75}
                />
                {!isCollapsed && <span className="truncate">{item.label}</span>}
              </span>
              {!isCollapsed && typeof item.count === 'number' && item.count > 0 && (
                <span className="tabular-nums text-[11px] font-semibold bg-orange-500 text-white px-1.5 py-0.5 rounded">
                  {item.count}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Guided Demo Controls */}
      {!isCollapsed && (
        <div className="p-3.5 border-t border-slate-200 dark:border-slate-800 space-y-2.5 shrink-0">
          <div className="text-xs font-semibold text-slate-800 dark:text-slate-200">
            Interactive Demo
          </div>

          <button
            type="button"
            onClick={handleRunGuidedCoreDemo}
            disabled={busy}
            className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 transition-colors"
          >
            <Play className="w-3.5 h-3.5" strokeWidth={1.75} />
            <span className="truncate">Python 3.10 → 3.12</span>
          </button>

          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => {
                setDemoIndex(0);
                setDemoStepOutput([]);
              }}
              disabled={busy}
              className="flex-1 inline-flex items-center justify-center gap-1 px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 disabled:opacity-50 transition-colors"
            >
              <StepForward className="w-3.5 h-3.5" strokeWidth={1.75} />
              <span>Step</span>
            </button>
            <button
              type="button"
              onClick={handleRunAllDemo}
              disabled={busy}
              className="px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 disabled:opacity-50 transition-colors"
            >
              Run All
            </button>
          </div>

          {currentDemoScenario && (
            <div className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/70 space-y-2 text-[11px]">
              <div className="font-semibold text-slate-900 dark:text-slate-100">
                Step {currentDemoScenario.id}/{state?.scenarios.length}: {currentDemoScenario.title}
              </div>
              {currentDemoScenario.steps.map((s, idx) => (
                <div key={idx} className="text-slate-600 dark:text-slate-300 leading-snug">
                  <span className="text-blue-600 dark:text-blue-400 font-medium">
                    {formatSource(s.source)}:
                  </span>{' '}
                  {s.raw_input}
                </div>
              ))}
              <button
                type="button"
                onClick={handleNextDemoStep}
                disabled={busy}
                className="w-full inline-flex items-center justify-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold text-white bg-blue-600 rounded-md hover:bg-blue-700 disabled:opacity-50 transition-colors"
              >
                <StepForward className="w-3.5 h-3.5" strokeWidth={1.75} />
                <span>Execute Step</span>
              </button>
            </div>
          )}

          {demoStepOutput.length > 0 && (
            <div className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-[11px] space-y-1">
              <div className="font-semibold text-blue-600 dark:text-blue-400">
                Outcome: {formatAction(demoStepOutput[0].action)}
              </div>
              <p className="text-slate-600 dark:text-slate-300 leading-snug">
                {
                  buildHumanDecisionExplanation({
                    action: demoStepOutput[0].action,
                    ruleId: demoStepOutput[0].rule_id,
                    entity: demoStepOutput[0].extracted_fact?.entity,
                    attribute: demoStepOutput[0].extracted_fact?.attribute,
                    value: demoStepOutput[0].extracted_fact?.value,
                    previousValue: demoStepOutput[0].previous_value,
                    source: demoStepOutput[0].extracted_fact?.source,
                    previousSource: demoStepOutput[0].previous_source,
                    scope: demoStepOutput[0].extracted_fact?.scope,
                  }).headline
                }
              </p>
            </div>
          )}
        </div>
      )}

      {/* Compact Footer Stats */}
      {!isCollapsed && (
        <div className="px-4 py-3 border-t border-slate-200 dark:border-slate-800 grid grid-cols-3 gap-2 text-center text-xs shrink-0">
          <div>
            <div className="tabular-nums font-semibold text-slate-900 dark:text-slate-100">
              {overview.total_entities}
            </div>
            <div className="text-slate-500 dark:text-slate-400 text-[11px]">Entities</div>
          </div>
          <div>
            <div className="tabular-nums font-semibold text-slate-900 dark:text-slate-100">
              {overview.active_memories}
            </div>
            <div className="text-slate-500 dark:text-slate-400 text-[11px]">Current</div>
          </div>
          <div>
            <div className="tabular-nums font-semibold text-slate-900 dark:text-slate-100">
              {overview.historical_memories}
            </div>
            <div className="text-slate-500 dark:text-slate-400 text-[11px]">History</div>
          </div>
        </div>
      )}
    </div>
  );

  return (
    <div className="min-h-screen flex bg-slate-50 dark:bg-[#090d16] text-slate-900 dark:text-slate-100 transition-colors duration-200">
      {/* Desktop Sidebar with smooth collapse transition */}
      <aside
        className={`hidden md:flex md:flex-col shrink-0 bg-white dark:bg-slate-900 border-r border-slate-200 dark:border-slate-800 transition-[width] duration-300 ease-in-out overflow-hidden ${
          sidebarCollapsed ? 'md:w-[72px]' : 'md:w-64'
        }`}
      >
        {sidebarNavContent(sidebarCollapsed)}
      </aside>

      {/* Mobile Slide-Over Sidebar Drawer */}
      <div
        className={`fixed inset-0 z-40 md:hidden transition-opacity duration-250 ease-in-out ${
          mobileNavOpen ? 'opacity-100 pointer-events-auto' : 'opacity-0 pointer-events-none'
        }`}
        aria-hidden={!mobileNavOpen}
      >
        <div
          className="absolute inset-0 bg-slate-950/50 backdrop-blur-[1px]"
          onClick={() => setMobileNavOpen(false)}
        />
        <aside
          className={`relative w-72 max-w-[85vw] h-full bg-white dark:bg-slate-900 border-r border-slate-200 dark:border-slate-800 transform transition-transform duration-250 ease-in-out ${
            mobileNavOpen ? 'translate-x-0' : '-translate-x-full'
          }`}
        >
          {sidebarNavContent(false)}
        </aside>
      </div>

      {/* Main Content Shell */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-14 px-4 sm:px-6 bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-4 shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              className="md:hidden p-2 rounded-lg text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors"
              aria-label="Open navigation menu"
            >
              <Menu className="w-5 h-5" strokeWidth={1.75} />
            </button>
            <span className="font-semibold text-sm text-slate-900 dark:text-slate-100 truncate">
              {navItems.find((n) => n.id === page)?.label || 'Overview'}
            </span>
            <span className="hidden sm:inline text-slate-300 dark:text-slate-700">/</span>
            <span className="hidden sm:inline text-xs text-slate-500 dark:text-slate-400 truncate">
              {state?.geminiActive
                ? 'AI + Deterministic Rules'
                : 'Deterministic Rules Engine'}
            </span>
          </div>

          <div className="flex items-center gap-2 sm:gap-2.5 shrink-0">
            <button
              type="button"
              onClick={() => setTheme((prev) => (prev === 'light' ? 'dark' : 'light'))}
              aria-label={theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
              title={theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
              className="inline-flex items-center justify-center w-9 h-9 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-700 transition-colors"
            >
              {theme === 'light' ? (
                <Moon className="w-4 h-4" strokeWidth={1.75} />
              ) : (
                <Sun className="w-4 h-4" strokeWidth={1.75} />
              )}
            </button>

            <button
              type="button"
              onClick={() => setConfirmResetOpen(true)}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-slate-700 dark:text-slate-200 bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg hover:bg-slate-50 dark:hover:bg-slate-700 disabled:opacity-50 whitespace-nowrap transition-colors"
            >
              <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.75} />
              <span className="hidden sm:inline">Reset Memory</span>
            </button>

            <button
              type="button"
              onClick={handleRunAllDemo}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 whitespace-nowrap transition-colors"
            >
              <Play className="w-3.5 h-3.5" strokeWidth={1.75} />
              <span>Load Demo Data</span>
            </button>
          </div>
        </header>

        <main className="p-4 sm:p-6 max-w-6xl w-full mx-auto space-y-6">
          {error && (
            <div className="p-4 rounded-xl border border-rose-200 dark:border-rose-800 bg-rose-50 dark:bg-rose-950/50 text-rose-800 dark:text-rose-200 text-xs sm:text-sm flex items-start gap-2.5">
              <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" strokeWidth={1.75} />
              <span>{error}</span>
            </div>
          )}

          {/* OVERVIEW */}
          {page === 'overview' && (
            <div className="space-y-6">
              <section className="rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-6 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-5">
                <div className="space-y-2 max-w-2xl">
                  <div className="text-xs font-medium text-blue-600 dark:text-blue-400">
                    Conflict-Aware Long-Term AI Memory
                  </div>
                  <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
                    Keep memory accurate as facts evolve.
                  </h1>
                  <p className="text-[13px] sm:text-sm text-slate-600 dark:text-slate-400 leading-relaxed">
                    Every incoming statement is compared against existing knowledge to decide whether to{' '}
                    <span className="font-semibold text-slate-900 dark:text-slate-100">Replace</span>,{' '}
                    <span className="font-semibold text-slate-900 dark:text-slate-100">Modify</span>,{' '}
                    <span className="font-semibold text-slate-900 dark:text-slate-100">Coexist</span>, or{' '}
                    <span className="font-semibold text-slate-900 dark:text-slate-100">Reject</span>{' '}
                    without ever deleting historical records.
                  </p>
                </div>
                <div className="flex flex-wrap gap-2.5 shrink-0">
                  <button
                    type="button"
                    onClick={handleRunGuidedCoreDemo}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 px-4 py-2.5 text-xs font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 whitespace-nowrap transition-colors"
                  >
                    <Play className="w-3.5 h-3.5" strokeWidth={1.75} />
                    <span>Run Python 3.10 → 3.12 Demo</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => selectPage('ingest')}
                    className="inline-flex items-center gap-1.5 px-4 py-2.5 text-xs font-semibold text-slate-700 dark:text-slate-200 bg-slate-100 dark:bg-slate-800 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 whitespace-nowrap transition-colors"
                  >
                    <Upload className="w-3.5 h-3.5" strokeWidth={1.75} />
                    <span>Ingest Fact</span>
                  </button>
                </div>
              </section>

              {/* Real Metrics Grid */}
              <section className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3.5">
                {loading
                  ? Array.from({ length: 6 }).map((_, idx) => (
                      <div
                        key={idx}
                        className="h-24 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-4 animate-pulse"
                      />
                    ))
                  : [
                      { label: 'Total Memories', value: overview.total_memories, sub: 'Stored records' },
                      { label: 'Active Memories', value: overview.active_memories, sub: 'Current truth' },
                      { label: 'Historical', value: overview.historical_memories, sub: 'Preserved past' },
                      { label: 'Entities', value: overview.total_entities, sub: 'Tracked subjects' },
                      {
                        label: 'Conflicts',
                        value: overview.detected_conflicts,
                        sub: `${overview.resolved_conflicts} resolved`,
                      },
                      { label: 'Updates', value: overview.memory_updates, sub: 'Replaced / modified' },
                    ].map((kpi) => (
                      <div
                        key={kpi.label}
                        className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-4 space-y-1 hover:border-slate-300 dark:hover:border-slate-700 transition-colors"
                      >
                        <div className="text-xs text-slate-500 dark:text-slate-400">{kpi.label}</div>
                        <div className="text-2xl font-bold tabular-nums text-slate-900 dark:text-slate-100">
                          {kpi.value}
                        </div>
                        <div className="text-[11px] text-slate-400 dark:text-slate-500">{kpi.sub}</div>
                      </div>
                    ))}
              </section>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-5 space-y-4">
                  <div className="flex items-center justify-between">
                    <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-2">
                      <BarChart3 className="w-4 h-4 text-blue-600 dark:text-blue-400" strokeWidth={1.75} />
                      <span>Memories by Lifecycle Status</span>
                    </h2>
                    <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                      {overview.total_memories} total
                    </span>
                  </div>
                  <div className="space-y-3">
                    {[
                      { key: 'current', label: 'Current', color: 'bg-emerald-600 dark:bg-emerald-500' },
                      { key: 'historical', label: 'Historical', color: 'bg-slate-500 dark:bg-slate-400' },
                      { key: 'plan', label: 'Planned', color: 'bg-amber-500' },
                      { key: 'conflict', label: 'Needs Review', color: 'bg-orange-500' },
                      { key: 'rejected', label: 'Not Accepted', color: 'bg-rose-500' },
                    ].map((row) => {
                      const count = overview.status_breakdown[row.key] || 0;
                      const pct = overview.total_memories
                        ? Math.round((count / overview.total_memories) * 100)
                        : 0;
                      return (
                        <div key={row.key} className="space-y-1.5">
                          <div className="flex justify-between text-xs">
                            <span className="text-slate-700 dark:text-slate-300 font-medium">{row.label}</span>
                            <span className="tabular-nums text-slate-500 dark:text-slate-400">
                              {count} ({pct}%)
                            </span>
                          </div>
                          <div className="h-2 w-full bg-slate-100 dark:bg-slate-800 rounded-sm overflow-hidden">
                            <div className={`h-full ${row.color} transition-all duration-300`} style={{ width: `${pct}%` }} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>

                <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-5 space-y-4">
                  <div className="flex items-center justify-between">
                    <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-2">
                      <ShieldCheck className="w-4 h-4 text-blue-600 dark:text-blue-400" strokeWidth={1.75} />
                      <span>Resolution Outcomes</span>
                    </h2>
                    <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                      {state?.decisions.length ?? 0} logged
                    </span>
                  </div>
                  <div className="space-y-3">
                    {(['ADD', 'REPLACE', 'MODIFY', 'COEXIST', 'REJECT', 'PLAN', 'FLAG_CONFLICT', 'UNDO'] as const).map(
                      (act) => {
                        const count = overview.action_breakdown[act] || 0;
                        const totalDecs = state?.decisions.length || 0;
                        const pct = totalDecs ? Math.round((count / totalDecs) * 100) : 0;
                        return (
                          <div key={act} className="space-y-1.5">
                            <div className="flex justify-between text-xs">
                              <span className="text-slate-700 dark:text-slate-300 font-medium">
                                {formatAction(act)}
                              </span>
                              <span className="tabular-nums text-slate-500 dark:text-slate-400">
                                {count} ({pct}%)
                              </span>
                            </div>
                            <div className="h-2 w-full bg-slate-100 dark:bg-slate-800 rounded-sm overflow-hidden">
                              <div className="h-full bg-blue-600 dark:bg-blue-500 transition-all duration-300" style={{ width: `${pct}%` }} />
                            </div>
                          </div>
                        );
                      },
                    )}
                  </div>
                </section>
              </div>

              {/* Recent Activity with Human-Readable Explanations */}
              <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                    Recent Activity
                  </h2>
                  <button
                    type="button"
                    onClick={() => selectPage('decisions')}
                    className="text-xs font-medium text-blue-600 dark:text-blue-400 hover:underline inline-flex items-center gap-1"
                  >
                    <span>Open Decision Log</span>
                    <ArrowRight className="w-3.5 h-3.5" strokeWidth={1.75} />
                  </button>
                </div>

                {loading ? (
                  <div className="space-y-3">
                    <div className="h-14 rounded-lg bg-slate-100 dark:bg-slate-800 animate-pulse" />
                    <div className="h-14 rounded-lg bg-slate-100 dark:bg-slate-800 animate-pulse" />
                  </div>
                ) : overview.recent_activity.length === 0 ? (
                  <div className="py-10 text-center text-sm text-slate-500 dark:text-slate-400">
                    No activity recorded yet. Run the Python 3.10 → 3.12 demo or ingest your first fact.
                  </div>
                ) : (
                  <div className="divide-y divide-slate-100 dark:divide-slate-800">
                    {overview.recent_activity.map((item) => {
                      const human = buildHumanDecisionExplanation({
                        action: item.action,
                        ruleId: item.rule_id,
                        entity: item.entity_name,
                        attribute: item.attribute,
                        value: item.value,
                        previousValue: item.previous_value,
                        source: item.source,
                        previousSource: item.previous_source,
                        scope: item.scope,
                        rawReason: item.reason,
                        assertedBy: item.asserted_by,
                        overrideReason: item.metadata?.override_reason || item.metadata?.undo_reason,
                        forceReplace: item.metadata?.force_replace,
                      });
                      return (
                        <div
                          key={item.id}
                          className="py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                        >
                          <div className="space-y-1 min-w-0">
                            <div className="flex items-center gap-2.5 flex-wrap">
                              <span className={`px-2 py-0.5 text-[11px] font-semibold rounded-md ${actionBadgeStyle(item.action)}`}>
                                {formatAction(item.action)}
                              </span>
                              <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                                {item.entity_name || 'Unstructured Input'}
                              </span>
                              {item.attribute && (
                                <span className="text-xs text-slate-500 dark:text-slate-400">
                                  · {formatAttribute(item.attribute)}:{' '}
                                  {item.previous_value
                                    ? `${formatAttributeValue(item.attribute, item.previous_value)} → ${formatAttributeValue(item.attribute, item.value)}`
                                    : formatAttributeValue(item.attribute, item.value)}
                                </span>
                              )}
                            </div>
                            <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                              {human.whyChanged}
                            </p>
                          </div>
                          <div className="text-xs text-slate-500 dark:text-slate-400 shrink-0 sm:text-right">
                            <div>{formatSource(item.source)}</div>
                            <div className="tabular-nums text-[11px]">{formatDateOnly(item.timestamp)}</div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            </div>
          )}

          {/* MODULE 1: INGEST */}
          {page === 'ingest' && (
            <div className="space-y-6">
              <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
                      Ingest Information
                    </h1>
                    <p className="text-xs sm:text-[13px] text-slate-500 dark:text-slate-400 mt-1">
                      Enter a statement, log entry, or configuration update to compare it against stored memories.
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {[
                      {
                        label: '1. Python 3.10 baseline',
                        text: 'Server A uses Python 3.10',
                        src: 'config_file',
                        ts: '2026-01-10T09:00',
                        fmt: 'text' as const,
                      },
                      {
                        label: '2. Migrate to 3.12',
                        text: 'Server A migrated to Python 3.12',
                        src: 'deploy_log',
                        ts: '2026-06-10T10:00',
                        fmt: 'text' as const,
                      },
                      {
                        label: '3. Low-trust claim',
                        text: 'Server A uses Python 3.9',
                        src: 'chat_message',
                        ts: '2026-02-01T11:00',
                        fmt: 'text' as const,
                      },
                    ].map((preset) => (
                      <button
                        key={preset.label}
                        type="button"
                        onClick={() => {
                          setError(null);
                          setRawInput(preset.text);
                          setSource(preset.src);
                          setTimestamp(preset.ts);
                          setInputType(preset.fmt);
                        }}
                        className="px-2.5 py-1.5 text-xs font-medium text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800/70 rounded-lg hover:bg-blue-100 dark:hover:bg-blue-900/60 transition-colors"
                      >
                        {preset.label}
                      </button>
                    ))}
                  </div>
                </div>

                <form onSubmit={handleIngest} className="space-y-4">
                  {(() => {
                    const FORMAT_META: Record<
                      'text' | 'log' | 'json' | 'csv',
                      { placeholder: string; hint: string; sample: string; sampleSource: string; sampleTs: string }
                    > = {
                      text: {
                        placeholder: 'Example: Server A migrated to Python 3.12',
                        hint: 'Natural sentences describing entity state, migrations, dependencies, or tentative plans.',
                        sample: 'Server A migrated to Python 3.12',
                        sampleSource: 'deploy_log',
                        sampleTs: '2026-12-04T10:30',
                      },
                      log: {
                        placeholder:
                          'Example: 2026-12-04 10:30:00 INFO Server-A migrated Python from 3.10 to 3.12',
                        hint: 'One log line per row: YYYY-MM-DD HH:MM:SS LEVEL message (also supports legacy <date> deploy <entity> key=value).',
                        sample: '2026-12-04 10:30:00 INFO Server-A migrated Python from 3.10 to 3.12',
                        sampleSource: 'deploy_log',
                        sampleTs: '2026-12-04T10:30',
                      },
                      json: {
                        placeholder:
                          '{\n  "server": "Server A",\n  "environment": "production",\n  "runtime": { "language": "Python", "version": "3.12" }\n}',
                        hint: 'Supports flat objects, nested configs, arrays of records, entity-keyed maps, and skips null fields.',
                        sample: JSON.stringify(
                          {
                            server: 'Server A',
                            environment: 'production',
                            runtime: { language: 'Python', version: '3.12' },
                          },
                          null,
                          2,
                        ),
                        sampleSource: 'config_file',
                        sampleTs: '2026-12-04T10:30',
                      },
                      csv: {
                        placeholder:
                          'server,environment,language,version\nServer A,production,Python,3.12\nServer B,staging,Node.js,22',
                        hint: 'Supports tabular header CSV (e.g. server,environment,language,version) and EAV (entity,attribute,value) rows.',
                        sample:
                          'server,environment,language,version\nServer A,production,Python,3.12\nServer B,staging,Node.js,22',
                        sampleSource: 'config_file',
                        sampleTs: '2026-12-04T10:30',
                      },
                    };
                    const meta = FORMAT_META[inputType];
                    return (
                      <div>
                        <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                          <label
                            htmlFor="ingest-payload"
                            className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                          >
                            Information Statement or Record
                          </label>
                          <button
                            type="button"
                            onClick={() => {
                              setError(null);
                              setRawInput(meta.sample);
                              setSource(meta.sampleSource);
                              setTimestamp(meta.sampleTs);
                            }}
                            className="text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:underline"
                          >
                            Load {inputType.toUpperCase()} example
                          </button>
                        </div>
                        <textarea
                          id="ingest-payload"
                          rows={inputType === 'json' || inputType === 'csv' ? 5 : 3}
                          value={rawInput}
                          onChange={(e) => {
                            setRawInput(e.target.value);
                            if (error) setError(null);
                          }}
                          placeholder={meta.placeholder}
                          className={`w-full px-3.5 py-2.5 text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100 placeholder:text-slate-400 ${
                            inputType !== 'text' ? 'font-mono text-xs sm:text-[13px]' : ''
                          }`}
                        />
                        <p className="mt-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                          {meta.hint}
                        </p>
                      </div>
                    );
                  })()}

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        Information Source
                      </label>
                      <select
                        value={source}
                        onChange={(e) => setSource(e.target.value)}
                        className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                      >
                        {automatedSourceEntries.map(([key, trust]) => (
                          <option key={key} value={key}>
                            {formatSource(key)} ({Math.round(trust * 100)}%)
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        Input Format
                      </label>
                      <select
                        value={inputType}
                        onChange={(e) => {
                          setError(null);
                          setInputType(e.target.value as any);
                        }}
                        className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                      >
                        <option value="text">Natural Text</option>
                        <option value="log">Deployment Log Line</option>
                        <option value="json">JSON Configuration</option>
                        <option value="csv">CSV Rows</option>
                      </select>
                    </div>

                    <div>
                      <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        Effective Date & Time
                      </label>
                      <input
                        type="datetime-local"
                        value={timestamp}
                        onChange={(e) => setTimestamp(e.target.value)}
                        className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                      />
                    </div>

                    <div className="flex items-end">
                      <button
                        type="submit"
                        disabled={busy}
                        className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 text-xs sm:text-sm font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 transition-colors"
                      >
                        <Upload className="w-4 h-4" strokeWidth={1.75} />
                        <span>{busy ? 'Analyzing...' : 'Analyze & Store'}</span>
                      </button>
                    </div>
                  </div>

                  <label className="inline-flex items-center gap-2 text-xs text-slate-600 dark:text-slate-400">
                    <input
                      type="checkbox"
                      checked={useLlm}
                      disabled={inputType !== 'text' && inputType !== 'log'}
                      onChange={(e) => setUseLlm(e.target.checked)}
                    />
                    <span>
                      {inputType === 'text' || inputType === 'log'
                        ? 'Use AI fact extraction when rules find no match (deterministic rules always decide the outcome)'
                        : `Dedicated deterministic ${inputType.toUpperCase()} parser active (deterministic rules always decide the outcome)`}
                    </span>
                  </label>
                </form>

                {lastDecisions.length > 0 && (
                  <div className="pt-5 border-t border-slate-200 dark:border-slate-800 space-y-4">
                    <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                      Processing Result
                    </h2>
                    {typeof lastDecisions[0]?.metadata?.log_summary === 'string' &&
                      (lastDecisions[0]?.metadata?.log_batch_total_lines ?? 1) > 1 && (
                        <pre className="p-3 rounded-lg bg-slate-50 dark:bg-slate-950/60 border border-slate-200 dark:border-slate-800 text-xs font-mono text-slate-700 dark:text-slate-300 whitespace-pre-wrap">
                          {lastDecisions[0].metadata.log_summary}
                        </pre>
                      )}
                    {lastDecisions.map((dec, idx) => (
                      <DecisionSummaryCard
                        key={idx}
                        decision={dec}
                        fallbackSource={source}
                        sourceTrustMap={sourcesMap}
                        onStoreAnyway={handleOpenStoreAnyway}
                      />
                    ))}
                  </div>
                )}
              </section>

              <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-4">
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                    Link Entity Aliases
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                    Combine alternate names or abbreviations into one primary entity record.
                  </p>
                </div>
                <form onSubmit={handleMergeAlias} className="grid grid-cols-1 sm:grid-cols-3 gap-3.5">
                  <input
                    type="text"
                    value={aliasInput}
                    onChange={(e) => setAliasInput(e.target.value)}
                    placeholder="Alternate name (e.g. srv-a)"
                    className="px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                  />
                  <input
                    type="text"
                    value={aliasTarget}
                    onChange={(e) => setAliasTarget(e.target.value)}
                    placeholder="Primary entity (e.g. Server A)"
                    className="px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                  />
                  <button
                    type="submit"
                    disabled={busy || !aliasInput.trim() || !aliasTarget.trim()}
                    className="px-4 py-2 text-xs sm:text-sm font-medium text-slate-700 dark:text-slate-200 bg-slate-100 dark:bg-slate-800 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 disabled:opacity-50 transition-colors"
                  >
                    Combine Alias
                  </button>
                </form>

                {(state?.aliasSuggestions?.length ?? 0) > 0 && (
                  <div className="pt-4 border-t border-slate-100 dark:border-slate-800 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="text-xs font-semibold text-slate-800 dark:text-slate-200">
                        Possible duplicates ({state?.aliasSuggestions?.length ?? 0})
                      </h3>
                      <span className="text-[11px] text-slate-500 dark:text-slate-400">
                        Similar names were kept separate automatically — review to merge or keep distinct.
                      </span>
                    </div>
                    <div className="space-y-2">
                      {(state?.aliasSuggestions || []).map((sug) => (
                        <div
                          key={sug.id}
                          className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-lg bg-slate-50 dark:bg-slate-950/60 border border-slate-200 dark:border-slate-800 text-xs"
                        >
                          <div className="space-y-0.5">
                            <div className="font-semibold text-slate-900 dark:text-slate-100">
                              {sug.entity_name}{' '}
                              <span className="font-normal text-slate-500 dark:text-slate-400">
                                — possible alias of —
                              </span>{' '}
                              {sug.suggested_entity_name}
                            </div>
                            <div className="text-[11px] text-slate-500 dark:text-slate-400 font-mono">
                              Similarity: {Math.round(sug.score * 100)}% ({sug.score.toFixed(3)})
                            </div>
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleMergeSuggestion(sug)}
                              className="px-3 py-1.5 rounded-md text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50 transition-colors"
                            >
                              Merge
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleDismissSuggestion(sug)}
                              className="px-3 py-1.5 rounded-md text-xs font-medium text-slate-700 dark:text-slate-200 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 transition-colors"
                            >
                              Keep separate
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </section>
            </div>
          )}

          {/* MODULE 1B: MANUAL ENTRY & HUMAN OVERRIDE */}
          {page === 'manual' && (
            <ManualEntryView
              entities={state?.entities || []}
              memories={state?.memories || []}
              graphNodes={state?.graph.nodes || []}
              sourceTrustMap={sourcesMap}
              busy={busy}
              prefill={manualPrefill}
              onClearPrefill={() => setManualPrefill(null)}
              onSubmitOverride={handleSubmitManualOverride}
            />
          )}

          {/* MODULE 2: ENTITY TIMELINE */}
          {page === 'timeline' && (
            <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-6">
              <div>
                <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
                  Entity Timeline
                </h1>
                <p className="text-xs sm:text-[13px] text-slate-500 dark:text-slate-400 mt-1">
                  Inspect how facts evolved chronologically while keeping every historical version intact.
                </p>
              </div>

              {loading ? (
                <div className="h-32 bg-slate-100 dark:bg-slate-800 rounded-xl animate-pulse" />
              ) : !state || state.entities.length === 0 ? (
                <div className="py-12 text-center text-sm text-slate-500 dark:text-slate-400 space-y-3 border border-dashed border-slate-200 dark:border-slate-800 rounded-xl">
                  <p>No entities stored yet.</p>
                  <button
                    type="button"
                    onClick={handleRunGuidedCoreDemo}
                    className="px-4 py-2 text-xs font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 transition-colors"
                  >
                    Run Python 3.10 → 3.12 Demo
                  </button>
                </div>
              ) : (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3.5">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        Find Entity
                      </label>
                      <div className="relative">
                        <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" strokeWidth={1.75} />
                        <input
                          type="text"
                          value={entitySearch}
                          onChange={(e) => setEntitySearch(e.target.value)}
                          placeholder="Search..."
                          className="w-full pl-8 pr-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                        />
                      </div>
                    </div>

                    <div>
                      <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        Entity
                      </label>
                      <select
                        value={selectedEntity}
                        onChange={(e) => setSelectedEntity(e.target.value)}
                        className="w-full px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                      >
                        {(filteredEntities.length ? filteredEntities : state.entities).map((e) => (
                          <option key={e.id} value={e.canonical_name}>
                            {e.canonical_name} ({formatEntityType(e.type)})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        Property
                      </label>
                      <select
                        value={selectedAttr}
                        onChange={(e) => setSelectedAttr(e.target.value)}
                        className="w-full px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                      >
                        {(state.attributesByEntity[selectedEntity] || []).map((a) => (
                          <option key={a} value={a}>
                            {formatAttribute(a)}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        Environment
                      </label>
                      <select
                        value={queryScope}
                        onChange={(e) => setQueryScope(e.target.value)}
                        className="w-full px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                      >
                        <option value="global">Global</option>
                        <option value="prod">Production</option>
                        <option value="staging">Staging</option>
                      </select>
                    </div>

                    <div>
                      <label className="flex items-center gap-1 text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                        <span>Point-in-Time</span>
                        <InfoTooltip text="Optional date (e.g. 2026-03-15) to inspect what MemoryMesh knew at that exact moment." />
                      </label>
                      <div className="relative">
                        <Clock className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" strokeWidth={1.75} />
                        <input
                          type="text"
                          value={asOfDate}
                          onChange={(e) => setAsOfDate(e.target.value)}
                          placeholder="e.g. 2026-03-15"
                          className="w-full pl-8 pr-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                        />
                      </div>
                    </div>
                  </div>

                  {scopedMatches.length > 0 && (
                    <div className="p-4 rounded-xl bg-blue-50/70 dark:bg-blue-950/30 border border-blue-200 dark:border-blue-800/70 space-y-3">
                      <div className="text-xs font-semibold text-blue-900 dark:text-blue-200">
                        {asOfDate.trim()
                          ? `Memory Valid on ${asOfDate.trim()}`
                          : `Active Memory (${formatScope(queryScope)})`}
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                        {scopedMatches.map((m, idx) => (
                          <div
                            key={idx}
                            className="p-4 rounded-lg bg-white dark:bg-slate-900 border border-blue-100 dark:border-slate-800 space-y-3"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-base font-bold text-slate-900 dark:text-slate-100">
                                {formatAttributeValue(m.attribute, m.value)}
                              </span>
                              <span className={`px-2 py-0.5 text-xs font-semibold rounded-md ${statusBadgeStyle(m.status)}`}>
                                {formatStatus(m.status)}
                              </span>
                            </div>
                            <div className="text-xs text-slate-600 dark:text-slate-400">
                              Source: <span className="font-medium text-slate-900 dark:text-slate-200">{formatSource(m.source)}</span>
                              {' · '}
                              Context: <span className="font-medium text-slate-900 dark:text-slate-200">{formatScope(m.scope)}</span>
                            </div>
                            <div className="grid grid-cols-2 gap-3">
                              <ConfidenceMeter label="Confidence" value={m.confidence} />
                              <ConfidenceMeter
                                label="Source Reliability"
                                value={m.source_trust}
                                barColor="bg-slate-700 dark:bg-slate-400"
                              />
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Chronological Timeline */}
                  <div className="space-y-4">
                    <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                      Chronological History ({timelineRows.length})
                    </h2>
                    <div className="relative pl-7 space-y-4">
                      <div
                        aria-hidden="true"
                        className="absolute left-2.5 top-2 bottom-2 w-px bg-slate-200 dark:bg-slate-800"
                      />
                      {timelineRows.map((row) => {
                        const isExpanded = expandedTimelineId === row.id;
                        const isCurrent = row.status === 'current';
                        const isHistorical = row.status === 'historical';
                        const displayStatus =
                          isHistorical && row.valid_to ? 'Historical' : formatStatus(row.status);
                        const timelineAction = row.supersedes_id
                          ? row.rule_id === 'R8'
                            ? 'MODIFY'
                            : 'REPLACE'
                          : row.status === 'plan'
                            ? 'PLAN'
                            : row.status === 'conflict'
                              ? 'FLAG_CONFLICT'
                              : 'ADD';
                        const isManual = row.source === 'manual_override' || row.extractor === 'manual';
                        const canUndo = isManual && isCurrent && !row.later_superseded;
                        const human = buildHumanDecisionExplanation({
                          action: timelineAction,
                          ruleId: row.rule_id,
                          entity: row.entity_name,
                          attribute: row.attribute,
                          value: row.value,
                          previousValue: row.previous_value,
                          source: row.source,
                          scope: row.scope,
                          rawReason: row.reason,
                          assertedBy: row.asserted_by,
                          overrideReason: row.override_reason,
                        });
                        const timelineSummary =
                          isHistorical && !row.supersedes_id
                            ? `${formatAttributeValue(row.attribute, row.value)} was active for ${row.entity_name} from ${formatDateOnly(row.valid_from)} until ${row.valid_to ? formatDateOnly(row.valid_to) : 'it was superseded'}, and is preserved in historical memory.`
                            : human.narrative;
                        return (
                          <div key={row.id} className="relative">
                            <span
                              className={`w-3 h-3 rounded-full absolute -left-[23px] top-5 border-2 border-white dark:border-slate-900 ${
                                isCurrent
                                  ? 'bg-blue-600 dark:bg-blue-400'
                                  : isHistorical
                                    ? 'bg-slate-400 dark:bg-slate-600'
                                    : 'bg-amber-500'
                              }`}
                            />
                            <div
                              onClick={() => setExpandedTimelineId(isExpanded ? null : row.id)}
                              className={`cursor-pointer p-4 rounded-xl border transition-colors ${
                                isCurrent
                                  ? 'border-blue-200 dark:border-blue-800/70 bg-white dark:bg-slate-900 hover:border-blue-300 dark:hover:border-blue-700'
                                  : 'border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/40 hover:bg-white dark:hover:bg-slate-900'
                              }`}
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex items-center gap-2.5 flex-wrap">
                                  <span className="text-base font-bold text-slate-900 dark:text-slate-100">
                                    {formatAttributeValue(row.attribute, row.value)}
                                  </span>
                                  <span className={`px-2 py-0.5 text-xs font-semibold rounded-md ${statusBadgeStyle(row.status)}`}>
                                    {displayStatus}
                                  </span>
                                  {isManual && (
                                    <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-semibold rounded-md bg-blue-50 text-blue-700 border border-blue-200 dark:bg-blue-950/60 dark:text-blue-300 dark:border-blue-800/70">
                                      <UserCheck className="w-3 h-3" strokeWidth={1.75} />
                                      <span>Human-asserted</span>
                                    </span>
                                  )}
                                  <span className="text-xs text-slate-500 dark:text-slate-400">
                                    {formatScope(row.scope)}
                                  </span>
                                </div>
                                <div className="flex items-center gap-3">
                                  {canUndo && (
                                    <button
                                      type="button"
                                      disabled={busy}
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setUndoTarget({
                                          id: row.id,
                                          entity_name: row.entity_name,
                                          attribute: row.attribute,
                                          value: row.value,
                                          scope: row.scope,
                                          asserted_by: row.asserted_by,
                                          supersedes_id: row.supersedes_id,
                                          previous_value: row.previous_value,
                                        });
                                      }}
                                      className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-semibold text-amber-800 dark:text-amber-200 bg-amber-50 dark:bg-amber-950/60 border border-amber-200 dark:border-amber-800/70 rounded-md hover:bg-amber-100 dark:hover:bg-amber-900/60 transition-colors"
                                    >
                                      <RotateCcw className="w-3 h-3" strokeWidth={1.75} />
                                      <span>Undo override</span>
                                    </button>
                                  )}
                                  <div className="text-xs text-slate-500 dark:text-slate-400 font-mono tabular-nums">
                                    {formatDateOnly(row.valid_from)} → {row.valid_to ? formatDateOnly(row.valid_to) : 'Present'}
                                  </div>
                                </div>
                              </div>

                              <div className="mt-3 grid grid-cols-1 sm:grid-cols-4 gap-3 text-xs">
                                <div>
                                  <div className="text-slate-500 dark:text-slate-400">Source</div>
                                  <div className="font-medium text-slate-900 dark:text-slate-200 mt-0.5">
                                    {formatSource(row.source)}
                                  </div>
                                </div>
                                <div>
                                  <div className="text-slate-500 dark:text-slate-400">Recorded On</div>
                                  <div className="font-medium text-slate-900 dark:text-slate-200 mt-0.5">
                                    {formatDateTime(row.recorded_at)}
                                  </div>
                                </div>
                                <ConfidenceMeter label="Confidence" value={row.confidence} />
                                <ConfidenceMeter
                                  label="Reliability"
                                  value={row.source_trust}
                                  barColor="bg-slate-700 dark:bg-slate-400"
                                />
                              </div>

                              {isManual && (
                                <div className="mt-3 p-3 rounded-lg bg-blue-50/70 dark:bg-blue-950/30 border border-blue-200 dark:border-blue-800/70 text-xs space-y-1.5">
                                  <div className="font-mono text-[11px] text-blue-900 dark:text-blue-200">
                                    {typeof row.system_confidence === 'number'
                                      ? `System confidence ${row.system_confidence.toFixed(2)} → Human confidence ${row.confidence.toFixed(2)}`
                                      : `System confidence unavailable → Human confidence ${row.confidence.toFixed(2)}`}
                                  </div>
                                  <div className="flex flex-wrap items-center justify-between gap-2 text-slate-700 dark:text-slate-300">
                                    <div>
                                      <span className="font-semibold text-slate-900 dark:text-slate-100">Asserted by: </span>
                                      {row.asserted_by || 'Human Operator'}
                                    </div>
                                    {(row.override_decision_id || row.decision_id) && (
                                      <button
                                        type="button"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setExpandedDecisionId(row.override_decision_id || row.decision_id || null);
                                          setPage('decisions');
                                        }}
                                        className="text-blue-600 dark:text-blue-400 hover:underline font-medium"
                                      >
                                        View Decision #{row.override_decision_id || row.decision_id} →
                                      </button>
                                    )}
                                  </div>
                                  {(row.override_reason || row.reason) && (
                                    <div className="text-slate-700 dark:text-slate-300">
                                      <span className="font-semibold text-slate-900 dark:text-slate-100">Reason for override: </span>
                                      {row.override_reason || row.reason}
                                    </div>
                                  )}
                                </div>
                              )}

                              {isExpanded && (
                                <div
                                  className="mt-4 pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2 text-xs text-slate-700 dark:text-slate-300"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  <p className="leading-relaxed whitespace-pre-line">{timelineSummary}</p>
                                  <AdvancedTechnicalDrawer>
                                    <div className="font-mono text-[11px] space-y-1">
                                      <div>
                                        Memory ID: #{row.id} · Decision ID: #{row.override_decision_id || row.decision_id || 'N/A'} · Rule: {row.rule_id || 'N/A'} · Extractor: {row.extractor}
                                      </div>
                                      <div>
                                        Valid From: {row.valid_from} · Valid Until: {row.valid_to || 'None'} · Supersedes ID: {row.supersedes_id ?? 'None'}
                                      </div>
                                      <div>
                                        System Confidence: {typeof row.system_confidence === 'number' ? row.system_confidence.toFixed(2) : 'Unavailable'} · Confidence: {row.confidence.toFixed(2)} · Trust: {row.source_trust.toFixed(2)}
                                      </div>
                                      <div>Raw Decision Log: {row.reason || 'Baseline record'}</div>
                                    </div>
                                  </AdvancedTechnicalDrawer>
                                </div>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </>
              )}
            </section>
          )}

          {/* MODULE 3: ASK MEMORY */}
          {page === 'ask' && (
            <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
              <div>
                <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
                  Ask Memory
                </h1>
                <p className="text-xs sm:text-[13px] text-slate-500 dark:text-slate-400 mt-1">
                  Ask natural-language questions about current facts, historical states, or downstream dependencies.
                </p>
              </div>

              <div className="flex flex-wrap gap-2">
                {[
                  'Which Python version does Server A currently use?',
                  'What did Server A run in March?',
                  'What breaks if Server A changes?',
                  'What is Server D running?',
                ].map((sampleQ) => (
                  <button
                    key={sampleQ}
                    type="button"
                    onClick={() => handleAskQuestion(sampleQ)}
                    disabled={busy}
                    className="px-3 py-1.5 text-xs font-medium text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800/70 rounded-lg hover:bg-blue-100 dark:hover:bg-blue-900/60 transition-colors"
                  >
                    {sampleQ}
                  </button>
                ))}
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  handleAskQuestion();
                }}
                className="space-y-3"
              >
                <div className="flex flex-col sm:flex-row gap-3">
                  <input
                    type="text"
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    placeholder="Ask anything stored in MemoryMesh..."
                    className="flex-1 px-3.5 py-2.5 text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                  />
                  <select
                    value={askScope}
                    onChange={(e) => setAskScope(e.target.value)}
                    className="px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                  >
                    <option value="global">Global</option>
                    <option value="prod">Production</option>
                    <option value="staging">Staging</option>
                    <option value="dev">Development</option>
                  </select>
                  <button
                    type="submit"
                    disabled={busy}
                    className="inline-flex items-center justify-center gap-1.5 px-5 py-2.5 text-xs sm:text-sm font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 transition-colors"
                  >
                    <Send className="w-3.5 h-3.5" strokeWidth={1.75} />
                    <span>Ask</span>
                  </button>
                </div>
                <label className="inline-flex items-center gap-2 text-xs text-slate-600 dark:text-slate-400">
                  <input
                    type="checkbox"
                    checked={includePlans}
                    onChange={(e) => setIncludePlans(e.target.checked)}
                  />
                  <span>Include uncertain or planned future updates</span>
                </label>
              </form>

              {chatHistory.length === 0 ? (
                <div className="p-10 rounded-xl border border-dashed border-slate-200 dark:border-slate-800 text-center space-y-2">
                  <MessageSquare className="w-6 h-6 text-slate-400 mx-auto" strokeWidth={1.75} />
                  <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
                    No questions asked yet
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto">
                    Select one of the sample prompts above or type your own question to retrieve verified memories with source citations.
                  </p>
                </div>
              ) : (
                <div className="space-y-4 pt-4 border-t border-slate-100 dark:border-slate-800">
                  {chatHistory.map((turn) => {
                    const ans = turn.response;
                    return (
                      <div
                        key={turn.id}
                        className="space-y-3 p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/50"
                      >
                        <div className="flex justify-end">
                          <div className="px-4 py-2.5 rounded-xl bg-slate-900 dark:bg-blue-600 text-white text-xs sm:text-sm max-w-xl">
                            {turn.question}
                          </div>
                        </div>

                        <div
                          className={`p-4 rounded-xl border space-y-3 ${
                            ans.status === 'conflict'
                              ? 'bg-orange-50 dark:bg-orange-950/40 border-orange-200 dark:border-orange-800/70'
                              : ans.status === 'not_found'
                                ? 'bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-800'
                                : 'bg-white dark:bg-slate-900 border-blue-200 dark:border-blue-800/70'
                          }`}
                        >
                          <p className="text-xs sm:text-sm text-slate-900 dark:text-slate-100 whitespace-pre-line leading-relaxed">
                            {ans.narrative || ans.summary}
                          </p>

                          {ans.dependents?.length > 0 && (
                            <div className="p-3 rounded-lg bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-800/70 text-xs text-amber-900 dark:text-amber-200">
                              <span className="font-semibold">Affected Downstream Systems: </span>
                              {ans.dependents.join(', ')}
                            </div>
                          )}

                          {ans.answers?.length > 0 && (
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
                              {ans.answers.map((item, idx) => (
                                <div
                                  key={idx}
                                  className="p-3.5 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/60 space-y-2.5 text-xs"
                                >
                                  <div className="flex items-start justify-between gap-2">
                                    <div>
                                      {(item.entity || item.attribute_label || item.attribute) && (
                                        <div className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                                          {[
                                            item.entity || ans.entity,
                                            item.attribute_label || (item.attribute ? formatAttribute(item.attribute) : ''),
                                          ]
                                            .filter(Boolean)
                                            .join(' · ')}
                                        </div>
                                      )}
                                      <span className="font-semibold text-slate-900 dark:text-slate-100">
                                        {item.display_value || item.value}
                                      </span>
                                    </div>
                                    <span className={`px-2 py-0.5 rounded-md font-semibold shrink-0 ${statusBadgeStyle(item.status)}`}>
                                      {formatStatus(item.status)}
                                    </span>
                                  </div>
                                  <div className="grid grid-cols-2 gap-2 text-slate-600 dark:text-slate-400">
                                    <div>Source: {item.source_label || formatSource(item.source)}</div>
                                    <div>Context: {formatScope(item.scope)}</div>
                                    <div>Valid From: {formatDateOnly(item.valid_from)}</div>
                                    <div>Valid Until: {item.valid_to ? formatDateOnly(item.valid_to) : 'Present'}</div>
                                  </div>
                                  <div className="grid grid-cols-2 gap-3 pt-1">
                                    <ConfidenceMeter label="Confidence" value={item.confidence} />
                                    <ConfidenceMeter
                                      label="Reliability"
                                      value={item.source_trust}
                                      barColor="bg-slate-700 dark:bg-slate-400"
                                    />
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          )}

          {/* MODULE 4: MEMORY GRAPH */}
          {page === 'graph' && (
            <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6">
              <MemoryGraphCanvas
                nodes={state?.graph.nodes || []}
                edges={state?.graph.edges || []}
                memories={state?.memories || []}
                entities={state?.entities || []}
                selectedNode={selectedGraphNode}
                onSelectNode={setSelectedGraphNode}
                search={graphSearch}
                onSearchChange={setGraphSearch}
                zoom={graphZoom}
                onZoomChange={setGraphZoom}
                onResetView={() => {
                  setGraphZoom(1);
                  setGraphSearch('');
                }}
                onUpdateEntityType={handleUpdateEntityType}
                isDark={theme === 'dark'}
              />
            </section>
          )}

          {/* MODULE 5: CONFLICTS */}
          {page === 'conflicts' && (
            <div className="space-y-6">
              <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
                {[
                  {
                    action: 'REPLACE',
                    desc: 'Newer, trusted information replaces the prior value while preserving it as history.',
                  },
                  {
                    action: 'MODIFY',
                    desc: 'Existing information is refined with additional details while keeping context.',
                  },
                  {
                    action: 'COEXIST',
                    desc: 'Both records remain valid separately in different scopes or multi-value sets.',
                  },
                  {
                    action: 'REJECT',
                    desc: 'Incoming claims with older dates or lower source reliability are not accepted.',
                  },
                ].map((card) => (
                  <div
                    key={card.action}
                    className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-4 space-y-2"
                  >
                    <span className={`inline-block px-2 py-0.5 text-xs font-semibold rounded-md ${actionBadgeStyle(card.action)}`}>
                      {formatAction(card.action)}
                    </span>
                    <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">{card.desc}</p>
                  </div>
                ))}
              </section>

              <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
                      Conflicts & Resolution
                    </h1>
                    <p className="text-xs sm:text-[13px] text-slate-500 dark:text-slate-400 mt-1">
                      Compare competing claims side by side when equally reliable sources disagree.
                    </p>
                  </div>
                  <div className="flex gap-1.5 p-1 rounded-lg bg-slate-100 dark:bg-slate-800">
                    <button
                      type="button"
                      onClick={() => setConflictTab('open')}
                      className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors ${
                        conflictTab === 'open'
                          ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 shadow-sm'
                          : 'text-slate-600 dark:text-slate-400'
                      }`}
                    >
                      Needs Review ({openConflicts.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setConflictTab('resolved')}
                      className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors ${
                        conflictTab === 'resolved'
                          ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 shadow-sm'
                          : 'text-slate-600 dark:text-slate-400'
                      }`}
                    >
                      Resolved ({resolvedConflicts.length})
                    </button>
                  </div>
                </div>

                {conflictTab === 'open' ? (
                  openConflicts.length === 0 ? (
                    <div className="p-6 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800/70 text-emerald-800 dark:text-emerald-200 text-xs sm:text-sm">
                      No open conflicts awaiting review. All detected contradictions are resolved cleanly.
                    </div>
                  ) : (
                    <div className="space-y-5">
                      {openConflicts.map((c) => (
                        <div
                          key={c.id}
                          className="border border-slate-200 dark:border-slate-800 rounded-xl p-5 space-y-4 bg-slate-50/50 dark:bg-slate-950/40"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="text-base font-bold text-slate-900 dark:text-slate-100">
                              {c.entity_name} · {formatAttribute(c.attribute)}
                            </div>
                            <span className="px-2.5 py-0.5 text-xs font-semibold rounded-md bg-orange-50 text-orange-700 border border-orange-200 dark:bg-orange-950/60 dark:text-orange-300 dark:border-orange-800/70">
                              Needs Review · {formatScope(c.scope)}
                            </span>
                          </div>

                          <div className="p-3.5 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-xs text-slate-700 dark:text-slate-300 leading-relaxed">
                            <span className="font-semibold text-slate-900 dark:text-slate-100">
                              Why this needs review:{' '}
                            </span>
                            Both values were reported at the same time by equally reliable sources, so MemoryMesh kept both candidates intact instead of guessing.
                          </div>

                          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            {[
                              { title: 'Existing Information', mem: c.memory_a, choice: 'A' as const },
                              { title: 'Incoming Information', mem: c.memory_b, choice: 'B' as const },
                            ].map(({ title, mem, choice }) => (
                              <div
                                key={choice}
                                className="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-3"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <span className="text-xs font-semibold text-slate-500 dark:text-slate-400">
                                    {title}
                                  </span>
                                  <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                                    {mem ? formatDateTime(mem.valid_from) : '—'}
                                  </span>
                                </div>
                                <div className="text-lg font-bold text-slate-900 dark:text-slate-100">
                                  {mem ? formatAttributeValue(c.attribute, mem.value) : '—'}
                                </div>
                                <div className="text-xs text-slate-600 dark:text-slate-400">
                                  Source:{' '}
                                  <span className="font-medium text-slate-900 dark:text-slate-200">
                                    {formatSource(mem?.source)}
                                  </span>
                                </div>
                                {mem && (
                                  <div className="grid grid-cols-2 gap-3">
                                    <ConfidenceMeter label="Confidence" value={mem.confidence} />
                                    <ConfidenceMeter
                                      label="Reliability"
                                      value={mem.source_trust}
                                      barColor="bg-slate-700 dark:bg-slate-400"
                                    />
                                  </div>
                                )}
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => handleResolveConflict(c.id, choice)}
                                  className="w-full px-3 py-2 text-xs font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 transition-colors"
                                >
                                  Keep {title}
                                </button>
                              </div>
                            ))}
                          </div>

                          <div className="flex justify-end">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleResolveConflict(c.id, 'both_valid_different_scopes')}
                              className="px-4 py-2 text-xs font-semibold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800/70 rounded-lg hover:bg-blue-100 dark:hover:bg-blue-900/60 disabled:opacity-50 transition-colors"
                            >
                              Keep Both Valid in Separate Environments (Production vs. Staging)
                            </button>
                          </div>

                          <AdvancedTechnicalDrawer>
                            <div>Conflict Case ID: #{c.id} · Scope: {c.scope}</div>
                            <div>Candidate A ID: #{c.memory_a?.id ?? 'N/A'} · Candidate B ID: #{c.memory_b?.id ?? 'N/A'}</div>
                          </AdvancedTechnicalDrawer>
                        </div>
                      ))}
                    </div>
                  )
                ) : resolvedConflicts.length === 0 ? (
                  <div className="p-6 rounded-xl bg-slate-50 dark:bg-slate-950/50 border border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400 text-sm">
                    No resolved conflicts recorded yet.
                  </div>
                ) : (
                  <div className="space-y-3">
                    {resolvedConflicts.map((c) => (
                      <div
                        key={c.id}
                        className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/40 space-y-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                            {c.entity_name} · {formatAttribute(c.attribute)}
                          </span>
                          <span className="text-xs text-emerald-700 dark:text-emerald-400 font-semibold">
                            Resolved {formatDateOnly(c.resolved_at)}
                          </span>
                        </div>
                        <p className="text-xs text-slate-600 dark:text-slate-400">
                          {c.memory_a?.value} vs. {c.memory_b?.value} — {c.resolution}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </div>
          )}

          {/* MODULE 6: DECISION LOG */}
          {page === 'decisions' && (
            <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div>
                  <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
                    Decision Log
                  </h1>
                  <p className="text-xs sm:text-[13px] text-slate-500 dark:text-slate-400 mt-1">
                    Complete audit trail explaining every memory addition, update, coexistence, and rejection.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleExportCsv}
                  disabled={!filteredDecisions.length}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-slate-700 dark:text-slate-200 bg-slate-100 dark:bg-slate-800 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 disabled:opacity-50 transition-colors"
                >
                  <Download className="w-3.5 h-3.5" strokeWidth={1.75} />
                  <span>Export CSV</span>
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" strokeWidth={1.75} />
                  <input
                    type="text"
                    value={decisionSearch}
                    onChange={(e) => setDecisionSearch(e.target.value)}
                    placeholder="Search entity, value..."
                    className="w-full pl-8 pr-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                  />
                </div>
                <select
                  value={decisionActionFilter}
                  onChange={(e) => setDecisionActionFilter(e.target.value)}
                  className="px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                >
                  <option value="ALL">All Decisions</option>
                  {['ADD', 'REPLACE', 'MODIFY', 'COEXIST', 'REJECT', 'PLAN', 'FLAG_CONFLICT', 'UNDO'].map((a) => (
                    <option key={a} value={a}>
                      {formatAction(a)}
                    </option>
                  ))}
                </select>
                <select
                  value={decisionEntityFilter}
                  onChange={(e) => setDecisionEntityFilter(e.target.value)}
                  className="px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                >
                  <option value="ALL">All Entities</option>
                  {uniqueDecisionEntities.map((ent) => (
                    <option key={ent} value={ent}>
                      {ent}
                    </option>
                  ))}
                </select>
                <select
                  value={decisionStatusFilter}
                  onChange={(e) => setDecisionStatusFilter(e.target.value)}
                  className="px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                >
                  <option value="ALL">All Statuses</option>
                  <option value="current">Current</option>
                  <option value="historical">Historical</option>
                  <option value="plan">Planned</option>
                  <option value="conflict">Needs Review</option>
                  <option value="rejected">Not Accepted</option>
                </select>
                <input
                  type="date"
                  value={decisionDateFilter}
                  onChange={(e) => setDecisionDateFilter(e.target.value)}
                  className="px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                />
              </div>

              {filteredDecisions.length === 0 ? (
                <div className="py-10 text-center text-sm text-slate-500 dark:text-slate-400 border border-dashed border-slate-200 dark:border-slate-800 rounded-xl">
                  No decision records match your filters.
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 font-medium">
                        <th className="py-2.5 pr-3">Date</th>
                        <th className="py-2.5 pr-3">Entity</th>
                        <th className="py-2.5 pr-3">Previous</th>
                        <th className="py-2.5 pr-3">New</th>
                        <th className="py-2.5 pr-3">Decision</th>
                        <th className="py-2.5 pr-3">Source</th>
                        <th className="py-2.5 pr-3">Status</th>
                        <th className="py-2.5">Explanation</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {filteredDecisions.map((row) => {
                        const open = expandedDecisionId === row.id;
                        const human = buildHumanDecisionExplanation({
                          action: row.action,
                          ruleId: row.rule_id,
                          entity: row.entity_name,
                          attribute: row.attribute,
                          value: row.value,
                          previousValue: row.previous_value,
                          source: row.source,
                          previousSource: row.previous_source,
                          scope: row.scope,
                          rawReason: row.reason,
                          assertedBy: row.asserted_by,
                          overrideReason: row.metadata?.override_reason || row.metadata?.undo_reason,
                          forceReplace: row.metadata?.force_replace,
                        });
                        return (
                          <React.Fragment key={row.id}>
                            <tr className="hover:bg-slate-50 dark:hover:bg-slate-800/40 align-top transition-colors">
                              <td className="py-3 pr-3 tabular-nums text-slate-600 dark:text-slate-400 whitespace-nowrap">
                                {formatDateTime(row.timestamp)}
                              </td>
                              <td className="py-3 pr-3 font-semibold text-slate-900 dark:text-slate-100">
                                {row.entity_name || 'Unstructured Input'}
                                {row.attribute && (
                                  <div className="text-[11px] font-normal text-slate-500 dark:text-slate-400">
                                    {formatAttribute(row.attribute)}
                                  </div>
                                )}
                              </td>
                              <td className="py-3 pr-3 text-slate-500 dark:text-slate-400">
                                {row.previous_value
                                  ? formatAttributeValue(row.attribute, row.previous_value)
                                  : '—'}
                              </td>
                              <td className="py-3 pr-3 font-medium text-slate-900 dark:text-slate-100">
                                {row.value ? formatAttributeValue(row.attribute, row.value) : '—'}
                              </td>
                              <td className="py-3 pr-3">
                                <span className={`px-2 py-0.5 rounded-md font-semibold ${actionBadgeStyle(row.action)}`}>
                                  {formatAction(row.action)}
                                </span>
                              </td>
                              <td className="py-3 pr-3 text-slate-600 dark:text-slate-400">
                                {row.source ? formatSource(row.source) : '—'}
                              </td>
                              <td className="py-3 pr-3">
                                {row.status ? (
                                  <span className={`px-2 py-0.5 rounded-md font-semibold ${statusBadgeStyle(row.status)}`}>
                                    {formatStatus(row.status)}
                                  </span>
                                ) : (
                                  '—'
                                )}
                              </td>
                              <td className="py-3 text-slate-600 dark:text-slate-300 max-w-sm space-y-1">
                                <div className="leading-relaxed">{human.whyChanged}</div>
                                <button
                                  type="button"
                                  onClick={() => setExpandedDecisionId(open ? null : row.id)}
                                  className="text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:underline"
                                >
                                  {open ? 'Hide Advanced Technical Details' : 'Advanced Technical Details'}
                                </button>
                              </td>
                            </tr>
                            {open && (
                              <tr className="bg-slate-50 dark:bg-slate-950/60">
                                <td colSpan={8} className="px-4 py-3 text-xs text-slate-600 dark:text-slate-300 space-y-1.5 font-mono text-[11px]">
                                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                                    <div>
                                      <span className="font-semibold">Rule Fired:</span> {row.rule_id}
                                    </div>
                                    <div>
                                      <span className="font-semibold">Extractor:</span> {row.extractor}
                                    </div>
                                    <div>
                                      <span className="font-semibold">Log ID / Memory ID:</span> #{row.id} / {row.memory_id ?? 'None'}
                                    </div>
                                    <div>
                                      <span className="font-semibold">Confidence / Trust:</span>{' '}
                                      {typeof row.confidence === 'number' ? row.confidence.toFixed(2) : 'N/A'} /{' '}
                                      {typeof row.source_trust === 'number' ? row.source_trust.toFixed(2) : 'N/A'}
                                    </div>
                                    <div>
                                      <span className="font-semibold">System Confidence:</span>{' '}
                                      {typeof row.system_confidence === 'number' ? row.system_confidence.toFixed(2) : 'N/A'}
                                    </div>
                                    <div>
                                      <span className="font-semibold">Asserted By:</span>{' '}
                                      {row.asserted_by || 'Automated'}
                                    </div>
                                    <div>
                                      <span className="font-semibold">Validity Window:</span>{' '}
                                      {row.valid_from || row.timestamp} → {row.valid_to || 'None'}
                                    </div>
                                    <div>
                                      <span className="font-semibold">Affected IDs:</span>{' '}
                                      {(row.affected_memory_ids || []).join(', ') || 'None'}
                                    </div>
                                    {row.metadata?.override_reason && (
                                      <div>
                                        <span className="font-semibold">Override Reason:</span>{' '}
                                        {String(row.metadata.override_reason)}
                                      </div>
                                    )}
                                  </div>
                                  {row.metadata?.entity_resolution && (
                                    <div>
                                      <span className="font-semibold">Entity Resolution:</span>{' '}
                                      input={String(row.metadata.entity_resolution.input_name ?? 'N/A')} · matched=
                                      {String(row.metadata.entity_resolution.matched_entity ?? 'N/A')} · method=
                                      {String(row.metadata.entity_resolution.method ?? 'N/A')} · similarity=
                                      {typeof row.metadata.entity_resolution.similarity_score === 'number'
                                        ? row.metadata.entity_resolution.similarity_score.toFixed(3)
                                        : 'N/A'}
                                      {row.metadata.entity_resolution.suggested_entity
                                        ? ` · suggested=${String(row.metadata.entity_resolution.suggested_entity)}`
                                        : ''}
                                    </div>
                                  )}
                                  <div>
                                    <span className="font-semibold">Original Engine Reason:</span> {row.reason}
                                  </div>
                                  <div>
                                    <span className="font-semibold">Input Statement:</span> {row.input_text}
                                  </div>
                                </td>
                              </tr>
                            )}
                          </React.Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {/* MODULE 7: EVALUATION */}
          {page === 'evaluation' && (
            <EvaluationSuiteView
              mode={evalMode}
              onModeChange={(next) => {
                setEvalMode(next);
              }}
              filterKind={evalFilter}
              onFilterKindChange={(next) => {
                setEvalFilter(next);
                setIsEvalStale(true);
              }}
              dateFrom={evalDateFrom}
              onDateFromChange={(next) => {
                setEvalDateFrom(next);
                setIsEvalStale(true);
              }}
              dateTo={evalDateTo}
              onDateToChange={(next) => {
                setEvalDateTo(next);
                setIsEvalStale(true);
              }}
              evaluateAll={evalAll}
              onEvaluateAllChange={(next) => {
                setEvalAll(next);
                setIsEvalStale(true);
              }}
              evalReport={evalReport}
              isStale={isEvalStale}
              busy={busy}
              onRunEvaluation={() => runEvaluationRequest({ forceRefresh: true })}
              onRefreshEvaluation={() => runEvaluationRequest({ forceRefresh: true })}
              onGoToIngest={() => selectPage('ingest')}
            />
          )}

          {/* MODULE 8: MCP INTEGRATIONS */}
          {page === 'integrations' && (
            <IntegrationsView
              mcpStatus={mcpStatus}
              loading={mcpLoading}
              busy={busy}
              oneTimeToken={mcpOneTimeToken}
              onClearOneTimeToken={() => setMcpOneTimeToken(null)}
              onRefresh={fetchMcpStatus}
              onUpdateSettings={handleUpdateMcpSettings}
              onGenerateToken={handleGenerateMcpToken}
              onRevokeToken={handleRevokeMcpToken}
              onClearActivity={handleClearMcpActivity}
              onNotify={(msg) => notify(msg)}
            />
          )}
        </main>
      </div>

      {/* Reset Confirmation Modal */}
      <ConfirmModal
        open={confirmResetOpen}
        title="Reset all stored memories?"
        description="This clears all entities, timelines, conflict cases, and decision logs from the local database so you can start a fresh demonstration."
        confirmLabel="Reset Memory"
        busy={busy}
        onCancel={() => setConfirmResetOpen(false)}
        onConfirm={handleResetConfirmed}
      />

      {/* Undo Manual Override Modal */}
      <UndoOverrideModal
        target={undoTarget}
        busy={busy}
        onCancel={() => setUndoTarget(null)}
        onConfirm={handleConfirmUndoOverride}
      />

      {/* Non-intrusive Toast Notification */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-5 right-5 z-50 flex items-center gap-2.5 px-4 py-3 rounded-xl bg-slate-900 dark:bg-slate-800 text-white border border-slate-700 shadow-lg text-xs font-medium"
        >
          <CheckCircle2
            className={`w-4 h-4 shrink-0 ${
              toast.kind === 'success' ? 'text-emerald-400' : 'text-blue-400'
            }`}
            strokeWidth={1.75}
          />
          <span>{toast.message}</span>
        </div>
      )}
    </div>
  );
}
