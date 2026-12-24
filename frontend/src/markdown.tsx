// Markdown → React (sem HTML cru): títulos, parágrafos, listas, tabelas, código, citações, negrito/itálico/código/links.
// Blocos ```mermaid viram diagramas (Mermaid carregado sob demanda, modo "strict": sem scripts nem HTML do documento).
import { Fragment, ReactNode, useEffect, useRef, useState } from "react";

let mermaidP: Promise<any> | null = null;
let seq = 0;
function loadMermaid() {
  if (!mermaidP) mermaidP = import("mermaid").then(m => {
    const dark = document.documentElement.dataset.theme === "dark";
    m.default.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default", fontFamily: "inherit" });
    return m.default;
  });
  return mermaidP;
}

export function Mermaid({ code }: { code: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    loadMermaid().then(async m => {
      try {
        const { svg } = await m.render(`mmd-${++seq}`, code);
        if (alive && ref.current) ref.current.innerHTML = svg;   // SVG sanitizado pelo Mermaid (securityLevel strict)
      } catch (e: any) { if (alive) setErr(String(e?.message ?? e).slice(0, 300)); }
    });
    return () => { alive = false; };
  }, [code]);
  return err ? <div><div className="msg warn">Diagrama não pôde ser desenhado: {err}</div><pre className="mono md-code">{code}</pre></div>
    : <div className="md-mermaid" ref={ref} role="img" aria-label="Diagrama" />;
}

function inline(t: string, key = 0): ReactNode[] {
  const out: ReactNode[] = [];
  const rx = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*\s][^*]*\*|_[^_\s][^_]*_|\[[^\]]+\]\([^)\s]+\))/g;
  let last = 0, m: RegExpExecArray | null, k = key;
  while ((m = rx.exec(t))) {
    if (m.index > last) out.push(t.slice(last, m.index));
    const s = m[0];
    if (s.startsWith("**") || s.startsWith("__")) out.push(<b key={k++}>{inline(s.slice(2, -2), k * 10)}</b>);
    else if (s.startsWith("`")) out.push(<code key={k++} className="mono">{s.slice(1, -1)}</code>);
    else if (s.startsWith("[")) {
      const mm = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(s)!;
      const href = /^(https?:|#|mailto:)/i.test(mm[2]) ? mm[2] : undefined;   // nada de javascript:
      out.push(href ? <a key={k++} href={href} target={href.startsWith("#") ? undefined : "_blank"} rel="noreferrer noopener">{mm[1]}</a> : mm[1]);
    } else out.push(<i key={k++}>{inline(s.slice(1, -1), k * 10)}</i>);
    last = m.index + s.length;
  }
  if (last < t.length) out.push(t.slice(last));
  return out;
}

export function Markdown({ text }: { text: string }) {
  const lines = (text ?? "").replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0, k = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^```/.test(l)) {
      const lang = l.slice(3).trim().toLowerCase(); const buf: string[] = []; i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      blocks.push(lang === "mermaid" ? <Mermaid key={k++} code={buf.join("\n")} /> : <pre key={k++} className="mono md-code">{buf.join("\n")}</pre>);
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(l);
    if (h) { const T = `h${Math.min(6, h[1].length + 1)}` as any; blocks.push(<T key={k++}>{inline(h[2])}</T>); i++; continue; }
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(l)) { blocks.push(<hr key={k++} />); i++; continue; }
    if (/^\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const cells = (s: string) => s.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, "|"));
      const head = cells(l); i += 2; const body: string[][] = [];
      while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) body.push(cells(lines[i++]));
      blocks.push(<div key={k++} className="scroll"><table><thead><tr>{head.map((c, n) => <th key={n}>{inline(c)}</th>)}</tr></thead>
        <tbody>{body.map((r, n) => <tr key={n}>{r.map((c, m) => <td key={m}>{inline(c)}</td>)}</tr>)}</tbody></table></div>);
      continue;
    }
    if (/^\s*([-*+]|\d+[.)])\s+/.test(l)) {
      const ordered = /^\s*\d+[.)]/.test(l); const items: string[] = [];
      while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*+]|\d+[.)])\s+/, ""));
      const L = ordered ? "ol" : "ul";
      blocks.push(<L key={k++}>{items.map((t, n) => <li key={n}>{inline(t)}</li>)}</L>);
      continue;
    }
    if (/^>\s?/.test(l)) {
      const buf: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      blocks.push(<blockquote key={k++}>{inline(buf.join(" "))}</blockquote>); continue;
    }
    if (!l.trim()) { i++; continue; }
    const buf: string[] = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|```|\||\s*([-*+]|\d+[.)])\s+|>)/.test(lines[i])) buf.push(lines[i++]);
    if (!buf.length) { buf.push(l); i++; }
    blocks.push(<p key={k++}>{buf.map((b, n) => <Fragment key={n}>{n > 0 && " "}{inline(b)}</Fragment>)}</p>);
  }
  return <div className="md">{blocks}</div>;
}
