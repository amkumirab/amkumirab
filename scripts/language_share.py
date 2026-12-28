"""Mirab's weekly, public-only language cards. Python 3.11+ standard library."""
from collections import Counter
import argparse
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, build_opener, HTTPRedirectHandler
import xml.etree.ElementTree as ET

OWNER = 'amkumirab'
ROOT = Path(__file__).resolve().parents[1]
ASSETS = 'assets/eclipse/languages'
BEGIN = '<!-- mirab-languages:start -->'
END = '<!-- mirab-languages:end -->'
LANGS = {
    'Python': ('py', 'EvoWorld', 'EvoWorld'),
    'Kotlin': ('kt kts', 'solo-studying-app', 'Solo Studying'),
    'TypeScript': ('ts tsx mts cts', 'pushpal', 'PushPal'),
    'Java': ('java', 'minesweeper-oop', 'Minesweeper'),
    'Dart': ('dart', 'NearBuy', 'NearBuy'),
    'PHP': ('php', 'art-gallery', 'Art Gallery'),
    'JavaScript': ('js jsx mjs cjs', 'SensorWatch', 'SensorWatch'),
    'SQL': ('sql', 'art-gallery', 'Art Gallery'),
}
EXT = {'.'+suffix: k for k,(ext,_,_) in LANGS.items() for suffix in ext.split()}
SKIP = set('node_modules vendor generated dist .venv build third_party'.split())
SQL_FILE = 'database/art_gallery.sql'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api(path):
    # Read public metadata only. Never accept arbitrary URLs or forward credentials.
    headers = {'User-Agent':'Mirab-Weekly', 'Accept':'application/vnd.github+json'}
    token = os.environ.get('GITHUB_TOKEN') if os.environ.get('GITHUB_ACTIONS') == 'true' else None
    if token:
        headers['Authorization'] = 'Bearer ' + token
    for attempt in range(3):
        try:
            req = Request('https://api.github.com/' + path, headers=headers)
            with build_opener(NoRedirect()).open(req, timeout=30) as resp:
                if resp.status != 200:
                    raise ValueError('Unexpected HTTP status')
                return json.load(resp)
        except HTTPError as exc:
            if exc.code in (403,404) and 'Authorization' in headers:
                del headers['Authorization']
            elif exc.code not in (429,500,502,503,504) or attempt == 2:
                raise
        except (OSError, json.JSONDecodeError):
            if attempt == 2:
                raise
        time.sleep(2**attempt)
    raise RuntimeError('GitHub API unavailable')


def projects(get, expected_public=None):
    page, seen, chosen = 1, set(), {}
    while True:
        params = f'users/{OWNER}/repos?type=owner&per_page=100&page={page}'
        result = get(params)
        if not isinstance(result, list) or len(result) > 100:
            raise ValueError('Invalid repository page')
        for r in result:
            if r['owner']['login'].lower() != OWNER:
                raise ValueError('Unexpected repository owner')
            if r['private'] is not False or r['visibility'] != 'public':
                continue
            name = r['name']
            if not re.fullmatch(r'[A-Za-z0-9._-]+', name) or name in ('.','..') or name.lower() in seen:
                raise ValueError('Invalid or duplicate repository name')
            seen.add(name.lower())
            if name.lower()==OWNER or r['fork'] or r['archived'] or r['size']==0 and not r['pushed_at']:
                continue
            ref = r['default_branch']
            if not ref:
                raise ValueError('Missing default branch')
            chosen[name] = ref
        if len(result) < 100:
            break
        page += 1
    # Compare before excluding the profile, forks and archives. A short page
    # can still include the profile and look like the end of pagination.
    if expected_public is not None and len(seen) != expected_public:
        raise ValueError(f'Expected {expected_public} public repositories, received {len(seen)}')
    if OWNER not in seen or not chosen:
        raise ValueError('Incomplete public repository inventory')
    return chosen


def measure(tree):
    if tree.get('truncated') is not False or not isinstance(tree['tree'], list) or not tree['tree']:
        raise ValueError('Empty, incomplete or truncated Git tree')
    totals, paths = Counter(), set()
    for entry in tree['tree']:
        if entry['type']!='blob' or entry['mode']=='120000':
            continue
        path = PurePosixPath(entry['path'].lower())
        lang = EXT.get(path.suffix)
        if not lang or SKIP.intersection(path.parts) or path.name.endswith(('.min.js','.g.dart','.freezed.dart','.min.mjs')):
            continue
        size = entry['size']
        if type(size) is not int or size < 0 or entry['path'] in paths:
            raise ValueError('Invalid blob size or duplicate path')
        paths.add(entry['path'])
        totals[lang] += size
    return totals, SQL_FILE in paths


def collect(get=api, *, expected_public=None):
    refs = projects(get, expected_public)
    counts, sql = {}, set()
    for repo,ref in sorted(refs.items()):
        tree = get(f'repos/{OWNER}/{repo}/git/trees/{quote(ref,safe="")}?recursive=1')
        counts[repo],has_sql = measure(tree)
        if has_sql:
            sql.add(repo)
    if not any(counts.values()):
        raise ValueError('No matching source files')
    return counts, refs, sql


def example(lang, counts, refs, sql):
    _, preferred, label = LANGS[lang]
    if counts.get(preferred,{}).get(lang,0)>0:
        url = f'https://github.com/{OWNER}/{preferred}'
        if lang=='SQL' and preferred in sql:
            url += '/blob/'+quote(refs[preferred],safe='/')+'/'+SQL_FILE
        return label,url
    # Keep a working destination if an example was removed or made private.
    repo = max(sorted(counts),key=lambda r:counts[r].get(lang,0))
    if counts[repo].get(lang,0):
        return 'View project',f'https://github.com/{OWNER}/{repo}'
    return 'No files', None


def once(pattern, replacement, data):
    text,n = re.subn(pattern,lambda _:replacement,data)
    if n!=1:
        raise ValueError('Unexpected card template or missing marker')
    return text


def card(src, lang, pct, label, title):
    src = once(r'<title>[^<]+</title>',f'<title>{title}</title>',src)
    arc = math.tau * 18 * pct / 100
    src = once(r'stroke-dasharray="[^"]+"',f'stroke-dasharray="{arc:.5f} 114"',src)
    for y, val in [(90, f'{pct:.1f}%'),(110,label)]:
        match = re.search(f'<text x="50" y="{y}"[^>]*>',src)
        if not match:
            raise ValueError('Invalid language card')
        src = once(re.escape(match[0])+r'[^<]*</text>',match[0]+val+'</text>',src)
    ET.fromstring(src)
    if f'>{lang}</text>' not in src:
        raise ValueError('Mismatched language card')
    return src


def render(root, data):
    counts,refs,sql = data
    totals = Counter()
    for row in counts.values():
        totals.update(row)
    denom = totals.total()
    if denom<=0 or set(totals)-set(LANGS):
        raise ValueError('Invalid language totals')
    readme = root/'README.md'
    original = readme.read_bytes().decode('utf-8')
    if original.count(BEGIN)!=1 or original.count(END)!=1 or original.index(BEGIN)>original.index(END):
        raise ValueError('Expected exactly one marked language section')
    before,rest = original.split(BEGIN)
    old,after = rest.split(END)
    if 'languages/title.svg' not in old or 'embers.svg' in old or 'favorites.svg' in old:
        raise ValueError('Unsafe section boundaries')
    ET.parse(root/ASSETS/'title.svg')
    lines = [BEGIN, f'<p><img src="./{ASSETS}/title.svg" width="270" alt="Languages I’ve used"></p>', '', '<p align="center">']
    outputs = {}
    print(f'{len(counts)} public projects, {denom:,} bytes in eight languages')
    for lang in sorted(LANGS,key=lambda key:-totals[key]):
        pct = totals[lang]*100/denom
        print(f'{lang} {pct:.1f}%')
        label,url = example(lang,counts,refs,sql)
        title = f'{lang} · {pct:.1f}% · {label}'
        name = f'{ASSETS}/{lang.lower()}.svg'
        f = root/name
        outputs[f] = card(f.read_text(encoding='utf-8'),lang,pct,label,title).encode()
        img = f'<img src="./{name}" alt="{title}">'
        lines.append(f'<a href="{url}">{img}</a>' if url else img)
    lines += ['</p>', '', f'<p align="center"><sub>Share of source code by file size across these eight languages in {len(counts)} public projects · Updated weekly</sub></p>',END]
    newline = '\r\n' if '\r\n' in original else '\n'
    outputs[readme] = (before+newline.join(lines)+after).encode()
    return outputs


def apply(root, outputs, dry_run=False):
    changed = {p:b for p,b in outputs.items() if p.read_bytes()!=b}
    print(f'{len(changed)} files would change' if dry_run else f'{len(changed)} changed files')
    if dry_run or not changed:
        return
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for p,b in changed.items():
            (Path(tmp)/p.name).write_bytes(b)
        for p in changed:
            (Path(tmp)/p.name).replace(p)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run',action='store_true')
    args = parser.parse_args()
    try:
        account = api(f'users/{OWNER}')
        if account['login'].lower() != OWNER or type(account['public_repos']) is not int:
            raise ValueError('Invalid public repository count')
        data = collect(expected_public=account['public_repos'])
        apply(ROOT,render(ROOT,data),args.dry_run)
    except Exception as exc:
        sys.exit(f'Language refresh failed ({type(exc).__name__}): {exc}. Do not publish this run.')
