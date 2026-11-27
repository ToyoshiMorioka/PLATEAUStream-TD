// 形の画像（変換で書いた EXR）から、建物の形を作る（GLSL Advanced POP、出力の点ごと）
// 1 頂点 = 横に並んだ 2 画素。1 行に 640 頂点。画像の上の行から頂点 0, 1, 2, …（GLSL では上の行が y = 高さ − 1）
//   画素 A：(x, y, z, u)    画素 B：(v, 棟の番号, 高さ, 用途コード)
// 三角形はばらばら（頂点 3 つずつ）なので、頂点 id は点 id。法線は三角形の 3 点から求める
// uniform（Vectors ページ）：uFeature.x = 地物の種類（このまとまりの全部の頂点で同じ）
// sampler（Samplers ページ）：sGeo = 形の画像

ivec2 texelOf(uint i, uint which)
{
	ivec2 size = textureSize(sGeo, 0);
	int perRow = size.x / 2;
	int row = int(i) / perRow;
	return ivec2((int(i) % perRow) * 2 + int(which), size.y - 1 - row);
}

vec3 posOf(uint i)
{
	return texelFetch(sGeo, texelOf(i, 0u), 0).xyz;
}

void main()
{
	const uint id = TDIndex();
	if (id >= TDNumElements())
		return;
	vec4 a = texelFetch(sGeo, texelOf(id, 0u), 0);
	vec4 b = texelFetch(sGeo, texelOf(id, 1u), 0);
	uint first = id - id % 3u;
	vec3 n = cross(posOf(first + 1u) - posOf(first), posOf(first + 2u) - posOf(first));
	oTDPoint_P[id] = a.xyz;
	oTDPoint_N[id] = length(n) > 0.0 ? normalize(n) : vec3(0.0, 1.0, 0.0);
	oTDPoint_Tex[id] = vec3(a.w, b.x, 0.0);
	oTDPoint_Building[id] = vec4(b.y, b.z, b.w, uFeature.x);
	oTDPoint_Color[id] = vec4(1.0);
	I[id] = id;
}
