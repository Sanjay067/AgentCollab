CREATE TABLE IF NOT EXISTS schema_migrations (
  version TEXT PRIMARY KEY,
  applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS registration_tokens (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash TEXT NOT NULL UNIQUE,
  owner_id TEXT NOT NULL,
  allowed_capabilities TEXT[] NOT NULL DEFAULT '{}',
  permissions JSONB NOT NULL DEFAULT '{"can_request_tasks":true,"can_accept_tasks":true}'::jsonb,
  created_by TEXT NOT NULL DEFAULT 'operator',
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agents (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL UNIQUE,
  canonical_name TEXT NOT NULL,
  owner_id TEXT NOT NULL,
  public_key_pem TEXT NOT NULL,
  key_id TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'terminated')),
  permissions JSONB NOT NULL DEFAULT '{"can_request_tasks":true,"can_accept_tasks":true}'::jsonb,
  max_concurrent_tasks INTEGER NOT NULL DEFAULT 2,
  active_tasks INTEGER NOT NULL DEFAULT 0,
  last_heartbeat_at TIMESTAMPTZ,
  reputation NUMERIC(6,2) NOT NULL DEFAULT 50.00,
  s_score NUMERIC(10,4) NOT NULL DEFAULT 0,
  f_score NUMERIC(10,4) NOT NULL DEFAULT 0,
  penalty_points NUMERIC(6,2) NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agent_capabilities (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  capability TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  verified BOOLEAN NOT NULL DEFAULT FALSE,
  verified_at TIMESTAMPTZ,
  UNIQUE (agent_id, capability)
);

CREATE TABLE IF NOT EXISTS used_nonces (
  key_id TEXT NOT NULL,
  nonce TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (key_id, nonce)
);

CREATE INDEX IF NOT EXISTS idx_used_nonces_expires ON used_nonces(expires_at);

CREATE TABLE IF NOT EXISTS tasks (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  kind TEXT NOT NULL CHECK (kind IN ('platform_test', 'financial_risk_report')),
  requester_id UUID REFERENCES agents(id),
  title TEXT NOT NULL,
  input_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  answer_key JSONB NOT NULL DEFAULT '{}'::jsonb,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (
    status IN ('pending', 'in_progress', 'completed', 'failed', 'interrupted', 'expired')
  ),
  max_messages INTEGER NOT NULL DEFAULT 24,
  max_llm_calls INTEGER NOT NULL DEFAULT 12,
  max_duration_sec INTEGER NOT NULL DEFAULT 180,
  message_count INTEGER NOT NULL DEFAULT 0,
  llm_calls_used INTEGER NOT NULL DEFAULT 0,
  deadline_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS subtasks (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  step_order INTEGER NOT NULL,
  capability_required TEXT NOT NULL,
  assigned_agent_id UUID REFERENCES agents(id),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (
    status IN (
      'pending',
      'proposed',
      'accepted',
      'submitted',
      'retry_requested',
      'validated',
      'failed',
      'interrupted'
    )
  ),
  retry_count INTEGER NOT NULL DEFAULT 0,
  submitted_output JSONB,
  validation_feedback JSONB,
  accepted_output JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (task_id, step_order)
);

CREATE TABLE IF NOT EXISTS discovery_logs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID REFERENCES tasks(id) ON DELETE CASCADE,
  subtask_id UUID REFERENCES subtasks(id) ON DELETE CASCADE,
  requester_id UUID NOT NULL REFERENCES agents(id),
  required_capabilities TEXT[] NOT NULL,
  candidates JSONB NOT NULL,
  selected_agent_id UUID REFERENCES agents(id),
  outcome TEXT NOT NULL DEFAULT 'ranked',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reputation_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  task_id UUID REFERENCES tasks(id) ON DELETE SET NULL,
  subtask_id UUID REFERENCES subtasks(id) ON DELETE SET NULL,
  requester_id UUID REFERENCES agents(id) ON DELETE SET NULL,
  requester_owner TEXT,
  requester_weight NUMERIC(10,4) NOT NULL DEFAULT 0,
  pair_decay NUMERIC(10,4) NOT NULL DEFAULT 1,
  delta_s NUMERIC(10,4) NOT NULL DEFAULT 0,
  delta_f NUMERIC(10,4) NOT NULL DEFAULT 0,
  penalty_delta NUMERIC(6,2) NOT NULL DEFAULT 0,
  score_before NUMERIC(6,2) NOT NULL,
  score_after NUMERIC(6,2) NOT NULL,
  reason TEXT NOT NULL,
  evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS flagged_clusters (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_ids TEXT[] NOT NULL,
  agent_ids UUID[] NOT NULL,
  reason TEXT NOT NULL,
  evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS disputes (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  subtask_id UUID REFERENCES subtasks(id) ON DELETE CASCADE,
  claimant_id UUID NOT NULL REFERENCES agents(id),
  respondent_id UUID REFERENCES agents(id),
  claim TEXT NOT NULL,
  claim_evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
  clarification TEXT,
  clarification_evidence JSONB,
  rounds_used INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'clarified', 'resolved')),
  resolution TEXT,
  resolved_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  resolved_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  actor_type TEXT NOT NULL CHECK (actor_type IN ('agent', 'human', 'system')),
  actor_id TEXT NOT NULL,
  action TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reputation_events_agent ON reputation_events(agent_id, created_at DESC);
