# PLATEAUStream の部品（tox）と見本を組む
# PLATEAU の建物（3D Tiles）を、カメラの周りの必要な分だけ裏でダウンロードして描き、GSITerrainStream の地形に重ねる
#
# 使い方（TouchDesigner 2025）:
#   このフォルダに .toe を保存してから、Textport（Alt+T / Option+T）に次の1行を貼って Enter
#   exec(open(project.folder + '/build_plateau.py', encoding='utf-8').read())
#
# /project1/plateau_sample が作られる（同名があれば作り直す）。中の PLATEAUStream が部品、out が結果。
# 地形は tox/GSITerrainStream.tox（GSITerrainStream-TD の部品の写し）を読み込む。
# 部品は tox/PLATEAUStream.tox にも書き出す。
# 見本は東京の新宿の西口（新宿区・渋谷区、LOD2）。
# 出典：国土交通省 PLATEAU（東京都 23 区 3D 都市モデル 2025 年度）を加工して作成。
#       国土地理院「地理院タイル（標高タイル、全国最新写真（シームレス））」を加工して作成

import os

ROOT = globals().get('PL_ROOT', project.folder)
SHADERS = os.path.join(ROOT, 'shaders')
SLOTS = 512         # 同時に描けるタイルの数
GSI_TOX = os.path.join(ROOT, 'tox', 'GSITerrainStream.tox')
problems = []


def setp(o, **kw):
	for name, v in kw.items():
		p = getattr(o.par, name, None)
		if p is None:
			problems.append('{}: パラメータ {} が見つからない'.format(o.path, name))
			continue
		try:
			if isinstance(v, str) and v.startswith('='):
				p.expr = v[1:]
				p.mode = ParMode.EXPRESSION
			else:
				p.val = v
		except Exception as e:
			problems.append('{}.{} = {!r}: {}'.format(o.path, name, v, e))


def at(o, x, y):
	o.nodeX, o.nodeY = int(x), int(y)
	return o


def text_dat(base, name, path, x, y, language='glsl'):
	d = base.create(textDAT, name)
	d.text = open(path, encoding='utf-8').read()
	setp(d, language=language)
	return at(d, x, y)


def num_par(page, name, label, val, lo, hi, integer=False):
	p = (page.appendInt if integer else page.appendFloat)(name, label=label)[0]
	p.normMin, p.normMax = lo, hi
	p.default = p.val = val
	return p


def tidy_labels(comp):
	"""ラベル「名前（説明）」を、ラベル = 名前、ヘルプ（マウスを乗せると出る説明）= 説明 に分ける。
	パラメータの欄が文章になって読みづらいので、ラベルは短い名前だけにする。"""
	for p in comp.customPars:
		lab = p.label
		i = lab.find('（')
		if i > 0 and lab.endswith('）'):
			p.help = lab[i + 1:-1]
			p.label = lab[:i].strip()


def pl_pars(pl):
	# よく使うもの（場所・区・範囲）を PLATEAU ページに、細かい調整を Tune、ファイルの場所を Data に分ける
	s = pl.appendCustomPage('PLATEAU')
	s.appendCOMP('Camera', label='Camera（このカメラの周りを読み込む）')
	p = s.appendStr('Place', label='Place（施設名・地名。Search で、その場所を原点にする。例：東京タワー）')[0]
	p.default = p.val = ''
	s.appendPulse('Search', label='Search（Place を検索して、Origin Lon・Origin Lat に入れる。OpenStreetMap の Nominatim を使う）')
	num_par(s, 'Originlon', 'Origin Lon（原点の経度。GSITerrainStream と同じにする）', 139.6917, 122, 154)
	num_par(s, 'Originlat', 'Origin Lat（原点の緯度）', 35.6896, 20, 46)
	p = s.appendStr('City', label='City（auto = Origin から Range の円の中にある区を自動で選ぶ。または都市の名前を空白で区切って。東京 23 区は区の名前（例：新宿区 渋谷区）、京都市などは都市の名前と Wards）')[0]
	p.default = p.val = 'auto'
	p = s.appendStr('Wards', label='Wards（区の名前（例：京都市なら 中京区 下京区）。空白で区切る。空なら City の全部）')[0]
	p.default = p.val = ''
	p = s.appendStr('Features', label='Features（地物のコード。空白で区切る。bldg = 建物、brid = 橋、veg = 植生、frn = 都市設備、tran = 道路、wtr = 水部、ubld = 地下街 など）')[0]
	p.default = p.val = 'bldg'
	p = s.appendMenu('Lod', label='LOD（建物の作り込み。1 = 箱、2 = 屋根の形、3 = 窓や外まわりまで。無い区は低い LOD に）')[0]
	p.menuNames = ['1', '2', '3']
	p.menuLabels = ['LOD1', 'LOD2', 'LOD3']
	p.default = p.val = '2'
	p = s.appendToggle('Texture', label='Texture（テクスチャ付きの版を使い、タイルの写真を貼る。細かいタイルはまとめずに描く。Non-Commercial 版の TD では画像が 1280×1280 に縮む）')[0]
	p.default = p.val = False
	num_par(s, 'Range', 'Range（近景：これより遠いタイルは描かない。m）', 3000, 500, 50000)
	num_par(s, 'Farrange', 'Far Range（遠景：Range の外から、この距離（m）まで、LOD1 の建物の箱を枝ごとにまとめて描く。Range 以下で遠景なし）', 10000, 0, 30000)
	l = pl.appendCustomPage('Look')
	l.appendMAT('Material', label='Material（建物に使う材質。空なら付属の材質）')
	for n, lab, v in (('Color', 'Color（付属の材質の、建物の色）', (0.78, 0.76, 0.72)),
	                  ('Sky', 'Sky（空と、遠くが溶ける色）', (0.62, 0.72, 0.84))):
		for p, x in zip(l.appendRGB(n, label=lab), v):
			p.default = p.val = x
	for p, x in zip(l.appendXYZ('Sun', label='Sun（光源へ向かう向き）'), (0.5, 0.6, -0.4)):
		p.default = p.val = x
	p = l.appendMenu('Colorby', label='Color By（付属の材質の色分け。None = 一色、Height = 高さ、Usage = 用途）')[0]
	p.menuNames = ['none', 'height', 'usage']
	p.menuLabels = ['None', 'Height', 'Usage']
	p.default = p.val = 'none'
	num_par(l, 'Heightrange', 'Height Range（高さの色分けで、いちばん赤くなる高さ。m）', 150, 10, 600)
	num_par(l, 'Fogdistance', 'Fog Distance（空気遠近の距離。m）', 25000, 1000, 100000)
	t = pl.appendCustomPage('Tune')
	num_par(t, 'Maxerror', 'Max Error（タイルの粗さが、画面で何画素を超えたら細かいタイルにするか）', 16, 1, 64)
	num_par(t, 'Groupradius', 'Group Radius（この半径（m）より狭い枝は、中のいちばん細かいタイルをまとめて 1 つで描く）', 650, 0, 2000)
	num_par(t, 'Loadsperframe', 'Loads Per Frame（1 フレームに読み込みを始めるタイルの数の上限。読み込みは裏で行う）', 6, 1, 32, integer=True)
	num_par(t, 'Screenwidth', 'Screen Width（描く画面の横の画素数）', 1280, 256, 7680, integer=True)
	num_par(t, 'Geoidheight', 'Geoid Height（建物の高さ（楕円体高）から引く m。標高に合わせる）', 37.0, 0, 60)
	d = pl.appendCustomPage('Data')
	d.appendDAT('Tilesets', label='Tilesets（任意。name・url・地物のコード（省略すると bldg）の表。指定すると City・Wards・LOD より優先）')
	p = d.appendFolder('Cachefolder', label='Cache Folder（タイルを保存する所。空なら project.folder/plateau_cache）')[0]
	p.default = p.val = ''
	p = d.appendFolder('Libfolder', label='Lib Folder（DracoPy のある所。空なら project.folder/_lib/mac か win）')[0]
	p.default = p.val = ''
	i = pl.appendCustomPage('Info')
	p = i.appendStr('Status', label='Status（状況）')[0]
	p.readOnly = True


def make_mat(where, name, texture, use_tex):
	"""付属の材質（GLSL MAT）。値は PLATEAUStream のパラメータを式で読む（slot の中に置いても同じ）。"""
	mat = where.create(glslMAT, name)
	for dd in list(mat.docked):
		dd.destroy()
	# シェーダは PLATEAUStream の中の DAT（slot の中から使う時は、1 つ上）
	up = '' if where.name == 'PLATEAUStream' else '../'
	setp(mat, vdat=up + 'material_vertex', pdat=up + 'material_pixel')
	mat.seq.attr.numBlocks = 2
	setp(mat, attr0name='Building', attr0type='float4', attr1name='Tex', attr1type='float3')
	mat.seq.sampler.numBlocks = 1
	setp(mat, sampler0name='sTex', sampler0top=texture, sampler0extendu='hold', sampler0extendv='hold')
	P = 'parent.PLATEAUStream.par.'
	mat.seq.vec.numBlocks = 6
	setp(mat, vec0name='uColor', vec0valuex='=' + P + 'Colorr', vec0valuey='=' + P + 'Colorg', vec0valuez='=' + P + 'Colorb',
	     vec1name='uSun', vec1valuex='=' + P + 'Sunx', vec1valuey='=' + P + 'Suny', vec1valuez='=' + P + 'Sunz',
	     vec2name='uFog', vec2valuex='=' + P + 'Skyr', vec2valuey='=' + P + 'Skyg', vec2valuez='=' + P + 'Skyb',
	     vec2valuew='=' + P + 'Fogdistance',
	     vec3name='uColorBy', vec3valuex='=' + P + 'Colorby.menuIndex', vec3valuey='=' + P + 'Heightrange',
	     vec4name='uTex', vec4valuex=use_tex,
	     vec5name='uClip', vec5valuex='=' + P + 'Range', vec5valuey='=1 if ' + P + 'Farrange > ' + P + 'Range else 0')
	return mat


def build_pl(base):
	pl = base.create(baseCOMP, 'PLATEAUStream')
	pl.par.parentshortcut = 'PLATEAUStream'
	pl_pars(pl)
	tidy_labels(pl)
	text_dat(pl, 'runtime', os.path.join(ROOT, 'scripts', 'plateau_runtime.py'), 0, 400, 'python')
	text_dat(pl, 'convert', os.path.join(ROOT, 'scripts', 'plateau_convert.py'), 200, 400, 'python')
	ex = at(pl.create(executeDAT, 'pl_exec'), 400, 400)
	ex.text = ('# フレームの始めに、要るタイルを決めて読ませる（中身は runtime）\n'
	           'def onFrameStart(frame):\n'
	           '\top(\'runtime\').module.update(parent())\n'
	           '\treturn\n')
	setp(ex, framestart=True, active=True)
	px = at(pl.create(parameterexecuteDAT, 'pl_search'), 400, 250)
	px.text = ('# Search を押したら、Place を検索する（中身は runtime）\n'
	           'def onPulse(par):\n'
	           '\tif par.name == \'Search\':\n'
	           '\t\top(\'runtime\').module.search(parent())\n'
	           '\treturn\n')
	setp(px, op='..', pars='Search', active=True)
	text_dat(pl, 'geo_build', os.path.join(SHADERS, 'pl_geo_build.glsl'), 600, 250)
	d_v = text_dat(pl, 'material_vertex', os.path.join(SHADERS, 'pl_material_vertex.glsl'), 600, 400)
	d_p = text_dat(pl, 'material_pixel', os.path.join(SHADERS, 'pl_material_pixel.glsl'), 800, 400)
	# テクスチャを使わない時の、空の画像
	notex = at(pl.create(constantTOP, 'notex'), 1000, 250)
	setp(notex, colorr=1, colorg=1, colorb=1, alpha=1, outputresolution='custom', resolutionw=4, resolutionh=4)
	make_mat(pl, 'mat', 'notex', 0.0)
	at(pl.op('mat'), 1000, 400)
	# slot：タイル 1 つを描く Geometry COMP。16 列に並べる
	#   geo（Movie File In TOP、形の画像。裏で読む）→ build（GLSL Advanced POP、画像から形を作る。点と三角形の数は runtime が入れる）
	#   ginfo（Info CHOP）：geo を読み終わったかを runtime が見る
	#   tex（Movie File In TOP、タイルの写真）→ tmat（この slot だけの材質。Texture がオンの時に使う）
	for i in range(SLOTS):
		geo = at(pl.create(geometryCOMP, 'slot{}'.format(i)), (i % 16) * 160, -(i // 16) * 140)
		for c in list(geo.children):
			c.destroy()
		gt = geo.create(moviefileinTOP, 'geo')
		# 読み終わるまで待たない（0）。待つ間は前の画像のまま。形の画像は 32bit 浮動小数点で読む
		# 先読みは 1 フレーム（初期値の 3 では、20 ms を超えるフレームが 15 秒で 56〜84 回。1 で 5〜8 回）
		setp(gt, file='', format='rgba32float', frametimeout=0, frametimeoutstrat='keep', prereadframes=1)
		gt.nodeX, gt.nodeY = 0, 0
		gi = geo.create(infoCHOP, 'ginfo')
		setp(gi, op='geo')
		gi.nodeX, gi.nodeY = 0, -150
		# GLSL Advanced POP は入力が要るので、小さな格子を入れる（点と三角形の数は、パラメータで上書きする）
		src = geo.create(gridPOP, 'src')
		setp(src, surftype='triangles', rows=2, cols=2)
		src.nodeX, src.nodeY = 200, 150
		b = geo.create(glsladvancedPOP, 'build')
		for dd in list(b.docked):
			dd.destroy()
		b.inputConnectors[0].connect(src)
		b.nodeX, b.nodeY = 200, 0
		setp(b, computedat='../geo_build', numthreadsmode='outputpoint', ptoutputattrs='P N Tex Color Building',
		     maxpointsmode='custom', maxpoints=3, pointcountinfo='fromparams',
		     maxtrianglesmode='custom', maxtriangles=1, topoinfo='fromparams')
		b.seq.attr.numBlocks = 2
		setp(b, attr0name='custom', attr0customname='Building', attr0numcomps='4', attr1name='color')
		b.seq.vec.numBlocks = 1
		setp(b, vec0name='uFeature', vec0type='vec4', vec0valuex=0)
		b.seq.sampler.numBlocks = 1
		setp(b, sampler0name='sGeo', sampler0top='geo', sampler0filter='nearest')
		b.render = b.display = True
		t = geo.create(moviefileinTOP, 'tex')
		setp(t, file='', frametimeout=0, frametimeoutstrat='keep', prereadframes=1)
		t.nodeX, t.nodeY = 0, -300
		make_mat(geo, 'tmat', 'tex', 1.0)
		# 画像の無いタイル（粗いタイルなど）では、空の白い画像を使う（空の Movie File In を読むと、描かれなかった）
		setp(geo.op('tmat'), sampler0top="=op('tex') if op('tex').par.file.eval() else op('../notex')")
		geo.op('tmat').nodeX, geo.op('tmat').nodeY = 200, -300
		setp(geo, material="=parent().par.Material.eval() or (me.op('tmat') if parent().par.Texture.eval() else parent().op('mat'))")
		geo.render = False
		# 使っていない間は、中の部品をバイパスにしておく（runtime の set_slot が切り替える）
		for o in (gt, b, t):
			o.bypass = True
	return pl


def build():
	parent_comp = op('/project1') or root
	old = parent_comp.op('plateau_sample')
	if old:
		old.destroy()
	base = parent_comp.create(baseCOMP, 'plateau_sample')
	# TDMCP（開発で使う部品）があれば、その右隣に置く
	mcp = parent_comp.op('TDMCP')
	base.nodeX, base.nodeY = (mcp.nodeX + mcp.nodeWidth + 60, mcp.nodeY) if mcp else (0, 0)
	pl = at(build_pl(base), 0, 0)
	os.makedirs(os.path.join(ROOT, 'tox'), exist_ok=True)
	pl.save(os.path.join(ROOT, 'tox', 'PLATEAUStream.tox'))

	# 地形（GSITerrainStream）。原点は PLATEAUStream と同じにする
	gsi = base.loadTox(GSI_TOX)
	gsi.name = 'GSITerrainStream'
	at(gsi, 0, -200)
	setp(gsi, Originlon='=op("PLATEAUStream").par.Originlon', Originlat='=op("PLATEAUStream").par.Originlat')

	# カメラ：新宿の西口（原点 = 都庁）の高層ビルのまわりを、ゆっくり回りながら見る
	rates = at(base.create(constantCHOP, 'rates'), 200, -400)
	setp(rates, const0name='t', const0value=1)
	clock = at(base.create(speedCHOP, 'clock'), 400, -400)
	clock.inputConnectors[0].connect(rates)
	target = at(base.create(nullCOMP, 'target'), 600, -400)
	setp(target, ty=120)
	cam = at(base.create(cameraCOMP, 'cam1'), 400, 0)
	A = "math.radians(op('clock')['t'] * 4)"
	setp(cam, near=2, far=120000, fov=50, viewanglemethod='horzfov', lookat=target.name,
	     tx="=1400 * math.cos({})".format(A), ty=520, tz="=1400 * math.sin({})".format(A))
	setp(pl, Camera=cam.name)
	setp(gsi, Camera=cam.name)
	render = at(base.create(renderTOP, 'render1'), 600, 0)
	setp(render, camera=cam.name, geometry='GSITerrainStream/level* PLATEAUStream/slot*',
	     outputresolution='custom', resolutionw=1280, resolutionh=720, antialias='aa4',
	     bgcolorr="=op('GSITerrainStream').par.Skyr", bgcolorg="=op('GSITerrainStream').par.Skyg",
	     bgcolorb="=op('GSITerrainStream').par.Skyb", bgcolora=1)
	out = at(base.create(nullTOP, 'out'), 800, 0)
	out.inputConnectors[0].connect(render)
	out.viewer = True
	print('----', base.path)
	if problems:
		print('次の設定は手動で確認してください:')
		for p in problems:
			print('  -', p)
	else:
		print('組みました。', base.path + '/out', 'を見てください。')
	return base


build()
