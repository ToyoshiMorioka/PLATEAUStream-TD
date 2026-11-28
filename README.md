# PLATEAUStream-TD ── PLATEAU の建物を、カメラの周りだけ読み込んで描く（TouchDesigner）

![新宿の西口](docs/images/tokyo_shinjuku.png)

国土交通省 PLATEAU の建物（3D Tiles）を、カメラの周りの必要な分だけ裏でダウンロードして描きます。
地面は [GSITerrainStream-TD](https://github.com/ToyoshiMorioka/GSITerrainStream-TD)（国土地理院の地形）を使い、同じ座標でそのまま重なります。

- 近景は LOD2（屋根の形まで）、遠景は LOD1 の箱をまとめたもので、地平線まで街並みを描く
- 場所は施設名（例：東京タワー）や経度・緯度で決め、まわりの区は自動で選ぶ
- テクスチャ（建物の写真）、高さ・用途での色分け、棟ごとの属性（用途・住所・建物 ID など）を使える
- 読み込みと変換は裏で行い、結果を保存して使い回す。表示は 60 fps を保つ

## 動作環境

- TouchDesigner 2025.33230 で確かめています（macOS、Apple シリコン）。非商用版でも動きます（写真は 1280×1280 に縮みます）
- Python のライブラリ DracoPy が要ります（下の「すぐ試す」で入れる）
- GLSL TOP・GLSL MAT・POP だけで組んでいて、ジオメトリシェーダや OS に依存する機能は使っていません。Windows でも動く作りですが、**Windows ではまだ確かめていません**
- インターネットにつながっていること。初めての場所は、ダウンロードと変換に時間がかかります（新宿で近景 3 km・遠景 10 km をそろえるのに約 35 分、保存は約 25 GB。2 回目からは使い回すので速い）

## すぐ試す

```
1. このリポジトリを clone するか、ZIP でダウンロードする
    ▼
2. DracoPy を _lib/mac（Windows は _lib/win）に入れる（TouchDesigner の Python 3.11 用）
     pip install --target _lib/mac DracoPy==2.2.0 --only-binary :all: --no-deps --python-version 3.11 --platform macosx_11_0_arm64
     pip install --target _lib/win DracoPy==2.2.0 --only-binary :all: --no-deps --python-version 3.11 --platform win_amd64
    ▼
3. PLATEAU_sample.toe を開く。/project1/plateau_sample/out に、新宿の西口（都庁）のまわりを回る絵が出る
    （タイムラインが再生になっていること。止まっていると読み込みも止まる）
```

## 結果（2026-11-25〜26、TouchDesigner 2025.33230、macOS、1280×720）

見本は東京の新宿の西口（新宿区・渋谷区、LOD2）。東京 23 区は全区に LOD2 があり、高層ビルに個性があるので、ひと目でどの街かわかる。

- 新宿（Range 1500 m、Texture オン）：テクスチャ付きの建物 39 タイル（うち写真のあるタイル 27）を 60 fps（20 ms を超えるフレーム 0）
- 新宿（Range 3000 m）：建物・橋・植生・都市設備を一緒に読み、高さ・用途での色分けも 60 fps
- **新宿区・渋谷区（LOD2）：90 単位・340 万三角形を、地形と重ねて 60 fps**（20 ms を超えるフレーム 0）
- City = auto で、都庁 → 新宿区・渋谷区・中野区、東京タワー → 港区・千代田区・中央区、四条烏丸 → 中京区・下京区・上京区・東山区が選ばれた
- City = auto・Range 8000 m（新宿）：16 区を読み、slot に収めるため Max Error が 81 に上がって 240 単位・385 万三角形、60 fps（20 ms を超えるフレーム 0）。奥は大きな建物だけになる
- 新宿でも、建物の足元と地形の差は中央値 0.0 m（10〜90% で −3.6〜+2.9 m。地形の格子が 16 m ごとなので、坂ではずれる）

- 京都の中京区・下京区（LOD2、テクスチャなし）：**106 タイル・180 万三角形を、地形と重ねて 60 fps**（16.7 ms）
- 手元に保存したタイルを読み込んでいる間：20 ms を超えるフレームが 12 秒で 12 回（最大 28 ms）
- 初めての時は、2 区分のダウンロードと変換に 1 分ほどかかる（その間は、揃ったタイルから順に出る）
- 建物の足元は、地形より中央値で 1.3 m 低い所にある（Geoid Height 37 m の時）。浮いては見えない
- 京都の中京区（LOD3、2,852 タイル）も、細かいタイルを広さでまとめて 106 単位にし、60 fps（20 ms を超えるフレーム 0）

## しくみ

大きく 3 つに分かれる。リアルタイムに動くのは「表示」だけで、「読み込み」と「変換」は裏のスレッドで行い、結果をファイルに保存して使い回す。

```
【1. 読み込み】裏のスレッド（runtime の Worker）。リアルタイムでなくてよい
  PLATEAU のデータカタログ（初回だけ）・tileset.json・タイル（b3dm / glb）をダウンロードして Cache Folder に保存
  場所から区を調べる（国土地理院の逆ジオコーダ）・施設名から場所を調べる（Nominatim）
    ▼
【2. 変換】裏のスレッド（plateau_convert）。リアルタイムでなくてよい。結果はファイルに保存し、次からは使い回す
  Draco の展開（DracoPy）→ 地球中心の座標 → 経度・緯度・楕円体高 → 世界の座標（GSITerrainStream と同じ。標高に合わせる）
  細かいタイルは、枝ごとに 1 つにまとめる
  書き出すもの：形の画像（EXR。1 頂点 = 2 画素：位置・UV・棟の値）、頂点の数（.n）、棟の属性（.json）、写真（テクスチャを使う時）
    ▼
【3. 表示】TouchDesigner の中。リアルタイム
  選ぶ（runtime の update、4 フレームに 1 回）
    カメラから見たタイルの大きさで、どのタイルを細かくするかを決める（slot の数に収まるよう、細かさを自動で調整）
    新しい単位は見えないまま読み込み、そろってから古いほうと同じフレームで入れ替える
    ▼
  読ませる（slot0〜511。1 つの slot = 1 つの単位）
    geo（Movie File In TOP）：形の画像を裏で読む（描画を止めない）。読み終わりは ginfo（Info CHOP）で確かめる
    ▼
    build（GLSL Advanced POP）：画像から点と三角形を作る（法線は三角形から求める。点と三角形の数は runtime が入れる）
    ▼
  描く：Material（空なら付属の材質。写真・高さ・用途での色分け）
  カメラの視野の外にある単位は描かない（単位を包む球と、視野の円錐で毎フレーム判定）
  近景（Range まで）は LOD2、遠景（Range の外から Far Range まで）は LOD1 の箱を半径 1.5 km の枝ごとにまとめたもの。
  境目は材質の中で切り分ける（近景は Range より外を描かず、遠景は中心が Range より内側の建物を描かない）
```

## 使い方

```
1. tox/PLATEAUStream.tox（建物）と tox/GSITerrainStream.tox（地形）をネットワークに置く
    ▼
2. 両方の Camera にカメラを指定する。Origin Lon・Origin Lat を両方そろえる（式でつなぐとよい）
    ▼
3. Render TOP の Geometry に PLATEAUStream/slot* GSITerrainStream/level* と書く（カメラの Far は 100 km 程度に）
    ▼
4. 場所を変える時：PLATEAUStream の Origin Lon・Origin Lat を、見たい所の経度・緯度にする（例：東京タワー 139.7454、35.6586）。
   City が auto なら、まわりの区が自動で選ばれる。地形も一緒に動く。
   区を自分で決める時は City に書く（例：港区 千代田区。京都市などは City = 京都市、Wards = 中京区 下京区）
```

見本を組み立てスクリプトから作り直す時は、このフォルダに .toe を保存してから、Textport（Alt+T / Option+T）で：

```python
exec(open(project.folder + '/build_plateau.py', encoding='utf-8').read())
```

## PLATEAUStream のパラメータ

パラメータの欄には名前だけを出し、説明はマウスを乗せると出るヘルプに入れてある。よく使うものは PLATEAU ページ、細かい調整は Tune、ファイルの場所は Data。

| ページ | パラメータ | 意味 |
|---|---|---|
| PLATEAU | Camera | このカメラの周りを読み込む |
|  | Place・Search | Place に施設名・地名（例：東京タワー）を書いて Search を押すと、その場所を Origin にする（OpenStreetMap の Nominatim で検索） |
|  | Origin Lon・Origin Lat | 原点の経度・緯度。GSITerrainStream と同じにする（見本では式でつないである） |
|  | City | **auto**（初期値）＝ Origin から Range の円の中にある区を自動で選ぶ。または都市の名前を空白で区切って書く。東京 23 区は区の名前（例：新宿区 渋谷区）、京都市などは都市の名前 |
|  | Wards | 区のある都市の、区の名前（例：中京区 下京区）。空なら City の全部 |
|  | Features | 読む地物のコード。空白で区切る（初期値 bldg）。bldg = 建物、brid = 橋、veg = 植生、frn = 都市設備、tran = 道路、wtr = 水部、ubld = 地下街 など。浸水想定区域などの災害の面は、まだ対象外 |
|  | LOD | 建物の作り込み。1 = 箱、2 = 屋根の形、3 = 窓や外まわりまで。無い区は、それより低い LOD にする（Status に出る） |
|  | Texture | テクスチャ付きの版を使い、タイルの写真を貼る（付属の材質で Color By が None の時）。細かいタイルはまとめずに描く。片方しか無い時は、ある方を使う |
|  | Range | 近景（LOD2）を描く範囲（m。初期値 3000） |
|  | Far Range | 遠景（LOD1 の箱をまとめたもの）を描く範囲（m。初期値 10000）。Range 以下にすると遠景なし。City が auto の時は、この円の中の区を読む |
| Look | Material | 建物に使う材質。空なら付属の材質 |
|  | Color・Sky・Sun・Fog Distance | 付属の材質の、建物の色、空の色、日の光の向き、空気遠近の距離 |
|  | Color By・Height Range | 付属の材質の色分け。None = 一色、Height = 高さ（Height Range の高さで赤）、Usage = 用途。建物以外の地物は、種類ごとの色 |
| Tune | Max Error | タイルの粗さが、画面で何画素を超えたら細かいタイルにするか（初期値 16）。slot（512 個）の 6 割に収まらない時は、自動で 1.5 倍ずつ上げる（Status に出る。遠くが粗くなる） |
|  | Group Radius | この半径（m）より狭い枝は、中のいちばん細かいタイルをまとめて 1 つで描く（初期値 650） |
|  | Loads Per Frame | 1 フレームに読ませるタイルの数の上限 |
|  | Screen Width | 描く画面の横の画素数（粗さを画素に直すのに使う） |
|  | Geoid Height | 建物の高さ（楕円体高）から引く m。京都・東京とも約 37 m |
| Data | Tilesets | 任意。name・url・地物のコード（省略すると bldg）の表。指定すると City・Wards・Features・LOD・Texture より優先 |
|  | Cache Folder | タイルを保存する所（空なら project.folder/plateau_cache） |
|  | Lib Folder | DracoPy のある所（空なら project.folder/_lib/mac か win） |
| Info | Status | 選んだ区と LOD、描く単位の数、slot の数、準備中の数 |

### テクスチャ

![テクスチャ付きの新宿](docs/images/texture_shinjuku.png)

Texture をオンにすると、PLATEAU のテクスチャ付きの版を読み、タイルの写真（WebP、1 タイル 1 枚、最大 8192×8192）を貼る。

- **Non-Commercial 版の TouchDesigner では、画像が 1280×1280 に縮む。** 元の解像度で使いたい時は、Commercial 版などの有料ライセンスで
  （その時、写真を読む Movie File In TOP に「Resolution limited to max 1280x1280 with Non-Commercial key」の警告が出る。読み込みは正常）
- テクスチャありの速さ：新宿・Range 3000 m で 60 fps。Range 8000 m では 50 fps 前後（写真の数が多くなる）。テクスチャを使う時は Range を小さめに
- 写真はタイルごとに 1 枚なので、テクスチャを使う時は細かいタイルをまとめずに描く（Group Radius は使わない）
- 写真の無い建物（PLATEAU で撮影されていない所）は、建物の色で描く
- 各 slot の中に、そのタイルの写真（Movie File In TOP「tex」）と、点ごとの Tex 属性（UV。写真の無い面は −1）がある。自分の材質で使う時は、これを読む

### 棟の属性を使う

各 slot の形には、点ごとに **Building** 属性（4 つの値）が付いている。

| 成分 | 中身 |
|---|---|
| x | 棟の番号（その slot の中で 0 から） |
| y | 高さ（bldg:measuredHeight、m） |
| z | 用途コード（bldg:usage_code。例：411 住宅、412 共同住宅、401 業務施設） |
| w | 地物の種類（0 = 建物、1 = 道路、2 = 橋、3 = 植生、4 = 都市設備、5 = 水部…） |

自分の材質（GLSL MAT）では、Attributes ページに `Building`（float4）を足すと `TDAttrib_Building()` で読める。
棟の全部の属性（用途、住所、建物 ID、階数、浸水深など）は、slot の名前と棟の番号から引ける（Render Pick DAT で選んだ建物を調べる時など）：

```python
pl = op('PLATEAUStream')
info = pl.op('runtime').module.building(pl, 'slot12', 3)   # 見つからなければ None
print(info['bldg:usage'], info['bldg:measuredHeight'], info['bldg:address'])
```

カタログは Cache Folder の catalog.json に保存して使い続ける。新しい年度のデータが出た時は、このファイルを消すと読み直す。

## わかったこと

- **テクスチャと遠景を一緒に使う時は、近景を先に slot に入れる。** 遠景の単位は半径が大きく、「近い順」に並べると近景より前に来て、近景の slot が足りなくなった（近い建物が箱のまま）。近景 → 遠景の順に並べ、あふれた分は遠景の遠いほうから省く。新宿・テクスチャあり・近景 3 km・遠景 10 km で平均 60 fps（20 ms を超えるフレームは 15 秒で 40〜55 回）
- **遠景の 1 単位は 81.9 万頂点（画像 1280×1280）まで。** 枝の半径を 2.5 km に広げると、上限を超えて建物が抜けた。1.5 km のまま

- **TouchDesigner は、カメラに映らない Geometry COMP も描く。** 遠景を入れた新宿で、2,130 万三角形のうち 1,320 万が視野の外だった。単位を包む球が視野の円錐（Camera COMP の FOV を横の角度とし、16:9 の対角 × 1.15）に入るかを毎フレーム調べ、外の slot は描かないようにすると、42 fps → 60 fps（描く三角形は 790 万）。カメラの FOV を縦の角度で使う時は、判定が狭くなる

- **遠景は、変換の段で自分で作る**（PLATEAU SDK for Unity の動的タイルと同じ考え方）。PLATEAU の粗いタイルは大きな建物しか入っていないので、遠くがまばらになる。LOD1 の建物を半径 1.5 km の枝ごとに全部まとめた単位を作り、Range の外に描くと、地平線まで街並みが埋まる。新宿で、近景 3 km・遠景 10 km、2,330 万三角形・平均 58 fps（20 ms を超えるフレームは 15 秒で 48 回）
- **東京の LOD1 は、カタログ上は「テクスチャ付き」の版しか無いが、中に写真は入っていない（新宿区の 149 タイルを確認）。** ファイルが大きいのは、棟ごとの属性（浸水深など）が多いため。保存の内訳はおよそ、元のタイル・形の画像（EXR）・属性（JSON）が 3 分の 1 ずつ。10 km の円（16 区）をそろえるのに 35 分・保存は全体で 25 GB になった（1 回目だけ。あとは使い回す）
- **TouchDesigner が EXR を読む所（libEXR）で、1 回落ちた**（たくさんの EXR を同時に読み始めた時。書いた EXR 2,287 個は OpenEXR で検査して全部正常）。同時に読む数を 3 に絞ってからは、45 分以上落ちていない。原因は確定していない

- **形を画像（EXR）に入れて Movie File In TOP で読み、GLSL Advanced POP で形を作ると、読み込みで描画が止まらない。** 新宿・Range 8000 m で、20 ms を超えるフレームが 15 秒で 5〜8 回・最大 23〜30 ms（PLY と File In POP では 13〜17 回・最大 48〜80 ms）。Python だけで圧縮なしの EXR を書ける
- **Movie File In TOP の先読み（Pre-Read Frames）は 1 にする。** 初期値の 3 では、20 ms を超えるフレームが 15 秒で 56〜84 回に増えた
- **GLSL Advanced POP**：点と三角形の数は Output ページの Max Points・Max Triangles を custom にし、Point Count Info・Topology を fromparams にすると、その数がそのまま実際の数になる。書き出しは `oTDPoint_属性名[]`、三角形の頂点のつながりは `I[]`。入力の POP が要る（小さな格子でよい）。入力に Tex があれば、同じ名前の属性は作らない（作ると「AttData4」のエラー）

- **TouchDesigner を長く動かし続け、部品の組み直し（1 回に数千個の部品を作っては消す）を何十回も繰り返すと、TouchDesigner 全体が重くなる。** 同じ PLY の読み込みが 17 ms → 70〜600 ms、同じ見本が 60 fps → 13〜20 fps になった。速さを測る時は、起動し直してから測る
- **Movie File In TOP は、大きな EXR（12 MB）を 10 フレームごとに読み替えても描画を止めない**（裏で読み、読み終わるまでは空の画像）。File In POP は描画と同じ流れで読むので、PLY 4.5 MB で 17 ms、24.5 MB で 85 ms 止まる（どちらも起動し直した TouchDesigner で）。読み込みの引っかかりを無くすには、形を画像に入れて Movie File In TOP で読む作りが使える

- **PLATEAU の tileset に書かれた粗さ（geometricError）は、タイルごとにばらばら（55〜330）で中身とも合わない。** これで細かくするかを決めると、値の小さいタイルだけ近くでも粗いまま（大きな建物しか無い）になり、街並みに四角い穴が空いた。タイルの広さ（画面で何画素に見えるか）で決める
- **細かく描けるのは、カメラのまわり数 km まで。** その外は PLATEAU の粗いタイル（大きな建物だけ）になる。細かい範囲を広げるには描く単位（File In POP）を増やす必要があるが、File In POP は描画と同じ流れでファイルを読むので、大きなファイル（数 MB）を読むたびに 0.1〜0.6 秒止まる。まとめた単位を早めに使って範囲を広げたところ、5〜8 fps に落ちたので戻した。もっと広げるには、裏で読み込める仕組み（形を画像に入れて Movie File In TOP で読むなど）が要る
- **Python の毎フレームの処理で、同じことを何度もしない。** ファイルがあるかの確認（1 フレームに 3 万回）、slot の一覧の取り直し、カタログからの区の選び直しを毎フレームしていて、それだけで 1 フレーム 70〜180 ms かかった。一度調べたら覚えておく

- **少し離れた所の建物が抜けて、もっと遠くの高いビルだけが見えることがある。** PLATEAU の粗いタイルには大きな建物しか入っていないので、Max Error が上がると、中ほどの距離から小さな建物が抜ける。slot を 256 → 512 個にし、Max Error を下げる条件をゆるめる（slot の 5.5 割に収まる時）と、新宿・Range 8000 m で Max Error が 273 → 81 に下がり、描く単位 295 個・550 万三角形で平均 59 fps。それでも足りない時は、Range を小さくするか、Max Error を手で下げる（三角形と読み込みが増える）

- **見えない Geometry COMP の中身は、TouchDesigner が計算しない（ファイルを読まない）。** 先に読み込んでおくつもりの slot も、表示に切り替えた時に初めて読み込まれ、その間建物が消えた。slot に割り当てた時に、Python で cook(force=True) して読み込ませる
- **細かい・粗いの切り替えにも幅を付ける**（細かくするのは Max Error、粗く戻すのはその 0.6 倍）。PLATEAU の粗いタイルには大きな建物しか入っていないので、境目で行き来すると小さな建物が消えたりついたりした。また、Max Error を決めるための試しの計算が、この記録を書き換えないようにする（書き換えると、30 秒で 85 回、タイルが 0.2〜1.3 秒消えてまた出た。直した後は 2 回で、どちらもカメラの移動による普通の切り替え）

- **自動で Max Error を変える時、上限ぎりぎりを目標にすると、カメラが少し動くたびに値が行き来し、建物が一度に何百も入れ替わって点滅した。** 目標を slot の 6 割にし、上げる時は 6 割を超えた時、下げる時は 4.5 割に収まる時だけにした（入れ替えの間は、新旧の両方が slot を使うため、余裕が要る）
- **新しい単位を 1 フレームに数個ずつ読む間に古いほうを消すと、穴が開いて見える。** 新しい単位は見えないまま slot に読み込み、全部そろってから、古いほうと同じフレームで入れ替える。粗くする時も、粗い単位が読み込み終わるまで、細かいほうを描き続ける

- **空の入力を GLSL POP が読むと、コンパイルに失敗する**（入力に属性が無いため）。使っていない slot は中の部品をバイパスにし、UV が無い時は Switch POP で本体の形を 2 つ目の入力に回す。バイパスはパラメータの式では切り替わらないので、runtime が直接切り替える

- **POP の形を GLSL MAT で描く時、頂点シェーダで `uv[0]` を読むと何も描かれない**（コンパイルは通る）。テクスチャの座標も、Attributes ページに `Tex`（float3）を足して `TDAttrib_Tex()` で読む
- **File In POP は PLY の UV を読まない。** UV は「位置の欄に u・v を入れた、同じ並びの別の PLY」で運び、GLSL POP で Tex 属性に移す
- **国土地理院の逆ジオコーダは、問い合わせが続くと応答しなくなることがある。** 点ごとの結果を保存して使い回し、間を空けて問い合わせる。全部失敗した時は保存せず、30 秒後に調べ直す

- **File In POP は、PLY の色（red・green・blue・alpha）を小数のまま Color に読む**（0〜1 に丸めない）。棟の値を運ぶのに使い、部品の中で Building 属性に移して、Color は白に戻す（点の色を使う材質で、色がおかしくならないように）
- **PLATEAU のタイルには 2 つの形式がある。** 建物は b3dm（3D Tiles 1.0、Draco 圧縮、属性は Batch Table）、橋などの新しいデータは glTF をそのまま入れた .glb（3D Tiles 1.1、圧縮なし、位置は節の平行移動、属性は EXT_structural_metadata）。両方読む
- **施設名の検索は、国土地理院の住所検索より Nominatim（OpenStreetMap）が強い**（「東京タワー」が国土地理院では見つからなかった）。Nominatim の利用規約に従い、アプリの名前を名乗り、続けて何度も呼ばない

- **タイムラインを一時停止すると、PLATEAUStream も止まる**（毎フレームの処理を Execute DAT の onFrameStart で呼んでいるため）。読み込みが進まない時は、再生になっているか確かめる
- **PLATEAU の粗いタイルは「形を簡単にしたもの」ではなく「大きな建物だけを入れたもの」。** 遠くを粗くすると、遠くは高いビルだけが並ぶ
- **slot が足りない時に、まとめる広さを広げると、まとめた範囲が遠くまでいちばん細かくなり、三角形が増えすぎる**（新宿で 2,580 万、GPU の描画 40 ms）。代わりに Max Error を上げる

- **PLATEAU の 3D Tiles は、アカウントもトークンも要らずに取れる。** 京都市（2025 年度）は区ごとに LOD1・LOD2・LOD3、テクスチャあり・なし
- **形は Draco で圧縮されている（必須）。** TouchDesigner の glTF In COMP は Draco を読めない見込みなので、Python の DracoPy で展開する。TouchDesigner の Python から読み込め、1 タイル 1 ms 前後
- **File In POP は、バイナリの PLY から位置・法線・三角形を読む**（UV や独自の属性は読まない。Point File In POP は点だけ）
- **TouchDesigner は三角形の表と裏の決まりが一般の GL と逆。** `gl_FrontFacing` で法線を裏返すと、正しい面が暗くなる
- **テクスチャ（WebP、1 タイル 8192×8192）は Movie File In TOP で読める。** ただし Non-Commercial のライセンスでは 1280×1280 に縮む
- **カタログの `latest_datasets` の URL は、本物の tileset.json を包むだけのファイル（外部タイルセット）を指す。** 全年度の `datasets` から、いちばん新しい年度を選ぶ
- **京都市の LOD1 は、テクスチャあり版しか無い。** LOD3 は中京区・東山区・下京区だけ
- **東京 23 区はカタログ上、区そのものが「都市」。** 京都市は都市の下に区がある
- **国土地理院の逆ジオコーダ（`mreversegeocoder.gsi.go.jp`）が返す市区町村の番号は、PLATEAU のカタログの番号と同じ。** 場所から区を選ぶのに使う（都庁 → 13104 新宿区、四条烏丸 → 26106 下京区）。結果は Cache Folder の geocode.json に残す
- **データによって、タイルの分け方がまるで違う。** 下京区の LOD3 は 76 タイル（LOD2 と同じ分け方）、中京区の LOD3 は 6 段・2,852 タイル。新宿区・渋谷区は合わせて約 1,000 タイル。1 タイル 1 slot では足りないので、狭い枝をまとめて描く
- PLY は圧縮されていないので、手元の保存は 2 区で約 460 MB になる（ダウンロードした b3dm も含む）

## 次の一手

1. 自分の材質から、テクスチャを使いやすくする（今は slot ごとの Movie File In TOP「tex」を自分で読む）
2. 中ほどの距離の抜けを減らす（テクスチャを使う時、近景の外側が PLATEAU の粗いタイル（大きな建物だけ）になる）
3. 保存の大きさを減らす（遠景では使わない棟の属性を保存しない、など）
4. Windows で確かめる（DracoPy の Windows 用、速さ）

## ファイル

| ファイル | 中身 |
|---|---|
| `PLATEAU_sample.toe` | 見本（新宿の西口） |
| `tox/PLATEAUStream.tox` | 建物の部品 |
| `tox/GSITerrainStream.tox` | 地形の部品（[GSITerrainStream-TD](https://github.com/ToyoshiMorioka/GSITerrainStream-TD) の写し） |
| `build_plateau.py` | 部品と見本の組み立てスクリプト |
| `scripts/plateau_runtime.py` | 毎フレームの処理（タイルを選ぶ・読ませる）と、裏のスレッド（ダウンロード） |
| `scripts/plateau_convert.py` | 変換（Draco の展開、座標の変換、形の画像（EXR）の書き出し） |
| `shaders/` | シェーダ（画像から形を作る、付属の材質） |
| `docs/movies/plateau_shinjuku.mp4` | 動画（新宿、10 秒） |

## 出典・利用条件

- 国土交通省 PLATEAU（東京都 23 区・京都市 3D 都市モデル、2025 年度）を加工して作成。PLATEAU サイトポリシー（公共データ利用規約 第1.0版に準拠、CC BY 4.0 互換）に従い、使う時は出典と、加工したことを書く
- 国土地理院「地理院タイル（標高タイル、全国最新写真（シームレス））」を加工して作成
- DracoPy（Apache-2.0）

## 要望・不具合

要望や不具合は、[Issue](https://github.com/ToyoshiMorioka/PLATEAUStream-TD/issues/new/choose) で送ってください。「不具合」と「要望」の書式があります。日本語でも英語でもかまいません。

Feature requests and bug reports are welcome via [Issues](https://github.com/ToyoshiMorioka/PLATEAUStream-TD/issues/new/choose) (Japanese or English).

## ライセンス

[MIT](LICENSE)（プログラムだけ。PLATEAU・地理院タイルのデータは、それぞれの利用条件に従う）
