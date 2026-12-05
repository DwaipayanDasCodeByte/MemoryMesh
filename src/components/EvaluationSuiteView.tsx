import React, { useState } from 'react';
import {
  Activity,
  AlertCircle,
  ChevronDown,
  ChevronRight,
  Database,
  Filter,
  FlaskConical,
  Play,
  RefreshCw,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import {
  actionBadgeStyle,
  formatAction,
  formatAttribute,
  formatAttributeValue,
  formatDateTime,
  formatSource,
  formatVerdict,
  verdictBadgeStyle,
} from '../memoryFormatters';
import { ConfidenceMeter, InfoTooltip } from './UiPrimitives';

export type EvaluationMode = 'regression' | 'my_data';

export type MyDataFilterKind =
  | 'recent'
  | 'latest'
  | 'conflicts'
  | 'replacements'
  | 'rejections'
  | 'coexisting'
  | 'manual_overrides'
  | 'undo_operations';

export interface MetricDetail {
  value: number | null;
  numerator: number;
  denominator: number;
  status: 'measured' | 'insufficient_data';
}

export interface EvaluatedRecord {
  id: string;
  decision_id?: number;
  memory_id?: number | null;
  scenario_title: string;
  input_text: string;
  source?: string | null;
  timestamp?: string;
  entity?: string | null;
  attribute?: string | null;
  previous_value?: string | null;
  new_value?: string | null;
  expected_outcome?: string | null;
  actual_outcome: string;
  rule_id: string;
  verdict: string;
  explanation: string;
}

export interface EvalReport {
  mode?: EvaluationMode;
  mode_label?: string;
  data_source?: string;
  evaluated_at?: string;
  data_fingerprint?: string;
  filter_kind?: string;
  filter_label?: string;
  evaluate_all?: boolean;
  empty_state?: boolean;
  empty_reason?: string | null;
  total_stored_decisions?: number;
  cache_hit?: boolean;
  passed: number;
  total: number;
  pass_rate: number | null;
  total_steps?: number;
  passed_steps?: number;
  evaluated_count?: number;
  verifiable_count?: number;
  status_counts?: {
    PASS: number;
    FAIL: number;
    PARTIALLY_VERIFIED: number;
    NOT_VERIFIABLE: number;
    NOT_APPLICABLE: number;
  };
  metrics?: {
    conflict_detection_accuracy: number | null;
    resolution_decision_accuracy: number | null;
    historical_preservation: number | null;
    retrieval_accuracy: number | null;
    provenance_availability: number | null;
    confidence_calibration: number | null;
  };
  metric_details?: Record<string, MetricDetail>;
  operation_counts?: Record<string, number>;
  scenarios: Array<{
    id: number;
    title: string;
    passed: boolean;
    steps: Array<{
      raw_input: string;
      source?: string;
      timestamp?: string;
      expected_action: string;
      actual_action: string;
      rule_id: string;
      reason: string;
      passed: boolean;
      verdict?: string;
    }>;
  }>;
  records?: EvaluatedRecord[];
  regression_extras?: EvaluatedRecord[];
  input_formats?: {
    total_cases: number;
    passed_cases: number;
    overall_accuracy: number;
    categories: Record<string, InputFormatCategory>;
    category_list: InputFormatCategory[];
  };
  demo_checks: Record<string, unknown>;
}

export interface InputFormatCase {
  title: string;
  input_preview: string;
  expected_action: string;
  actual_action: string;
  rule_id: string;
  fact_count: number;
  parsed_ok: boolean;
  extraction_ok: boolean;
  schema_valid: boolean;
  passed: boolean;
  processing_ms: number;
  reason: string;
}

export interface InputFormatCategory {
  category: string;
  label: string;
  total_cases: number;
  passed_cases: number;
  parsing_accuracy: number;
  extraction_accuracy: number;
  schema_validity: number;
  avg_processing_ms: number;
  error_rate: number;
  cases: InputFormatCase[];
}

interface EvaluationSuiteViewProps {
  mode: EvaluationMode;
  onModeChange: (nextMode: EvaluationMode) => void;
  filterKind: MyDataFilterKind;
  onFilterKindChange: (next: MyDataFilterKind) => void;
  dateFrom: string;
  onDateFromChange: (next: string) => void;
  dateTo: string;
  onDateToChange: (next: string) => void;
  evaluateAll: boolean;
  onEvaluateAllChange: (next: boolean) => void;
  evalReport: EvalReport | null;
  isStale: boolean;
  busy: boolean;
  onRunEvaluation: () => void;
  onRefreshEvaluation: () => void;
  onGoToIngest: () => void;
}

const FILTER_OPTIONS: Array<{ value: MyDataFilterKind; label: string }> = [
  { value: 'recent', label: 'All recent activity' },
  { value: 'latest', label: 'Latest ingestion' },
  { value: 'conflicts', label: 'Conflict decisions' },
  { value: 'replacements', label: 'Replacements' },
  { value: 'rejections', label: 'Rejections' },
  { value: 'coexisting', label: 'Coexisting memories' },
  { value: 'manual_overrides', label: 'Manual overrides' },
  { value: 'undo_operations', label: 'Undo operations' },
];

const METRIC_CONFIG = [
  {
    key: 'conflict_detection_accuracy',
    label: 'Conflict Detection',
    tip: 'Percentage of conflicting updates correctly flagged, replaced, modified, or rejected.',
  },
  {
    key: 'resolution_decision_accuracy',
    label: 'Resolution Accuracy',
    tip: 'Percentage of verifiable decisions whose recorded outcome matches independent deterministic replay.',
  },
  {
    key: 'historical_preservation',
    label: 'History Preservation',
    tip: 'Verifies superseded or undone records remain intact in history with closed validity dates.',
  },
  {
    key: 'retrieval_accuracy',
    label: 'Retrieval Accuracy',
    tip: 'Accuracy of read-only current, temporal, and dependency retrieval queries against evaluated entities.',
  },
  {
    key: 'provenance_availability',
    label: 'Provenance Tracking',
    tip: 'Percentage of active/historical memories linked to verifiable source records.',
  },
  {
    key: 'confidence_calibration',
    label: 'Confidence Calibration',
    tip: 'Verifies tentative plans stay low-confidence (<= 0.40) while confirmed records remain high (>= 0.70).',
  },
] as const;

export function EvaluationSuiteView({
  mode,
  onModeChange,
  filterKind,
  onFilterKindChange,
  dateFrom,
  onDateFromChange,
  dateTo,
  onDateToChange,
  evaluateAll,
  onEvaluateAllChange,
  evalReport,
  isStale,
  busy,
  onRunEvaluation,
  onRefreshEvaluation,
  onGoToIngest,
}: EvaluationSuiteViewProps) {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [expandedFormatCat, setExpandedFormatCat] = useState<string | null>(null);

  const reportMatchesMode = evalReport && (evalReport.mode || 'regression') === mode;
  const activeReport = reportMatchesMode ? evalReport : null;
  const isMyData = mode === 'my_data';

  const statusCounts = activeReport?.status_counts || {
    PASS: 0,
    FAIL: 0,
    PARTIALLY_VERIFIED: 0,
    NOT_VERIFIABLE: 0,
    NOT_APPLICABLE: 0,
  };

  const recordsToDisplay: EvaluatedRecord[] = activeReport
    ? isMyData
      ? activeReport.records || []
      : [...(activeReport.records || []), ...(activeReport.regression_extras || [])]
    : [];

  return (
    <div className="space-y-6">
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
        {/* Header & Primary Action */}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
              Evaluation Suite
            </h1>
            <p className="text-xs sm:text-[13px] text-slate-500 dark:text-slate-400 max-w-2xl">
              {isMyData
                ? 'Evaluates newly ingested memories, updates, rejections, manual overrides, and undo operations from the live MemoryMesh database without altering stored records.'
                : 'Executes all 13 deterministic conflict, temporal, retrieval, and human override regression checks inside an isolated SQLite test database.'}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onRefreshEvaluation}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3.5 py-2.5 text-xs font-medium text-slate-700 dark:text-slate-200 bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 disabled:opacity-50 transition-colors"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${busy ? 'animate-spin' : ''}`} strokeWidth={1.75} />
              <span>Refresh Data</span>
            </button>

            <button
              type="button"
              onClick={onRunEvaluation}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-4 py-2.5 text-xs sm:text-sm font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 disabled:opacity-50 transition-colors"
            >
              <Play className="w-4 h-4" strokeWidth={1.75} />
              <span>
                {busy
                  ? 'Evaluating...'
                  : isMyData
                    ? 'Evaluate My Data'
                    : 'Run Regression Suite'}
              </span>
            </button>
          </div>
        </div>

        {/* Evaluation Mode Switcher */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-1.5 rounded-xl bg-slate-100 dark:bg-slate-950 border border-slate-200 dark:border-slate-800">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 w-full">
            <button
              type="button"
              onClick={() => onModeChange('my_data')}
              className={`flex items-center justify-center sm:justify-start gap-2.5 px-4 py-2.5 rounded-lg text-xs font-semibold transition-all ${
                isMyData
                  ? 'bg-white dark:bg-slate-900 text-blue-700 dark:text-blue-400 shadow-sm border border-slate-200 dark:border-slate-700'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
              }`}
            >
              <Database className="w-4 h-4 shrink-0" strokeWidth={1.75} />
              <div className="text-left">
                <div>My Data Evaluation</div>
                <div className="text-[11px] font-normal text-slate-500 dark:text-slate-400">
                  Verify live ingested memories & overrides (read-only)
                </div>
              </div>
            </button>

            <button
              type="button"
              onClick={() => onModeChange('regression')}
              className={`flex items-center justify-center sm:justify-start gap-2.5 px-4 py-2.5 rounded-lg text-xs font-semibold transition-all ${
                mode === 'regression'
                  ? 'bg-white dark:bg-slate-900 text-blue-700 dark:text-blue-400 shadow-sm border border-slate-200 dark:border-slate-700'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
              }`}
            >
              <FlaskConical className="w-4 h-4 shrink-0" strokeWidth={1.75} />
              <div className="text-left">
                <div>Standard Regression</div>
                <div className="text-[11px] font-normal text-slate-500 dark:text-slate-400">
                  13 predefined test scenarios in isolated DB
                </div>
              </div>
            </button>
          </div>
        </div>

        {/* My Data Filters */}
        {isMyData && (
          <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-950/50 border border-slate-200 dark:border-slate-800 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-700 dark:text-slate-300">
                <Filter className="w-3.5 h-3.5 text-slate-500" strokeWidth={1.75} />
                <span>Evaluation Scope & Filters</span>
              </div>
              <label className="inline-flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={evaluateAll}
                  onChange={(e) => onEvaluateAllChange(e.target.checked)}
                  className="rounded border-slate-300 dark:border-slate-700 text-blue-600 focus:ring-blue-500"
                />
                <span>Evaluate all eligible records</span>
              </label>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label className="block text-[11px] font-medium text-slate-500 dark:text-slate-400 mb-1">
                  Activity Filter
                </label>
                <select
                  value={filterKind}
                  onChange={(e) => onFilterKindChange(e.target.value as MyDataFilterKind)}
                  aria-label="Evaluation activity filter"
                  className="w-full px-3 py-2 text-xs bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                >
                  {FILTER_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-[11px] font-medium text-slate-500 dark:text-slate-400 mb-1">
                  From Date
                </label>
                <input
                  type="date"
                  value={dateFrom}
                  onChange={(e) => onDateFromChange(e.target.value)}
                  aria-label="Filter from date"
                  className="w-full px-3 py-2 text-xs bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                />
              </div>

              <div>
                <label className="block text-[11px] font-medium text-slate-500 dark:text-slate-400 mb-1">
                  To Date
                </label>
                <input
                  type="date"
                  value={dateTo}
                  onChange={(e) => onDateToChange(e.target.value)}
                  aria-label="Filter to date"
                  className="w-full px-3 py-2 text-xs bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
                />
              </div>
            </div>
          </div>
        )}

        {/* Stale Cache Notice */}
        {isStale && isMyData && activeReport && (
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800/70 text-xs text-amber-800 dark:text-amber-300">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 shrink-0" strokeWidth={1.75} />
              <span>
                Memory data has changed since this evaluation ran. Refresh to evaluate the latest stored records.
              </span>
            </div>
            <button
              type="button"
              onClick={onRefreshEvaluation}
              disabled={busy}
              className="px-3 py-1.5 font-semibold rounded-md bg-amber-600 text-white hover:bg-amber-700 disabled:opacity-50 transition-colors"
            >
              Refresh Now
            </button>
          </div>
        )}

        {/* Evaluation Results */}
        {activeReport ? (
          <div className="space-y-6">
            {/* Metadata Info Strip */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 p-3.5 rounded-xl bg-slate-50 dark:bg-slate-950/50 border border-slate-200 dark:border-slate-800 text-xs">
              <div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400">Evaluation Mode</div>
                <div className="font-semibold text-slate-900 dark:text-slate-100 mt-0.5">
                  {activeReport.mode_label || (isMyData ? 'My Data Evaluation' : 'Standard Regression')}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400">Data Source</div>
                <div className="font-semibold text-slate-900 dark:text-slate-100 mt-0.5">
                  {activeReport.data_source ||
                    (isMyData
                      ? 'Live MemoryMesh Database (Read-Only)'
                      : 'Isolated SQLite Test Database')}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400">Records Evaluated</div>
                <div className="font-semibold tabular-nums text-slate-900 dark:text-slate-100 mt-0.5">
                  {activeReport.evaluated_count ?? recordsToDisplay.length} records
                  {isMyData && (
                    <span className="font-normal text-slate-500 dark:text-slate-400">
                      {' '}
                      ({activeReport.verifiable_count ?? 0} verifiable)
                    </span>
                  )}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400">Last Executed</div>
                <div className="font-semibold text-slate-900 dark:text-slate-100 mt-0.5">
                  {formatDateTime(activeReport.evaluated_at)}
                  <span className="ml-2 text-[11px] font-medium text-emerald-700 dark:text-emerald-400">
                    • {isStale && isMyData ? 'Stale' : activeReport.empty_state ? 'No matching data' : 'Up to date'}
                  </span>
                </div>
              </div>
            </div>

            {activeReport.empty_state ? (
              <div className="p-10 rounded-xl border border-dashed border-slate-200 dark:border-slate-800 text-center space-y-3">
                <Database className="w-7 h-7 text-slate-400 mx-auto" strokeWidth={1.75} />
                <div className="space-y-1">
                  <p className="text-sm font-semibold text-slate-800 dark:text-slate-200">
                    No live records available to evaluate
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto">
                    {activeReport.empty_reason ||
                      'Ingest new information or adjust your filter settings to evaluate live MemoryMesh records.'}
                  </p>
                </div>
                <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={onGoToIngest}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 transition-colors"
                  >
                    <Upload className="w-3.5 h-3.5" strokeWidth={1.75} />
                    <span>Go to Ingest</span>
                  </button>
                  {filterKind !== 'recent' || dateFrom || dateTo ? (
                    <button
                      type="button"
                      onClick={() => {
                        onFilterKindChange('recent');
                        onDateFromChange('');
                        onDateToChange('');
                        onEvaluateAllChange(true);
                      }}
                      className="px-3.5 py-2 text-xs font-medium text-slate-700 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 transition-colors"
                    >
                      Show All Eligible Records
                    </button>
                  ) : null}
                </div>
              </div>
            ) : (
              <>
                {/* Top KPI Cards */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3.5">
                  <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/50">
                    <div className="text-xs text-slate-500 dark:text-slate-400">
                      {isMyData ? 'Verifiable Passed' : 'Scenarios Passed'}
                    </div>
                    <div className="text-2xl font-bold tabular-nums text-slate-900 dark:text-slate-100 mt-1">
                      {activeReport.passed} / {activeReport.total}
                    </div>
                  </div>

                  <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/50">
                    <div className="text-xs text-slate-500 dark:text-slate-400">Overall Pass Rate</div>
                    <div
                      className={`text-2xl font-bold tabular-nums mt-1 ${
                        activeReport.pass_rate === null
                          ? 'text-slate-500 dark:text-slate-400 text-base pt-1'
                          : activeReport.pass_rate >= 90
                            ? 'text-emerald-700 dark:text-emerald-400'
                            : 'text-amber-700 dark:text-amber-400'
                      }`}
                    >
                      {activeReport.pass_rate !== null
                        ? `${activeReport.pass_rate}%`
                        : 'Insufficient data'}
                    </div>
                  </div>

                  <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/50">
                    <div className="text-xs text-slate-500 dark:text-slate-400">
                      {isMyData ? 'Verification Breakdown' : 'Steps Verified'}
                    </div>
                    {isMyData ? (
                      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-xs font-semibold tabular-nums">
                        <span className="text-emerald-700 dark:text-emerald-400">
                          {statusCounts.PASS} Pass
                        </span>
                        <span className="text-rose-700 dark:text-rose-400">
                          {statusCounts.FAIL} Fail
                        </span>
                        {statusCounts.NOT_VERIFIABLE > 0 && (
                          <span className="text-slate-500 dark:text-slate-400">
                            {statusCounts.NOT_VERIFIABLE} Unverified
                          </span>
                        )}
                      </div>
                    ) : (
                      <div className="text-2xl font-bold tabular-nums text-slate-900 dark:text-slate-100 mt-1">
                        {activeReport.passed_steps ?? activeReport.passed} /{' '}
                        {activeReport.total_steps ?? activeReport.total}
                      </div>
                    )}
                  </div>

                  <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/50">
                    <div className="text-xs text-slate-500 dark:text-slate-400">History Preserved</div>
                    <div className="text-2xl font-bold tabular-nums text-blue-700 dark:text-blue-400 mt-1">
                      {activeReport.metrics?.historical_preservation !== null &&
                      activeReport.metrics?.historical_preservation !== undefined ? (
                        `${activeReport.metrics.historical_preservation}%`
                      ) : (
                        <span className="text-sm font-medium text-slate-500 dark:text-slate-400">
                          Insufficient data
                        </span>
                      )}
                    </div>
                  </div>
                </div>

                {/* Quality Metrics Grid */}
                {activeReport.metrics && (
                  <div className="p-5 rounded-xl border border-slate-200 dark:border-slate-800 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                        Measured Quality Metrics
                      </h2>
                      <span className="text-[11px] text-slate-500 dark:text-slate-400">
                        {isMyData
                          ? 'Calculated strictly from verifiable live records (read-only)'
                          : 'Measured across isolated regression fixtures'}
                      </span>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
                      {METRIC_CONFIG.map((cfg) => {
                        const detail = activeReport.metric_details?.[cfg.key];
                        const val = detail ? detail.value : (activeReport.metrics as any)?.[cfg.key];
                        const hasData = val !== null && val !== undefined && (!detail || detail.denominator > 0);
                        return (
                          <div
                            key={cfg.key}
                            className="p-3.5 rounded-lg bg-slate-50 dark:bg-slate-950/50 border border-slate-200 dark:border-slate-800 space-y-1.5"
                          >
                            {hasData ? (
                              <>
                                <ConfidenceMeter
                                  label={cfg.label}
                                  value={Number(val) / 100}
                                  tooltip={cfg.tip}
                                />
                                {detail && (
                                  <div className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                                    {detail.numerator} / {detail.denominator} verified
                                  </div>
                                )}
                              </>
                            ) : (
                              <div className="space-y-1">
                                <div className="flex items-center justify-between text-xs gap-2">
                                  <span className="text-slate-500 dark:text-slate-400 inline-flex items-center gap-1">
                                    <span>{cfg.label}</span>
                                    <InfoTooltip text={cfg.tip} label={cfg.label} />
                                  </span>
                                  <span className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                                    Insufficient evaluation data
                                  </span>
                                </div>
                                <div className="h-1.5 w-full bg-slate-200/70 dark:bg-slate-800 rounded-sm" />
                                <div className="text-[11px] text-slate-400 dark:text-slate-500">
                                  0 verifiable records in current selection
                                </div>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {/* Input Format Pipeline Benchmark (4 Separate Categories) */}
                {activeReport.input_formats && activeReport.input_formats.category_list?.length > 0 && (
                  <div className="p-5 rounded-xl border border-slate-200 dark:border-slate-800 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                          Input Format Pipeline Benchmark
                        </h2>
                        <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                          Measured parsing, extraction accuracy, schema validity, latency, and error rates across all 4 input formats.
                        </p>
                      </div>
                      <span className="text-xs font-semibold tabular-nums text-emerald-700 dark:text-emerald-400">
                        {activeReport.input_formats.passed_cases} / {activeReport.input_formats.total_cases} cases passed ({activeReport.input_formats.overall_accuracy}%)
                      </span>
                    </div>

                    <div className="overflow-x-auto">
                      <table className="w-full text-left border-collapse text-xs">
                        <thead>
                          <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 font-medium">
                            <th className="py-2 pr-3">Input Format</th>
                            <th className="py-2 pr-3">Cases Passed</th>
                            <th className="py-2 pr-3">Parsing Accuracy</th>
                            <th className="py-2 pr-3">Extraction Accuracy</th>
                            <th className="py-2 pr-3">Schema Validity</th>
                            <th className="py-2 pr-3">Avg Latency</th>
                            <th className="py-2 pr-3">Error Rate</th>
                            <th className="py-2">Cases</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                          {activeReport.input_formats.category_list.map((cat) => {
                            const isOpen = expandedFormatCat === cat.category;
                            return (
                              <React.Fragment key={cat.category}>
                                <tr className="hover:bg-slate-50 dark:hover:bg-slate-800/40 transition-colors">
                                  <td className="py-2.5 pr-3 font-semibold text-slate-900 dark:text-slate-100 whitespace-nowrap">
                                    {cat.label}
                                  </td>
                                  <td className="py-2.5 pr-3 tabular-nums text-slate-700 dark:text-slate-300">
                                    {cat.passed_cases} / {cat.total_cases}
                                  </td>
                                  <td className="py-2.5 pr-3 tabular-nums font-medium text-emerald-700 dark:text-emerald-400">
                                    {cat.parsing_accuracy}%
                                  </td>
                                  <td className="py-2.5 pr-3 tabular-nums font-medium text-emerald-700 dark:text-emerald-400">
                                    {cat.extraction_accuracy}%
                                  </td>
                                  <td className="py-2.5 pr-3 tabular-nums font-medium text-blue-700 dark:text-blue-400">
                                    {cat.schema_validity}%
                                  </td>
                                  <td className="py-2.5 pr-3 tabular-nums text-slate-600 dark:text-slate-400">
                                    {cat.avg_processing_ms} ms
                                  </td>
                                  <td className="py-2.5 pr-3 tabular-nums text-slate-600 dark:text-slate-400">
                                    {cat.error_rate}%
                                  </td>
                                  <td className="py-2.5">
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setExpandedFormatCat(isOpen ? null : cat.category)
                                      }
                                      className="inline-flex items-center gap-1 text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:underline whitespace-nowrap"
                                    >
                                      {isOpen ? (
                                        <ChevronDown className="w-3.5 h-3.5" strokeWidth={1.75} />
                                      ) : (
                                        <ChevronRight className="w-3.5 h-3.5" strokeWidth={1.75} />
                                      )}
                                      <span>{isOpen ? 'Hide' : 'Inspect'}</span>
                                    </button>
                                  </td>
                                </tr>
                                {isOpen && (
                                  <tr className="bg-slate-50 dark:bg-slate-950/60">
                                    <td colSpan={8} className="px-4 py-3">
                                      <div className="space-y-2">
                                        {cat.cases.map((c, idx) => (
                                          <div
                                            key={idx}
                                            className="flex flex-wrap items-center justify-between gap-2 text-[11px] border-b last:border-b-0 border-slate-200/70 dark:border-slate-800 pb-1.5 last:pb-0"
                                          >
                                            <div className="min-w-0">
                                              <span className="font-semibold text-slate-900 dark:text-slate-100">
                                                {c.title}
                                              </span>{' '}
                                              <span className="font-mono text-slate-500 dark:text-slate-400">
                                                ({c.input_preview})
                                              </span>
                                            </div>
                                            <div className="flex items-center gap-2 shrink-0 tabular-nums">
                                              <span className="text-slate-500 dark:text-slate-400">
                                                {c.rule_id} · {c.processing_ms} ms
                                              </span>
                                              <span
                                                className={`px-1.5 py-0.5 rounded font-semibold ${verdictBadgeStyle(
                                                  c.passed ? 'PASS' : 'FAIL',
                                                )}`}
                                              >
                                                {c.passed ? 'PASS' : 'FAIL'}
                                              </span>
                                            </div>
                                          </div>
                                        ))}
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
                  </div>
                )}

                {/* Evaluated Records Table */}
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 font-medium">
                        <th className="py-2.5 pr-3">Scenario</th>
                        <th className="py-2.5 pr-3">Input Statement</th>
                        <th className="py-2.5 pr-3">Source</th>
                        <th className="py-2.5 pr-3">Entity & Property</th>
                        <th className="py-2.5 pr-3">Previous → New</th>
                        <th className="py-2.5 pr-3">Expected</th>
                        <th className="py-2.5 pr-3">Actual</th>
                        <th className="py-2.5 pr-3">Result</th>
                        <th className="py-2.5">Details</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {recordsToDisplay.map((rec) => {
                        const isOpen = expandedId === rec.id;
                        const prevDisplay = rec.previous_value
                          ? formatAttributeValue(rec.attribute, rec.previous_value)
                          : null;
                        const newDisplay = rec.new_value
                          ? formatAttributeValue(rec.attribute, rec.new_value)
                          : null;
                        const unverifiableExpected =
                          rec.verdict === 'NOT_VERIFIABLE' ||
                          rec.expected_outcome === 'Not independently verified';

                        return (
                          <React.Fragment key={rec.id}>
                            <tr className="hover:bg-slate-50 dark:hover:bg-slate-800/40 align-top transition-colors">
                              <td className="py-3 pr-3 font-medium text-slate-900 dark:text-slate-100 whitespace-nowrap">
                                {rec.scenario_title}
                              </td>
                              <td className="py-3 pr-3 text-slate-600 dark:text-slate-400 max-w-xs">
                                <div className="line-clamp-2">{rec.input_text}</div>
                              </td>
                              <td className="py-3 pr-3 text-slate-600 dark:text-slate-400 whitespace-nowrap">
                                {rec.source ? formatSource(rec.source) : '—'}
                              </td>
                              <td className="py-3 pr-3 text-slate-700 dark:text-slate-300 whitespace-nowrap">
                                <div className="font-medium">{rec.entity || 'Unstructured Input'}</div>
                                {rec.attribute && (
                                  <div className="text-[11px] text-slate-500 dark:text-slate-400">
                                    {formatAttribute(rec.attribute)}
                                  </div>
                                )}
                              </td>
                              <td className="py-3 pr-3 text-slate-700 dark:text-slate-300 whitespace-nowrap">
                                {prevDisplay && newDisplay ? (
                                  <span>
                                    <span className="text-slate-500 dark:text-slate-400">{prevDisplay}</span>
                                    {' → '}
                                    <span className="font-medium text-slate-900 dark:text-slate-100">
                                      {newDisplay}
                                    </span>
                                  </span>
                                ) : newDisplay ? (
                                  <span className="font-medium text-slate-900 dark:text-slate-100">
                                    {newDisplay}
                                  </span>
                                ) : (
                                  '—'
                                )}
                              </td>
                              <td className="py-3 pr-3 whitespace-nowrap">
                                {unverifiableExpected ? (
                                  <span className="text-slate-500 dark:text-slate-400 italic">
                                    Not independently verified
                                  </span>
                                ) : (
                                  <span className="text-slate-700 dark:text-slate-300 font-medium">
                                    {formatAction(rec.expected_outcome)}
                                  </span>
                                )}
                              </td>
                              <td className="py-3 pr-3 whitespace-nowrap">
                                <span
                                  className={`px-2 py-0.5 rounded-md font-semibold ${actionBadgeStyle(
                                    rec.actual_outcome,
                                  )}`}
                                >
                                  {formatAction(rec.actual_outcome)}
                                </span>
                              </td>
                              <td className="py-3 pr-3 whitespace-nowrap">
                                <span
                                  className={`px-2 py-0.5 rounded-md font-semibold ${verdictBadgeStyle(
                                    rec.verdict,
                                  )}`}
                                >
                                  {formatVerdict(rec.verdict)}
                                </span>
                              </td>
                              <td className="py-3">
                                <button
                                  type="button"
                                  onClick={() => setExpandedId(isOpen ? null : rec.id)}
                                  className="inline-flex items-center gap-1 text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:underline whitespace-nowrap"
                                >
                                  {isOpen ? (
                                    <ChevronDown className="w-3.5 h-3.5" strokeWidth={1.75} />
                                  ) : (
                                    <ChevronRight className="w-3.5 h-3.5" strokeWidth={1.75} />
                                  )}
                                  <span>{isOpen ? 'Hide' : 'Inspect'}</span>
                                </button>
                              </td>
                            </tr>
                            {isOpen && (
                              <tr className="bg-slate-50 dark:bg-slate-950/60">
                                <td colSpan={9} className="px-4 py-3 space-y-2">
                                  <div className="text-xs text-slate-700 dark:text-slate-200 leading-relaxed">
                                    {rec.explanation}
                                  </div>
                                  <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400 flex flex-wrap gap-x-5 gap-y-1">
                                    <span>Rule: {rec.rule_id}</span>
                                    {rec.timestamp && <span>Timestamp: {rec.timestamp}</span>}
                                    {rec.decision_id !== undefined && (
                                      <span>Decision ID: #{rec.decision_id}</span>
                                    )}
                                    {rec.memory_id !== undefined && rec.memory_id !== null && (
                                      <span>Memory ID: #{rec.memory_id}</span>
                                    )}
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
              </>
            )}
          </div>
        ) : (
          <div className="p-10 rounded-xl border border-dashed border-slate-200 dark:border-slate-800 text-center space-y-2">
            <Activity className="w-6 h-6 text-slate-400 mx-auto" strokeWidth={1.75} />
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
              {isMyData ? 'Ready to evaluate your live MemoryMesh data' : 'Ready to run regression suite'}
            </p>
            <p className="text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto">
              {isMyData
                ? 'Click Evaluate My Data to replay and verify your stored decisions against deterministic rules in read-only mode.'
                : 'Click Run Regression Suite to execute all 13 predefined scenarios plus manual override verification checks.'}
            </p>
          </div>
        )}
      </section>

      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-4">
        <div className="flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 text-blue-600 dark:text-blue-400" strokeWidth={1.75} />
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Illustrative Reference Examples
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
              Static examples demonstrating how each deterministic conflict rule behaves.
            </p>
          </div>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5 text-xs">
          {[
            {
              action: 'REPLACE',
              ex: '"Server A uses Python 3.10" → "Server A migrated to Python 3.12"',
              outcome: 'Updates current memory to 3.12 and preserves 3.10 in historical records.',
            },
            {
              action: 'MODIFY',
              ex: '"Server D uses Postgres 15" → "Server D uses Postgres 15.4"',
              outcome: 'Refines the existing memory with higher precision while retaining history.',
            },
            {
              action: 'COEXIST',
              ex: '"Server A uses Python 3.12" + "Staging uses Python 3.10"',
              outcome: 'Preserves both facts simultaneously in separate environment scopes.',
            },
            {
              action: 'REJECT',
              ex: '"Server A uses Python 3.9" from low-trust Chat Message',
              outcome: 'Rejects stale or lower-trust claims without altering verified active truth.',
            },
          ].map((ref) => (
            <div
              key={ref.action}
              className="p-4 rounded-xl bg-slate-50 dark:bg-slate-950/50 border border-slate-200 dark:border-slate-800 space-y-1.5"
            >
              <span className={`inline-block px-2 py-0.5 rounded-md font-semibold ${actionBadgeStyle(ref.action)}`}>
                {formatAction(ref.action)}
              </span>
              <div className="text-slate-900 dark:text-slate-100 font-medium pt-0.5">{ref.ex}</div>
              <div className="text-slate-600 dark:text-slate-400 leading-relaxed">{ref.outcome}</div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
