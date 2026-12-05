import React, { useEffect, useState } from 'react';
import { AlertTriangle, RotateCcw, X } from 'lucide-react';
import { formatAttribute, formatAttributeValue, formatScope } from '../memoryFormatters';

export interface UndoTargetMemory {
  id: number;
  entity_name: string;
  attribute: string;
  value: string;
  scope: string;
  asserted_by?: string | null;
  supersedes_id?: number | null;
  previous_value?: string | null;
}

export function UndoOverrideModal({
  target,
  busy,
  onCancel,
  onConfirm,
}: {
  target: UndoTargetMemory | null;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (payload: { memory_id: number; undone_by: string; reason: string }) => void;
}) {
  const [undoneBy, setUndoneBy] = useState('System Administrator');
  const [reason, setReason] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    if (target) {
      setReason('');
      setValidationError(null);
    }
  }, [target]);

  useEffect(() => {
    if (!target) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onCancel();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [target, busy, onCancel]);

  if (!target) return null;

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!target) return;
    if (!undoneBy.trim()) {
      setValidationError('Please enter who is reversing this manual override.');
      return;
    }
    if (!reason.trim()) {
      setValidationError('Please enter a reason for undoing this manual override.');
      return;
    }
    setValidationError(null);
    onConfirm({
      memory_id: target.id,
      undone_by: undoneBy.trim(),
      reason: reason.trim(),
    });
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/50 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="undo-override-title"
      onClick={() => {
        if (!busy) onCancel();
      }}
    >
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-lg rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-6 shadow-xl space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div className="w-9 h-9 rounded-lg bg-amber-50 dark:bg-amber-950/60 border border-amber-200 dark:border-amber-800/70 flex items-center justify-center text-amber-600 dark:text-amber-400 shrink-0">
              <RotateCcw className="w-4 h-4" strokeWidth={1.75} />
            </div>
            <div>
              <h2 id="undo-override-title" className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Undo manual override?
              </h2>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                This will mark the manual entry as historical without deleting any records
                {target.previous_value
                  ? ` and restore "${formatAttributeValue(target.attribute, target.previous_value)}" as the current value.`
                  : '.'}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            aria-label="Close dialog"
            className="p-1 rounded-md text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
          >
            <X className="w-4 h-4" strokeWidth={1.75} />
          </button>
        </div>

        <div className="p-3.5 rounded-lg bg-slate-50 dark:bg-slate-950/60 border border-slate-200 dark:border-slate-800 text-xs space-y-1">
          <div className="font-semibold text-slate-900 dark:text-slate-100">
            {target.entity_name} · {formatAttribute(target.attribute)} ({formatScope(target.scope)})
          </div>
          <div className="text-slate-600 dark:text-slate-400">
            Manual value: <span className="font-medium text-slate-900 dark:text-slate-200">{formatAttributeValue(target.attribute, target.value)}</span>
            {' · '}
            <span className="font-mono text-[11px]">Memory #{target.id}</span>
          </div>
          {target.previous_value && (
            <div className="text-slate-600 dark:text-slate-400">
              Will restore: <span className="font-medium text-emerald-700 dark:text-emerald-400">{formatAttributeValue(target.attribute, target.previous_value)}</span>
            </div>
          )}
        </div>

        <div className="space-y-3">
          <div>
            <label htmlFor="undo-actor" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1">
              Undone By <span className="text-rose-500">*</span>
            </label>
            <input
              id="undo-actor"
              type="text"
              value={undoneBy}
              onChange={(e) => setUndoneBy(e.target.value)}
              placeholder="e.g. Alice Chen (Staff SRE)"
              className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="undo-reason" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1">
              Reason for Undo <span className="text-rose-500">*</span>
            </label>
            <textarea
              id="undo-reason"
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Explain why this manual override is being reversed..."
              className="w-full px-3 py-2 text-xs sm:text-sm bg-white dark:bg-slate-950 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-slate-100"
            />
          </div>
        </div>

        {validationError && (
          <div className="flex items-start gap-2 text-xs text-rose-700 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800/70 rounded-lg px-3 py-2">
            <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" strokeWidth={1.75} />
            <span>{validationError}</span>
          </div>
        )}

        <div className="flex items-center justify-end gap-2.5 pt-1">
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="px-3.5 py-2 text-xs font-medium text-slate-700 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-700 transition-colors"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold text-white bg-amber-600 rounded-lg hover:bg-amber-700 disabled:opacity-50 transition-colors"
          >
            <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.75} />
            <span>{busy ? 'Undoing...' : 'Confirm Undo Override'}</span>
          </button>
        </div>
      </form>
    </div>
  );
}
