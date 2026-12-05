import React from 'react';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cpu,
  FileSearch,
  GitMerge,
  History,
  ShieldCheck,
  UserCheck,
} from 'lucide-react';
import {
  actionBadgeStyle,
  buildHumanDecisionExplanation,
  formatAction,
  formatAttribute,
  formatAttributeValue,
  formatEntityType,
  formatPercent,
  formatScope,
  formatSource,
} from '../memoryFormatters';
import { AdvancedTechnicalDrawer, ConfidenceMeter } from './UiPrimitives';

export interface IngestDecision {
  decision_id?: number | null;
  action: string;
  rule_id: string;
  reason: string;
  extractor: string;
  warnings: string[];
  memory_id?: number | null;
  affected_memory_ids?: number[];
  extracted_fact?: {
    entity?: string | null;
    entity_type?: string | null;
    attribute?: string | null;
    value?: string | null;
    scope?: string;
    confidence?: number;
    system_confidence?: number | null;
    asserted_by?: string | null;
    hedged?: boolean;
    timestamp?: string;
    source?: string;
  } | null;
  previous_value?: string | null;
  previous_source?: string | null;
  contradiction_detected?: boolean;
  system_confidence?: number | null;
  asserted_by?: string | null;
  override_reason?: string | null;
  force_replace?: boolean | null;
  metadata?: Record<string, any> | null;
}

export function DecisionSummaryCard({
  decision,
  fallbackSource,
  sourceTrustMap,
  onStoreAnyway,
}: {
  decision: IngestDecision;
  fallbackSource: string;
  sourceTrustMap: Record<string, number>;
  onStoreAnyway?: (decision: IngestDecision) => void;
}) {
  const ef = decision.extracted_fact;
  const activeSource = ef?.source || fallbackSource;
  const trustVal = sourceTrustMap[activeSource] ?? (activeSource === 'manual_override' ? 1.0 : 0.6);
  const attrLabel = formatAttribute(ef?.attribute);
  const extractedDisplay =
    ef?.attribute && ef?.value
      ? formatAttributeValue(ef.attribute, ef.value)
      : 'No structured fact found';
  const prevDisplay = decision.previous_value
    ? formatAttributeValue(ef?.attribute, decision.previous_value)
    : null;
  const isManual = activeSource === 'manual_override' || decision.rule_id === 'MANUAL';
  const assertedBy = decision.asserted_by || ef?.asserted_by || (decision.metadata?.asserted_by as string | undefined) || null;
  const overrideReason = decision.override_reason || (decision.metadata?.override_reason as string | undefined) || null;
  const sysConf =
    typeof ef?.system_confidence === 'number'
      ? ef.system_confidence
      : typeof decision.system_confidence === 'number'
        ? decision.system_confidence
        : typeof decision.metadata?.system_confidence === 'number'
          ? decision.metadata.system_confidence
          : null;
  const isForceReplace = Boolean(decision.force_replace ?? decision.metadata?.force_replace);
  const showStoreAnyway = Boolean(
    onStoreAnyway &&
      !isManual &&
      ((decision.action === 'REJECT' &&
        decision.rule_id !== 'SECURITY_REJECT' &&
        decision.rule_id !== 'R3') ||
        (decision.action !== 'REJECT' && typeof ef?.confidence === 'number' && ef.confidence < 0.5)),
  );

  const explanation = buildHumanDecisionExplanation({
    action: decision.action,
    ruleId: decision.rule_id,
    entity: ef?.entity,
    attribute: ef?.attribute,
    value: ef?.value,
    previousValue: decision.previous_value,
    source: activeSource,
    previousSource: decision.previous_source,
    scope: ef?.scope,
    rawReason: decision.reason,
    assertedBy,
    overrideReason,
    forceReplace: isForceReplace,
  });

  return (
    <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-900/60 p-5 space-y-5">
      {/* Top 4 Structured Result Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3.5">
        {/* 1. Extracted / Asserted Information */}
        <div className="p-4 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2.5">
          <div className="flex items-center justify-between gap-2 text-xs font-medium text-slate-500 dark:text-slate-400">
            <span className="inline-flex items-center gap-2">
              <FileSearch className="w-4 h-4 text-blue-600 dark:text-blue-400 shrink-0" strokeWidth={1.75} />
              <span>{isManual ? '1. Human-Asserted Fact' : '1. Extracted Information'}</span>
            </span>
            {isManual && (
              <span className="px-1.5 py-0.5 text-[10px] font-semibold rounded bg-blue-50 text-blue-700 border border-blue-200 dark:bg-blue-950/70 dark:text-blue-300 dark:border-blue-800/70">
                Human-asserted
              </span>
            )}
          </div>
          <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {extractedDisplay}
          </div>
          <div className="text-xs text-slate-500 dark:text-slate-400">
            {ef?.attribute ? attrLabel : 'Unstructured statement'}
          </div>
          {typeof ef?.confidence === 'number' && (
            <ConfidenceMeter
              label={isManual ? 'Human Confidence' : 'Confidence'}
              value={ef.confidence}
              tooltip={
                isManual
                  ? 'Human-asserted manual override confidence (1.00).'
                  : 'How certain the system is about extracting this structured fact.'
              }
            />
          )}
          {isManual && (
            <div className="text-[11px] font-mono text-slate-500 dark:text-slate-400">
              {sysConf !== null
                ? `System confidence ${sysConf.toFixed(2)} → Human confidence ${(ef?.confidence ?? 1).toFixed(2)}`
                : `System confidence unavailable → Human confidence ${(ef?.confidence ?? 1).toFixed(2)}`}
            </div>
          )}
        </div>

        {/* 2. Identified Entity */}
        <div className="p-4 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-500 dark:text-slate-400">
            <Cpu className="w-4 h-4 text-blue-600 dark:text-blue-400 shrink-0" strokeWidth={1.75} />
            <span>2. Identified Entity</span>
          </div>
          <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {ef?.entity || 'None identified'}
          </div>
          <div className="text-xs text-slate-500 dark:text-slate-400">
            Entity type: {formatEntityType(ef?.entity_type)}
          </div>
          {ef?.scope && (
            <div className="text-xs text-slate-500 dark:text-slate-400">
              Environment: {formatScope(ef.scope)}
            </div>
          )}
        </div>

        {/* 3. Previous Information */}
        <div className="p-4 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-500 dark:text-slate-400">
            <History className="w-4 h-4 text-slate-500 dark:text-slate-400 shrink-0" strokeWidth={1.75} />
            <span>3. Previous Information</span>
          </div>
          <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {prevDisplay ? `Previous Version: ${prevDisplay}` : 'No prior record'}
          </div>
          <div className="text-xs text-slate-500 dark:text-slate-400">
            {decision.previous_source
              ? `Source: ${formatSource(decision.previous_source)}`
              : 'First entry recorded for this property'}
          </div>
        </div>

        {/* 4. Conflict Analysis */}
        <div className="p-4 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2.5">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-500 dark:text-slate-400">
            <GitMerge className="w-4 h-4 text-blue-600 dark:text-blue-400 shrink-0" strokeWidth={1.75} />
            <span>4. Conflict Analysis</span>
          </div>
          <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {decision.contradiction_detected
              ? 'Update or conflict detected'
              : 'Consistent with memory'}
          </div>
          <div className="text-xs text-slate-500 dark:text-slate-400">
            Reported via {formatSource(activeSource)}
            {assertedBy ? ` by ${assertedBy}` : ''}
          </div>
          <ConfidenceMeter
            label="Source Reliability"
            value={trustVal}
            barColor="bg-slate-700 dark:bg-slate-400"
            tooltip="Reliability ranking assigned to this type of information source."
          />
        </div>
      </div>

      {/* 5. Dedicated Human-Readable Resolution Summary */}
      <div className="p-5 rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-blue-600 dark:text-blue-400 shrink-0" strokeWidth={1.75} />
            <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
              5. Resolution Summary
            </span>
            {isManual && (
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold bg-blue-50 text-blue-700 border border-blue-200 dark:bg-blue-950/60 dark:text-blue-300 dark:border-blue-800/70">
                Human-asserted
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            {showStoreAnyway && (
              <button
                type="button"
                onClick={() => onStoreAnyway?.(decision)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 transition-colors"
              >
                <UserCheck className="w-3.5 h-3.5" strokeWidth={1.75} />
                <span>Store anyway</span>
              </button>
            )}
            <span className={`px-2.5 py-0.5 rounded-md text-xs font-semibold ${actionBadgeStyle(decision.action)}`}>
              {formatAction(decision.action)}
            </span>
          </div>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
            {explanation.headline}
          </h3>
          <p className="text-[13px] text-slate-700 dark:text-slate-300 whitespace-pre-line leading-relaxed">
            {explanation.narrative}
          </p>
        </div>

        {isManual && (assertedBy || overrideReason) && (
          <div className="p-3 rounded-lg bg-blue-50/70 dark:bg-blue-950/30 border border-blue-200 dark:border-blue-800/70 text-xs space-y-1">
            {assertedBy && (
              <div>
                <span className="font-semibold text-slate-900 dark:text-slate-100">Asserted by: </span>
                <span className="text-slate-700 dark:text-slate-300">{assertedBy}</span>
              </div>
            )}
            {overrideReason && (
              <div>
                <span className="font-semibold text-slate-900 dark:text-slate-100">Reason for override: </span>
                <span className="text-slate-700 dark:text-slate-300">{overrideReason}</span>
              </div>
            )}
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-2 border-t border-slate-100 dark:border-slate-800 text-xs">
          {/* What changed? */}
          <div className="space-y-1.5">
            <div className="font-semibold text-slate-900 dark:text-slate-100">What changed?</div>
            {explanation.previousDisplay && explanation.newDisplay ? (
              <div className="space-y-1 text-slate-600 dark:text-slate-400">
                <div>Previous information: <span className="text-slate-900 dark:text-slate-200 font-medium">{explanation.previousDisplay}</span></div>
                <div className="flex items-center gap-1.5">
                  <ArrowRight className="w-3 h-3 text-blue-600 dark:text-blue-400 shrink-0" />
                  <span>New information: <span className="text-slate-900 dark:text-slate-200 font-medium">{explanation.newDisplay}</span></span>
                </div>
              </div>
            ) : explanation.newDisplay ? (
              <div className="text-slate-600 dark:text-slate-400">
                Recorded information: <span className="text-slate-900 dark:text-slate-200 font-medium">{explanation.newDisplay}</span>
              </div>
            ) : (
              <div className="text-slate-500 dark:text-slate-400">No existing memory was modified.</div>
            )}
          </div>

          {/* Why did it change? */}
          <div className="space-y-1.5">
            <div className="font-semibold text-slate-900 dark:text-slate-100">Why did it change?</div>
            <p className="text-slate-600 dark:text-slate-400 leading-relaxed">
              {explanation.whyChanged}
            </p>
          </div>

          {/* What did MemoryMesh do? */}
          <div className="space-y-1.5">
            <div className="font-semibold text-slate-900 dark:text-slate-100">What did MemoryMesh do?</div>
            <ul className="space-y-1 text-slate-600 dark:text-slate-400">
              {explanation.actionsTaken.map((step, i) => (
                <li key={i} className="flex items-start gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400 mt-0.5 shrink-0" strokeWidth={1.75} />
                  <span>{step}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>

        <div className="p-3 rounded-md bg-slate-50 dark:bg-slate-950/60 border border-slate-200 dark:border-slate-800 text-xs text-slate-700 dark:text-slate-300">
          <span className="font-semibold text-slate-900 dark:text-slate-100">Current status: </span>
          {explanation.currentStatusLine}
        </div>

        {decision.warnings.map((w, wIdx) => (
          <div
            key={wIdx}
            className="flex items-start gap-2 text-xs text-amber-800 dark:text-amber-200 bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-800/70 rounded-lg px-3 py-2.5"
          >
            <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" strokeWidth={1.75} />
            <span>{w}</span>
          </div>
        ))}

        <AdvancedTechnicalDrawer>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1 font-mono text-[11px]">
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Memory ID:</span> {decision.memory_id ?? 'None'}</div>
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Decision ID:</span> {decision.decision_id ?? 'Logged'}</div>
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Affected Memory IDs:</span> {(decision.affected_memory_ids || []).join(', ') || 'None'}</div>
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Resolution Rule:</span> {decision.rule_id}</div>
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Extractor Mode:</span> {decision.extractor}</div>
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Source Identifier:</span> {activeSource} (trust={trustVal.toFixed(2)})</div>
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Confidence Score:</span> {typeof ef?.confidence === 'number' ? `${ef.confidence.toFixed(2)} (${formatPercent(ef.confidence)})` : 'N/A'}</div>
            {sysConf !== null && (
              <div><span className="font-semibold text-slate-800 dark:text-slate-200">System Confidence:</span> {sysConf.toFixed(2)}</div>
            )}
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Effective Timestamp:</span> {ef?.timestamp || 'N/A'}</div>
            <div><span className="font-semibold text-slate-800 dark:text-slate-200">Context Scope:</span> {ef?.scope || 'global'}</div>
            {isManual && (
              <div><span className="font-semibold text-slate-800 dark:text-slate-200">Force Replace:</span> {isForceReplace ? 'true' : 'false'}</div>
            )}
          </div>
          {decision.metadata?.entity_resolution && (
            <div className="pt-1 border-t border-slate-200 dark:border-slate-800 font-mono text-[11px] space-y-0.5">
              <div>
                <span className="font-semibold text-slate-800 dark:text-slate-200">Entity Resolution:</span>{' '}
                input={String(decision.metadata.entity_resolution.input_name ?? 'N/A')} · matched=
                {String(decision.metadata.entity_resolution.matched_entity ?? 'N/A')} · method=
                {String(decision.metadata.entity_resolution.method ?? 'N/A')} · similarity=
                {typeof decision.metadata.entity_resolution.similarity_score === 'number'
                  ? decision.metadata.entity_resolution.similarity_score.toFixed(3)
                  : 'N/A'}
                {decision.metadata.entity_resolution.suggested_entity
                  ? ` · suggested=${String(decision.metadata.entity_resolution.suggested_entity)}`
                  : ''}
              </div>
              {decision.metadata?.target_entity_resolution && (
                <div>
                  <span className="font-semibold text-slate-800 dark:text-slate-200">Target Entity Resolution:</span>{' '}
                  input={String(decision.metadata.target_entity_resolution.input_name ?? 'N/A')} · matched=
                  {String(decision.metadata.target_entity_resolution.matched_entity ?? 'N/A')} · method=
                  {String(decision.metadata.target_entity_resolution.method ?? 'N/A')} · similarity=
                  {typeof decision.metadata.target_entity_resolution.similarity_score === 'number'
                    ? decision.metadata.target_entity_resolution.similarity_score.toFixed(3)
                    : 'N/A'}
                  {decision.metadata.target_entity_resolution.suggested_entity
                    ? ` · suggested=${String(decision.metadata.target_entity_resolution.suggested_entity)}`
                    : ''}
                </div>
              )}
            </div>
          )}
          <div className="pt-1 border-t border-slate-200 dark:border-slate-800 font-mono text-[11px]">
            <span className="font-semibold text-slate-800 dark:text-slate-200">Engine Decision Log:</span> {decision.reason}
          </div>
        </AdvancedTechnicalDrawer>
      </div>
    </div>
  );
}
