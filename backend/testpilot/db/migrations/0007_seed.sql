-- TestPilot AI · 0007 · dados iniciais (perfis, permissões, IA, alertas, configurações)

INSERT INTO sec.roles (id, code, name) VALUES
 (1,'admin','Administrador'), (2,'qa_lead','Líder de QA'), (3,'analyst','Analista de testes'),
 (4,'developer','Desenvolvedor'), (5,'viewer','Visualizador'), (6,'service','Serviço (CI/MCP)');

INSERT INTO sec.permissions (code, description) VALUES
 ('license.manage','Inserir e renovar chave de licença'),
 ('settings.manage','Alterar diretório raiz, IA e parâmetros'),
 ('users.manage','Gerenciar usuários e perfis'),
 ('audit.read','Ler trilha de auditoria'),
 ('projects.read','Ver projetos'),
 ('projects.write','Criar e editar projetos'),
 ('sources.write','Enviar fontes e conectar Git/BPM'),
 ('mapping.run','Executar mapeamento do app'),
 ('plans.read','Ver planos'),
 ('plans.write','Criar e editar planos'),
 ('plans.approve','Aprovar planos'),
 ('code.generate','Gerar código de execução'),
 ('executions.read','Ver execuções e relatórios'),
 ('executions.run','Executar testes'),
 ('agents.run','Executar agentes de IA'),
 ('agents.approve','Aprovar ações de agentes'),
 ('verdicts.write','Contestar e registrar pareceres'),
 ('gates.override','Aprovar entrega com ressalva'),
 ('schedules.read','Ver agendamentos'),
 ('schedules.write','Criar e alterar agendamentos'),
 ('machines.manage','Cadastrar máquinas de execução'),
 ('observability.read','Ver observabilidade');

-- admin: tudo
INSERT INTO sec.role_permissions SELECT 1, code FROM sec.permissions;
-- líder de QA: tudo menos licença, configurações, usuários e máquinas
INSERT INTO sec.role_permissions SELECT 2, code FROM sec.permissions
 WHERE code NOT IN ('license.manage','settings.manage','users.manage','machines.manage');
-- analista
INSERT INTO sec.role_permissions SELECT 3, code FROM sec.permissions
 WHERE code IN ('projects.read','projects.write','sources.write','mapping.run','plans.read','plans.write',
                'code.generate','executions.read','executions.run','agents.run','agents.approve',
                'verdicts.write','schedules.read','schedules.write','observability.read');
-- desenvolvedor
INSERT INTO sec.role_permissions SELECT 4, code FROM sec.permissions
 WHERE code IN ('projects.read','plans.read','executions.read','executions.run','agents.run',
                'verdicts.write','schedules.read','observability.read');
-- visualizador
INSERT INTO sec.role_permissions SELECT 5, code FROM sec.permissions
 WHERE code IN ('projects.read','plans.read','executions.read','schedules.read','observability.read');
-- serviço (CI/MCP): o token de API restringe ainda mais por escopo
INSERT INTO sec.role_permissions SELECT 6, code FROM sec.permissions
 WHERE code IN ('projects.read','plans.read','executions.read','executions.run','schedules.read','observability.read');

-- Provedores de IA. "heuristico" funciona offline e sem custo (regras determinísticas) — garante que o app
-- funcione mesmo sem nenhum modelo configurado. Os demais começam desligados até receberem endpoint/chave.
INSERT INTO ai.providers (code, vendor, display, base_url, models, is_cloud, enabled) VALUES
 ('heuristico','heuristic','Heurístico local (sem LLM)', NULL, '{regras-v1}', false, true),
 ('local','openai_compatible','Modelo local (Ollama, vLLM, LM Studio)','http://127.0.0.1:11434/v1','{}', false, false),
 ('anthropic','anthropic','Anthropic · Claude','https://api.anthropic.com','{}', true, false),
 ('openai','openai_compatible','OpenAI · GPT','https://api.openai.com/v1','{}', true, false),
 ('gemini','gemini','Google · Gemini','https://generativelanguage.googleapis.com','{}', true, false),
 ('azure_openai','azure_openai','Azure OpenAI', NULL, '{}', true, false);

INSERT INTO ai.task_routes (task, provider_id)
SELECT t, (SELECT id FROM ai.providers WHERE code = 'heuristico')
FROM unnest(ARRAY['ingest','mapping_vision','code_analysis','plan','codegen','agent','diagnosis','verdict']) t;

INSERT INTO obs.alert_rules (code, description, severity, config) VALUES
 ('success_rate_low','Taxa de sucesso abaixo da meta','warning','{"target":0.95,"window_hours":24}'),
 ('ai_latency_high','Latência alta em provedor de IA','warning','{"p95_ms":8000}'),
 ('machine_overload','Máquina com CPU acima do limite','warning','{"cpu":85,"minutes":5}'),
 ('machine_offline','Máquina sem heartbeat','serious','{"seconds":60}'),
 ('disk_low','Pouco espaço no diretório raiz','serious','{"free_gb":20}'),
 ('license_expiring','Licença perto do vencimento','warning','{"days":[60,30,7,1]}'),
 ('ai_budget','Gasto mensal de IA perto do limite','warning','{"ratio":0.8}');

INSERT INTO core.settings (key, value) VALUES
 ('paths', '{"root":"C:\\TestPilot","execution_dir_pattern":"{data}_{execucao}"}'),
 ('evidence', '{"screenshot_every_step":true,"video":true,"visual_diff":true,"mask_sensitive":true,"retention_days":90}'),
 ('execution', '{"parallel":4,"step_timeout_s":30,"retries":2}'),
 ('security', '{"mfa_required":true,"session_idle_minutes":30,"lockout_attempts":5,"lockout_minutes":15,"allowed_cidrs":[],"password_min_length":12}'),
 ('ai_policy', '{"allow_cloud":false,"mask_pii":true,"confidential_local_only":true,"monthly_budget_cents":300000,"log_calls":true}'),
 ('queue_priority', '["release","pull_request","push","deploy_bpm","schedule","manual"]');
