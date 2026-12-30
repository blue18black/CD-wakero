"""ハロー！プロジェクト公式サイト(helloproject.com)から、全グループのCDのジャケ写をそろえる
GitHub Actions が毎朝動かす(手でも動く: python tools/update_jackets.py)

1. グループの一覧と名前とグループカラーを読む。新しいグループも自動で入る(研修生は入れない)
2. 発売日を過ぎたCD(シングル・アルバム・EP)のうち、まだないジャケ写を img-hello/グループ/ に入れる
   初回盤と通常盤があるCDは通常盤、通常盤にAとBがあれば A の絵にする
3. ゲームが使う jk/groups.js(グループの一覧) と jk/グループ.js(ジャケ写を1枚にまとめた絵) を作り直す
"""
import base64, datetime, html, io, json, math, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PIL import Image, ImageCms, ImageOps

ROOT = Path(__file__).resolve().parent.parent
BASE = 'https://helloproject.com'
# 舞台のサウンドトラックや箱物は、グループの新作ではないので入れない
SKIP = re.compile(r'演劇女子部|サウンド\s*ト?ラック|オリジナルキャスト|ミュージカル|musical|\bBOX\b', re.I)
OLD_NAMES = {'angerme': ['スマイレージ', 'S/mileage']}  # 改名前の名前


def get(url):
    url = urllib.parse.quote(url, safe=":/?&=%#+~,;@!$'()*")
    for wait in (3, 10, 0):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; jacket-updater/1.0)'}), timeout=30) as r:
                return r.read()
        except OSError:
            if not wait:
                raise
            time.sleep(wait)


def revive(v):
    """公式サイト(Astro)の [型, 値] という書き方を、ふつうの値に戻す"""
    if not isinstance(v, list):
        return v
    if v[0] == 1:
        return [revive(x) for x in v[1]]
    return {k: revive(x) for k, x in v[1].items()} if len(v) > 1 and isinstance(v[1], dict) else v[1] if len(v) > 1 else None


def picture(path):
    im = Image.open(path)
    icc = im.info.get('icc_profile')
    alpha = im.mode in ('RGBA', 'LA', 'P')
    im = im.convert('RGBA') if alpha else im
    if icc and im.mode in ('RGB', 'RGBA', 'CMYK'):
        try:
            im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile('sRGB'), outputMode='RGBA' if im.mode == 'RGBA' else 'RGB')
        except ImageCms.PyCMSError:
            pass
    return im.convert('RGBA')


def props(page):
    tag = re.search(r'<astro-island[^>]*component-url="[^"]*/Release\.[^"]*"[^>]*>', page)[0]
    return {k: revive(v) for k, v in json.loads(html.unescape(re.search(r'\sprops="([^"]*)"', tag)[1])).items()}


def plain(name):
    return re.sub(r'[\W_ー]', '', unicodedata.normalize('NFKC', name)).lower()


def groups():
    page = get(BASE + '/').decode('utf-8')
    css = ''.join(get(urllib.parse.urljoin(BASE, u)).decode('utf-8') for u in re.findall(r'<link rel="stylesheet" href="(/[^"]+\.css)"', page))
    out = {}
    for slug, name in re.findall(r'<a href="/([a-z0-9_-]+)/"[^>]*class="[^"]*NavigationLink--group[^"]*"[^>]*>([^<]+)</a>', page):
        if slug not in out and 'kenshusei' not in slug:
            c = re.search(rf'--color-{slug}-primary:\s*(#[0-9a-fA-F]{{3,6}})', css)
            out[slug] = {'id': slug, 'name': html.unescape(name).strip(), 'color': c[1].lower() if c else '#0080cb'}
    if not out:
        raise ValueError('グループの一覧を読めない。公式サイトの作りが変わったかもしれない')
    return out


def releases(gs, everything):
    """グループごとの、発売ずみのCD。古い順"""
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).date().isoformat()
    items, years, folder, ids = [], set(), None, {}
    for slug in gs:
        p = props(get(f'{BASE}/{slug}/release/').decode('utf-8'))
        ids[slug] = int(p['fixedFilterProps']['selectedGroupIds'][0])
        folder = p['versionDir']
        items += p.get('newRelease') or []
        years |= {int(y) for y in p.get('years') or []}
        time.sleep(.2)
    this = datetime.date.today().year
    for y in sorted(y for y in years | {this} if everything or y >= this - 1):
        try:
            items += json.loads(get(f'{BASE}/json/{folder}/{y}_releases.json'))['items']
        except urllib.error.HTTPError as e:  # 年の初めは、まだその年のデータがない
            if e.code != 404:
                raise
        time.sleep(.2)
    if not items:
        raise ValueError('CDの一覧を読めない。公式サイトの作りが変わったかもしれない')
    out = {}
    for slug, g in gs.items():
        names = [plain(n) for n in [re.sub(r"['’]\d\d$", '', g['name']), *OLD_NAMES.get(slug, [])]]
        seen, out[slug] = set(), []
        for r in sorted(items, key=lambda r: (r.get('date') or '', r['id'])):
            kind, artist, title = (r.get('category') or [''])[0], r.get('releaseName') or '', r.get('title') or ''
            if (ids[slug] in map(int, r.get('artistsSearch') or []) and (r.get('image') or {}).get('url') and '' < (r.get('date') or '') <= today
                    and (kind == 'ep' or kind in ('single', 'album') and (r.get('categoryLabel') or '').startswith('CD'))
                    and any(n in plain(artist) for n in names) and not re.search(r'[×&＆]|V\.A', artist) and not SKIP.search(title)
                    and plain(title) not in seen):
                seen.add(plain(title))
                out[slug].append({'id': str(r['id']), 'title': title, 'kind': kind, 'image': urllib.parse.urljoin(BASE, r['image']['url'])})
    return out


def normal(page):
    """CDのページから、通常盤のジャケ写の場所を読む。通常盤Aがあれば A。盤が分かれていなければ None"""
    ed = re.findall(r'ReleaseItemGallery__image"><img src="([^"]+)"[^>]*></div><a [^>]*ReleaseItemGallery__name[^>]*>([^<]*)<', page)
    ed = [(re.sub(r'\W', '', unicodedata.normalize('NFKC', html.unescape(name))), url) for url, name in ed if '通常' in name and 'placeholder' not in url]  # placeholder は「Now Printing」の絵
    return min(ed, key=lambda e: 0 if re.search(r'通常盤A', e[0]) else 1 if e[0] == '通常盤' else 2)[1] if ed else None


def cover(id, image=None):
    """ジャケ写を1枚取ってくる。image は盤が分かれていないCDの絵"""
    url = normal(get(f'{BASE}/release/{id}/').decode('utf-8')) or image
    if not url:
        return None
    im = picture(io.BytesIO(get(urllib.parse.urljoin(BASE, url))))
    im = Image.alpha_composite(Image.new('RGBA', im.size, 'white'), im).convert('RGB')
    size = min(480, *im.size)
    return ImageOps.fit(im, (size, size), Image.LANCZOS)


def to_normal(d, folder):
    """前に入れたジャケ写を、通常盤の絵に取りかえる(最初の1回だけ)。取れなかった数を返す"""
    def one(f):
        try:
            im = cover(f)
            if im:
                im.save(folder / f'{f}.webp', quality=88, method=6)
            return 0
        except OSError as e:
            print(f'{f} の通常盤のジャケ写を取れなかった({e})')
            return 1
    with ThreadPoolExecutor(4) as pool:
        bad = sum(pool.map(one, d['files']))
    if not bad:
        d['normal'] = 1
    return bad


def webp(im, quality):
    buf = io.BytesIO()
    im.save(buf, 'WEBP', quality=quality, method=6)
    return 'data:image/webp;base64,' + base64.b64encode(buf.getvalue()).decode()


def sheet(folder, files, cols, cell):
    out = Image.new('RGB', (cols * cell, -(-len(files) // cols) * cell), 'white')
    for i, f in enumerate(files):
        out.paste(Image.open(folder / f'{f}.webp').convert('RGB').resize((cell, cell), Image.LANCZOS), (i % cols * cell, i // cols * cell))
    return out


def fill_kinds(d, found):
    """CDの種類(single・album・ep)を、files と同じ順にそろえる。変わったら True"""
    if len(d.get('kinds', [])) == len(d['files']):
        return False
    ids, titles = {r['id']: r['kind'] for r in found}, {plain(r['title']): r['kind'] for r in found}
    d['kinds'] = [ids.get(f) or titles.get(plain(n)) or 'single' for f, n in zip(d['files'], d['names'])]
    return True


def dump(v):
    return json.dumps(v, ensure_ascii=False, separators=(',', ':'))


def main():
    gs, jk, failed = groups(), ROOT / 'jk', 0
    jk.mkdir(exist_ok=True)
    old = {}
    for slug in gs:
        if (jk / f'{slug}.js').exists():
            old[slug] = json.loads((jk / f'{slug}.js').read_text(encoding='utf-8').split('=', 2)[2].strip().rstrip(';'))
    # 種類(シングル・アルバム・EP)をまだ覚えていないCDがあれば、全部の年を読み直す
    everything = '--all' in sys.argv or any(s not in old or len(old[s].get('kinds', [])) != len(old[s]['files']) for s in gs)
    listing = []
    for slug, found in releases(gs, everything).items():
        d, folder, added = old.get(slug) or {'files': [], 'names': [], 'normal': 1}, ROOT / 'img-hello' / slug, 0
        folder.mkdir(parents=True, exist_ok=True)
        have = {plain(t) for t in d['names']}
        kinds = fill_kinds(d, found)
        redo = not d.get('normal')
        if redo:
            failed += to_normal(d, folder)
        for r in found:
            if r['id'] in d['files'] or plain(r['title']) in have:
                continue
            try:
                cover(r['id'], r['image']).save(folder / f"{r['id']}.webp", quality=88, method=6)
            except OSError as e:
                print(f"{gs[slug]['name']}: {r['title']} のジャケ写を取れなかった({e})")
                failed += 1
                continue
            d['files'].append(r['id'])  # いつも最後に足す。順番を変えない
            d['names'].append(r['title'])
            d['kinds'].append(r['kind'])
            added += 1
            if old:
                print(f"{gs[slug]['name']}: 追加 {r['title']}")
        n = len(d['files'])
        print(f"{gs[slug]['name']}: {n}枚(+{added})")
        if not n:
            continue
        if added or redo:
            d['cell'] = 320 if n <= 36 else 256
            d['cols'] = max(2, math.ceil(math.sqrt(n)))
            d['rows'] = max(2, -(-n // d['cols']))
            page = Image.new('RGB', (d['cols'] * d['cell'], d['rows'] * d['cell']), 'white')
            page.paste(sheet(folder, d['files'], d['cols'], d['cell']), (0, 0))
            d['src'] = webp(page, 82)
        if added or redo or kinds:
            (jk / f'{slug}.js').write_text(f'(self.JK ||= {{}})["{slug}"] = {dump(d)};\n', encoding='utf-8', newline='\n')
        # えらぶ画面用の小さい絵。新しいほうから4枚
        last = d['files'][-4:][::-1]
        listing.append({**gs[slug], 'n': n, 'pv': webp(sheet(folder, last, len(last), 96), 78)})
    (jk / 'groups.js').write_text(f'/* ハロプロのグループの一覧。tools/update_jackets.py が作る */\nself.HG = {dump(listing)};\n', encoding='utf-8', newline='\n')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
