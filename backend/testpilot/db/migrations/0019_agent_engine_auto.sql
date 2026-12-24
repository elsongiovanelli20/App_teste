-- 1.4.x: o app decide o motor caso a caso (script → agente embutido → FreeFall), com o motivo registrado no caso.
-- Instalações que estavam no padrão "builtin" passam a "auto"; quem escolheu outro motor de propósito mantém a escolha.
UPDATE core.settings SET value = jsonb_set(value, '{engine}', '"auto"')
 WHERE key = 'agents' AND coalesce(value->>'engine', 'builtin') = 'builtin';
