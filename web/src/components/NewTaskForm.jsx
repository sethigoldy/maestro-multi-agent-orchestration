import React, { useState } from "react";
import { rpc } from "../lib/rpc.js";
import { agentOptions } from "../lib/actions.js";
import { buildHandoff } from "../lib/newtask.js";
import { Button, ErrorText, inputStyle } from "./ui.jsx";

// Start a task from the console. Delegates through the daemon's
// tasks/delegate JSON-RPC method, the same path the CLI and MCP server use.
// With no agent chosen, routing is left to the workspace [defaults] (or the
// task parks with a question), exactly like `maestro delegate`.
export default function NewTaskForm({ agents, discovered, workspaces, onCreated, onClose }) {
  const options = agentOptions(agents, discovered);
  const [request, setRequest] = useState("");
  const [title, setTitle] = useState("");
  const [workspace, setWorkspace] = useState(workspaces.length ? workspaces[0].workspace : "");
  const [agent, setAgent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function submit() {
    if (!request.trim()) return setError("Describe what the agent should do.");
    if (!workspace.trim()) return setError("Pick or type a workspace directory.");
    setBusy(true);
    setError(null);
    try {
      const result = await rpc("tasks/delegate", {
        handoff: buildHandoff({ request, title, agent }),
        workspace: workspace.trim(),
      });
      if (result && result.task_id) onCreated(result.task_id);
      else onClose();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const labelStyle = { fontSize: 12, color: "var(--dim)", display: "block", marginBottom: 4 };
  return (
    <section aria-label="new task" style={{ padding: 16, borderBottom: "1px solid var(--border)", background: "var(--panel)" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <strong>New task</strong>
        <span style={{ flex: 1 }} />
        <Button disabled={busy} onClick={onClose}>Close</Button>
      </div>
      <div style={{ display: "grid", gap: 10, marginTop: 12, maxWidth: 720 }}>
        <label>
          <span style={labelStyle}>What should the agent do?</span>
          <textarea
            value={request}
            onChange={(e) => setRequest(e.target.value)}
            rows={3}
            placeholder="Add a health-check endpoint"
            style={{ ...inputStyle, width: "100%", boxSizing: "border-box", resize: "vertical" }}
            aria-label="request"
          />
        </label>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <label style={{ flex: 2, minWidth: 200 }}>
            <span style={labelStyle}>Title (optional)</span>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="first line of the request"
              style={{ ...inputStyle, width: "100%", boxSizing: "border-box" }}
              aria-label="title"
            />
          </label>
          <label style={{ flex: 2, minWidth: 200 }}>
            <span style={labelStyle}>Workspace</span>
            <input
              value={workspace}
              onChange={(e) => setWorkspace(e.target.value)}
              list="maestro-workspaces"
              placeholder="/path/to/repo"
              style={{ ...inputStyle, width: "100%", boxSizing: "border-box" }}
              aria-label="workspace"
            />
            <datalist id="maestro-workspaces">
              {workspaces.map((w) => (
                <option key={w.workspace} value={w.workspace} />
              ))}
            </datalist>
          </label>
          <label style={{ flex: 1, minWidth: 180 }}>
            <span style={labelStyle}>Agent</span>
            <select value={agent} onChange={(e) => setAgent(e.target.value)} style={{ ...inputStyle, width: "100%" }} aria-label="agent">
              <option value="">Default (config / ask)</option>
              {options.map((o) => (
                <option key={o.name} value={o.name}>{o.label}</option>
              ))}
            </select>
          </label>
        </div>
        {workspaces.length === 0 && (
          <div style={{ color: "var(--dim)", fontSize: 13 }}>No workspace with tasks yet — type a git repository path.</div>
        )}
        {options.length === 0 && (
          <div style={{ color: "var(--dim)", fontSize: 13 }}>No agents are registered — run maestro agents register-discovered (or maestro quickstart).</div>
        )}
        <div>
          <Button kind="primary" disabled={busy || !request.trim() || !workspace.trim()} onClick={submit}>
            {busy ? "Starting…" : "Start task"}
          </Button>
        </div>
        <ErrorText error={error} />
      </div>
    </section>
  );
}
