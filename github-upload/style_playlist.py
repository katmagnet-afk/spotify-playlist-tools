#!/usr/bin/env python3
"""
Style Playlist Maker for Spotify
================================
Companion to sample_finder.py. Give it a style name and about 5 songs that
capture the feel ("seed" songs). It finds songs that listeners connect with
those seeds, leans toward the style's tags, and builds a new Spotify
playlist: your seeds first, then the best matches.

    python style_playlist.py --style "Late Night Trip-Hop" \
        "Massive Attack - Teardrop" "Portishead - Glory Box" \
        "Sneaker Pimps - 6 Underground" "Morcheeba - The Sea" \
        "https://open.spotify.com/track/XXXXXXXXXXXXXXXXXXXXXX"

Where the "similar songs" come from
  * Last.fm  - free API key needed (see README). Spotify no longer lets new
               apps use its own recommendations, so Last.fm's listening data
               does that job here.
  * Spotify  - only used to find each song and to make the playlist.

Seed songs can be
  * "Artist - Title"
  * a Spotify track link
  * --seeds-file songs.txt     (one song per line)
  * --from-playlist <link>     (every song in a playlist you own)
  * nothing: the program asks you for them.

Options
  --size 30              how many songs to add besides the seeds (default 30)
  --tags "trip-hop, downtempo"   steer the style yourself (otherwise guessed
                         from the seeds and the style name)
  --max-per-artist 2     keep any one artist from taking over (default 2)
  --spread               mix the seeds through the playlist instead of first
  --no-seeds             leave the seed songs out of the new playlist
  --with-samples         after each seed, add the original songs it samples
                         (uses sample_finder's lookup)
  --plan plan.json       used by the Playlist Tools app to remove and replace
                         songs (keep / fill gaps / leave out / update playlist)
  --fresh                a different mix each run (shuffles the strong matches;
                         the playlist name gets the date and time)
  --dry-run              report only, don't create a playlist
  --setup                enter or change your keys

Put this file in the same folder as sample_finder.py. Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import re
import sys
import time

try:
    from sample_finder import (HERE, CONFIG_FILE, HTTPError, Spotify,
                               SampleLookup, load_json, save_json,
                               setup_config, request, norm, clean_title)
except ImportError:
    sys.exit("Put style_playlist.py in the same folder as sample_finder.py.")

LASTFM_API = "https://ws.audioscrobbler.com/2.0/"
STYLE_CACHE = os.path.join(HERE, ".style_cache.json")

# Tags that say how people feel about a song, not what it sounds like.
JUNK_TAGS = {
    "seen live", "favorites", "favourites", "favorite", "favourite",
    "favorite songs", "favourite songs", "my favorite", "love", "loved",
    "love it", "awesome", "amazing", "beautiful", "cool", "good", "great",
    "albums i own", "spotify", "check out", "under 2000 listeners",
    "female vocalists", "male vocalists", "female vocalist", "male vocalist",
    "british", "american", "uk", "usa", "all", "music", "songs", "best",
    "catchy", "fun", "epic", "sexy", "classic", "single", "cover",
}


# ---------------------------------------------------------------------------
# Last.fm
# ---------------------------------------------------------------------------

class LastFM:
    def __init__(self, api_key):
        self.key = api_key
        self.cache = load_json(STYLE_CACHE, {})
        self._last = 0.0

    def save_cache(self):
        save_json(STYLE_CACHE, self.cache)

    def call(self, method, **params):
        ck = method + "|" + "|".join(f"{k}={v}" for k, v in sorted(params.items()))
        if ck in self.cache:
            return self.cache[ck]
        wait = 0.25 - (time.time() - self._last)      # stay well under limits
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()
        p = {"method": method, "api_key": self.key, "format": "json"}
        p.update(params)
        try:
            res = request("GET", LASTFM_API, params=p,
                          headers={"User-Agent": "StylePlaylist/1.0"})
        except HTTPError as e:
            if e.status in (401, 403) or '"error":10' in e.body.replace(" ", ""):
                sys.exit("Last.fm rejected the API key - run with --setup to fix it.")
            res = {}
        if res.get("error") in (10, 26):
            sys.exit("Last.fm rejected the API key - run with --setup to fix it.")
        if "error" in res:
            res = {}
        self.cache[ck] = res
        return res

    def similar_tracks(self, artist, title, limit=80):
        res = self.call("track.getSimilar", artist=artist,
                        track=clean_title(title), autocorrect=1, limit=limit)
        out = []
        for t in as_list((res.get("similartracks") or {}).get("track")):
            out.append({"artist": (t.get("artist") or {}).get("name", ""),
                        "title": t.get("name", ""),
                        "match": safe_float(t.get("match"))})
        return out

    def track_tags(self, artist, title):
        res = self.call("track.getTopTags", artist=artist,
                        track=clean_title(title), autocorrect=1)
        tags = as_list((res.get("toptags") or {}).get("tag"))
        if len(tags) < 3:            # little-known song: use the artist's tags
            res = self.call("artist.getTopTags", artist=artist, autocorrect=1)
            tags = as_list((res.get("toptags") or {}).get("tag"))
        return [(t.get("name", "").lower().strip(), safe_float(t.get("count")))
                for t in tags if t.get("name")]

    def tag_top_tracks(self, tag, limit=100):
        res = self.call("tag.getTopTracks", tag=tag, limit=limit)
        return [{"artist": (t.get("artist") or {}).get("name", ""),
                 "title": t.get("name", "")}
                for t in as_list((res.get("tracks") or {}).get("track"))]


def as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def safe_float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def key_of(artist, title):
    return f"{norm(artist)}|{norm(title)}"


# ---------------------------------------------------------------------------
# Seeds
# ---------------------------------------------------------------------------

def parse_seed(sp, text):
    """Turn 'Artist - Title' or a Spotify track link into a Spotify track."""
    text = text.strip()
    if not text or text.startswith("#"):
        return None
    m = re.search(r"track[/:]([A-Za-z0-9]{22})", text)
    if m:
        try:
            return sp.api("GET", f"/tracks/{m.group(1)}")
        except HTTPError:
            print(f"  Couldn't open that Spotify link: {text}")
            return None
    for sep in (" - ", " – ", " — "):
        if sep in text:
            artist, title = text.split(sep, 1)
            tr = sp.search_track(title.strip(), artist.strip())
            if not tr:
                print(f"  Not found on Spotify: {text}")
            return tr
    print(f'  Skipped "{text}" - write it as "Artist - Title" or paste a Spotify link.')
    return None


def ask_for_seeds():
    print('Enter about 5 songs that capture the feel, one per line, as\n'
          '"Artist - Title" or a Spotify track link. Empty line when done.')
    lines = []
    while True:
        v = input(f"  Song {len(lines) + 1}: ").strip()
        if not v:
            if lines:
                break
            continue
        lines.append(v)
    return lines


def guess_style_tags(lfm, seeds, style, extra_tags):
    """Tags shared by the seeds, plus the style name if Last.fm knows it."""
    if extra_tags:
        return extra_tags
    seed_artists = {norm(s["artist"]) for s in seeds}
    weight, hits = {}, {}
    for s in seeds:
        for tag, count in lfm.track_tags(s["artist"], s["title"])[:15]:
            if tag in JUNK_TAGS or norm(tag) in seed_artists or len(tag) > 30:
                continue
            weight[tag] = weight.get(tag, 0) + (count or 1)
            hits[tag] = hits.get(tag, 0) + 1
    need = 2 if len(seeds) >= 3 else 1
    shared = sorted((t for t in weight if hits[t] >= need),
                    key=lambda t: (hits[t], weight[t]), reverse=True)
    tags = shared[:4]
    if style:
        st = style.lower().strip()
        if st not in tags and len(lfm.tag_top_tracks(st, limit=30)) >= 20:
            tags.insert(0, st)
    return tags[:5]


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------

def setup_lastfm(cfg):
    print("\n--- Last.fm key ---")
    print("Get a free API key at https://www.last.fm/api/account/create")
    print("(any app name works; leave callback URL blank).")
    v = input(f"   API key [{'saved' if cfg.get('lastfm_api_key') else 'none'}]: ").strip()
    if v:
        cfg["lastfm_api_key"] = v
    if not cfg.get("lastfm_api_key"):
        sys.exit("A Last.fm API key is required for style playlists.")
    save_json(CONFIG_FILE, cfg)
    print("Saved.\n")
    return cfg


def spread(seeds, picks):
    """Place seeds evenly through the picks."""
    if not picks:
        return list(seeds)
    out, step = [], max(1, len(picks) // max(1, len(seeds)))
    pi = 0
    for s in seeds:
        out.append(s)
        out.extend(picks[pi:pi + step])
        pi += step
    out.extend(picks[pi:])
    return out


def run(args):
    cfg = load_json(CONFIG_FILE, {})
    if not cfg.get("spotify_client_id"):
        cfg = setup_config(cfg)
    if args.setup or not cfg.get("lastfm_api_key"):
        cfg = setup_lastfm(cfg)
    sp = Spotify(cfg["spotify_client_id"])
    lfm = LastFM(cfg["lastfm_api_key"])

    style = args.style or input("Style name for the playlist: ").strip() or "My Style"

    # --- seeds ---
    seed_tracks = []
    if args.from_playlist:
        _, seed_tracks = sp.playlist(Spotify.playlist_id(args.from_playlist))
    else:
        lines = list(args.songs)
        if args.seeds_file:
            with open(args.seeds_file, encoding="utf-8-sig") as f:
                lines += f.read().splitlines()
        if not lines:
            lines = ask_for_seeds()
        print("\nFinding your seed songs on Spotify...")
        for line in lines:
            tr = parse_seed(sp, line)
            if tr and tr["uri"] not in {t["uri"] for t in seed_tracks}:
                seed_tracks.append(tr)
    if not seed_tracks:
        sys.exit("None of the seed songs could be found, so there's nothing to go on.")

    seeds = [{"artist": t["artists"][0]["name"] if t.get("artists") else "",
              "title": t["name"], "uri": t["uri"],
              "link": t.get("external_urls", {}).get("spotify", ""),
              "isrc": (t.get("external_ids") or {}).get("isrc", "")}
             for t in seed_tracks]
    print(f'\nStyle: "{style}"  -  seeds:')
    for s in seeds:
        print(f"  * {s['artist']} - {s['title']}")
    if len(seeds) < 3:
        print("  (Tip: 4-6 seeds give a much clearer picture of the feel.)")

    # --- a plan from the app: songs to keep, gaps to fill, songs to leave out ---
    plan = load_json(args.plan, {}) if args.plan else {}
    slots = [p if isinstance(p, dict) and p.get("uri") else None
             for p in plan.get("slots", [])]
    kept = [p for p in slots if p]
    rejects = [r for r in plan.get("reject", []) if isinstance(r, dict)]
    reject_uris = {r["uri"] for r in rejects if r.get("uri")}
    reject_keys = {key_of(r.get("artist", ""), r.get("title", "")) for r in rejects
                   if r.get("title")}
    playlist_id = plan.get("playlist_id") or ""
    if rejects:
        print(f"Leaving out {len(rejects)} song(s) you removed before.")

    try:
        # --- style tags ---
        extra = [t.strip().lower() for t in (args.tags or "").split(",") if t.strip()]
        tags = guess_style_tags(lfm, seeds, style, extra)
        print("\nStyle tags: " + (", ".join(tags) if tags else "(none found - "
              "using listening data only)"))

        # --- gather and score candidates ---
        skip_keys = ({key_of(s["artist"], s["title"]) for s in seeds} | reject_keys
                     | {key_of(p.get("artist", ""), p.get("title", "")) for p in kept})
        cands = {}

        def cand(artist, title):
            k = key_of(artist, title)
            if k in skip_keys or not norm(title) or not norm(artist):
                return None
            if k not in cands:
                cands[k] = {"artist": artist, "title": title, "sim": 0.0,
                            "tag": 0.0, "seeds": set(), "tags": set()}
            return cands[k]

        print("\nAsking Last.fm what listeners pair with each seed...")
        for i, s in enumerate(seeds):
            sims = lfm.similar_tracks(s["artist"], s["title"])
            print(f"  {s['artist']} - {s['title']}: {len(sims)} similar songs")
            for t in sims:
                c = cand(t["artist"], t["title"])
                if c:
                    c["sim"] += t["match"]
                    c["seeds"].add(i)

        for tag in tags:
            top = lfm.tag_top_tracks(tag)
            for rank, t in enumerate(top):
                c = cand(t["artist"], t["title"])
                if c and tag not in c["tags"]:
                    c["tag"] += 0.3 * (1 - rank / max(len(top), 1))
                    c["tags"].add(tag)
    finally:
        lfm.save_cache()

    def score(c):
        # Songs that several seeds point to count for much more; style tags
        # add a nudge, and also let in songs the seeds alone didn't reach.
        return c["sim"] * (1 + 0.5 * max(len(c["seeds"]) - 1, 0)) + c["tag"]

    ranked = sorted(cands.values(), key=score, reverse=True)
    if not ranked:
        sys.exit("Last.fm had nothing for these seeds. Try better-known songs "
                 "or add --tags.")
    if args.fresh:
        # A different mix each time: draw from the strongest matches, with
        # better matches still more likely to be picked.
        pool = ranked[:max(args.size * 5, 60)]
        pool.sort(key=lambda c: random.random() ** (1 / max(score(c), 1e-6)),
                  reverse=True)
        ranked = pool + ranked[len(pool):]

    # --- find on Spotify, keeping artists varied ---
    need = slots.count(None) + max(0, args.size - len(slots))
    if kept:
        print(f"\nKeeping {len(kept)} songs and finding {need} replacement(s)...")
    else:
        print(f"\nPicking {need} songs and finding them on Spotify...")
    per_artist = {}
    if not args.no_seeds:
        for s in seeds:
            a = norm(s["artist"])
            per_artist[a] = per_artist.get(a, 0) + 1
    for p in kept:
        a = norm(p.get("artist", ""))
        per_artist[a] = per_artist.get(a, 0) + 1
    new_picks = []
    seen_uris = {s["uri"] for s in seeds} | {p["uri"] for p in kept} | reject_uris
    tries = 0
    for c in ranked:
        if len(new_picks) >= need or tries >= max(need * 4, 20):
            break
        a = norm(c["artist"])
        if per_artist.get(a, 0) >= args.max_per_artist:
            continue
        tries += 1
        tr = sp.search_track(c["title"], c["artist"])
        if not tr or tr["uri"] in seen_uris:
            continue
        seen_uris.add(tr["uri"])
        per_artist[a] = per_artist.get(a, 0) + 1
        new_picks.append({
            "uri": tr["uri"], "artist": c["artist"], "title": c["title"],
            "score": round(score(c), 2),
            "shown": f"{tr['artists'][0]['name']} - {tr['name']}",
            "link": tr.get("external_urls", {}).get("spotify", ""),
            "why_seeds": "; ".join(seeds[i]["title"] for i in sorted(c["seeds"])),
            "why_tags": "; ".join(sorted(c["tags"]))})
        print(f"  + {new_picks[-1]['shown']}")
    if len(new_picks) < need:
        print(f"  (Found {len(new_picks)} of {need} - try fewer removals, more seed "
              "songs, or different tags.)")
    fill = iter(new_picks)
    picks = []
    for p in slots:                      # replacements go where removed songs were
        p = p or next(fill, None)
        if p:
            picks.append(p)
    picks.extend(fill)

    # --- optional: originals sampled by each seed ---
    sample_after = {}
    if args.with_samples:
        print("\nLooking up samples in the seed songs...")
        look = SampleLookup(cfg.get("contact_email", ""), cfg.get("genius_token", ""))
        try:
            for s in seeds:
                for smp in look.samples_for(s["title"], s["artist"], s["isrc"]):
                    tr = sp.search_track(smp["title"], smp["artist"])
                    if tr and tr["uri"] not in seen_uris:
                        seen_uris.add(tr["uri"])
                        sample_after.setdefault(s["uri"], []).append(
                            (tr["uri"], f"{tr['artists'][0]['name']} - {tr['name']}"))
                        print(f"  {s['title']} sampled: {sample_after[s['uri']][-1][1]}")
        finally:
            look.save_cache()

    # --- build order: (uri, label, kind) ---
    seed_items = []
    if not args.no_seeds:
        for s in seeds:
            seed_items.append([(s["uri"], f"{s['artist']} - {s['title']}", "seed")]
                              + [(u, l, "sample") for u, l in sample_after.get(s["uri"], [])])
    else:
        for s in seeds:
            if sample_after.get(s["uri"]):
                seed_items.append([(u, l, "sample") for u, l in sample_after[s["uri"]]])
    pick_items = [[(p["uri"], p["shown"], "pick")] for p in picks]
    blocks = spread(seed_items, pick_items) if args.spread else seed_items + pick_items
    order = [item for block in blocks for item in block]

    # --- reports ---
    safe = re.sub(r"[^\w\- ]+", "", style).strip() or "style"
    report = os.path.join(HERE, f"{safe} - style picks.csv")
    with open(report, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Role", "Artist", "Song", "Score", "Similar to seeds",
                    "Style tags", "Spotify link"])
        for s in seeds:
            w.writerow(["Seed", s["artist"], s["title"], "", "", "", s["link"]])
        for p in picks:
            w.writerow(["Pick", p.get("artist", ""), p.get("title", ""),
                        f"{safe_float(p.get('score')):.2f}", p.get("why_seeds", ""),
                        p.get("why_tags", ""), p.get("link", "")])
    order_file = os.path.join(HERE, f"{safe} - playlist order.txt")
    label = {"seed": "[seed] ", "sample": "      sampled: ", "pick": ""}
    with open(order_file, "w", encoding="utf-8") as f:
        for i, (_, l, kind) in enumerate(order, 1):
            f.write(f"{i:>3}. {label[kind]}{l}\n")

    print(f"\nPlaylist order ({len(order)} songs) saved: {order_file}")
    print(f"Report saved: {report}")

    # Results for the Playlist Tools app (and anyone curious).
    result = {"style": style, "dry_run": bool(args.dry_run),
              "playlist_id": "", "playlist_url": "",
              "seeds": [{"uri": s["uri"], "shown": f"{s['artist']} - {s['title']}"}
                        for s in seeds],
              "picks": picks,
              "order": [{"uri": u, "shown": l, "kind": k} for u, l, k in order]}

    def finish():
        path = os.path.join(HERE, f"{safe} - picks.json")
        save_json(path, result)
        print(f"PICKS_FILE: {path}")

    if args.dry_run:
        print("Dry run - no playlist created.")
        return finish()
    if not order:
        print("Nothing to add, so no playlist was created.")
        return finish()
    uris = [u for u, _, _ in order]
    if playlist_id:
        try:
            replace_items(sp, playlist_id, uris)
            url = f"https://open.spotify.com/playlist/{playlist_id}"
            print(f"\nUpdated your playlist - it now has {len(uris)} songs:")
            print(url)
            result.update(playlist_id=playlist_id, playlist_url=url)
            return finish()
        except HTTPError as e:
            print(f"\nCouldn't update the playlist (Spotify said {e.status}), "
                  "so making a new one instead.")
    name = args.name or style
    if args.fresh and not args.name:
        name = f"{style} · {time.strftime('%b %d, %I:%M %p').replace(' 0', ' ')}"
    desc = (f"{style}: built from {len(seeds)} seed songs"
            + (f" and the tags {', '.join(tags[:3])}" if tags else "")
            + ". Made with Style Playlist.")
    new = sp.create_playlist(name, desc, uris)
    url = new.get("external_urls", {}).get("spotify", "")
    print(f'\nCreated playlist "{name}" with {len(order)} songs:')
    print(url)
    result.update(playlist_id=new.get("id", ""), playlist_url=url)
    finish()


def replace_items(sp, pid, uris):
    """Swap the songs in an existing playlist for this new list."""
    sp.api("PUT", f"/playlists/{pid}/items", data={"uris": uris[:100]})
    for i in range(100, len(uris), 100):
        sp.api("POST", f"/playlists/{pid}/items", data={"uris": uris[i:i + 100]})


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Make a Spotify playlist in a style, from ~5 songs that "
                    "capture the feel.")
    ap.add_argument("songs", nargs="*",
                    help='seed songs: "Artist - Title" or Spotify track links')
    ap.add_argument("--style", help="style name (also the playlist name)")
    ap.add_argument("--tags", help="comma-separated Last.fm tags to steer the style")
    ap.add_argument("--seeds-file", help="text file with one seed song per line")
    ap.add_argument("--from-playlist", help="use every song in this playlist as a seed")
    ap.add_argument("--size", type=int, default=30,
                    help="songs to add besides the seeds (default 30)")
    ap.add_argument("--max-per-artist", type=int, default=2)
    ap.add_argument("--spread", action="store_true",
                    help="mix the seeds through the playlist")
    ap.add_argument("--no-seeds", action="store_true",
                    help="leave the seeds out of the new playlist")
    ap.add_argument("--with-samples", action="store_true",
                    help="add the originals each seed samples, right after it")
    ap.add_argument("--fresh", action="store_true",
                    help="shuffle the strong matches for a different mix each run")
    ap.add_argument("--name", help="playlist name (default: the style name)")
    ap.add_argument("--plan", help="JSON from Playlist Tools: songs to keep, gaps "
                    "to fill, songs to leave out, playlist to update")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--setup", action="store_true", help="enter or change your keys")
    ap.add_argument("--clear-cache", action="store_true",
                    help="forget saved Last.fm lookups")
    args = ap.parse_args(argv)
    if args.clear_cache and os.path.exists(STYLE_CACHE):
        os.remove(STYLE_CACHE)
        print("Cache cleared.")
    if args.size < 1 or args.max_per_artist < 1:
        ap.error("--size and --max-per-artist must be at least 1")
    run(args)


if __name__ == "__main__":
    main()
