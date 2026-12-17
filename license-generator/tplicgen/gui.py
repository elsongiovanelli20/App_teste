"""Interface gráfica do gerador (Tkinter — vem junto com o Python no Windows, sem dependências extras)."""
from __future__ import annotations

import json
import tkinter as tk
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .core import Issuer, write_lic_file
from .format import MODULES


def run(iss: Issuer) -> None:
    root = tk.Tk()
    root.title("Orqion Provixa · Gerador de licenças")
    root.geometry("860x700")
    root.minsize(760, 620)
    style = ttk.Style(root)
    try:
        style.theme_use("vista" if "vista" in style.theme_names() else "clam")
    except tk.TclError:
        pass

    if not iss.has_keys():
        if not messagebox.askyesno("Primeiro uso", "Não há chave de emissor nesta máquina. Criar agora?"):
            root.destroy()
            return
        p1 = simpledialog.askstring("Frase-senha", "Crie a frase-senha da chave do emissor (mín. 10 caracteres):", show="•", parent=root)
        if not p1 or p1 != simpledialog.askstring("Frase-senha", "Repita a frase-senha:", show="•", parent=root):
            messagebox.showerror("Erro", "Frases-senha não conferem")
            root.destroy()
            return
        iss.init_keys(p1)
        messagebox.showinfo("Chaves criadas", f"Faça backup da pasta:\n{iss.home}\n\nSem a chave privada e a frase-senha não é possível emitir licenças.")

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=10, pady=10)

    # ---------- emitir ----------
    f = ttk.Frame(nb, padding=14)
    nb.add(f, text="Emitir licença")
    f.columnconfigure(1, weight=1)
    v_customer, v_fp = tk.StringVar(), tk.StringVar()
    v_mode = tk.StringVar(value="days")
    v_days = tk.StringVar(value="365")
    v_until = tk.StringVar(value=(datetime.now() + timedelta(days=365)).strftime("%d/%m/%Y"))
    v_edition = tk.StringVar(value="Enterprise on-premise")
    limits = {k: tk.StringVar(value=v) for k, v in {"max_users": "25", "max_agents": "5", "max_projects": "20", "max_machines": "10"}.items()}

    r = 0
    for label, var in (("Cliente", v_customer), ("Código da instalação (TPA-… ou *)", v_fp), ("Edição", v_edition)):
        ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=var).grid(row=r, column=1, columnspan=3, sticky="ew", pady=4)
        r += 1
    ttk.Label(f, text="Validade").grid(row=r, column=0, sticky="w", pady=4)
    vf = ttk.Frame(f)
    vf.grid(row=r, column=1, columnspan=3, sticky="w")
    ttk.Radiobutton(vf, text="Dias:", variable=v_mode, value="days").pack(side="left")
    ttk.Entry(vf, textvariable=v_days, width=8).pack(side="left", padx=(4, 16))
    ttk.Radiobutton(vf, text="Até (dd/mm/aaaa):", variable=v_mode, value="until").pack(side="left")
    ttk.Entry(vf, textvariable=v_until, width=12).pack(side="left", padx=4)
    r += 1
    ttk.Label(f, text="Limites").grid(row=r, column=0, sticky="w", pady=4)
    lf = ttk.Frame(f)
    lf.grid(row=r, column=1, columnspan=3, sticky="w")
    for k, lbl in (("max_users", "Usuários"), ("max_agents", "Agentes simultâneos"), ("max_projects", "Projetos"), ("max_machines", "Máquinas")):
        ttk.Label(lf, text=lbl).pack(side="left")
        ttk.Entry(lf, textvariable=limits[k], width=5).pack(side="left", padx=(4, 12))
    r += 1
    ttk.Label(f, text="Módulos liberados").grid(row=r, column=0, sticky="nw", pady=8)
    mf = ttk.Frame(f)
    mf.grid(row=r, column=1, columnspan=3, sticky="w", pady=8)
    mod_vars = {}
    for i, (k, d) in enumerate(MODULES.items()):
        var = tk.BooleanVar(value=True)
        cb = ttk.Checkbutton(mf, text=d, variable=var)
        if k == "core":
            cb.state(["disabled"])
        cb.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 18), pady=1)
        mod_vars[k] = var
    r += 1
    out = tk.Text(f, height=7, wrap="char", font=("Consolas", 9))
    last = {}

    def issue():
        try:
            until = (datetime.now(timezone.utc) + timedelta(days=int(v_days.get()))) if v_mode.get() == "days" else \
                datetime.strptime(v_until.get(), "%d/%m/%Y").replace(tzinfo=timezone.utc)
            until = until.replace(hour=23, minute=59, second=59)
            pw = simpledialog.askstring("Frase-senha", "Frase-senha do emissor:", show="•", parent=root)
            if not pw:
                return
            res = iss.issue(passphrase=pw, customer=v_customer.get(), fingerprint=v_fp.get(), edition=v_edition.get(),
                            modules=[k for k, v in mod_vars.items() if v.get()], valid_until=until,
                            limits={k: int(v.get()) for k, v in limits.items()})
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Não foi possível emitir", str(e))
            return
        last.clear()
        last.update(res)
        out.delete("1.0", "end")
        out.insert("1.0", res["token"])
        refresh_list()
        messagebox.showinfo("Licença emitida", f"Licença #{res['seq']} para {res['customer']} até {until:%d/%m/%Y}.")

    def copy():
        root.clipboard_clear()
        root.clipboard_append(out.get("1.0", "end").strip())

    def save():
        if not last:
            return
        p = filedialog.asksaveasfilename(defaultextension=".lic", initialfile=f"{last['customer'].replace(' ', '_')}.lic",
                                         filetypes=[("Licença Orqion Provixa", "*.lic")])
        if p:
            write_lic_file(Path(p), last)

    bf = ttk.Frame(f)
    bf.grid(row=r, column=0, columnspan=4, sticky="w", pady=(6, 6))
    ttk.Button(bf, text="Gerar chave", command=issue).pack(side="left")
    ttk.Button(bf, text="Copiar", command=copy).pack(side="left", padx=6)
    ttk.Button(bf, text="Salvar arquivo .lic", command=save).pack(side="left")
    r += 1
    out.grid(row=r, column=0, columnspan=4, sticky="nsew")
    f.rowconfigure(r, weight=1)

    # ---------- emitidas ----------
    g = ttk.Frame(nb, padding=10)
    nb.add(g, text="Licenças emitidas")
    cols = ("seq", "customer", "until", "fingerprint", "modules")
    tree = ttk.Treeview(g, columns=cols, show="headings")
    for c, t, w in zip(cols, ("#", "Cliente", "Válida até", "Instalação", "Módulos"), (40, 200, 90, 190, 300)):
        tree.heading(c, text=t)
        tree.column(c, width=w, anchor="w")
    tree.pack(fill="both", expand=True)

    def refresh_list():
        tree.delete(*tree.get_children())
        for lic in iss.list():
            tree.insert("", "end", values=(lic["seq"], lic["customer"],
                                           datetime.fromtimestamp(lic["valid_until"], timezone.utc).strftime("%d/%m/%Y"),
                                           lic["fingerprint"], ", ".join(json.loads(lic["modules"]))))
    refresh_list()

    # ---------- chave pública ----------
    h = ttk.Frame(nb, padding=14)
    nb.add(h, text="Chave pública")
    ttk.Label(h, text="Configure no servidor Orqion Provixa (instalador ou TP_LICENSE_PUBLIC_KEY):").pack(anchor="w")
    t = tk.Text(h, height=4, font=("Consolas", 10))
    t.insert("1.0", iss.public_key_b64())
    t.pack(fill="x", pady=8)
    ttk.Label(h, text=f"Pasta do emissor (faça backup): {iss.home}").pack(anchor="w")
    root.mainloop()
