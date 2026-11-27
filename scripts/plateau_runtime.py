# PLATEAUStream の中で毎フレーム動く処理（PLATEAUStream の中の DAT「runtime」に入る）
# pl_exec（Execute DAT）が、フレームの始めに update(PLATEAUStream) を呼ぶ。
#
#   ・Tilesets の表にある 3D Tiles（PLATEAU の建物。区ごと）の tileset.json を読む
#   ・カメラから見た細かさ（geometricError を画面の画素に直したもの）で、描くタイルを選ぶ
#     細かさが Max Error（画素）を超えるタイルは、子のタイル（もっと細かい）に置き換える（REPLACE）。
#     子がまだ揃っていない間は、親を描き続ける
#   ・要るタイルは、裏のスレッドでダウンロードし、PLY に変える（plateau_convert）。
#     読み込みは File In POP に任せる（Python で形を作ると描画が止まるため）
#   ・タイルは、slot0〜（Geometry COMP。中に File In POP）に割り当てる。描かない slot は描画から外す
#
# 世界の座標は GSITerrainStream と同じ：x = 東（m）、y = 標高（m）、z = 南（m）。原点は Origin の経度・緯度

import math
import os
import queue
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = 'SPEKTRA-PLATEAUStream/0.1'
FAR_GROUP = 1500.0      # 遠景をまとめる枝の半径の上限（m）。2500 にすると 1 単位の頂点が上限（81.9 万。画像 1280×1280）を超え、建物が抜けた
MAX_LOADING = 3         # 同時に読み込む形の画像の数の上限（多くの EXR を同時に読み始めた時に、TouchDesigner が
                        # EXR を読む所（libEXR）で落ちた（2026-11-26）。同時に読む数を絞る）
_STATE = {}       # 部品ごとの状態（.toe には保存しない）


def convert_module(pl):
	"""plateau_convert（中の DAT「convert」）と、DracoPy の場所（Lib Folder）を読み込む。"""
	lib = pl.par.Libfolder.eval() or os.path.join(project.folder, '_lib', 'win' if sys.platform.startswith('win') else 'mac')
	if lib not in sys.path:
		sys.path.insert(0, lib)
	return pl.op('convert').module


# ---------- 裏のスレッド（ダウンロードと変換。TouchDesigner の部品には触らない）

class Worker:
	def __init__(self, workers=4):
		self.todo = queue.Queue()
		self.done = queue.Queue()
		self.pending = set()
		self.wanted = None        # 今も要るタイル。None なら全部やる。要らなくなったものは、順番が来ても飛ばす
		self.lock = threading.Lock()
		self.ssl = None
		for _ in range(workers):
			threading.Thread(target=self._work, daemon=True).start()

	def request(self, key, job):
		with self.lock:
			if key in self.pending:
				return
			self.pending.add(key)
		self.todo.put((key, job))

	def finished(self):
		out = []
		while True:
			try:
				out.append(self.done.get_nowait())
			except queue.Empty:
				break
		with self.lock:
			for key, _ in out:
				self.pending.discard(key)
		return out

	def fetch_context(self):
		# TouchDesigner の Python（macOS）は OS のルート証明書を見つけられないので、付属の certifi を使う
		import ssl
		try:
			import certifi
			self.ssl = ssl.create_default_context(cafile=certifi.where())
		except Exception:
			self.ssl = ssl.create_default_context()

	def fetch(self, url, path):
		if os.path.exists(path):
			return
		if self.ssl is None:
			self.fetch_context()
		req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
		with urllib.request.urlopen(req, timeout=60, context=self.ssl) as r:
			data = r.read()
		os.makedirs(os.path.dirname(path), exist_ok=True)
		with open(path + '.part', 'wb') as f:
			f.write(data)
		os.replace(path + '.part', path)    # 書きかけのファイルを読まないように

	def _work(self):
		while True:
			key, job = self.todo.get()
			wanted = self.wanted
			if 'geo' in job and wanted is not None and key not in wanted:
				self.done.put((key, 'skip'))
				continue
			try:
				if 'geo' in job:
					for url, path in job['parts']:
						self.fetch(url, path)
					geo = job['geo']
					base = geo[:-4]
					os.makedirs(os.path.dirname(geo), exist_ok=True)
					tmp = base + '.part.exr'
					# 形の画像（EXR）・棟の属性（.json）・頂点の数（.n）・写真（_uv.webp など。テクスチャを使う時）を書く。
					# 画像が最後（画像があれば、ほかもそろっている）
					count = job['convert'].convert_many([path for _, path in job['parts']], None, job['frame'], base + '.json',
					                                    job.get('feature', 0), job.get('uv'), tmp)[0]
					with open(base + '.n', 'w') as f:
						f.write(str(count))
					os.replace(tmp, geo)
				else:
					self.fetch(job['url'], job['path'])
				self.done.put((key, 'ok'))
			except Exception as e:
				self.done.put((key, 'error: {}'.format(e)))


_WORKER = None


def worker():
	global _WORKER
	if _WORKER is None:
		_WORKER = Worker()
	return _WORKER


# ---------- ファイルの場所

def cache_dir(pl):
	d = pl.par.Cachefolder.eval()
	return d if d else os.path.join(project.folder, 'plateau_cache')


def short_path(p):
	"""project.folder の中なら、そこからの相対パスにする（.toe を別の所へ写しても、ファイル名が切れない）。"""
	try:
		r = os.path.relpath(p, project.folder)
	except ValueError:
		return p
	return p if r.startswith('..') else r.replace(os.sep, '/')


def frame_key(pl):
	"""PLY は原点と標高の基準で変わるので、それごとに別のフォルダに置く。"""
	return 'geo1_{:.5f}_{:.5f}_{:.1f}'.format(pl.par.Originlon.eval(), pl.par.Originlat.eval(), pl.par.Geoidheight.eval())


# ---------- タイルの木

class Node:
	__slots__ = ('id', 'uri', 'error', 'center', 'radius', 'children', 'ply', 'b3dm', 'url', 'leaves')


def load_tileset(pl, conv, name, url, frame):
	"""tileset.json → Node の並び（0 番が根）。境界（region。ラジアン）は、世界の座標の中心と半径に直す。
	中身が別の tileset.json のタイル（外部タイルセット）は、その木をつないで読む。"""
	import json
	top = url.rsplit('/', 1)[0] + '/'

	def local_path(u):
		"""URL → 保存先。いちばん上の tileset.json と同じフォルダの物はその下に、ほかは URL の道筋で。"""
		rel = u[len(top):] if u.startswith(top) else urllib.parse.urlparse(u).path.lstrip('/')
		return os.path.join(cache_dir(pl), name, *rel.split('/'))

	def read_json(u):
		path = local_path(u)
		worker().fetch(u, path)       # 小さい（数十 KB）ので、ここで待つ
		with open(path, encoding='utf-8') as f:
			return json.load(f)

	nodes = []

	def walk(t, base, depth):
		n = Node()
		n.id = len(nodes)
		nodes.append(n)
		w, s, e, nn, h0, h1 = t['boundingVolume']['region']
		corners = [frame.local(math.degrees(lo), math.degrees(la), h) for lo in (w, e) for la in (s, nn) for h in (h0, h1)]
		c = [sum(v[i] for v in corners) / len(corners) for i in range(3)]
		n.center = c
		n.radius = max(math.dist(c, v) for v in corners)
		n.error = t.get('geometricError', 0.0)
		n.uri = None
		n.children = []
		uri = t.get('content', {}).get('uri') or t.get('content', {}).get('url')
		if uri:
			u = urllib.parse.urljoin(base, uri)
			if u.split('?')[0].endswith('.json'):
				if depth < 4:
					sub = read_json(u)
					n.children.append(walk(sub['root'], u.rsplit('/', 1)[0] + '/', depth + 1))
			else:
				n.uri, n.url = uri, u
				n.b3dm = local_path(u)
				rel = os.path.relpath(n.b3dm, os.path.join(cache_dir(pl), name))
				n.ply = os.path.join(cache_dir(pl), name, frame_key(pl), os.path.splitext(rel)[0] + '.ply')
		n.children += [walk(ch, base, depth) for ch in t.get('children', [])]
		return n.id

	walk(read_json(url)['root'], top, 0)
	# 枝ごとに、中のいちばん細かいタイル（子の無い、中身のあるタイル）を集めておく（まとめて描く時に使う）
	for n in reversed(nodes):
		n.leaves = [n] if not n.children and n.uri else [l for c in n.children for l in nodes[c].leaves]
	return nodes


# 読める地物（PLATEAU の 3D Tiles）。コード → (番号（Building 属性の w に入れる）、名前)
# 浸水想定区域などの災害の面（fld、htd、tnm、ifld、rfld）は地面を覆うので、半透明に描けるまで対象にしない
FEATURES = {'bldg': (0, '建物'), 'tran': (1, '道路'), 'brid': (2, '橋'), 'veg': (3, '植生'), 'frn': (4, '都市設備'),
            'wtr': (5, '水部'), 'ubld': (6, '地下街'), 'gen': (7, '汎用'), 'cons': (8, '構造物'), 'trk': (9, '徒歩道'),
            'squr': (10, '広場'), 'unf': (11, '地下埋設物'),
            'far': (20, '遠景')}     # 遠景：LOD1 の建物を枝ごとにまとめたもの（Features には書かない。Far Range で使う）


CATALOG_URL = 'https://api.plateauview.mlit.go.jp/datacatalog/plateau-datasets'


def catalog(pl, st):
	"""PLATEAU のデータカタログ（約 10 MB）。初めは裏でダウンロードし、届くまでは None。
	保存したものを使い続けるので、新しい年度のデータを使う時は Cache Folder の catalog.json を消す。"""
	if 'catalog' in st:
		return st['catalog']
	path = os.path.join(cache_dir(pl), 'catalog.json')
	if not os.path.exists(path):
		worker().request(('catalog',), {'url': CATALOG_URL, 'path': path})
		return None
	import json
	with open(path, encoding='utf-8') as f:
		data = json.load(f)
	# 地物の 3D Tiles の、種類・区・LOD・テクスチャごとに、いちばん新しい年度だけ
	# （latest_datasets の URL は、本物の tileset.json を包むだけのファイルを指すので使わない）
	best = {}
	for d in data.get('datasets', []):
		if d.get('type_en') not in FEATURES or d.get('format') != '3D Tiles' or not d.get('url'):
			continue
		k = (d.get('type_en'), d.get('city_code'), d.get('ward_code'), str(d.get('lod')), bool(d.get('texture')))
		if k not in best or int(d.get('year') or 0) > int(best[k].get('year') or 0):
			best[k] = d
	st['catalog'] = list(best.values())
	return st['catalog']


GEOCODER = 'https://mreversegeocoder.gsi.go.jp/reverse-geocoder/LonLatToAddress?lat={lat:.6f}&lon={lon:.6f}'


def auto_codes(pl, st, conv):
	"""City が auto の時：原点から Range の円の中にある市区町村の番号を、国土地理院の
	逆ジオコーダ（緯度経度 → 市区町村）で調べる。調べる点は、円の中に格子状に（間隔は Range の 1/6、1 km 以上）。
	裏のスレッドで、近い点から順に調べる。見つかった区から先に返し、何も見つかっていない間は None。
	番号は PLATEAU のカタログの city_code・ward_code と同じ（例：新宿区 13104、京都市下京区 26106）。
	結果は Cache Folder の geocode.json にも残す（同じ場所・同じ Range なら、次からは調べない）。"""
	import json
	# 遠景を使う時は、Far Range の円の中の区まで
	lon0, lat0, r = pl.par.Originlon.eval(), pl.par.Originlat.eval(), max(pl.par.Range.eval(), pl.par.Farrange.eval())
	key = '{:.5f},{:.5f},{:.0f}'.format(lon0, lat0, r)
	memo = st.setdefault('geocode', {})
	path = os.path.join(cache_dir(pl), 'geocode.json')
	if not memo and os.path.exists(path):
		try:
			with open(path, encoding='utf-8') as f:
				memo.update(json.load(f))
		except Exception:
			pass
	if key in memo:
		return memo[key]

	def wider():
		# 同じ原点で、もっと広い Range を調べた結果（区は多めになるが、描くのは Range の中だけなので困らない）
		best = None
		for k2, v in memo.items():
			parts = k2.split(',')
			if not k2.startswith('pt:') and len(parts) == 3 and parts[:2] == key.split(',')[:2] and float(parts[2]) >= r:
				if best is None or float(parts[2]) < best[0]:
					best = (float(parts[2]), v)
		return best[1] if best else None

	partial = st.setdefault('geopartial', {})
	if key in partial:
		return list(partial[key]) or wider()     # 調べている途中：見つかった分だけ
	import time
	if time.time() < st.get('geo_retry', {}).get(key, 0.0):
		return wider()                           # 前に失敗した：少し待ってから調べ直す
	partial[key] = []
	frame = conv.Frame(lon0, lat0, 0.0)
	step = max(1000.0, r / 6.0)
	n = int(r // step)
	pts = []
	for i in range(-n, n + 1):
		for j in range(-n, n + 1):
			d = math.hypot(i, j) * step
			if d > r:
				continue
			mx, my = frame.mx0 + i * step / frame.C, frame.my0 + j * step / frame.C
			pts.append((d, mx * 360.0 - 180.0, math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * my))))))
	pts.sort()
	pts = [(lon, lat) for _, lon, lat in pts]

	def run():
		import time
		codes, failed = [], 0
		w = worker()
		for lon, lat in pts:
			# 点ごとの結果も残して使い回す（約 100 m 単位。国土地理院に何度も問い合わせないため）
			pk = 'pt:{:.3f},{:.3f}'.format(lon, lat)
			c = memo.get(pk)
			if c is None:
				try:
					if w.ssl is None:
						w.fetch_context()
					req = urllib.request.Request(GEOCODER.format(lon=lon, lat=lat), headers={'User-Agent': USER_AGENT})
					with urllib.request.urlopen(req, timeout=15, context=w.ssl) as res:
						c = json.loads(res.read().decode('utf-8')).get('results', {}).get('muniCd') or ''
					memo[pk] = c                 # 海など、市区町村の無い所は '' で返る
				except Exception:
					failed += 1
					c = ''
				time.sleep(0.2)                  # 続けて問い合わせすぎない
			if c and c not in codes:
				codes.append(c)
				partial[key] = list(codes)
		partial.pop(key, None)
		if failed and not codes:
			# 全部失敗した（つながらない、混んでいるなど）：保存せず、30 秒後に調べ直す
			st.setdefault('geo_retry', {})[key] = time.time() + 30.0
			st['geo_error'] = '国土地理院の逆ジオコーダにつながらない（30 秒後に調べ直す）'
			return
		st.pop('geo_error', None)
		memo[key] = codes
		try:
			os.makedirs(os.path.dirname(path), exist_ok=True)
			with open(path, 'w', encoding='utf-8') as f:
				json.dump(memo, f, ensure_ascii=False)
		except Exception:
			pass

	threading.Thread(target=run, daemon=True).start()
	return None


def choose(pl, cat, codes=None):
	"""City・Wards・Features・LOD・Texture から、区と地物ごとの tileset を選ぶ。戻り値：([(name, url, 地物)], 説明の文)。
	欲しい LOD が無い時は、それより低い中でいちばん高い LOD（無ければいちばん低い LOD）にする。
	テクスチャのあり・なしが無い時は、ある方を使う（形は同じ）。"""
	words = lambda t: [w for w in t.replace(',', ' ').replace('、', ' ').split() if w]
	cities = words(pl.par.City.eval())
	wards = words(pl.par.Wards.eval())
	feats = [f for f in words(pl.par.Features.eval()) if f in FEATURES] or ['bldg']
	lod = int(pl.par.Lod.eval())
	tex = bool(pl.par.Texture.eval())
	all_cat = cat
	far_on = pl.par.Farrange.eval() > pl.par.Range.eval()
	cat = [d for d in cat if d.get('type_en') in feats or (far_on and d.get('type_en') == 'bldg')]
	out, notes = [], []
	groups = {}
	if codes is not None:
		# 場所から調べた市区町村の番号で選ぶ（京都市の区は ward_code、東京 23 区は city_code に当たる）
		for d in cat:
			if d.get('ward_code') in codes or (not d.get('ward_code') and d.get('city_code') in codes):
				groups.setdefault(d.get('ward') or d.get('city'), []).append(d)
		cities, wards = [], []
	for city in cities:
		mine = [d for d in cat if d.get('city') == city or d.get('city_code') == city]
		if not mine:
			notes.append('{}：無い'.format(city))
		for d in mine:
			groups.setdefault(d.get('ward') or d.get('city'), []).append(d)
	# 区のある都市（京都市など）は Wards で絞る。東京 23 区のように区そのものが都市の時は、City に並べる
	names = wards or sorted(groups)
	for w in names:
		if not groups.get(w):
			notes.append('{}：無い'.format(w))
			continue
		got = []
		if far_on:
			# 遠景：その区の建物の LOD1（屋根の平らな箱。小さな建物も全部入っていて、三角形が少ない）
			ds = [d for d in groups[w] if d.get('type_en') == 'bldg' and str(d.get('lod')) == '1']
			if ds:
				pick = ([d for d in ds if not d.get('texture')] or ds)[0]
				code = pick.get('ward_code') or pick.get('city_code')
				out.append(('{}_far_lod1'.format(code), pick['url'], 'far'))
		for f in feats:
			ds = [d for d in groups[w] if d.get('type_en') == f]
			if not ds:
				continue
			lods = sorted(set(int(d['lod']) for d in ds if str(d.get('lod', '')).isdigit()))
			lower = [l for l in lods if l <= lod]
			use = lower[-1] if lower else lods[0]
			cand = [d for d in ds if str(d.get('lod')) == str(use)]
			pick = ([d for d in cand if bool(d.get('texture')) == tex] or cand)[0]
			code = pick.get('ward_code') or pick.get('city_code')
			# 建物は、前からの保存先の名前（地物の名前なし）のまま
			name = '{}{}_lod{}{}'.format(code, '' if f == 'bldg' else '_' + f, use, '_tex' if pick.get('texture') else '')
			out.append((name, pick['url'], f))
			label = '{}{}'.format(FEATURES[f][1], use)
			if bool(pick.get('texture')) != tex:
				label += '（テクスチャ{}のみ）'.format('あり' if pick.get('texture') else 'なし')
			got.append(label)
		notes.append('{} {}'.format(w, '・'.join(got) if got else '選んだ地物が無い'))
	if lod > 1:
		notes.append('数字は使った LOD')
	return out, '、'.join(notes)


def tilesets(pl, st, conv):
	"""読む tileset を決め、まだ読んでいない tileset.json を読む。
	Tilesets に表（name、url の 2 列）があればそれを、無ければ City・Wards・LOD・Texture でカタログから選ぶ。"""
	tab = pl.par.Tilesets.eval()
	if tab is not None:
		# 3 列目（任意）は地物のコード（無ければ bldg）
		rows = [(tab[r, 0].val.strip(), tab[r, 1].val.strip(), (tab[r, 2].val.strip() if tab.numCols > 2 else '') or 'bldg')
		        for r in range(1, tab.numRows)]
		rows, note = [r for r in rows if r[0] and r[1]], 'Tilesets の表'
	else:
		cat = catalog(pl, st)
		if cat is None:
			st['wait'] = 'PLATEAU のデータカタログを読み込み中…'
			return None
		codes = None
		if pl.par.City.eval().strip().lower() == 'auto':
			codes = auto_codes(pl, st, conv)
			if codes is None:
				st['wait'] = st.get('geo_error') or 'Origin から Range の中の市区町村を調べ中…'
				return None
		# 区の選び直しは、パラメータか調べた区が変わった時だけ（カタログは数千件あり、毎フレームだと 1 回 15 ms）
		ckey = (pl.par.City.eval(), pl.par.Wards.eval(), pl.par.Features.eval(), pl.par.Lod.eval(), pl.par.Texture.eval(),
		        pl.par.Farrange.eval() > pl.par.Range.eval(),
		        tuple(codes) if codes is not None else None)
		if st.get('choose_key') != ckey:
			st['choose_key'], st['choose'] = ckey, choose(pl, cat, codes)
		rows, note = st['choose']
		if codes is not None:
			note = 'auto：' + (note or 'このあたりに PLATEAU の建物のデータが無い')
			if st.get('geopartial', {}):
				note += '（まわりの区を調べ中）'
	key = (frame_key(pl), tuple(rows))
	if st.get('tskey') != key:
		frame = conv.Frame(pl.par.Originlon.eval(), pl.par.Originlat.eval(), pl.par.Geoidheight.eval())
		sets = {}
		st['set_type'] = {name: f for name, _, f in rows}
		for name, url, _ in rows:
			try:
				sets[name] = load_tileset(pl, conv, name, url, frame)
			except Exception as e:
				print('PLATEAUStream: {} を読めない: {}'.format(name, e))
		st['tskey'], st['sets'], st['frame'] = key, sets, frame
		st['loaded'], st['units'], st['sel'] = {}, {}, None
	st['note'] = note
	return st['sets']


# ---------- 毎フレーム

def building(pl, slot, index):
	"""棟の属性（dict）を返す。slot は slot の名前か Geometry COMP（Render Pick DAT の結果など）、
	index は Building 属性の x（棟の番号）。見つからなければ None。
	例：op('PLATEAUStream').op('runtime').module.building(op('PLATEAUStream'), 'slot12', 3)['bldg:usage']"""
	import json
	st = _STATE.get(pl.path, {})
	name = slot if isinstance(slot, str) else slot.name
	path = st.get('slot_ply', {}).get(name)        # 形の画像の名前から拡張子を外したもの
	if not path or not os.path.exists(path + '.json'):
		return None
	cache = st.setdefault('info', {})
	if path not in cache:
		if len(cache) > 64:
			cache.clear()
		with open(path + '.json', encoding='utf-8') as f:
			cache[path] = json.load(f)
	rows = cache[path]
	if isinstance(rows, dict):
		rows = rows.get('rows', [])
	i = int(round(index))
	return rows[i] if 0 <= i < len(rows) else None


NOMINATIM = 'https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&countrycodes=jp&accept-language=ja&q={}'


def search(pl):
	"""Place に書いた施設名・地名を、OpenStreetMap の Nominatim で経度・緯度にする（Search ボタンから呼ぶ）。
	裏のスレッドで調べ、結果は次のフレームの update で Origin に入れる。
	Nominatim の利用規約に従い、アプリの名前を名乗り、続けて何度も呼ばない（1 秒に 1 回まで）。
	施設名は国土地理院の住所検索より Nominatim のほうが強い（「東京タワー」で試した）。"""
	import json, time
	st = _STATE.setdefault(pl.path, {})
	place = pl.par.Place.eval().strip()
	if not place:
		st['found'] = ('error', 'Place に施設名・地名を書いてください')
		return
	if time.time() - st.get('searched', 0.0) < 1.0:
		return
	st['searched'] = time.time()
	st['found'] = ('busy', '「{}」を検索中…'.format(place))

	def run():
		try:
			w = worker()
			if w.ssl is None:
				w.fetch_context()
			req = urllib.request.Request(NOMINATIM.format(urllib.parse.quote(place)), headers={'User-Agent': USER_AGENT})
			with urllib.request.urlopen(req, timeout=15, context=w.ssl) as res:
				hits = json.loads(res.read().decode('utf-8'))
			if hits:
				h = hits[0]
				st['found'] = ('ok', float(h['lon']), float(h['lat']), h.get('display_name', place))
			else:
				st['found'] = ('error', '「{}」が見つからない'.format(place))
		except Exception as e:
			st['found'] = ('error', '検索できない: {}'.format(e))

	threading.Thread(target=run, daemon=True).start()


def set_slot(slot, geo, count, image, feature):
	"""slot に読ませるものを入れる。geo = 形の画像、count = 頂点の数、image = 写真、feature = 地物の種類。
	空のものは、中の部品をバイパスにする（空の画像から形を作ろうとしないように。空のファイル名は警告にもなる）。
	バイパスはパラメータの式では切り替わらないので、ここで直接切り替える。"""
	for name, path in (('geo', geo), ('tex', image)):
		o = slot.op(name)
		if o.par.file.eval() != path:
			o.par.file = path
		if o.bypass != (not path):
			o.bypass = not path
	b = slot.op('build')
	if b.bypass != (not geo):
		b.bypass = not geo
	if geo and count:
		# 点と三角形の数（三角形はばらばらなので、点 = 頂点、三角形 = 頂点 / 3）
		if b.par.maxpoints.eval() != count:
			b.par.maxpoints = count
			b.par.maxtriangles = count // 3
		if b.par.vec0valuex.eval() != feature:
			b.par.vec0valuex = feature


def view_test(cam):
	"""カメラの視野の円錐に、単位（中心と半径の球）が入るかを返す関数を作る。
	視野は横の角度（Camera COMP の FOV。横の角度として扱う）と、16:9 の画面の対角で決め、1.15 倍の余裕を持たせる。"""
	m = cam.worldTransform
	p = m * tdu.Position(0, 0, 0)
	f = m * tdu.Vector(0, 0, -1)
	f.normalize()
	th = math.tan(math.radians(max(cam.par.fov.eval(), 1.0)) / 2.0)
	half = math.atan(math.hypot(th, th * 9.0 / 16.0)) * 1.15
	cp = (p.x, p.y, p.z)
	fw = (f.x, f.y, f.z)

	def inside(u):
		c, r = u['center'], u['radius']
		d = (c[0] - cp[0], c[1] - cp[1], c[2] - cp[2])
		dist = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
		if dist <= r:
			return True                       # カメラが球の中
		along = d[0] * fw[0] + d[1] * fw[1] + d[2] * fw[2]
		# 球の中心の向きとカメラの向きの角度が、視野の半分 + 球の見かけの半径（角度）以内なら映る
		ang = math.acos(max(-1.0, min(1.0, along / dist)))
		return ang <= half + math.asin(min(1.0, r / dist))

	return inside


def update(pl):
	st = _STATE.setdefault(pl.path, {})
	found = st.get('found')
	if found and found[0] == 'ok':
		# 見つかった場所を原点にする（地形も、式でつないであれば一緒に動く）
		_, lon, lat, name = found
		pl.par.Originlon, pl.par.Originlat = lon, lat
		st['found'] = ('done', '{}（{:.5f}, {:.5f}）'.format(name.split(',')[0], lon, lat))
	cam = pl.par.Camera.eval()
	if cam is None:
		pl.par.Status = 'Camera に Camera COMP を指定してください'
		return
	conv = convert_module(pl)
	sets = tilesets(pl, st, conv)
	if sets is None:
		worker().finished()
		pl.par.Status = (st['found'][1] + '／' if st.get('found') and st['found'][0] != 'ok' else '') + st.get('wait', '')
		return
	frame = st['frame']
	w = worker()
	for key, state in w.finished():
		if state not in ('ok', 'skip'):
			print('PLATEAUStream:', key, state)
		u = st.get('units', {}).get(key)
		if u is not None:
			u['chk'] = -999                  # 裏の処理が終わった：次に、ファイルがあるかを確かめ直す
	pos = cam.worldTransform * tdu.Position(0, 0, 0)
	cp = (pos.x, pos.y, pos.z)
	# 画面の 1 画素あたりの角度から、geometricError（m）を画素に直す係数
	fov = math.radians(max(cam.par.fov.eval(), 1.0))
	k = pl.par.Screenwidth.eval() / (2.0 * math.tan(fov / 2.0))
	maxerr = pl.par.Maxerror.eval()
	rng = pl.par.Range.eval()
	tex = bool(pl.par.Texture.eval())
	# まとめる広さ。テクスチャを使う時は、画像がタイルごとに 1 枚なので、まとめない
	gr = [0.0 if tex else pl.par.Groupradius.eval()]
	me = [maxerr]                        # 細かさの基準。slot が足りない時は、下で上げる

	units = st.setdefault('units', {})

	def unit(name, nodes, n, group=False):
		"""描く単位：タイル 1 つ（group=False）か、枝 n の中のいちばん細かいタイルをまとめたもの（group=True）。
		細かいタイルは数が多いので（中京区の LOD3 は 2,110 個）、まとめて 1 つの slot で描く。"""
		key = (name, n.id, group)
		u = units.get(key)
		if u is None:
			parts = n.leaves if group else [n]
			base = os.path.splitext(parts[0].ply)[0] + ('_g{}'.format(n.id) if group else '')
			u = units[key] = {'key': key, 'base': base, 'geo': base + '.exr', 'uv': base + '_uv.ply',
			                  'parts': [(c.url, c.b3dm) for c in parts],
			                  'center': n.center, 'radius': n.radius}
		return u

	# テクスチャを使う時は、UV の PLY もそろっていること（テクスチャなしで変換した PLY は、作り直す）
	# 描けるのは「ファイルがそろい、slot に読み込み終わった」単位だけ。読み込み中は、前に描いていた単位を描き続ける
	# （新しい単位は 1 フレームに Loads Per Frame 個ずつしか読まないので、古いほうをすぐ消すと、建物が消えたりついたりした）
	# 形の画像を読み終わっていない slot（waiting）は、まだ描けない
	waiting = st.setdefault('waiting', {})
	loaded_keys = set(v for i, v in st['loaded'].items() if i not in waiting)
	def file_ok(u):
		"""ファイルがそろっているか。一度そろえば覚えておく。無い時は 30 フレームに 1 回だけ確かめ直す
		（毎回確かめると、1 フレームに 3 万回になり、それだけで数十 ms かかった）。"""
		if u.get('ok'):
			return True
		if absTime.frame - u.get('chk', -999) < 30:
			return False
		u['chk'] = absTime.frame
		if os.path.exists(u['geo']):
			u['ok'] = True
			return True
		return False
	ready = lambda u: file_ok(u) and u['key'] in loaded_keys
	show, want, pre = [], [], []
	counting = [False]

	def need(u):
		"""まだ描けない単位：ファイルが無ければ用意を頼み、あれば見えないまま slot に読み込んでおく。"""
		if not file_ok(u):
			want.append(u)
		elif u['key'] not in loaded_keys:
			pre.append(u)

	def keep_under(name, nodes, n):
		"""n がまだ描けない間、n の下で今 slot に読み込んである単位を描き続ける（遠ざかって粗くする時の穴を防ぐ）。"""
		for c in n.children:
			cn = nodes[c]
			for g in (True, False):
				u = units.get((name, cn.id, g))
				if u and u['key'] in loaded_keys:
					show.append(u)
					break
			else:
				keep_under(name, nodes, cn)

	def visit(name, nodes, n):
		d = max(math.dist(cp, n.center) - n.radius, 1.0)
		if d > rng:
			return
		# 細かくするかは、タイルの広さ（半径）が画面で何画素に見えるかで決める（半径の 1/5 を粗さとみなす）。
		# PLATEAU の tileset に書かれた粗さ（geometricError）はタイルごとにばらばら（55〜330）で中身とも合わず、
		# 値の小さいタイルだけ近くでも粗いまま（大きな建物しか無い）になり、街並みに四角い穴が空いた
		sse = n.radius * 0.2 * k / d
		kids = [nodes[c] for c in n.children]
		# 細かくする時は Max Error、粗く戻す時はその 0.6 倍まで下がった時だけ（境目で行き来しないように。
		# PLATEAU の粗いタイルには大きな建物しか入っていないので、行き来すると小さな建物が消えたりついたりした）
		# Max Error を決めるために試しに数える時（counting）は、記録を変えない（変えると本番の選び方がずれて、点滅した）
		fine = st.setdefault('fine', set())
		was = (name, n.id) in fine
		# まとめて描ける枝（Group Radius より狭い）は、まとめても slot は 1 つのままなので、0.5 倍の細かさで
		# まとめた単位（いちばん細かいタイル全部）に切り替える（細かく描く範囲が約 2 倍遠くまで広がる。増えるのは三角形と、
		# 読み込むファイルの大きさ。起動し直した TouchDesigner で 60 fps。長く動かし続けて重くなった TouchDesigner で測ると、
		# 読み込みが何倍も遅く、5〜8 fps に見えたことがある）
		groupable = len(n.leaves) > 1 and n.radius <= gr[0]
		th = me[0] * (0.5 if groupable else 1.0)
		refine = bool(kids) and (sse > th or (was and sse > th * 0.6))
		if not counting[0]:
			if refine and not was:
				fine.add((name, n.id))
			elif not refine and was:
				fine.discard((name, n.id))
		if refine:
			if groupable:
				# 枝が Group Radius より狭い：中のいちばん細かいタイルをまとめた 1 つを描く。揃うまでは n を描く
				# （広さで決めるので、1 つのタイルが大きいデータ（LOD2 など）では、まとめすぎない）
				g = unit(name, nodes, n, True)
				if ready(g):
					show.append(g)
					return
				need(g)
			else:
				# 子（中身のあるもの）が全部揃っていれば子へ、揃うまでは親を描く
				needed = [unit(name, nodes, c) for c in kids if c.uri]
				for u in needed:
					if ready(u):
						pre.append(u)        # 読み込み済み：兄弟がそろうまで、見えないまま slot に残す
					else:
						need(u)
				if all(ready(u) for u in needed):
					for c in kids:
						visit(name, nodes, c)
					return
		if n.uri:
			u = unit(name, nodes, n)
			if ready(u):
				show.append(u)
			else:
				need(u)
				keep_under(name, nodes, n)
		else:
			for c in kids:
				visit(name, nodes, c)

	# ---- 遠景（Range から Far Range まで）：LOD1 の建物を、半径 FAR_GROUP 以下の枝ごとに 1 つにまとめて描く。
	# 細かさは切り替えない（遠景は距離に関係なく、まとめた箱）。近景の範囲（Range）に全部入る枝は描かない
	# （近景と重なる所は、材質が建物の中心で切り分ける）。PLATEAU SDK for Unity の「遠景用に結合したタイルを、
	# 読み込み時に作っておく」考え方と同じ
	far_range = pl.par.Farrange.eval()
	is_far = lambda name: st.get('set_type', {}).get(name) == 'far'

	def visit_far(name, nodes, n):
		d = math.dist(cp[::2], n.center[::2])        # 水平の距離
		if d - n.radius > far_range or d + n.radius < rng:
			return
		if len(n.leaves) > 1 and n.radius <= FAR_GROUP:
			g = unit(name, nodes, n, True)
			if ready(g):
				show.append(g)
			else:
				need(g)
			return
		if not n.children:
			if n.uri:
				u = unit(name, nodes, n)
				if ready(u):
					show.append(u)
				else:
					need(u)
			return
		for c in n.children:
			visit_far(name, nodes, nodes[c])

	# slot が足りない時は、Max Error を 1.5 倍ずつ上げる（遠くを粗いタイルにする）。
	# まとめる広さを広げると、まとめた範囲が遠くまで全部いちばん細かくなり、三角形が増えすぎた（新宿で 2,500 万）。
	# 数えるのは「全部揃った時に描く数」。入れ替えの間は、描く単位と、見えないまま読み込んでおく単位の両方が slot を使うので、
	# 目標は slot の 6 割まで。上限の近くで行き来しないよう、上げる時は 6 割を超えた時、下げる時は 5.5 割に収まる時だけ（4.5 割では厳しすぎて、下げられる時も下がらなかった）。
	# 数えるのは重い（区が多いと 1 回 30 ms、何度も数える）ので、60 フレームに 1 回
	if 'slots' not in st:                     # slot の一覧は 1 回だけ取る（毎回取ると 1 回 10 ms）
		st['slots'] = sorted(pl.findChildren(name='slot*', depth=1, type=geometryCOMP), key=lambda s: int(s.name[4:]))
	nslots = len(st['slots'])    # 近景の取り分（この 6 割）は遠景に関係なく決める。遠景は残りの slot を近い順に使う
	if st.get('me_base') != maxerr:
		st['me_base'], st['me'], st['me_frame'] = maxerr, maxerr, -99
	cur = st['me']
	if absTime.frame - st.get('me_frame', -99) >= 60:
		st['me_frame'] = absTime.frame
		real_ready = ready
		ready = lambda u: True
		counting[0] = True

		def count(m):
			me[0] = m
			show.clear()
			for name, nodes in sets.items():
				if not is_far(name):
					visit(name, nodes, nodes[0])
			return len(show)

		c = count(cur)
		steps = 0
		while c > nslots * 0.6 and steps < 10:
			cur *= 1.5
			c = count(cur)
			steps += 1
		if steps == 0:
			while cur > maxerr * 1.01:
				lower = max(maxerr, cur / 1.5)
				if count(lower) <= nslots * 0.55:
					cur = lower
				else:
					break
		st['me'] = cur
		ready = real_ready
		counting[0] = False
	me[0] = cur
	# 選び直しは 4 フレームに 1 回（区が多いと 1 回 25〜35 ms かかる）。その間は前の結果を使う
	if st.get('sel') is None or absTime.frame - st.get('sel_frame', -99) >= 4:
		st['sel_frame'] = absTime.frame
		show.clear()
		want.clear()
		pre.clear()
		for name, nodes in sets.items():
			if is_far(name):
				visit_far(name, nodes, nodes[0])
			else:
				visit(name, nodes, nodes[0])
		st['far_count'] = sum(1 for u in show + want + pre if is_far(u['key'][0]))
		st['sel'] = (list(show), list(want), list(pre))
	else:
		show[:], want[:], pre[:] = [list(x) for x in st['sel']]
	# 近いタイルから頼む。今要らないものは、裏のスレッドが飛ばす
	want.sort(key=lambda u: math.dist(cp, u['center']) - u['radius'])
	w.wanted = set(u['key'] for u in want)
	for u in want:
		w.request(u['key'], {'parts': u['parts'], 'geo': u['geo'], 'frame': frame, 'convert': conv,
		                     'feature': FEATURES.get(st.get('set_type', {}).get(u['key'][0], 'bldg'), (0,))[0],
		                     'uv': u['uv'] if tex and not is_far(u['key'][0]) else None})

	# slot に割り当てる。今の割り当てで残るものはそのまま、新しいものは空いた slot へ（1 フレームに Loads Per Frame 個まで）
	slots = st['slots']
	loaded = st['loaded']                     # slot の番号 → 描く単位の key
	# 近いものから先に（slot が足りない時は、遠いものが描かれない）
	dist = lambda u: math.dist(cp, u['center']) - u['radius']
	# 近景を先に、遠景を後に（slot が足りない時は遠景の遠いほうから省く）
	prio = lambda u: (1 if is_far(u['key'][0]) else 0, dist(u))
	show.sort(key=prio)
	pre.sort(key=prio)
	# 並べる順：近景の描く単位、近景の先に読み込む単位、遠景の描く単位、遠景の先に読み込む単位。
	# slot の数を超えた分は後ろから省く（その単位が使っていた slot は空く）
	keys = {}
	for far_pass in (0, 1):
		for lst in (show, pre):
			for u in lst:
				if (1 if is_far(u['key'][0]) else 0) == far_pass:
					keys.setdefault(u['key'], u)
	keys = dict(list(keys.items())[:len(slots)])
	visible = set(u['key'] for u in show) & set(keys)
	free = [i for i in range(len(slots)) if loaded.get(i) not in keys]
	have = set(loaded.get(i) for i in range(len(slots)) if loaded.get(i) in keys)
	budget = pl.par.Loadsperframe.eval()
	over = 0
	for key, n in keys.items():
		if key in have:
			continue
		if not free:
			if key in visible:
				over += 1
			continue
		if budget <= 0 or len(waiting) >= MAX_LOADING:
			continue
		i = free.pop(0)
		image = next((n['uv'][:-4] + e for e in ('.webp', '.png', '.jpg') if os.path.exists(n['uv'][:-4] + e)), '') if tex and not is_far(key[0]) else ''
		try:
			with open(n['base'] + '.n') as f:
				count = int(f.read().strip() or 0)
		except (OSError, ValueError):
			count = 0
		feature = FEATURES.get(st.get('set_type', {}).get(key[0], 'bldg'), (0,))[0]
		set_slot(slots[i], short_path(n['geo']), count, short_path(image) if image else '', feature)
		st.setdefault('slot_ply', {})[slots[i].name] = n['base']
		# 形の画像は Movie File In TOP が裏で読む。読み終わるまで（waiting）は描かない。
		# 見えない slot は TouchDesigner が計算しないので、読み込みを始めさせる
		slots[i].op('geo').cook(force=True)
		if tex and image:
			slots[i].op('tex').cook(force=True)
		waiting[i] = max(1, -(-count // 640))         # 読み終わった時の画像の高さ（1 行 640 頂点）
		loaded[i] = key
		budget -= 1
	# 読み終わったかを見る：開き終わり、画像の高さが合っていれば、形を作って描けるようにする
	for i in list(waiting):
		if i not in loaded:
			del waiting[i]
			continue
		s = slots[i]
		g = s.op('geo')
		g.cook(force=True)
		info = s.op('ginfo')
		info.cook(force=True)
		try:
			done = info['open'][0] >= 1 and info['opening'][0] < 1 and int(info['file_resy'][0]) == waiting[i]
		except Exception:
			done = False
		if done:
			s.op('build').cook(force=True)
			del waiting[i]
	# 視野の外の単位は描かない（TouchDesigner は、カメラに映らない Geometry COMP も描いていた。新宿で 2,130 万三角形のうち
	# 1,320 万が視野の外）。単位を包む球が、カメラの視野（対角の角度 + 少しの余裕）の円錐に入るかで判定する
	in_view = view_test(cam)
	for i, s in enumerate(slots):
		on = loaded.get(i) in visible and i not in waiting and in_view(keys[loaded[i]])
		if s.render != on:
			s.render = on
		if loaded.get(i) not in keys and i in loaded:
			del loaded[i]
			waiting.pop(i, None)
			set_slot(s, '', 0, '', 0)
	found = st.get('found')
	head = (found[1] + '／') if found and found[0] in ('busy', 'error', 'done') else ''
	text = head + '{}／描くタイル {} 個／slot {} 個／準備中 {} 個（読み込み中 {}）{}'.format(
		st.get('note', '') + ('／slot に収めるため Max Error を {:.0f} に上げた'.format(me[0]) if me[0] > maxerr * 1.01 else ''), len(visible), len(slots), len(w.pending), len(waiting), '／slot が足りない {} 個'.format(over) if over else '')
	if pl.par.Status.eval() != text:
		pl.par.Status = text
