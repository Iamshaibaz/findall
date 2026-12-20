#!/usr/bin/env python3
"""FindAll - instant file and folder search for Linux (like "Everything" on Windows).

Modern GTK4 / libadwaita window with a frosted, translucent look.
Type to search. Enter or double-click opens a result. Right-click for more.
The first run scans your home folder (a few seconds), then it is remembered.
"""
import json, os, sqlite3, subprocess, sys, threading, time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

APP_ID = "io.github.iamshaibaz.FindAll"
HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.environ.get("FINDALL_ROOT") or os.path.expanduser("~")          # FINDALL_ROOT: for demos/tests
DB = os.environ.get("FINDALL_DB") or os.path.join(os.path.expanduser("~/.cache"), "findall.sqlite")
SETTINGS = os.path.expanduser("~/.config/findall/settings.json")
SKIP = {".git", "node_modules", "__pycache__", ".cache", ".npm", ".cargo", ".rustup"}
LIMIT = 1000
MB = 1024 * 1024
DAY = 86400

TYPES = {
    "All types": None,
    "Folders": "dir",
    "Documents": {".pdf", ".doc", ".docx", ".odt", ".txt", ".md", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"},
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "Music": {".mp3", ".flac", ".wav", ".ogg", ".m4a"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".c", ".cpp", ".rs", ".go", ".sh"},
}
SIZES = {"Any size": None, "Tiny (< 100 KB)": (0, 100 * 1024), "Small (< 1 MB)": (0, MB),
         "Medium (1 - 100 MB)": (MB, 100 * MB), "Large (> 100 MB)": (100 * MB, None), "Huge (> 1 GB)": (1024 * MB, None)}
DATES = {"Any date": None, "Today": 1, "Last 7 days": 7, "Last 30 days": 30, "Last year": 365}


# ---------------------------------------------------------------- index (no UI) ----

def scan(root, progress):
    rows = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP]
        for name in dirs:
            rows.append((name, os.path.join(d, name), 1, 0, 0))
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
        if n < 1024:
            return f"{n:.0f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def parse_exts(text):
    return {"." + e.strip().lower().lstrip(".*") for e in text.replace(";", ",").replace(" ", ",").split(",") if e.strip()}


# ---------------------------------------------------------------- result row object ----

class Row(GObject.Object):
    def __init__(self, name, folder, isdir, size, mtime, match=""):
        super().__init__()
        self.name, self.folder, self.isdir = name, folder, isdir
        self.size, self.mtime, self.match = size, mtime, match

    @property
    def path(self):
        return os.path.join(self.folder, self.name)


# ---------------------------------------------------------------- look & feel ----

CSS = """
window.findall {
  background-color: alpha(@window_bg_color, 0.74);
  background-image: linear-gradient(135deg, alpha(@accent_bg_color, 0.20), alpha(@accent_bg_color, 0.00) 55%);
}
window.findall headerbar { background: transparent; box-shadow: none; border: none; }
.frost {
  background-color: alpha(@card_bg_color, 0.50);
  border: 1px solid alpha(@window_fg_color, 0.10);
  border-radius: 20px;
  box-shadow: 0 10px 34px alpha(black, 0.16);
}
.search-card { padding: 6px 8px; border-radius: 22px; }
.search-card entry, .search-card text { background: transparent; box-shadow: none; outline: none; border: none; }
.search-card entry { font-size: 1.4em; min-height: 2.2em; }
.pill { border-radius: 999px; }
.mode-switch button { padding: 6px 16px; }
.filters entry, .filters dropdown > button { border-radius: 12px; background-color: alpha(@card_bg_color, 0.55); }
.results-card { padding: 4px; }
.results-card listview { background: transparent; }
.results-card listview > row { border-radius: 12px; margin: 1px 4px; padding: 0; }
.results-card listview > row:hover { background-color: alpha(@accent_bg_color, 0.10); }
.results-card listview > row:selected { background-color: alpha(@accent_bg_color, 0.28); }
.result-row { padding: 8px 12px; }
.result-name { font-weight: 600; }
.result-sub { font-size: 0.85em; opacity: 0.62; }
.result-match { font-size: 0.9em; color: @accent_color; }
.result-meta { font-size: 0.85em; opacity: 0.62; }
.statusbar { font-size: 0.85em; opacity: 0.7; padding: 4px 14px 8px 14px; }
.zoom-pct { min-width: 3.4em; }
statuspage { background: transparent; }
"""


class FindAllWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="FindAll", default_width=1120, default_height=740)
        self.add_css_class("findall")
        self.rows, self.lower = [], []
        self.gen = 0
        self.proc = None
        self.ctx_row = None
        self.zoom = self.load_settings().get("zoom", 100)
        self.css_zoom = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.css_zoom, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.icon_cache = {}
        self.timer = {}

        self.toast = Adw.ToastOverlay()
        self.set_content(self.toast)
        view = Adw.ToolbarView()
        self.toast.set_child(view)
        view.add_top_bar(self.build_header())

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_start=20, margin_end=20, margin_bottom=14, margin_top=2)
        view.set_content(body)
        body.append(self.build_search())
        body.append(self.build_filters())
        body.append(self.build_results())
        self.status = Gtk.Label(xalign=0, css_classes=["statusbar"], ellipsize=Pango.EllipsizeMode.END)
        body.append(self.status)

        self.build_actions()
        self.build_shortcuts()
        self.apply_zoom()
        self.show_page("empty", "Search everything", "Start typing to find files and folders instantly.")
        self.status.set_text("Loading your file index…")
        threading.Thread(target=self.load_index, daemon=True).start()

    # ------------------------------------------------------------ building the UI ----

    def build_header(self):
        hb = Adw.HeaderBar()
        hb.set_title_widget(Gtk.Label(label="FindAll", css_classes=["heading"]))
        zoom = Gtk.Box(css_classes=["linked"])
        minus = Gtk.Button(icon_name="zoom-out-symbolic", tooltip_text="Zoom out (Ctrl -)")
        self.zoom_btn = Gtk.Button(label="100%", css_classes=["zoom-pct"], tooltip_text="Reset zoom (Ctrl 0)")
        plus = Gtk.Button(icon_name="zoom-in-symbolic", tooltip_text="Zoom in (Ctrl +)")
        minus.connect("clicked", lambda *_: self.set_zoom(self.zoom - 10))
        plus.connect("clicked", lambda *_: self.set_zoom(self.zoom + 10))
        self.zoom_btn.connect("clicked", lambda *_: self.set_zoom(100))
        for b in (minus, self.zoom_btn, plus):
            zoom.append(b)
        hb.pack_start(zoom)
        rescan = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Rescan your files")
        rescan.connect("clicked", lambda *_: self.rescan())
        hb.pack_end(rescan)
        return hb

    def build_search(self):
        row = Gtk.Box(spacing=12)
        card = Gtk.Box(css_classes=["frost", "search-card"], hexpand=True)
        self.entry = Gtk.SearchEntry(hexpand=True, placeholder_text="Search files and folders…", search_delay=120)
        card.append(self.entry)
        row.append(card)
        self.btn_names = Gtk.ToggleButton(label="Names", active=True)
        self.btn_inside = Gtk.ToggleButton(label="Inside files", group=self.btn_names)
        modes = Gtk.Box(css_classes=["linked", "mode-switch", "frost", "pill"], valign=Gtk.Align.CENTER)
        modes.append(self.btn_names); modes.append(self.btn_inside)
        row.append(modes)
        self.entry.connect("search-changed", lambda *_: self.on_query())
        self.entry.connect("activate", lambda *_: self.on_enter())
        self.btn_inside.connect("toggled", lambda *_: self.on_mode())
        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", self.on_entry_key)
        self.entry.add_controller(kc)
        return row

    def build_filters(self):
        fb = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=8, row_spacing=8,
                         min_children_per_line=1, max_children_per_line=12, homogeneous=False,
                         css_classes=["filters"])
        self.dd_kind = Gtk.DropDown.new_from_strings(list(TYPES))
        self.ext = Gtk.Entry(placeholder_text="Extension: pdf, docx", width_chars=17)
        self.where = Gtk.Entry(placeholder_text="Folder contains…", width_chars=15)
        self.dd_size = Gtk.DropDown.new_from_strings(list(SIZES))
        self.dd_date = Gtk.DropDown.new_from_strings(list(DATES))
        self.exact = Gtk.CheckButton(label="Exact name")
        clear = Gtk.Button(label="Clear filters", css_classes=["flat"])
        clear.connect("clicked", lambda *_: self.clear_filters())
        for w in (self.dd_kind, self.ext, self.where, self.dd_size, self.dd_date, self.exact, clear):
            fb.append(w)
        for w in (self.dd_kind, self.dd_size, self.dd_date):
            w.connect("notify::selected", lambda *_: self.on_filter())
        for w in (self.ext, self.where):
            w.connect("changed", lambda *_: self.on_filter())
        self.exact.connect("toggled", lambda *_: self.on_filter())
        return fb

    def build_results(self):
        self.store = Gio.ListStore(item_type=Row)
        self.selection = Gtk.SingleSelection(model=self.store, autoselect=False, can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.row_setup)
        factory.connect("bind", self.row_bind)
        self.listview = Gtk.ListView(model=self.selection, factory=factory, single_click_activate=False, hexpand=True, vexpand=True)
        self.listview.connect("activate", lambda lv, pos: self.open_row(self.store.get_item(pos)))
        scroller = Gtk.ScrolledWindow(child=self.listview, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.empty = Adw.StatusPage(icon_name="system-search-symbolic")
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(scroller, "list")
        self.stack.add_named(self.empty, "empty")
        card = Gtk.Box(css_classes=["frost", "results-card"], vexpand=True)
        card.append(self.stack)
        return card

    def row_setup(self, _f, item):
        box = Gtk.Box(spacing=12, css_classes=["result-row"])
        icon = Gtk.Image(css_classes=["row-icon"], valign=Gtk.Align.CENTER)
        mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=1, valign=Gtk.Align.CENTER)
        name = Gtk.Label(xalign=0, css_classes=["result-name"], ellipsize=Pango.EllipsizeMode.END)
        sub = Gtk.Label(xalign=0, css_classes=["result-sub"], ellipsize=Pango.EllipsizeMode.START)
        match = Gtk.Label(xalign=0, css_classes=["result-match"], ellipsize=Pango.EllipsizeMode.END)
        for w in (name, sub, match):
            mid.append(w)
        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, spacing=1)
        size = Gtk.Label(xalign=1, css_classes=["result-meta"])
        date = Gtk.Label(xalign=1, css_classes=["result-meta"])
        meta.append(size); meta.append(date)
        for w in (icon, mid, meta):
            box.append(w)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self.on_row_rightclick, box)
        box.add_controller(click)
        box.parts = (icon, name, sub, match, size, date, meta)
        item.set_child(box)

    def row_bind(self, _f, item):
        box, row = item.get_child(), item.get_item()
        box.row, box.pos = row, item.get_position()
        icon, name, sub, match, size, date, meta = box.parts
        icon.set_from_gicon(self.icon_for(row))
        name.set_text(row.name)
        sub.set_text(row.folder)
        sub.set_tooltip_text(row.path)
        match.set_text(row.match); match.set_visible(bool(row.match))
        meta.set_visible(not row.match)
        size.set_text("" if row.isdir else human(row.size))
        date.set_text(time.strftime("%Y-%m-%d %H:%M", time.localtime(row.mtime)) if row.mtime else "")

    def icon_for(self, row):
        key = "dir" if row.isdir else os.path.splitext(row.name)[1].lower()
        if key not in self.icon_cache:
            if row.isdir:
                self.icon_cache[key] = Gio.ThemedIcon.new("folder")
            else:
                ctype, _ = Gio.content_type_guess(row.name, None)
                self.icon_cache[key] = Gio.content_type_get_icon(ctype)
        return self.icon_cache[key]

    # ------------------------------------------------------------ actions & keys ----

    def build_actions(self):
        for name, fn in (("open", lambda *_: self.open_row(self.ctx_row)),
                         ("open-folder", lambda *_: self.open_row(self.ctx_row, folder=True)),
                         ("copy-path", lambda *_: self.copy_path(self.ctx_row))):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", fn)
            self.add_action(a)
        self.menu = Gio.Menu()
        self.menu.append("Open", "win.open")
        self.menu.append("Open containing folder", "win.open-folder")
        self.menu.append("Copy path", "win.copy-path")

    def build_shortcuts(self):
        sc = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
        def add(keys, fn):
            for k in keys:
                sc.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(k),
                                             action=Gtk.CallbackAction.new(lambda *_a, f=fn: (f(), True)[1])))
        add(["<Control>plus", "<Control>equal", "<Control>KP_Add"], lambda: self.set_zoom(self.zoom + 10))
        add(["<Control>minus", "<Control>KP_Subtract"], lambda: self.set_zoom(self.zoom - 10))
        add(["<Control>0", "<Control>KP_0"], lambda: self.set_zoom(100))
        add(["<Control>f", "<Control>l"], lambda: self.entry.grab_focus())
        self.add_controller(sc)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        def on_scroll(ctl, dx, dy):
            if ctl.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
                self.set_zoom(self.zoom + (-10 if dy > 0 else 10)); return True
            return False
        scroll.connect("scroll", on_scroll)
        self.add_controller(scroll)

    def on_entry_key(self, _c, keyval, _code, _state):
        if keyval == Gdk.KEY_Down and self.store.get_n_items():
            self.selection.set_selected(0)
            self.listview.grab_focus()
            return True
        return False

    def on_row_rightclick(self, gesture, _n, x, y, box):
        self.ctx_row = box.row
        self.selection.set_selected(box.pos)
        pop = Gtk.PopoverMenu.new_from_model(self.menu)
        pop.set_parent(box)
        pop.set_has_arrow(False)
        rect = Gdk.Rectangle(); rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    def open_row(self, row, folder=False):
        if row:
            subprocess.Popen(["xdg-open", row.folder if folder else row.path], stderr=subprocess.DEVNULL)

    def copy_path(self, row):
        if row:
            self.get_clipboard().set(row.path)
            self.toast.add_toast(Adw.Toast(title="Path copied", timeout=2))

    # ------------------------------------------------------------ zoom ----

    def load_settings(self):
        try:
            return json.load(open(SETTINGS))
        except (OSError, ValueError):
            return {}

    def set_zoom(self, pct):
        self.zoom = max(60, min(300, pct))
        self.apply_zoom()
        try:
            os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
            json.dump({"zoom": self.zoom}, open(SETTINGS, "w"))
        except OSError:
            pass

    def apply_zoom(self):
        s = self.zoom / 100
        # One font size for the whole window (header, search, filters, results) plus matching icon sizes.
        self.css_zoom.load_from_string(
            f"window.findall {{ font-size: {11 * s:.1f}pt; }}\n"
            f".row-icon {{ -gtk-icon-size: {int(30 * s)}px; }}\n"
            f"headerbar image {{ -gtk-icon-size: {int(16 * s)}px; }}\n"
            f"statuspage image {{ -gtk-icon-size: {int(96 * s)}px; }}\n")
        self.zoom_btn.set_label(f"{self.zoom}%")

    # ------------------------------------------------------------ index ----

    def load_index(self):
        rows = load()
        GLib.idle_add(self.index_ready, rows)

    def index_ready(self, rows):
        self.rows, self.lower = rows, [r[0].lower() for r in rows]
        if not rows:
            self.rescan()
        else:
            self.status.set_text(f"{len(rows):,} items indexed")
            if self.entry.get_text() or self.has_filters():
                self.on_query()

    def rescan(self):
        self.status.set_text("Scanning your files…")
        last = [0.0]
        def progress(n):
            if time.time() - last[0] > 0.15:
                last[0] = time.time()
                GLib.idle_add(self.status.set_text, f"Scanning… {n:,} items")
        def work():
            rows = scan(HOME, progress)
            save(rows)
            GLib.idle_add(self.index_ready, rows)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ searching ----

    def inside(self):
        return self.btn_inside.get_active()

    def has_filters(self):
        return bool(self.dd_kind.get_selected() or self.ext.get_text().strip() or self.where.get_text().strip()
                    or self.dd_size.get_selected() or self.dd_date.get_selected() or self.exact.get_active())

    def debounce(self, key, ms, fn):
        if key in self.timer:
            GLib.source_remove(self.timer[key])
        def fire():
            self.timer.pop(key, None); fn(); return False
        self.timer[key] = GLib.timeout_add(ms, fire)

    def on_query(self):
        if not self.inside():
            self.name_search()

    def on_enter(self):
        if self.inside():
            self.content_search()
        elif self.store.get_n_items():
            sel = self.selection.get_selected()
            self.open_row(self.store.get_item(0 if sel == Gtk.INVALID_LIST_POSITION else sel))

    def on_filter(self):
        if self.inside():
            if self.entry.get_text().strip():
                self.debounce("content", 700, self.content_search)
        else:
            self.debounce("name", 80, self.name_search)

    def on_mode(self):
        self.cancel()
        if self.inside():
            self.store.remove_all()
            self.show_page("empty", "Search inside files",
                           "Type what you remember and press Enter. Works with text, code, PDF and Word files.")
            self.status.set_text("Searches the contents of your files (PDF, Word, text, code).")
        else:
            self.name_search()
        self.entry.grab_focus()

    def clear_filters(self):
        for dd in (self.dd_kind, self.dd_size, self.dd_date):
            dd.set_selected(0)
        self.ext.set_text(""); self.where.set_text(""); self.exact.set_active(False)

    def cancel(self):
        self.gen += 1
        for key in list(self.timer):
            GLib.source_remove(self.timer.pop(key))
        if self.proc:
            try: self.proc.kill()
            except OSError: pass
            self.proc = None

    def show_page(self, page, title="", desc=""):
        if page == "empty":
            self.empty.set_title(title); self.empty.set_description(desc)
        self.stack.set_visible_child_name(page)

    def snapshot(self):
        """Read every filter on the main thread, so worker threads never touch widgets."""
        kind = TYPES[list(TYPES)[self.dd_kind.get_selected()]]
        days = DATES[list(DATES)[self.dd_date.get_selected()]]
        return dict(q=self.entry.get_text().lower().strip(), kind=kind, exts=parse_exts(self.ext.get_text()),
                    where=self.where.get_text().lower().strip(), size=SIZES[list(SIZES)[self.dd_size.get_selected()]],
                    cutoff=time.time() - days * DAY if days else None, exact=self.exact.get_active())

    def name_search(self):
        if self.inside():
            return
        self.cancel()
        gen, p = self.gen, self.snapshot()
        if not self.rows:
            return
        threading.Thread(target=self.name_worker, args=(gen, p), daemon=True).start()

    def name_worker(self, gen, p):
        q, kind, exts, where, size, cutoff = p["q"], p["kind"], p["exts"], p["where"], p["size"], p["cutoff"]
        terms = q.split()
        rows, lower, out = self.rows, self.lower, []
        for i, nm in enumerate(lower):
            if i % 100000 == 0 and gen != self.gen:
                return
            if p["exact"] and q:
                if nm != q and os.path.splitext(nm)[0] != q:
                    continue
            elif not all(t in nm for t in terms):
                continue
            r = rows[i]
            if kind == "dir":
                if not r[2]: continue
            elif kind and (r[2] or os.path.splitext(nm)[1] not in kind):
                continue
            if exts and (r[2] or os.path.splitext(nm)[1] not in exts): continue
            if where and where not in os.path.dirname(r[1]).lower(): continue
            if size and (r[2] or r[3] < size[0] or (size[1] is not None and r[3] >= size[1])): continue
            if cutoff and r[4] < cutoff: continue
            out.append(r)
            if len(out) >= LIMIT:
                break
        out.sort(key=lambda r: (not r[0].lower().startswith(terms[0]) if terms else 0, len(r[0])))
        GLib.idle_add(self.show_name_results, gen, out, bool(q) or self.has_filters_snapshot(p))

    @staticmethod
    def has_filters_snapshot(p):
        return bool(p["kind"] or p["exts"] or p["where"] or p["size"] or p["cutoff"])

    def show_name_results(self, gen, out, searched):
        if gen != self.gen:
            return
        self.store.splice(0, self.store.get_n_items(),
                          [Row(n, os.path.dirname(pth), bool(d), s, m) for n, pth, d, s, m in out])
        if out:
            self.show_page("list")
        elif searched:
            self.show_page("empty", "No results", "Try fewer words, or loosen the filters.")
        else:
            self.show_page("empty", "Search everything", "Start typing to find files and folders instantly.")
        more = f" · showing first {LIMIT:,}" if len(out) >= LIMIT else ""
        self.status.set_text(f"{len(out):,} results of {len(self.rows):,} indexed{more}")

    def content_search(self):
        self.cancel()
        text = self.entry.get_text().strip()
        if not text:
            return
        gen = self.gen
        file_ok = self.make_file_ok()
        self.store.remove_all()
        self.show_page("empty", "Searching…", f"Looking inside your files for “{text}”")
        self.status.set_text(f"Searching inside files for “{text}”…")
        cmd = ["rg", "-i", "-F", "-n", "--max-count", "1", "--max-filesize", "50M", "--no-messages",
               "--max-columns", "200", "--max-columns-preview",
               "--pre", os.path.join(HERE, "convert.sh"), "--pre-glob", "*.{pdf,PDF,docx,DOCX,odt,ODT}",
               "-g", "!node_modules", "-g", "!.cache", "--", text, HOME]
        threading.Thread(target=self.content_worker, args=(gen, cmd, text, file_ok), daemon=True).start()

    def make_file_ok(self):
        p = self.snapshot()
        kind, exts, where, size, cutoff = p["kind"], p["exts"], p["where"], p["size"], p["cutoff"]
        def ok(path):
            ext = os.path.splitext(path)[1].lower()
            if kind == "dir": return False
            if kind and ext not in kind: return False
            if exts and ext not in exts: return False
            if where and where not in os.path.dirname(path).lower(): return False
            if size or cutoff:
                try: st = os.stat(path)
                except OSError: return False
                if size and (st.st_size < size[0] or (size[1] is not None and st.st_size >= size[1])): return False
                if cutoff and st.st_mtime < cutoff: return False
            return True
        return ok

    def content_worker(self, gen, cmd, text, file_ok):
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors="replace")
        except OSError:
            GLib.idle_add(self.status.set_text, "Content search needs ripgrep (sudo dnf install ripgrep).")
            return
        self.proc = proc
        batch, n, last = [], 0, time.time()
        for line in proc.stdout:
            if gen != self.gen:
                return
            parts = line.rstrip("\n").split(":", 2)
            if len(parts) < 3 or not file_ok(parts[0]):
                continue
            n += 1
            if n <= LIMIT:
                path, ln, snippet = parts
                try: st = os.stat(path); size, mt = st.st_size, int(st.st_mtime)
                except OSError: size, mt = 0, 0
                batch.append(Row(os.path.basename(path), os.path.dirname(path), False, size, mt,
                                 f"line {ln}: {snippet.strip()}"))
            if batch and time.time() - last > 0.2:
                GLib.idle_add(self.add_rows, gen, batch); batch, last = [], time.time()
        GLib.idle_add(self.add_rows, gen, batch)
        GLib.idle_add(self.content_done, gen, n, text)

    def add_rows(self, gen, rows):
        if gen != self.gen or not rows:
            return
        self.store.splice(self.store.get_n_items(), 0, rows)
        self.show_page("list")

    def content_done(self, gen, n, text):
        if gen != self.gen:
            return
        if n == 0:
            self.show_page("empty", "Nothing found", f"No file contains “{text}”. Try other words or fewer filters.")
        self.status.set_text(f"{min(n, LIMIT):,} files contain “{text}”" + (f" · first {LIMIT:,} shown" if n > LIMIT else ""))


class FindAllApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.connect("activate", self.on_activate)

    def on_activate(self, _app):
        win = self.props.active_window
        if not win:
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.css(), Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            win = FindAllWindow(self)
        win.present()
        win.entry.grab_focus()

    @staticmethod
    def css():
        p = Gtk.CssProvider()
        p.load_from_string(CSS)
        return p


if __name__ == "__main__":
    sys.exit(FindAllApp().run(sys.argv))
