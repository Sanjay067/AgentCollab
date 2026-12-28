"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:4000";
const WS_URL = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:4000";
const DEFAULT_OP_KEY = process.env.NEXT_PUBLIC_OPERATOR_KEY || "dev-operator-secret-change-me";

interface Capability {
  capability: string;
  description: string;
  verified: boolean;
}

interface Agent {
  id: string;
  name: string;
  owner_id: string;
  key_id: string;
  status: "active" | "paused" | "terminated";
  permissions: { can_request_tasks?: boolean; can_accept_tasks?: boolean };
  max_concurrent_tasks: number;
  active_tasks: number;
  reputation: number;
  s_score: number;
  f_score: number;
  penalty_points: number;
  capabilities: Capability[];
  created_at: string;
}

interface Subtask {
  id: string;
  task_id: string;
  step_order: number;
  capability_required: string;
  assigned_agent_id: string | null;
  assigned_agent_name?: string | null;
  status: string;
  retry_count: number;
  accepted_output: Record<string, unknown> | null;
  validation_feedback: Record<string, unknown> | null;
}

interface Task {
  id: string;
  kind: string;
  title: string;
  status: string;
  message_count: number;
  max_messages: number;
  llm_calls_used: number;
  max_llm_calls: number;
  deadline_at: string;
  subtasks: Subtask[];
}

interface DiscoveryLog {
  id: string;
  requester_name: string;
  selected_agent_name: string | null;
  required_capabilities: string[];
  candidates: {
    ranked: Array<{
      agent_id: string;
      name: string;
      owner_id: string;
      score: number;
      reputation: number;
      capability_match: number;
      availability: number;
      reason: string;
    }>;
    excluded: Array<{ name: string; owner_id: string; reason: string }>;
  };
  created_at: string;
}

interface ReputationEvent {
  id: string;
  agent_name: string;
  requester_name: string | null;
  requester_owner: string | null;
  requester_weight: number;
  pair_decay: number;
  delta_s: number;
  delta_f: number;
  penalty_delta: number;
  score_before: number;
  score_after: number;
  reason: string;
  evidence: Record<string, unknown>;
  created_at: string;
}

interface AuditLog {
  id: string;
  actor_type: string;
  actor_id: string;
  action: string;
  target_type: string;
  target_id: string;
  reason: string;
  created_at: string;
}

interface ClusterFlag {
  id: string;
  owner_ids: string[];
  agent_ids: string[];
  reason: string;
  created_at: string;
}

interface Dispute {
  id: string;
  task_title: string;
  claimant_name: string;
  respondent_name: string | null;
  claim: string;
  claim_evidence: Record<string, unknown>;
  clarification: string | null;
  clarification_evidence: Record<string, unknown> | null;
  rounds_used: number;
  status: string;
  resolution: string | null;
  resolved_by: string | null;
  created_at: string;
}

const STATUS_BADGE: Record<string, string> = {
  active: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  paused: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  terminated: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  validated: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  completed: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  in_progress: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  accepted: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  proposed: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  retry_requested: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  failed: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  interrupted: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  pending: "bg-slate-700/60 text-slate-300 border-slate-600",
  resolved: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  clarified: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  open: "bg-sky-500/15 text-sky-300 border-sky-500/30",
};

type TabKey = "directory" | "tasks" | "discovery" | "trust" | "audit" | "disputes";

export default function DashboardClient() {
  const [tab, setTab] = useState<TabKey>("directory");
  const [wsConnected, setWsConnected] = useState(false);
  const [operatorKey, setOperatorKey] = useState(DEFAULT_OP_KEY);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const [agents, setAgents] = useState<Agent[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [discoveryLogs, setDiscoveryLogs] = useState<DiscoveryLog[]>([]);
  const [repEvents, setRepEvents] = useState<ReputationEvent[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [clusters, setClusters] = useState<ClusterFlag[]>([]);
  const [disputes, setDisputes] = useState<Dispute[]>([]);

  const [tokenOwner, setTokenOwner] = useState("");
  const [issuedToken, setIssuedToken] = useState<string | null>(null);
  const [controlModal, setControlModal] = useState<{
    agent: Agent;
    action: "pause" | "resume" | "terminate";
  } | null>(null);
  const [controlReason, setControlReason] = useState("");

  const [disputeModal, setDisputeModal] = useState<Dispute | null>(null);
  const [humanResolution, setHumanResolution] = useState("");

  const fetchAll = useCallback(async () => {
    try {
      const [aRes, tRes, dRes, rRes, auRes, cRes, dispRes] = await Promise.all([
        fetch(`${API_URL}/api/agents`),
        fetch(`${API_URL}/api/tasks`),
        fetch(`${API_URL}/api/discovery/logs?limit=25`),
        fetch(`${API_URL}/api/admin/reputation-events?limit=40`),
        fetch(`${API_URL}/api/admin/audit-logs?limit=60`),
        fetch(`${API_URL}/api/admin/clusters`),
        fetch(`${API_URL}/api/disputes`).catch(() => null),
      ]);

      if (aRes.ok) setAgents((await aRes.json()).agents || []);
      if (tRes.ok) setTasks((await tRes.json()).tasks || []);
      if (dRes.ok) setDiscoveryLogs((await dRes.json()).discovery_logs || []);
      if (rRes.ok) setRepEvents((await rRes.json()).events || []);
      if (auRes.ok) setAuditLogs((await auRes.json()).audit_logs || []);
      if (cRes.ok) setClusters((await cRes.json()).clusters || []);
      if (dispRes && dispRes.ok) setDisputes((await dispRes.json()).disputes || []);
      setErrorBanner(null);
    } catch (err) {
      setErrorBanner(
        `Cannot reach AgentCollab server at ${API_URL} (${err instanceof Error ? err.message : "network error"})`
      );
    }
  }, []);

  useEffect(() => {
    fetchAll();
    const timer = setInterval(fetchAll, 8000);
    return () => clearInterval(timer);
  }, [fetchAll]);

  useEffect(() => {
    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(`${WS_URL}/ws/dashboard`);
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => setWsConnected(false);
      ws.onerror = () => setWsConnected(false);
      ws.onmessage = () => {
        fetchAll();
      };
    } catch {
      setWsConnected(false);
    }
    return () => ws?.close();
  }, [fetchAll]);

  async function handleIssueToken(e: React.FormEvent) {
    e.preventDefault();
    if (!tokenOwner.trim()) return;
    const res = await fetch(`${API_URL}/api/admin/registration-tokens`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-operator-key": operatorKey },
      body: JSON.stringify({ owner_id: tokenOwner.trim() }),
    });
    const data = await res.json();
    if (!res.ok) {
      setErrorBanner(data.error || "Failed to issue registration token");
      return;
    }
    setIssuedToken(data.token);
    setTokenOwner("");
    fetchAll();
  }

  async function handleControlSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!controlModal || !controlReason.trim()) return;
    const { agent, action } = controlModal;
    const res = await fetch(`${API_URL}/api/admin/agents/${agent.id}/${action}`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-operator-key": operatorKey },
      body: JSON.stringify({ reason: controlReason.trim() }),
    });
    const data = await res.json();
    if (!res.ok) {
      setErrorBanner(data.error || `Failed to ${action} agent`);
      return;
    }
    setControlModal(null);
    setControlReason("");
    fetchAll();
  }

  async function handleResolveDispute(e: React.FormEvent) {
    e.preventDefault();
    if (!disputeModal || !humanResolution.trim()) return;
    const res = await fetch(`${API_URL}/api/admin/disputes/${disputeModal.id}/resolve`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-operator-key": operatorKey },
      body: JSON.stringify({ resolution: humanResolution.trim() }),
    });
    const data = await res.json();
    if (!res.ok) {
      setErrorBanner(data.error || "Failed to resolve dispute");
      return;
    }
    setDisputeModal(null);
    setHumanResolution("");
    fetchAll();
  }

  const stats = useMemo(() => {
    const active = agents.filter((a) => a.status === "active").length;
    const stopped = agents.filter((a) => a.status !== "active").length;
    const completed = tasks.filter((t) => t.status === "completed").length;
    return { active, stopped, completed, clusters: clusters.length, disputes: disputes.length };
  }, [agents, tasks, clusters, disputes]);

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8">
      {/* Header */}
      <header className="mb-6 flex flex-col gap-4 border-b border-slate-800 pb-5 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold tracking-tight text-white">AgentCollab</h1>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                wsConnected
                  ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                  : "border-slate-700 bg-slate-800 text-slate-400"
              }`}
            >
              <span className={`h-2 w-2 rounded-full ${wsConnected ? "bg-emerald-400" : "bg-slate-500"}`} />
              {wsConnected ? "Live WS" : "Polling"}
            </span>
          </div>
          <p className="mt-1 text-sm text-slate-400">
            Zero-trust multi-company agent network · Ed25519 identity · Validated teamwork · Human control
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs text-slate-400">
            Operator Key
            <input
              type="password"
              value={operatorKey}
              onChange={(e) => setOperatorKey(e.target.value)}
              className="w-40 bg-transparent text-slate-200 outline-none"
            />
          </label>
          <button
            onClick={fetchAll}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            Refresh
          </button>
        </div>
      </header>

      {errorBanner && (
        <div className="mb-4 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
          {errorBanner}
        </div>
      )}

      {/* KPI Row */}
      <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-5">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Active Agents</div>
          <div className="mt-1 text-2xl font-semibold text-emerald-300">{stats.active}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Paused / Terminated</div>
          <div className="mt-1 text-2xl font-semibold text-amber-300">{stats.stopped}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Completed Reports</div>
          <div className="mt-1 text-2xl font-semibold text-sky-300">{stats.completed}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Sybil Cluster Flags</div>
          <div className="mt-1 text-2xl font-semibold text-rose-300">{stats.clusters}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Dispute Ledger</div>
          <div className="mt-1 text-2xl font-semibold text-indigo-300">{stats.disputes}</div>
        </div>
      </div>

      {/* Navigation Tabs */}
      <nav className="mb-6 flex flex-wrap gap-2 border-b border-slate-800 pb-3">
        {(
          [
            ["directory", `Agent Directory (${agents.length})`],
            ["tasks", `Live Tasks (${tasks.length})`],
            ["discovery", `Discovery Rankings (${discoveryLogs.length})`],
            ["trust", `Trust & Evidence (${repEvents.length})`],
            ["audit", `Activity Log (${auditLogs.length})`],
            ["disputes", `Dispute Ledger (${disputes.length})`],
          ] as Array<[TabKey, string]>
        ).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`rounded-lg px-3.5 py-2 text-sm font-medium transition ${
              tab === key
                ? "bg-indigo-600 text-white"
                : "bg-slate-900 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* Tab 1: Agent Directory + Token Issuer + Human Control */}
      {tab === "directory" && (
        <div className="space-y-6">
          <form
            onSubmit={handleIssueToken}
            className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4 sm:flex-row sm:items-center"
          >
            <div className="text-sm font-medium text-slate-200">Issue One-Time Registration Token</div>
            <input
              type="text"
              placeholder="Owner company (e.g. AlphaDataCorp)"
              value={tokenOwner}
              onChange={(e) => setTokenOwner(e.target.value)}
              className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
            <button
              type="submit"
              className="rounded-lg bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-500"
            >
              Generate Token
            </button>
            {issuedToken && (
              <code className="rounded border border-emerald-500/30 bg-emerald-950/50 px-2.5 py-1 text-xs text-emerald-300">
                {issuedToken}
              </code>
            )}
          </form>

          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/60">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-3">Agent</th>
                  <th className="px-4 py-3">Owner</th>
                  <th className="px-4 py-3">Capabilities</th>
                  <th className="px-4 py-3">Reputation</th>
                  <th className="px-4 py-3">Load</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3 text-right">Human Control</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {agents.map((ag) => (
                  <tr key={ag.id} className="hover:bg-slate-800/30">
                    <td className="px-4 py-3">
                      <div className="font-medium text-white">{ag.name}</div>
                      <div className="font-mono text-xs text-slate-500">
                        key:{ag.key_id.startsWith("REVOKED") ? "REVOKED" : ag.key_id.slice(0, 12)}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-slate-300">{ag.owner_id}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1.5">
                        {ag.capabilities.map((cap) => (
                          <span
                            key={cap.capability}
                            className={`rounded border px-2 py-0.5 text-xs ${
                              cap.verified
                                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                                : "border-slate-700 bg-slate-800 text-slate-400"
                            }`}
                          >
                            {cap.capability} {cap.verified ? "✓" : "(self)"}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-semibold text-white">{ag.reputation.toFixed(1)}</div>
                      <div className="text-xs text-slate-500">
                        S={ag.s_score} F={ag.f_score}
                        {ag.penalty_points > 0 ? ` -${ag.penalty_points}` : ""}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-slate-300">
                      {ag.active_tasks}/{ag.max_concurrent_tasks}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                          STATUS_BADGE[ag.status] || STATUS_BADGE.pending
                        }`}
                      >
                        {ag.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex gap-2">
                        {ag.status === "active" && (
                          <button
                            onClick={() => setControlModal({ agent: ag, action: "pause" })}
                            className="rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-xs text-amber-300 hover:bg-amber-500/20"
                          >
                            Pause
                          </button>
                        )}
                        {ag.status === "paused" && (
                          <button
                            onClick={() => setControlModal({ agent: ag, action: "resume" })}
                            className="rounded border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1 text-xs text-emerald-300 hover:bg-emerald-500/20"
                          >
                            Resume
                          </button>
                        )}
                        {ag.status !== "terminated" && (
                          <button
                            onClick={() => setControlModal({ agent: ag, action: "terminate" })}
                            className="rounded border border-rose-500/40 bg-rose-500/10 px-2.5 py-1 text-xs text-rose-300 hover:bg-rose-500/20"
                          >
                            Terminate
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
                {agents.length === 0 && (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-slate-500">
                      No agents registered yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab 2: Live 3-Stage Tasks */}
      {tab === "tasks" && (
        <div className="space-y-4">
          {tasks.map((task) => (
            <div key={task.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="font-semibold text-white">{task.title}</h3>
                    <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400">{task.kind}</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-400">
                    Msgs: {task.message_count}/{task.max_messages} · LLM calls: {task.llm_calls_used}/
                    {task.max_llm_calls}
                  </div>
                </div>
                <span
                  className={`rounded-full border px-3 py-0.5 text-xs font-medium ${
                    STATUS_BADGE[task.status] || STATUS_BADGE.pending
                  }`}
                >
                  {task.status}
                </span>
              </div>

              <div className="mt-4 grid gap-3 md:grid-cols-3">
                {task.subtasks.map((sub) => (
                  <div key={sub.id} className="rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold uppercase text-slate-400">
                        Step {sub.step_order} · {sub.capability_required}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[11px] ${
                          STATUS_BADGE[sub.status] || STATUS_BADGE.pending
                        }`}
                      >
                        {sub.status}
                      </span>
                    </div>
                    <div className="mt-1.5 text-xs text-slate-300">
                      Assigned: <span className="font-medium text-white">{sub.assigned_agent_name || "Unassigned"}</span>
                      {sub.retry_count > 0 && <span className="ml-2 text-amber-300">(retried)</span>}
                    </div>
                    {sub.accepted_output && (
                      <pre className="mt-2 max-h-40 overflow-auto rounded bg-slate-900 p-2 text-[11px] text-emerald-200">
                        {typeof sub.accepted_output.report_markdown === "string"
                          ? sub.accepted_output.report_markdown
                          : JSON.stringify(sub.accepted_output, null, 2)}
                      </pre>
                    )}
                    {sub.validation_feedback && sub.status !== "validated" && (
                      <pre className="mt-2 max-h-28 overflow-auto rounded bg-rose-950/40 p-2 text-[11px] text-rose-200">
                        {JSON.stringify(sub.validation_feedback, null, 2)}
                      </pre>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ))}
          {tasks.length === 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-center text-sm text-slate-500">
              No tasks created yet.
            </div>
          )}
        </div>
      )}

      {/* Tab 3: Discovery Logs */}
      {tab === "discovery" && (
        <div className="space-y-4">
          {discoveryLogs.map((dl) => (
            <div key={dl.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-sm font-medium text-white">
                  Requester: <span className="text-indigo-300">{dl.requester_name}</span> → Needs{" "}
                  <code className="rounded bg-slate-800 px-1.5 py-0.5 text-xs">
                    {dl.required_capabilities.join(", ")}
                  </code>
                </div>
                <div className="text-xs text-slate-400">{new Date(dl.created_at).toLocaleString()}</div>
              </div>
              <div className="mt-3 space-y-1.5">
                {dl.candidates.ranked.map((c, idx) => (
                  <div
                    key={c.agent_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs"
                  >
                    <div>
                      <span className="mr-2 font-bold text-indigo-300">#{idx + 1}</span>
                      <span className="font-semibold text-white">{c.name}</span>{" "}
                      <span className="text-slate-400">({c.owner_id})</span>
                    </div>
                    <div className="font-mono text-emerald-300">{c.reason}</div>
                  </div>
                ))}
                {dl.candidates.excluded.length > 0 && (
                  <div className="pt-1 text-xs text-slate-400">
                    Excluded:{" "}
                    {dl.candidates.excluded.map((e) => `${e.name} [${e.reason}]`).join(" · ")}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Tab 4: Trust & Score History */}
      {tab === "trust" && (
        <div className="space-y-4">
          {clusters.length > 0 && (
            <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4">
              <div className="text-sm font-semibold text-rose-200">Flagged Collusion Clusters</div>
              {clusters.map((c) => (
                <div key={c.id} className="mt-1 text-xs text-rose-100">
                  • {c.reason} (owners: {c.owner_ids.join(", ")})
                </div>
              ))}
            </div>
          )}

          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/60">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-3">Agent</th>
                  <th className="px-4 py-3">Requester / Weight</th>
                  <th className="px-4 py-3">Score Change</th>
                  <th className="px-4 py-3">Reason & Evidence</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {repEvents.map((ev) => (
                  <tr key={ev.id}>
                    <td className="px-4 py-3 font-medium text-white">{ev.agent_name}</td>
                    <td className="px-4 py-3 text-xs text-slate-300">
                      {ev.requester_name || ev.requester_owner || "system"} · w={ev.requester_weight} · decay=
                      {ev.pair_decay}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs">
                      <span className="text-slate-400">{ev.score_before.toFixed(1)}</span> →{" "}
                      <span
                        className={
                          ev.score_after > ev.score_before
                            ? "font-semibold text-emerald-300"
                            : ev.score_after < ev.score_before
                              ? "font-semibold text-rose-300"
                              : "text-slate-300"
                        }
                      >
                        {ev.score_after.toFixed(1)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-300">
                      <div>{ev.reason}</div>
                      {Object.keys(ev.evidence || {}).length > 0 && (
                        <details className="mt-1">
                          <summary className="cursor-pointer text-indigo-400">View evidence</summary>
                          <pre className="mt-1 max-h-32 overflow-auto rounded bg-slate-950 p-2 text-[11px] text-slate-300">
                            {JSON.stringify(ev.evidence, null, 2)}
                          </pre>
                        </details>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab 5: Audit Log */}
      {tab === "audit" && (
        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/60">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 uppercase text-slate-400">
              <tr>
                <th className="px-4 py-3">Time</th>
                <th className="px-4 py-3">Actor</th>
                <th className="px-4 py-3">Action</th>
                <th className="px-4 py-3">Target</th>
                <th className="px-4 py-3">Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {auditLogs.map((log) => (
                <tr key={log.id}>
                  <td className="whitespace-nowrap px-4 py-2.5 text-slate-400">
                    {new Date(log.created_at).toLocaleTimeString()}
                  </td>
                  <td className="px-4 py-2.5 text-slate-300">
                    {log.actor_type}:{log.actor_id.slice(0, 14)}
                  </td>
                  <td className="px-4 py-2.5 font-mono font-medium text-indigo-300">{log.action}</td>
                  <td className="px-4 py-2.5 text-slate-400">
                    {log.target_type}:{log.target_id.slice(0, 14)}
                  </td>
                  <td className="px-4 py-2.5 text-slate-200">{log.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Tab 6: Dispute Ledger */}
      {tab === "disputes" && (
        <div className="space-y-4">
          {disputes.map((d) => (
            <div key={d.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-semibold text-white">{d.task_title}</div>
                  <div className="text-xs text-slate-400">
                    Claimant: {d.claimant_name} · Respondent: {d.respondent_name || "Validator"} · Rounds used:{" "}
                    {d.rounds_used}/1
                  </div>
                </div>
                <span className={`rounded-full border px-2.5 py-0.5 text-xs ${STATUS_BADGE[d.status] || ""}`}>
                  {d.status}
                </span>
              </div>
              <div className="mt-3 grid gap-3 md:grid-cols-2">
                <div className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs">
                  <div className="font-semibold text-indigo-300">Claim</div>
                  <p className="mt-1 text-slate-200">{d.claim}</p>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs">
                  <div className="font-semibold text-amber-300">Clarification (Max 1 Round)</div>
                  <p className="mt-1 text-slate-200">{d.clarification || "No clarification submitted yet."}</p>
                </div>
              </div>
              {d.resolution ? (
                <div className="mt-3 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-200">
                  Resolved by <strong>{d.resolved_by}</strong>: {d.resolution}
                </div>
              ) : (
                <div className="mt-3">
                  <button
                    onClick={() => setDisputeModal(d)}
                    className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
                  >
                    Resolve as Human Operator
                  </button>
                </div>
              )}
            </div>
          ))}
          {disputes.length === 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-center text-sm text-slate-500">
              No disputes recorded yet.
            </div>
          )}
        </div>
      )}

      {/* Modal: Human Control Reason */}
      {controlModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <form
            onSubmit={handleControlSubmit}
            className="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-xl"
          >
            <h2 className="text-lg font-semibold capitalize text-white">
              {controlModal.action} {controlModal.agent.name}
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              A logged reason is mandatory. Terminating revokes the key and marks open assignments interrupted.
            </p>
            <textarea
              required
              rows={3}
              placeholder="Enter reason for audit log..."
              value={controlReason}
              onChange={(e) => setControlReason(e.target.value)}
              className="mt-3 w-full rounded-lg border border-slate-700 bg-slate-950 p-2.5 text-sm text-white outline-none focus:border-indigo-500"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setControlModal(null);
                  setControlReason("");
                }}
                className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-rose-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-rose-500"
              >
                Confirm {controlModal.action}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Modal: Human Dispute Resolution */}
      {disputeModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <form
            onSubmit={handleResolveDispute}
            className="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-xl"
          >
            <h2 className="text-lg font-semibold text-white">Resolve Dispute</h2>
            <textarea
              required
              rows={3}
              placeholder="Enter final operator resolution..."
              value={humanResolution}
              onChange={(e) => setHumanResolution(e.target.value)}
              className="mt-3 w-full rounded-lg border border-slate-700 bg-slate-950 p-2.5 text-sm text-white outline-none focus:border-indigo-500"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setDisputeModal(null);
                  setHumanResolution("");
                }}
                className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
              >
                Save Resolution
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
