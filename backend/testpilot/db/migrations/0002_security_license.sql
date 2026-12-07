-- TestPilot AI · 0002 · segurança (usuários, perfis, sessões, tokens de API, cofre) e licença

CREATE TABLE sec.users (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  public_id       uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
  email           citext NOT NULL UNIQUE,
  display_name    text NOT NULL,
  department      text,
  auth_provider   text NOT NULL DEFAULT 'local' CHECK (auth_provider IN ('local','ldap','saml')),
  password_hash   text,                                -- argon2id (só para 'local')
  mfa_secret_enc  bytea,                               -- segredo TOTP cifrado pelo cofre
  mfa_enabled     boolean NOT NULL DEFAULT false,
  status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled','invited')),
  failed_attempts smallint NOT NULL DEFAULT 0,
  locked_until    timestamptz,
  last_login_at   timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER users_touch BEFORE UPDATE ON sec.users FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();

CREATE TABLE sec.roles (
  id    smallint PRIMARY KEY,
  code  text NOT NULL UNIQUE,
  name  text NOT NULL
);

CREATE TABLE sec.permissions (
  code        text PRIMARY KEY,
  description text NOT NULL
);

CREATE TABLE sec.role_permissions (
  role_id         smallint NOT NULL REFERENCES sec.roles(id) ON DELETE CASCADE,
  permission_code text NOT NULL REFERENCES sec.permissions(code) ON DELETE CASCADE,
  PRIMARY KEY (role_id, permission_code)
);

-- Perfil global (project_id NULL) ou por projeto
CREATE TABLE sec.user_roles (
  user_id    bigint NOT NULL REFERENCES sec.users(id) ON DELETE CASCADE,
  role_id    smallint NOT NULL REFERENCES sec.roles(id),
  project_id bigint REFERENCES core.projects(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX user_roles_uq ON sec.user_roles (user_id, role_id, COALESCE(project_id, 0));

-- Sessões (refresh token guardado só como hash)
CREATE TABLE sec.sessions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       bigint NOT NULL REFERENCES sec.users(id) ON DELETE CASCADE,
  refresh_hash  bytea NOT NULL UNIQUE,
  mfa_passed    boolean NOT NULL DEFAULT false,
  ip            inet,
  user_agent    text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at  timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL,
  revoked_at    timestamptz
);
CREATE INDEX sessions_user_active ON sec.sessions (user_id) WHERE revoked_at IS NULL;

-- Tokens de API: clientes MCP, CI/CD, webhooks. Guardamos só o SHA-256.
CREATE TABLE sec.api_tokens (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id      bigint NOT NULL REFERENCES sec.users(id) ON DELETE CASCADE,
  name         text NOT NULL,
  prefix       text NOT NULL,                  -- primeiros caracteres, para exibir
  token_hash   bytea NOT NULL UNIQUE,
  scopes       text[] NOT NULL DEFAULT '{}',   -- vazio = permissões do usuário
  last_used_at timestamptz,
  expires_at   timestamptz,
  revoked_at   timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now()
);

-- Cofre de segredos (senhas de teste, chaves de IA, tokens Git). AES-256-GCM.
CREATE TABLE sec.secrets (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ref         text NOT NULL UNIQUE CHECK (ref ~ '^cofre://'),   -- ex.: cofre://ia/openai
  kind        text NOT NULL DEFAULT 'generic',
  nonce       bytea NOT NULL,
  ciphertext  bytea NOT NULL,
  key_version smallint NOT NULL DEFAULT 1,
  created_by  bigint REFERENCES sec.users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  rotated_at  timestamptz
);

ALTER TABLE core.environments
  ADD CONSTRAINT environments_secret_fk FOREIGN KEY (credential_secret_id) REFERENCES sec.secrets(id);

-- Licenças instaladas (histórico). A ativa é a de lic.state.active_license_id.
CREATE TABLE lic.licenses (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  license_id    uuid NOT NULL UNIQUE,
  seq           int NOT NULL,                  -- número sequencial do emissor (impede voltar para chave antiga)
  customer      text NOT NULL,
  edition       text NOT NULL,
  modules       text[] NOT NULL,
  limits        jsonb NOT NULL,
  fingerprint   text NOT NULL,
  valid_from    timestamptz NOT NULL,
  valid_until   timestamptz NOT NULL,
  token         text NOT NULL,
  installed_by  bigint REFERENCES sec.users(id),
  installed_at  timestamptz NOT NULL DEFAULT now()
);

-- Estado único (linha id=1). last_seen_at protege contra voltar o relógio do servidor.
-- mac = HMAC do conteúdo com a chave da instalação: edição direta no banco invalida o estado.
CREATE TABLE lic.state (
  id                smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  active_license_id bigint REFERENCES lic.licenses(id),
  last_seen_at      timestamptz NOT NULL DEFAULT now(),
  tamper_detected   boolean NOT NULL DEFAULT false,
  mac               bytea
);
INSERT INTO lic.state (id) VALUES (1);

CREATE TABLE lic.events (
  id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ts      timestamptz NOT NULL DEFAULT now(),
  kind    text NOT NULL,         -- installed, rejected, expired, clock_rollback, check_ok, warning_60/30/7
  details jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX lic_events_ts ON lic.events USING brin (ts);
