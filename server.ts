import 'dotenv/config';
import { execFile } from 'child_process';
import express from 'express';
import path from 'path';
import { createServer as createViteServer } from 'vite';

const PORT = 3000;
const BRIDGE_PATH = path.resolve(process.cwd(), 'memorymesh', 'cli_bridge.py');

function runBridge(payload: Record<string, unknown>): Promise<any> {
  return new Promise((resolve, reject) => {
    const child = execFile(
      'python3',
      [BRIDGE_PATH],
      { cwd: path.resolve(process.cwd(), 'memorymesh'), maxBuffer: 10 * 1024 * 1024 },
      (error, stdout, stderr) => {
        if (error) {
          reject(new Error(stderr || error.message));
          return;
        }
        try {
          resolve(JSON.parse(stdout));
        } catch {
          reject(new Error(`Invalid JSON from bridge: ${stdout}`));
        }
      },
    );
    child.stdin?.write(JSON.stringify(payload));
    child.stdin?.end();
  });
}

async function startServer() {
  const app = express();
  app.use(express.json());

  app.get('/api/state', async (_req, res) => {
    try {
      const data = await runBridge({ action: 'state' });
      res.json(data.state);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to load state' });
    }
  });

  app.post('/api/ingest', async (req, res) => {
    try {
      const { raw_input, source, timestamp, input_type, use_llm } = req.body ?? {};
      const data = await runBridge({
        action: 'ingest',
        raw_input: raw_input ?? '',
        source: source || 'engineer_note',
        timestamp: timestamp || new Date().toISOString().slice(0, 19),
        input_type: input_type || 'text',
        use_llm: use_llm ?? true,
      });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Ingestion failed' });
    }
  });

  app.post('/api/demo/step', async (req, res) => {
    try {
      const data = await runBridge({
        action: 'demo_step',
        scenario_id: req.body?.scenario_id ?? 1,
        use_llm: req.body?.use_llm ?? false,
      });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Demo step failed' });
    }
  });

  app.post('/api/demo', async (req, res) => {
    try {
      const data = await runBridge({ action: 'demo_all', use_llm: req.body?.use_llm ?? false });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Demo run failed' });
    }
  });

  app.post('/api/reset', async (_req, res) => {
    try {
      const data = await runBridge({ action: 'reset' });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Reset failed' });
    }
  });

  app.get('/api/query', async (req, res) => {
    try {
      const data = await runBridge({
        action: 'query',
        entity: String(req.query.entity || ''),
        attribute: String(req.query.attribute || ''),
        scope: String(req.query.scope || 'global'),
        as_of: req.query.as_of ? String(req.query.as_of) : null,
      });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Query failed' });
    }
  });

  app.post('/api/answer', async (req, res) => {
    try {
      const data = await runBridge({
        action: 'answer',
        question: req.body?.question || '',
        scope: req.body?.scope || 'global',
        include_plans: Boolean(req.body?.include_plans),
        use_llm: Boolean(req.body?.use_llm),
      });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Question answering failed' });
    }
  });

  app.post('/api/conflicts/resolve', async (req, res) => {
    try {
      const data = await runBridge({
        action: 'resolve_conflict',
        conflict_id: req.body?.conflict_id,
        choice: req.body?.choice,
        scope_a: req.body?.scope_a,
        scope_b: req.body?.scope_b,
      });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Conflict resolution failed' });
    }
  });

  app.post('/api/aliases/merge', async (req, res) => {
    try {
      const data = await runBridge({
        action: 'merge_alias',
        alias_name: req.body?.alias_name,
        target_name: req.body?.target_name,
      });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Alias merge failed' });
    }
  });

  app.post('/api/aliases/suggestions/dismiss', async (req, res) => {
    try {
      const data = await runBridge({
        action: 'dismiss_alias_suggestion',
        suggestion_id: req.body?.suggestion_id,
      });
      if (data?.error) {
        res.status(Number(data.statusCode) || 400).json(data);
        return;
      }
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to dismiss alias suggestion' });
    }
  });

  app.post('/api/entities/type', async (req, res) => {
    try {
      const data = await runBridge({
        action: 'update_entity_type',
        entity: req.body?.entity ?? '',
        entity_type: req.body?.entity_type ?? '',
      });
      if (data?.error) {
        res.status(Number(data.statusCode) || 400).json(data);
        return;
      }
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to update entity type' });
    }
  });

  app.post('/api/manual-override', async (req, res) => {
    try {
      const body = req.body ?? {};
      const data = await runBridge({
        action: 'manual_override',
        entity: body.entity ?? '',
        attribute: body.attribute ?? '',
        value: body.value ?? '',
        scope: body.scope || 'global',
        timestamp: body.timestamp || null,
        asserted_by: body.asserted_by ?? '',
        reason: body.reason ?? '',
        force_replace: Boolean(body.force_replace),
        system_confidence:
          body.system_confidence === 0 || body.system_confidence
            ? Number(body.system_confidence)
            : null,
        original_decision_id: body.original_decision_id ?? null,
        original_memory_id: body.original_memory_id ?? null,
      });
      if (data?.error) {
        res.status(Number(data.statusCode) || 400).json(data);
        return;
      }
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Manual override failed' });
    }
  });

  app.post('/api/manual-override/undo', async (req, res) => {
    try {
      const body = req.body ?? {};
      const data = await runBridge({
        action: 'undo_override',
        memory_id: body.memory_id,
        undone_by: body.undone_by ?? 'System Administrator',
        reason: body.reason ?? 'Manual override reversed',
        effective_time: body.effective_time || null,
      });
      if (data?.error) {
        res.status(Number(data.statusCode) || 409).json(data);
        return;
      }
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Undo override failed' });
    }
  });

  app.get('/api/integrity', async (_req, res) => {
    try {
      const data = await runBridge({ action: 'integrity' });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Integrity check failed' });
    }
  });

  app.get('/api/evaluate', async (req, res) => {
    try {
      const mode = String(req.query.mode || 'regression');
      const filterKind = String(req.query.filter || 'recent');
      const dateFrom = req.query.date_from ? String(req.query.date_from) : null;
      const dateTo = req.query.date_to ? String(req.query.date_to) : null;
      const evaluateAll = String(req.query.evaluate_all || '').toLowerCase() === 'true';
      const forceRefresh = String(req.query.refresh || '').toLowerCase() === 'true';
      const data = await runBridge({
        action: 'evaluate',
        mode,
        filter_kind: filterKind,
        date_from: dateFrom,
        date_to: dateTo,
        evaluate_all: evaluateAll,
        force_refresh: forceRefresh,
      });
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Evaluation failed' });
    }
  });

  // MCP Integration Management Routes (UI controls; never returns secret tokens after generation)
  app.get('/api/mcp/status', async (_req, res) => {
    try {
      const data = await runBridge({ action: 'mcp_status' });
      res.json(data.mcp);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to load MCP status' });
    }
  });

  app.post('/api/mcp/settings', async (req, res) => {
    try {
      const body = req.body ?? {};
      const data = await runBridge({
        action: 'mcp_settings',
        allow_writes: typeof body.allow_writes === 'boolean' ? body.allow_writes : null,
        remote_enabled: typeof body.remote_enabled === 'boolean' ? body.remote_enabled : null,
      });
      res.json(data.mcp);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to update MCP settings' });
    }
  });

  app.post('/api/mcp/token', async (req, res) => {
    try {
      const mode = String(req.body?.mode || 'generate');
      if (mode === 'revoke') {
        const data = await runBridge({ action: 'mcp_token_revoke' });
        res.json({ mcp: data.mcp });
        return;
      }
      const data = await runBridge({ action: 'mcp_token_generate' });
      res.setHeader('Cache-Control', 'no-store');
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to manage MCP auth token' });
    }
  });

  app.post('/api/mcp/activity/clear', async (_req, res) => {
    try {
      const data = await runBridge({ action: 'mcp_activity_clear' });
      res.json(data.mcp);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to clear MCP activity log' });
    }
  });

  // Streamable HTTP MCP Endpoint (requires valid Bearer token and remote_enabled)
  app.all('/mcp', async (req, res) => {
    try {
      const authHeader = typeof req.headers.authorization === 'string' ? req.headers.authorization : '';
      const sessionId = typeof req.headers['mcp-session-id'] === 'string' ? req.headers['mcp-session-id'] : null;
      const data = await runBridge({
        action: 'mcp_http',
        http_method: req.method,
        authorization: authHeader,
        session_id: sessionId,
        rpc_payload: req.body,
      });
      const statusCode = Number(data?.statusCode || 200);
      if (statusCode === 401) {
        res.setHeader('WWW-Authenticate', 'Bearer realm="MemoryMesh MCP"');
      }
      res.setHeader('Cache-Control', 'no-store');
      if (data?.sessionId) {
        res.setHeader('Mcp-Session-Id', String(data.sessionId));
      }
      if (statusCode === 202 || data?.body === null || data?.body === undefined) {
        res.status(statusCode).end();
        return;
      }
      res.status(statusCode).json(data.body);
    } catch (err) {
      res.status(500).json({
        jsonrpc: '2.0',
        id: null,
        error: { code: -32603, message: err instanceof Error ? err.message : 'MCP endpoint failure' },
      });
    }
  });

  if (process.env.NODE_ENV !== 'production') {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.resolve(process.cwd(), 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  app.listen(PORT, '0.0.0.0', () => {
    console.log(`MemoryMesh server running on http://0.0.0.0:${PORT}`);
  });
}

startServer();
