# Spotify Playlist Tools

Two small Python tools for building Spotify playlists, plus a desktop window that runs both:

- **Style Playlist** — give it a style name and about five songs that capture the feel. It finds songs listeners connect with those five, leans toward the style, and builds a new playlist. Songs that don't fit can be removed and replaced with the next-best matches.
- **Sample Finder** — give it a playlist. It finds the original songs each track samples and builds a new playlist with every song followed by its originals.
- **Playlist Tools** — a simple window with boxes and checkboxes for both, so you never need the command line.

![Playlist Tools window](screenshot.png)

Everything uses Python's built-in libraries, so there is nothing to `pip install`.

---

## How it works

**Style Playlist**
1. Finds your seed songs on Spotify.
2. Asks [Last.fm](https://www.last.fm/api) which songs listeners pair with each seed (`track.getSimilar`). Spotify no longer offers its recommendations feature to new apps, so Last.fm's listening data does this job.
3. Works out the style from tags the seeds share (`track.getTopTags`) and boosts songs that carry them (`tag.getTopTracks`).
4. Scores each candidate. Songs that several seeds point to count for much more, and no artist can take over the playlist.
5. Finds the winners on Spotify and creates the playlist (or updates it in place after you remove songs).

**Sample Finder**
1. Reads your playlist from Spotify.
2. Looks up sample credits for every song on [MusicBrainz](https://musicbrainz.org/) and, optionally, [Genius](https://genius.com/).
3. Finds each original on Spotify and builds the new playlist in order: song, its samples, next song, its samples…

**Technical notes**
- Spotify login uses the OAuth Authorization Code flow with PKCE, so no client secret is stored. The token refreshes itself.
- Network calls retry with backoff on rate limits and server errors, and respect MusicBrainz's one-request-per-second rule.
- Lookups are cached locally so re-runs are fast.
- The window app is built with Tkinter and runs each script in the background, streaming its progress into the window.

---

## Setup (about 10 minutes)

You need **Python 3** (from [python.org](https://www.python.org/downloads/); tick "Add python.exe to PATH" when installing) and these keys:

### 1. Spotify app key (required)
Spotify requires a **Premium** account for personal developer apps.

1. Go to <https://developer.spotify.com/dashboard> and log in.
2. Click **Create app**.
   - App name: any name works
   - Redirect URI: **`http://127.0.0.1:8888/callback`** (type it exactly, then click Add)
   - Under "Which API/SDKs", tick **Web API**
3. Save, open the app's **Settings**, and copy the **Client ID**. You don't need the Client Secret.

### 2. Last.fm API key (required for Style Playlist)
Get a free key at <https://www.last.fm/api/account/create>. Any app name works; leave the callback URL blank.

### 3. Genius token (optional, recommended for Sample Finder)
Genius has far more sample credits than MusicBrainz, especially for hip-hop, R&B and pop.

1. Go to <https://genius.com/api-clients> and sign in or create a free account.
2. Click **New API Client**. Any name works; for the website URL, `http://127.0.0.1` is fine.
3. Click **Generate Access Token** and copy it.

### 4. Enter your keys
Double-click **Start Playlist Tools.bat** and click **Keys and settings**, or run:
```
py sample_finder.py --setup
```
Keys are saved to `sample_finder_config.json` next to the scripts. That file is listed in `.gitignore` so it never gets shared.

---

## Use the window app (easiest)

Double-click **Start Playlist Tools.bat**.

- **Style playlist tab:** type a style name and up to 5 songs (`Artist - Title` or a Spotify track link), tick the options you want, then click **Find songs** to preview or **New mix now** to create a playlist straight away. Each New mix is different. **Start over** clears everything.
- **Results tab:** lists the songs and why each was picked. Select any that don't fit and click **Remove & replace**. They are swapped for the next-best matches in the same spots, and kept out of that style's future mixes.
- **Sample finder tab:** paste a playlist link and click **Find samples**.

The first run opens your browser so you can approve access to Spotify. After that it stays logged in.

## Or use the command line

```
py style_playlist.py --style "Late Night Trip-Hop" "Massive Attack - Teardrop" "Portishead - Glory Box" "Morcheeba - The Sea"
py sample_finder.py "https://open.spotify.com/playlist/YOUR_PLAYLIST_ID"
```
(`python` works in place of `py` if that's how Python is set up on your computer.)

**Style Playlist options**

| Option | What it does |
|---|---|
| `--style "Name"` | Style name; also the playlist name |
| `--tags "a, b"` | Steer the style with Last.fm tags instead of letting the script guess |
| `--size 30` | Songs to add besides your seeds (default 30) |
| `--max-per-artist 2` | Most songs any one artist can have (default 2) |
| `--spread` | Mix your seed songs through the playlist instead of first |
| `--no-seeds` | Leave your seed songs out of the playlist |
| `--with-samples` | After each seed, add the original songs it samples |
| `--fresh` | A different mix each run; the playlist name gets the date and time |
| `--seeds-file songs.txt` | Read seed songs from a file, one per line |
| `--from-playlist <link>` | Use every song in a playlist you own as a seed |
| `--name "Title"` | Playlist name, if different from the style |
| `--dry-run` | Preview only: make the reports, not the playlist |

**Sample Finder options**

| Option | What it does |
|---|---|
| `--dry-run` | Only make the report; no playlist is created |
| `--samples-only` | The new playlist has only the original sampled songs |
| `--only-with-samples` | Leave out songs where no samples were found |
| `--name "My Crate"` | Name the new playlist |
| `--setup` | Change your keys |
| `--clear-cache` | Forget saved lookups |

Both tools save a `.csv` report and a `playlist order.txt` next to the scripts.

## Good to know

- **Playlists must be yours.** Spotify only lets personal apps read playlists you own or collaborate on. To use someone else's, open it in Spotify, click **⋯ → Add to other playlist → New playlist**, and use the copy.
- **Speed:** MusicBrainz allows one lookup per second, so a 50-song playlist takes a few minutes in Sample Finder.
- **Coverage:** sample credits and listening data come from volunteers and listeners, so obscure songs may have little to go on. For Style Playlist, better-known seed songs or `--tags` help.
- New playlists are private. You can make them public in Spotify.
- `INVALID_CLIENT: Invalid redirect URI` means the redirect URI in your Spotify app settings doesn't exactly match `http://127.0.0.1:8888/callback`.

## Files

| File | What it is |
|---|---|
| `playlist_tools.pyw` | The window app |
| `Start Playlist Tools.bat` | Double-click launcher for the window app (Windows) |
| `style_playlist.py` | Style Playlist |
| `sample_finder.py` | Sample Finder (Style Playlist reuses its Spotify login code) |
