import React, { useMemo, useState } from 'react';
import {
  Check,
  Copy,
  KeyRound,
  Lock,
  RefreshCw,
  Shield,
  Terminal,
  Trash2,
  Unlock,
} from 'lucide-react';
import { formatDateTime } from '../memoryFormatters';

export interface McpToolInfo {
  name: string;
  title: string;
  description: string;
  permission: 'read' | 'write';
  available: boolean;
}

export interface McpResourceInfo {
  uri: string;
  name: string;
  description: string;
  mimeType: string;
}

export interface McpPromptInfo {
  name: string;
  title: string;
  description: string;
}

export interface McpActivityItem {
  timestamp: string;
  transport: string;
  method: string;
  tool?: string | null;
  status: string;
  summary: string;
}

export interface McpStatusPayload {
  serverName: string;
  serverVersion: string;
  status: string;
  sdkMode: string;
  hasOfficialSdk: boolean;
  transports: string[];
  security: {
    allow_writes: boolean;
    read_only_default: boolean;
    write_env_override: string | null;
    remote_enabled: boolean;
    auth_configured: boolean;
    auth_source: 'env' | 'token' | 'none';
    token_hint: string | null;
    token_updated_at: string | null;
  };
  allowedWriteSources: string[];
  environment: {
    pythonExecutable: string;
    projectDir: string;
    mcpServerScript: string;
    workingDir: string;
  };
  tools: McpToolInfo[];
  resources: McpResourceInfo[];
  prompts: McpPromptInfo[];
  activity: McpActivityItem[];
}

interface IntegrationsViewProps {
  mcpStatus: McpStatusPayload | null;
  loading: boolean;
  busy: boolean;
  oneTimeToken: string | null;
  onClearOneTimeToken: () => void;
  onRefresh: () => Promise<void>;
  onUpdateSettings: (patch: { allow_writes?: boolean; remote_enabled?: boolean }) => Promise<void>;
  onGenerateToken: () => Promise<void>;
  onRevokeToken: () => Promise<void>;
  onClearActivity: () => Promise<void>;
  onNotify: (message: string) => void;
}

type ClientTab = 'claude' | 'cursor' | 'vscode' | 'http' | 'providers';
type CatalogTab = 'tools' | 'resources' | 'prompts';

export const IntegrationsView: React.FC<IntegrationsViewProps> = ({
  mcpStatus,
  loading,
  busy,
  oneTimeToken,
  onClearOneTimeToken,
  onRefresh,
  onUpdateSettings,
  onGenerateToken,
  onRevokeToken,
  onClearActivity,
  onNotify,
}) => {
  const [clientTab, setClientTab] = useState<ClientTab>('claude');
  const [catalogTab, setCatalogTab] = useState<CatalogTab>('tools');
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const env = mcpStatus?.environment;
  const sec = mcpStatus?.security;
  const originUrl =
    typeof window !== 'undefined' ? `${window.location.origin}/mcp` : 'http://127.0.0.1:3000/mcp';

  const clientConfigs = useMemo(() => {
    const py = env?.pythonExecutable || 'python3';
    const script = env?.mcpServerScript || 'memorymesh/memorymesh/mcp_server.py';
    const cwd = env?.workingDir || 'memorymesh';

    const claudeConfig = JSON.stringify(
      {
        mcpServers: {
          memorymesh: {
            command: py,
            args: [script, '--transport', 'stdio'],
            cwd,
            env: {
              PYTHONPATH: cwd,
              MEMORYMESH_MCP_ALLOW_WRITE: sec?.allow_writes ? 'true' : 'false',
            },
          },
        },
      },
      null,
      2,
    );

    const cursorConfig = JSON.stringify(
      {
        mcpServers: {
          memorymesh: {
            command: py,
            args: [script, '--transport', 'stdio'],
            cwd,
            env: {
              PYTHONPATH: cwd,
              MEMORYMESH_MCP_ALLOW_WRITE: sec?.allow_writes ? 'true' : 'false',
            },
          },
          'memorymesh-remote': {
            url: originUrl,
            headers: {
              Authorization: 'Bearer <YOUR_MEMORYMESH_MCP_TOKEN>',
            },
          },
        },
      },
      null,
      2,
    );

    const vscodeConfig = JSON.stringify(
      {
        servers: {
          memorymesh: {
            type: 'stdio',
            command: py,
            args: [script, '--transport', 'stdio'],
            cwd,
            env: {
              PYTHONPATH: cwd,
              MEMORYMESH_MCP_ALLOW_WRITE: sec?.allow_writes ? 'true' : 'false',
            },
          },
        },
      },
      null,
      2,
    );

    const standaloneHttpCmd = `PYTHONPATH="${cwd}" "${py}" "${script}" --transport streamable-http --host 127.0.0.1 --port 8765`;
    const httpClientConfig = JSON.stringify(
      {
        mcpServers: {
          memorymesh: {
            type: 'streamable-http',
            url: originUrl,
            headers: {
              Authorization: 'Bearer <YOUR_MEMORYMESH_MCP_TOKEN>',
            },
          },
        },
      },
      null,
      2,
    );

    return { claudeConfig, cursorConfig, vscodeConfig, standaloneHttpCmd, httpClientConfig };
  }, [env, originUrl, sec?.allow_writes]);

  async function handleCopy(key: string, text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      onNotify(`${label} copied to clipboard.`);
      window.setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 2000);
    } catch {
      onNotify('Clipboard access denied by browser; select text manually to copy.');
    }
  }

  if (loading && !mcpStatus) {
    return (
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 text-sm text-slate-600 dark:text-slate-400">
        Loading MCP integration configuration...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* A. MCP Server Status Overview */}
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">
              Model Context Protocol (MCP) Server
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 max-w-2xl">
              Expose MemoryMesh as an authoritative, centralized memory layer for compatible AI
              assistants and IDEs over STDIO or authenticated Streamable HTTP.
            </p>
          </div>
          <button
            type="button"
            onClick={onRefresh}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-700 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${busy ? 'animate-spin' : ''}`} strokeWidth={1.75} />
            <span>Refresh Status</span>
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 pt-2 border-t border-slate-100 dark:border-slate-800">
          <div>
            <div className="text-xs text-slate-500 dark:text-slate-400">Server Status</div>
            <div className="mt-1 text-sm font-semibold text-slate-900 dark:text-slate-100">
              {mcpStatus?.status === 'ready' ? 'Ready' : 'Stopped'} · v{mcpStatus?.serverVersion || '1.0.0'}
            </div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
              {mcpStatus?.hasOfficialSdk ? 'Official MCP Python SDK' : 'Built-in JSON-RPC 2.0 Runtime'}
            </div>
          </div>

          <div>
            <div className="text-xs text-slate-500 dark:text-slate-400">Transports</div>
            <div className="mt-1 text-sm font-semibold text-slate-900 dark:text-slate-100">
              STDIO · Streamable HTTP
            </div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 tabular-nums">
              Endpoint: /mcp
            </div>
          </div>

          <div>
            <div className="text-xs text-slate-500 dark:text-slate-400">Access Policy</div>
            <div className="mt-1 text-sm font-semibold text-slate-900 dark:text-slate-100">
              {sec?.allow_writes ? 'Read + Controlled Write' : 'Read-Only (Default)'}
            </div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
              {sec?.allow_writes
                ? `Allowed sources: ${mcpStatus?.allowedWriteSources.join(', ')}`
                : 'add_memory blocked until authorized'}
            </div>
          </div>

          <div>
            <div className="text-xs text-slate-500 dark:text-slate-400">Exposed Surface</div>
            <div className="mt-1 text-sm font-semibold text-slate-900 dark:text-slate-100 tabular-nums">
              {mcpStatus?.tools.length ?? 7} Tools · {mcpStatus?.resources.length ?? 5} Resources ·{' '}
              {mcpStatus?.prompts.length ?? 4} Prompts
            </div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
              Single shared SQLite engine
            </div>
          </div>
        </div>
      </section>

      {/* B. Security & Authorization Controls */}
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-5">
        <div className="flex items-center gap-2">
          <Shield className="w-4 h-4 text-blue-600 dark:text-blue-400" strokeWidth={1.75} />
          <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
            Security &amp; Access Controls
          </h3>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Write Permission */}
          <div className="p-4 rounded-lg border border-slate-200 dark:border-slate-800 space-y-3">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="text-sm font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-1.5">
                  {sec?.allow_writes ? (
                    <Unlock className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" strokeWidth={1.75} />
                  ) : (
                    <Lock className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" strokeWidth={1.75} />
                  )}
                  <span>External Write Operations (`add_memory`)</span>
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  Disabled by default. When enabled, writes still run through MemoryMesh&apos;s
                  deterministic conflict rules (`R0–R11`) and reject `manual_override` or
                  authoritative system sources.
                </p>
              </div>
              <button
                type="button"
                disabled={busy || Boolean(sec?.write_env_override)}
                onClick={() => onUpdateSettings({ allow_writes: !sec?.allow_writes })}
                className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 disabled:opacity-50 ${
                  sec?.allow_writes
                    ? 'bg-amber-600 text-white hover:bg-amber-700'
                    : 'bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 hover:bg-slate-800 dark:hover:bg-slate-200'
                }`}
              >
                {sec?.allow_writes ? 'Disable Writes' : 'Enable Writes'}
              </button>
            </div>
            {sec?.write_env_override && (
              <div className="text-[11px] text-amber-700 dark:text-amber-300">
                Locked by server environment variable `MEMORYMESH_MCP_ALLOW_WRITE={sec.write_env_override}`.
              </div>
            )}
          </div>

          {/* Remote Streamable HTTP & Auth */}
          <div className="p-4 rounded-lg border border-slate-200 dark:border-slate-800 space-y-3">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="text-sm font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-1.5">
                  <KeyRound className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" strokeWidth={1.75} />
                  <span>Remote Streamable HTTP (`/mcp`)</span>
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  Bearer authentication is required for all HTTP requests. Stored credentials are
                  salted scrypt hashes and are never displayed again after generation.
                </p>
              </div>
              <button
                type="button"
                disabled={busy}
                onClick={() => onUpdateSettings({ remote_enabled: !sec?.remote_enabled })}
                className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 disabled:opacity-50 ${
                  sec?.remote_enabled
                    ? 'bg-blue-600 text-white hover:bg-blue-700'
                    : 'bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200 hover:bg-slate-200 dark:hover:bg-slate-700'
                }`}
              >
                {sec?.remote_enabled ? 'Disable Remote HTTP' : 'Enable Remote HTTP'}
              </button>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-100 dark:border-slate-800 text-xs">
              <div className="text-slate-600 dark:text-slate-300">
                Auth Status:{' '}
                <span className="font-semibold text-slate-900 dark:text-slate-100">
                  {sec?.auth_configured ? `Configured (${sec.token_hint || sec.auth_source})` : 'Not configured'}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={busy || sec?.auth_source === 'env'}
                  onClick={onGenerateToken}
                  className="px-2.5 py-1.5 text-xs font-medium rounded-md bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
                >
                  {sec?.auth_configured ? 'Rotate Token' : 'Generate Token'}
                </button>
                {sec?.auth_source === 'token' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={onRevokeToken}
                    className="px-2.5 py-1.5 text-xs font-medium rounded-md border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
                  >
                    Revoke
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>

        {oneTimeToken && (
          <div className="p-4 rounded-lg border border-blue-200 dark:border-blue-800 bg-blue-50/70 dark:bg-blue-950/30 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-blue-900 dark:text-blue-200">
                New Bearer Token (displayed once — copy now)
              </span>
              <button
                type="button"
                onClick={onClearOneTimeToken}
                className="text-xs text-blue-700 dark:text-blue-300 hover:underline"
              >
                Dismiss
              </button>
            </div>
            <div className="flex items-center gap-2">
              <code className="flex-1 px-3 py-2 rounded-md bg-white dark:bg-slate-950 border border-blue-200 dark:border-blue-900 font-mono text-xs text-slate-900 dark:text-slate-100 overflow-x-auto">
                {oneTimeToken}
              </code>
              <button
                type="button"
                onClick={() => handleCopy('token', oneTimeToken, 'MCP Bearer token')}
                className="inline-flex items-center gap-1 px-3 py-2 text-xs font-semibold rounded-md bg-blue-600 text-white hover:bg-blue-700 whitespace-nowrap shrink-0"
              >
                {copiedKey === 'token' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                <span>{copiedKey === 'token' ? 'Copied' : 'Copy'}</span>
              </button>
            </div>
          </div>
        )}
      </section>

      {/* C. Supported Tools, Resources & Prompts */}
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              MCP Capabilities Catalog
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Read-only retrieval, dependency analysis, conflict simulation, and permission-gated ingestion.
            </p>
          </div>
          <div className="flex items-center gap-1 p-1 bg-slate-100 dark:bg-slate-800 rounded-lg">
            {(['tools', 'resources', 'prompts'] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                onClick={() => setCatalogTab(tab)}
                className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors capitalize whitespace-nowrap shrink-0 ${
                  catalogTab === tab
                    ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
              >
                {tab}
              </button>
            ))}
          </div>
        </div>

        {catalogTab === 'tools' && (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                  <th className="py-2.5 pr-4 font-semibold">Tool Name</th>
                  <th className="py-2.5 pr-4 font-semibold">Description</th>
                  <th className="py-2.5 pr-4 font-semibold">Permission</th>
                  <th className="py-2.5 font-semibold">Availability</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {(mcpStatus?.tools || []).map((tool) => (
                  <tr key={tool.name} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="py-3 pr-4 font-mono font-semibold text-slate-900 dark:text-slate-100 whitespace-nowrap">
                      {tool.name}
                    </td>
                    <td className="py-3 pr-4 text-slate-600 dark:text-slate-300 leading-relaxed">
                      {tool.description}
                    </td>
                    <td className="py-3 pr-4 whitespace-nowrap font-medium text-slate-700 dark:text-slate-300">
                      {tool.permission === 'write' ? 'Write (Controlled)' : 'Read-only'}
                    </td>
                    <td className="py-3 whitespace-nowrap font-semibold">
                      <span
                        className={
                          tool.available
                            ? 'text-emerald-600 dark:text-emerald-400'
                            : 'text-amber-600 dark:text-amber-400'
                        }
                      >
                        {tool.available ? 'Available' : 'Disabled (Read-only mode)'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {catalogTab === 'resources' && (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                  <th className="py-2.5 pr-4 font-semibold">Resource URI</th>
                  <th className="py-2.5 pr-4 font-semibold">Name</th>
                  <th className="py-2.5 font-semibold">Description</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {(mcpStatus?.resources || []).map((res) => (
                  <tr key={res.uri} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="py-3 pr-4 font-mono font-semibold text-blue-600 dark:text-blue-400 whitespace-nowrap">
                      {res.uri}
                    </td>
                    <td className="py-3 pr-4 font-medium text-slate-900 dark:text-slate-100 whitespace-nowrap">
                      {res.name}
                    </td>
                    <td className="py-3 text-slate-600 dark:text-slate-300">{res.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {catalogTab === 'prompts' && (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                  <th className="py-2.5 pr-4 font-semibold">Prompt ID</th>
                  <th className="py-2.5 pr-4 font-semibold">Title</th>
                  <th className="py-2.5 font-semibold">Workflow Guidance</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {(mcpStatus?.prompts || []).map((prompt) => (
                  <tr key={prompt.name} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="py-3 pr-4 font-mono font-semibold text-slate-900 dark:text-slate-100 whitespace-nowrap">
                      {prompt.name}
                    </td>
                    <td className="py-3 pr-4 font-medium text-slate-900 dark:text-slate-100 whitespace-nowrap">
                      {prompt.title}
                    </td>
                    <td className="py-3 text-slate-600 dark:text-slate-300">{prompt.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* D. Connection Instructions & Copyable Client Configs */}
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Terminal className="w-4 h-4 text-blue-600 dark:text-blue-400" strokeWidth={1.75} />
            <div>
              <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Client Setup &amp; Configuration
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Generated directly from the active Python executable and project paths in this environment.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1 p-1 bg-slate-100 dark:bg-slate-800 rounded-lg">
            {(
              [
                ['claude', 'Claude Desktop'],
                ['cursor', 'Cursor'],
                ['vscode', 'VS Code'],
                ['http', 'Streamable HTTP'],
                ['providers', 'ChatGPT & Gemini'],
              ] as Array<[ClientTab, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setClientTab(id)}
                className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                  clientTab === id
                    ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs border-y border-slate-100 dark:border-slate-800 py-3">
          <div>
            <span className="text-slate-500 dark:text-slate-400">Python Executable:</span>
            <div className="font-mono text-slate-900 dark:text-slate-100 truncate mt-0.5">
              {env?.pythonExecutable || 'python3'}
            </div>
          </div>
          <div>
            <span className="text-slate-500 dark:text-slate-400">MCP Server Script:</span>
            <div className="font-mono text-slate-900 dark:text-slate-100 truncate mt-0.5">
              {env?.mcpServerScript || 'memorymesh/memorymesh/mcp_server.py'}
            </div>
          </div>
          <div>
            <span className="text-slate-500 dark:text-slate-400">Working Directory:</span>
            <div className="font-mono text-slate-900 dark:text-slate-100 truncate mt-0.5">
              {env?.workingDir || 'memorymesh'}
            </div>
          </div>
        </div>

        {clientTab === 'claude' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs text-slate-600 dark:text-slate-300">
                Paste into <code className="font-mono">claude_desktop_config.json</code> (Settings →
                Developer → Edit Config), then restart Claude Desktop and verify MemoryMesh tools appear.
              </div>
              <button
                type="button"
                onClick={() => handleCopy('claude', clientConfigs.claudeConfig, 'Claude Desktop config')}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0"
              >
                {copiedKey === 'claude' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                <span>Copy JSON</span>
              </button>
            </div>
            <pre className="p-4 rounded-lg bg-slate-950 text-slate-100 font-mono text-xs overflow-x-auto leading-relaxed">
              {clientConfigs.claudeConfig}
            </pre>
          </div>
        )}

        {clientTab === 'cursor' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs text-slate-600 dark:text-slate-300">
                Save to <code className="font-mono">~/.cursor/mcp.json</code> (global) or{' '}
                <code className="font-mono">.cursor/mcp.json</code> (workspace). Supports both local STDIO
                and authenticated Streamable HTTP.
              </div>
              <button
                type="button"
                onClick={() => handleCopy('cursor', clientConfigs.cursorConfig, 'Cursor MCP config')}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0"
              >
                {copiedKey === 'cursor' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                <span>Copy JSON</span>
              </button>
            </div>
            <pre className="p-4 rounded-lg bg-slate-950 text-slate-100 font-mono text-xs overflow-x-auto leading-relaxed">
              {clientConfigs.cursorConfig}
            </pre>
          </div>
        )}

        {clientTab === 'vscode' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs text-slate-600 dark:text-slate-300">
                Save to workspace <code className="font-mono">.vscode/mcp.json</code> (uses top-level{' '}
                <code className="font-mono">servers</code> key with <code className="font-mono">type: &quot;stdio&quot;</code>).
              </div>
              <button
                type="button"
                onClick={() => handleCopy('vscode', clientConfigs.vscodeConfig, 'VS Code MCP config')}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0"
              >
                {copiedKey === 'vscode' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                <span>Copy JSON</span>
              </button>
            </div>
            <pre className="p-4 rounded-lg bg-slate-950 text-slate-100 font-mono text-xs overflow-x-auto leading-relaxed">
              {clientConfigs.vscodeConfig}
            </pre>
          </div>
        )}

        {clientTab === 'http' && (
          <div className="space-y-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="text-xs text-slate-600 dark:text-slate-300">
                  Option 1: Connect directly to this MemoryMesh server&apos;s authenticated{' '}
                  <code className="font-mono">/mcp</code> endpoint (enable Remote HTTP &amp; generate a Bearer
                  token above).
                </div>
                <button
                  type="button"
                  onClick={() => handleCopy('http-cfg', clientConfigs.httpClientConfig, 'HTTP client config')}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0"
                >
                  {copiedKey === 'http-cfg' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                  <span>Copy JSON</span>
                </button>
              </div>
              <pre className="p-4 rounded-lg bg-slate-950 text-slate-100 font-mono text-xs overflow-x-auto">
                {clientConfigs.httpClientConfig}
              </pre>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="text-xs text-slate-600 dark:text-slate-300">
                  Option 2: Launch standalone Python Streamable HTTP MCP server bound to localhost:
                </div>
                <button
                  type="button"
                  onClick={() => handleCopy('http-cmd', clientConfigs.standaloneHttpCmd, 'HTTP server command')}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 whitespace-nowrap shrink-0"
                >
                  {copiedKey === 'http-cmd' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                  <span>Copy Command</span>
                </button>
              </div>
              <pre className="p-3 rounded-lg bg-slate-950 text-slate-100 font-mono text-xs overflow-x-auto">
                {clientConfigs.standaloneHttpCmd}
              </pre>
            </div>
          </div>
        )}

        {clientTab === 'providers' && (
          <div className="space-y-3 text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
            <div className="p-4 rounded-lg border border-slate-200 dark:border-slate-800 space-y-1.5">
              <div className="font-semibold text-slate-900 dark:text-slate-100">
                OpenAI / ChatGPT
              </div>
              <p>
                Web-based ChatGPT cannot run local STDIO commands directly. Compatible ChatGPT tiers
                and the OpenAI Responses API require a public HTTPS Streamable HTTP endpoint (or secure
                tunnel) protected by Bearer authentication, and personal consumer plans may restrict
                external MCP servers to read/fetch operations.
              </p>
            </div>
            <div className="p-4 rounded-lg border border-slate-200 dark:border-slate-800 space-y-1.5">
              <div className="font-semibold text-slate-900 dark:text-slate-100">
                Google Gemini Ecosystem
              </div>
              <p>
                MemoryMesh already uses the server-side Gemini API for fact extraction and natural-language
                query parsing. Consumer Gemini apps do not accept arbitrary local STDIO MCP configs, while
                Gemini Enterprise custom MCP data stores require admin provisioning over authenticated
                Streamable HTTP. Use MemoryMesh&apos;s built-in Ask Memory or the Responses/Agent SDK
                bridge for local workflows.
              </p>
            </div>
          </div>
        )}
      </section>

      {/* E. Connection & Tool Activity Log */}
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              MCP Connection &amp; Tool Activity
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Recent handshakes, authorization checks, and tool calls (redacted of tokens and secrets).
            </p>
          </div>
          <button
            type="button"
            disabled={busy || !(mcpStatus?.activity?.length)}
            onClick={onClearActivity}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
          >
            <Trash2 className="w-3.5 h-3.5" strokeWidth={1.75} />
            <span>Clear Activity</span>
          </button>
        </div>

        {!mcpStatus?.activity?.length ? (
          <div className="py-8 text-center text-xs text-slate-500 dark:text-slate-400 border border-dashed border-slate-200 dark:border-slate-800 rounded-lg">
            No MCP client activity recorded yet. Connect Claude Desktop, Cursor, VS Code, or an HTTP
            client to see live handshakes and tool calls here.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                  <th className="py-2 pr-4 font-semibold">Timestamp</th>
                  <th className="py-2 pr-4 font-semibold">Transport</th>
                  <th className="py-2 pr-4 font-semibold">Method / Tool</th>
                  <th className="py-2 pr-4 font-semibold">Outcome</th>
                  <th className="py-2 font-semibold">Summary</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {mcpStatus.activity.map((ev, idx) => (
                  <tr key={`${ev.timestamp}-${idx}`} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="py-2.5 pr-4 tabular-nums text-slate-600 dark:text-slate-400 whitespace-nowrap">
                      {formatDateTime(ev.timestamp)}
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-slate-700 dark:text-slate-300 whitespace-nowrap">
                      {ev.transport}
                    </td>
                    <td className="py-2.5 pr-4 font-mono font-semibold text-slate-900 dark:text-slate-100 whitespace-nowrap">
                      {ev.tool ? `${ev.method} (${ev.tool})` : ev.method}
                    </td>
                    <td className="py-2.5 pr-4 whitespace-nowrap font-semibold">
                      <span
                        className={
                          ev.status === 'ok'
                            ? 'text-emerald-600 dark:text-emerald-400'
                            : ev.status === 'denied'
                              ? 'text-amber-600 dark:text-amber-400'
                              : 'text-red-600 dark:text-red-400'
                        }
                      >
                        {ev.status === 'ok' ? 'Success' : ev.status === 'denied' ? 'Denied' : 'Error'}
                      </span>
                    </td>
                    <td className="py-2.5 text-slate-600 dark:text-slate-300">{ev.summary}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};
