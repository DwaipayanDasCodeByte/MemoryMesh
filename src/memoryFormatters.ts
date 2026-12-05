export const DEFAULT_SOURCES: Record<string, number> = {
  config_file: 1.0,
  deploy_log: 0.9,
  architecture_doc: 0.8,
  engineer_note: 0.6,
  meeting_notes: 0.5,
  chat_message: 0.3,
};

const SOURCE_LABELS: Record<string, string> = {
  config_file: 'Configuration File',
  deploy_log: 'Deployment Log',
  architecture_doc: 'Architecture Document',
  engineer_note: 'Engineer Note',
  meeting_notes: 'Meeting Notes',
  chat_message: 'Chat Message',
  manual_override: 'Manual Override',
};

const ATTRIBUTE_LABELS: Record<string, string> = {
  python_version: 'Python Version',
  node_version: 'Node.js Version',
  postgres_version: 'PostgreSQL Version',
  os: 'Operating System',
  location: 'Location',
  job: 'Role',
  status: 'Status',
  owner: 'Owner',
  preference: 'Preference',
  installed_package: 'Installed Package',
  open_port: 'Open Port',
  depends_on: 'Dependency',
};

const RUNTIME_PREFIXES: Record<string, string> = {
  python_version: 'Python',
  node_version: 'Node.js',
  postgres_version: 'PostgreSQL',
};

const STATUS_LABELS: Record<string, string> = {
  current: 'Current',
  historical: 'Historical',
  plan: 'Planned',
  conflict: 'Needs Review',
  rejected: 'Not Accepted',
};

const ACTION_LABELS: Record<string, string> = {
  ADD: 'Added',
  REPLACE: 'Replaced',
  MODIFY: 'Modified',
  COEXIST: 'Coexisted',
  REJECT: 'Rejected',
  PLAN: 'Planned',
  FLAG_CONFLICT: 'Needs Review',
  UNDO: 'Undone',
};

export function formatSource(source?: string | null): string {
  if (!source) return 'System Record';
  return (
    SOURCE_LABELS[source] ||
    source
      .replace(/_/g, ' ')
      .replace(/\b\w/g, (c) => c.toUpperCase())
  );
}

export function formatAttribute(attribute?: string | null): string {
  if (!attribute) return 'Property';
  return (
    ATTRIBUTE_LABELS[attribute] ||
    attribute
      .replace(/_/g, ' ')
      .replace(/\b\w/g, (c) => c.toUpperCase())
  );
}

export function formatAttributeValue(attribute?: string | null, value?: string | null): string {
  if (!value) return '—';
  if (attribute && RUNTIME_PREFIXES[attribute]) {
    const prefix = RUNTIME_PREFIXES[attribute];
    if (!value.toLowerCase().includes(prefix.toLowerCase())) {
      return `${prefix} ${value}`;
    }
  }
  return value;
}

export function formatStatus(status?: string | null): string {
  if (!status) return 'Recorded';
  return STATUS_LABELS[status] || status;
}

export function formatAction(action?: string | null): string {
  if (!action) return 'Processed';
  return ACTION_LABELS[action] || action;
}

export function formatScope(scope?: string | null): string {
  if (!scope || scope === 'global') return 'Global';
  if (scope === 'prod') return 'Production';
  if (scope === 'staging') return 'Staging';
  if (scope === 'dev') return 'Development';
  return scope.charAt(0).toUpperCase() + scope.slice(1);
}

export function formatPercent(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '0%';
  return `${Math.round(value * 100)}%`;
}

export function formatDateTime(ts?: string | null): string {
  if (!ts) return 'Present';
  const parsed = new Date(ts);
  if (Number.isNaN(parsed.getTime())) return ts;
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(parsed);
}

export function formatDateOnly(ts?: string | null): string {
  if (!ts) return 'Present';
  const parsed = new Date(ts);
  if (Number.isNaN(parsed.getTime())) return ts;
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }).format(parsed);
}

export function formatEntityType(entityType?: string | null): string {
  if (!entityType) return 'Entity';
  return entityType.charAt(0).toUpperCase() + entityType.slice(1);
}

export function actionBadgeStyle(action: string): string {
  switch (action) {
    case 'ADD':
      return 'bg-emerald-50 text-emerald-700 border border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800/70';
    case 'COEXIST':
      return 'bg-teal-50 text-teal-700 border border-teal-200 dark:bg-teal-950/60 dark:text-teal-300 dark:border-teal-800/70';
    case 'REPLACE':
    case 'MODIFY':
      return 'bg-blue-50 text-blue-700 border border-blue-200 dark:bg-blue-950/60 dark:text-blue-300 dark:border-blue-800/70';
    case 'PLAN':
      return 'bg-amber-50 text-amber-700 border border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800/70';
    case 'FLAG_CONFLICT':
      return 'bg-orange-50 text-orange-700 border border-orange-200 dark:bg-orange-950/60 dark:text-orange-300 dark:border-orange-800/70';
    case 'REJECT':
      return 'bg-rose-50 text-rose-700 border border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800/70';
    case 'UNDO':
      return 'bg-indigo-50 text-indigo-700 border border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800/70';
    default:
      return 'bg-slate-100 text-slate-700 border border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700';
  }
}

export function statusBadgeStyle(status?: string | null): string {
  switch (status) {
    case 'current':
      return 'bg-emerald-50 text-emerald-700 border border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800/70';
    case 'historical':
      return 'bg-slate-100 text-slate-700 border border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700';
    case 'plan':
      return 'bg-amber-50 text-amber-700 border border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800/70';
    case 'conflict':
      return 'bg-orange-50 text-orange-700 border border-orange-200 dark:bg-orange-950/60 dark:text-orange-300 dark:border-orange-800/70';
    case 'rejected':
      return 'bg-rose-50 text-rose-700 border border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800/70';
    default:
      return 'bg-slate-100 text-slate-600 border border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700';
  }
}

const VERDICT_LABELS: Record<string, string> = {
  PASS: 'PASS',
  FAIL: 'FAIL',
  PARTIALLY_VERIFIED: 'Partially Verified',
  NOT_VERIFIABLE: 'Not Verifiable',
  NOT_APPLICABLE: 'Not Applicable',
};

export function formatVerdict(verdict?: string | null): string {
  if (!verdict) return 'Pending';
  return VERDICT_LABELS[verdict] || verdict;
}

export function verdictBadgeStyle(verdict?: string | null): string {
  switch (verdict) {
    case 'PASS':
      return 'bg-emerald-50 text-emerald-700 border border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800/70';
    case 'FAIL':
      return 'bg-rose-50 text-rose-700 border border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800/70';
    case 'PARTIALLY_VERIFIED':
      return 'bg-amber-50 text-amber-700 border border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800/70';
    case 'NOT_VERIFIABLE':
      return 'bg-slate-100 text-slate-700 border border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700';
    case 'NOT_APPLICABLE':
    default:
      return 'bg-slate-50 text-slate-500 border border-slate-200 dark:bg-slate-900 dark:text-slate-400 dark:border-slate-800';
  }
}

export interface DecisionExplanationInput {
  action: string;
  ruleId?: string | null;
  entity?: string | null;
  attribute?: string | null;
  value?: string | null;
  previousValue?: string | null;
  source?: string | null;
  previousSource?: string | null;
  scope?: string | null;
  rawReason?: string | null;
  assertedBy?: string | null;
  overrideReason?: string | null;
  forceReplace?: boolean | null;
}

export interface HumanDecisionExplanation {
  headline: string;
  narrative: string;
  previousDisplay: string | null;
  newDisplay: string | null;
  whyChanged: string;
  actionsTaken: string[];
  currentStatusLine: string;
}

export function buildHumanDecisionExplanation(
  input: DecisionExplanationInput,
): HumanDecisionExplanation {
  const entityName = input.entity?.trim() || 'This item';
  const attrLabel = formatAttribute(input.attribute);
  const prevDisplay = input.previousValue
    ? formatAttributeValue(input.attribute, input.previousValue)
    : null;
  const newDisplay = input.value
    ? formatAttributeValue(input.attribute, input.value)
    : null;
  const srcLabel = formatSource(input.source);
  const prevSrcLabel = input.previousSource ? formatSource(input.previousSource) : 'an earlier record';
  const scopeLabel = formatScope(input.scope);
  const rule = (input.ruleId || '').toUpperCase();
  const actor = input.assertedBy?.trim() || 'an authorized operator';
  const isManual = rule === 'MANUAL' || input.source === 'manual_override';

  if (input.action === 'UNDO' || rule === 'MANUAL_UNDO') {
    const prevTxt = prevDisplay || 'the overridden value';
    const restoredTxt = newDisplay || 'no prior value';
    return {
      headline: 'Decision: Manual override undone',
      narrative: `${actor} reversed the manual override (${prevTxt}) for ${entityName}.\n\nThe manual override record was closed as historical${newDisplay ? ` and ${restoredTxt} was restored as the active memory` : ''}.`,
      previousDisplay: prevDisplay,
      newDisplay: newDisplay,
      whyChanged: input.overrideReason
        ? `Human undo by ${actor}: ${input.overrideReason}`
        : `Human undo reversed the manual override by ${actor}.`,
      actionsTaken: [
        'Closed the manual override record as historical.',
        newDisplay ? `Restored ${restoredTxt} as the current memory.` : 'Left no active replacement for this slot.',
        'Recorded the reversal in the audit history.',
      ],
      currentStatusLine: newDisplay
        ? `${restoredTxt} is restored as the current ${attrLabel.toLowerCase()} for ${entityName}.`
        : `No active ${attrLabel.toLowerCase()} remains for ${entityName} after undo.`,
    };
  }

  if (rule === 'UNDO_BLOCKED') {
    return {
      headline: 'Decision: Undo safely blocked',
      narrative: input.rawReason || `Undo was blocked for ${entityName} to preserve timeline integrity.`,
      previousDisplay: prevDisplay,
      newDisplay: newDisplay,
      whyChanged: 'Reversing this manual override now would violate timeline or single-current-value invariants.',
      actionsTaken: [
        'Protected newer or active memory records from corruption.',
        'Logged the blocked undo attempt in the audit history.',
      ],
      currentStatusLine: 'No memory states were modified.',
    };
  }

  if (rule === 'SECURITY_REJECT') {
    return {
      headline: 'Decision: Unauthorized source rejected',
      narrative:
        input.rawReason ||
        'Automated ingestion attempted to use the manual_override source, which is restricted exclusively to explicit human entry.',
      previousDisplay: prevDisplay,
      newDisplay: null,
      whyChanged: 'Security boundary: automated extractors and ingestion pipelines cannot impersonate manual_override.',
      actionsTaken: [
        'Blocked creation of a spoofed manual_override record.',
        'Logged the security rejection in the audit history.',
      ],
      currentStatusLine: 'No memory changes were made.',
    };
  }

  switch (input.action) {
    case 'REPLACE': {
      const prevTxt = prevDisplay || 'an earlier value';
      const newTxt = newDisplay || 'the updated value';
      if (isManual) {
        return {
          headline: input.forceReplace
            ? 'Decision: Active memory force-replaced by human'
            : 'Decision: Previous information replaced by human entry',
          narrative: `${actor} asserted ${newTxt} for ${entityName} (replacing ${prevTxt}).${input.overrideReason ? `\n\nReason: ${input.overrideReason}` : ''}`,
          previousDisplay: prevDisplay,
          newDisplay: newDisplay,
          whyChanged: input.overrideReason
            ? `Manual override by ${actor}: ${input.overrideReason}`
            : `Authoritative human-asserted override by ${actor}.`,
          actionsTaken: [
            'Closed the previous active memory as historical.',
            'Stored the human-asserted value as current (confidence 1.00).',
            'Recorded the manual override in the audit history.',
          ],
          currentStatusLine: `${newTxt} is the current human-asserted ${attrLabel.toLowerCase()} for ${entityName}.`,
        };
      }
      return {
        headline: 'Decision: Previous information replaced',
        narrative: `${entityName} previously had ${prevTxt} recorded. A newer update from ${srcLabel} confirms it has changed to ${newTxt}.\n\nMemoryMesh updated the current ${attrLabel.toLowerCase()} to ${newTxt} and preserved ${prevTxt} as historical information.`,
        previousDisplay: prevDisplay,
        newDisplay: newDisplay,
        whyChanged: `A newer ${srcLabel.toLowerCase()} record provided authoritative updated information about ${entityName}.`,
        actionsTaken: [
          'Updated the current memory.',
          'Preserved the previous version as historical.',
          'Recorded the decision in the audit history.',
        ],
        currentStatusLine: `${newTxt} is the current ${attrLabel.toLowerCase()} for ${entityName}.`,
      };
    }

    case 'MODIFY': {
      const prevTxt = prevDisplay || 'the existing record';
      const newTxt = newDisplay || 'the refined detail';
      return {
        headline: 'Decision: Existing information refined',
        narrative: `Existing information for ${entityName} (${prevTxt}) was refined with more specific details from ${srcLabel} (${newTxt}${input.scope && input.scope !== 'global' ? ` in ${scopeLabel}` : ''}).\n\nMemoryMesh saved the refined record while keeping the prior entry in history.`,
        previousDisplay: prevDisplay,
        newDisplay: newDisplay,
        whyChanged: `The incoming update from ${srcLabel} added greater precision without contradicting the core context.`,
        actionsTaken: [
          'Refined the existing memory with updated detail.',
          'Retained the earlier version in the historical timeline.',
          'Recorded the modification in the audit history.',
        ],
        currentStatusLine: `${newTxt} is now the active ${attrLabel.toLowerCase()} for ${entityName}${input.scope && input.scope !== 'global' ? ` (${scopeLabel})` : ''}.`,
      };
    }

    case 'COEXIST': {
      const prevTxt = prevDisplay || 'existing records';
      const newTxt = newDisplay || 'the new record';
      const contextNote =
        rule === 'R5'
          ? `${attrLabel} supports multiple active entries simultaneously`
          : `${scopeLabel} applies to a separate environment`;
      return {
        headline: 'Decision: Both pieces of information kept active',
        narrative: `Both ${prevTxt} and ${newTxt} are valid in their respective contexts (${contextNote}), so MemoryMesh preserved them separately without overwriting existing memory.`,
        previousDisplay: prevDisplay,
        newDisplay: newDisplay,
        whyChanged:
          rule === 'R5'
            ? `${attrLabel} can hold multiple valid facts at the same time.`
            : `The new claim applies to the ${scopeLabel} environment rather than replacing existing scopes.`,
        actionsTaken: [
          'Stored the new information as a separate active memory.',
          'Kept existing memories active in their original context.',
          'Recorded the decision in the audit history.',
        ],
        currentStatusLine: `${newTxt} is active alongside ${prevTxt}.`,
      };
    }

    case 'REJECT': {
      const newTxt = newDisplay || 'the incoming statement';
      const prevTxt = prevDisplay || 'the existing memory';
      if (rule === 'R3') {
        return {
          headline: 'Decision: Duplicate claim merged with existing memory',
          narrative: `This update confirms information MemoryMesh already tracks for ${entityName} (${prevTxt}). No duplicate entry was created, and supporting evidence from ${srcLabel} was linked to the existing memory.`,
          previousDisplay: prevDisplay,
          newDisplay: newDisplay,
          whyChanged: `${srcLabel} reported the exact same active value already stored for ${entityName}.`,
          actionsTaken: [
            'Avoided creating a duplicate memory entry.',
            'Linked the additional source as supporting evidence.',
            'Recorded the check in the audit history.',
          ],
          currentStatusLine: `${prevTxt} remains the current ${attrLabel.toLowerCase()} for ${entityName}.`,
        };
      }

      if (rule === 'R0' || rule === 'INPUT_ERROR') {
        const isSelfDep = Boolean(input.rawReason && input.rawReason.toLowerCase().includes('self-dependency'));
        if (isSelfDep) {
          return {
            headline: 'Decision: Self-dependency ignored',
            narrative: input.rawReason || 'An entity cannot depend on itself, so no dependency edge was recorded.',
            previousDisplay: null,
            newDisplay: null,
            whyChanged: input.rawReason || 'Self-referential dependency edges are disallowed.',
            actionsTaken: [
              'Rejected the self-referential dependency edge.',
              'Preserved graph integrity without adding a self-loop.',
              'Logged the outcome in the audit history.',
            ],
            currentStatusLine: 'No dependency edge was added.',
          };
        }
        return {
          headline: 'Decision: Statement not stored',
          narrative:
            'The submitted text did not contain a clear entity and property to track, so MemoryMesh did not store it as an active memory.',
          previousDisplay: null,
          newDisplay: null,
          whyChanged: 'No verifiable subject or factual property could be reliably extracted from the input.',
          actionsTaken: [
            'Skipped creating an unverified or incomplete memory.',
            'Protected existing memories from noise.',
            'Logged the outcome in the audit history.',
          ],
          currentStatusLine: 'No memory changes were made.',
        };
      }

      const whyText =
        rule === 'R4'
          ? `The incoming information is older than the currently active record (${prevTxt}) from ${prevSrcLabel}.`
          : rule === 'R10'
            ? `The source (${srcLabel}) is less reliable than ${prevSrcLabel}, which supplied ${prevTxt}.`
            : 'Supporting evidence or timing was insufficient to override the existing record.';

      return {
        headline: 'Decision: Incoming information not accepted',
        narrative: `The new claim (${newTxt}) from ${srcLabel} was not accepted because ${whyText.charAt(0).toLowerCase() + whyText.slice(1)}\n\nMemoryMesh kept ${prevTxt} as the current record.`,
        previousDisplay: prevDisplay,
        newDisplay: newDisplay,
        whyChanged: whyText,
        actionsTaken: [
          'Kept the existing verified memory intact.',
          'Logged the unaccepted claim without overwriting active truth.',
          'Recorded the decision in the audit history.',
        ],
        currentStatusLine: `${prevTxt} remains the current ${attrLabel.toLowerCase()} for ${entityName}.`,
      };
    }

    case 'PLAN': {
      const newTxt = newDisplay || 'the proposed change';
      return {
        headline: 'Decision: Stored as a planned or tentative change',
        narrative: `Because this statement uses uncertain or future-oriented language about ${entityName} (${newTxt}), MemoryMesh recorded it as a planned item without replacing what is currently active.`,
        previousDisplay: prevDisplay,
        newDisplay: newDisplay,
        whyChanged: 'The statement indicates a possible future change rather than a confirmed current fact.',
        actionsTaken: [
          'Saved the statement as a tentative plan.',
          'Left current production facts untouched.',
          'Recorded the decision in the audit history.',
        ],
        currentStatusLine: `${newTxt} is tracked as a planned update for ${entityName}.`,
      };
    }

    case 'FLAG_CONFLICT': {
      const prevTxt = prevDisplay || 'the existing claim';
      const newTxt = newDisplay || 'the incoming claim';
      return {
        headline: 'Decision: Flagged for human review',
        narrative: `Both ${prevTxt} and ${newTxt} were reported for ${entityName} at the same time from equally reliable sources.\n\nRather than guessing, MemoryMesh paused automated replacement and placed both claims in the Conflicts queue for review.`,
        previousDisplay: prevDisplay,
        newDisplay: newDisplay,
        whyChanged: 'Two equally trusted sources reported conflicting values at the same effective time.',
        actionsTaken: [
          'Preserved both competing claims for comparison.',
          'Opened a review item in the Conflicts queue.',
          'Recorded the conflict event in the audit history.',
        ],
        currentStatusLine: `${entityName} (${attrLabel.toLowerCase()}) needs manual confirmation between ${prevTxt} and ${newTxt}.`,
      };
    }

    case 'ADD':
    default: {
      const newTxt = newDisplay || 'the extracted fact';
      if (rule === 'R4') {
        return {
          headline: 'Decision: Historical record inserted chronologically',
          narrative: `This earlier record (${newTxt}) for ${entityName} falls cleanly before later updates, so MemoryMesh placed it in the historical timeline without affecting the current state.`,
          previousDisplay: prevDisplay,
          newDisplay: newDisplay,
          whyChanged: `Historical evidence from ${srcLabel} filled an earlier time window before newer records.`,
          actionsTaken: [
            'Inserted the record into the historical timeline.',
            'Kept the newer active memory unchanged.',
            'Recorded the backfill in the audit history.',
          ],
          currentStatusLine: `${newTxt} is preserved in ${entityName}'s history.`,
        };
      }
      return {
        headline: 'Decision: New memory recorded',
        narrative: `No prior record existed for ${entityName}'s ${attrLabel.toLowerCase()}, so MemoryMesh stored ${newTxt} from ${srcLabel} as current information.`,
        previousDisplay: null,
        newDisplay: newDisplay,
        whyChanged: `This is the first verified record for ${entityName}'s ${attrLabel.toLowerCase()} in the ${scopeLabel} context.`,
        actionsTaken: [
          'Created a new active memory record.',
          'Linked the source provenance.',
          'Recorded the decision in the audit history.',
        ],
        currentStatusLine: `${newTxt} is the current ${attrLabel.toLowerCase()} for ${entityName}.`,
      };
    }
  }
}
