#!/usr/bin/env python3
"""
Playlist Tools - a simple window for Sample Finder and Style Playlist.

Double-click "Start Playlist Tools.bat" (or this file) to open it.
Keep it in the same folder as sample_finder.py and style_playlist.py.
Standard library only.
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "sample_finder_config.json")
GUI_FILE = os.path.join(HERE, ".playlist_tools_gui.json")
PLAN_FILE = os.path.join(HERE, ".playlist_tools_plan.json")
SONG_HINT = 'Artist - Title, or a Spotify track link'


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2)
    except OSError:
        pass


def python_exe():
    """Run the scripts with a console-capable Python (not pythonw)."""
    exe = sys.executable
    folder, name = os.path.split(exe)
    if name.lower() == "pythonw.exe":
        alt = os.path.join(folder, "python.exe")
        if os.path.exists(alt):
            return alt
    return exe


# ---------------------------------------------------------------------------
# Building the commands (kept separate so it's easy to check)
# ---------------------------------------------------------------------------

def style_command(v):
    args = ["style_playlist.py", "--style", v["style"].strip()]
    if v["from_playlist"].strip():
        args += ["--from-playlist", v["from_playlist"].strip()]
    else:
        args += [s.strip() for s in v["songs"] if s.strip()]
    if v["tags"].strip():
        args += ["--tags", v["tags"].strip()]
    args += ["--size", str(int(v["size"])), "--max-per-artist", str(int(v["max_per_artist"]))]
    if v["name"].strip():
        args += ["--name", v["name"].strip()]
    if v.get("plan"):
        args += ["--plan", v["plan"]]
    for flag in ("spread", "no_seeds", "with_samples", "dry_run", "fresh"):
        if v.get(flag):
            args.append("--" + flag.replace("_", "-"))
    return args


def sample_command(v):
    args = ["sample_finder.py", v["playlist"].strip()]
    if v["name"].strip():
        args += ["--name", v["name"].strip()]
    for flag in ("only_with_samples", "samples_only", "dry_run"):
        if v[flag]:
            args.append("--" + flag.replace("_", "-"))
    return args


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Playlist Tools")
        self.geometry("780x800")
        self.minsize(620, 600)
        self.proc = None
        self.lines = queue.Queue()
        self.last_link = ""
        self.picks_path = ""
        self.style_run = False
        self.result = None        # last style run's picks (from the script)
        self.run_vals = None      # the settings that run used
        self.saved = load_json(GUI_FILE, {})

        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Big.TButton", padding=(14, 6), font=("Segoe UI", 10, "bold"))
        style.configure("Hint.TLabel", foreground="#6b6478")

        top = ttk.Frame(self, padding=(12, 10, 12, 0))
        top.pack(fill="x")
        ttk.Label(top, text="Playlist Tools", font=("Segoe UI", 15, "bold")).pack(side="left")
        ttk.Button(top, text="Keys and settings", command=self.keys_dialog).pack(side="right")
        ttk.Button(top, text="Open folder", command=lambda: os.startfile(HERE)
                   if hasattr(os, "startfile") else None).pack(side="right", padx=6)

        self.tabs = ttk.Notebook(self, padding=(12, 8))
        self.tabs.pack(fill="x")
        self.build_style_tab()
        self.build_sample_tab()
        self.build_results_tab()
        self.tabs.select(min(self.saved.get("tab", 0), 1))

        # output area
        out = ttk.Frame(self, padding=(12, 0, 12, 12))
        out.pack(fill="both", expand=True)
        bar = ttk.Frame(out)
        bar.pack(fill="x", pady=(0, 6))
        self.status = ttk.Label(bar, text="Ready.")
        self.status.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="right")
        self.link_btn = ttk.Button(bar, text="Open playlist in Spotify",
                                   command=lambda: webbrowser.open(self.last_link),
                                   state="disabled")
        self.link_btn.pack(side="right", padx=6)
        self.log = ScrolledText(out, height=8, wrap="word", font=("Consolas", 9),
                                state="disabled")
        self.log.pack(fill="both", expand=True)

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.pump)

    # --- helpers ---
    def field(self, parent, row, label, var, hint=None, width=48):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=3, padx=(0, 10))
        e = ttk.Entry(parent, textvariable=var, width=width)
        e.grid(row=row, column=1, sticky="we", pady=3)
        if hint:
            ttk.Label(parent, text=hint, style="Hint.TLabel").grid(
                row=row, column=2, sticky="w", padx=(8, 0))
        return e

    def sv(self, key, default=""):
        return tk.StringVar(value=self.saved.get(key, default))

    def bv(self, key, default=False):
        return tk.BooleanVar(value=self.saved.get(key, default))

    # --- Style playlist tab ---
    def build_style_tab(self):
        f = ttk.Frame(self.tabs, padding=12)
        f.columnconfigure(1, weight=1)
        self.tabs.add(f, text="  Style playlist  ")

        self.st_style = self.sv("st_style")
        self.field(f, 0, "Style name", self.st_style, "becomes the playlist name")

        ttk.Label(f, text="Your 5 songs", font=("Segoe UI", 9, "bold")).grid(
            row=1, column=0, sticky="w", pady=(10, 2))
        ttk.Label(f, text=SONG_HINT, style="Hint.TLabel").grid(
            row=1, column=1, sticky="w", pady=(10, 2))
        saved_songs = self.saved.get("st_songs", [])
        self.st_songs = []
        for i in range(5):
            v = tk.StringVar(value=saved_songs[i] if i < len(saved_songs) else "")
            self.st_songs.append(v)
            self.field(f, 2 + i, f"Song {i + 1}", v)

        self.st_from = self.sv("st_from")
        self.field(f, 7, "Or a playlist link", self.st_from, "uses its songs instead")

        ttk.Separator(f).grid(row=8, column=0, columnspan=3, sticky="we", pady=10)

        self.st_tags = self.sv("st_tags")
        self.field(f, 9, "Style tags", self.st_tags, "optional, e.g. trip-hop, downtempo")
        self.st_name = self.sv("st_name")
        self.field(f, 10, "Playlist name", self.st_name, "optional")

        nums = ttk.Frame(f)
        nums.grid(row=11, column=1, sticky="w", pady=4)
        ttk.Label(f, text="Size").grid(row=11, column=0, sticky="w")
        self.st_size = tk.IntVar(value=self.saved.get("st_size", 30))
        ttk.Spinbox(nums, from_=5, to=100, textvariable=self.st_size, width=5).pack(side="left")
        ttk.Label(nums, text="new songs     Max per artist").pack(side="left", padx=6)
        self.st_max = tk.IntVar(value=self.saved.get("st_max", 2))
        ttk.Spinbox(nums, from_=1, to=10, textvariable=self.st_max, width=4).pack(side="left")

        checks = ttk.Frame(f)
        checks.grid(row=12, column=0, columnspan=3, sticky="w", pady=(8, 4))
        self.st_dry = self.bv("st_dry", True)
        self.st_spread = self.bv("st_spread")
        self.st_noseeds = self.bv("st_noseeds")
        self.st_samples = self.bv("st_samples")
        for text, var in (("Preview only (don't make the playlist yet)", self.st_dry),
                          ("Mix my 5 songs through the playlist", self.st_spread),
                          ("Leave my 5 songs out", self.st_noseeds),
                          ("Add the originals my songs sample", self.st_samples)):
            ttk.Checkbutton(checks, text=text, variable=var).pack(anchor="w")

        btns = ttk.Frame(f)
        btns.grid(row=13, column=0, columnspan=3, sticky="e", pady=(6, 0))
        self.st_fresh = ttk.Button(btns, text="⟳  New mix now", style="Big.TButton",
                                   command=lambda: self.run_style(fresh=True))
        self.st_fresh.pack(side="right")
        self.st_run = ttk.Button(btns, text="Find songs", style="Big.TButton",
                                 command=self.run_style)
        self.st_run.pack(side="right", padx=8)
        self.st_clear = ttk.Button(btns, text="Start over", command=self.clear_style)
        self.st_clear.pack(side="right")
        ttk.Label(f, text="New mix now: makes a new playlist right away, with a "
                          "different mix each click.", style="Hint.TLabel").grid(
            row=14, column=0, columnspan=3, sticky="e", pady=(4, 0))

    # --- Sample finder tab ---
    def build_sample_tab(self):
        f = ttk.Frame(self.tabs, padding=12)
        f.columnconfigure(1, weight=1)
        self.tabs.add(f, text="  Sample finder  ")
        ttk.Label(f, text="Finds the older songs each track samples and builds a "
                          "playlist with each song followed by its originals.",
                  wraplength=620).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.sf_playlist = self.sv("sf_playlist")
        self.field(f, 1, "Playlist link", self.sf_playlist, "a playlist you own")
        self.sf_name = self.sv("sf_name")
        self.field(f, 2, "New playlist name", self.sf_name, "optional")
        checks = ttk.Frame(f)
        checks.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 4))
        self.sf_dry = self.bv("sf_dry", True)
        self.sf_only = self.bv("sf_only")
        self.sf_samples_only = self.bv("sf_samples_only")
        for text, var in (("Preview only (don't make the playlist yet)", self.sf_dry),
                          ("Skip songs with no samples found", self.sf_only),
                          ("Only the original samples, not my songs", self.sf_samples_only)):
            ttk.Checkbutton(checks, text=text, variable=var).pack(anchor="w")
        btns = ttk.Frame(f)
        btns.grid(row=4, column=0, columnspan=3, sticky="e", pady=(6, 0))
        self.sf_run = ttk.Button(btns, text="Find samples", style="Big.TButton",
                                 command=self.run_samples)
        self.sf_run.pack(side="right")
        self.sf_clear = ttk.Button(btns, text="Start over", command=self.clear_samples)
        self.sf_clear.pack(side="right", padx=8)

    # --- start over ---
    def reset_output(self):
        if self.proc:
            return
        self.clear_log()
        self.last_link = ""
        self.link_btn.config(state="disabled")
        self.set_status("Ready.")

    def clear_style(self):
        for v in [self.st_style, self.st_from, self.st_tags, self.st_name] + self.st_songs:
            v.set("")
        self.st_size.set(30)
        self.st_max.set(2)
        self.st_dry.set(True)
        for v in (self.st_spread, self.st_noseeds, self.st_samples):
            v.set(False)
        if not self.proc:
            self.result = None
            self.show_results()
        self.reset_output()
        self.remember()

    def clear_samples(self):
        self.sf_playlist.set("")
        self.sf_name.set("")
        self.sf_dry.set(True)
        self.sf_only.set(False)
        self.sf_samples_only.set(False)
        self.reset_output()
        self.remember()

    # --- Results tab: see the songs, remove the ones that don't fit ---
    def build_results_tab(self):
        f = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(f, text="  Results  ")
        self.res_title = ttk.Label(f, text="Run a style playlist to see its songs here.",
                                   font=("Segoe UI", 10, "bold"))
        self.res_title.pack(anchor="w")
        ttk.Label(f, text="Select songs that don't fit (Ctrl+click to pick several), "
                          "then click Remove & replace.", style="Hint.TLabel").pack(
            anchor="w", pady=(2, 6))
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("n", "song", "why"), show="headings",
                                 selectmode="extended", height=12)
        for col, text, w, st in (("n", "#", 40, False), ("song", "Song", 300, True),
                                 ("why", "Why it was picked", 280, True)):
            self.tree.heading(col, text=text, anchor="w")
            self.tree.column(col, width=w, stretch=st, anchor="w")
        self.tree.tag_configure("seed", foreground="#6b6478")
        self.tree.tag_configure("sample", foreground="#6b6478")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Delete>", lambda e: self.remove_replace())

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(8, 0))
        self.rr_btn = ttk.Button(btns, text="Remove & replace", style="Big.TButton",
                                 command=self.remove_replace, state="disabled")
        self.rr_btn.pack(side="right")
        self.make_btn = ttk.Button(btns, text="Make this playlist", command=self.make_playlist,
                                   state="disabled")
        self.make_btn.pack(side="right", padx=8)
        self.forget_btn = ttk.Button(btns, text="Let removed songs back in",
                                     command=self.forget_rejects, state="disabled")
        self.forget_btn.pack(side="left")

    def style_key(self, style=None):
        return (style if style is not None else self.st_style.get()).strip().lower()

    def rejects_for(self, style=None):
        return self.saved.setdefault("rejects", {}).get(self.style_key(style), [])

    def show_results(self):
        self.tree.delete(*self.tree.get_children())
        r = self.result
        if not r:
            self.res_title.config(text="Run a style playlist to see its songs here.")
            return self.update_result_buttons()
        picks = {p["uri"]: p for p in r.get("picks", [])}
        for i, item in enumerate(r.get("order", []), 1):
            kind, uri = item.get("kind"), item.get("uri", "")
            if kind == "seed":
                why, label, tag = "your song", item.get("shown", ""), "seed"
            elif kind == "sample":
                why, label, tag = "sampled by your song", "   ↳ " + item.get("shown", ""), "sample"
            else:
                p = picks.get(uri, {})
                bits = []
                if p.get("why_seeds"):
                    bits.append("like " + p["why_seeds"])
                if p.get("why_tags"):
                    bits.append(p["why_tags"])
                why, label, tag = " · ".join(bits), item.get("shown", ""), "pick"
            self.tree.insert("", "end", iid=f"{i}|{kind}|{uri}",
                             values=(i, label, why), tags=(tag,))
        state = ("preview - not in Spotify yet" if r.get("dry_run")
                 else "in your Spotify" if r.get("playlist_url") else "")
        self.res_title.config(text=f'{r.get("style", "")}: {len(r.get("order", []))} songs'
                              + (f"  ({state})" if state else ""))
        self.update_result_buttons()

    def update_result_buttons(self, busy=False):
        r = self.result
        on = lambda c: "normal" if c and not busy else "disabled"
        self.rr_btn.config(state=on(r and r.get("picks")))
        self.make_btn.config(state=on(r and r.get("dry_run")))
        self.forget_btn.config(state=on(r and self.rejects_for(r.get("style", ""))))

    def write_plan(self, slots, rejects, playlist_id=""):
        save_json(PLAN_FILE, {"slots": slots, "reject": rejects,
                              "playlist_id": playlist_id})
        return PLAN_FILE

    def remove_replace(self):
        r = self.result
        if not r or self.proc:
            return
        chosen = [iid.split("|", 2) for iid in self.tree.selection()]
        removed = {uri for _, kind, uri in chosen if kind == "pick"}
        if not removed:
            msg = ("Select the songs that don't fit first."
                   if not chosen else
                   "Your own songs and their samples stay. Select songs the app picked.")
            return messagebox.showinfo("Remove & replace", msg)
        style = r.get("style", "")
        rejects = self.saved.setdefault("rejects", {}).setdefault(self.style_key(style), [])
        for p in r["picks"]:
            if p["uri"] in removed and p["uri"] not in {x.get("uri") for x in rejects}:
                rejects.append({k: p.get(k, "") for k in ("uri", "artist", "title", "shown")})
        save_json(GUI_FILE, self.saved)
        slots = [None if p["uri"] in removed else p for p in r["picks"]]
        plan = self.write_plan(slots, rejects,
                               "" if r.get("dry_run") else r.get("playlist_id", ""))
        vals = dict(self.run_vals, plan=plan, fresh=False,
                    dry_run=bool(r.get("dry_run")))
        self.start(style_command(vals), vals)

    def make_playlist(self):
        r = self.result
        if not r or self.proc:
            return
        plan = self.write_plan(list(r["picks"]), self.rejects_for(r.get("style", "")))
        vals = dict(self.run_vals, plan=plan, dry_run=False)
        self.start(style_command(vals), vals)

    def forget_rejects(self):
        r = self.result
        style = r.get("style", "") if r else self.st_style.get()
        n = len(self.rejects_for(style))
        if n and messagebox.askyesno("Let them back in",
                                     f"Allow the {n} removed song(s) in future "
                                     f'"{style}" mixes again?'):
            self.saved["rejects"].pop(self.style_key(style), None)
            save_json(GUI_FILE, self.saved)
            self.update_result_buttons()

    # --- keys dialog ---
    def keys_dialog(self):
        cfg = load_json(CONFIG_FILE, {})
        d = tk.Toplevel(self)
        d.title("Keys and settings")
        d.transient(self)
        d.grab_set()
        fr = ttk.Frame(d, padding=14)
        fr.pack(fill="both", expand=True)
        fr.columnconfigure(1, weight=1)
        rows = [("spotify_client_id", "Spotify Client ID", "required"),
                ("lastfm_api_key", "Last.fm API key", "required for style playlists"),
                ("genius_token", "Genius token", "optional, finds more samples"),
                ("contact_email", "Your email", "for MusicBrainz")]
        vars_ = {}
        for r, (k, label, hint) in enumerate(rows):
            vars_[k] = tk.StringVar(value=cfg.get(k, ""))
            ttk.Label(fr, text=label).grid(row=r * 2, column=0, sticky="w", pady=(6, 0))
            ttk.Entry(fr, textvariable=vars_[k], width=46,
                      show="" if k == "contact_email" else "•").grid(
                row=r * 2, column=1, sticky="we", pady=(6, 0))
            ttk.Label(fr, text=hint, style="Hint.TLabel").grid(
                row=r * 2 + 1, column=1, sticky="w")
        ttk.Label(fr, text="Spotify app Redirect URI must be  http://127.0.0.1:8888/callback",
                  style="Hint.TLabel").grid(row=9, column=0, columnspan=2, sticky="w", pady=(10, 0))

        def save():
            for k, v in vars_.items():
                val = v.get().strip()
                if val:
                    cfg[k] = val
                else:
                    cfg.pop(k, None)
            save_json(CONFIG_FILE, cfg)
            d.destroy()
            self.set_status("Keys saved.")

        b = ttk.Frame(fr)
        b.grid(row=10, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(b, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(b, text="Save", command=save).pack(side="right", padx=6)

    def keys_ok(self, need_lastfm):
        cfg = load_json(CONFIG_FILE, {})
        missing = []
        if not cfg.get("spotify_client_id"):
            missing.append("Spotify Client ID")
        if need_lastfm and not cfg.get("lastfm_api_key"):
            missing.append("Last.fm API key")
        if missing:
            messagebox.showinfo("Keys needed", "Please add your " + " and ".join(missing)
                                + " first.")
            self.keys_dialog()
            return False
        return True

    # --- running ---
    def remember(self):
        self.saved.update({
            "tab": min(self.tabs.index("current"), 1),
            "st_style": self.st_style.get(), "st_songs": [v.get() for v in self.st_songs],
            "st_from": self.st_from.get(), "st_tags": self.st_tags.get(),
            "st_name": self.st_name.get(), "st_size": self.safe_int(self.st_size, 30),
            "st_max": self.safe_int(self.st_max, 2), "st_dry": self.st_dry.get(),
            "st_spread": self.st_spread.get(), "st_noseeds": self.st_noseeds.get(),
            "st_samples": self.st_samples.get(),
            "sf_playlist": self.sf_playlist.get(), "sf_name": self.sf_name.get(),
            "sf_dry": self.sf_dry.get(), "sf_only": self.sf_only.get(),
            "sf_samples_only": self.sf_samples_only.get()})
        save_json(GUI_FILE, self.saved)

    @staticmethod
    def safe_int(var, default):
        try:
            return max(1, int(var.get()))
        except (tk.TclError, ValueError):
            return default

    def run_style(self, fresh=False):
        style = self.st_style.get().strip()
        songs = [v.get().strip() for v in self.st_songs if v.get().strip()]
        if not style:
            return messagebox.showinfo("Style name", "Give the style a name first.")
        if len(style) > 60 or "style_playlist" in style:
            return messagebox.showinfo("Style name", "The style name should be short, "
                                       "like \"Late Night Trip-Hop\".")
        if not songs and not self.st_from.get().strip():
            return messagebox.showinfo("Songs", "Add at least one song (5 works best), "
                                       "or a playlist link.")
        bad = [s for s in songs if "open.spotify.com" not in s and "spotify:" not in s
               and not re.search(r"\s[-–—]\s", s)]
        if bad:
            return messagebox.showinfo("Songs", "Write each song as \"Artist - Title\" "
                                       "(with spaces around the dash) or paste a Spotify "
                                       "track link.\n\nCheck: " + bad[0])
        if not self.keys_ok(need_lastfm=True):
            return
        self.remember()
        vals = {
            "style": style, "songs": songs, "from_playlist": self.st_from.get(),
            "tags": self.st_tags.get(), "size": self.safe_int(self.st_size, 30),
            "max_per_artist": self.safe_int(self.st_max, 2), "name": self.st_name.get(),
            "spread": self.st_spread.get(), "no_seeds": self.st_noseeds.get(),
            "with_samples": self.st_samples.get(),
            "dry_run": False if fresh else self.st_dry.get(), "fresh": fresh}
        rejects = self.rejects_for(style)
        if rejects:              # songs removed before stay out of this style
            vals["plan"] = self.write_plan([], rejects)
        self.start(style_command(vals), vals)

    def run_samples(self):
        link = self.sf_playlist.get().strip()
        if "playlist" not in link and not re.fullmatch(r"[A-Za-z0-9]{22}", link):
            return messagebox.showinfo("Playlist", "Paste a Spotify playlist link first.")
        if not self.keys_ok(need_lastfm=False):
            return
        self.remember()
        self.start(sample_command({
            "playlist": link, "name": self.sf_name.get(),
            "only_with_samples": self.sf_only.get(),
            "samples_only": self.sf_samples_only.get(), "dry_run": self.sf_dry.get()}))

    def start(self, args, vals=None):
        if self.proc:
            return
        self.clear_log()
        self.style_run = vals is not None
        if vals is not None:
            self.run_vals = vals
        self.picks_path = ""
        self.last_link = ""
        self.link_btn.config(state="disabled")
        self.write("Running...\n\n")
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.proc = subprocess.Popen(
                [python_exe(), "-u"] + args, cwd=HERE, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, creationflags=flags)
        except OSError as e:
            self.proc = None
            self.write(f"Couldn't start Python: {e}\n")
            return
        self.busy(True)
        threading.Thread(target=self.reader, args=(self.proc,), daemon=True).start()

    def reader(self, proc):
        for raw in iter(proc.stdout.readline, b""):
            self.lines.put(raw.decode("utf-8", "replace"))
        proc.wait()
        self.lines.put(None)

    def pump(self):
        try:
            while True:
                line = self.lines.get_nowait()
                if line is None:
                    self.finished()
                    break
                self.write(line)
                if line.startswith("PICKS_FILE: "):
                    self.picks_path = line[len("PICKS_FILE: "):].strip()
                m = re.search(r"https://open\.spotify\.com/playlist/\S+", line)
                if m:
                    self.last_link = m.group(0)
        except queue.Empty:
            pass
        self.after(100, self.pump)

    def finished(self):
        code = self.proc.returncode if self.proc else 0
        self.proc = None
        if self.style_run:                     # a style run: show its songs
            got = load_json(self.picks_path, None) if self.picks_path else None
            if got:
                self.result = got
                self.show_results()
                self.tabs.select(2)
        self.busy(False)
        if "EOFError" in self.log.get("1.0", "end"):
            self.write("\nThe script stopped to ask a question. Check Keys and settings, "
                       "then try again.\n")
        if self.last_link:
            self.link_btn.config(state="normal")
            self.set_status("Done - your playlist is ready.")
        elif code == 0:
            self.set_status("Done. Reports are in your folder (Open folder).")
        else:
            self.set_status("Stopped - see the messages below.")

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.write("\nStopped.\n")

    def busy(self, on):
        for b in (self.st_run, self.st_fresh, self.sf_run):
            b.config(state="disabled" if on else "normal")
        self.update_result_buttons(busy=on)
        self.stop_btn.config(state="normal" if on else "disabled")
        self.set_status("Working... (the first run can take a few minutes)" if on
                        else self.status.cget("text"))

    def set_status(self, text):
        self.status.config(text=text)

    def write(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.config(state="disabled")

    def clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")

    def on_close(self):
        if self.proc:
            if not messagebox.askyesno("Still running", "Stop it and close?"):
                return
            self.proc.terminate()
        self.remember()
        self.destroy()


if __name__ == "__main__":
    missing = [n for n in ("sample_finder.py", "style_playlist.py")
               if not os.path.exists(os.path.join(HERE, n))]
    if missing:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Playlist Tools", "Put this file in the same folder as "
                             + " and ".join(missing) + ".")
        sys.exit(1)
    App().mainloop()
