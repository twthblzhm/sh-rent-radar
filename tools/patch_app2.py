#!/usr/bin/env python3
import hashlib, pathlib
p = pathlib.Path('housing-radar-web/app.js')
data = p.read_bytes()
PAIRS = [
('  return m ? { lng: Number(m[1]), lat: Number(m[2]) } : null;\n', '  return m ? { lng: Number(m[1]), lat: Number(m[2]) } : null;\n}\n/* 无高德 Key 或尚未算路时的工作地坐标兜底：让「直线距离粗排」真正生效（江上印用精确坐标，其余区级用近似中心） */\nconst WORKPLACE_GEO_HINTS = [\n  { re: /江上印|内江路/, loc: "121.547301,31.280253", approx: false },\n  { re: /杨浦区/, loc: "121.5258,31.2595", approx: true },\n  { re: /虹口区/, loc: "121.4918,31.2601", approx: true },\n  { re: /黄浦区/, loc: "121.4844,31.2317", approx: true },\n  { re: /静安区/, loc: "121.4482,31.2279", approx: true },\n  { re: /普陀区/, loc: "121.3954,31.2497", approx: true },\n  { re: /长宁区/, loc: "121.4245,31.2207", approx: true },\n  { re: /徐汇区/, loc: "121.4368,31.1885", approx: true },\n  { re: /浦东新区/, loc: "121.5440,31.2214", approx: true },\n  { re: /宝山区/, loc: "121.4890,31.4045", approx: true },\n  { re: /闵行区/, loc: "121.3816,31.1122", approx: true },\n  { re: /嘉定区/, loc: "121.2655,31.3752", approx: true },\n  { re: /松江区/, loc: "121.2277,31.0322", approx: true },\n  { re: /青浦区/, loc: "121.1241,31.1500", approx: true },\n  { re: /奉贤区/, loc: "121.4738,30.9184", approx: true },\n  { re: /金山区/, loc: "121.3418,30.7418", approx: true },\n  { re: /崇明区/, loc: "121.3974,31.6232", approx: true }\n];\nfunction resolveDestInfo(settings, workplace) {\n  const cache = (settings && settings.commute_cache) || {};\n  if (cache.dest && cache.dest.loc) {\n    const p = parseLngLat(cache.dest.loc);\n    if (p) return { dest: p, approx: false };\n  }\n  const ws = String(workplace || "");\n  for (const h of WORKPLACE_GEO_HINTS) {\n    if (h.re.test(ws)) {\n      const p = parseLngLat(h.loc);\n      if (p) return { dest: p, approx: h.approx };\n    }\n  }\n  return { dest: null, approx: true };\n'),
('  const dest = state.amapDest;\n', '  const di = resolveDestInfo(state.settings, p.workplace);\n  const dest = di.dest || state.amapDest;\n'),
('    const commuteFar = tierRank >= 2;\n', '    const commuteFar = tierRank >= 2 && tierRank < 9; // 「待算」(tierRank=9) 不算通勤较远，归入蹲守\n'),
('      straightKm: straightKm, driveMin: driveMin, driveKm: driveKm, tier: tier, tierRank: tierRank, tierEstimated: tierEstimated,\n', '      straightKm: straightKm, destApprox: di.approx, driveMin: driveMin, driveKm: driveKm, tier: tier, tierRank: tierRank, tierEstimated: tierEstimated,\n'),
("    notice.push('未配置高德 Key：当前按 <b>直线距离</b> 粗排（≤7km 推定一档 / ≤15km 推定二档），不是驾车分钟；去「设置」填 Key 后可算驾车。');\n", "    notice.push('未配置高德 Key：当前按 <b>直线距离</b> 粗排（≤7km 推定一档 / ≤15km 推定二档，按工作地定位或近似中心坐标计算，非驾车分钟）；去「设置」填 Key 后可算驾车。');\n"),
]
for o, n in PAIRS:
    ob, nb = o.encode(), n.encode()
    assert data.count(ob) == 1, ('snippet count', data.count(ob), o[:40])
    data = data.replace(ob, nb, 1)
h = hashlib.sha256(data).hexdigest()
print('patched app.js sha256:', h)
assert h == '8583528f519b3f31bda96797ad63dbeecb390818b10a48babef50237105444a4', h
p.write_bytes(data)
print('APP.JS PATCH OK')
