#!/usr/bin/env python3
"""FindAll - instant file and folder search for Linux (like "Everything" on Windows).

Type to search. Double-click or Enter opens a result. Right-click for more.
The first run scans your home folder (a few seconds), then it is remembered.
"""
import os, queue, sqlite3, subprocess, threading, time, tkinter as tk
from tkinter import ttk, font as tkfont

HOME = os.path.expanduser("~")
DB = os.path.join(os.path.expanduser("~/.cache"), "findall.sqlite")
SKIP = {".git", "node_modules", "__pycache__", ".cache", ".local/share/Trash", ".npm", ".cargo", ".rustup"}
TYPES = {
    "All": None,
    "Folders": "dir",
    "Documents": {".pdf", ".doc", ".docx", ".odt", ".txt", ".md", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"},
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "Music": {".mp3", ".flac", ".wav", ".ogg", ".m4a"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".c", ".cpp", ".rs", ".go", ".sh"},
}

MB = 1024 * 1024
SIZES = {"Any size": None, "Tiny (< 100 KB)": (0, 100 * 1024), "Small (< 1 MB)": (0, MB),
         "Medium (1 - 100 MB)": (MB, 100 * MB), "Large (> 100 MB)": (100 * MB, None), "Huge (> 1 GB)": (1024 * MB, None)}
DAY = 86400
DATES = {"Any date": None, "Today": 1, "Last 7 days": 7, "Last 30 days": 30, "Last year": 365}

def scan(roots, progress):
    rows = []
    for root in roots:
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if x not in SKIP]
            for name in dirs:
                p = os.path.join(d, name)
                rows.append((name, p, 1, 0, 0))
            for name in files:
                p = os.path.join(d, name)
                try:
                    st = os.lstat(p)
                    rows.append((name, p, 0, st.st_size, int(st.st_mtime)))
                except OSError:
                    pass
            progress(len(rows))
    return rows

def save(rows):
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    con = sqlite3.connect(DB)
    con.execute("DROP TABLE IF EXISTS f")
    con.execute("CREATE TABLE f(name TEXT, path TEXT, isdir INT, size INT, mtime INT)")
    con.executemany("INSERT INTO f VALUES(?,?,?,?,?)", rows)
    con.commit(); con.close()

def load():
    if not os.path.exists(DB):
        return []
    con = sqlite3.connect(DB)
    try:
        return con.execute("SELECT name,path,isdir,size,mtime FROM f").fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()

def human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024: return f"{n:.0f} {u}"
        n /= 1024
    return f"{n:.1f} TB"

class Flow(ttk.Frame):
    """A row of widgets that wraps onto more lines when the window is too narrow or the zoom is large."""
    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self.items = []
        self.bind("<Configure>", lambda e: self.layout(e.width))

    def add(self, w, padx=(0, 8), grow=False):
        self.items.append((w, padx, grow)); return w

    def layout(self, width=None):
        width = width or self.winfo_width()
        x = row = 0; line = []
        for w, padx, grow in self.items:
            w.grid_forget()
        lines = [[]]
        for it in self.items:
            need = it[0].winfo_reqwidth() + sum(it[1]) + 4
            if x + need > width and lines[-1]:
                lines.append([]); x = 0
            lines[-1].append(it); x += need
        for r, ln in enumerate(lines):
            for c, (w, padx, grow) in enumerate(ln):
                w.grid(row=r, column=c, padx=padx, pady=2, sticky="ew" if grow else "w")
                self.columnconfigure(c, weight=1 if grow else 0)
        self.configure(height=1)

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("FindAll")
        self.geometry("1000x620")
        self.zoom = 10
        self.jobs = queue.Queue()
        self.style = ttk.Style()
        self.rows = load()
        self.lower = [r[0].lower() for r in self.rows]
        top = Flow(self, padding=(8, 8, 8, 0)); top.pack(fill="x")
        self.q = tk.StringVar()
        self.search_font = tkfont.Font(family=tkfont.nametofont("TkDefaultFont").actual("family"), size=14)
        # Zoom buttons come first so they are always visible, whatever the size.
        zb = ttk.Frame(top)
        ttk.Button(zb, text="\u2212", width=3, command=lambda: self.set_zoom(-1)).pack(side="left")
        self.zoom_btn = ttk.Button(zb, text="100%", width=5, command=lambda: self.set_zoom(0)); self.zoom_btn.pack(side="left", padx=2)
        ttk.Button(zb, text="+", width=3, command=lambda: self.set_zoom(1)).pack(side="left")
        top.add(zb, (0, 10))
        e = top.add(ttk.Entry(top, textvariable=self.q, font=self.search_font, width=24), (0, 8), grow=True)
        e.focus_set()
        self.kind = tk.StringVar(value="All")
        top.add(ttk.Combobox(top, textvariable=self.kind, values=list(TYPES), state="readonly", width=11))
        self.content = tk.BooleanVar(value=False)
        top.add(ttk.Checkbutton(top, text="Search inside files", variable=self.content, command=self.mode_changed))
        top.add(ttk.Button(top, text="Rescan", command=self.rescan))
        f2 = Flow(self, padding=(8, 0, 8, 6)); f2.pack(fill="x")
        self.hdr = (top, f2)
        self.ext = tk.StringVar(); self.where = tk.StringVar(); self.exact = tk.BooleanVar()
        self.size = tk.StringVar(value="Any size"); self.when = tk.StringVar(value="Any date")
        f2.add(ttk.Label(f2, text="Extension:"), (0, 2))
        f2.add(ttk.Entry(f2, textvariable=self.ext, width=12))
        f2.add(ttk.Label(f2, text="Folder contains:"), (0, 2))
        f2.add(ttk.Entry(f2, textvariable=self.where, width=16))
        f2.add(ttk.Combobox(f2, textvariable=self.size, values=list(SIZES), state="readonly", width=18), (0, 4))
        f2.add(ttk.Combobox(f2, textvariable=self.when, values=list(DATES), state="readonly", width=12), (0, 4))
        f2.add(ttk.Checkbutton(f2, text="Exact name", variable=self.exact))
        f2.add(ttk.Button(f2, text="Clear filters", command=self.clear_filters))
        for v in (self.ext, self.where, self.size, self.when, self.exact):
            v.trace_add("write", lambda *_: self.after(80, self.filter_changed))
        cols = ("name", "path", "size", "date", "match")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", selectmode="browse")
        for c, w in zip(cols, (240, 380, 80, 130, 400)):
            self.tree.heading(c, text=c.title()); self.tree.column(c, width=w, anchor="w")
        self.tree.configure(displaycolumns=("name", "path", "size", "date"))
        self.proc = None; self.gen = 0
        sb = ttk.Scrollbar(self, command=self.tree.yview); self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y"); self.tree.pack(fill="both", expand=True)
        self.status = ttk.Label(self, anchor="w", padding=4); self.status.pack(fill="x", side="bottom")
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Open", command=self.open_sel)
        self.menu.add_command(label="Open containing folder", command=lambda: self.open_sel(True))
        self.menu.add_command(label="Copy path", command=self.copy_path)
        self.q.trace_add("write", lambda *_: self.after(60, self.search) if not self.content.get() else None)
        self.kind.trace_add("write", lambda *_: self.filter_changed())
        self.tree.bind("<Double-1>", lambda e: self.open_sel())
        self.tree.bind("<Return>", lambda e: self.open_sel())
        e.bind("<Return>", lambda e: self.content_search() if self.content.get() else self.open_sel())
        e.bind("<Down>", lambda e: (self.tree.focus_set(), self.tree.selection() or self.select_first()))
        self.tree.bind("<Button-3>", self.popup)
        for k in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"): self.bind(k, lambda e: self.set_zoom(1))
        for k in ("<Control-minus>", "<Control-KP_Subtract>"): self.bind(k, lambda e: self.set_zoom(-1))
        self.bind("<Control-0>", lambda e: self.set_zoom(0))
        self.bind("<Control-Button-4>", lambda e: self.set_zoom(1))
        self.bind("<Control-Button-5>", lambda e: self.set_zoom(-1))
        self.bind("<Control-MouseWheel>", lambda e: self.set_zoom(1 if e.delta > 0 else -1))
        self.set_zoom(0)
        self.after(50, self.pump)
        if not self.rows: self.rescan()
        else: self.search()

    def set_zoom(self, d):
        self.zoom = 10 if d == 0 else max(6, min(30, self.zoom + d))
        z = self.zoom
        # Header: every named font that buttons, labels, boxes and drop-downs use.
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkFixedFont"):
            tkfont.nametofont(name).configure(size=z)
        self.search_font.configure(size=z + 4)
        self.option_add("*TCombobox*Listbox.font", "TkTextFont")
        self.style.configure("Treeview", font=("", z), rowheight=int(z * 2.3))
        self.style.configure("Treeview.Heading", font=("", z, "bold"))
        pct = round(z / 10 * 100)
        if hasattr(self, "zoom_btn"): self.zoom_btn.config(text=f"{pct}%")
        if hasattr(self, "status"): self.status.config(text=f"Zoom {pct}%  (Ctrl +  /  Ctrl -  /  Ctrl 0 to reset)")
        if hasattr(self, "hdr"): self.after(30, lambda: [h.layout() for h in self.hdr])

    def mode_changed(self):
        if self.content.get():
            self.tree.configure(displaycolumns=("name", "path", "match"))
            self.tree.delete(*self.tree.get_children())
            self.status.config(text="Type what you are looking for inside files, then press Enter.")
        else:
            if self.proc: self.proc.kill()
            self.tree.configure(displaycolumns=("name", "path", "size", "date"))
            self.search()

    def content_search(self):
        text = self.q.get().strip()
        if not text: return
        if self.proc: self.proc.kill()
        self.gen += 1; gen = self.gen
        file_ok = self.make_file_ok()
        self.tree.delete(*self.tree.get_children())
        self.status.config(text=f"Searching inside files for \"{text}\"...")
        cmd = ["rg", "-i", "-F", "-n", "--max-count", "1", "--max-filesize", "50M", "--no-messages",
               "--max-columns", "200", "--max-columns-preview",
               "--pre", os.path.join(os.path.dirname(os.path.abspath(__file__)), "convert.sh"),
               "--pre-glob", "*.{pdf,PDF,docx,DOCX,odt,ODT}", "-g", "!node_modules", "-g", "!.cache",
               "--", text, HOME]
        self.status.config(text=f"Searching inside files for \"{text}\"...")
        def work():
            self.proc = p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors="replace")
            n = 0
            for line in p.stdout:
                if gen != self.gen: return
                parts = line.rstrip("\n").split(":", 2)
                if len(parts) < 3: continue
                path, ln, snippet = parts
                if not file_ok(path): continue
                n += 1
                if n <= 1000:
                    self.post(lambda a=path, b=ln, c=snippet.strip(): gen == self.gen and self.tree.insert(
                        "", "end", values=(os.path.basename(a), os.path.dirname(a), "", "", f"line {b}: {c}")))
            if gen == self.gen:
                self.post(lambda: self.status.config(text=f"{min(n, 1000)} files contain \"{text}\"" + (" (first 1000 shown)" if n > 1000 else "")))
        threading.Thread(target=work, daemon=True).start()

    def select_first(self):
        k = self.tree.get_children()
        if k: self.tree.selection_set(k[0]); self.tree.focus(k[0])

    def post(self, fn):
        """Worker threads hand work to the window through this queue (Tk is not thread-safe)."""
        self.jobs.put(fn)

    def pump(self):
        try:
            while True: self.jobs.get_nowait()()
        except queue.Empty:
            pass
        self.after(50, self.pump)

    def rescan(self):
        self.status.config(text="Scanning your files...")
        def work():
            rows = scan([HOME], lambda n: n % 5000 < 40 and self.post(lambda: self.status.config(text=f"Scanning... {n:,} items")))
            save(rows)
            def done():
                self.rows = rows; self.lower = [r[0].lower() for r in rows]; self.search()
            self.post(done)
        threading.Thread(target=work, daemon=True).start()

    def clear_filters(self):
        self.ext.set(""); self.where.set(""); self.exact.set(False)
        self.size.set("Any size"); self.when.set("Any date"); self.kind.set("All")

    def make_file_ok(self):
        """Snapshot the filters now (main thread) and return a checker for content-search matches."""
        kind = TYPES[self.kind.get()]
        exts = {"." + e.strip().lower().lstrip(".*") for e in self.ext.get().replace(";", ",").replace(" ", ",").split(",") if e.strip()}
        where = self.where.get().lower().strip()
        size, days = SIZES.get(self.size.get()), DATES.get(self.when.get())
        def ok(path):
            ext = os.path.splitext(path)[1].lower()
            if kind == "dir": return False
            if kind and ext not in kind: return False
            if exts and ext not in exts: return False
            if where and where not in os.path.dirname(path).lower(): return False
            if size or days:
                try: st = os.stat(path)
                except OSError: return False
                if size and (st.st_size < size[0] or (size[1] is not None and st.st_size >= size[1])): return False
                if days and st.st_mtime < time.time() - days * DAY: return False
            return True
        return ok

    def filter_changed(self):
        if not self.content.get(): self.search()
        elif self.q.get().strip():
            if getattr(self, "_cs", None): self.after_cancel(self._cs)
            self._cs = self.after(700, self.content_search)

    def search(self):
        q = self.q.get().lower().strip()
        terms = q.split()
        kind = TYPES[self.kind.get()]
        exts = {"." + e.strip().lower().lstrip(".*") for e in self.ext.get().replace(";", ",").replace(" ", ",").split(",") if e.strip()}
        where = self.where.get().lower().strip()
        size = SIZES.get(self.size.get())
        days = DATES.get(self.when.get())
        cutoff = time.time() - days * DAY if days else None
        exact = self.exact.get() and q
        out = []
        for i, nm in enumerate(self.lower):
            if exact:
                if nm != q and os.path.splitext(nm)[0] != q: continue
            elif not all(t in nm for t in terms): continue
            if True:
                r = self.rows[i]
                if exts and (r[2] or os.path.splitext(nm)[1] not in exts): continue
                if where and where not in os.path.dirname(r[1]).lower(): continue
                if size:
                    if r[2] or r[3] < size[0] or (size[1] is not None and r[3] >= size[1]): continue
                if cutoff and (r[4] < cutoff): continue
                if kind == "dir":
                    if not r[2]: continue
                elif kind:
                    if r[2] or os.path.splitext(nm)[1] not in kind: continue
                out.append(r)
                if len(out) >= 1000: break
        out.sort(key=lambda r: (not r[0].lower().startswith(terms[0]) if terms else 0, len(r[0])))
        self.tree.delete(*self.tree.get_children())
        for n, p, d, s, m in out:
            self.tree.insert("", "end", values=(n, os.path.dirname(p), "" if d else human(s),
                             time.strftime("%Y-%m-%d %H:%M", time.localtime(m)) if m else ""), tags=(p,))
        self.status.config(text=f"{len(out)} results (of {len(self.rows):,} indexed)" + ("  - showing first 1000" if len(out) >= 1000 else ""))

    def path_of(self):
        s = self.tree.selection() or self.tree.get_children()[:1]
        if not s: return None
        v = self.tree.item(s[0], "values")
        return os.path.join(v[1], v[0])

    def open_sel(self, folder=False):
        p = self.path_of()
        if p: subprocess.Popen(["xdg-open", os.path.dirname(p) if folder else p], stderr=subprocess.DEVNULL)

    def copy_path(self):
        p = self.path_of()
        if p: self.clipboard_clear(); self.clipboard_append(p)

    def popup(self, ev):
        i = self.tree.identify_row(ev.y)
        if i: self.tree.selection_set(i); self.menu.tk_popup(ev.x_root, ev.y_root)

if __name__ == "__main__":
    App().mainloop()
