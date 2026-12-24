-- 1.4.x: modo de entrada "os" — mouse e teclado reais do Windows (SendInput), para apps em que o Playwright não serve
ALTER TABLE run.executions DROP CONSTRAINT IF EXISTS executions_input_mode_check;
ALTER TABLE run.executions ADD CONSTRAINT executions_input_mode_check CHECK (input_mode IN ('fast','human','os'));
