# Kenyan chess games: scrapers

GitHub Actions jobs that collect the games of Kenyan FIDE-rated players from public sources for a Kenyan chess site: chess-results.com tournament histories and PGNs (`tools/scrape-*.py`) and LiveChessCloud live boards (`tools/fetch-livechesscloud.py`). Run **Games history** from the Actions tab; the results are workflow artifacts. Also: **Games abroad** (our players' games in tournaments abroad), **FIDE history** (monthly ratings since 2020 for ratings at the time of each game) and **Game reviews** (Stockfish reviews of the site's games, `assets/games/lib`).

The existing chess-results scrapers are polite (one request at a time, pauses, stop when refused) and keep well below chess-results' daily limit. `assets/` holds the public player lists they start from; `tools/cache/cr-tnr/` the tournaments already collected.

## Lichess online standings

`Lichess online standings` is a separate, manual-only workflow for the fixed FRC254 inventory in `tools/online-standings-inputs.json` (five events, eight sources). Event 65's retired source is intentionally excluded; Event 156's Beginner section remains listed pending source resolution. It verifies each source's event title, Africa/Nairobi event date, terminal status, and complete standings count before marking the artifact set complete. The runner limits source concurrency to two, spaces requests, and retries only a bounded number of times.

The workflow uploads `run-manifest.json`, `full-standings.json`, and `top-three.json` as artifacts. It has read-only repository permissions and does not write to the website, merge standings, update podiums, or update result links. Incomplete or unverified sources are explicitly marked; consumers must use only a run whose manifest says `complete: true`. Offline fixture tests run before any API requests.
