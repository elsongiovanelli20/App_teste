-- 1.4.x: motor de agente opcional FreeFall (agente de tela)
ALTER TABLE agent.sessions DROP CONSTRAINT IF EXISTS sessions_engine_check;
ALTER TABLE agent.sessions ADD CONSTRAINT sessions_engine_check CHECK (engine IN ('builtin','picoclaw','freefall'));
