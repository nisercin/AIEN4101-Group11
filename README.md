# GitHub Repository Metadata Sample — Data Collection

A stratified, creation-day-clustered random quota sample of **3,000 public GitHub repositories** (1,000 each for Python, JavaScript and Java; ~167 per creation year 2020–2025; ≥ 10 stars; no forks, no archived repos), collected from the GitHub REST API search endpoint. Repository metadata only; raw responses include public owner identifiers and profile links. No source code or separate contributor profiles were requested.

## Files

| Path | What it is |
|---|---|
| `collect.py` | The collection script (commented). |
| `config.json` | All settings, including the random seed (`20251210`). |
| `requirements.txt` | Python packages needed (`requests`). |
| `run_collect.ps1` | Windows helper: asks for the token without showing it, then runs `collect.py`. |
| `data/repos.csv` | **Final dataset**: 3,000 rows, one per repository ID. |
| `data/pool.csv` | All valid candidates seen before the random quota draw. |
| `data/quota_results.csv` | Per language-year: quota, pool size, selected, shortfall, days visited. |
| `data/manifest.csv` | One row per API request: URL, time, HTTP status, result count. |
| `data/run_config.json` | Exact settings and software versions of the run (no token). |
| `data/raw.zip` | Unmodified raw API responses (721 JSON files). |
| `data/raw_sha256.txt` | SHA-256 checksums to verify the raw files after extraction. |
| `docs/data_card.md` | Source, scope, sampling design, columns, limitations. |
| `docs/DataCollectionReport.pdf` | Main academic data collection report. |

## How to run

Requires Python 3.9+. Offline verification needs no token or network. A token supplied through the environment is recommended only for a new live collection.

```
pip install -r requirements.txt
```

Set the token **only as an environment variable** (never put it in a file), then run:

```
# PowerShell
$env:GITHUB_TOKEN = Read-Host "GitHub token"
python collect.py --out new_run  # NEW collection; never required for verification
python collect.py --trial    # small test: Python, 2023, 20 repos -> trial/
```

On Windows, `powershell -ExecutionPolicy Bypass -File .\run_collect.ps1` does both steps and hides the token while you paste it.

**Reproducing this exact dataset without calling the API:** run `python verify_snapshot.py` from the package root. It reads the archive directly, checks hashes and reproduces every CSV field without changing the original files. Do not rerun the collector in the original directory; the revised collector refuses to overwrite the submitted snapshot.

The offline verifier checks raw hashes directly inside the archive; no extraction or platform-specific checksum command is required.

## Academic deliverables and offline checks

- `docs/DataCollectionReport.pdf`: the sole academic report for this milestone.
- `first_look.ipynb`: executed notebook with tables and figures.
- `verify_snapshot.py`: network-free audit.
- `docs/data_dictionary.csv`: all 17 columns.
- `docs/figures/`: generated figures.

On macOS/Linux or Windows, from the package root:

```
python -m pip install -r requirements.txt
python verify_snapshot.py
jupyter notebook first_look.ipynb
```

For a new collection only, use a separate output directory (`python collect.py --out new_run`). On macOS/Linux set `GITHUB_TOKEN` in the environment securely before running. The original collector is preserved in `docs/collector_original.py.txt`. The revised `collect.py` protects the submitted snapshot, retries incomplete HTTP 200 responses, and warns about unresolved query-count discrepancies; new runs save these in `data/query_issues.json`. The historical snapshot is unchanged. Keep the package private and grant instructor access separately.

The original automated summary is preserved as `docs/original_run_summary.md`. Snapshot audit output is saved in `docs/verification_results.json`.
