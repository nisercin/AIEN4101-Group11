# Data Card: GitHub Repository Metadata Sample

## Source
- **API:** GitHub REST API, repository search endpoint (`GET /search/repositories`), API version `2022-11-28`.
- **Content:** repository metadata only. No source code or separate contributor profiles were requested. Raw search responses contain public owner metadata, including logins and profile URLs; the data are not anonymous.
- **Collector:** `collect.py`; all settings in `config.json`, copied with run details into `data/run_config.json`.

## Scope (inclusion rules)
A repository is included only if **all** hold (enforced in the query *and* re-checked locally on each result):
- public, not a fork, not archived;
- primary language (`language` field) is exactly `Python`, `JavaScript` or `Java`;
- `created_at` between 2020-01-01 and 2025-12-31 (inclusive);
- `stargazers_count >= 10` at collection time.

Query template: `language:<LANG> created:<START>..<END> stars:>=10 fork:false archived:false is:public`, 100 results per page.

## Sampling design
- **Target:** 3,000 unique repositories = 1,000 per language, split over 6 creation years as 167/167/167/167/166/166 (2020–2023 get 167, 2024–2025 get 166).
- **Per language-year group:**
  1. The days of the year are shuffled with a fixed seed (`random.Random("<seed>|<language>|<year>")`).
  2. Days are visited in that order; for each day **all** result pages are fetched.
  3. If a query reports more than 1,000 results (the Search API cap), its time range is split in half recursively (down to 1-second ranges) until each piece is ≤ 1,000.
  4. Valid results enter a pool (unique by repository `id`). Visiting stops only when **both** hold: the pool holds at least `pool_multiplier × quota` repositories (default 3×), **and** at least `min_days_per_group` days (default 30) have been visited. The minimum-days rule spreads each group's sample across the year instead of a few days.
  5. The quota is drawn by simple random sampling from the pool (pool sorted by `id`, then the same seeded RNG).
- **Shortfalls:** if a pool is smaller than its quota, every available repository is kept and the gap is recorded in `data/quota_results.csv` and `docs/original_run_summary.md`. Rules are never relaxed.
- **Seed:** `20251210` (in `config.json`).

## Files
| Path | Content |
|---|---|
| `data/raw.zip` | All byte-exact API responses (721 files, 210,972,724 bytes extracted (about 201.2 MiB)). Extracts to `data/raw/*.json` (file name = hash of URL + attempt number). |
| `data/raw_sha256.txt` | SHA-256 checksum of every raw file, to verify the extracted files are unchanged. |
| `data/manifest.csv` | One row per HTTP request: `timestamp_utc, url, status, result_count, total_count, incomplete_results, raw_file, attempt, note`. |
| `data/pool.csv` | All valid candidates seen (superset of the sample). |
| `data/repos.csv` | Final sample, one row per repository `id`. |
| `data/quota_results.csv` | Quota, pool size, selected, shortfall, days visited, splits per group. |
| `data/run_config.json` | Seed, all settings, quotas, query template, software versions (no token). |

### `repos.csv` columns
`id`, `owner_id` (numeric only), `full_name`, `url` (html URL), `language`, `created_at`, `pushed_at` (ISO-8601 UTC), `size` (KB, as reported by GitHub), `stargazers_count`, `forks_count`, `description`, `topics` (`;`-separated), `license` (SPDX id or empty), `has_wiki`, `archived`, `fork`, `collected_at` (UTC time of the response that delivered the row).

`watchers` / `watchers_count` are intentionally excluded: in the REST API they equal `stargazers_count`.

## Reproducibility and resumption
The historical run is preserved unchanged. The revised collector defaults to a separate `new_run/` directory and refuses to overwrite the submission or an already completed run. Only complete HTTP 200 responses are cached in new runs. Use `python verify_snapshot.py` for this archived snapshot; it reads the archive directly and does not use the network. The token is read only from the `GITHUB_TOKEN` environment variable and is never written to disk.

Optional manual extraction and checksum check (not needed by the offline verifier):

```
cd data
tar -xf raw.zip              # creates data/raw/ (or: right-click > Extract All)
sha256sum -c raw_sha256.txt  # every line should print OK
```

Compression is lossless: the extracted files are byte-identical to the original API responses (verified for all 721 files). New collection uses live API requests and cannot be expected to reproduce historical metadata. Offline verification requires no extraction or token.

## Limitations
- **Day clustering:** sampling is clustered by creation day. Each group draws from at least 30 randomly chosen days (about 8% of a year), not from every day, so day-specific effects (e.g. a viral event) can still be somewhat over-represented. Days with more repositories contribute more candidates to the pool.
- **Search index:** GitHub search results can be incomplete (`incomplete_results`) or lag behind the live data (e.g. a result whose `language` is `null`; such items are dropped by the local check).
- **Pagination drift:** results can shift between pages while a query is paginated; duplicates are removed by `id`, but a few repositories may be missed.
- **Time-dependent values:** stars, forks, `pushed_at`, topics and the primary language change over time; values reflect `collected_at`.
- **Survivorship:** repositories that were deleted, made private or archived before collection are invisible.
- **Primary language** is GitHub Linguist's byte-count heuristic, not a manual label.
- The star threshold favours more visible projects; results do not describe all GitHub repositories.

## Verified collection outcome (offline audit)
Collected 10 December 2026, 11:37:01–12:31:27 UTC; 3,000 rows × 17 columns, 2,876 owners. The sample is a stratified, creation-day-clustered random quota sample, not representative of all GitHub. Across 558 queries, 37,549 matches were reported and 37,541 records returned; 154 language mismatches were rejected, leaving 37,387 unique eligible candidates. Four queries had an aggregate eight-result gap. No incomplete flag was true. The original collector did not retry flagged HTTP 200 responses; this limitation is documented in the academic report. Empty fields: description 621, topics 1,922, licence 1,375; NOASSERTION occurs 138 times. Raw JSON was not modified. CSV generation applies scope filtering and quota selection, flattens licence to SPDX, joins topics with semicolons, and represents null fields as empty cells. No imputation, outlier removal or modelling was applied. Intended use is the private course project; no dataset-wide open licence is asserted. See `data_dictionary.csv` and `DataCollectionReport.pdf`. Use `python verify_snapshot.py` from the root for non-mutating verification instead of replaying the collector in place.
