"""Offline audit: no network, no changes to original data."""
import csv, json, hashlib, zipfile, random, datetime as dt, contextlib, io
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from collections import Counter
import collect
ROOT=Path(__file__).resolve().parent
D=ROOT/'data'
def rows(name):
    with (D/name).open(encoding='utf-8',newline='') as f: return list(csv.DictReader(f))
def normalized(row): return {k: '' if v is None else str(v) for k,v in row.items()}
def audit():
    manifest=rows('manifest.csv'); pool=rows('pool.csv'); final=rows('repos.csv'); quotas=rows('quota_results.csv')
    cfg=json.loads((D/'run_config.json').read_text())['config']
    hashes=dict((p,h) for h,p in (line.split() for line in (D/'raw_sha256.txt').read_text().splitlines()))
    bodies={}; counts={}; rejects=Counter(); retrieved=0
    with zipfile.ZipFile(D/'raw.zip') as z:
        assert set(z.namelist())==set(hashes)
        for m in manifest:
            p='raw/'+m['raw_file']; raw=z.read(p); assert hashlib.sha256(raw).hexdigest()==hashes[p]
            b=json.loads(raw); assert int(m['status'])==200 and len(b['items'])==int(m['result_count']) and b['total_count']==int(m['total_count']) and str(b['incomplete_results'])==m['incomplete_results']
            bodies[m['url']]=(b,m['timestamp_utc']); q=parse_qs(urlparse(m['url']).query)['q'][0]; c=counts.setdefault(q,[b['total_count'],0]); c[1]+=len(b['items']); retrieved+=len(b['items'])
            lang=q.split()[0].split(':')[1]; year=q.split()[1][8:12]
            for item in b['items']:
                if not collect.passes_rules(item,lang,int(year),cfg['min_stars']):
                    rejects['total']+=1
                    for k,fail in [('language',item.get('language')!=lang),('year',item.get('created_at','')[:4]!=year),('stars',item.get('stargazers_count',0)<cfg['min_stars']),('private',item.get('private')),('fork',item.get('fork')),('archived',item.get('archived'))]:
                        if fail: rejects[k]+=1
    class Offline:
        def search(self,q,page):
            url=collect.requests.Request('GET',cfg['api_base'],params={'q':q,'per_page':cfg['per_page'],'page':page}).prepare().url
            return bodies[url]
    rebuilt={}; selected={}
    for q in quotas:
        with contextlib.redirect_stdout(io.StringIO()):
            p,s,summary=collect.collect_group(Offline(),cfg,q['language'],int(q['year']),int(q['quota']),cfg['seed'])
        assert all(str(summary[k])==q[k] for k in summary)
        rebuilt.update({str(r['id']):normalized(r) for r in p}); selected.update({str(r['id']):normalized(r) for r in s})
    assert len(pool)==len(rebuilt) and {r['id']:r for r in pool}==rebuilt
    assert len(final)==len(selected) and {r['id']:r for r in final}==selected
    return {'hashes_verified':len(hashes),'requests':len(manifest),'queries':len(counts),'reported':sum(x[0] for x in counts.values()),'retrieved':retrieved,'rejected':dict(rejects),'pool':len(pool),'selected':len(final),'duplicates_after_filter':retrieved-rejects['total']-len(pool),'discrepancies':[(q,*v) for q,v in counts.items() if v[0]!=v[1]]}
if __name__=='__main__': print(json.dumps(audit(),indent=2))
