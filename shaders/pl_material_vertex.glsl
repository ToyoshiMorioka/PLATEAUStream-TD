// PLATEAUStream の付属の材質（GLSL MAT）の頂点シェーダ
// 世界の座標・法線・カメラの位置・棟の値を画素シェーダへ渡す

out Vertex
{
	vec3 world;
	vec3 normal;
	vec3 camPos;     // TDCameraIndex は頂点シェーダでしか使えないので、ここで渡す
	flat vec4 building;  // 棟の値（x = 番号、y = 高さ、z = 用途コード、w = 地物の種類）
	vec2 texUV;          // テクスチャの座標（無い面は −1）
} oVert;

void main()
{
	vec4 w = TDDeform(TDPos());
	oVert.world = w.xyz;
	oVert.normal = normalize(TDDeformNorm(TDNormal()));
	oVert.camPos = uTDMats[TDCameraIndex()].camInverse[3].xyz;
	oVert.building = TDAttrib_Building();
	oVert.texUV = TDAttrib_Tex().xy;   // POP の形では uv[0] は使えない（何も描かれなくなった）。Attributes ページの Tex を読む
	gl_Position = TDWorldToProj(w);
}
