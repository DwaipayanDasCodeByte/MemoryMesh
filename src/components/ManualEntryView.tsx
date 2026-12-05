import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, Info, ShieldAlert, UserCheck, X } from 'lucide-react';
import { formatAttribute, formatAttributeValue, formatScope } from '../memoryFormatters';
import { DecisionSummaryCard, IngestDecision } from './DecisionSummaryCard';

export interface ManualEntryPrefill {
  entity: string;
  attribute: string;
  value: string;
  scope: string;
  timestamp: string;
  systemConfidence: number | null;
  originalDecisionId?: number | null;
  originalMemoryId?: number | null;
  originalReason?: string;
  originalInput?: string;
}

const STANDARD_ATTRIBUTES = [
  'python_version',
  'node_version',
  'postgres_version',
  'os',
  'location',
  'job',
  'status',
  'owner',
  'preference',
  'installed_package',
  'open_port',
  'depends_on',
];

export function ManualEntryView({
  entities,
  memories,
  graphNodes,
  sourceTrustMap,
  busy,
  prefill,
  onClearPrefill,
  onSubmitOverride,
}: {
  entities: Array<{ id: number; canonical_name: string; type: string; aliases: string }>;
  memories: Array<{
    id: number;
    entity_name: string;
    attribute: string;
    value: string;
    scope: string;
    status: string;
    source: string;
    valid_from: string;
  }>;
  graphNodes: Array<{ id: string; dependents?: string[] }>;
  sourceTrustMap: Record<string, number>;
  busy: boolean;
  prefill: ManualEntryPrefill | null;
  onClearPrefill: () => void;
  onSubmitOverride: (payload: {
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
  }) => Promise<IngestDecision | null>;
}) {
  const [entity, setEntity] = useState('');
  const [attributeSelect, setAttributeSelect] = useState('python_version');
  const [customAttribute, setCustomAttribute] = useState('');
  const [value, setValue] = useState('');
  const [scope, setScope] = useState('global');
  const [timestamp, setTimestamp] = useState(() => new Date().toISOString().slice(0, 16));
  const [assertedBy, setAssertedBy] = useState('');
  const [reason, setReason] = useState('');
  const [forceReplace, setForceReplace] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [lastManualDecision, setLastManualDecision] = useState<IngestDecision | null>(null);

  useEffect(() => {
    if (!prefill) return;
    setEntity(prefill.entity);
    if (prefill.attribute) {
      if (STANDARD_ATTRIBUTES.includes(prefill.attribute)) {
        setAttributeSelect(prefill.attribute);
        setCustomAttribute('');
      } else {
        setAttributeSelect('__custom__');
        setCustomAttribute(prefill.attribute);
      }
    }
    setValue(prefill.value);
    setScope(prefill.scope || 'global');
    if (prefill.timestamp) {
      setTimestamp(prefill.timestamp.slice(0, 16));
    }
    setForceReplace(false);
    setValidationError(null);
    setLastManualDecision(null);
  }, [prefill]);

  const effectiveAttribute = useMemo(
    () => (attributeSelect === '__custom__' ? customAttribute.trim() : attributeSelect),
    [attributeSelect, customAttribute],
  );

  const activeMatchingMemory = useMemo(() => {
    const eNorm = entity.trim().toLowerCase();
    const aNorm = effectiveAttribute.trim().toLowerCase();
    const sNorm = scope.trim().toLowerCase();
    if (!eNorm || !aNorm) return null;
    return (
      memories.find(
        (m) =>
          m.entity_name.toLowerCase() === eNorm &&
          m.attribute.toLowerCase() === aNorm &&
          m.scope.toLowerCase() === sNorm &&
          (m.status === 'current' || m.status === 'conflict'),
      ) || null
    );
  }, [entity, effectiveAttribute, scope, memories]);

  const downstreamDependents = useMemo(() => {
    const eNorm = entity.trim().toLowerCase();
    if (!eNorm) return [];
    const node = graphNodes.find((n) => n.id.toLowerCase() === eNorm);
    return node?.dependents || [];
  }, [entity, graphNodes]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!entity.trim()) {
      setValidationError('Entity name is required.');
      return;
    }
    if (entity.trim().toLowerCase() === 'unknown') {
      setValidationError('Please enter a specific entity name rather than "Unknown".');
      return;
    }
    if (!effectiveAttribute) {
      setValidationError('Attribute is required.');
      return;
    }
    if (!value.trim()) {
      setValidationError('Value is required.');
      return;
    }
    if (!assertedBy.trim()) {
      setValidationError('Asserted By (human identity) is required.');
      return;
    }
    if (!reason.trim()) {
      setValidationError('Reason for Override is mandatory for all human assertions.');
      return;
    }
    setValidationError(null);
    const normalizedTs = timestamp.length === 16 ? `${timestamp}:00` : timestamp;
    const dec = await onSubmitOverride({
      entity: entity.trim(),
      attribute: effectiveAttribute,
      value: value.trim(),
      scope: scope.trim() || 'global',
      timestamp: normalizedTs,
      asserted_by: assertedBy.trim(),
      reason: reason.trim(),
      force_replace: forceReplace,
      system_confidence: prefill ? prefill.systemConfidence : null,
      original_decision_id: prefill?.originalDecisionId ?? null,
      original_memory_id: prefill?.originalMemoryId ?? null,
    });
    if (dec) {
      setLastManualDecision(dec);
    }
  }

  return (
    <div className="space-y-6">
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-xl sm:text-2xl font-semibold text-slate-900 dark:text-slate-100">
                Manual Entry & Human Override
              </h1>
              <span className="px-2 py-0.5 text-[11px] font-semibold rounded-md bg-blue-50 text-blue-700 border border-blue-200 dark:bg-blue-950/60 dark:text-blue-300 dark:border-blue-800/70">
                Human-in-the-Loop
              </span>
            </div>
            <p className="text-xs sm:text-[13px] text-slate-500 dark:text-slate-400 mt-1">
              Assert verified human facts (<span className="font-mono text-[12px]">manual_override</span>, trust{' '}
              <span className="font-mono text-[12px]">1.00</span>). Standard temporal and conflict rules still apply unless Force Replace is explicitly enabled.
            </p>
          </div>
        </div>

        {prefill && (
          <div className="p-4 rounded-xl bg-blue-50/80 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-800/70 flex items-start justify-between gap-3 text-xs">
            <div className="space-y-1.5">
              <div className="flex items-center gap-2 font-semibold text-blue-900 dark:text-blue-200">
                <Info className="w-4 h-4 shrink-0" strokeWidth={1.75} />
                <span>Continuing from rejected or low-confidence automated ingestion</span>
              </div>
              {prefill.originalInput && (
                <div className="text-slate-700 dark:text-slate-300">
                  Original input: <span className="font-medium">"{prefill.originalInput}"</span>
                </div>
              )}
              {prefill.originalReason && (
                <div className="text-slate-600 dark:text-slate-400">{prefill.originalReason}</div>
              )}
              <div className="font-mono text-[11px] text-blue-800 dark:text-blue-300">
                {prefill.systemConfidence !== null
                  ? `Preserved system confidence: ${prefill.systemConfidence.toFixed(2)}`
                  : 'System confidence: Unavailable'}
                {prefill.originalDecisionId ? ` · Original Decision #${prefill.originalDecisionId}` : ''}
              </div>
            </div>
            <button
              type="button"
              onClick={onClearPrefill}
              aria-label="Clear prefilled rejection context"
              className="p-1 rounded text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50"
            >
              <X className="w-4 h-4" strokeWidth={1.75} />
            </button>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            <div>
              <label htmlFor="manual-entity" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                Entity <span className="text-rose-500">*</span>
              </label>
              <input
                id="manual-entity"
                type="text"
                list="manual-entities-list"
                value={entity}
                onChange={(e) => setEntity(e.target.value)}
                placeholder="e.g. Server A"
                className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
              />
              <datalist id="manual-entities-list">
                {entities.map((ent) => (
                  <option key={ent.id} value={ent.canonical_name} />
                ))}
              </datalist>
            </div>

            <div>
              <label htmlFor="manual-attribute" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                Attribute <span className="text-rose-500">*</span>
              </label>
              <select
                id="manual-attribute"
                value={attributeSelect}
                onChange={(e) => setAttributeSelect(e.target.value)}
                className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
              >
                {STANDARD_ATTRIBUTES.map((attr) => (
                  <option key={attr} value={attr}>
                    {formatAttribute(attr)} ({attr})
                  </option>
                ))}
                <option value="__custom__">Custom attribute...</option>
              </select>
              {attributeSelect === '__custom__' && (
                <input
                  type="text"
                  value={customAttribute}
                  onChange={(e) => setCustomAttribute(e.target.value)}
                  placeholder="Enter snake_case attribute"
                  className="mt-2 w-full px-3 py-2 text-xs bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100 font-mono"
                />
              )}
            </div>

            <div>
              <label htmlFor="manual-value" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                Value <span className="text-rose-500">*</span>
              </label>
              <input
                id="manual-value"
                type="text"
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder="e.g. 3.12"
                className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
              />
            </div>

            <div>
              <label htmlFor="manual-scope" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                Scope
              </label>
              <select
                id="manual-scope"
                value={scope}
                onChange={(e) => setScope(e.target.value)}
                className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
              >
                <option value="global">Global</option>
                <option value="prod">Production (prod)</option>
                <option value="staging">Staging (staging)</option>
                <option value="dev">Development (dev)</option>
              </select>
            </div>

            <div>
              <label htmlFor="manual-timestamp" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                Effective Date & Time
              </label>
              <input
                id="manual-timestamp"
                type="datetime-local"
                value={timestamp}
                onChange={(e) => setTimestamp(e.target.value)}
                className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100 font-mono"
              />
            </div>

            <div>
              <label htmlFor="manual-asserted-by" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
                Asserted By <span className="text-rose-500">*</span>
              </label>
              <input
                id="manual-asserted-by"
                type="text"
                value={assertedBy}
                onChange={(e) => setAssertedBy(e.target.value)}
                placeholder="e.g. Alice Chen (Staff SRE)"
                className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
              />
            </div>
          </div>

          <div>
            <label htmlFor="manual-reason" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1.5">
              Reason for Override <span className="text-rose-500">*</span>
            </label>
            <textarea
              id="manual-reason"
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Mandatory audit justification (e.g. Verified live runtime via SSH on production host)"
              className="w-full px-3.5 py-2.5 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
            />
          </div>

          {/* Force Replace Option + Prominent Warning */}
          <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/50 space-y-3">
            <label className="inline-flex items-start gap-2.5 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={forceReplace}
                onChange={(e) => setForceReplace(e.target.checked)}
                className="mt-0.5"
              />
              <div>
                <span className="text-xs sm:text-sm font-semibold text-slate-900 dark:text-slate-100">
                  Force replace current value
                </span>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Off by default. When off, manual entries follow chronological and equal-trust conflict rules normally.
                </p>
              </div>
            </label>

            {forceReplace && (
              <div className="p-3.5 rounded-lg bg-amber-50 dark:bg-amber-950/50 border border-amber-300 dark:border-amber-800/80 text-xs text-amber-900 dark:text-amber-200 space-y-1.5">
                <div className="flex items-start gap-2 font-semibold">
                  <ShieldAlert className="w-4 h-4 mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" strokeWidth={1.75} />
                  <span>
                    Force replace will close the current active value as historical and record this value as current.
                  </span>
                </div>
                {activeMatchingMemory && (
                  <div className="pl-6">
                    Active value to be closed:{' '}
                    <span className="font-semibold">
                      {formatAttributeValue(activeMatchingMemory.attribute, activeMatchingMemory.value)}
                    </span>{' '}
                    ({formatScope(activeMatchingMemory.scope)}, <span className="font-mono text-[11px]">#{activeMatchingMemory.id}</span>)
                  </div>
                )}
                {downstreamDependents.length > 0 && (
                  <div className="pl-6">
                    Downstream dependents that may be affected:{' '}
                    <span className="font-semibold">{downstreamDependents.join(', ')}</span>
                  </div>
                )}
              </div>
            )}
          </div>

          {validationError && (
            <div className="flex items-start gap-2 text-xs text-rose-700 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800/70 rounded-lg px-3.5 py-2.5">
              <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" strokeWidth={1.75} />
              <span>{validationError}</span>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="text-xs text-slate-500 dark:text-slate-400 font-mono">
              source=manual_override · trust=1.00 · confidence=1.00
            </div>
            <button
              type="submit"
              disabled={busy}
              className={`inline-flex items-center gap-2 px-5 py-2.5 text-xs sm:text-sm font-semibold text-white rounded-lg disabled:opacity-50 transition-colors ${
                forceReplace ? 'bg-amber-600 hover:bg-amber-700' : 'bg-blue-600 hover:bg-blue-700'
              }`}
            >
              <UserCheck className="w-4 h-4" strokeWidth={1.75} />
              <span>
                {busy
                  ? 'Recording...'
                  : forceReplace
                    ? 'Force Replace Active Memory'
                    : 'Submit Manual Entry'}
              </span>
            </button>
          </div>
        </form>

        {lastManualDecision && (
          <div className="pt-5 border-t border-slate-200 dark:border-slate-800 space-y-4">
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Manual Override Result
            </h2>
            <DecisionSummaryCard
              decision={lastManualDecision}
              fallbackSource="manual_override"
              sourceTrustMap={sourceTrustMap}
            />
          </div>
        )}
      </section>
    </div>
  );
}
