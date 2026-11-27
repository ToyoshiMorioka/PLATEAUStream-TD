# PLATEAU の建物のタイル（3D Tiles の b3dm）を、TouchDesigner の File In POP が読める PLY に変える
# 裏のスレッドで動く（TouchDesigner の部品には触らない）。
#
#   b3dm（28 バイトの頭 → 属性の表 → GLB）
#     ▼ GLB の中の、Draco で圧縮された形を DracoPy で展開する
#     ▼ 頂点（glTF は y が上）を地球中心の座標（ECEF）に直し、CESIUM_RTC の中心を足す
#     ▼ ECEF → 経度・緯度・楕円体高 → GSITerrainStream と同じ世界の座標（x = 東 m、y = 標高 m、z = 南 m）
#       （Web メルカトルを、原点の緯度での 1 m に合わせて伸ばしたもの。地形とぴったり重なる）
#     ▼ 位置・法線・三角形を、バイナリの PLY に書く

import json
import os
import math
import struct

import numpy as np

EARTH = 40075016.686          # 赤道の長さ（m）。GSITerrainStream と同じ
A = 6378137.0                 # WGS84 の長半径
F = 1.0 / 298.257223563
E2 = F * (2.0 - F)
B = A * (1.0 - F)
EP2 = (A * A - B * B) / (B * B)


def mercator(lon, lat):
	"""経度・緯度（度）→ 0〜1 のメルカトル座標（x = 東へ、y = 南へ）。numpy の配列でもよい。"""
	r = np.radians(lat)
	return (lon + 180.0) / 360.0, (1.0 - np.log(np.tan(r) + 1.0 / np.cos(r)) / math.pi) / 2.0


class Frame:
	"""世界の座標の決まり：原点の経度・緯度と、標高の基準のずれ（楕円体高 − 標高 = ジオイド高）。"""

	def __init__(self, lon0, lat0, geoid):
		self.mx0, self.my0 = mercator(lon0, lat0)
		self.C = EARTH * math.cos(math.radians(lat0))
		self.geoid = geoid

	def local(self, lon, lat, h):
		mx, my = mercator(lon, lat)
		return (mx - self.mx0) * self.C, h - self.geoid, (my - self.my0) * self.C


def ecef_to_geodetic(p):
	"""ECEF（m、N×3）→ 経度・緯度（度）、楕円体高（m）。Bowring の式（誤差は mm 以下）。"""
	x, y, z = p[:, 0], p[:, 1], p[:, 2]
	lon = np.arctan2(y, x)
	r = np.hypot(x, y)
	t = np.arctan2(z * A, r * B)
	lat = np.arctan2(z + EP2 * B * np.sin(t) ** 3, r - E2 * A * np.cos(t) ** 3)
	n = A / np.sqrt(1.0 - E2 * np.sin(lat) ** 2)
	h = r / np.cos(lat) - n
	return np.degrees(lon), np.degrees(lat), h


COMPONENT = {'BYTE': 'b', 'UNSIGNED_BYTE': 'B', 'SHORT': 'h', 'UNSIGNED_SHORT': 'H', 'INT': 'i', 'UNSIGNED_INT': 'I',
             'FLOAT': 'f', 'DOUBLE': 'd'}
NCOMP = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}


def batch_table(data):
	"""b3dm の属性表 → 棟ごとの dict の並び。数値の一部は表の後ろのバイナリに入っているので、そこから読む。
	入れ子の 'attributes'（全部の属性）は大きいので、用途コードだけ取り出して捨てる。値の無い項目も捨てる。"""
	_, _, _, ftj, ftb, btj, btb = struct.unpack_from('<4s6I', data, 0)
	n = json.loads(data[28:28 + ftj].decode('utf-8').strip() or '{}').get('BATCH_LENGTH', 0)
	if not btj or not n:
		return [{} for _ in range(n)]
	bt = json.loads(data[28 + ftj + ftb:28 + ftj + ftb + btj].decode('utf-8'))
	binb = data[28 + ftj + ftb + btj:28 + ftj + ftb + btj + btb]
	rows = [{} for _ in range(n)]
	for key, val in bt.items():
		if key == 'attributes':
			for i, a in enumerate(val[:n]):
				if isinstance(a, dict) and a.get('bldg:usage_code') is not None:
					rows[i]['bldg:usage_code'] = a['bldg:usage_code']
			continue
		if isinstance(val, dict) and 'byteOffset' in val:
			c, k = COMPONENT.get(val.get('componentType')), NCOMP.get(val.get('type'), 1)
			if c is None:
				continue
			vals = struct.unpack_from('<{}{}'.format(n * k, c), binb, val['byteOffset'])
			val = list(vals) if k == 1 else [list(vals[i * k:(i + 1) * k]) for i in range(n)]
		if isinstance(val, list):
			for i, v in enumerate(val[:n]):
				if v is not None:
					rows[i][key] = v
	return rows


def number(v, default=0.0):
	try:
		return float(v)
	except (TypeError, ValueError):
		return default


def read_glb(glb):
	"""GLB → (JSON、BIN)。"""
	jl = struct.unpack_from('<I', glb, 12)[0]
	js = json.loads(glb[20:20 + jl])
	if len(glb) < 28 + jl:
		return js, b''
	bl = struct.unpack_from('<I', glb, 20 + jl)[0]
	return js, glb[28 + jl:28 + jl + bl]


def read_b3dm(data):
	"""タイルの中身 → (GLB の JSON、GLB の BIN、棟の数)。
	b3dm（3D Tiles 1.0。PLATEAU の建物）と、glTF をそのまま入れた .glb（3D Tiles 1.1。PLATEAU の橋など）の両方を読む。"""
	magic = data[:4]
	if magic == b'glTF':
		js, binc = read_glb(data)
		return js, binc, 0
	if magic != b'b3dm':
		raise ValueError('b3dm でも glb でもない')
	_, _, _, ftj, ftb, btj, btb = struct.unpack_from('<4s6I', data, 0)
	ft = json.loads(data[28:28 + ftj].decode('utf-8').strip() or '{}')
	js, binc = read_glb(data[28 + ftj + ftb + btj + btb:])
	return js, binc, ft.get('BATCH_LENGTH', 0)


GL_DTYPE = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}


def accessor(js, binc, index):
	"""glTF の accessor を numpy の配列（要素数 × 成分数）で読む（Draco で圧縮されていない時）。"""
	a = js['accessors'][index]
	k = NCOMP.get(a['type'], 1)
	dt = np.dtype(GL_DTYPE[a['componentType']])
	if 'bufferView' not in a:
		return np.zeros((a['count'], k), dtype=dt)
	bv = js['bufferViews'][a['bufferView']]
	start = bv.get('byteOffset', 0) + a.get('byteOffset', 0)
	stride = bv.get('byteStride', 0) or k * dt.itemsize
	raw = np.frombuffer(binc, dtype=np.uint8, count=stride * (a['count'] - 1) + k * dt.itemsize, offset=start)
	if stride == k * dt.itemsize:
		return raw.view(dt).reshape(a['count'], k)
	rows = np.lib.stride_tricks.as_strided(raw, shape=(a['count'], k * dt.itemsize), strides=(stride, 1))
	return np.ascontiguousarray(rows).view(dt).reshape(a['count'], k)


def node_matrices(js):
	"""メッシュの番号 → glTF の世界の行列（4×4）の並び。節の translation・rotation・scale・matrix をたどる。"""
	def local(nd):
		if 'matrix' in nd:
			return np.array(nd['matrix'], dtype=np.float64).reshape(4, 4).T
		t = np.eye(4)
		t[:3, 3] = nd.get('translation', [0, 0, 0])
		x, y, z, w = nd.get('rotation', [0, 0, 0, 1])
		r = np.eye(4)
		r[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
		             [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
		             [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
		sc = np.diag(list(nd.get('scale', [1, 1, 1])) + [1.0])
		return t @ r @ sc

	out = {}
	nodes = js.get('nodes', [])

	def walk(i, parent):
		m = parent @ local(nodes[i])
		if 'mesh' in nodes[i]:
			out.setdefault(nodes[i]['mesh'], []).append(m)
		for c in nodes[i].get('children', []):
			walk(c, m)

	scenes = js.get('scenes') or [{'nodes': list(range(len(nodes)))}]
	for n in scenes[js.get('scene', 0)].get('nodes', []):
		walk(n, np.eye(4))
	if not out:
		out = {i: [np.eye(4)] for i in range(len(js.get('meshes', [])))}
	return out


def decode_mesh(js, binc):
	"""GLB の中の三角形をすべて展開して、ECEF の位置・ECEF の向きの法線・三角形の番号・頂点ごとの棟の番号にまとめる。
	形は Draco で圧縮されたもの（PLATEAU の建物）と、そのままのもの（橋など）の両方を読む。
	棟の番号は _BATCHID（3D Tiles 1.0）か _FEATURE_ID_0（1.1 の EXT_mesh_features）。"""
	center = np.array(js.get('extensions', {}).get('CESIUM_RTC', {}).get('center', [0.0, 0.0, 0.0]), dtype=np.float64)
	mats = node_matrices(js)
	ps, ns, fs, bs, us, base = [], [], [], [], [], 0
	for mi, mesh in enumerate(js['meshes']):
		for prim in mesh['primitives']:
			if prim.get('mode', 4) != 4:
				continue
			ext = prim.get('extensions', {}).get('KHR_draco_mesh_compression')
			bid = None
			if ext is not None:
				import DracoPy
				bv = js['bufferViews'][ext['bufferView']]
				o = bv.get('byteOffset', 0)
				m = DracoPy.decode(binc[o:o + bv['byteLength']])
				p = np.asarray(m.points, dtype=np.float64).reshape(-1, 3)
				n = np.asarray(m.normals, dtype=np.float64).reshape(-1, 3) if m.normals is not None and len(m.normals) else np.zeros_like(p)
				f = np.asarray(m.faces, dtype=np.int64).reshape(-1, 3)
				uv = np.asarray(m.tex_coord, dtype=np.float64).reshape(-1, 2) if m.tex_coord is not None and len(m.tex_coord) else None
				uid = ext.get('attributes', {}).get('_BATCHID', ext.get('attributes', {}).get('_FEATURE_ID_0'))
				try:
					bid = np.asarray(m.get_attribute_by_unique_id(uid)['data']).reshape(-1) if uid is not None else None
				except Exception:
					bid = None
			else:
				at = prim['attributes']
				p = accessor(js, binc, at['POSITION']).astype(np.float64)
				n = accessor(js, binc, at['NORMAL']).astype(np.float64) if 'NORMAL' in at else np.zeros_like(p)
				f = (accessor(js, binc, prim['indices']).reshape(-1) if 'indices' in prim
				     else np.arange(len(p))).astype(np.int64).reshape(-1, 3)
				uv = accessor(js, binc, at['TEXCOORD_0']).astype(np.float64) if 'TEXCOORD_0' in at else None
				key = '_BATCHID' if '_BATCHID' in at else '_FEATURE_ID_0' if '_FEATURE_ID_0' in at else None
				bid = accessor(js, binc, at[key]).reshape(-1) if key else None
			for mt in mats.get(mi, [np.eye(4)]):
				# 節の行列を掛けてから、glTF（y が上）→ 地球中心の座標（z が北極）：(x, y, z) → (x, −z, y)
				q = p @ mt[:3, :3].T + mt[:3, 3]
				r = n @ mt[:3, :3].T
				ps.append(np.stack([q[:, 0], -q[:, 2], q[:, 1]], axis=1) + center)
				ns.append(np.stack([r[:, 0], -r[:, 2], r[:, 1]], axis=1))
				fs.append(f + base)
				bs.append(np.asarray(bid).astype(np.int64) if bid is not None and len(bid) == len(p) else np.zeros(len(p), dtype=np.int64))
				# UV（テクスチャの無い所は −1）。glTF の UV は画像の上が 0、TouchDesigner は下が 0 なので、v を裏返す
				us.append(np.stack([uv[:, 0], 1.0 - uv[:, 1]], axis=1) if uv is not None and len(uv) == len(p)
				          else np.full((len(p), 2), -1.0))
				base += len(p)
	if not ps:
		return (np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), np.zeros(0, dtype=np.int64),
		        np.zeros((0, 2)))
	return np.concatenate(ps), np.concatenate(ns), np.concatenate(fs), np.concatenate(bs), np.concatenate(us)


def first_image(js, binc):
	"""GLB の中の、最初のテクスチャ画像 → (バイト列、拡張子)。無ければ (None, None)。
	PLATEAU のテクスチャ付きのタイルは、タイルごとに 1 枚の画像（アトラス）に全部の面のテクスチャが入っている。"""
	for im in js.get('images', []):
		if 'bufferView' in im:
			bv = js['bufferViews'][im['bufferView']]
			o = bv.get('byteOffset', 0)
			ext = {'image/webp': '.webp', 'image/png': '.png', 'image/jpeg': '.jpg'}.get(im.get('mimeType'), '.webp')
			return binc[o:o + bv['byteLength']], ext
	return None, None


def metadata_table(js, binc):
	"""3D Tiles 1.1（EXT_structural_metadata）の属性表 → 棟ごとの dict の並び。文字列と数値（SCALAR）だけ読む。"""
	md = js.get('extensions', {}).get('EXT_structural_metadata')
	if not md or not md.get('propertyTables'):
		return []
	tab = md['propertyTables'][0]
	cls = md.get('schema', {}).get('classes', {}).get(tab.get('class'), {}).get('properties', {})
	n = tab.get('count', 0)
	rows = [{} for _ in range(n)]

	def view(i):
		bv = js['bufferViews'][i]
		o = bv.get('byteOffset', 0)
		return binc[o:o + bv['byteLength']]

	for key, prop in tab.get('properties', {}).items():
		sch = cls.get(key, {})
		try:
			if sch.get('type') == 'STRING':
				offs = np.frombuffer(view(prop['stringOffsets']), dtype={'UINT8': np.uint8, 'UINT16': np.uint16, 'UINT64': np.uint64}
				                     .get(prop.get('stringOffsetType', 'UINT32'), np.uint32))
				raw = view(prop['values'])
				vals = [raw[int(offs[i]):int(offs[i + 1])].decode('utf-8') for i in range(n)]
			elif sch.get('type') == 'SCALAR':
				dt = {'INT8': np.int8, 'UINT8': np.uint8, 'INT16': np.int16, 'UINT16': np.uint16, 'INT32': np.int32,
				      'UINT32': np.uint32, 'INT64': np.int64, 'UINT64': np.uint64, 'FLOAT32': np.float32,
				      'FLOAT64': np.float64}[sch.get('componentType', 'FLOAT32')]
				vals = np.frombuffer(view(prop['values']), dtype=dt)[:n].tolist()
			else:
				continue
		except Exception:
			continue
		nodata = sch.get('noData')
		for i, v in enumerate(vals):
			if v is not None and v != nodata and key != 'attributes':
				rows[i][key.replace('_', ':', 1) if key.startswith(('bldg_', 'brid_', 'uro_', 'core_', 'tran_', 'veg_', 'frn_')) else key] = v
	return rows


def to_local(frame, pe, ne):
	"""ECEF の位置と法線 → 世界の座標（x = 東、y = 標高、z = 南）。"""
	lon, lat, h = ecef_to_geodetic(pe)
	x, y, z = frame.local(lon, lat, h)
	pos = np.stack([x, y, z], axis=1)
	# 法線は、タイルの真ん中での東・上・北の向きで分ける（タイルは 1 km 程度なので、場所による違いは小さい）
	lo, la = math.radians(float(lon.mean())), math.radians(float(lat.mean()))
	east = np.array([-math.sin(lo), math.cos(lo), 0.0])
	north = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
	up = np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])
	nrm = np.stack([ne @ east, ne @ up, -(ne @ north)], axis=1)
	return pos, nrm


def write_ply(path, pos, nrm, faces, color=None):
	"""color は頂点ごとの 4 つの値。File In POP は色（red・green・blue・alpha）を、小数のまま Color に読む
	（0〜1 に丸めない）ので、棟の値を運ぶのに使う。"""
	v = np.zeros(len(pos), dtype=[('x', '<f4'), ('y', '<f4'), ('z', '<f4'), ('nx', '<f4'), ('ny', '<f4'), ('nz', '<f4'),
	                              ('red', '<f4'), ('green', '<f4'), ('blue', '<f4'), ('alpha', '<f4')])
	v['x'], v['y'], v['z'] = pos[:, 0], pos[:, 1], pos[:, 2]
	v['nx'], v['ny'], v['nz'] = nrm[:, 0], nrm[:, 1], nrm[:, 2]
	if color is not None:
		v['red'], v['green'], v['blue'], v['alpha'] = color[:, 0], color[:, 1], color[:, 2], color[:, 3]
	f = np.zeros(len(faces), dtype=[('n', 'u1'), ('i', '<i4', (3,))])
	f['n'] = 3
	f['i'] = faces
	head = ('ply\nformat binary_little_endian 1.0\nelement vertex {}\n'
	        'property float x\nproperty float y\nproperty float z\nproperty float nx\nproperty float ny\nproperty float nz\n'
	        'property float red\nproperty float green\nproperty float blue\nproperty float alpha\n'
	        'element face {}\nproperty list uchar int vertex_indices\nend_header\n').format(len(v), len(f))
	with open(path, 'wb') as out:
		out.write(head.encode('ascii'))
		out.write(v.tobytes())
		out.write(f.tobytes())


def convert(b3dm_path, ply_path, frame):
	"""b3dm を PLY にする。戻り値：(頂点の数, 三角形の数, 棟の数)。"""
	return convert_many([b3dm_path], ply_path, frame)


def convert_many(b3dm_paths, ply_path, frame, info_path=None, feature=0, uv_path=None, geo_path=None):
	"""いくつかの b3dm を 1 つの PLY にまとめる（細かいタイルをまとめて、1 つの File In POP で読ませるため）。
	頂点の色の欄に、棟の値を入れる：(棟の番号（このまとまりの中で 0 から）、高さ m、用途コード、地物の種類（runtime の FEATURES の番号）)。
	棟ごとの属性（高さ、用途、住所、浸水深など）は info_path に JSON で書く（棟の番号の順）。
	uv_path を渡すと（テクスチャを使う時。タイル 1 つだけの時に限る）、UV を位置の欄に入れた PLY（x = u、y = v）と、
	テクスチャの画像（uv_path と同じ名前、拡張子は画像の形式）も書く。File In POP は PLY の UV を読まないので、
	UV は同じ並びの別の PLY で運び、部品の中で Tex 属性に移す。戻り値の 4 つ目は画像のファイル名（無ければ None）。
	geo_path を渡すと、PLY の代わりに形の画像（EXR。write_geo）を書き、info_path には頂点の数と棟の属性を書く。"""
	ps, ns, fs, cs, uvs, rows, base, image = [], [], [], [], [], [], 0, None
	for path in b3dm_paths:
		with open(path, 'rb') as f:
			data = f.read()
		js, binc, _ = read_b3dm(data)
		table = batch_table(data) if data[:4] == b'b3dm' else metadata_table(js, binc)
		pe, ne, faces, bid, uv = decode_mesh(js, binc)
		pos, nrm = to_local(frame, pe, ne) if len(pe) else (pe, ne)
		first = len(rows)
		rows.extend(table)
		vals = np.array([[first + i, number(r.get('bldg:measuredHeight')), number(r.get('bldg:usage_code')), feature]
		                 for i, r in enumerate(table)] or [[first, 0, 0, feature]], dtype=np.float64)
		ps.append(pos)
		ns.append(nrm)
		fs.append(faces + base)
		cs.append(vals[np.clip(bid, 0, len(vals) - 1)] if len(pos) else np.zeros((0, 4)))
		uvs.append(uv)
		if uv_path and image is None:
			img, ext = first_image(js, binc)
			if img:
				image = os.path.splitext(uv_path)[0] + ext
				with open(image, 'wb') as f:
					f.write(img)
		base += len(pos)
	faces_all = np.concatenate(fs)
	if geo_path:
		# 三角形ごとに頂点を並べ直して（頂点を共有している時もばらばらにして）、画像に入れる
		idx = faces_all.reshape(-1)
		pos_all, uv_all, val_all = np.concatenate(ps), np.concatenate(uvs), np.concatenate(cs)
		if feature >= FAR_FEATURE:
			# 遠景（LOD1 の箱）：UV の代わりに、建物の中心（x, z）を入れる。表示の側で、中心が近景の範囲（Range）の内側の
			# 建物を描かないのに使う（近景の LOD2 と重ならないように。建物の途中で切らない）
			b_id = val_all[:, 0].astype(np.int64)
			cnt = np.maximum(np.bincount(b_id), 1)
			cx = np.bincount(b_id, pos_all[:, 0]) / cnt
			cz = np.bincount(b_id, pos_all[:, 2]) / cnt
			uv_all = np.stack([cx[b_id], cz[b_id]], axis=1)
		count = write_geo(geo_path, pos_all[idx], uv_all[idx], val_all[idx])
		if info_path:
			with open(info_path, 'w', encoding='utf-8') as f:
				json.dump({'count': count, 'rows': rows}, f, ensure_ascii=False)
		return count, len(faces_all), len(rows), image
	if uv_path:
		uv = np.concatenate(uvs)
		write_ply(uv_path, np.concatenate([uv, np.zeros((len(uv), 1))], axis=1), np.zeros((len(uv), 3)), faces_all)
	write_ply(ply_path, np.concatenate(ps), np.concatenate(ns), faces_all, np.concatenate(cs))
	if info_path:
		with open(info_path, 'w', encoding='utf-8') as f:
			json.dump(rows, f, ensure_ascii=False)
	return base, sum(len(f) for f in fs), len(rows), image


# ---------- 形を画像（EXR）に入れる（Movie File In TOP が裏で読めるようにするため）
#
# File In POP は描画と同じ流れでファイルを読むので、読むたびに描画が止まる（4.5 MB で 17 ms）。
# Movie File In TOP は画像を裏で読むので止まらない。そこで、形を 32bit 浮動小数点の画像に入れ、
# GLSL Advanced POP で画像から形を作る。三角形はばらばらに持つ（PLATEAU の形は、もともと頂点を共有していない）
#
#   1 頂点 = 横に並んだ 2 画素。1 行に GEO_PER_ROW 頂点（Non-Commercial 版の TouchDesigner は画像が 1280×1280 まで）
#     画素 A：(x, y, z, u)    画素 B：(v, 棟の番号, 高さ, 用途コード)    （UV の無い面は u・v = −1）
#   法線は入れない（三角形の 3 点から GPU で求める）。地物の種類は、まとまりごとに 1 つなので画像には入れない
#   画像の上の行から順に、頂点 0, 1, 2, … を入れる

GEO_WIDTH = 1280
FAR_FEATURE = 20        # 遠景（LOD1 の箱をまとめたもの）の地物の番号。runtime の FEATURES と同じ
GEO_PER_ROW = GEO_WIDTH // 2
GEO_MAX = GEO_PER_ROW * 1280


def write_exr(path, rgba):
	"""圧縮なしの OpenEXR（32bit 浮動小数点、RGBA）を書く。rgba は (高さ, 幅, 4)。上の行が画像の上。"""
	h, w = rgba.shape[:2]

	def attr(name, typ, data):
		return name.encode() + b'\0' + typ.encode() + b'\0' + struct.pack('<i', len(data)) + data

	ch = b''.join(c.encode() + b'\0' + struct.pack('<iB3xii', 2, 0, 1, 1) for c in 'ABGR') + b'\0'
	head = (struct.pack('<ii', 20000630, 2)
	        + attr('channels', 'chlist', ch)
	        + attr('compression', 'compression', b'\0')
	        + attr('dataWindow', 'box2i', struct.pack('<4i', 0, 0, w - 1, h - 1))
	        + attr('displayWindow', 'box2i', struct.pack('<4i', 0, 0, w - 1, h - 1))
	        + attr('lineOrder', 'lineOrder', b'\0')
	        + attr('pixelAspectRatio', 'float', struct.pack('<f', 1.0))
	        + attr('screenWindowCenter', 'v2f', struct.pack('<2f', 0.0, 0.0))
	        + attr('screenWindowWidth', 'float', struct.pack('<f', 1.0))
	        + b'\0')
	line = 8 + w * 4 * 4
	start = len(head) + 8 * h
	offsets = np.arange(h, dtype=np.uint64) * line + start
	data = np.asarray(rgba, dtype='<f4')
	# 1 行ごと：行番号、大きさ、チャンネルの名前の順（A, B, G, R）に、その行の全部の画素
	planes = np.stack([data[:, :, 3], data[:, :, 2], data[:, :, 1], data[:, :, 0]], axis=1)   # (h, 4, w)
	rows = np.zeros(h, dtype=[('y', '<i4'), ('n', '<i4'), ('px', '<f4', (4 * w,))])
	rows['y'] = np.arange(h)
	rows['n'] = w * 4 * 4
	rows['px'] = planes.reshape(h, 4 * w)
	with open(path, 'wb') as f:
		f.write(head)
		f.write(offsets.astype('<u8').tobytes())
		f.write(rows.tobytes())


def write_geo(path, pos, uv, vals):
	"""形の画像を書く。戻り値：頂点の数（GEO_MAX を超えた分は捨てる）。"""
	n = min(len(pos), GEO_MAX - GEO_MAX % 3)
	n -= n % 3
	rows = max(1, -(-n // GEO_PER_ROW))
	img = np.zeros((rows * GEO_PER_ROW, 2, 4), dtype=np.float32)
	img[:n, 0, :3] = pos[:n]
	img[:n, 0, 3] = uv[:n, 0]
	img[:n, 1, 0] = uv[:n, 1]
	img[:n, 1, 1:4] = vals[:n, :3]
	write_exr(path, img.reshape(rows, GEO_WIDTH, 4))
	return n
