-- 1.4 · SSO (OpenID Connect: Keycloak, Entra ID, Okta, Google...), convites e senha temporária.
ALTER TABLE sec.users DROP CONSTRAINT IF EXISTS users_auth_provider_check;
ALTER TABLE sec.users ADD CONSTRAINT users_auth_provider_check CHECK (auth_provider IN ('local','ldap','saml','oidc'));
ALTER TABLE sec.users ADD COLUMN IF NOT EXISTS external_id text;          -- "sub" do provedor de identidade
ALTER TABLE sec.users ADD COLUMN IF NOT EXISTS must_change_password boolean NOT NULL DEFAULT false;
ALTER TABLE sec.users ADD COLUMN IF NOT EXISTS invited_by bigint REFERENCES sec.users(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX IF NOT EXISTS users_external_id ON sec.users (auth_provider, external_id) WHERE external_id IS NOT NULL;

-- Convite: link de uso único (só o hash do token fica no banco), com perfis e projetos já definidos.
CREATE TABLE IF NOT EXISTS sec.invites (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  token_hash   bytea NOT NULL UNIQUE,
  email        citext NOT NULL,
  display_name text,
  roles        text[] NOT NULL DEFAULT '{}',
  project_ids  bigint[] NOT NULL DEFAULT '{}',
  method       text NOT NULL DEFAULT 'password' CHECK (method IN ('password','sso','any')),
  message      text,
  invited_by   bigint REFERENCES sec.users(id) ON DELETE SET NULL,
  expires_at   timestamptz NOT NULL,
  accepted_at  timestamptz,
  revoked_at   timestamptz,
  user_id      bigint REFERENCES sec.users(id) ON DELETE SET NULL,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS invites_email ON sec.invites (email);

-- Estado do login SSO (state/nonce/PKCE) e o código de uso único que entrega a sessão à interface.
CREATE TABLE IF NOT EXISTS sec.sso_flows (
  state        text PRIMARY KEY,
  nonce        text NOT NULL,
  verifier     text NOT NULL,
  invite_hash  bytea,
  handoff_hash bytea UNIQUE,
  user_id      bigint REFERENCES sec.users(id) ON DELETE CASCADE,
  session      jsonb,
  created_at   timestamptz NOT NULL DEFAULT now(),
  used_at      timestamptz
);

INSERT INTO core.settings (key, value) VALUES ('sso', '{"enabled": false, "provider": "keycloak", "scopes": "openid profile email",
  "auto_provision": false, "default_roles": ["viewer"], "role_map": {}, "allowed_domains": [], "button_label": "Entrar com SSO",
  "local_login": "all"}') ON CONFLICT (key) DO NOTHING;

-- ===== IA: tarefas novas (documentação PDD/SDD, revisão de código, assistente de análise, relatório) =====
ALTER TABLE ai.task_routes DROP CONSTRAINT IF EXISTS task_routes_task_check;
ALTER TABLE ai.task_routes ADD CONSTRAINT task_routes_task_check CHECK (task IN
  ('ingest','mapping_vision','code_analysis','plan','codegen','agent','diagnosis','verdict','docs','review','assistant','report'));
INSERT INTO ai.task_routes (task, provider_id, model, fallback_provider, fallback_model)
SELECT t, r.provider_id, r.model, r.fallback_provider, r.fallback_model
FROM unnest(ARRAY['docs','review','assistant','report']) t CROSS JOIN ai.task_routes r WHERE r.task = 'diagnosis'
ON CONFLICT (task) DO NOTHING;

-- ===== Guardrails de IA =====
-- bloqueios (limite, loop, disjuntor) e verificação de fundamentação de cada resposta
ALTER TABLE ai.calls ADD COLUMN IF NOT EXISTS blocked text;               -- motivo quando o guardrail impediu a chamada
ALTER TABLE ai.calls ADD COLUMN IF NOT EXISTS grounding jsonb;            -- {"checked": n, "unknown": [...]} quando verificado
ALTER TABLE ai.calls ADD COLUMN IF NOT EXISTS prompt_hash text;
INSERT INTO core.settings (key, value) VALUES ('ai_guard', '{"max_calls_per_minute": 40, "max_tokens_per_day": 3000000,
  "max_same_prompt": 3, "same_prompt_window_min": 10, "breaker_failures": 5, "breaker_pause_min": 5,
  "prices_per_mtok_usd": {"gpt-4o-mini": [0.15, 0.6], "gpt-4o": [2.5, 10], "gpt-4.1-mini": [0.4, 1.6], "gpt-5-mini": [0.25, 2],
                          "claude-haiku": [1, 5], "claude-sonnet": [3, 15]}}') ON CONFLICT (key) DO NOTHING;

-- ===== Massa para validação humana (UAT) =====
ALTER TABLE run.jobs DROP CONSTRAINT IF EXISTS jobs_kind_check;
ALTER TABLE run.jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('case_run','agent_session','ingest_source','map_app','analyze_repo',
  'generate_plan','generate_code','verdict','report','bpm_sync','maintenance','notify','generate_docs','code_review','uat_seed'));

-- ===== Economia de tokens sem perda =====
-- cache exato: mesma tarefa + instrução + fatos + modelo → mesma resposta (não há cache "semântico": pergunta parecida não é igual)
CREATE TABLE IF NOT EXISTS ai.cache (
  key         text PRIMARY KEY,
  task        text NOT NULL,
  provider    text NOT NULL,
  model       text,
  text        text NOT NULL,
  tokens      int NOT NULL DEFAULT 0,
  hits        int NOT NULL DEFAULT 0,
  created_at  timestamptz NOT NULL DEFAULT now(),
  last_hit_at timestamptz
);
CREATE INDEX IF NOT EXISTS ai_cache_created ON ai.cache (created_at);
ALTER TABLE ai.calls ADD COLUMN IF NOT EXISTS saved_tokens int NOT NULL DEFAULT 0;   -- economizado (cache, compactação)
