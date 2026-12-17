-- Orqion Provixa · 0009 · endurecimento de segurança (1.2)
--  • MFA: segredo pendente (trocar de aparelho não desliga o MFA atual), anti-replay do código TOTP
--  • sessões: limite de tentativas de MFA por sessão
--  • senhas: data da última troca
--  • webhooks: registro de entregas para não reprocessar a mesma entrega (replay)

ALTER TABLE sec.users
  ADD COLUMN IF NOT EXISTS mfa_pending_enc     bytea,
  ADD COLUMN IF NOT EXISTS mfa_last_step       bigint,
  ADD COLUMN IF NOT EXISTS password_changed_at timestamptz;

ALTER TABLE sec.sessions
  ADD COLUMN IF NOT EXISTS mfa_failures smallint NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS core.webhook_deliveries (
  delivery_id  text PRIMARY KEY,
  project_id   bigint REFERENCES core.projects(id) ON DELETE CASCADE,
  received_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS webhook_deliveries_received ON core.webhook_deliveries USING brin (received_at);

INSERT INTO sec.permissions (code, description) VALUES
  ('sessions.manage', 'Ver e encerrar sessões de outros usuários')
ON CONFLICT (code) DO NOTHING;
INSERT INTO sec.role_permissions (role_id, permission_code) VALUES (1, 'sessions.manage')
ON CONFLICT DO NOTHING;
