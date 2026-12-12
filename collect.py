"""
GitHub depo metadata toplayıcı (veri bilimi projesi için).

Ne yapar?
  1. Her (dil, yıl) grubu için o yılın günlerini sabit seed'li rastgele sırada gezer.
  2. Her gün için GitHub Search API'ye sorgu atar ve TÜM sayfaları alır.
     Bir sorgu 1.000'den fazla sonuç veriyorsa zaman aralığını ikiye böler.
  3. Gelen depoları bir "havuza" ekler; havuz yeterince büyüyünce VE en az
     30 gün (min_days_per_group) gezilince durur.
  4. Havuzdan kotayı (ör. 167) rastgele seçer. Kota dolmazsa eksiği kaydeder.

Çıktılar:
  data/raw/            -> API yanıtları, hiç değiştirilmeden (.json)
  data/manifest.csv    -> her isteğin URL'i, zamanı, durumu, sonuç sayısı
  data/pool.csv        -> filtreden geçen tüm aday depolar
  data/repos.csv       -> kotaya göre seçilmiş nihai örneklem
  data/quota_results.csv, data/run_config.json, docs/collection_report.md

Kullanım:
  python collect.py --trial                      # küçük deneme (Python, 2023, 20 depo)
  python collect.py                              # tam toplama (3 dil x 6 yıl)

Token yalnızca GITHUB_TOKEN ortam değişkeninden okunur; hiçbir yere yazılmaz.
"""

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import platform
import random
import sys
import time
import warnings
from pathlib import Path

import requests

# Tablo sütunları. watchers / watchers_count bilinçli olarak YOK (yıldızla aynı şey).
REPO_COLUMNS = [
    "id", "owner_id", "full_name", "url", "language", "created_at", "pushed_at",
    "size", "stargazers_count", "forks_count", "description", "topics", "license",
    "has_wiki", "archived", "fork", "collected_at",
]
MANIFEST_COLUMNS = [
    "timestamp_utc", "url", "status", "result_count", "total_count",
    "incomplete_results", "raw_file", "attempt", "note",
]


def utc_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# HTTP katmanı: rate limit, tekrar deneme, ham kayıt, manifest ve önbellek
# ---------------------------------------------------------------------------
class GitHubClient:
    def __init__(self, cfg, data_dir):
        self.cfg = cfg
        self.raw_dir = data_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = data_dir / "manifest.csv"

        token = os.environ.get("GITHUB_TOKEN")  # token sadece bellekte tutulur
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": cfg["api_version"],
            "User-Agent": "repo-metadata-research-collector",
        })
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
            self.delay = cfg["seconds_between_requests_with_token"]
        else:
            print("UYARI: GITHUB_TOKEN yok; anonim limitle (10 istek/dk) yavaş çalışılacak.")
            self.delay = cfg["seconds_between_requests_without_token"]
        self.authenticated = bool(token)
        self.last_request_time = 0.0

        # Devam edebilme: daha önce başarıyla alınmış URL'leri manifest'ten oku.
        self.cache = {}  # url -> (ham dosya yolu, zaman damgası)
        if self.manifest_path.exists():
            with open(self.manifest_path, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    raw = self.raw_dir / row["raw_file"] if row["raw_file"] else None
                    if (row["status"] == "200" and row["incomplete_results"] == "False"
                            and raw and raw.exists()):
                        self.cache[row["url"]] = (raw, row["timestamp_utc"])
        else:
            with open(self.manifest_path, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(MANIFEST_COLUMNS)
        self.query_issues = []
        self.requests_made = 0
        self.cache_hits = 0

    def _log(self, **row):
        with open(self.manifest_path, "a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=MANIFEST_COLUMNS).writerow(row)

    def _wait_politely(self):
        # İki istek arasında en az `delay` saniye bekle (search API dakika limiti).
        wait = self.delay - (time.time() - self.last_request_time)
        if wait > 0:
            time.sleep(wait)

    @staticmethod
    def _sleep_until_reset(resp, fallback=60):
        # Retry-After varsa ona, yoksa X-RateLimit-Reset zamanına göre bekle.
        if resp is not None and resp.headers.get("Retry-After"):
            secs = int(resp.headers["Retry-After"]) + 1
        elif resp is not None and resp.headers.get("X-RateLimit-Remaining") == "0":
            secs = max(int(resp.headers.get("X-RateLimit-Reset", 0)) - time.time(), 0) + 2
        else:
            secs = fallback
        print(f"  rate limit: {secs:.0f} sn bekleniyor...")
        time.sleep(secs)

    def search(self, query, page):
        """Bir arama sayfası getirir. (json, toplama_zamanı) döndürür."""
        params = {"q": query, "per_page": self.cfg["per_page"], "page": page}
        url = requests.Request("GET", self.cfg["api_base"], params=params).prepare().url

        if url in self.cache:  # daha önce alınmışsa ağa çıkma
            raw, ts = self.cache[url]
            self.cache_hits += 1
            return json.loads(raw.read_bytes()), ts

        for attempt in range(1, self.cfg["max_retries"] + 1):
            self._wait_politely()
            ts = utc_now()
            try:
                resp = self.session.get(url, timeout=30)
            except requests.RequestException as e:
                self._log(timestamp_utc=ts, url=url, status="error", result_count="",
                          total_count="", incomplete_results="", raw_file="",
                          attempt=attempt, note=type(e).__name__)
                time.sleep(2 ** attempt)  # üstel geri çekilme
                continue
            finally:
                self.last_request_time = time.time()
            self.requests_made += 1

            # Ham yanıtı byte byte, hiç değiştirmeden kaydet.
            raw_name = hashlib.sha1(url.encode()).hexdigest()[:16] + f"_{time.time_ns()}_{attempt}.json"
            (self.raw_dir / raw_name).write_bytes(resp.content)

            body = {}
            try:
                body = resp.json()
            except ValueError:
                pass
            items = body.get("items", []) if isinstance(body, dict) else []
            self._log(timestamp_utc=ts, url=url, status=resp.status_code,
                      result_count=len(items), total_count=body.get("total_count", ""),
                      incomplete_results=body.get("incomplete_results", ""),
                      raw_file=raw_name, attempt=attempt, note="")

            if resp.status_code == 200 and body.get("incomplete_results"):
                time.sleep(2 ** attempt)
                continue
            if resp.status_code == 200:
                self.cache[url] = (self.raw_dir / raw_name, ts)
                # Kota bitmek üzereyse bir sonraki istekten önce bekle.
                if resp.headers.get("X-RateLimit-Remaining") == "0":
                    self._sleep_until_reset(resp)
                return body, ts
            if resp.status_code in (403, 429):  # birincil veya ikincil rate limit
                self._sleep_until_reset(resp)
                continue
            if resp.status_code >= 500:  # sunucu hatası -> tekrar dene
                time.sleep(2 ** attempt)
                continue
            # 4xx (ör. 422 hatalı sorgu): tekrar denemek işe yaramaz
            raise RuntimeError(f"HTTP {resp.status_code} for {url}: {resp.text[:200]}")
        raise RuntimeError(f"{self.cfg['max_retries']} denemede başarısız: {url}")


# ---------------------------------------------------------------------------
# Sorgu mantığı
# ---------------------------------------------------------------------------
def fmt(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_query(language, start, end, min_stars):
    # created aralığı uçları dahildir; filtreler kapsam kurallarını uygular.
    return (f"language:{language} created:{fmt(start)}..{fmt(end)} "
            f"stars:>={min_stars} fork:false archived:false is:public")


def fetch_range(client, cfg, language, start, end, stats):
    """[start, end] aralığındaki tüm depoları getirir; >1000 ise ikiye böler."""
    query = build_query(language, start, end, cfg["min_stars"])
    first, ts = client.search(query, 1)
    total = first.get("total_count", 0)

    if total > cfg["max_results_per_query"]:
        if (end - start).total_seconds() >= 2:
            mid = start + (end - start) / 2
            mid = mid.replace(microsecond=0)
            stats["splits"] += 1
            return (fetch_range(client, cfg, language, start, mid, stats) +
                    fetch_range(client, cfg, language, mid + dt.timedelta(seconds=1), end, stats))
        stats["truncated_queries"] += 1  # artık bölünemiyor; ilk 1000 ile yetin

    page_totals = [total]
    results = [(item, ts) for item in first.get("items", [])]
    if first.get("incomplete_results"):
        stats["incomplete_pages"] += 1
    n_pages = math.ceil(min(total, cfg["max_results_per_query"]) / cfg["per_page"])
    for page in range(2, n_pages + 1):
        body, ts = client.search(query, page)
        page_totals.append(body.get("total_count", 0))
        if body.get("incomplete_results"):
            stats["incomplete_pages"] += 1
        results += [(item, ts) for item in body.get("items", [])]
    unique_count = len({item["id"] for item, _ in results})
    if (len(results) != total or unique_count != total or len(set(page_totals)) != 1
            or first.get("incomplete_results")):
        issue = {"query": query, "reported": total, "retrieved": len(results),
                 "unique": unique_count, "page_totals": page_totals}
        if hasattr(client, "query_issues"):
            client.query_issues.append(issue)
        warnings.warn("Unresolved query completeness discrepancy: " + json.dumps(issue))
    return results


def passes_rules(item, language, year, min_stars):
    """API filtrelerine ek olarak kuralları yerelde de doğrula."""
    return (not item.get("private")
            and not item.get("fork")
            and not item.get("archived")
            and item.get("language") == language
            and item.get("created_at", "")[:4] == str(year)
            and item.get("stargazers_count", 0) >= min_stars)


def to_row(item, collected_at):
    lic = item.get("license") or {}
    return {
        "id": item["id"],
        "owner_id": (item.get("owner") or {}).get("id"),  # sadece sayısal id
        "full_name": item.get("full_name"),
        "url": item.get("html_url"),
        "language": item.get("language"),
        "created_at": item.get("created_at"),
        "pushed_at": item.get("pushed_at"),
        "size": item.get("size"),
        "stargazers_count": item.get("stargazers_count"),
        "forks_count": item.get("forks_count"),
        "description": item.get("description"),
        "topics": ";".join(item.get("topics") or []),
        "license": lic.get("spdx_id"),
        "has_wiki": item.get("has_wiki"),
        "archived": item.get("archived"),
        "fork": item.get("fork"),
        "collected_at": collected_at,
    }


def year_quotas(per_language, years):
    """1000'i 6 yıla olabildiğince eşit böl: 167,167,167,167,166,166."""
    base, extra = divmod(per_language, len(years))
    return {y: base + (1 if i < extra else 0) for i, y in enumerate(years)}


def collect_group(client, cfg, language, year, quota, seed):
    """Bir (dil, yıl) grubu için havuz topla ve kotayı rastgele doldur."""
    rng = random.Random(f"{seed}|{language}|{year}")  # gruba özel, tekrar üretilebilir
    days = [dt.date(year, 1, 1) + dt.timedelta(d)
            for d in range((dt.date(year + 1, 1, 1) - dt.date(year, 1, 1)).days)]
    rng.shuffle(days)  # günleri rastgele sırada gez

    pool_target = math.ceil(quota * cfg["pool_multiplier"])
    pool, rejected = {}, 0
    stats = {"splits": 0, "truncated_queries": 0, "incomplete_pages": 0}
    min_days = cfg.get("min_days_per_group", 1)
    days_visited = 0
    for day in days:
        # Durma koşulu: havuz yeterince büyük VE en az `min_days` gün gezildi.
        # (Örneklemin birkaç güne yığılmasını önler.)
        if len(pool) >= pool_target and days_visited >= min_days:
            break
        start = dt.datetime(day.year, day.month, day.day, 0, 0, 0)
        end = dt.datetime(day.year, day.month, day.day, 23, 59, 59)
        for item, ts in fetch_range(client, cfg, language, start, end, stats):
            if passes_rules(item, language, year, cfg["min_stars"]):
                pool.setdefault(item["id"], to_row(item, ts))  # id'ye göre tekil
            else:
                rejected += 1
        days_visited += 1
        print(f"  {language} {year}: {days_visited}/{min_days}+ gün, "
              f"havuz={len(pool)}/{pool_target}")

    # Havuzdan kotayı rastgele seç (id sırası + seed => tekrar üretilebilir).
    candidates = sorted(pool.values(), key=lambda r: r["id"])
    chosen = rng.sample(candidates, min(quota, len(candidates)))
    summary = {
        "language": language, "year": year, "quota": quota, "pool_size": len(pool),
        "selected": len(chosen), "shortfall": quota - len(chosen),
        "days_visited": days_visited, "days_in_year": len(days),
        "rejected_by_local_check": rejected, **stats,
    }
    return list(pool.values()), chosen, summary


def write_csv(path, rows, columns):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def write_report(path, run_cfg, summaries, n_repos):
    lines = [
        "# Collection Report", "",
        f"- Run started: {run_cfg['started_utc']}",
        f"- Run finished: {run_cfg['finished_utc']}",
        f"- Mode: {run_cfg['mode']}",
        f"- Seed: {run_cfg['config']['seed']}",
        f"- Stopping rule: pool >= {run_cfg['config']['pool_multiplier']} x quota "
        f"and >= {run_cfg['config'].get('min_days_per_group', 1)} days visited",
        f"- Authenticated: {run_cfg['authenticated']}",
        f"- HTTP requests made: {run_cfg['requests_made']} (cache hits: {run_cfg['cache_hits']})",
        f"- Final unique repositories: {n_repos}", "",
        "## Quota results", "",
        "| Language | Year | Quota | Pool | Selected | Shortfall | Days visited | Splits | Truncated | Incomplete pages | Rejected locally |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        lines.append(f"| {s['language']} | {s['year']} | {s['quota']} | {s['pool_size']} | "
                     f"{s['selected']} | {s['shortfall']} | {s['days_visited']}/{s['days_in_year']} | "
                     f"{s['splits']} | {s['truncated_queries']} | {s['incomplete_pages']} | "
                     f"{s['rejected_by_local_check']} |")
    short = [s for s in summaries if s["shortfall"] > 0]
    lines += ["", "## Shortfalls", ""]
    lines += ([f"- {s['language']} {s['year']}: {s['shortfall']} missing (rules were not relaxed)."
               for s in short] or ["- None: every quota was filled."])
    lines += ["", "See `docs/data_card.md` for scope, sampling design and limitations.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="GitHub repo metadata collector")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--trial", action="store_true",
                    help="Küçük deneme: Python, 2023, 20 depo; çıktılar trial/ altına")
    ap.add_argument("--languages", nargs="+")
    ap.add_argument("--years", nargs="+", type=int)
    ap.add_argument("--quota", type=int, help="Her dil-yıl grubu için kota (elle)")
    ap.add_argument("--out", help="Output directory for a NEW collection (default: new_run)")
    args = ap.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.trial:
        args.languages = args.languages or ["Python"]
        args.years = args.years or [2023]
        args.quota = args.quota or 20
        args.out = args.out or "trial"
    languages = args.languages or cfg["languages"]
    years = args.years or cfg["years"]
    root = Path(args.out or "new_run").resolve()
    snapshot_root = Path(__file__).resolve().parent
    if root == snapshot_root or snapshot_root in root.parents and root.parts[len(snapshot_root.parts):len(snapshot_root.parts)+1] in [("data",), ("docs",)]:
        ap.error("The submitted snapshot is protected. Use --out new_run; verify it with verify_snapshot.py.")
    if (root / "data/run_config.json").exists():
        ap.error("This output already contains a completed run. Choose a new output directory.")
    data_dir, docs_dir = root / "data", root / "docs"
    data_dir.mkdir(parents=True, exist_ok=True)
    docs_dir.mkdir(parents=True, exist_ok=True)

    if args.quota:
        quotas = {(l, y): args.quota for l in languages for y in years}
    else:
        per_lang = cfg["total_target"] // len(cfg["languages"])
        yq = year_quotas(per_lang, cfg["years"])
        quotas = {(l, y): yq[y] for l in languages for y in years}

    started = utc_now()
    client = GitHubClient(cfg, data_dir)
    all_pool, final, summaries = {}, {}, []
    for language in languages:
        for year in years:
            print(f"Grup: {language} {year} (kota {quotas[(language, year)]})")
            pool, chosen, summary = collect_group(
                client, cfg, language, year, quotas[(language, year)], cfg["seed"])
            for r in pool:
                all_pool[r["id"]] = r
            for r in chosen:
                final[r["id"]] = r  # repository ID'ye göre tekil satır
            summaries.append(summary)

    write_csv(data_dir / "pool.csv", sorted(all_pool.values(), key=lambda r: r["id"]), REPO_COLUMNS)
    write_csv(data_dir / "repos.csv", sorted(final.values(), key=lambda r: r["id"]), REPO_COLUMNS)
    write_csv(data_dir / "quota_results.csv", summaries, list(summaries[0].keys()))

    (data_dir / "query_issues.json").write_text(json.dumps(client.query_issues, indent=2), encoding="utf-8")

    # Seed ve tüm ayarları kaydet (token HARİÇ).
    run_cfg = {
        "mode": "trial" if args.trial else ("custom" if args.quota else "full"),
        "started_utc": started, "finished_utc": utc_now(),
        "config": cfg, "languages": languages, "years": years,
        "quotas": {f"{l}|{y}": q for (l, y), q in quotas.items()},
        "query_template": build_query("<LANG>", dt.datetime(2000, 1, 1),
                                      dt.datetime(2000, 1, 1, 23, 59, 59), cfg["min_stars"]),
        "authenticated": client.authenticated,
        "requests_made": client.requests_made, "cache_hits": client.cache_hits,
        "python": sys.version, "platform": platform.platform(),
        "requests_version": requests.__version__,
    }
    (data_dir / "run_config.json").write_text(json.dumps(run_cfg, indent=2), encoding="utf-8")
    write_report(docs_dir / "collection_report.md", run_cfg, summaries, len(final))
    print(f"Bitti: {len(final)} depo -> {data_dir / 'repos.csv'}")


if __name__ == "__main__":
    main()
