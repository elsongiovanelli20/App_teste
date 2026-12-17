-- 1.2.1 · Configuração dos agentes de execução (motor, limites e palavras que exigem aprovação humana).
-- O motor "picoclaw" é opcional: exige o executável picoclaw instalado na máquina de execução.
INSERT INTO core.settings (key, value) VALUES
 ('agents', '{"engine":"builtin","max_minutes":45,"max_actions_per_step":25,"max_actions_total":200,"approval_for":[]}')
ON CONFLICT (key) DO NOTHING;
