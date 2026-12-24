// Evidências: escolher a rodada e ver tudo no próprio app (prints com marcações, vídeos, PDF, Word, Excel, logs),
// baixar arquivo a arquivo ou a rodada inteira em .zip com manifesto SHA-256.
import { useState } from "react";
import { fmtDate } from "../api";
import { Card, Chip, Icon, Loading, Page, Status, useApp, useCap } from "../ui";
import { RoundFiles } from "./Run";

export function EvidencePage({ id }: { id?: number }) {
  const { projectId, projects } = useApp();
  const [all, setAll] = useState(false);
  const pid = all ? null : projectId;
  const ex = useCap<any[]>("executions.list", { project_id: pid, limit: 60 }, { deps: [pid], poll: 15000 });
  // sem rodada escolhida, abre a última concluída (a tela não começa vazia)
  const sel = id ?? (ex.data ?? []).find(e => !["queued", "running", "aborted"].includes(e.status))?.id ?? null;
  const cur = (ex.data ?? []).find(e => e.id === sel);
  const proj = projects.find(p => p.id === projectId);
  return <Page kicker="Evidências" title={cur ? `Evidências da execução ${cur.code}` : "Evidências"}
    sub="Prints com as marcações do passo e das quebras de layout, vídeos, traces, logs, relatórios e documentos — visualize aqui ou baixe a rodada inteira."
    actions={<div className="seg" role="group" aria-label="Projeto"><button className={!all ? "on" : ""} aria-pressed={!all} disabled={!projectId} onClick={() => setAll(false)}>{proj?.name ?? "Projeto"}</button>
      <button className={all ? "on" : ""} aria-pressed={all} onClick={() => setAll(true)}>Todos</button></div>}>
    <div className="evgrid">
      <Card title="Rodadas">
        {!ex.data ? <Loading /> : <ol className="steps" aria-label="Execuções">{ex.data.map(e => <li key={e.id}>
          <button className={`${e.status} ${sel === e.id ? "on" : ""}`} onClick={() => { location.hash = `#/evidencias/${e.id}`; }} aria-current={sel === e.id}>
            <span className={`dot ${e.status}`} aria-hidden /><span className="st-t"><b className="mono">{e.code} <Chip kind="nt">{e.project_key}</Chip></b>
              <span className="sub">{e.plan}{String(e.plan ?? "").endsWith(String(e.version)) ? "" : ` ${e.version}`} · {fmtDate(e.queued_at)}</span>
              <span className="sub"><Status s={e.status} label={e.summary?.total ? `${e.summary.passed}/${e.summary.total}` : undefined} /></span></span></button></li>)}
          {!ex.data.length && <li className="empty sm">Nenhuma execução ainda.</li>}</ol>}
      </Card>
      <div style={{ minWidth: 0 }}>
        {sel && cur ? <div className="stack">
          <div className="inline"><a className="btn" href={`#/execucoes/${sel}`}><Icon name="play" />Abrir a execução</a></div>
          <RoundFiles id={sel} code={cur.code} /></div>
          : <div className="card empty"><Icon name="evidence" size={28} /><h2>Escolha uma rodada</h2><p className="sub">As evidências de cada caso e os relatórios da rodada aparecem aqui.</p></div>}
      </div>
    </div>
  </Page>;
}
