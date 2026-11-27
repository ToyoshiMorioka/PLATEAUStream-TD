// PLATEAUStream の付属の材質（GLSL MAT）の画素シェーダ
// 建物を一色で塗り（Color By で、高さや用途で色分けもできる）、日の光と空の明るさで陰影を付け、遠くは空の色へ溶かす（GSITerrainStream の付属の材質と同じ光）

uniform vec4 uColor;     // 建物の色
uniform vec3 uSun;       // 日の光の向き（光源へ向かう向き）
uniform vec4 uFog;       // rgb = 空の色、a = 空気遠近の距離（m）
uniform vec4 uTex;       // x = テクスチャを使うか（slot ごとの材質だけ 1）
uniform sampler2D sTex;  // この slot のタイルのテクスチャ
uniform vec4 uClip;      // x = 近景の範囲（Range、m）、y = 遠景を使うか
uniform vec4 uColorBy;   // x = 色分け（0 = 一色、1 = 高さ、2 = 用途）、y = 高さの色分けで、いちばん赤くなる高さ（m）

in Vertex
{
	vec3 world;
	vec3 normal;
	vec3 camPos;
	flat vec4 building;
	vec2 texUV;
} iVert;

layout(location = 0) out vec4 fragColor;

void main()
{
	TDCheckDiscard();
	// 近景（LOD2）と遠景（LOD1 の箱、地物の番号 20）を、カメラからの水平の距離で切り分ける。
	// 遠景は建物の中心（Tex に入れてある）で切るので、建物の途中で切れない。近景は Range より外の部分を描かない
	int f0 = int(iVert.building.w + 0.5);
	if (uClip.y > 0.5) {
		if (f0 >= 20) {
			if (distance(iVert.texUV, iVert.camPos.xz) < uClip.x)
				discard;
		} else if (distance(iVert.world.xz, iVert.camPos.xz) > uClip.x)
			discard;
	}
	vec3 n = normalize(iVert.normal);
	float sun = max(dot(n, normalize(uSun)), 0.0);
	float sky = 0.6 + 0.4 * n.y;      // 壁（横向き）も空から照らされる。地形の材質より強めにして、影の側の壁が黒くならないように
	vec3 light = sun * vec3(1.0, 0.96, 0.9) * 0.9 + sky * vec3(0.55, 0.6, 0.68);
	vec3 base = uColor.rgb;
	// 建物以外の地物は、種類ごとの色（runtime の FEATURES の番号）
	int f = f0 >= 20 ? 0 : f0;      // 遠景の箱も、色は建物と同じ
	if (f == 1 || f == 9 || f == 10) base = vec3(0.42, 0.42, 0.45);   // 道路・徒歩道・広場
	else if (f == 2) base = vec3(0.62, 0.58, 0.52);                    // 橋
	else if (f == 3) base = vec3(0.30, 0.52, 0.28);                    // 植生
	else if (f == 4) base = vec3(0.85, 0.55, 0.25);                    // 都市設備
	else if (f == 5) base = vec3(0.25, 0.45, 0.70);                    // 水部
	else if (f > 5) base = vec3(0.65, 0.60, 0.70);                     // そのほか
	if (f == 0 && uColorBy.x > 0.5 && uColorBy.x < 1.5) {
		// 高さ：低い = 青 → 緑 → 黄 → 高い = 赤
		float t = clamp(iVert.building.y / max(uColorBy.y, 1.0), 0.0, 1.0);
		base = clamp(vec3(1.5 - abs(4.0 * t - 3.0), 1.5 - abs(4.0 * t - 2.0), 1.5 - abs(4.0 * t - 1.0)), 0.0, 1.0) * 0.85 + 0.1;
	} else if (f == 0 && uColorBy.x > 1.5) {
		// 用途（bldg:usage_code）：コードの百の位で大まかに分ける（4xx = 住宅系、5xx = 商業・業務系、…）
		float code = iVert.building.z;
		if (code < 1.0) base = vec3(0.6);
		else {
			float h = fract(floor(code / 10.0) * 0.137 + 0.11);
			base = clamp(abs(fract(h + vec3(0.0, 2.0 / 3.0, 1.0 / 3.0)) * 6.0 - 3.0) - 1.0, 0.0, 1.0) * 0.6 + 0.3;
		}
	}
	vec3 col;
	if (uTex.x > 0.5 && uColorBy.x < 0.5 && f0 < 20 && iVert.texUV.x >= 0.0) {
		// テクスチャ（写真）には影が写っているので、日の光の陰影は弱めに足す
		vec3 t = texture(sTex, iVert.texUV).rgb;
		col = t * mix(vec3(1.0), light, 0.35);
	} else
		col = base * light;
	float fog = 1.0 - exp(-distance(iVert.camPos, iVert.world) / max(uFog.a, 1.0));
	col = mix(col, uFog.rgb, fog);
	fragColor = TDOutputSwizzle(vec4(col, 1.0));
}
