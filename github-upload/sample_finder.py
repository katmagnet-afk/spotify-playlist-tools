#!/usr/bin/env python3
"""
Sample Finder for Spotify
=========================
Give it a Spotify playlist. For every song it looks up which older songs
were sampled in it, finds those originals on Spotify, and builds a NEW
playlist with each song followed by the songs it sampled:

    Song A
      sampled: Original 1
      sampled: Original 2
    Song B
      sampled: Original 3
    ...

Each song is always followed straight away by everything it samples, in
the original playlist order. If two songs sample the same original, it is
played after each of them.

Where the sample info comes from
  * MusicBrainz  - free, open music database (always used)
  * Genius       - optional, much better coverage for hip-hop/R&B/pop.
                   Needs a free Genius API token (see README).

Usage
  python sample_finder.py "https://open.spotify.com/playlist/XXXXXXXX"
  python sample_finder.py <playlist> --dry-run       # report only
  python sample_finder.py <playlist> --samples-only  # leave out the originals
  python sample_finder.py <playlist> --only-with-samples  # skip songs with none
  python sample_finder.py --setup                    # change your keys

Only uses the Python standard library - nothing extra to install.
"""

from __future__ import annotations

import argparse
import base64
import csv
import difflib
import hashlib
import http.server
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "sample_finder_config.json")
TOKEN_FILE = os.path.join(HERE, ".spotify_token.json")
CACHE_FILE = os.path.join(HERE, ".sample_cache.json")

REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = ("playlist-read-private playlist-read-collaborative "
          "playlist-modify-private playlist-modify-public")
SPOTIFY_API = "https://api.spotify.com/v1"
MB_API = "https://musicbrainz.org/ws/2"
GENIUS_API = "https://api.genius.com"

VERBOSE = False


# ---------------------------------------------------------------------------
# HTTP helper (standard library only)
# ---------------------------------------------------------------------------

class HTTPError(Exception):
    def __init__(self, status, body, url):
        super().__init__(f"HTTP {status} from {url}: {body[:300]}")
        self.status, self.body, self.url = status, body, url


def request(method, url, params=None, headers=None, data=None, form=None,
         retries=4):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    headers = dict(headers or {})
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8") or "{}"
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503) and attempt < retries:
                wait = float(e.headers.get("Retry-After") or 2 ** attempt)
                if VERBOSE:
                    print(f"    (busy, waiting {wait:.0f}s)")
                time.sleep(min(wait, 60))
                continue
            raise HTTPError(e.code, text, url) from None
        except urllib.error.URLError:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise


# ---------------------------------------------------------------------------
# Config, cache
# ---------------------------------------------------------------------------

def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)


def setup_config(existing=None):
    cfg = dict(existing or {})
    print("\n--- Sample Finder setup ---")
    print("1) Spotify Client ID (from developer.spotify.com/dashboard).")
    print(f"   Your app's Redirect URI must be exactly:  {REDIRECT_URI}")
    v = input(f"   Client ID [{cfg.get('spotify_client_id', '')}]: ").strip()
    if v:
        cfg["spotify_client_id"] = v
    print("2) Genius API token (optional, press Enter to skip).")
    v = input(f"   Token [{'saved' if cfg.get('genius_token') else 'none'}]: ").strip()
    if v:
        cfg["genius_token"] = v
    print("3) Your email (MusicBrainz asks apps to include a contact).")
    v = input(f"   Email [{cfg.get('contact_email', '')}]: ").strip()
    if v:
        cfg["contact_email"] = v
    if not cfg.get("spotify_client_id"):
        sys.exit("A Spotify Client ID is required.")
    save_json(CONFIG_FILE, cfg)
    print(f"Saved to {CONFIG_FILE}\n")
    return cfg


# ---------------------------------------------------------------------------
# Spotify (Authorization Code + PKCE, no client secret needed)
# ---------------------------------------------------------------------------

class Spotify:
    def __init__(self, client_id):
        self.client_id = client_id
        self.token = load_json(TOKEN_FILE, {})

    # --- auth ---
    def _save(self, tok):
        tok["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
        if "refresh_token" not in tok and "refresh_token" in self.token:
            tok["refresh_token"] = self.token["refresh_token"]
        self.token = tok
        save_json(TOKEN_FILE, tok)

    def _login(self):
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        result = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get("state", [""])[0] == state:
                    result.update({k: v[0] for k, v in q.items()})
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                msg = ("Logged in! You can close this tab and go back to the "
                       "program." if "code" in result else
                       "Login failed - check the program window.")
                self.wfile.write(f"<h2>{msg}</h2>".encode())

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 8888), Handler)
        url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
            "client_id": self.client_id, "response_type": "code",
            "redirect_uri": REDIRECT_URI, "scope": SCOPES, "state": state,
            "code_challenge_method": "S256", "code_challenge": challenge})
        print("Opening your browser to log in to Spotify...")
        print(f"(If it doesn't open, paste this link into your browser:)\n{url}\n")
        webbrowser.open(url)
        t = threading.Thread(target=server.handle_request, daemon=True)
        t.start()
        t.join(timeout=300)
        server.server_close()
        if "code" not in result:
            sys.exit(f"Spotify login didn't finish: {result.get('error', 'timed out')}")
        tok = request("POST", "https://accounts.spotify.com/api/token", form={
            "grant_type": "authorization_code", "code": result["code"],
            "redirect_uri": REDIRECT_URI, "client_id": self.client_id,
            "code_verifier": verifier})
        self._save(tok)

    def _access_token(self):
        if self.token.get("access_token") and time.time() < self.token.get("expires_at", 0):
            return self.token["access_token"]
        if self.token.get("refresh_token"):
            try:
                tok = request("POST", "https://accounts.spotify.com/api/token", form={
                    "grant_type": "refresh_token", "client_id": self.client_id,
                    "refresh_token": self.token["refresh_token"]})
                self._save(tok)
                return self.token["access_token"]
            except HTTPError:
                pass
        self._login()
        return self.token["access_token"]

    def api(self, method, path, **kw):
        url = path if path.startswith("http") else SPOTIFY_API + path
        headers = {"Authorization": f"Bearer {self._access_token()}"}
        return request(method, url, headers=headers, **kw)

    # --- playlist ---
    @staticmethod
    def playlist_id(text):
        m = re.search(r"playlist[/:]([A-Za-z0-9]{22})", text)
        if m:
            return m.group(1)
        if re.fullmatch(r"[A-Za-z0-9]{22}", text.strip()):
            return text.strip()
        sys.exit("That doesn't look like a Spotify playlist link or ID.")

    def playlist(self, pid):
        meta = self.api("GET", f"/playlists/{pid}")
        try:
            page = self.api("GET", f"/playlists/{pid}/items", params={"limit": 50})
        except HTTPError as e:
            if e.status in (403, 404):
                page = None
            else:
                raise
        if page is None or "items" not in page:
            sys.exit(
                "\nSpotify won't share the songs in this playlist because you "
                "don't own it.\nQuick fix: in the Spotify app, open the playlist "
                "-> (...) -> Add to other playlist -> New playlist.\nThen run "
                "this program on that new playlist.")
        tracks = []
        while page:
            for it in page.get("items", []):
                tr = it.get("item") or it.get("track")
                if tr and tr.get("type", "track") == "track" and tr.get("id"):
                    tracks.append(tr)
            nxt = page.get("next")
            page = self.api("GET", nxt) if nxt else None
        return meta.get("name", "Playlist"), tracks

    def search_track(self, title, artist):
        """Best Spotify match for title/artist, or None."""
        queries = [f'track:"{clean_title(title)}" artist:"{artist}"',
                   f"{clean_title(title)} {artist}"]
        best, best_score = None, 0.0
        for q in queries:
            try:
                res = self.api("GET", "/search",
                               params={"q": q, "type": "track", "limit": 10})
            except HTTPError:
                continue
            for tr in res.get("tracks", {}).get("items", []):
                s = match_score(title, artist, tr["name"],
                                [a["name"] for a in tr.get("artists", [])])
                if s > best_score:
                    best, best_score = tr, s
            if best_score >= 0.9:
                break
        return best if best_score >= 0.72 else None

    def create_playlist(self, name, description, uris):
        pl = self.api("POST", "/me/playlists", data={
            "name": name[:100], "description": description[:300],
            "public": False})
        for i in range(0, len(uris), 100):
            self.api("POST", f"/playlists/{pl['id']}/items",
                     data={"uris": uris[i:i + 100]})
        return pl


# ---------------------------------------------------------------------------
# Matching helpers
# ---------------------------------------------------------------------------

def clean_title(t):
    t = re.sub(r"\s*[\(\[].*?(feat|ft\.|with|remaster|version|edit|mix|live|"
               r"mono|stereo|explicit|clean).*?[\)\]]", "", t, flags=re.I)
    t = re.sub(r"\s+-\s+.*(remaster|version|edit|mix|live|mono|stereo).*$",
               "", t, flags=re.I)
    return t.strip()


def norm(s):
    s = clean_title(s).lower()
    s = s.replace("&", "and")
    s = re.sub(r"^the\s+", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def match_score(want_title, want_artist, got_title, got_artists):
    t = difflib.SequenceMatcher(None, norm(want_title), norm(got_title)).ratio()
    a = max((difflib.SequenceMatcher(None, norm(want_artist), norm(x)).ratio()
             for x in got_artists), default=0)
    return 0.6 * t + 0.4 * a


# ---------------------------------------------------------------------------
# Sample lookup: MusicBrainz + Genius
# ---------------------------------------------------------------------------

class SampleLookup:
    def __init__(self, contact_email="", genius_token=""):
        self.ua = (f"SampleFinder/1.0 ( {contact_email or 'personal-use'} )")
        self.genius_token = genius_token
        self.cache = load_json(CACHE_FILE, {})
        self._last_mb = 0.0

    def save_cache(self):
        save_json(CACHE_FILE, self.cache)

    # --- MusicBrainz (max 1 request per second) ---
    def mb(self, path, params=None):
        wait = 1.1 - (time.time() - self._last_mb)
        if wait > 0:
            time.sleep(wait)
        self._last_mb = time.time()
        p = {"fmt": "json"}
        p.update(params or {})
        return request("GET", MB_API + path, params=p,
                    headers={"User-Agent": self.ua, "Accept": "application/json"})

    def mb_recordings(self, title, artist, isrc):
        ids = []
        if isrc:
            try:
                res = self.mb(f"/isrc/{isrc}")
                ids = [r["id"] for r in res.get("recordings", [])][:4]
            except HTTPError:
                pass
        if not ids:
            q = f'recording:"{clean_title(title)}" AND artist:"{artist}"'
            try:
                res = self.mb("/recording", {"query": q, "limit": 5})
                ids = [r["id"] for r in res.get("recordings", [])
                       if r.get("score", 0) >= 90][:3]
            except HTTPError:
                pass
        return ids

    def mb_artist(self, rec):
        credit = rec.get("artist-credit") or []
        name = "".join(c.get("name", "") + c.get("joinphrase", "")
                       for c in credit).strip()
        if name:
            return name
        try:
            full = self.mb(f"/recording/{rec['id']}", {"inc": "artist-credits"})
            return self.mb_artist(full) if full.get("artist-credit") else ""
        except HTTPError:
            return ""

    def from_musicbrainz(self, title, artist, isrc):
        found = []
        for rid in self.mb_recordings(title, artist, isrc):
            try:
                rec = self.mb(f"/recording/{rid}",
                              {"inc": "recording-rels+artist-credits"})
            except HTTPError:
                continue
            for rel in rec.get("relations", []):
                if (rel.get("type") == "samples material"
                        and rel.get("direction") == "forward"
                        and rel.get("recording")):
                    target = rel["recording"]
                    found.append({"title": target.get("title", ""),
                                  "artist": self.mb_artist(target),
                                  "source": "MusicBrainz"})
        return found

    # --- Genius ---
    def genius(self, path, params=None):
        return request("GET", GENIUS_API + path, params=params,
                    headers={"Authorization": f"Bearer {self.genius_token}",
                             "User-Agent": self.ua})

    def from_genius(self, title, artist):
        if not self.genius_token:
            return []
        try:
            res = self.genius("/search", {"q": f"{clean_title(title)} {artist}"})
        except HTTPError as e:
            if e.status == 401:
                print("    Genius token was rejected - run --setup to fix it.")
                self.genius_token = ""
            return []
        best, best_score = None, 0.0
        for hit in res.get("response", {}).get("hits", []):
            r = hit.get("result", {})
            s = match_score(title, artist, r.get("title", ""),
                            [r.get("primary_artist", {}).get("name", "")])
            if s > best_score:
                best, best_score = r, s
        if not best or best_score < 0.7:
            return []
        try:
            song = self.genius(f"/songs/{best['id']}",
                               {"text_format": "plain"})["response"]["song"]
        except (HTTPError, KeyError):
            return []
        found = []
        for rel in song.get("song_relationships", []):
            if rel.get("relationship_type") == "samples" or rel.get("type") == "samples":
                for s in rel.get("songs", []):
                    found.append({"title": s.get("title", ""),
                                  "artist": s.get("primary_artist", {}).get("name", ""),
                                  "source": "Genius"})
        return found

    def samples_for(self, title, artist, isrc=""):
        key = f"{norm(artist)}|{norm(title)}"
        if key in self.cache:
            return self.cache[key]
        found = self.from_genius(title, artist) + self.from_musicbrainz(title, artist, isrc)
        # merge duplicates from both sources
        merged = {}
        for s in found:
            if not s["title"]:
                continue
            k = f"{norm(s['artist'])}|{norm(s['title'])}"
            if k in merged:
                if s["source"] not in merged[k]["source"]:
                    merged[k]["source"] += " + " + s["source"]
            else:
                merged[k] = dict(s)
        result = list(merged.values())
        self.cache[key] = result
        return result


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------

def run(playlist_text, dry_run=False, samples_only=False, name=None,
        report_dir=HERE, only_with_samples=False):
    cfg = load_json(CONFIG_FILE, {})
    if not cfg.get("spotify_client_id"):
        cfg = setup_config(cfg)
    sp = Spotify(cfg["spotify_client_id"])
    look = SampleLookup(cfg.get("contact_email", ""), cfg.get("genius_token", ""))
    if not look.genius_token:
        print("Tip: add a free Genius token (--setup) to find many more samples.\n")

    pid = Spotify.playlist_id(playlist_text)
    pl_name, tracks = sp.playlist(pid)
    print(f'Playlist "{pl_name}": {len(tracks)} songs\n')

    # Each song becomes one "group": the song first, then every song it
    # samples. Groups are kept in the original playlist order and are never
    # broken up, so a track can appear twice if two songs share a sample.
    groups, rows = [], []

    try:
        for n, tr in enumerate(tracks, 1):
            title = tr["name"]
            artist = tr["artists"][0]["name"] if tr.get("artists") else ""
            isrc = (tr.get("external_ids") or {}).get("isrc", "")
            print(f"[{n}/{len(tracks)}] {artist} - {title}")
            group = {"song": (tr["uri"], f"{artist} - {title}"), "samples": []}
            samples = look.samples_for(title, artist, isrc)
            if not samples:
                print("    no samples found")
                rows.append([artist, title, "", "", "", "", ""])
            for s in samples:
                match = sp.search_track(s["title"], s["artist"])
                if match and match["uri"] == tr["uri"]:
                    match = None              # search found the song itself
                if match:
                    shown = f"{match['artists'][0]['name']} - {match['name']}"
                    if match["uri"] not in (u for u, _ in group["samples"]):
                        group["samples"].append((match["uri"], shown))
                    link = match["external_urls"]["spotify"]
                    print(f"    sampled: {s['artist']} - {s['title']}  ->  on Spotify")
                else:
                    link, shown = "", ""
                    print(f"    sampled: {s['artist']} - {s['title']}  (not on Spotify)")
                rows.append([artist, title, s["artist"], s["title"], s["source"],
                             shown, link])
            groups.append(group)
    finally:
        look.save_cache()

    # Build the final order: song, its samples, next song, its samples, ...
    order = []        # (uri, label, is_sample)
    for g in groups:
        if only_with_samples and not g["samples"]:
            continue
        if not samples_only:
            order.append((*g["song"], False))
        for uri, label in g["samples"]:
            order.append((uri, label, True))
    uris = [u for u, _, _ in order]

    # report
    safe = re.sub(r"[^\w\- ]+", "", pl_name).strip() or "playlist"
    report = os.path.join(report_dir, f"{safe} - samples.csv")
    with open(report, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Song artist", "Song", "Sampled artist", "Sampled song",
                    "Found by", "Spotify match", "Spotify link"])
        w.writerows(rows)

    order_file = os.path.join(report_dir, f"{safe} - playlist order.txt")
    with open(order_file, "w", encoding="utf-8") as f:
        for i, (_, label, is_sample) in enumerate(order, 1):
            f.write(f"{i:>3}. {'      sampled: ' if is_sample else ''}{label}\n")
    print("\nNew playlist order:")
    for i, (_, label, is_sample) in enumerate(order, 1):
        print(f"{i:>4}. {'      sampled: ' if is_sample else ''}{label}")

    n_samples = sum(1 for r in rows if r[3])
    n_found = sum(1 for r in rows if r[6])
    print(f"\nFound {n_samples} samples, {n_found} of them on Spotify.")
    print(f"Report saved: {report}")
    print(f"Order saved:  {order_file}")

    if dry_run:
        print("Dry run - no playlist created.")
        return
    if not uris:
        print("Nothing to add, so no playlist was created.")
        return
    new_name = name or f"{pl_name} + Original Samples"
    new = sp.create_playlist(
        new_name, f'Songs from "{pl_name}" with the original songs they sample. '
                  "Made with Sample Finder.", uris)
    print(f'\nCreated playlist "{new_name}" with {len(uris)} songs:')
    print(new.get("external_urls", {}).get("spotify", ""))


def main(argv=None):
    global VERBOSE
    ap = argparse.ArgumentParser(description="Find the original songs sampled "
                                 "in a Spotify playlist and make a new playlist.")
    ap.add_argument("playlist", nargs="?", help="Spotify playlist link, URI or ID")
    ap.add_argument("--dry-run", action="store_true",
                    help="only make the report, don't create a playlist")
    ap.add_argument("--samples-only", action="store_true",
                    help="new playlist has only the sampled originals")
    ap.add_argument("--only-with-samples", action="store_true",
                    help="leave out songs where no samples were found")
    ap.add_argument("--name", help="name for the new playlist")
    ap.add_argument("--setup", action="store_true", help="enter or change your keys")
    ap.add_argument("--clear-cache", action="store_true",
                    help="forget saved sample lookups")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    VERBOSE = args.verbose

    if args.clear_cache and os.path.exists(CACHE_FILE):
        os.remove(CACHE_FILE)
        print("Cache cleared.")
    if args.setup:
        setup_config(load_json(CONFIG_FILE, {}))
        if not args.playlist:
            return
    if not args.playlist:
        args.playlist = input("Paste your Spotify playlist link: ").strip()
    run(args.playlist, args.dry_run, args.samples_only, args.name,
        only_with_samples=args.only_with_samples)


if __name__ == "__main__":
    main()
