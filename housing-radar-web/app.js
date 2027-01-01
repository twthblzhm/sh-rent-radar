/* 换房作战台 v3.2（2026-12-29 Supabase 多用户改造）
 * 方案 A：打开网页默认免登录公开浏览全部房源（只读 Pages 公开 JSON，绝不请求私有云表）。
 * 可选「登录/注册」（Supabase Auth：邮箱+密码 或 邮箱验证码）：登录后按用户隔离读写 Supabase profiles/settings/build_years。
 * 前端用原生 fetch 直连 Supabase /auth/v1 与 /rest/v1，不加载任何第三方云 SDK、不依赖 WorkBuddy。
 * 未登录时档案/偏好/高德 Key/通勤缓存/房龄核实只存当前浏览器 localStorage，并支持导出/导入 JSON 备份。
 */
const SB_SESSION_LS_KEY = "bzf_sb_session_v1";
const SSB_PROJECT_URL = function (pid) {
  return "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-info?projectId=" + encodeURIComponent(pid) + "&supplyWay=2&isQingnian=0";
};
const SSB_NOTICE_LIST_URL = "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-find";
/* 随申办详情/列表 H5 未登录直接打开时，接口返回登录拦截 code=10000，但 H5 不跳登录只显示全空白。
 * 统一走一网通办官方入口 login.jsp?redirect_uri=：未登录保留回跳地址展示扫码/密码登录；已登录自动经 jump.do 桥接回目标页并种下会话 Cookie。 */
const SSB_LOGIN_ENTRY = "https://zwdtuser.sh.gov.cn/uc/login/login.jsp?redirect_uri=";
const SSB_SSO_BRIDGE = "https://zwdt.sh.gov.cn/smzy/shspace/loginsso/in?callback=";
function ssbOpenUrl(url) {
  const u = String(url || "");
  if (u.indexOf("https://zwdt.sh.gov.cn/") === 0 || u.indexOf("http://zwdt.sh.gov.cn/") === 0 || u.indexOf("https://www.zwdt.sh.gov.cn/") === 0) return SSB_LOGIN_ENTRY + encodeURIComponent(SSB_SSO_BRIDGE + encodeURIComponent(u));
  return u;
}

const AMAP_HOST = "https://restapi.amap.com";
/* 数据源：GitHub Pages（每小时由 Actions 刷新）。在 Pages 上同源直读；非 Pages 域名调试时跨域读 Pages。 */
const DATA_BASE = /\.github\.io$/i.test(location.hostname) ? "" : "https://twthblzhm.github.io/sh-rent-radar/";
const PHOTO_BASE = DATA_BASE + "data/photos/";
function photoSrc(fid) { return fid ? PHOTO_BASE + fid + ".jpg" : ""; }
function localPhotos(ids) {
  if (!ids || !ids.length) return [];
  const set = state.photoSet;
  const out = [];
  ids.forEach(function (fid) {
    if (!fid || out.indexOf(fid) >= 0) return;
    if (set && !set.has(fid)) return;
    out.push(fid);
  });
  return out;
}
const T1_DISTRICTS = ["杨浦区", "虹口区", "黄浦区", "静安区", "普陀区", "宝山区"];
const T2_DISTRICTS = ["长宁区", "徐汇区", "浦东新区"];
const FAC_ORDER = ["洗衣机", "冰箱", "空调", "衣柜", "电视", "热水器", "床", "宽带", "燃气", "暖气", "沙发", "餐桌"];

const SH_DISTRICT_NAMES = ["浦东新区", "黄浦区", "徐汇区", "长宁区", "静安区", "普陀区", "虹口区", "杨浦区", "闵行区", "宝山区", "嘉定区", "金山区", "松江区", "青浦区", "奉贤区", "崇明区"];
const BED_TYPE_OPTIONS = ["一房", "二房", "三房", "单间", "多居室/其他"];
/* 中性默认偏好：不内置任何个人限制条件（不限户型、不排除区、面积/租金/房龄/通勤门槛默认全关）。
   老用户已保存的偏好由 normalizePreferences 兼容映射保留；新访客默认展示全部公开房源。 */
const DEFAULT_PREFERENCES = {
  bedroom_types: [],
  target_bedrooms: "不限",
  min_area: 0,
  max_area: 0,
  rent_max_1br: null,
  rent_max_2br: null,
  rent_max_3br: null,
  two_bed_max_rent: null,
  exclude_districts: [],
  max_build_age_years: 0,
  commute_max_tier: 0,
  tier1_max_min: 40,
  tier2_max_min: 60,
  tier3_max_min: 80,
  tier1_max_km: 20,
  tier2_max_km: 30,
  tier3_max_km: 40,
  commute_metric: "time",
  gate_toggles: { area: false, rent: false, age: false, commute: false },
  base_data_trust: true,
  big_two_exempt: false,
  big_two_min_area: 100,
  hide_ladder_price: false,
  hide_talent_only: false,
  push: {
    enabled: false, serverchan_key: "",
    notices: true, opps: true, gov_web: true,
    gov_strict_numbers: true, gov_no_ssb: true
  }
};

const state = {
  session: null,
  profiles: [],
  profile: null,
  settings: null,
  buildYears: [],
  snapCur: "",
  snapPrev: "",
  projects: {},
  rowsCur: 0,
  evaluated: [],
  prevMap: {},
  changes: { list: [], agg: {} },
  tab: "launch",
  recMode: "leak",
  commuteView: { _init: false, metric: "time", bucket: "am" },
  recSort: "smart",
  detail: { pid: null, key: null },
  photoIndex: {},
  photoSet: null,
  lightboxList: [],
  lightboxIdx: 0,
  commuteRunning: false,
  amapDest: null,
  extras: { pd_projects: [], trend: [], comments: [], notices: [], ssb_notices: [], ssb_status: "", summary: {} },
  pdMap: {},
  commentMap: {},
  mode: "local",
  userId: "",
  userLabel: "",
  customBuildYears: [],
  baselineBuildYears: [],
  snapMeta: {},
  rawDt: [],
  deltaData: { prev_dt: {}, day_base_dt: {}, removed_list: [], day_removed_list: [] },
  chgCompareMode: "prev",
  loginMode: "pwd",
  textsLoaded: false,
  textsLoading: null,
  legacyFullProjects: false,
  searchInited: false,
  loadBuster: ""
};

function $(id) { return document.getElementById(id); }
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
  });
}
function todayStr() {
  const d = new Date();
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
}
function hmNow() { return new Date().toTimeString().slice(0, 5); }
function msg(text, isError) {
  const el = $("globalMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = isError ? "err" : "note";
}
function maskKey(k) { return k ? "****" + String(k).slice(-4) : "未配置"; }
function unwrap(res, label) {
  if (res && res.error) throw new Error((label || "请求失败") + "：" + res.error.message);
  return res ? res.data : null;
}
function deepMerge(base, extra) {
  const out = JSON.parse(JSON.stringify(base || {}));
  if (!extra || typeof extra !== "object") return out;
  Object.keys(extra).forEach(function (k) {
    if (extra[k] && typeof extra[k] === "object" && !Array.isArray(extra[k]) && out[k] && typeof out[k] === "object") {
      out[k] = deepMerge(out[k], extra[k]);
    } else {
      out[k] = extra[k];
    }
  });
  return out;
}
function numOrNull(v) {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return isNaN(n) ? null : n;
}
function intOrNull(v) {
  const n = numOrNull(v);
  return n === null ? null : Math.round(n);
}
function fmtNum(n) {
  if (n === null || n === undefined) return "—";
  return Math.abs(n - Math.round(n)) < 0.05 ? String(Math.round(n)) : Number(n).toFixed(1);
}
function rangeTxt(low, high, unit) {
  const a = numOrNull(low), b = numOrNull(high);
  if (a === null && b === null) return "未标注";
  if (a !== null && b !== null && Math.abs(a - b) >= 0.05) return fmtNum(a) + "–" + fmtNum(b) + (unit || "");
  return fmtNum(a !== null ? a : b) + (unit || "");
}
function telDigits(s) { return String(s || "").replace(/[^\d+\-]/g, ""); }
function haversineKm(lon1, lat1, lon2, lat2) {
  const R = 6371.0088;
  const toRad = function (d) { return d * Math.PI / 180; };
  const dLat = toRad(lat2 - lat1), dLon = toRad(lon2 - lon1);
  const a = Math.sin(dLat / 2) * Math.sin(dLat / 2) + Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}
function parseLngLat(s) {
  const m = /^\s*(-?[0-9.]+)\s*,\s*(-?[0-9.]+)\s*$/.exec(String(s || ""));
  return m ? { lng: Number(m[1]), lat: Number(m[2]) } : null;
}
/* 无高德 Key 或尚未算路时的工作地坐标兜底：让「直线距离粗排」真正生效（江上印用精确坐标，其余区级用近似中心） */
const WORKPLACE_GEO_HINTS = [
  { re: /内江路/, loc: "121.547301,31.280253", approx: false },
  { re: /杨浦区/, loc: "121.5258,31.2595", approx: true },
  { re: /虹口区/, loc: "121.4918,31.2601", approx: true },
  { re: /黄浦区/, loc: "121.4844,31.2317", approx: true },
  { re: /静安区/, loc: "121.4482,31.2279", approx: true },
  { re: /普陀区/, loc: "121.3954,31.2497", approx: true },
  { re: /长宁区/, loc: "121.4245,31.2207", approx: true },
  { re: /徐汇区/, loc: "121.4368,31.1885", approx: true },
  { re: /浦东新区/, loc: "121.5440,31.2214", approx: true },
  { re: /宝山区/, loc: "121.4890,31.4045", approx: true },
  { re: /闵行区/, loc: "121.3816,31.1122", approx: true },
  { re: /嘉定区/, loc: "121.2655,31.3752", approx: true },
  { re: /松江区/, loc: "121.2277,31.0322", approx: true },
  { re: /青浦区/, loc: "121.1241,31.1500", approx: true },
  { re: /奉贤区/, loc: "121.4738,30.9184", approx: true },
  { re: /金山区/, loc: "121.3418,30.7418", approx: true },
  { re: /崇明区/, loc: "121.3974,31.6232", approx: true }
];
function resolveDestInfo(settings, workplace) {
  const cache = (settings && settings.commute_cache) || {};
  if (cache.dest && cache.dest.loc) {
    const p = parseLngLat(cache.dest.loc);
    if (p) return { dest: p, approx: false };
  }
  const ws = String(workplace || "");
  for (const h of WORKPLACE_GEO_HINTS) {
    if (h.re.test(ws)) {
      const p = parseLngLat(h.loc);
      if (p) return { dest: p, approx: h.approx };
    }
  }
  return { dest: null, approx: true };
}

/* ---------- 本机存储与通用小工具 ---------- */
const LS_ANON_PROFILES = "bzf_anon_profiles_v2";
const LS_ANON_SETTINGS = "bzf_anon_settings_v1";
const LS_ANON_YEARS = "bzf_anon_build_years_v1";

function lsGet(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null || raw === undefined) return fallback;
    return JSON.parse(raw);
  } catch (e) { return fallback; }
}
function lsSet(key, val) {
  try { localStorage.setItem(key, JSON.stringify(val)); return true; }
  catch (e) { msg("浏览器本地存储写入失败（可能已满或隐私模式）：" + (e && e.message ? e.message : e), true); return false; }
}
function jparse(v, def) {
  if (v === null || v === undefined) return def;
  if (typeof v === "string") { try { return JSON.parse(v); } catch (e) { return def; } }
  return v;
}
function defaultAnonProfile() {
  return {
    id: "loc_default", name: "默认找房档案", is_active: true,
    workplace: "", current_rent: null, current_area: null,
    family: {},
    preferences: deepMerge(DEFAULT_PREFERENCES, {})
  };
}
function defaultCommuteCache() {
  return {
    geo: {}, dest: {}, drive: {}, drive2: {},
    drive_am: {}, drive_pm: {}, drive_flat: {},
    addr_geo: {}, addr_drive_am: {}, addr_drive_pm: {}, addr_drive_flat: {}
  };
}
function clearCommuteRouteCaches(cache) {
  cache.drive2 = {};
  cache.drive_am = {};
  cache.drive_pm = {};
  cache.drive_flat = {};
  cache.addr_drive_am = {};
  cache.addr_drive_pm = {};
  cache.addr_drive_flat = {};
  return cache;
}
function defaultLocalSettings() {
  return { id: null, amap_web_key: "", commute_cache: defaultCommuteCache(), commute_date: "", commute_stale: false };
}
function normalizeSettingsRow(row) {
  const s = Object.assign(defaultLocalSettings(), row || {});
  s.commute_cache = deepMerge(defaultCommuteCache(), jparse(s.commute_cache, {}) || {});
  return s;
}
function normalizeProfileRow(row) {
  if (!row) return null;
  const p = Object.assign({}, row);
  p.preferences = normalizePreferences(jparse(p.preferences, {}));
  return p;
}

/* ---------- 全站统一偏好规则引擎（页面筛选 / 预告 / 官方网页源共用） ---------- */
function normalizePreferences(raw) {
  const r = (raw && typeof raw === "object") ? raw : {};
  const isLegacy = r.rent_max_2br === undefined &&
    (r.two_bed_max_rent !== undefined || r.min_area !== undefined || r.target_bedrooms !== undefined);
  const base = deepMerge(DEFAULT_PREFERENCES, r);
  let beds;
  if (Array.isArray(r.bedroom_types)) {
    beds = r.bedroom_types.slice();
  } else {
    const t = String(r.target_bedrooms || "");
    if (t === "二房或三房") beds = ["二房", "三房"];
    else if (t === "二房") beds = ["二房"];
    else if (t === "三房") beds = ["三房"];
    else beds = [];
  }
  beds = beds.filter(function (b) { return BED_TYPE_OPTIONS.indexOf(b) >= 0; });
  base.bedroom_types = beds;
  base.target_bedrooms = !beds.length ? "不限" : (beds.length === 1 ? beds[0] : (beds.length === 2 && beds.indexOf("二房") >= 0 && beds.indexOf("三房") >= 0 ? "二房或三房" : "自定义"));
  if (r.rent_max_2br !== undefined) base.rent_max_2br = numOrNull(r.rent_max_2br);
  else base.rent_max_2br = numOrNull(r.two_bed_max_rent);
  if (r.rent_max_3br !== undefined) base.rent_max_3br = numOrNull(r.rent_max_3br);
  else base.rent_max_3br = numOrNull(r.two_bed_max_rent);
  base.rent_max_1br = r.rent_max_1br !== undefined ? numOrNull(r.rent_max_1br) : null;
  base.two_bed_max_rent = base.rent_max_2br;
  base.min_area = numOrNull(base.min_area) || 0;
  base.max_area = numOrNull(base.max_area) || 0;
  base.max_build_age_years = numOrNull(base.max_build_age_years) || 0;
  base.commute_max_tier = intOrNull(base.commute_max_tier) || 0;
  base.big_two_min_area = numOrNull(base.big_two_min_area) || 100;
  base.exclude_districts = Array.isArray(r.exclude_districts) ? r.exclude_districts.slice() : [];
  const defaultGates = isLegacy ? { area: true, rent: true, age: true, commute: false } : DEFAULT_PREFERENCES.gate_toggles;
  base.gate_toggles = deepMerge(defaultGates, (r.gate_toggles && typeof r.gate_toggles === "object") ? r.gate_toggles : {});
  base.push = deepMerge(DEFAULT_PREFERENCES.push, (r.push && typeof r.push === "object") ? r.push : {});
  return base;
}
function getUserPref() { return normalizePreferences((state.profile && state.profile.preferences) || {}); }
function rentCapFor(bclass, pref) {
  const bc = bclass || "多居室/其他";
  let cap;
  if (bc === "二房") cap = numOrNull(pref.rent_max_2br);
  else if (bc === "一房" || bc === "单间") cap = numOrNull(pref.rent_max_1br);
  else cap = numOrNull(pref.rent_max_3br);
  return cap !== null && cap > 0 ? cap : null;
}
function districtExcluded(haystack, pref) {
  const h = String(haystack || "");
  if (!h) return false;
  return (pref.exclude_districts || []).some(function (x) { return x && h.indexOf(x) >= 0; });
}
function bedTargetOk(bclass, pref) {
  return !pref.bedroom_types.length || pref.bedroom_types.indexOf(bclass) >= 0;
}
/* 纯函数：对一条带户型/面积/租金/房龄/通勤字段的房源判定偏好门槛。
   item: { district, bclass, areaLow, areaHigh, rentLow, rentHigh, builtYear, tierRank } */
function matchRowPref(item, pref) {
  const gates = pref.gate_toggles || {};
  const bc = item.bclass || "多居室/其他";
  const areaLow = numOrNull(item.areaLow), areaHigh = numOrNull(item.areaHigh);
  const rentLow = numOrNull(item.rentLow), rentHigh = numOrNull(item.rentHigh);
  const targetOk = bedTargetOk(bc, pref);
  const excluded = districtExcluded(item.district, pref);
  const minArea = Number(pref.min_area || 0), maxArea = Number(pref.max_area || 0);
  let areaState = "ok", areaFailMsg = "";
  if (gates.area) {
    if (minArea > 0) {
      if (areaLow !== null && areaLow >= minArea) areaState = "ok";
      else if (areaHigh !== null && areaHigh < minArea) { areaState = "fail"; areaFailMsg = "面积低于 " + minArea + "㎡ 门槛"; }
      else areaState = "cross";
    }
    if (maxArea > 0) {
      if (areaLow !== null && areaLow > maxArea) { areaState = "fail"; areaFailMsg = "面积高于 " + maxArea + "㎡ 上限"; }
      else if (areaHigh !== null && areaHigh > maxArea && areaState === "ok") areaState = "cross";
    }
  }
  const rentCap = rentCapFor(bc, pref);
  const bigTwoExempt = bc === "二房" && pref.big_two_exempt === true && areaLow !== null && areaLow >= (Number(pref.big_two_min_area) || 100);
  let rentState = "ok";
  if (gates.rent && rentCap !== null && !bigTwoExempt) {
    if (rentLow !== null && rentLow > rentCap) rentState = "fail";
    else if (rentLow !== null && rentHigh !== null && rentHigh > rentCap) rentState = "cross";
    else if (rentLow === null) rentState = "cross";
  }
  const maxAge = Number(pref.max_build_age_years || 0);
  const trust = pref.base_data_trust !== false;
  const builtYear = numOrNull(item.builtYear);
  let ageState = "unknown";
  if (!gates.age || maxAge <= 0) ageState = "ok";
  else if (builtYear !== null && builtYear > 0) ageState = ((new Date().getFullYear() - builtYear) <= maxAge) ? "ok" : "fail";
  const cTier = Number(pref.commute_max_tier || 0);
  let commutePass = true, commuteFailMsg = "";
  if (gates.commute && cTier >= 1 && cTier <= 3) {
    const tr = item.tierRank;
    if (typeof tr === "number" && tr < 9 && tr > cTier - 0.5) {
      commutePass = false;
      commuteFailMsg = "通勤超 " + ["", "一", "二", "三"][cTier] + "档上限";
    }
  }
  const ageOk = ageState !== "fail" && (ageState === "ok" || trust);
  const coreOk = targetOk && !excluded && areaState === "ok" && rentState === "ok" && ageOk && commutePass;
  const failReasons = [];
  if (!targetOk) failReasons.push("非意向户型");
  if (excluded) failReasons.push("属于排除区");
  if (areaState === "fail") failReasons.push(areaFailMsg || "面积不符门槛");
  if (rentState === "fail") failReasons.push("起租超 " + rentCap + " 元上限");
  if (ageState === "fail") failReasons.push("房龄超 " + maxAge + " 年上限");
  if (!commutePass) failReasons.push(commuteFailMsg);
  return {
    targetOk: targetOk, excluded: excluded, areaState: areaState, rentState: rentState,
    ageState: ageState, commutePass: commutePass, rentCap: rentCap, minArea: minArea,
    bigTwoExempt: gates.rent && bigTwoExempt, coreOk: coreOk, failReasons: failReasons
  };
}
function prefSummaryText(pref) {
  const g = pref.gate_toggles || {};
  const parts = [];
  parts.push(pref.bedroom_types.length ? "户型 " + pref.bedroom_types.join("/") : "不限户型");
  if (g.area && (Number(pref.min_area) > 0 || Number(pref.max_area) > 0)) {
    const a = Number(pref.min_area) > 0 ? "≥" + pref.min_area + "㎡" : "";
    const b = Number(pref.max_area) > 0 ? "≤" + pref.max_area + "㎡" : "";
    parts.push("面积 " + (a && b ? (pref.min_area + "–" + pref.max_area + "㎡") : (a || b)));
  } else parts.push("面积不限");
  if (g.rent) {
    const caps = [];
    const c1 = rentCapFor("一房", pref), c2 = rentCapFor("二房", pref), c3 = rentCapFor("三房", pref);
    if (c1) caps.push("一房/单间≤" + c1);
    if (c2) caps.push("二房≤" + c2 + (pref.big_two_exempt ? ("(≥" + pref.big_two_min_area + "㎡豁免)") : ""));
    if (c3) caps.push("三房/其他≤" + c3);
    parts.push(caps.length ? caps.join("，") + "元" : "租金不限");
  } else parts.push("租金不限");
  if (g.age && Number(pref.max_build_age_years) > 0) parts.push("房龄≤" + pref.max_build_age_years + "年" + (pref.base_data_trust !== false ? "(未核实放行)" : "(仅已核实)"));
  else parts.push("房龄不限");
  if (g.commute && Number(pref.commute_max_tier) > 0) parts.push("通勤最多" + pref.commute_max_tier + "档");
  parts.push((pref.exclude_districts && pref.exclude_districts.length) ? "排除 " + pref.exclude_districts.join("、") : "不排除任何区");
  if (pref.hide_ladder_price) parts.push("排除阶梯价");
  if (pref.hide_talent_only) parts.push("排除人才公寓专属");
  return parts.join(" ｜ ");
}
function loadAnonLocalState() {
  let profs = lsGet(LS_ANON_PROFILES, null);
  if (!Array.isArray(profs) || !profs.length) profs = [defaultAnonProfile()];
  state.profiles = profs.map(normalizeProfileRow).filter(Boolean);
  state.profile = state.profiles.find(function (x) { return x.is_active; }) || state.profiles[0];
  state.settings = normalizeSettingsRow(lsGet(LS_ANON_SETTINGS, null));
  const ys = lsGet(LS_ANON_YEARS, []);
  state.customBuildYears = (Array.isArray(ys) ? ys : []).map(function (b) { return Object.assign({}, b, { _own: true }); });
  state.mode = "local"; state.userId = ""; state.userLabel = "";
  syncAmapDest();
}
function saveAnonProfiles() { lsSet(LS_ANON_PROFILES, state.profiles); }
function saveAnonSettings() {
  const s = state.settings || defaultLocalSettings();
  lsSet(LS_ANON_SETTINGS, { amap_web_key: s.amap_web_key || "", commute_cache: s.commute_cache || {}, commute_date: s.commute_date || "", commute_stale: !!s.commute_stale });
}
function saveAnonYears() { lsSet(LS_ANON_YEARS, state.customBuildYears || []); }
function isCloudMode() { return !!(state.mode === "cloud" && state.session && state.session.access_token); }
function syncAmapDest() {
  const cache = (state.settings && state.settings.commute_cache) || {};
  state.amapDest = cache.dest && cache.dest.loc ? parseLngLat(cache.dest.loc) : null;
}
function rebuildBuildYears() {
  state.buildYears = (state.customBuildYears || []).concat(state.baselineBuildYears || []);
}
function parseTsMs(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(String(s || ""));
  if (!m) return null;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5])).getTime();
}
function fetchTimeTag(liveAt) {
  const t1 = parseTsMs(liveAt), t2 = parseTsMs(state.snapCur);
  if (!liveAt || t1 === null) return '<i>时间未标注</i>';
  if (t2 !== null && Math.abs(t2 - t1) < 15 * 60 * 1000) return '<i title="本轮实际拉取">本轮拉取</i>';
  const today = todayStr();
  const short = String(liveAt).slice(0, 10) === today ? String(liveAt).slice(11, 16) : String(liveAt).slice(5, 16);
  return '<i title="该户型明细上次实际拉取时间（缓存复用，非本轮新拉）">拉取于 ' + esc(short) + '</i>';
}

/* ---------- Supabase Auth 与 REST 纯 fetch 客户端（不加载任何外部 SDK） ---------- */
function sbCfg() {
  const c = (typeof publicConfig !== "undefined" && publicConfig) || {};
  const url = String(c.supabaseUrl || "").replace(/\/+$/, "");
  const key = String(c.supabaseAnonKey || "");
  if (!url || !key || url.indexOf("__") === 0 || key.indexOf("__") === 0) return null;
  return { url: url, key: key };
}
function isSupabaseConfigured() { return !!sbCfg(); }

async function sbFetch(path, opts) {
  opts = opts || {};
  const cfg = sbCfg();
  if (!cfg) throw new Error("云同步尚未配置（缺少 supabaseUrl / supabaseAnonKey）");
  const headers = { apikey: cfg.key };
  if (opts.token) headers.Authorization = "Bearer " + opts.token;
  if (opts.body !== undefined && opts.body !== null) headers["Content-Type"] = "application/json";
  if (opts.headers) Object.assign(headers, opts.headers);
  const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = ctrl ? setTimeout(function () { try { ctrl.abort(); } catch (e) {} }, opts.timeoutMs || 15000) : null;
  let resp;
  try {
    resp = await fetch(cfg.url + path, {
      method: opts.method || "GET",
      headers: headers,
      body: opts.body !== undefined && opts.body !== null ? JSON.stringify(opts.body) : undefined,
      signal: ctrl ? ctrl.signal : undefined
    });
  } catch (e) {
    throw new Error("连接云服务失败（请检查本机代理是否放行 *.supabase.co）：" + (e && e.name === "AbortError" ? "请求超时" : (e && e.message ? e.message : "网络错误")));
  } finally {
    if (timer) clearTimeout(timer);
  }
  let j = null;
  if (typeof resp.text === "function") {
    const txt = await resp.text();
    try { j = txt ? JSON.parse(txt) : null; } catch (e) { j = null; }
  } else if (typeof resp.json === "function") {
    try { j = await resp.json(); } catch (e) { j = null; }
  }
  if (!resp.ok) {
    let m = (j && (j.msg || j.message || j.error_description || (typeof j.error === "string" ? j.error : null))) || ("HTTP " + resp.status);
    m = String(m);
    if (/Invalid API key/i.test(m)) m = "云端同步配置 Key 失效（Invalid API key），请联系站长更新 config.js 中的 Supabase Key；免登录本机模式与偏好保存不受影响。";
    else if (/Invalid login credentials/i.test(m)) m = "邮箱或密码错误（首次使用请点「注册新账号」）";
    else if (/User already registered|already been registered/i.test(m)) m = "该邮箱已注册，请直接点「登录」";
    else if (/Password should be/i.test(m)) m = "密码太短，至少需要 6 位";
    else if (/Email not confirmed/i.test(m)) m = "该邮箱尚未确认（请检查邮箱确认链接或联系管理员开启免确认）";
    else if (/rate limit|Too many requests|email rate/i.test(m)) m = "操作或邮件发送太频繁（免费默认邮件限额较低），请稍后再试或直接用「邮箱密码」登录/注册";
    else if (/relation .* does not exist|Could not find the table/i.test(m)) m = "云端数据表尚未初始化（请联系管理员执行建表脚本）";
    else if (resp.status === 401) m = "登录态无效或已过期，请重新登录（" + m + "）";
    else if (resp.status === 403) m = "没有权限执行该操作（受数据库行级安全策略保护）：" + m;
    const err = new Error(m);
    err.status = resp.status;
    throw err;
  }
  return j;
}

function normalizeSbSession(raw) {
  if (!raw) return null;
  const obj = (raw.session && raw.session.access_token) ? raw.session : raw;
  if (!obj.access_token) return null;
  const exp = obj.expires_at
    ? Number(obj.expires_at)
    : (obj.expires_in ? Math.floor(Date.now() / 1000) + Number(obj.expires_in) : Math.floor(Date.now() / 1000) + 3600);
  return { access_token: String(obj.access_token), refresh_token: String(obj.refresh_token || ""), expires_at: exp, user: obj.user || {} };
}
function saveSbSession(s) {
  try { localStorage.setItem(SB_SESSION_LS_KEY, JSON.stringify(s)); } catch (e) {}
}
function clearSbSession() {
  try { localStorage.removeItem(SB_SESSION_LS_KEY); } catch (e) {}
}
async function refreshSbSession() {
  const s = state.session || lsGet(SB_SESSION_LS_KEY, null);
  if (!s || !s.refresh_token) throw new Error("登录态已过期，请重新登录");
  const raw = await sbFetch("/auth/v1/token?grant_type=refresh_token", { method: "POST", body: { refresh_token: s.refresh_token } });
  const ns = normalizeSbSession(raw);
  if (!ns) throw new Error("刷新登录态失败，请重新登录");
  state.session = ns; saveSbSession(ns);
  return ns.access_token;
}
async function ensureFreshToken() {
  if (!state.session || !state.session.access_token) throw new Error("请先登录云账号");
  if (state.session.expires_at && Number(state.session.expires_at) * 1000 < Date.now() + 30000 && state.session.refresh_token) {
    return refreshSbSession();
  }
  return state.session.access_token;
}
async function sbRest(path, method, body, extraHeaders, _retried) {
  const tok = await ensureFreshToken();
  try {
    return await sbFetch(path, { method: method || "GET", body: body, token: tok, headers: extraHeaders });
  } catch (e) {
    if (!_retried && e && e.status === 401 && state.session && state.session.refresh_token) {
      try {
        await refreshSbSession();
        return await sbRest(path, method, body, extraHeaders, true);
      } catch (e2) { /* fall through */ }
    }
    throw e;
  }
}
async function sbInsert(table, payload) {
  const body = Object.assign({ owner_id: state.userId }, payload);
  return await sbRest("/rest/v1/" + table, "POST", body, { Prefer: "return=representation" });
}
async function sbUpdate(table, id, patch) {
  return await sbRest("/rest/v1/" + table + "?id=eq." + encodeURIComponent(id), "PATCH", patch, { Prefer: "return=representation" });
}
async function sbDelete(table, id) {
  return await sbRest("/rest/v1/" + table + "?id=eq." + encodeURIComponent(id), "DELETE");
}

/* ---------- 认证（弹层可选登录/注册，非强制墙） ---------- */
function showLogin() { $("loginView").classList.remove("hidden"); }
function showApp() { $("loginView").classList.add("hidden"); $("appView").classList.remove("hidden"); }
function closeLoginModal() { $("loginView").classList.add("hidden"); }
function setLoginMode(mode) {
  $("pwdForm").classList.toggle("hidden", mode !== "pwd");
  $("emailForm").classList.toggle("hidden", mode !== "email");
  $("tabPwd").className = mode === "pwd" ? "primary" : "";
  $("tabEmail").className = mode === "email" ? "primary" : "";
  $("loginErr").textContent = "";
  state.loginMode = mode;
}
function renderAuthUI() {
  const lb = $("btnLogin"), lo = $("btnLogout"), badge = $("userBadge");
  if (!lb || !lo || !badge) return;
  if (state.mode === "cloud" && state.session && state.session.access_token) {
    lb.classList.add("hidden"); lo.classList.remove("hidden");
    badge.textContent = "☁ 已登录 · " + (state.userLabel || "云账号");
    badge.style.color = "var(--ok)";
  } else {
    lb.classList.remove("hidden"); lo.classList.add("hidden");
    badge.textContent = "本机模式 · 免登录";
    badge.style.color = "";
  }
}
function validEmail(v) { return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(v || "").trim()); }

async function doPasswordAuth(kind) {
  $("loginErr").className = "err";
  $("loginErr").textContent = "";
  const email = ($("pwdEmail").value || "").trim();
  const password = ($("pwdPass").value || "");
  if (!validEmail(email)) { $("loginErr").textContent = "请输入有效邮箱地址"; return; }
  if (password.length < 6) { $("loginErr").textContent = "密码至少 6 位"; return; }
  const btn = kind === "signup" ? $("btnPwdSignup") : $("btnPwdLogin");
  btn.disabled = true;
  const oldTxt = btn.textContent;
  btn.textContent = kind === "signup" ? "注册中…" : "登录中…";
  try {
    let raw;
    if (kind === "signup") {
      raw = await sbFetch("/auth/v1/signup", { method: "POST", body: { email: email, password: password } });
    } else {
      raw = await sbFetch("/auth/v1/token?grant_type=password", { method: "POST", body: { email: email, password: password } });
    }
    if (kind === "signup" && raw && raw.user && Array.isArray(raw.user.identities) && raw.user.identities.length === 0) {
      throw new Error("该邮箱已注册过，请直接点「登录」（或核对密码后重试）。");
    }
    const session = normalizeSbSession(raw);
    if (!session) throw new Error("注册请求成功但未返回登录令牌（若邮箱需确认，请先查收邮件确认后再登录）。");
    state.session = session; saveSbSession(session);
    await enterCloudSession(session);
    if (isCloudMode()) {
      showApp();
      msg("已登录云账号「" + (state.userLabel || "") + "」，偏好与 Key 将按当前账号保存与同步。", false);
    }
  } catch (e) {
    $("loginErr").textContent = (e && e.message) ? e.message : String(e);
  } finally {
    btn.disabled = false; btn.textContent = oldTxt;
  }
}

async function sendOtpCode() {
  $("loginErr").className = "err";
  $("loginErr").textContent = "";
  const email = $("emailInput").value.trim();
  if (!validEmail(email)) { $("loginErr").textContent = "请输入有效邮箱地址"; return; }
  const btn = $("sendEmail");
  btn.disabled = true;
  try {
    await sbFetch("/auth/v1/otp", { method: "POST", body: { email: email, create_user: true } });
    state.pendingOtp = { email: email };
    btn.textContent = "已发送，可重发";
    $("loginErr").className = "okmsg";
    $("loginErr").textContent = "验证码已发送至 " + email + "。若收不到或提示限流，请改用「邮箱密码」登录/注册。";
  } catch (e) {
    $("loginErr").className = "err";
    $("loginErr").textContent = (e && e.message) ? e.message : String(e);
  } finally {
    btn.disabled = false;
  }
}
async function submitOtp() {
  $("loginErr").className = "err";
  $("loginErr").textContent = "";
  const p = state.pendingOtp;
  if (!p || !p.email) { $("loginErr").textContent = "请先点击「获取验证码」"; return; }
  const code = ($("emailCode").value || "").trim();
  if (!code) { $("loginErr").textContent = "请输入邮件中的验证码"; return; }
  $("submitOtp").disabled = true;
  try {
    const raw = await sbFetch("/auth/v1/verify", { method: "POST", body: { email: p.email, token: code, type: "email" } });
    const session = normalizeSbSession(raw);
    if (!session) throw new Error("验证码校验返回异常，请重试");
    state.session = session; saveSbSession(session);
    state.pendingOtp = null;
    $("emailCode").value = "";
    await enterCloudSession(session);
    if (isCloudMode()) {
      showApp();
      msg("已登录云账号「" + (state.userLabel || "") + "」，偏好与 Key 将按当前账号加载/保存。", false);
    }
  } catch (e) {
    $("loginErr").textContent = (e && e.message) ? e.message : String(e);
  } finally {
    $("submitOtp").disabled = false;
  }
}

/* ---------- 公开静态数据读取（无需登录，不碰云库 listings） ---------- */
async function fetchJsonPath(path, buster) {
  const suffix = buster ? (path.indexOf("?") >= 0 ? "&" : "?") + "v=" + encodeURIComponent(buster) : "";
  const urls = DATA_BASE ? [DATA_BASE + path + suffix, path + suffix] : [path + suffix];
  for (let i = 0; i < urls.length; i++) {
    try {
      const r = await fetch(urls[i], { cache: buster ? "no-cache" : "default" });
      if (r.ok) return await r.json();
    } catch (e) { /* try next */ }
  }
  return null;
}

function applyPublicPack(webPack, legacySnap, prevPack) {
  state.projects = {};
  state.rawDt = [];
  if (webPack && Array.isArray(webPack.items) && webPack.projects) {
    state.legacyFullProjects = false;
    state.snapMeta = webPack.meta || {};
    state.snapCur = webPack.snap_at || "";
    state.snapPrev = (prevPack && prevPack.prev_snapshot_at) || webPack.prev_snapshot_at || "";
    Object.keys(webPack.projects).forEach(function (pid) {
      const pj = Object.assign({}, webPack.projects[pid]);
      pj.projectId = pj.projectId || pid;
      state.projects[String(pid)] = pj;
    });
    state.rawDt = webPack.items.map(function (it) {
      const pid = String(it.pid || "");
      return {
        item_key: it.key, project_key: pid, source_type: "ssb_dt",
        project: it.project, township: it.township, layout: it.layout,
        bedroom_class: it.bclass, detail_json: it.detail_json || {},
        source_url: SSB_PROJECT_URL(pid)
      };
    });
  } else if (legacySnap && Array.isArray(legacySnap.rows)) {
    state.legacyFullProjects = true;
    state.textsLoaded = true;
    state.snapMeta = legacySnap.meta || {};
    state.snapCur = legacySnap.snap_at || "";
    state.snapPrev = (prevPack && prevPack.prev_snapshot_at) || legacySnap.prev_snapshot_at || "";
    const dtRows = [];
    legacySnap.rows.forEach(function (r) {
      if (r.source_type === "ssb_proj") {
        const pj = r.detail_json || {};
        pj.projectId = pj.projectId || r.project_key;
        pj.projectName = pj.projectName || r.project;
        pj.projectDistrict = pj.projectDistrict || r.township;
        state.projects[String(r.project_key)] = pj;
      } else if (r.source_type === "ssb_dt") {
        dtRows.push(r);
      }
    });
    state.rawDt = dtRows;
  } else {
    throw new Error("公开房源数据包获取失败（web_pack.json 与 latest_snapshot.json 均不可用）");
  }
  state.rowsCur = state.rawDt.length;
}

async function loadAll(opts) {
  opts = opts || {};
  msg("正在加载公开房源数据…");
  try {
    state.loadBuster = String(Date.now());
    const [webPack, ph, exFile, prevPack, baseBy] = await Promise.all([
      fetchJsonPath("data/web_pack.json", state.loadBuster),
      fetchJsonPath("data/photo_index.json", state.loadBuster),
      fetchJsonPath("data/extras.json", state.loadBuster),
      fetchJsonPath("data/delta_prev.json", state.loadBuster),
      fetchJsonPath("data/build_baseline.json", state.loadBuster)
    ]);
    const legacySnap = (webPack && webPack.items) ? null : await fetchJsonPath("data/latest_snapshot.json", state.loadBuster);
    state.photoIndex = ph || ((exFile && exFile.photo_index) || {});
    state.extras = exFile || state.extras;
    state.pdMap = {};
    (state.extras.pd_projects || []).forEach(function (p) { state.pdMap[String(p.pid)] = p; });
    state.commentMap = {};
    (state.extras.comments || []).forEach(function (c) {
      const list = state.commentMap[c.key] || (state.commentMap[c.key] = []);
      list.push(c);
    });
    state.photoSet = new Set();
    Object.keys(state.photoIndex).forEach(function (pid) {
      const v = state.photoIndex[pid] || {};
      (v.plans || []).concat(v.images || [], v.pdphotos || []).forEach(function (fid) { state.photoSet.add(fid); });
    });
    state.baselineBuildYears = ((baseBy && baseBy.items) || []).map(function (b, idx) {
      return Object.assign({}, b, { id: "base_" + idx, _baseline: true, _own: false });
    });
    applyPublicPack(webPack, legacySnap, prevPack);
    state.deltaData = Object.assign({ prev_dt: {}, day_base_dt: {}, removed_list: [], day_removed_list: [] }, prevPack || {});

    if (state.mode === "cloud" && state.session) {
      if (opts.refreshCloud) await loadCloudTablesIntoState();
    } else {
      loadAnonLocalState();
    }
    rebuildBuildYears();
    syncAmapDest();
    if (!state.searchInited) {
      syncSearchInputsToPref();
      if ($("lHideLadder")) $("lHideLadder").checked = !!getUserPref().hide_ladder_price;
      state.searchInited = true;
    }
    evaluateAll();
    computeChanges();
    renderAll();
    renderAuthUI();
    showApp();
    msg("");
    loadProjectTexts(); // 非首屏必需，后台非阻塞补齐，完成后仅按需刷新打开中的详情弹窗
    maybeAutoCommute();
  } catch (e) {
    msg("加载失败：" + (e && e.message ? e.message : e), true);
    throw e;
  }
}

/* 项目介绍/规则长文本后台加载：不阻塞首屏 */
function loadProjectTexts() {
  if (state.textsLoaded) return Promise.resolve();
  if (state.textsLoading) return state.textsLoading;
  state.textsLoading = fetchJsonPath("data/project_texts.json", state.loadBuster)
    .then(function (tx) {
      if (tx && typeof tx === "object") {
        Object.keys(tx).forEach(function (pid) {
          if (state.projects[pid]) Object.assign(state.projects[pid], tx[pid]);
        });
      }
      state.textsLoaded = true;
      reopenDetailPreserveScroll();
    })
    .catch(function () { state.textsLoaded = true; })
    .then(function () { state.textsLoading = null; });
  return state.textsLoading;
}
function reopenDetailPreserveScroll() {
  const mask = $("detailMask"), panel = $("detailPanel");
  if (!mask || !panel || mask.classList.contains("hidden") || !state.detail.pid) return;
  if (state.pdMap[String(state.detail.pid)]) return;
  const mt = mask.scrollTop, pt = panel.scrollTop;
  openDetail(state.detail.pid, state.detail.key);
  mask.scrollTop = mt; panel.scrollTop = pt;
}

/* ---------- 云账号多用户档案/设置/房龄读写（仅登录态访问，全部携带用户 JWT + RLS） ---------- */
async function fetchCloudRows(table, orderCol, asc) {
  if (!isCloudMode()) return [];
  const q = "/rest/v1/" + table + "?select=*" + (orderCol ? "&order=" + encodeURIComponent(orderCol) + "." + (asc ? "asc" : "desc") : "");
  const rows = await sbRest(q, "GET");
  return Array.isArray(rows) ? rows : [];
}

async function loadCloudBuildYears() {
  const rows = await fetchCloudRows("build_years", "created_at", false);
  state.customBuildYears = rows.map(function (b) { return Object.assign({}, b, { _own: true }); });
  rebuildBuildYears();
}

async function loadCloudTablesIntoState() {
  let profs = await fetchCloudRows("profiles", "created_at", true);
  profs = profs.map(normalizeProfileRow);
  if (!profs.length) {
    const baseP = state.profile || defaultAnonProfile();
    const payload = {
      name: baseP.name || "我的保租房档案", is_active: true,
      workplace: baseP.workplace || "",
      current_rent: baseP.current_rent != null ? baseP.current_rent : null,
      current_area: baseP.current_area != null ? baseP.current_area : null,
      family: baseP.family || {},
      preferences: normalizePreferences(baseP.preferences || {})
    };
    const created = await sbInsert("profiles", payload);
    profs = (Array.isArray(created) ? created : []).map(normalizeProfileRow);
    if (!profs.length) profs = (await fetchCloudRows("profiles", "created_at", true)).map(normalizeProfileRow);
  }
  state.profiles = profs.filter(Boolean);
  state.profile = state.profiles.find(function (p) { return p.is_active; }) || state.profiles[0];

  const seRows = await sbRest("/rest/v1/settings?select=*&limit=1", "GET");
  if (Array.isArray(seRows) && seRows.length) {
    state.settings = normalizeSettingsRow(seRows[0]);
  } else {
    const ins = await sbInsert("settings", { amap_web_key: "", commute_cache: defaultLocalSettings().commute_cache });
    if (Array.isArray(ins) && ins[0]) state.settings = normalizeSettingsRow(ins[0]);
    else state.settings = defaultLocalSettings();
  }
  await loadCloudBuildYears();
  syncAmapDest();
}

async function enterCloudSession(session) {
  state.session = normalizeSbSession(session) || session;
  if (state.session && state.session.access_token) saveSbSession(state.session);
  const u = (state.session && state.session.user) || {};
  state.userId = String(u.id || "");
  state.userLabel = String(u.email || u.phone || "云用户").split("@")[0].slice(0, 24);
  state.mode = "cloud";
  try {
    await loadCloudTablesIntoState();
  } catch (e) {
    // 云端表读取失败不能假装已存云端：退回本机模式并明确提示
    clearSbSession();
    state.mode = "local"; state.session = null; state.userId = "";
    loadAnonLocalState(); rebuildBuildYears();
    renderAuthUI(); evaluateAll(); computeChanges(); renderAll();
    msg("云账号数据读取失败，已退回本机模式（本次未写入云端）：" + e.message, true);
    return;
  }
  evaluateAll(); computeChanges(); renderAll(); renderAuthUI();
  msg("", false);
  maybeAutoCommute();
}

async function restoreOptionalCloudSession() {
  try {
    const saved = lsGet(SB_SESSION_LS_KEY, null);
    if (!saved || !saved.access_token || !isSupabaseConfigured()) { renderAuthUI(); return; }
    let sess = normalizeSbSession(saved);
    if (!sess) { clearSbSession(); renderAuthUI(); return; }
    state.session = sess;
    if (sess.expires_at && Number(sess.expires_at) * 1000 < Date.now() + 30000 && sess.refresh_token) {
      await refreshSbSession();
      sess = state.session;
    }
    await enterCloudSession(sess);
    if (isCloudMode()) msg("已恢复云账号「" + state.userLabel + "」登录状态。", false);
  } catch (e) {
    clearSbSession();
    if (isCloudMode()) loadAnonLocalState();
    renderAuthUI();
  }
}

/* 设置保存路由：云端登录写云表；未登录写本机 localStorage（绝不匿名请求云库导致 401） */
async function saveSettingsPatch(patch) {
  if (!state.settings) state.settings = defaultLocalSettings();
  Object.assign(state.settings, patch);
  if (isCloudMode()) {
    try {
      if (state.settings.id) {
        const rows = await sbUpdate("settings", state.settings.id, patch);
        if (Array.isArray(rows) && rows[0]) state.settings = normalizeSettingsRow(rows[0]);
        return null;
      }
      const insPayload = Object.assign({ amap_web_key: state.settings.amap_web_key || "" }, patch);
      const ins = await sbInsert("settings", insPayload);
      if (Array.isArray(ins) && ins[0]) state.settings = normalizeSettingsRow(ins[0]);
      return null;
    } catch (e) {
      return new Error("云端设置保存失败：" + (e && e.message ? e.message : e) + "（本次修改暂留在当前页面）");
    }
  }
  saveAnonSettings();
  return null;
}

/* ---------- 通勤 ---------- */
let lastAmapCall = 0;
async function amapCall(service, params, key) {
  const wait = Math.max(0, lastAmapCall + 380 - Date.now());
  if (wait > 0) await new Promise(function (r) { setTimeout(r, wait); });
  lastAmapCall = Date.now();
  const qs = Object.keys(params).map(function (k) { return k + "=" + encodeURIComponent(params[k]); }).join("&");
  let resp;
  try { resp = await fetch(AMAP_HOST + "/" + service + "?" + qs + "&key=" + encodeURIComponent(key) + "&output=JSON"); }
  catch (e) { throw new Error("连接高德服务失败（检查网络/代理）：" + (e && e.message ? e.message : "未知错误")); }
  let j;
  try { j = await resp.json(); }
  catch (e) { throw new Error("高德返回非 JSON（HTTP " + resp.status + "，检查 Key 类型或代理拦截）"); }
  if (j.status !== "1") {
    const info = String(j.infocode || "");
    if (info === "10001") throw new Error("高德 Key 无效或类型不对（需「Web服务」类型，Web端 JS Key 不能调 REST 接口）");
    if (["10044", "10045", "10003", "10021"].indexOf(info) >= 0) throw new Error("高德今日配额或用频超限（" + info + "），次日续算");
    if (info === "10002") throw new Error("高德参数错误：" + (j.info || info));
    throw new Error("高德接口异常：" + (j.info || info) + "（" + info + "）");
  }
  return j;
}
function isMorningRush() {
  const d = new Date(), day = d.getDay(), m = d.getHours() * 60 + d.getMinutes();
  return day >= 1 && day <= 5 && m >= 450 && m <= 570; // 工作日 07:30–09:30
}
function isEveningRush() {
  const d = new Date(), day = d.getDay(), m = d.getHours() * 60 + d.getMinutes();
  return day >= 1 && day <= 5 && m >= 1020 && m <= 1170; // 工作日 17:00–19:30
}
function periodKeyNow() {
  if (isMorningRush()) return "am";
  if (isEveningRush()) return "pm";
  return "flat";
}
function bucketLabel(k) {
  if (k === "pm") return "晚高峰";
  if (k === "flat") return "平峰实时";
  if (k === "unknown") return "时段未标记";
  return "早高峰";
}
function commuteRecordTime(c) {
  if (!c) return "";
  return [c.date || c.calc_date || "", c.at || c.calc_at || c.updated_at || ""]
    .map(function (s) { return String(s || "").trim(); })
    .filter(Boolean).join(" ");
}
function shortCommuteTime(c) {
  const s = commuteRecordTime(c);
  if (!s) return "";
  const m = s.match(/(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})/);
  if (m) return m[1].slice(5) + " " + m[2];
  return s.length > 16 ? s.slice(5, 16) : s;
}
function commuteTimeLabel(c, fallbackBucket) {
  if (c && c._timeUnknown) return "旧缓存时段未标记";
  let b = (c && (c._timeBucket || c.rush)) || fallbackBucket || "am";
  if (b === true || b === "am") b = "am";
  else if (b === "pm") b = "pm";
  else if (b === false || b === "flat") b = "flat";
  else b = fallbackBucket || "am";
  return bucketLabel(b);
}
function splitProjectAddresses(address, district) {
  let districtPrefix = "";
  const dm0 = String(district || "").match(/^.*?区/);
  if (dm0) districtPrefix = dm0[0];
  return String(address || "").split(/[、,，;；\n]+/).map(function (s) { return s.trim(); })
    .filter(Boolean).map(function (raw) {
      const dm = raw.match(/^(.+?区)/);
      if (dm) districtPrefix = dm[1];
      let full = raw;
      if (districtPrefix && !/^.+?区/.test(full)) full = districtPrefix + full;
      return { raw: raw, full: full };
    });
}
const LS_COMMUTE_VIEW = "radar_commute_view_v1";
function getCommuteView(pref) {
  if (!state.commuteView || !state.commuteView._init) {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(LS_COMMUTE_VIEW) || "{}"); } catch (e) { saved = {}; }
    state.commuteView = {
      _init: true,
      metric: (saved && saved.metric) || (pref && pref.commute_metric) || "time",
      bucket: (saved && saved.bucket) || "am"
    };
  }
  return state.commuteView;
}
function setCommuteView(patch) {
  const v = getCommuteView({});
  Object.assign(v, patch || {});
  try { localStorage.setItem(LS_COMMUTE_VIEW, JSON.stringify({ metric: v.metric, bucket: v.bucket })); } catch (e) {}
  evaluateAll(); computeChanges(); renderAll();
}
// 早/晚/平峰独立缓存池。旧版 drive2 只有明确 rush 标记才能进入对应时段；
// 缺少 rush 的记录只作为“时段未知”的里程兜底，不能冒充早高峰耗时。
function decorateDrive(c, source, bucket) {
  let timeBucket = bucket;
  let timeUnknown = false;
  if (source === "drive2") {
    if (c.rush === true || c.rush === "am") timeBucket = "am";
    else if (c.rush === "pm") timeBucket = "pm";
    else if (c.rush === false || c.rush === "flat") timeBucket = "flat";
    else { timeBucket = "unknown"; timeUnknown = true; }
  }
  return Object.assign({}, c, { _source: source, _timeBucket: timeBucket, _timeUnknown: timeUnknown });
}
function activeDriveMap(cache, bucket, opts) {
  opts = opts || {};
  const out = {};
  const unknown = {};
  const d2 = (cache && cache.drive2) || {};
  Object.keys(d2).forEach(function (pid) {
    const c = d2[pid];
    if (!c || (c.min === undefined || c.min === null) && (c.km === undefined || c.km === null)) return;
    let match = false;
    if (bucket === "am" && (c.rush === true || c.rush === "am")) match = true;
    else if (bucket === "pm" && c.rush === "pm") match = true;
    else if (bucket === "flat" && (c.rush === false || c.rush === "flat")) match = true;
    if (match) out[pid] = decorateDrive(c, "drive2", bucket);
    else if (c.rush === undefined || c.rush === null) unknown[pid] = decorateDrive(c, "drive2", bucket);
  });
  const bmap = (cache && cache["drive_" + bucket]) || {};
  Object.keys(bmap).forEach(function (pid) {
    const c = bmap[pid];
    if (c && (c.min !== undefined && c.min !== null || c.km !== undefined && c.km !== null)) {
      out[pid] = decorateDrive(c, "drive_" + bucket, bucket);
    }
  });
  if (opts.includeUnknownLegacy) {
    Object.keys(unknown).forEach(function (pid) {
      if (!out[pid]) out[pid] = unknown[pid];
    });
  }
  return out;
}
// 纯函数算档：km 模式优先按高德驾车里程；无驾车结果回退直线推定
function computeCommuteTier(driveMin, driveKm, straightKm, pref, metric) {
  const t1 = Number(pref.tier1_max_min), t2 = Number(pref.tier2_max_min), t3 = Number(pref.tier3_max_min);
  const k1 = Number(pref.tier1_max_km || 20), k2 = Number(pref.tier2_max_km || 30), k3 = Number(pref.tier3_max_km || 40);
  let tier = "待算", tierRank = 9, tierEstimated = true, tierMode = metric === "km" ? "km" : "time";
  if (metric === "km" && driveKm !== null && driveKm !== undefined && !isNaN(Number(driveKm))) {
    const km = Number(driveKm);
    tierEstimated = false; tierMode = "km";
    if (km <= k1) { tier = "一档"; tierRank = 0; }
    else if (km <= k2) { tier = "二档"; tierRank = 1; }
    else if (km <= k3) { tier = "三档"; tierRank = 2; }
    else { tier = "较远"; tierRank = 3; }
  } else if (driveMin !== null && driveMin !== undefined) {
    tierEstimated = false; tierMode = "time";
    if (driveMin <= t1) { tier = "一档"; tierRank = 0; }
    else if (driveMin <= t2) { tier = "二档"; tierRank = 1; }
    else if (driveMin <= t3) { tier = "三档"; tierRank = 2; }
    else { tier = "较远"; tierRank = 3; }
  } else if (straightKm !== null && straightKm !== undefined) {
    tierMode = "straight";
    if (straightKm <= 7) { tier = "推定一档"; tierRank = 0.5; }
    else if (straightKm <= 15) { tier = "推定二档"; tierRank = 1.5; }
    else if (straightKm <= 25) { tier = "推定三档"; tierRank = 2.5; }
    else { tier = "推定较远"; tierRank = 3.5; }
  }
  return { tier: tier, tierRank: tierRank, tierEstimated: tierEstimated, tierMode: tierMode };
}

/* 预告卡片通勤：复用找房同一套工作地/缓存池/分档口径。
   已匹配随申办镜像的项目优先用 pid 坐标与驾车缓存；纯预告无精确坐标时按所在区中心直线粗估并明确标注。 */
function noticeAddrDistrict(n) {
  const text = String((n && n.projectAddress) || "") + " " + String((n && n.projectName) || "");
  for (const d of SH_DISTRICT_NAMES) { if (text.indexOf(d) >= 0) return d; }
  // 部分地址省略“浦东”只写“新区xx路”，上海“新区”仅指浦东新区
  if (/新区[一-龥]{0,6}(路|镇|街道|弄)/.test(text)) return "浦东新区";
  // 退回项目区字段，但“市管范围”/街道名不能作为区中心定位依据
  const nd = (typeof noticeDistrict === "function" && noticeDistrict(n)) || "";
  if (nd && /区$/.test(nd) && SH_DISTRICT_NAMES.indexOf(nd) >= 0) return nd;
  return "";
}
function commuteForNotice(n, lv) {
  try {
    const prof = state.profile || {};
    const pref = deepMerge(DEFAULT_PREFERENCES, prof.preferences || {});
    const cv = getCommuteView(pref);
    const cache = (state.settings && state.settings.commute_cache) || {};
    const di = resolveDestInfo(state.settings, prof.workplace || "");
    const dest = di.dest || state.amapDest;
    if (!dest) return null;
    const driveByPid = activeDriveMap(cache, cv.bucket, { includeUnknownLegacy: true });
    const driveByName = cache.drive || {};
    // 仅可信随申办 pid 可查随申办项目/驾车缓存：已核实的门牌镜像 lv.pid，或随申办原生公告 pid。
    // 明珠 lease_home_pd 的裸 pid 与随申办数字 pid 是两套命名空间，绝不能直接拿去 state.projects 撞号。
    let ssbPid = "";
    if (lv && lv.pid && state.projects[String(lv.pid)]) ssbPid = String(lv.pid);
    if (!ssbPid && n && n.source === "ssb_notice" && n.pid != null && state.projects[String(n.pid)]) {
      ssbPid = String(n.pid);
    }
    const pj = ssbPid ? state.projects[ssbPid] : null;
    let pd = null;
    if (!pj && state.pdMap && n && n.source === "lease_home_pd" && n.pid != null) {
      const pdKey = String(n.pid).replace(/^pd:/, "");
      if (pdKey && state.pdMap[pdKey]) pd = state.pdMap[pdKey];
    }
    const src = pj || pd;
    let lon = null, lat = null;
    if (src) {
      lon = numOrNull(src.lon !== undefined ? src.lon : src.locationX);
      lat = numOrNull(src.lat !== undefined ? src.lat : src.locationY);
    }
    // 个别明珠地址直接写成经纬度文本（如 “31.19°N,121.54°E”），兜底解析
    if (lon === null || lat === null) {
      const text = String((n && n.projectAddress) || "");
      const latM = text.match(/([0-9]{2}\.[0-9]+)\s*°?\s*N/);
      const lonM = text.match(/([0-9]{3}\.[0-9]+)\s*°?\s*E/);
      if (latM && lonM) { lat = Number(latM[1]); lon = Number(lonM[1]); }
    }
    let drive = null;
    if (ssbPid && driveByPid[ssbPid]) drive = driveByPid[ssbPid];
    if (!drive && n && n.projectName && driveByName[n.projectName]) {
      drive = decorateDrive(driveByName[n.projectName], "name", cv.bucket);
      if (drive.rush === undefined || drive.rush === null) drive._timeUnknown = true;
    }
    const driveTimeUnknown = !!(drive && drive._timeUnknown);
    const driveMinRaw = drive && drive.min != null && drive.min !== "" ? Number(drive.min) : null;
    const driveMin = driveTimeUnknown ? null : driveMinRaw;
    const driveKm = drive && drive.km != null && drive.km !== "" ? Number(drive.km) : null;
    const addrText = (src && (src.projectLocation || src.addr)) || (n && n.projectAddress) || "";
    const addrList = splitProjectAddresses(addrText, (src && src.projectDistrict) || noticeAddrDistrict(n));
    let straightKm = null, coordApprox = false;
    if (lon !== null && lat !== null && !isNaN(lon) && !isNaN(lat)) {
      straightKm = Math.round(haversineKm(lon, lat, dest.lng, dest.lat) * 10) / 10;
    } else {
      // 无精确坐标：从详细地址提取行政区，按区中心粗估（“市管范围”/街道名不参与）
      const dname = noticeAddrDistrict(n) || (pj && SH_DISTRICT_NAMES.indexOf(pj.projectDistrict || "") >= 0 ? pj.projectDistrict : "");
      for (const h of WORKPLACE_GEO_HINTS) {
        if (dname && h.re.test(dname)) {
          const c = parseLngLat(h.loc);
          if (c) {
            straightKm = Math.round(haversineKm(c.lng, c.lat, dest.lng, dest.lat) * 10) / 10;
            coordApprox = true;
          }
          break;
        }
      }
    }
    if (driveMin === null && driveKm === null && straightKm === null) return null;
    const tr = computeCommuteTier(driveMin, driveKm, straightKm, pref, cv.metric);
    return {
      tier: tr.tier, tierRank: tr.tierRank, tierEstimated: tr.tierEstimated, tierMode: tr.tierMode,
      driveMin: driveMin, driveKm: driveKm, straightKm: straightKm,
      driveTimeUnknown: driveTimeUnknown, driveShort: shortCommuteTime(drive),
      multiSite: addrList.length > 1, addressCount: addrList.length,
      bucket: cv.bucket, coordApprox: coordApprox, destApprox: !!di.approx
    };
  } catch (e) { return null; }
}
function commuteCacheSuffix(cm) {
  const tm = cm && cm.driveShort ? " · " + cm.driveShort : "";
  const multi = cm && cm.multiSite ? ' <span title="该项目含多个分散地址，当前仅为随申办登记代表坐标">ⓘ代表点</span>' : "";
  return { tm: tm, multi: multi };
}
function noticeCommuteText(cm) {
  if (!cm) return "";
  const bl = commuteTimeLabel(cm, cm.bucket || "am");
  const sx = commuteCacheSuffix(cm);
  if (cm.driveMin != null) {
    if (cm.tierMode === "km" && cm.driveKm != null) {
      return "驾车 <b>" + cm.driveKm + " km</b> / " + cm.driveMin + " 分钟（" + bl + sx.tm + "）" + sx.multi;
    }
    return "驾车约 <b>" + cm.driveMin + " 分钟</b>" + (cm.driveKm != null ? " / " + cm.driveKm + " km" : "") + "（" + bl + sx.tm + "）" + sx.multi;
  }
  if (cm.driveKm != null && cm.driveTimeUnknown) {
    return "驾车里程 <b>" + cm.driveKm + " km</b>（旧缓存未标时段" + sx.tm + "，耗时不按高峰使用）" + sx.multi;
  }
  if (cm.straightKm != null) {
    return "直线约 <b>" + cm.straightKm + " km</b>" + (cm.coordApprox ? "（按区中心粗估）" : "（未算" + bl + "驾车）") + sx.multi;
  }
  return "";
}
async function recalcCommute(manual) {
  const key = state.settings && state.settings.amap_web_key;
  if (!key) { if (manual) msg("未配置高德 Web服务 Key，通勤显示直线距离。", true); return; }
  if (state.commuteRunning) return;
  state.commuteRunning = true;
  const pk = periodKeyNow(), pLabel = bucketLabel(pk);
  try {
    const workplace = String((state.profile && state.profile.workplace) || "").trim();
    const cache = deepMerge(defaultCommuteCache(), state.settings.commute_cache || {});
    let destLoc = cache.dest && cache.dest.name === workplace ? cache.dest.loc : "";
    if (!destLoc) {
      if (manual) msg("正在定位工作地「" + workplace + "」…");
      let j = await amapCall("v3/geocode/geo", { address: workplace, city: "上海" }, key);
      let gl = j.geocodes || [];
      if (!gl.length) {
        j = await amapCall("v3/place/text", { keywords: workplace, city: "上海", citylimit: "true", offset: "1" }, key);
        const pois = j.pois || [];
        if (pois.length && pois[0].location) destLoc = pois[0].location;
      } else destLoc = gl[0].location;
      if (!destLoc) throw new Error("定位不到工作地，请写得更具体（带区名/路名）");
      cache.dest = { name: workplace, loc: destLoc };
      clearCommuteRouteCaches(cache);
    }
    state.amapDest = parseLngLat(destLoc);
    const pids = {};
    state.evaluated.forEach(function (x) {
      if (x.coreOk && x.lon !== null && x.lat !== null && !pids[x.pid]) pids[x.pid] = { lon: x.lon, lat: x.lat };
    });
    const allPids = Object.keys(pids);
    const bmap = Object.assign({}, cache["drive_" + pk] || {});
    let todo = allPids.filter(function (pid) {
      const c = bmap[pid];
      return !(c && typeof c.min === "number" && c.min > 0);
    });
    if (manual && !todo.length) {
      if (confirm("当前「" + pLabel + "」缓存已覆盖 " + allPids.length + " 个候选项目，是否强制按当前实时路况全部重算？\n（只会更新「" + pLabel + "」缓存，不影响其他时段缓存；消耗高德配额）")) {
        todo = allPids.slice();
      } else {
        msg("已取消重算；「" + pLabel + "」缓存保持不变。", false);
        return;
      }
    }
    if (!todo.length) {
      if (state.settings && (state.settings.commute_date !== todayStr() || state.settings.commute_stale)) {
        await saveSettingsPatch({ commute_date: todayStr(), commute_stale: false });
      }
      msg("「" + pLabel + "」缓存已齐全（" + allPids.length + " 个候选项目），其他时段缓存未改动。", false);
      return;
    }
    if (manual) msg("正在计算「" + pLabel + "」口径 " + todo.length + " / " + allPids.length + " 个候选项目的驾车通勤（仅更新此口径缓存）…");
    let ok = 0, fail = 0;
    for (let i = 0; i < todo.length; i += 90) {
      const chunk = todo.slice(i, i + 90);
      const origins = chunk.map(function (pid) { return pids[pid].lon + "," + pids[pid].lat; }).join("|");
      let j;
      try { j = await amapCall("v3/distance", { origins: origins, destination: destLoc, type: "1" }, key); }
      catch (e) { if (String(e.message).indexOf("配额") >= 0) throw e; fail += chunk.length; continue; }
      const got = {};
      (j.results || []).forEach(function (r) {
        const idx = Number(r.origin_id) - 1;
        if (idx >= 0 && idx < chunk.length && r.distance && r.duration) {
          got[chunk[idx]] = { km: Math.round(Number(r.distance) / 100) / 10, min: Math.round(Number(r.duration) / 60), at: hmNow(), date: todayStr(), rush: pk };
        }
      });
      chunk.forEach(function (pid) {
        if (got[pid]) {
          bmap[pid] = got[pid];
          if (pk === "am") cache.drive2[pid] = Object.assign({}, got[pid], { rush: true });
          ok++;
        } else {
          if (!(bmap[pid] && typeof bmap[pid].min === "number")) bmap[pid] = { km: null, min: null, fail: true, at: hmNow(), date: todayStr(), rush: pk };
          fail++;
        }
      });
    }
    cache["drive_" + pk] = bmap;
    cache["meta_" + pk] = { at: hmNow(), calc_date: todayStr(), label: pLabel };
    cache.period = pLabel;
    cache.calc_date = todayStr();
    cache.at = hmNow();
    const saveErr = await saveSettingsPatch({ commute_cache: cache, commute_date: todayStr(), commute_stale: false });
    if (saveErr) msg(saveErr.message, true);
    // 视图切到刚计算的口径，用户立即看到结果
    setCommuteView({ bucket: pk });
    if (manual) msg("「" + pLabel + "」通勤算路完成：本次成功 " + ok + " 个 / 候选 " + allPids.length + " 个（此口径缓存共 " + Object.keys(bmap).filter(function (k) { return bmap[k] && bmap[k].min != null; }).length + " 个）" +
      (fail ? "，" + fail + " 个失败（保留旧值或显示直线）" : "") + "。早/晚/平峰其他缓存未覆盖。", false);
  } catch (e) {
    if (state.settings) {
      state.settings.commute_stale = true;
      try { await saveSettingsPatch({ commute_stale: true }); } catch (e2) { /* ignore */ }
    }
    msg("通勤算路失败（「" + pLabel + "」口径旧缓存已保留）：" + e.message, true);
  } finally {
    state.commuteRunning = false;
  }
}
function maybeAutoCommute() {
  const s = state.settings;
  if (!s || !s.amap_web_key || state.commuteRunning) return;
  // 只在早高峰自动算路，且只写早高峰缓存（drive_am），不碰晚高峰/平峰
  if (!isMorningRush()) return;
  const cache = s.commute_cache || {};
  const bmap = cache.drive_am || {};
  const meta = cache.meta_am || {};
  const corePids = {};
  state.evaluated.forEach(function (x) { if (x.coreOk && x.lon !== null && x.lat !== null) corePids[x.pid] = 1; });
  const need = Object.keys(corePids).some(function (pid) { return !(bmap[pid] && typeof bmap[pid].min === "number"); });
  if (!need && meta.calc_date === todayStr() && !s.commute_stale) return;
  recalcCommute(false);
}

/* ---------- 房龄台账匹配：个人核实优先覆盖公共基线；个人内优先项目 ID 再名称 ---------- */
function findBuildYear(pid, name) {
  const id = String(pid || "");
  const matchIn = function (list) {
    list = list || [];
    if (id) {
      const hit = list.filter(function (b) { return String(b.project_key || "") === id; })[0];
      if (hit) return hit;
    }
    if (name) return list.filter(function (b) { return b.project_name === name; })[0] || null;
    return null;
  };
  return matchIn(state.customBuildYears) || matchIn(state.baselineBuildYears) || null;
}
async function saveBuildYear(name, pid, year, url, date) {
  const old = findBuildYear(pid, name);
  const pk = String(pid || (old && old._own && old.project_key) || "");
  const payload = { project_name: name, built_year: Number(year), source_url: url, source_date: date };
  if (pk) payload.project_key = pk;
  if (isCloudMode()) {
    try {
      const upPayload = Object.assign({}, payload, { owner_id: state.userId, project_key: payload.project_key || "", updated_at: new Date().toISOString() });
      await sbRest("/rest/v1/build_years?on_conflict=owner_id,project_name", "POST", upPayload, { Prefer: "return=representation,resolution=merge-duplicates" });
      if (old && old._own && old.project_name !== name && old.id) await sbDelete("build_years", old.id);
      return null;
    } catch (e) { return e; }
  }
  // 本机模式：写入 localStorage（个人核实覆盖公共基线）
  try {
    const arr = state.customBuildYears.slice();
    let idx = -1;
    for (let i = 0; i < arr.length; i++) {
      if ((pk && String(arr[i].project_key || "") === pk) || arr[i].project_name === name) { idx = i; break; }
    }
    const row = Object.assign({}, idx >= 0 ? arr[idx] : {}, payload);
    if (!row.id) row.id = "locby_" + Date.now() + "_" + Math.floor(Math.random() * 100000);
    row._own = true;
    if (idx >= 0) arr[idx] = row; else arr.unshift(row);
    state.customBuildYears = arr;
    if (!saveAnonYearsSafe()) return new Error("浏览器本机存储失败，房龄未保存");
    rebuildBuildYears();
    return null;
  } catch (e) { return e; }
}
function saveAnonYearsSafe() {
  try { lsSet(LS_ANON_YEARS, state.customBuildYears); return true; } catch (e) { return false; }
}

/* ---------- 规则判定 ---------- */
function evaluateAll() {
  const p = state.profile;
  state.evaluated = [];
  if (!p) return;
  const pref = getUserPref();
  const maxAreaCfg = Number(pref.max_area || 0);
  // 房龄台账优先按随申办项目 ID 匹配，项目改名不丢核实结果

  const cache = (state.settings && state.settings.commute_cache) || {};
  const cv = getCommuteView(pref);
  const driveByName = cache.drive || {};
  const driveByPid = activeDriveMap(cache, cv.bucket, { includeUnknownLegacy: true });
  const di = resolveDestInfo(state.settings, p.workplace);
  const dest = di.dest || state.amapDest;
  const curYear = new Date().getFullYear();
  const baseRent = Number(p.current_rent || 0);
  const nowMs = Date.now();

  state.rawDt.forEach(function (row) {
    const d = row.detail_json || {};
    const pid = String(row.project_key);
    const pj = state.projects[pid] || {};
    const name = pj.projectName || row.project || "未标注";
    const district = pj.projectDistrict || row.township || "";
    const layout = d.doorTypeName || row.layout || "户型未标注";
    const bc = row.bedroom_class || "";
    const areaLow = numOrNull(d.areaLow !== undefined ? d.areaLow : row.area);
    const areaHigh = numOrNull(d.areaHigh);
    const rentLow = numOrNull(d.rentLow !== undefined ? d.rentLow : row.rent);
    const rentHigh = numOrNull(d.rentHigh);
    const avail = intOrNull(d.rentFlatNum);
    const wait = intOrNull(d.turnPersonNum);
    const online = intOrNull(d.onlineFlatNum);
    const total = intOrNull(d.totalFlatNum);

    const minArea = Number(pref.min_area || 0);
    const trust = pref.base_data_trust !== false;
    const by = findBuildYear(pid, name);
    const builtYear = by ? Number(by.built_year) : null;
    const age = builtYear ? (curYear - builtYear) : null;

    // 实时余量
    let availState = "unknown";
    if (avail !== null) availState = avail > 0 ? "pos" : "zero";

    // 通勤
    const lon = pj.lon !== undefined ? numOrNull(pj.lon) : numOrNull(pj.locationX);
    const lat = pj.lat !== undefined ? numOrNull(pj.lat) : numOrNull(pj.locationY);
    let drive = driveByPid[pid] && (driveByPid[pid].min !== undefined || driveByPid[pid].km !== undefined)
      ? driveByPid[pid] : (driveByName[name] || null);
    if (drive && drive._source !== "drive2" && drive._source !== "drive_" + cv.bucket) {
      drive = decorateDrive(drive, "name", cv.bucket);
      if (drive.rush === undefined || drive.rush === null) drive._timeUnknown = true;
    }
    const driveTimeUnknown = !!(drive && drive._timeUnknown);
    const driveMinRaw = drive && typeof drive.min === "number" ? drive.min : (drive && drive.min !== null && drive.min !== undefined ? Number(drive.min) : null);
    const driveMin = driveTimeUnknown ? null : driveMinRaw;
    const driveKm = drive && drive.km !== null && drive.km !== undefined ? Number(drive.km) : null;
    const addrList = splitProjectAddresses(pj.projectLocation || "", district);
    const straightKm = (lon !== null && lat !== null && dest) ? Math.round(haversineKm(lon, lat, dest.lng, dest.lat) * 10) / 10 : null;
    const tierRes = computeCommuteTier(driveMin, driveKm, straightKm, pref, cv.metric);
    const tier = tierRes.tier, tierRank = tierRes.tierRank, tierEstimated = tierRes.tierEstimated, tierMode = tierRes.tierMode;
    const commuteOk = tierRank < 2;
    const commuteFar = tierRank >= 2 && tierRank < 9; // 「待算」(tierRank=9) 不算通勤较远，归入蹲守
    const m = matchRowPref({ district: district, bclass: bc, areaLow: areaLow, areaHigh: areaHigh,
      rentLow: rentLow, rentHigh: rentHigh, builtYear: builtYear, tierRank: tierRank }, pref);
    const targetOk = m.targetOk, excluded = m.excluded, areaState = m.areaState, rentState = m.rentState, ageState = m.ageState;
    const maxRent = m.rentCap, bigTwoExempt = m.bigTwoExempt;
    const coreOk = m.coreOk;
    const watchReasons = [];
    if (availState === "zero") watchReasons.push("当前满租：可租 0 套" + (wait !== null ? "，轮候 " + wait + " 人" : ""));
    if (availState === "unknown") watchReasons.push("可租套数未标注，需电话/随申办核实");
    if (areaState === "cross") watchReasons.push("面积区间 " + rangeTxt(areaLow, areaHigh, "㎡") + " 跨面积门槛，需核实具体套型");
    if (rentState === "cross") watchReasons.push(maxRent ? ("月租 " + rangeTxt(rentLow, rentHigh, " 元") + " 跨 " + maxRent + " 元门槛，需核实具体套型") : "租金原文未标注，跨门槛待核");
    if (ageState === "unknown" && !trust) watchReasons.push("房龄未核实（未启用线索放行）");
    if (!m.commutePass) watchReasons.push("通勤超出偏好硬上限");
    if (tier === "待算") watchReasons.push("通勤未算（缺少工作地坐标或项目坐标）");

    let status = "other";
    if (!coreOk) status = "other";
    else if (commuteFar) status = "bg";
    else if (availState === "pos" && commuteOk && watchReasons.length === 0) status = "ready";
    else status = "watch";

    let diffLow = null, diffHigh = null;
    if (rentLow !== null && baseRent > 0) diffLow = Math.round(rentLow - baseRent);
    if (rentHigh !== null && baseRent > 0) diffHigh = Math.round(rentHigh - baseRent);

    const planIds = localPhotos(d.planFiles || []);
    const imageIds = localPhotos(d.imageFiles || []);
    const failReasons = m.failReasons;
    const fsTxt = ((state.deltaData && state.deltaData.project_first_seen) || {})[pid] || "";
    const fsMs = fsTxt ? parseTsMs(fsTxt) : null;
    const firstSeenDays = fsMs !== null ? Math.max(0, (nowMs - fsMs) / 86400000) : null;
    const isRecentLaunch = firstSeenDays !== null && firstSeenDays <= 14;
    const isLowHeatOld = !isRecentLaunch && avail !== null && avail > 0 && wait !== null && wait <= 3;
    state.evaluated.push({
      key: row.item_key, pid: pid, project: name, district: district, address: pj.projectLocation || "",
      layout: layout, bclass: bc, dtId: d.doorTypeId || "",
      areaLow: areaLow, areaHigh: areaHigh, rentLow: rentLow, rentHigh: rentHigh,
      avail: avail, wait: wait, online: online, total: total, note: d.rentFlatNote,
      photo: planIds.length ? photoSrc(planIds[0]) : (imageIds.length ? photoSrc(imageIds[0]) : (d.photo_url || null)), liveAt: d.live_at || d.detail_fetched_at || pj.live_at || "",
      tel: pj.projectTel || pj.districtTel || "", sourceUrl: row.source_url || pj.sourceUrl || "",
      lon: lon, lat: lat, metro: (pj.metro && pj.metro.join("、")) || pj.metro_line || "", station: pj.station || "",
      straightKm: straightKm, destApprox: di.approx, driveMin: driveMin, driveKm: driveKm,
      driveTimeUnknown: driveTimeUnknown, driveShort: shortCommuteTime(drive),
      driveTimeLabel: commuteTimeLabel(drive, cv.bucket),
      multiSite: addrList.length > 1, addressCount: addrList.length,
      addressList: addrList.map(function (a) { return a.full; }),
      tier: tier, tierRank: tierRank, tierEstimated: tierEstimated,
      builtYear: builtYear, age: age, builtSource: by ? { url: by.source_url, date: by.source_date } : null,
      targetOk: targetOk, excluded: excluded, coreOk: coreOk,
      areaState: areaState, rentState: rentState, ageState: ageState, availState: availState,
      commuteOk: commuteOk, commuteFar: commuteFar, tierMode: tierMode, commuteBucket: cv.bucket,
      firstSeenDays: firstSeenDays, projectFirstSeen: fsTxt, isRecentLaunch: isRecentLaunch, isLowHeatOld: isLowHeatOld,
      watchReasons: watchReasons, diffLow: diffLow, diffHigh: diffHigh,
      status: status, hasPhoto: !!(planIds.length || imageIds.length || d.photo_url),
      bigTwoExempt: bigTwoExempt, failReasons: failReasons,
      planIds: planIds,
      imageIds: imageIds,
      sceneCount: imageIds.length
    });
  });
}

/* ---------- 异动（支持「较上一轮」与「较今日早间」切换，含下架明细） ---------- */
function inferBClass(name) {
  const s = String(name || "");
  if (s.indexOf("二") >= 0 || s.indexOf("两") >= 0) return "二房";
  if (s.indexOf("三") >= 0) return "三房";
  if (s.indexOf("一") >= 0) return "一房";
  if (s.indexOf("单") >= 0) return "单间";
  return "多居室/其他";
}
function activeBaseMap() {
  const dd = state.deltaData || {};
  if (state.chgCompareMode === "day") return dd.day_base_dt || {};
  return dd.prev_dt || state.prevMap || {};
}
function activeBaseSnapAt() {
  const dd = state.deltaData || {};
  if (state.chgCompareMode === "day") return dd.day_base_snapshot_at || "";
  return dd.prev_snapshot_at || state.snapPrev || "";
}
function removedAsItem(r) {
  const bc = r.bclass || inferBClass(r.layout);
  const pref = getUserPref();
  const areaLow = numOrNull(r.areaLow), areaHigh = numOrNull(r.areaHigh);
  const mr = matchRowPref({ district: String(r.district || ""), bclass: bc, areaLow: areaLow, areaHigh: areaHigh }, pref);
  const targetOk = mr.targetOk, excluded = mr.excluded, areaState = mr.areaState;
  return {
    key: r.key, pid: String(r.pid || ""), project: r.project || "未标注", district: r.district || "",
    layout: r.layout || "", bclass: bc, areaLow: areaLow, areaHigh: areaHigh,
    rentLow: numOrNull(r.rentLow), rentHigh: numOrNull(r.rentHigh),
    avail: 0, wait: null, online: null, total: null, status: "removed",
    areaState: areaState, targetOk: targetOk, excluded: excluded, coreOk: false,
    photo: null, tel: "", sourceUrl: r.pid ? SSB_PROJECT_URL(r.pid) : "",
    diffLow: null, diffHigh: null, watchReasons: [], failReasons: [],
    liveAt: "", driveMin: null, driveKm: null, straightKm: null, tier: "—", tierEstimated: true, tierRank: 9
  };
}
function computeChanges() {
  const agg = { added: 0, rentUp: 0, rentDown: 0, zeroToPos: 0, rentChanged: 0, removed: 0, turnChanged: 0, turnDown: 0, turnUp: 0, total: 0 };
  const list = [];
  const cur = {};
  state.evaluated.forEach(function (x) { cur[x.key] = x; });
  const baseMap = activeBaseMap();
  state.prevMap = baseMap;
  Object.keys(cur).forEach(function (k) {
    const x = cur[k];
    const p = baseMap[k];
    if (!p) {
      agg.added++;
      list.push({ type: "added", key: k, item: x, old: 0, val: x.avail, text: "新上架户型" + (x.avail ? "，当前可租 " + x.avail + " 套" : "") });
      return;
    }
    const pv = intOrNull(p.rentFlatNum), cv = x.avail;
    if (pv !== null && cv !== null && cv !== pv) {
      if (cv > pv) {
        agg.rentUp++;
        if (pv === 0) agg.zeroToPos++;
        list.push({ type: "avail_up", key: k, item: x, old: pv, val: cv, text: "可租 " + pv + " → " + cv + " 套（+" + (cv - pv) + "）" + (pv === 0 ? " 刚放出" : "") });
      } else {
        agg.rentDown++;
        list.push({ type: "avail_down", key: k, item: x, old: pv, val: cv, text: "可租 " + pv + " → " + cv + " 套（-" + (pv - cv) + "）" });
      }
    }
    const pr = numOrNull(p.rentLow), cr = x.rentLow;
    if (pr !== null && cr !== null && Math.abs(pr - cr) > 0.009) {
      agg.rentChanged++;
      list.push({ type: "rent", key: k, item: x, old: pr, val: cr, text: "起租 " + fmtNum(pr) + " → " + fmtNum(cr) + " 元/月" });
    }
    const pt = intOrNull(p.turnPersonNum), ct = x.wait;
    if (pt !== null && ct !== null && ct !== pt) {
      agg.turnChanged++;
      if (ct > pt) agg.turnUp++; else agg.turnDown++;
      list.push({ type: "turn", key: k, item: x, old: pt, val: ct, text: "轮候 " + pt + " → " + ct + " 人" });
    }
  });
  const dd = state.deltaData || {};
  const hasRemovedList = state.chgCompareMode === "day" ? ("day_removed_list" in dd) : ("removed_list" in dd);
  if (hasRemovedList) {
    const rlist = (state.chgCompareMode === "day" ? dd.day_removed_list : dd.removed_list) || [];
    agg.removed = rlist.length;
    rlist.forEach(function (r) {
      list.push({ type: "removed", key: r.key, item: removedAsItem(r), old: r.prevAvail || 0, val: 0,
        text: "下架 / 不再列出（原可租 " + (r.prevAvail || 0) + " 套，原起租 " + (r.prevRentLow == null ? "—" : r.prevRentLow) + " 元）" });
    });
  } else {
    Object.keys(baseMap).forEach(function (k) {
      if (!cur[k]) { agg.removed++; }
    });
  }
  agg.total = list.length + (hasRemovedList ? 0 : agg.removed);
  list.sort(function (a, b) {
    const w = { avail_up: 0, added: 1, removed: 2, rent: 3, turn: 4, avail_down: 5 };
    const wa = w[a.type] !== undefined ? w[a.type] : 9, wb = w[b.type] !== undefined ? w[b.type] : 9;
    return wa - wb || (b.item.avail || 0) - (a.item.avail || 0);
  });
  state.changes = { list: list, agg: agg };
}

function newReleaseList() {
  const out = [];
  state.changes.list.forEach(function (c) {
    // 「新放出」与推荐门槛一致：目标户型/非排除区 + 面积、租金（含大两房豁免）、房龄均过线
    if (c.type === "added" || c.type === "avail_up") {
      if (c.item.coreOk && c.item.status !== "removed") out.push(c);
    }
  });
  out.sort(function (a, b) { return (b.val - b.old) - (a.val - a.old) || (b.item.avail || 0) - (a.item.avail || 0); });
  return out;
}

/* ---------- 展示辅助 ---------- */
function tierBadge(x) {
  const suf = x.tierEstimated ? "·直线" : (x.tierMode === "km" ? "·km" : "");
  if (x.tier === "一档" || x.tier === "推定一档") return '<span class="badge ok" title="通勤档位（' + (x.tierEstimated ? '直线距离估算' : '高德驾车' + (x.tierMode === 'km' ? '公里' : '时间')) + '）">' + esc(x.tier) + suf + '</span>';
  if (x.tier === "二档" || x.tier === "推定二档") return '<span class="badge info">' + esc(x.tier) + suf + '</span>';
  if (x.tier === "三档" || x.tier === "推定三档") return '<span class="badge warn">' + esc(x.tier) + suf + '</span>';
  if (x.tier === "较远" || x.tier === "推定较远") return '<span class="badge">' + esc(x.tier) + suf + '</span>';
  return '<span class="badge">' + esc(x.tier) + '</span>';
}
function availBadge(x) {
  if (x.avail === null) return '<span class="badge">余量未标注</span>';
  if (x.avail > 0) return '<span class="badge solid">可租 ' + x.avail + ' 套</span>';
  return '<span class="badge">满租 · 轮候 ' + (x.wait === null ? "?" : x.wait) + ' 人</span>';
}
function commuteTxt(x) {
  const bl = x.driveTimeLabel || commuteTimeLabel(x, x.commuteBucket || "am");
  const tm = x.driveShort ? " · " + x.driveShort : "";
  const multi = x.multiSite ? ' <span title="该项目含 ' + x.addressCount + ' 个分散地址，当前仅为随申办登记代表坐标，不代表具体门牌">ⓘ代表点</span>' : "";
  if (x.driveMin !== null && x.driveMin !== undefined) {
    return "驾车约 <b>" + x.driveMin + " 分钟</b> / " + (x.driveKm === null ? "?" : x.driveKm) + " km <i>（" + bl + tm + "）</i>" + multi;
  }
  if (x.driveKm !== null && x.driveKm !== undefined && x.driveTimeUnknown) {
    return "驾车里程 <b>" + x.driveKm + " km</b> <i>（旧缓存未标时段" + tm + "，耗时不按高峰使用）</i>" + multi;
  }
  if (x.straightKm !== null) return "直线 <b>" + x.straightKm + " km</b>（未算此口径驾车）" + multi;
  return "通勤待算" + multi;
}
function areaTxt(x) {
  const a = rangeTxt(x.areaLow, x.areaHigh, "㎡");
  if (x.areaLow === null && x.areaHigh === null) return "面积未标注";
  if (x.areaLow === null) return "≤" + fmtNum(x.areaHigh) + "㎡";
  return a;
}
function rentTxt(x) {
  if (x.rentLow === null && x.rentHigh === null) return "租金未公布";
  return "¥" + rangeTxt(x.rentLow, x.rentHigh, "");
}
function diffText(x) {
  if (x.rentLow === null || x.diffLow === null || x.diffLow === undefined || isNaN(x.diffLow)) return "—";
  let s = (x.diffLow >= 0 ? "+" : "") + x.diffLow;
  if (x.diffHigh !== null && x.diffHigh !== x.diffLow) s += "～" + (x.diffHigh >= 0 ? "+" : "") + x.diffHigh;
  return s + " 元/月";
}
function photoHtml(x, cls) {
  if (!x.photo) return '<div class="' + (cls === "thumb" ? "thumb-ph" : "") + '">' + (cls === "thumb" ? "暂无图" : "—") + '</div>';
  return '<img class="' + cls + '" loading="lazy" src="' + esc(x.photo) + '" alt="户型图" data-act="zoom" data-src="' + esc(x.photo) + '">';
}

function renderItemCard(x, extra) {
  const extra2 = extra || {};
  const badge = x.sceneCount ? '<span class="thumb-badge">实景 ' + x.sceneCount + '</span>' : '';
  const photo = x.photo
    ? '<div class="thumb-wrap"><img class="thumb" loading="lazy" src="' + esc(x.photo) + '" alt="户型图" data-act="zoom" data-src="' + esc(x.photo) + '">' + badge + '</div>'
    : '<div class="thumb-ph">暂无图</div>';
  const cls = x.status === "ready" ? "ready" : (x.status === "watch" ? "watch" : (x.status === "bg" ? "bg" : (x.status === "removed" ? "removed" : "other")));
  const reasons = [];
  if (x.status === "watch" && x.watchReasons.length) reasons.push("差：" + x.watchReasons.join("；"));
  if (x.status === "bg") reasons.push("通勤：" + x.tier + "（" + commuteTxt(x).replace(/<[^>]+>/g, "") + "）");
  if (x.status === "other" && x.failReasons && x.failReasons.length) reasons.push("未过门槛：" + x.failReasons.join("、"));
  if (x.status === "ready" && x.ageState === "unknown") reasons.push("房龄未核实（按线索放行）");
  if (x.status === "removed") reasons.push("该户型不在本轮明细中，点击详情查看该项目当前其他在租户型");
  const newBadge = (extra2.newBadge ? ' <span class="badge solid">' + esc(extra2.newBadge) + '</span>' : '') +
    (x.isRecentLaunch ? ' <span class="badge solid" title="首次进入监控库时间：' + esc(x.projectFirstSeen || "") + '">新上线 ' + esc((x.projectFirstSeen || "").slice(5, 10)) + '</span>' : '') +
    (x.isLowHeatOld ? ' <span class="badge warn" title="非近期新上线项目，但可租>0且轮候≤3人：长期没人抢可能有租金/户型等硬伤，建议电话核实">低轮候·留意硬伤</span>' : '') +
    (projectHasQnaj(x.pid) ? ' <span class="badge warn" title="该项目带随申办“新青年就业安居”标签，部分低价房源可能绑定青年人才补贴资格，请核实本人补贴资格与普通房源价格">含青年安居标签</span>' : '') +
    (x.bigTwoExempt ? ' <span class="badge info" title="面积达到大两房豁免门槛，不按二房月租上限拦截">大两房豁免租金</span>' : '');
  return '<div class="item ' + cls + '">' +
    '<div class="item-head">' + photo +
    '<div class="item-body">' +
      '<div class="item-title">' + esc(x.project) + tierBadge(x) + availBadge(x) +
        '<span class="badge">' + esc(x.bclass || x.layout) + '</span>' + newBadge +
      '</div>' +
      '<div class="item-meta">' + esc(x.district) + ' · ' + esc(x.layout) + ' · 面积 <b>' + esc(areaTxt(x)) + '</b> · 月租 <b class="item-price">' + esc(rentTxt(x)) + '</b>' +
        (x.diffLow === null || x.diffLow === undefined || isNaN(x.diffLow) ? '' : ' · 较现住 <b>' + esc(diffText(x)) + '</b>') + '</div>' +
      '<div class="item-facts">' +
        '<span>' + (x.status === "removed" ? "<i>已下架</i>" : fetchTimeTag(x.liveAt)) + ' 可租 <b>' + (x.avail === null ? "—" : x.avail) + '</b> 套 · 轮候 <b>' + (x.wait === null ? "—" : x.wait) + '</b> 人 · 在线 <b>' + (x.online === null ? "—" : x.online) + '</b> 套</span>' +
        '<span><i>通勤</i> ' + commuteTxt(x) + '</span>' +
        '<span><i>电话</i> ' + (x.tel ? esc(x.tel) : "未标注") + '</span>' +
      '</div>' +
      (x.address ? '<div class="item-meta">' + esc(x.address) + (x.metro ? ' · 地铁 ' + esc(x.metro) : '') +
        (((state.projects[x.pid] || {}).metro_distance_m) ? '（步行约 ' + (state.projects[x.pid] || {}).metro_distance_m + 'm）' : '') + '</div>' : '') +
      (reasons.length ? '<div class="reason">' + esc(reasons.join(" ｜ ")) + '</div>' : '') +
      '<div class="item-actions">' +
        '<button type="button" data-act="detail" data-pid="' + esc(x.pid) + '" data-key="' + esc(x.key) + '">详情 / 全户型</button>' +
        (x.tel ? '<a class="btn" href="tel:' + esc(telDigits(x.tel)) + '">打电话</a>' : '') +
        (x.sourceUrl ? '<a class="btn primary" href="' + esc(ssbOpenUrl(x.sourceUrl)) + '" target="_blank" rel="noopener">去随申办看</a>' : '') +
      '</div>' +
    '</div></div></div>';
}

function sortItems(items, mode) {
  const arr = items.slice();
  if (mode === "avail") arr.sort(function (a, b) { return (b.avail || 0) - (a.avail || 0) || a.tierRank - b.tierRank; });
  else if (mode === "dist") {
    const useKm = getCommuteView({}).metric === "km";
    arr.sort(function (a, b) {
      const va = useKm ? (a.driveKm !== null && a.driveKm !== undefined ? a.driveKm : 999) : (a.driveMin !== null ? a.driveMin : 999);
      const vb = useKm ? (b.driveKm !== null && b.driveKm !== undefined ? b.driveKm : 999) : (b.driveMin !== null ? b.driveMin : 999);
      return va - vb || (a.straightKm === null ? 999 : a.straightKm) - (b.straightKm === null ? 999 : b.straightKm);
    });
  }
  else if (mode === "rent") arr.sort(function (a, b) { return (a.rentLow === null ? 1e9 : a.rentLow) - (b.rentLow === null ? 1e9 : b.rentLow); });
  else if (mode === "area") arr.sort(function (a, b) { return (b.areaHigh || 0) - (a.areaHigh || 0); });
  else if (mode === "diff") arr.sort(function (a, b) { return (a.diffLow === null ? 1e9 : a.diffLow) - (b.diffLow === null ? 1e9 : b.diffLow); });
  else arr.sort(function (a, b) {
    return (a.isLowHeatOld ? 1 : 0) - (b.isLowHeatOld ? 1 : 0) ||
      (a.isRecentLaunch ? 0 : 1) - (b.isRecentLaunch ? 0 : 1) ||
      a.tierRank - b.tierRank ||
      (a.status === "ready" ? 0 : 1) - (b.status === "ready" ? 0 : 1) ||
      (b.avail || 0) - (a.avail || 0) ||
      (a.rentLow === null ? 1e9 : a.rentLow) - (b.rentLow === null ? 1e9 : b.rentLow);
  });
  return arr;
}

/* ---------- 渲染：推荐 ---------- */
function renderRec() {
  const ready = state.evaluated.filter(function (x) { return x.status === "ready"; });
  const watch = state.evaluated.filter(function (x) { return x.status === "watch"; });
  const bg = state.evaluated.filter(function (x) { return x.status === "bg"; });
  // 近期捡漏：近 14 天首次进入监控库的项目里，门槛过线且当前可租>0
  const leak = state.evaluated.filter(function (x) { return x.coreOk && x.availState === "pos" && x.isRecentLaunch; });
  leak.sort(function (a, b) {
    return (a.firstSeenDays === null ? 99 : a.firstSeenDays) - (b.firstSeenDays === null ? 99 : b.firstSeenDays) ||
      (a.commuteFar ? 1 : 0) - (b.commuteFar ? 1 : 0) || a.tierRank - b.tierRank || (b.avail || 0) - (a.avail || 0);
  });
  // 项目大变化（老项目或存量项目的实质性利好）：0→有房 / 新上架 / 放量≥2 / 起租降≥100 / 轮候大降≥20
  const bigMap = {};
  state.changes.list.forEach(function (c) {
    const x = c.item;
    if (!x || !x.coreOk || !(x.avail > 0)) return;
    let shortB = "";
    if (c.type === "added") shortB = "新上架户型";
    else if (c.type === "avail_up" && c.old === 0) shortB = "0→有房 可租" + c.val;
    else if (c.type === "avail_up" && (c.val - c.old) >= 2) shortB = "可租 +" + (c.val - c.old) + " 套";
    else if (c.type === "rent" && (c.old - c.val) >= 100) shortB = "起租降 " + Math.round(c.old - c.val) + " 元";
    else if (c.type === "turn" && (c.old - c.val) >= 20) shortB = "轮候 -" + Math.round(c.old - c.val) + " 人";
    if (shortB && !bigMap[c.key]) bigMap[c.key] = { item: x, badge: shortB, text: c.text };
  });
  const bigs = Object.keys(bigMap).map(function (k) { return bigMap[k]; });
  bigs.sort(function (a, b) {
    const aOld = a.item.isRecentLaunch ? 1 : 0, bOld = b.item.isRecentLaunch ? 1 : 0;
    return aOld - bOld || (b.item.avail || 0) - (a.item.avail || 0) || a.item.tierRank - b.item.tierRank;
  });
  const news = newReleaseList();

  $("statLeak").textContent = leak.length;
  $("statBig").textContent = bigs.length;
  $("statNew").textContent = news.length;
  $("segLeak").textContent = leak.length;
  $("segBig").textContent = bigs.length;
  $("segNew").textContent = news.length;
  $("segReady").textContent = ready.length;
  $("segWatch").textContent = watch.length;
  $("segBg").textContent = bg.length;
  document.querySelectorAll("#recSeg button").forEach(function (b) {
    b.classList.toggle("on", b.getAttribute("data-rec") === state.recMode);
  });
  $("recSort").value = state.recSort;

  const p = state.profile || {};
  const pref = deepMerge(DEFAULT_PREFERENCES, p.preferences || {});
  const cv = getCommuteView(pref);
  const s = state.settings || {};
  const meta = state.snapMeta || s.base_data_meta || {};
  $("activeProfileLabel").textContent = (p.name || "我的档案") + (p.workplace ? (" · " + p.workplace) : " · 未设工作地");
  const titles = {
    leak: "近期上线捡漏（近 14 天新上线项目 · 门槛过线且有房）",
    big: "项目大变化（0→有房 / 放量 / 降价 / 轮候降，仅显示当前有房）",
    new: "本轮新放出（较上一轮/早间基准）",
    ready: "当前可抢（全门槛通过，低轮候老项目已自动靠后）",
    watch: "蹲守（门槛差一点或当前满租）",
    bg: "通勤较远但门槛通过"
  };
  $("recTitle").textContent = titles[state.recMode] || "推荐";
  $("heroSub").innerHTML = '快照 <b>' + esc(state.snapCur) + '</b> · 异动默认对比 <b>' + esc(state.snapPrev || "无") + '</b>' +
    ' · 覆盖 <b>' + (meta.projects || Object.keys(state.projects).length) + '</b> 项目 / <b>' + state.evaluated.length + '</b> 户型（已排除 ' + esc((pref.exclude_districts || []).join("、") || "无") + '）' +
    ' ｜ 偏好：' + esc(prefSummaryText(pref)) + ' <button type="button" data-act="go-settings" style="padding:1px 7px;font-size:12px;margin-left:4px">改偏好</button>';

  // 预告概览提示（让用户在推荐页也能感知预告频道）
  const ns = noticeStats();
  // 通勤说明：按当前查看口径显示缓存来源与统计
  const cache = s.commute_cache || {};
  const driveMap = activeDriveMap(cache, cv.bucket);
  const metaCur = cache["meta_" + cv.bucket] || {};
  const driveN = Object.keys(driveMap).length;
  const amM = cache.meta_am || {}, pmM = cache.meta_pm || {}, flM = cache.meta_flat || {};
  const amN = Object.keys(activeDriveMap(cache, "am")).length, pmN = Object.keys(activeDriveMap(cache, "pm")).length, flN = Object.keys(activeDriveMap(cache, "flat")).length;
  $("commuteMetricSel").value = cv.metric;
  $("commuteBucketSel").value = cv.bucket;
  $("commuteMetaNote").innerHTML = esc(bucketLabel(cv.bucket)) + ' 已算 <b>' + driveN + '</b> 个' +
    (commuteRecordTime(metaCur) ? '（最近计算 ' + esc(commuteRecordTime(metaCur)) + '；为请求当时路况，非未来高峰预测）' : '（暂无此口径记录，可点重算）') +
    ' ｜ 早:' + amN + ' · 晚:' + pmN + ' · 平:' + flN;

  const notice = [];
  if (!s.amap_web_key) {
    notice.push('未配置高德 Key：当前按<b>直线距离</b>粗排；去「设置」填 Key 后可算驾车分钟/公里并切换口径。');
  } else {
    notice.push('当前分档：<b>' + (cv.metric === "km" ? "驾车公里数（≤" + (pref.tier1_max_km || 20) + "/" + (pref.tier2_max_km || 30) + "/" + (pref.tier3_max_km || 40) + "km）" : "驾车分钟（≤" + pref.tier1_max_min + "/" + pref.tier2_max_min + "/" + pref.tier3_max_min + "分钟）") + '</b>，口径 <b>' + esc(bucketLabel(cv.bucket)) + '</b>（已算 ' + driveN + ' 个）。' +
      '早晚高峰隔离：工作日 07:30–09:30 重算只写早高峰、17:00–19:30 只写晚高峰、其余时段只写平峰，互不覆盖；接口反映的是重算当时路况，不是未来日期的高峰预测，法定节假日需在真实工作日高峰手动重算。');
  }
  notice.push('上新优先：<b>预告/新发现</b>和<b>近 14 天上线捡漏</b>排最前；「大变化」只看 0→有房、放量、降价、轮候大降。老项目没人排队（轮候≤3 人）的标「低轮候·留意硬伤」并降权。' +
    ' <button type="button" data-act="go-launch" style="padding:2px 8px;font-size:12px;margin-left:4px">看上新预告（共 ' + ns.total + ' 条）</button>');
  $("heroNotice").innerHTML = notice.join("<br>") +
    (s.amap_web_key ? '<div style="margin-top:5px"><button type="button" data-act="recalc-commute" style="padding:3px 8px;font-size:12px">重算当前口径通勤（' + esc(bucketLabel(periodKeyNow())) + '）</button> <span class="note">按钮按当前北京时间时段写入对应缓存，不会覆盖其他时段</span></div>' : '');

  let html = "";
  const cap = 80;
  if (state.recMode === "leak") {
    const shown = leak.slice(0, cap);
    html = shown.length ? shown.map(function (x) { return renderItemCard(x); }).join("") :
      '<div class="card empty">近 14 天首次进入监控库且过门槛、当前可租&gt;0 的项目暂无。<br>「首次上线」跟踪排除了系统建库批量导入的老项目；新项目一进入监控库会自动出现在这里。即将入市的项目可去「预告上新」提前盯。</div>';
  } else if (state.recMode === "big") {
    const shown = bigs.slice(0, cap);
    html = shown.length ? shown.map(function (b) { return renderItemCard(b.item, { newBadge: b.badge }); }).join("") :
      '<div class="card empty">本对比区间暂无符合条件的项目利好大变化（0→有房、放量≥2、起租降≥100元、轮候降≥20 且当前可租&gt;0）。老项目未发生大变化时不建议盲目追低轮候空置项。</div>';
  } else if (state.recMode === "new") {
    html = news.length ? news.slice(0, cap).map(function (c) {
      const badge = c.type === "added" ? "新上架" : "刚放出 +" + (c.val - c.old) + " 套";
      return renderItemCard(c.item, { newBadge: badge });
    }).join("") : '<div class="card empty">本轮（' + esc(state.snapPrev || "无") + ' → ' + esc(state.snapCur) + '）没有发现符合当前门槛的新上架或可租增加。也可看「近期捡漏」（覆盖近 14 天新上线项目）或「预告上新」。</div>';
  } else {
    const source = state.recMode === "ready" ? ready : (state.recMode === "watch" ? watch : bg);
    const sorted = sortItems(source, state.recSort);
    const shown = sorted.slice(0, cap);
    if (!shown.length) {
      const tips = {
        ready: "没有同时满足全部门槛且当前有可租套数的户型。看「近期捡漏」或「蹲守」，也可去「预告上新」提前蹲即将供应项目。",
        watch: "没有蹲守项：要么当前都有房，要么门槛没过。",
        bg: "没有通勤较远但门槛通过的项目。"
      };
      html = '<div class="card empty">' + (tips[state.recMode] || "暂无数据") + '</div>';
    } else {
      html = shown.map(function (x) { return renderItemCard(x); }).join("");
      if (sorted.length > cap) html += '<div class="card note">当前视图共 ' + sorted.length + ' 条，仅显示前 ' + cap + ' 条；可换排序或去「找房」筛选。</div>';
    }
  }
  $("recList").innerHTML = html;
  const refreshInfo = meta.refresh_label ? ('本轮采集策略：' + esc(meta.refresh_label) + '。<br>') : '';
  $("recHint").innerHTML = refreshInfo + '口径：<b>可租/轮候/在线套数</b>来自随申办同源户型明细——本轮新拉的项目时间为 ' + esc(state.snapCur) +
    '，缓存复用的项目在各卡片上标注<b>上次实际拉取时间</b>；<b>首次上线时间</b>取项目首次出现在采集快照的时刻（已排除系统建库批量导入时间），项目级跟踪自记录建立后持续累积；' +
    '<b>可租/轮候机会</b>请结合电话与随申办核实，签约前先与现住运营方确认退租时点。';
  const dot = $("tabChangeDot");
  if (state.changes.agg.total > 0) { dot.textContent = state.changes.agg.total; dot.classList.remove("hidden"); }
  else { dot.classList.add("hidden"); }
}

/* ---------- 渲染：找房 ---------- */
function districtMatch(x, sel) {
  if (!sel) return true;
  return x.district === sel;
}
function filteredSearch() {
  const q = ($("sQ").value || "").trim().toLowerCase();
  const dist = $("sDistrict").value;
  const bed = $("sBed").value;
  const minArea = Number($("sMinArea").value || 0);
  const areaRule = ($("sAreaRule") && $("sAreaRule").value) || "low";
  const maxRent = Number($("sMaxRent").value || 0);
  const availOnly = $("sAvail").checked;
  const sort = $("sSort").value;
  const rows = state.evaluated.filter(function (x) {
    if (x.excluded) return false;
    if (!districtMatch(x, dist)) return false;
    if (bed === "__pref") { if (!bedTargetOk(x.bclass, getUserPref())) return false; }
    else if (bed && x.bclass !== bed) return false;
    if (minArea) {
      const av = areaRule === "high" ? (x.areaHigh === null ? x.areaLow : x.areaHigh) : (x.areaLow === null ? x.areaHigh : x.areaLow);
      if (av === null || av < minArea) return false;
    }
    if (maxRent && (x.rentLow === null || x.rentLow > maxRent)) return false;
    if (availOnly && !(x.avail > 0)) return false;
    if (q && (x.project + " " + x.district + " " + x.layout + " " + x.address).toLowerCase().indexOf(q) < 0) return false;
    return true;
  });
  return sortItems(rows, sort);
}
function renderSearch() {
  const rows = filteredSearch();
  $("searchCount").textContent = rows.length;
  const cap = 200;
  const shown = rows.slice(0, cap);
  const head = "<tr><th>项目</th><th>图</th><th>区</th><th>户型</th><th>面积</th><th>月租</th><th>可租/轮候/在线</th><th>较现住</th><th>通勤</th><th>房龄</th></tr>";
  $("searchTable").innerHTML = "<table>" + head + shown.map(function (x) {
    const photo = x.photo
      ? '<img class="tbl-photo" loading="lazy" src="' + esc(x.photo) + '" data-act="zoom" data-src="' + esc(x.photo) + '" alt="户型图">'
      : "—";
    const live = x.avail === null ? "—" : ('<b style="color:' + (x.avail > 0 ? '#3ecf8e' : '#93a4b5') + '">' + x.avail + "</b> / " + (x.wait === null ? "—" : x.wait) + " / " + (x.online === null ? "—" : x.online));
    const year = x.builtYear ? (x.builtYear + "年（" + x.age + "年）") : "未核实";
    return '<tr class="clickable" data-act="detail" data-pid="' + esc(x.pid) + '" data-key="' + esc(x.key) + '">' +
      "<td>" + esc(x.project) + (x.status === "ready" ? ' <span class="badge solid">可抢</span>' : "") + "</td>" +
      "<td>" + photo + "</td><td>" + esc(x.district) + "</td><td>" + esc(x.layout) + "</td><td>" + esc(areaTxt(x)) + "</td><td>" + esc(rentTxt(x)) + "</td>" +
      "<td>" + live + "</td><td>" + esc(diffText(x)) + "</td><td>" + (x.driveMin !== null ? (x.driveMin + "分/" + x.driveKm + "km") : (x.straightKm !== null ? ("直线" + x.straightKm + "km") : "待算")) + "</td><td>" + year + "</td></tr>";
  }).join("") + "</table>";
  const ruleV = ($("sAreaRule") && $("sAreaRule").value) || "low";
  $("searchNote").textContent = (rows.length > cap ? "当前筛选共 " + rows.length + " 条，表格仅显示前 " + cap + " 条（导出 CSV 为全部）。" : "") +
    " " + (ruleV === "high" ? "面积按区间上限≥门槛筛选（含跨门槛区间）" : "面积按区间下限≥门槛筛选（与推荐口径一致）") +
    "；月租按起租价筛选；排除区由「设置」页偏好控制（当前排除：" + esc((getUserPref().exclude_districts || []).join("、") || "无") + "），上方输入框为当页临时微调。点击行看详情。";
}

/* ---------- 渲染：异动 ---------- */
function renderChanges() {
  const a = state.changes.agg;
  const baseAt = activeBaseSnapAt();
  const dayBaseObj = state.deltaData && state.deltaData.day_base_dt;
  const dayReady = !!(dayBaseObj && Object.keys(dayBaseObj).length);
  const cmpSel = $("chgCompare");
  if (cmpSel) {
    cmpSel.value = state.chgCompareMode;
    const optDay = cmpSel.querySelector('option[value="day"]');
    if (optDay) { optDay.disabled = !dayReady; optDay.textContent = dayReady ? "较今日早间" : "较今日早间（基准未建立）"; }
  }
  if (state.chgCompareMode === "day" && !dayReady) { state.chgCompareMode = "prev"; cmpSel.value = "prev"; }
  $("chgRange").textContent = (state.chgCompareMode === "day" ? "今日早间基准 " : "上一轮 ") + (baseAt || "无") + " → " + (state.snapCur || "当前");
  const warnBox = $("chgHealthWarn");
  if (warnBox) {
    const ex = state.extras || {};
    const rawSt = String(ex.ssb_status || "") + " " + String(ex.ssb_status_label || "");
    const ssbBad = ex.ssb_status && ex.ssb_status !== "ok";
    const mCache = rawSt.match(/cache@([0-9-]+ [0-9:]+)/);
    if (ssbBad) {
      warnBox.innerHTML = '<div class="card" style="border-color:#f59e0b;background:#fffbeb;padding:10px 12px;margin:8px 0">' +
        '<b style="color:#b45309">⚠ 随申办 Cookie 已失效，可租/轮候主要在用缓存，当前“异动少”是数据没刷新、不代表市场没变化</b>' +
        '<div class="note" style="margin-top:4px">' + esc(ex.ssb_status_label || "随申办鉴权失败") +
        (mCache ? '；最后原生指标时间：<b>' + esc(mCache[1]) + '</b>' : '') +
        '。需在 GitHub 仓库 Settings → Secrets → Actions 更新 SSB_COOKIE，更新后首轮原生重拉会恢复真实环比。</div></div>';
    } else {
      warnBox.innerHTML = '';
    }
  }
  const pFocus = getUserPref();
  $("chgFocusLabel").textContent = "只看符合意向户型/排除区且面积未明显低于门槛" + (pFocus.gate_toggles.area && pFocus.min_area > 0 ? ("（≥" + pFocus.min_area + "㎡）") : "");
  const stats = [
    ["新上架", a.added || 0], ["可租增加", a.rentUp || 0], ["0→有房", a.zeroToPos || 0], ["可租减少", a.rentDown || 0],
    ["租金变动", a.rentChanged || 0], ["轮候变动", a.turnChanged || 0], ["下架(原可租>0)", a.removed || 0]
  ];
  $("chgSummary").innerHTML = stats.map(function (s) {
    return '<div class="chg-stat"><b>' + s[1] + '</b><span>' + s[0] + '</span></div>';
  }).join("");
  const focus = $("chgFocus").checked;
  const availOnly = $("chgAvailOnly").checked;
  const list = state.changes.list.filter(function (c) {
    const x = c.item;
    if (focus && !(x.targetOk && !x.excluded && x.areaState !== "fail" && x.rentState !== "fail" && x.ageState !== "fail")) return false;
    if (availOnly && !(c.type === "added" || c.type === "avail_up" || c.type === "avail_down" || c.type === "removed")) return false;
    return true;
  });
  if (!list.length) {
    $("chgList").innerHTML = '<div class="empty">' + (baseAt ? "该筛选下本对比区间无变化（若区间两端均大量复用缓存且原生指标未变，异动可能滞后到下一轮轮转补拉；也可切换上方对比基准或看「找房」实时可租）。" : "当前只有一个完整快照，下一轮采集后即可对比。") + '</div>';
    return;
  }
  const cap = 200;
  $("chgList").innerHTML = list.slice(0, cap).map(function (c) {
    const x = c.item;
    const cls = c.type === "removed" ? "chg-removed" : ((c.type === "avail_up" || c.type === "added") ? "chg-up" : "chg-down");
    const fLabel = ({ added: "新上架", avail_up: "可租", avail_down: "可租", rent: "租金", turn: "轮候", removed: "下架" })[c.type] || "";
    return '<div class="chg-row">' +
      '<b>' + esc(x.project) + '</b><span class="badge">' + esc(x.district) + '</span>' +
      '<span>' + esc(x.layout) + ' ' + esc(areaTxt(x)) + '</span>' +
      '<span class="chg-field">' + esc(fLabel) + '</span>' +
      '<span class="' + cls + '">' + esc(c.text) + '</span>' +
      '<button type="button" data-act="detail" data-pid="' + esc(x.pid) + '" data-key="' + (c.type === "removed" ? "" : esc(x.key)) + '" data-name="' + esc(x.project) + '" style="padding:2px 8px;font-size:12px">详情</button>' +
      '</div>';
  }).join("") + (list.length > cap ? '<div class="note">仅显示前 ' + cap + ' 条（导出或切换筛选查看其余）</div>' : '');
}

/* ---------- 渲染：首发预告 / 运营机构 / 趋势 / 评论 ---------- */
function dateSortKey(str) {
  const s = String(str || "").trim();
  let m = /(\d{4})\D+(\d{1,2})\D+(\d{1,2})/.exec(s);
  if (m) return Number(m[1]) * 10000 + Number(m[2]) * 100 + Number(m[3]);
  m = /(\d{4})\D+(\d{1,2})/.exec(s);
  if (m) return Number(m[1]) * 10000 + Number(m[2]) * 100;
  return 0;
}
function isNoticeRecent7(n) {
  if (!n || !n.first_seen) return false;
  const t = parseTsMs(n.first_seen);
  if (t === null) return false;
  const diff = Date.now() - t;
  return diff <= 7 * 86400000 && diff >= -3600000;
}
function noticeDistrict(n) {
  if (n.pid && state.projects[String(n.pid)]) {
    const d = state.projects[String(n.pid)].projectDistrict || "";
    if (d) return d;
  }
  const addr = String(n.projectAddress || "") + " " + String(n.projectName || "");
  const ds = ["浦东新区", "黄浦区", "徐汇区", "长宁区", "静安区", "普陀区", "虹口区", "杨浦区", "闵行区", "宝山区", "嘉定区", "金山区", "松江区", "青浦区", "奉贤区", "崇明区"];
  for (let i = 0; i < ds.length; i++) { if (addr.indexOf(ds[i]) >= 0) return ds[i]; }
  return "";
}
function planProximityBadge(n) {
  const k = dateSortKey(n.planSupplyDate);
  if (k < 20200101) return "";
  const y = Math.floor(k / 10000), m = Math.floor(k % 10000 / 100), d = k % 100;
  const now = new Date();
  const today0 = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const diffDays = Math.round((new Date(y, m - 1, d).getTime() - today0) / 86400000);
  if (diffDays >= 0 && diffDays <= 14) return ' <span class="badge warn">供应日临近</span>';
  if (diffDays < 0 && n.status !== "运营") return ' <span class="badge" style="border-color:#d4380d;color:#d4380d">已过计划供应日·或已开盘</span>';
  return "";
}
function noticeStats() {
  const ex = state.extras || {};
  const all = ex.notices || [];
  let recent = 0, nearPlan = 0;
  all.forEach(function (n) {
    if (isNoticeRecent7(n)) recent++;
    if (planProximityBadge(n).indexOf("供应日临近") >= 0) nearPlan++;
  });
  return { total: all.length, recent: recent, nearPlan: nearPlan };
}
/* ---------- 预告分区：打通“供应计划/历史公告”与“实际已上架房源” ---------- */
function normProjName(s) {
  return String(s || "").replace(/[\s·●•・|丨（）()\-]/g, "");
}
// 与后端 radar_rules.py 同一套归一与白名单（后端会把归并结果写入 n.mirror_pid，这里再兜底一遍）
const PD_SSB_MIRROR_MAP = { "210": "5155", "216": "5308", "224": "5305", "217": "5306", "223": "5426", "231": "5398", "211": "5105", "220": "5204" };
function noticeCoreName(s) {
  let t = String(s || "").trim().replace(/民邸/g, "名邸");
  t = t.replace(/[（(]\s*预供应\s*[）)]/g, "");
  t = t.replace(/^(上海市)?(浦东新区|浦东)/, "").replace(/^浦东名邸/, "");
  t = t.replace(/(公寓社区|租赁社区|保租房社区|保障性住房|公寓|社区|住宅|项目)$/, "");
  return t.replace(/[\s·●•・丨|,，。.\-—_/\\（）()【】\[\]"'“”‘’:：]/g, "");
}
function noticePhaseKey(s) {
  const m = String(s || "").match(/[一二三四五六1-6]\s*期/g) || [];
  return m.map(function (x) { return x.replace(/\s/g, ""); }).sort().join(",");
}
function extractRoadMenpai(addr) {
  const out = [];
  const re = /([\u4e00-\u9fa5]{2,8}(?:路|街|大道))\s*(\d{1,5})\s*弄/g;
  const s = String(addr || "");
  let m;
  while ((m = re.exec(s)) !== null) out.push(m[1] + "|" + m[2]);
  return out;
}
function projectHasQnaj(pid) {
  const pj = (state.projects && state.projects[String(pid)]) || {};
  const tags = pj.tags;
  if (typeof tags === "string" && tags.indexOf("新青年就业安居") >= 0) return true;
  const b = pj.badges;
  if (Object.prototype.toString.call(b) === "[object Array]" && b.some(function (x) { return String(x).indexOf("新青年就业安居") >= 0; })) return true;
  return false;
}
function isLadderPriceText(s) {
  const t = String(s || "");
  return t.indexOf("首年") >= 0 || t.indexOf("次年") >= 0 || t.indexOf("第二年") >= 0 || /(^|\s|:|：)0\s*[-~～]\s*\d+\s*元/.test(t);
}
function secondBedCount(layoutText) {
  let total = 0;
  String(layoutText || "").split(/[、,，；;]/).forEach(function (seg) {
    if (seg.indexOf("二室") < 0 && seg.indexOf("两室") < 0 && seg.indexOf("二房") < 0 && seg.indexOf("两房") < 0) return;
    const m = seg.match(/(\d+)\s*套/);
    if (m) total += Number(m[1]) || 0;
  });
  return total;
}
function isSecondBrRow(r) {
  const d = r.detail_json || {};
  const t = String(r.bclass || r.bedroom_class || r.layout || d.doorTypeName || "");
  return (t.indexOf("二") >= 0 || t.indexOf("两") >= 0 || t.indexOf("2房") >= 0) && t.indexOf("三") < 0 && t.indexOf("一") < 0;
}
function noticeSsbSummary(n) {
  let pid = (n.source === "ssb_notice" && n.pid) ? String(n.pid) : "";
  if (!pid && n.mirror_pid && state.projects[String(n.mirror_pid)]) pid = String(n.mirror_pid);
  if (!pid && n.source === "lease_home_pd") {
    if (PD_SSB_MIRROR_MAP[String(n.pid)]) pid = PD_SSB_MIRROR_MAP[String(n.pid)];
    else if (state.projects) {
      // 仅核心名完全相等 + 期数不冲突 + 双方都有路弄时需重合才自动归并（不做子串模糊并盘）
      const cn = noticeCoreName(n.projectName), nph = noticePhaseKey(n.projectName);
      const rm = extractRoadMenpai(n.projectAddress);
      if (cn.length >= 3) {
        const hits = [];
        Object.keys(state.projects).forEach(function (id) {
          const p = state.projects[id] || {};
          if (p.src !== "随申办") return;
          const ph = noticePhaseKey(p.projectName);
          if (nph && ph && nph !== ph) return;
          const prm = extractRoadMenpai(p.projectLocation || p.projectAddress || "");
          if (rm.length && prm.length && !prm.some(function (k) { return rm.indexOf(k) >= 0; })) return;
          if (noticeCoreName(p.projectName) === cn) hits.push(id);
        });
        if (hits.length === 1) pid = String(hits[0]);
      }
    }
  }
  if (!pid) return null;
  const pref = getUserPref();
  const pj = state.projects[pid] || {};
  const district = pj.projectDistrict || "";
  const by = findBuildYear(pid, pj.projectName || "");
  const byVal = by ? Number(by.built_year) : null;
  const tierMap = state._pidTierMap || {};
  const tierR = Object.prototype.hasOwnProperty.call(tierMap, pid) ? tierMap[pid] : 9;
  let avail = 0, wait = 0, total = 0, doors = 0, avail2 = 0, wait2 = 0, otherAvail = 0;
  const br = [];
  let fitPref = 0, fitAvailDoors = 0;
  (state.rawDt || []).forEach(function (r) {
    if (String(r.project_key) !== pid) return;
    doors++;
    const d = r.detail_json || {};
    const a = Number(d.rentFlatNum) || 0, w = Number(d.turnPersonNum) || 0;
    avail += a; wait += w; total += Number(d.totalFlatNum) || 0;
    const bcR = r.bedroom_class || inferBClass(r.layout);
    const mp = matchRowPref({ district: district, bclass: bcR,
      areaLow: numOrNull(d.areaLow), areaHigh: numOrNull(d.areaHigh),
      rentLow: numOrNull(d.rentLow), rentHigh: numOrNull(d.rentHigh),
      builtYear: byVal, tierRank: tierR }, pref);
    if (mp.coreOk) {
      fitAvailDoors++;
      if (a > 0) fitPref += a;
    }
    if (isSecondBrRow(r)) {
      avail2 += a; wait2 += w;
      const al = numOrNull(d.areaLow), ah = numOrNull(d.areaHigh);
      const rl = numOrNull(d.rentLow), rh = numOrNull(d.rentHigh);
      br.push({ a: a, al: al, ah: ah, rl: rl, rh: rh });
    } else { otherAvail += a; }
  });
  const hasProject = !!state.projects[pid];
  if (!doors && !hasProject) return null;
  const live = br.filter(function (x) { return x.a > 0; });
  const scope = live.length ? live : br;
  function mm(getter, isMin) {
    const vals = scope.map(getter).filter(function (v) { return v !== null && v !== undefined && !isNaN(v); });
    if (!vals.length) return null;
    return isMin ? Math.min.apply(null, vals) : Math.max.apply(null, vals);
  }
  return {
    pid: pid, doors: doors, avail: avail, wait: wait, total: total,
    avail2: avail2, wait2: wait2, otherAvail: otherAvail, fitPref: fitPref, fitAvailDoors: fitAvailDoors,
    areaLow: mm(function (x) { return x.al; }, true), areaHigh: mm(function (x) { return x.ah; }, false),
    rentLow: mm(function (x) { return x.rl; }, true), rentHigh: mm(function (x) { return x.rh; }, false),
    liveScope: live.length > 0,
    qnaj: projectHasQnaj(pid), ssbName: pj.projectName || "", district: district,
    online: doors > 0 || total > 0,
  };
}
function noticeArchived(n) {
  if (n.source !== "lease_home_pd") return false;
  const p = (state.pdMap && state.pdMap[String(n.pid)]) || {};
  const st = String(p.listing_status || p.status || n.status || "");
  return /下架|删除|失效/.test(st);
}
function renderNotices() {
  const ex = state.extras || {};
  const pref = getUserPref();
  const excl = pref.exclude_districts || [];
  const q = ($("lQ") && $("lQ").value || "").trim().toLowerCase();
  const onlyNew = $("lOnlyNew") ? $("lOnlyNew").checked : true;
  const recentOnly = $("lRecent7") ? $("lRecent7").checked : false;
  const hideLadder = $("lHideLadder") ? $("lHideLadder").checked : false;
  const noExclude = $("lNoExclude") ? $("lNoExclude").checked : true;
  const tierMap = {};
  (state.evaluated || []).forEach(function (x) { if (x.pid && tierMap[x.pid] === undefined) tierMap[x.pid] = x.tierRank; });
  state._pidTierMap = tierMap;
  let list = (ex.notices || []).slice();
  if (onlyNew) list = list.filter(function (n) { return n.status === "待供应" || n.status === "在建" || n.status === "供应预告" || !n.status; });
  if (recentOnly) list = list.filter(isNoticeRecent7);
  if (pref.hide_ladder_price || hideLadder) list = list.filter(function (n) { return !(n.source === "lease_home_pd" && (n.ladder || isLadderPriceText(n.planRentLevel))); });
  if (noExclude && excl.length) list = list.filter(function (n) { const d = noticeDistrict(n); return !districtExcluded(d + " " + (n.projectAddress || ""), pref); });
  if (q) list = list.filter(function (n) {
    return [n.projectName, n.projectAddress, n.layout, n.planSupplyDate, n.status].join(" ").toLowerCase().indexOf(q) >= 0;
  });
  const seen = {};
  list = list.filter(function (n) {
    const k = (n.projectName || "") + "|" + (n.planSupplyDate || "") + "|" + (n.noticeId || "");
    if (seen[k]) return false;
    seen[k] = 1; return true;
  });
  const grp = function (n) { return isNoticeRecent7(n) ? 0 : (n.source === "ssb_notice" ? 1 : 2); };
  list.sort(function (a, b) {
    const ga = grp(a), gb = grp(b);
    if (ga !== gb) return ga - gb;
    if (ga === 0) {
      return String(b.first_seen || "").localeCompare(String(a.first_seen || "")) ||
        (Number(b.noticeId || 0) - Number(a.noticeId || 0)) || (dateSortKey(b.publishDate) - dateSortKey(a.publishDate));
    }
    if (ga === 1) {
      return (Number(b.noticeId || 0) - Number(a.noticeId || 0)) || (dateSortKey(b.planSupplyDate) - dateSortKey(a.planSupplyDate));
    }
    return (dateSortKey(b.publishDate) - dateSortKey(a.publishDate)) || (dateSortKey(b.planSupplyDate) - dateSortKey(a.planSupplyDate));
  });
  $("noticeCount").textContent = String(list.length);
  $("noticeCount").textContent = String(list.length);
  const cvN = getCommuteView(pref);
  if ($("lCommuteMetric")) $("lCommuteMetric").value = cvN.metric;
  if ($("lCommuteBucket")) $("lCommuteBucket").value = cvN.bucket;
  const dotN = $("tabLaunchDot");
  if (dotN) { dotN.textContent = String(list.length); dotN.classList.toggle("hidden", !list.length); }
  list.forEach(function (n) {
    n._live = noticeSsbSummary(n);
    n._archived = noticeArchived(n);
    n._commute = commuteForNotice(n, n._live);
    n._ladder = n.source === "lease_home_pd" && (n.ladder || isLadderPriceText(n.planRentLevel));
    n._bed2 = n.bed2 || secondBedCount(n.layout);
  });
  const groups = { fresh: [], pick: [], done: [] };
  list.forEach(function (n) {
    const lv = n._live;
    if (n._archived) { groups.done.push(n); return; }
    if (lv && lv.fitPref > 0) { groups.pick.push(n); return; }
    if (lv) { groups.done.push(n); return; }
    groups.fresh.push(n);
  });
  // 未上市区：近7天新发现优先，再按首次发现时间新到旧
  groups.fresh.sort(function (a, b) {
    const na = isNoticeRecent7(a) ? 1 : 0, nb = isNoticeRecent7(b) ? 1 : 0;
    if (na !== nb) return nb - na;
    return String(b.first_seen || "").localeCompare(String(a.first_seen || "")) || (dateSortKey(b.publishDate) - dateSortKey(a.publishDate));
  });
  // 捡漏组：按符合当前偏好的可租套数优先，再按通勤档
  groups.pick.sort(function (a, b) {
    const fb = (b._live && b._live.fitPref) || 0, fa = (a._live && a._live.fitPref) || 0;
    const ra = a._commute ? a._commute.tierRank : 9, rb = b._commute ? b._commute.tierRank : 9;
    return fb - fa || ra - rb;
  });

  const ns = ex.notice_stats || {};
  if ($("noticeSummary")) {
    let shtml = '本页实时归并：<b>' + groups.fresh.length + '</b> 条未上随申办线索 · <b style="color:var(--ok)">' + groups.pick.length + '</b> 个已上架且符合你的偏好有可租 · <b>' + groups.done.length + '</b> 条在架但不符合偏好门槛或满租/过期/下架（折叠）' +
      '<br><span class="note">当前偏好口径：' + esc(prefSummaryText(pref)) + '</span>';
    if (ns.pd_total !== undefined) {
      shtml += '<br><span class="note">口径：随申办原生供应公告 ' + ns.ssb_native + ' 条（计划日均已过，已并入随申办详情核对）；明珠待供应/在建 ' + ns.pd_total + ' 个，其中 ' + ns.pd_mirrored + ' 个已挂随申办、' + ns.pd_unlisted + ' 个未在随申办匹配到。</span>';
    }
    if (ex.ssb_status && ex.ssb_status !== "ok") {
      const lbl = String(ex.ssb_status_label || "");
      const rawSt = String(ex.ssb_status || "") + " " + lbl;
      const cm = /cache@([0-9]{4}-[0-9]{2}-[0-9]{2}([ T][0-9]{2}:[0-9]{2})?)/.exec(rawSt);
      shtml += '<br><span class="err">提示：随申办 Cookie 当前异常' + (cm ? '（降级缓存时间 ' + esc(cm[1]) + '）' : '') + '，可租/轮候套数可能为缓存，请先看后电话确认。</span>';
    }
    $("noticeSummary").innerHTML = shtml;
  }
  function noticeCard(n) {
    const lv = n._live;
    const mirrorPid = lv && lv.pid ? lv.pid : "";
    const isSsbRaw = n.source === "ssb_notice" && n.pid;
    const isPd = n.source === "lease_home_pd" && n.pid && state.pdMap[String(n.pid)];
    const hasDetail = (!n._archived && mirrorPid && state.projects[mirrorPid]) ||
      ((isSsbRaw || isPd) && state.projects[String(n.pid)]) || isPd;
    const linkPid = (!n._archived && mirrorPid) ? mirrorPid : ((isSsbRaw || !isPd) ? n.pid : "");
    const PD_OFFICIAL_URL = "https://pdrcgy.pudong.gov.cn/";
    const nurl = n.source === "lease_home_pd"
      ? (mirrorPid ? SSB_PROJECT_URL(mirrorPid) : PD_OFFICIAL_URL)
      : (n.url || (linkPid ? SSB_PROJECT_URL(linkPid) : SSB_NOTICE_LIST_URL));
    let act = "notice-link";
    if (n._archived && isPd) act = "pd-detail";
    else if (mirrorPid && lv && lv.online) act = "detail";
    else if (isSsbRaw && state.projects[String(n.pid)]) act = "detail";
    else if (isPd) act = "pd-detail";
    const cardPid = act === "detail" ? mirrorPid : n.pid;
    const badge = lv
      ? '<span class="badge info">随申办正式在架</span>'
      : (n.status ? '<span class="badge ' + (n.status === "待供应" ? "warn" : "info") + '">' + esc(n.status) + "</span>" : '<span class="badge info">供应预告</span>');
    let liveBadge = "", sourceBadge = "";
    if (n._archived) {
      const pdSt = String(((state.pdMap || {})[String(n.pid)] || {}).listing_status || "已下架");
      liveBadge = ' <span class="badge danger">' + esc(pdSt.indexOf("已下架") === 0 ? "已下架" : "明珠渠道：" + pdSt) + "</span>";
    } else if (lv) {
      liveBadge = ' <span class="badge">全店可租 ' + lv.avail + " 套</span>" +
        (lv.fitPref > 0 ? (' <span class="badge solid" style="background:var(--ok);color:#08131f">符合偏好可租 ' + lv.fitPref + " 套</span>") : (lv.avail > 0 ? ' <span class="badge warn">可租不符合当前偏好门槛</span>' : "")) +
        (lv.wait ? '<span class="badge">轮候 ' + lv.wait + " 人</span>" : "");
    } else if (n.source === "lease_home_pd") {
      sourceBadge = '<span class="badge">浦东人才安居来源·未上随申办</span>';
    }
    const freshBadge = (!lv && isNoticeRecent7(n)) ? ' <span class="badge solid" style="background:#d4380d;color:#fff" title="首次发现时间：' + esc(n.first_seen) + '">🆕 新发现</span>' : "";
    const bed2Badge = (!lv && n._bed2) ? ' <span class="badge info">原文二房约 ' + n._bed2 + " 套</span>" : "";
    const ladderBadge = (!lv && n._ladder) ? ' <span class="badge warn" title="这是人才安居首年/逐年递增的补贴后参考价，不是普通保租房备案租金">⚠️ 人才阶梯参考价</span>' : "";
    const qnajBadge = lv && lv.qnaj ? ' <span class="badge warn" title="随申办标签含“新青年就业安居”，部分房源可能需青年人才补贴资格">含青年安居标签</span>' : "";
    const planKey = dateSortKey(n.planSupplyDate);
    const validPlan = (!lv && planKey >= 20200101) ? (String(planKey).slice(0, 4) + "-" + String(planKey).slice(4, 6) + "-" + String(planKey).slice(6, 8)) : "";
    const rawNd = noticeDistrict(n);
    const nd = lv && lv.district ? lv.district : (rawNd === "市管范围" ? (noticeAddrDistrict(n) || "") : rawNd);
    const intro = String(n.introduction || "").replace(/\s+/g, " ").trim();
    const hint = act === "detail" ? "点击卡片看随申办户型/详情" : (isPd ? "点击查看详情/电话" : "点击去官方页");

    let detailLine = "";
    if (lv) {
      const nmLine = lv.ssbName && lv.ssbName !== n.projectName ? '<div class="item-meta">随申办挂牌名：<b>' + esc(lv.ssbName) + '</b>（点卡片进随申办详情）</div>' : "";
      const scopeLabel = lv.liveScope ? "当前可租二房" : "该盘二房";
      const aTxt = lv.areaLow !== null ? rangeTxt(lv.areaLow, lv.areaHigh, "㎡") : "面积未标";
      const rTxt = lv.rentLow !== null ? rangeTxt(lv.rentLow, lv.rentHigh, " 元/月") : "租金未标";
      detailLine = nmLine + '<div class="item-meta">' + scopeLabel + ' 面积 <b>' + esc(aTxt) + '</b> ｜ 月租 <b>' + esc(rTxt) + '</b>' +
        (lv.qnaj ? '<br><span class="note" style="color:#b45309">提示：该盘含“新青年就业安居”标签，部分房源可能绑定青年补贴资格，请核实本人资格与普通备案价。</span>' : "") + '</div>';
    }
    let rentLine = "";
    if (lv) {
      if (n._ladder) rentLine = '<div class="note">价格以随申办挂牌口径为准（明珠侧人才安居参考价与随申办口径不同）；电话可核实当期批次。</div>';
    } else if (n.planRentLevel) {
      if (n._ladder) {
        rentLine = '<div class="note" style="color:#b45309">参考价（阶梯补贴口径，非普通备案价）：' + esc(String(n.planRentLevel).slice(0, 120)) + '<br>提示：这是首年/阶梯补贴参考价而非普通备案价，请核实自身补贴资格；普通保租房批次备案价请电话核实。</div>';
      } else {
        rentLine = '<div class="note">参考租金 ' + esc(String(n.planRentLevel).slice(0, 120)) + "</div>";
      }
    }
    return '<div class="notice-card" data-act="' + act + '" data-pid="' + esc(cardPid || "") + '" data-url="' + esc(nurl) + '">' +
      '<div class="row" style="flex-wrap:wrap;align-items:center">' + freshBadge + "<b>" + esc(n.projectName || "未标注") + "</b>" + badge + sourceBadge + liveBadge + ladderBadge + qnajBadge + bed2Badge +
      (!lv ? planProximityBadge(n) : "") +
      (validPlan && validPlan !== "—" ? '<span class="badge">计划供应 ' + esc(validPlan) + "</span>" : "") +
      (nd ? '<span class="badge">' + esc(nd) + "</span>" : "") +
      (n.publishDate && !lv ? '<span class="note">发布 ' + esc(n.publishDate) + "</span>" : "") +
      '<span class="note">' + esc(hint) + '</span>' +
      '<a class="btn" href="' + esc(nurl) + '" target="_blank" rel="noopener">' + (act === "detail" ? "随申办详情 ↗" : (n.source === "lease_home_pd" ? "浦东人才安居官方平台 ↗" : "去官方预告页 ↗")) + '</a>' +
      "</div>" +
      detailLine +
      (n.change_note ? '<div class="note" style="color:#d4380d;margin-top:4px">🔔 ' + esc(n.change_note) + "</div>" : "") +
      (n._commute ? '<div class="notice-commute">' + tierBadge(n._commute) +
        '<span class="note">' + noticeCommuteText(n._commute) +
        (n._commute.destApprox ? ' <span title="工作地未精确定位，按所在区中心近似">ⓘ</span>' : "") +
        "</span></div>" : "") +
      '<div class="note">' + esc(n.projectAddress || "") + (!lv && n.layout ? " ｜ " + esc(n.layout) : "") +
      (n.contact ? " ｜ 电话 <b>" + esc(n.contact) + "</b>" : "") + "</div>" + rentLine +
      (!lv && (n.orgName || n.projectTarget) ? '<div class="note">' + (n.orgName ? "出租单位：" + esc(n.orgName) : "") + (n.projectTarget ? (n.orgName ? " ｜ " : "") + "面向：" + esc(n.projectTarget) : "") + "</div>" : "") +
      (intro && !lv ? '<div class="note" title="' + esc(intro) + '">' + esc(intro.slice(0, 160)) + (intro.length > 160 ? "…" : "") + "</div>" : "") +
      "</div>";
  }
  function groupTitle(cls, icon, text, arr) {
    if (!arr.length) return "";
    return '<div class="notice-group-title ' + cls + '">' + icon + " " + text + " <b>" + arr.length + "</b></div>";
  }
  let html = groupTitle("g-fresh", "🆕", "未上随申办 / 预供应线索（按首次发现时间排序）", groups.fresh) +
    groups.fresh.map(noticeCard).join("") +
    groupTitle("g-pick", "🟢", "已上架随申办 · 符合你的偏好且有可租", groups.pick) +
    groups.pick.map(noticeCard).join("");
  if (!onlyNew) {
    html += groupTitle("g-done", "⚪", "已上架但不符合当前偏好可租门槛、满租、已过供应日或下架", groups.done);
    if (groups.done.length) {
      html += '<details class="notice-fold"><summary>展开 ' + groups.done.length + " 条</summary>" +
        groups.done.map(noticeCard).join("") + "</details>";
    }
  } else if (groups.done.length) {
    html += '<div class="note" style="margin:6px 0">另有 <b>' + groups.done.length +
      '</b> 条已上架但不符合当前偏好可租门槛（或满租/已过供应日/下架）；取消上方「只看待供应 / 在建」可展开核对。</div>';
  }
  $("noticeList").innerHTML = html ||
    '<div class="note">当前筛选下暂无预告。可取消「只看近 7 天新发现」或调整筛选条件查看全部供应公告。</div>';
  renderWebSources();
}

/* 官方月度表（仅披露二房原文面积与折算租金）按当前用户偏好判定 */
function matchMonthlyPref(r, pref) {
  const hay = (r.district || "") + " " + (r.addr || "") + " " + (r.org || "");
  const mp = matchRowPref({ district: hay, bclass: "二房", areaLow: r.area_low, areaHigh: r.area_high,
    rentLow: r.rent_est_low, rentHigh: r.rent_est_high }, pref);
  const bedMatch = !pref.bedroom_types.length || pref.bedroom_types.indexOf("二房") >= 0;
  const fit = !mp.excluded && bedMatch && mp.coreOk;
  const reasons = mp.failReasons.slice();
  if (!bedMatch) reasons.push("偏好未选二房（原表仅二房口径）");
  return { fit: fit, reasons: reasons };
}
function matchLeadPref(l, pref) {
  const hay = (l.district || "") + " " + (l.addr || "") + " " + (l.title || "");
  const mp = matchRowPref({ district: hay, bclass: "二房", areaLow: l.area_low, areaHigh: l.area_high,
    rentLow: l.rent_low, rentHigh: l.rent_high }, pref);
  const ladderEx = !!(pref.hide_ladder_price && l.subsidy_price);
  const talentEx = !!(pref.hide_talent_only && l.talent_only);
  const bedMatch = !pref.bedroom_types.length || pref.bedroom_types.indexOf("二房") >= 0;
  const fit = !mp.excluded && !ladderEx && !talentEx && bedMatch && mp.coreOk;
  const reasons = mp.failReasons.slice();
  if (ladderEx) reasons.push("含首年/阶梯补贴价");
  if (talentEx) reasons.push("人才公寓专属口径");
  if (!bedMatch) reasons.push("偏好未选二房（当前线索仅提取到二房数值）");
  return { fit: fit, reasons: reasons };
}
function renderWebSources() {
  const box = $("wsLeads");
  if (!box) return;
  const ws = (state.extras && state.extras.web_sources) || null;
  const mBox = $("wsMonthly");
  if (!ws) {
    $("wsBadge").textContent = "待采集";
    $("wsSummary").textContent = "官方网页补充源已接入，等待下一轮 CI 定时任务生成数据后自动展示。";
    $("wsLeadsBadge").textContent = "0";
    box.innerHTML = "";
    if (mBox) mBox.innerHTML = "";
    return;
  }
  const pref = getUserPref();
  const onlyFit = !!(($("wsOnlyFit") || {}).checked);
  const m = ws.monthly || {};
  const mRowsAll = m.rows || [];
  const mEval = mRowsAll.map(function (r) { return { r: r, m: matchMonthlyPref(r, pref) }; });
  const leadsAll = ws.leads || [];
  const lEval = leadsAll.map(function (l) { return { l: l, m: matchLeadPref(l, pref) }; });
  const mFitCnt = mEval.filter(function (x) { return x.m.fit; }).length;
  const lFitCnt = lEval.filter(function (x) { return x.m.fit; }).length;
  const mRows = onlyFit ? mEval.filter(function (x) { return x.m.fit; }).map(function (x) { return x.r; }) : mRowsAll;
  const leads = onlyFit ? lEval.filter(function (x) { return x.m.fit; }).map(function (x) { return x.l; }) : leadsAll;
  $("wsBadge").textContent = String(mRows.length + leads.length);
  $("wsLeadsBadge").textContent = String(leads.length);

  let sHtml = "数据更新时间：<b>" + esc(ws.generated_at || "—") + "</b> ｜ 覆盖来源：" + esc((ws.scanned_sources || []).join("、") || "—");
  if (m.publish_date) {
    sHtml += '<br>市筹月度表：<b>' + esc(m.publish_date) + '</b> 发布' + (m.data_cutoff ? '（' + esc(m.data_cutoff) + '）' : '') +
      '，原文共 ' + mRowsAll.length + ' 个项目，其中 <b>按你当前偏好匹配 ' + mFitCnt + ' 个</b>' +
      '；官网线索原文共 ' + leadsAll.length + ' 条，<b>按你当前偏好匹配 ' + lFitCnt + ' 条</b>' +
      (m.url ? ' · <a href="' + esc(m.url) + '" target="_blank" rel="noopener">市房管局原表 ↗</a>' : '');
  }
  sHtml += '<br><span class="note">你的当前偏好：' + esc(prefSummaryText(pref)) + '</span> <button type="button" class="btn" data-ws-go-settings="1" style="padding:1px 8px;font-size:12px">去设置修改</button>';
  if (m.stale) {
    sHtml += ' <span class="badge warn">官网暂取失败·展示缓存（采集于 ' + esc(m.cache_at || "未知") + '）</span>';
  }
  if (ws.source_errors && ws.source_errors.length) {
    sHtml += ' <span class="badge warn">部分搜索源暂异常：' + esc(ws.source_errors.join("、")) + '</span>';
  }
  $("wsSummary").innerHTML = sHtml;

  const leadHtml = leads.map(function (l) {
    const lm = matchLeadPref(l, pref);
    let badges = '<span class="badge info">' + esc(l.district || "区待核") + '</span>';
    badges += lm.fit ? ' <span class="badge solid">符合我的偏好</span>' : (' <span class="badge" title="' + esc(lm.reasons.join("；")) + '">不符偏好门槛</span>');
    if (l.on_ssb) badges += ' <span class="badge ok">疑似已上随申办</span>';
    if (l.subsidy_price) badges += ' <span class="badge warn">含补贴/阶梯价表述</span>';
    if (l.talent_only) badges += ' <span class="badge warn">涉人才/青年公寓口径</span>';
    const areaS = (l.area_low != null)
      ? ((l.area_high && l.area_high !== l.area_low) ? (l.area_low + "–" + l.area_high) : String(l.area_low)) + "㎡（原文二房）"
      : (l.bed2_mentioned ? "原文提及二房但未单列可核面积" : "原文未单列二房面积");
    const rentS = (l.rent_low != null)
      ? "¥" + ((l.rent_high && l.rent_high !== l.rent_low) ? (l.rent_low + "–" + l.rent_high) : String(l.rent_low)) + "/月（原文二房）"
      : "原文未单列二房月租";
    const evs = (l.evidence || []).slice(0, 3).map(function (ev) {
      return '<div class="note" style="margin:2px 0">原文：“' + esc(ev) + '”</div>';
    }).join("");
    const telDigits = (l.tels || [])[0] || "";
    return '<div class="notice-card" style="cursor:default">' +
      '<div class="row" style="flex-wrap:wrap;align-items:center;gap:6px"><b>' + esc(l.title) + '</b> ' + badges + '</div>' +
      '<div class="item-meta">' + esc(l.source_label || "") + ' · 发布于 ' + esc(l.publish_date || "未标日期") + '</div>' +
      '<div class="item-meta">二房数据：' + esc(areaS) + ' ｜ ' + esc(rentS) + '</div>' +
      (l.addr ? '<div class="item-meta">原文地址线索：' + esc(l.addr) + '</div>' : '') +
      (l.tels && l.tels.length ? '<div class="item-meta">原文联系电话：' + esc(l.tels.join(" / ")) + '</div>' : '') +
      '<div style="margin-top:4px">' + evs + '</div>' +
      '<div class="item-actions" style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap">' +
        '<a class="btn primary" href="' + esc(l.url) + '" target="_blank" rel="noopener">看政府官网原文 ↗</a>' +
        (telDigits ? '<a class="btn" href="tel:' + esc(String(telDigits).split("转")[0].replace(/[^\d]/g, "")) + '">打电话 ' + esc(telDigits) + '</a>' : '') +
      '</div></div>';
  }).join("");
  box.innerHTML = leadHtml || ('<div class="note">' +
    (onlyFit ? '当前没有符合你偏好的官网线索；取消勾选或去「设置」调整偏好可查看全部线索。' : '近一年未检索到标题含明确供给信号的官网报道，下一轮继续扫描。') + '</div>');

  if (mBox) {
    $("wsMonthlySummary").textContent = "② 市筹公租房月度官方表（" + (m.publish_date || "—") + " 发布" +
      (m.data_cutoff ? "，" + m.data_cutoff : "") + "）· 当前显示 " + mRows.length + " / 共 " + mRowsAll.length + " 个项目";
    const rowHtml = mRows.map(function (r) {
      const mm = matchMonthlyPref(r, pref);
      const badges = '<span class="badge info">' + esc(r.district) + '</span>' +
        (mm.fit ? ' <span class="badge solid">符合我的偏好</span>' : (' <span class="badge" title="' + esc(mm.reasons.join("；")) + '">不符偏好门槛</span>'));
      const areaTxt = r.area2_raw && !/^[—–-]/.test(r.area2_raw) ? (r.area2_raw + "㎡") : "原文未标面积";
      let rentTxt = "单价未标";
      if (r.unit_rent != null) {
        rentTxt = "平均单价 " + r.unit_rent + " 元/月·㎡";
        if (r.rent_est_low != null) {
          rentTxt += " → 折算二房月租约 ¥" + (r.rent_est_high && r.rent_est_high !== r.rent_est_low ? (r.rent_est_low + "–" + r.rent_est_high) : String(r.rent_est_low)) + "/月（折算参考非挂牌价）";
        }
      }
      const qCls = (r.b2_avail != null && r.b2_avail > 0) ? ' style="color:var(--ok);font-weight:600"' : "";
      return '<div class="notice-card" style="cursor:default">' +
        '<div class="row" style="flex-wrap:wrap;align-items:center;gap:6px"><b>' + esc(r.name) + '</b> ' + badges + '</div>' +
        '<div class="item-meta">地址：' + esc(r.addr) + (r.district_src && r.district_src !== "原文" ? '（区归属：' + esc(r.district_src) + '）' : '') + '</div>' +
        '<div class="item-meta">二房原文面积：<b>' + esc(areaTxt) + '</b> ｜ 二房轮候/可供：<span' + qCls + '>' + esc(r.b2_queue || "—") + '</span></div>' +
        '<div class="item-meta">' + esc(rentTxt) + '</div>' +
        '<div class="item-meta">运营：' + esc(r.org || "—") + (r.wechat && r.wechat !== "——" ? ' ｜ 公众号：' + esc(r.wechat) : '') + '</div>' +
        (r.tel && r.tel !== "——" ? '<div class="item-actions" style="margin-top:6px"><a class="btn" href="tel:' + esc(String(r.tel).split("转")[0].replace(/[^\d]/g, "")) + '">电话咨询 ' + esc(r.tel) + '</a></div>' : '') +
        '</div>';
    }).join("");
    mBox.innerHTML = (m.url ? '<div class="note" style="margin-bottom:6px">原表链接：<a href="' + esc(m.url) + '" target="_blank" rel="noopener">市房管局公示公告原文 ↗</a>（轮候/套数以市房管局月度表及运营机构答复为准）</div>' : '') +
      (rowHtml || '<div class="note">当前筛选下无月度表项目。</div>');
  }
}
function renderPdList() {
  const all = (state.extras.pd_projects || []).slice();
  const pref = getUserPref();
  const list = all.filter(function (p) {
    if (districtExcluded((p.district || "") + " " + (p.plate || "") + " " + (p.addr || ""), pref)) return false;
    if (pref.hide_ladder_price && (p.ladder || isLadderPriceText(p.rent_raw))) return false;
    if (pref.hide_talent_only && /人才公寓/.test((p.name || "") + (p.rent_raw || ""))) return false;
    return true;
  });
  const order = { "待供应": 0, "在建": 1, "运营": 2 };
  list.sort(function (a, b) { return (order[a.status] == null ? 9 : order[a.status]) - (order[b.status] == null ? 9 : order[b.status]); });
  $("pdCount").textContent = String(list.length);
  const headNote = '<div class="note" style="margin-bottom:6px">按你的偏好展示 <b>' + list.length + '</b> / 共 ' + all.length + ' 个明珠项目（受「设置」页排除区、阶梯价与人才公寓口径开关控制）。</div>';
  $("pdList").innerHTML = list.length ? headNote + '<div class="pd-grid">' + list.map(function (p) {
    const idx = state.photoIndex[String(p.pid)] || {};
    const first = (idx.pdphotos || [])[0];
    const st = p.status || "运营";
    const cls = st === "待供应" ? "warn" : (st === "在建" ? "info" : "ok");
    return '<div class="pd-card" data-act="pd-detail" data-pid="' + esc(p.pid) + '">' +
      (first ? '<img class="pd-thumb" loading="lazy" src="' + esc(photoSrc(first)) + '" alt="">' : '<div class="pd-thumb ph">暂无图</div>') +
      '<div><div class="row"><b>' + esc(p.name) + '</b><span class="badge ' + cls + '">' + esc(st) + "</span>" +
      (p.kz ? '<span class="badge solid">' + esc(p.kz) + "</span>" : "") + "</div>" +
      '<div class="note">' + esc(p.plate || p.district || "") + (p.metro ? " · " + esc(p.metro) : "") +
      (p.publish ? " · 发布 " + esc(p.publish) : "") + "</div>" +
      '<div class="note">' + esc(String(p.rent_raw || "租金未公布").slice(0, 110)) + "</div>" +
      '<div class="note">' + esc(String(p.layout || "").slice(0, 110)) + "</div></div></div>";
  }).join("") + "</div>" : headNote + '<div class="note">当前偏好筛选下无明珠项目。</div>';
}
function renderTrend() {
  const t = state.extras.trend || [];
  if (t.length < 2) { $("trendChart").innerHTML = '<div class="note">暂无趋势数据。</div>'; return; }
  const W = 1000, H = 190, P = 28;
  const kz = t.map(function (x) { return Number(x.kzts || 0); });
  const ss = t.map(function (x) { return Number(x.ssb || 0); });
  const maxK = Math.max.apply(null, kz) * 1.08 || 1;
  const minK = Math.min.apply(null, kz) * 0.92;
  const maxS = Math.max.apply(null, ss) * 1.08 || 1;
  const minS = Math.min.apply(null, ss) * 0.92;
  const X = function (i) { return P + (W - 2 * P) * i / (t.length - 1); };
  const Y = function (v, lo, hi) { return H - P - (H - 2 * P) * (v - lo) / Math.max(1, hi - lo); };
  const path = function (arr, lo, hi) {
    return arr.map(function (v, i) { return (i ? "L" : "M") + X(i).toFixed(1) + "," + Y(v, lo, hi).toFixed(1); }).join(" ");
  };
  const ticks = [0, Math.floor(t.length / 2), t.length - 1].map(function (i) {
    return '<text x="' + X(i).toFixed(1) + '" y="' + (H - 6) + '" text-anchor="middle" fill="var(--muted)" font-size="11">' + esc(t[i].d) + "</text>";
  }).join("");
  $("trendChart").innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" style="width:100%;height:auto">' +
    '<path d="' + path(kz, minK, maxK) + '" fill="none" stroke="var(--accent)" stroke-width="2.4"/>' +
    '<path d="' + path(ss, minS, maxS) + '" fill="none" stroke="var(--ok)" stroke-width="2" stroke-dasharray="5 3"/>' +
    ticks +
    '<text x="' + P + '" y="16" fill="var(--accent)" font-size="11">可租总套数 ' + kz[0] + " → " + kz[kz.length - 1] + "</text>" +
    '<text x="' + (W - P) + '" y="16" text-anchor="end" fill="var(--ok)" font-size="11">随申办项目 ' + ss[0] + " → " + ss[ss.length - 1] + "</text></svg>";
}
function renderComments() {
  const list = state.extras.comments || [];
  $("cmtCount").textContent = String(list.length);
  $("commentList").innerHTML = list.length ? list.slice().reverse().map(function (c) {
    const p = state.pdMap[String(c.key || "").split(":")[1]] || {};
    return '<div class="cmt-item"><div class="row"><b>' + esc(p.name || c.key) + '</b><span class="note">' +
      esc(c.time || "") + " · " + esc(c.author || "") + "</span></div><div>" + esc(c.text || "") + "</div></div>";
  }).join("") : '<div class="note">暂无实况评论。</div>';
}
function renderLaunch() {
  // tabLaunchDot 在 renderNotices 内与列表同源更新，保证角标数与列表条数一致
  renderNotices();
  renderPdList();
  renderTrend();
  renderComments();
}

/* ---------- 渲染：设置 ---------- */
function clientSsbLabel(st) {
  const s = String(st || "");
  if (s === "ok") return "正常（采集端服务器随申办 Cookie 有效）";
  if (!s || s.indexOf("no_cookie") === 0) return "未配置 SSB_COOKIE（未启用随申办原生接口）";
  if (s.indexOf("查询次数") >= 0 || s.indexOf("上限") >= 0) return "触发随申办查询次数上限（已降级缓存）";
  if (s.indexOf("会话") >= 0 || s.indexOf("鉴权") >= 0 || s.indexOf("Cookie") >= 0) return "采集端随申办 Cookie 已失效或鉴权失败（由维护者更新仓库 Secret：SSB_COOKIE）";
  if (s.indexOf("error:") === 0) return "随申办接口异常（已降级缓存）：" + s.slice(6, 70);
  return s || "未配置";
}
function renderSettings() {
  const p = state.profile || {};
  const s = state.settings || {};
  $("profileSelect").innerHTML = state.profiles.map(function (x) {
    return '<option value="' + esc(String(x.id)) + '"' + (String(p.id) === String(x.id) ? " selected" : "") + '>' + esc(x.name) + '</option>';
  }).join("");
  $("pName").value = p.name || "";
  $("pWorkplace").value = p.workplace || "";
  $("pRent").value = p.current_rent == null ? "" : p.current_rent;
  $("pArea").value = p.current_area == null ? "" : p.current_area;
  const pref = normalizePreferences(p.preferences || {});
  const gates = pref.gate_toggles || {};
  document.querySelectorAll('input[name="pfBedType"]').forEach(function (el) {
    el.checked = pref.bedroom_types.indexOf(el.value) >= 0;
  });
  $("pfMinArea").value = pref.min_area;
  $("pfMaxArea").value = pref.max_area;
  $("pfRentMax1").value = pref.rent_max_1br == null ? "" : pref.rent_max_1br;
  $("pfRentMax2").value = pref.rent_max_2br == null ? "" : pref.rent_max_2br;
  $("pfRentMax3").value = pref.rent_max_3br == null ? "" : pref.rent_max_3br;
  $("pfMaxBuildAge").value = pref.max_build_age_years;
  $("pfCommuteMaxTier").value = String(pref.commute_max_tier || 0);
  $("pfTier1").value = pref.tier1_max_min;
  $("pfTier2").value = pref.tier2_max_min;
  $("pfTier3").value = pref.tier3_max_min;
  $("pfTier1Km").value = pref.tier1_max_km || 20;
  $("pfTier2Km").value = pref.tier2_max_km || 30;
  $("pfTier3Km").value = pref.tier3_max_km || 40;
  $("pfCommuteMetric").value = pref.commute_metric || "time";
  $("pfExcludeDistBox").innerHTML = SH_DISTRICT_NAMES.map(function (dn) {
    const chk = pref.exclude_districts.indexOf(dn) >= 0 || pref.exclude_districts.some(function (x) { return x && dn.indexOf(x) >= 0; });
    return '<label class="chk"><input type="checkbox" name="pfExclDist" value="' + esc(dn) + '"' + (chk ? " checked" : "") + '> ' + esc(dn) + '</label>';
  }).join("");
  $("pfGateArea").checked = !!gates.area;
  $("pfGateRent").checked = !!gates.rent;
  $("pfGateAge").checked = !!gates.age;
  $("pfGateCommute").checked = !!gates.commute;
  $("pfBaseTrust").checked = pref.base_data_trust !== false;
  $("pfBigTwoExempt").checked = !!pref.big_two_exempt;
  $("pfBigTwoMin").value = pref.big_two_min_area || 100;
  $("pfHideLadder").checked = !!pref.hide_ladder_price;
  $("pfHideTalent").checked = !!pref.hide_talent_only;
  const pp = pref.push || {};
  $("pfPushEnabled").checked = !!pp.enabled;
  $("pfPushKey").value = "";
  $("pfPushKey").placeholder = pp.serverchan_key ? ("已保存 Key：" + maskKey(pp.serverchan_key) + "（留空保持不变）") : "SCTxxxxxxxxxxxxxxxx";
  $("pfPushNotices").checked = pp.notices !== false;
  $("pfPushOpps").checked = pp.opps !== false;
  $("pfPushGov").checked = pp.gov_web !== false;
  $("pfPushGovStrict").checked = pp.gov_strict_numbers !== false;
  $("pfPushGovNoSsb").checked = pp.gov_no_ssb !== false;
  $("pfPushGovDays").value = (pp.gov_max_age_days === undefined ? 30 : pp.gov_max_age_days);
  $("pfActiveSummary").innerHTML = "<b>当前已保存生效的偏好：</b>" + esc(prefSummaryText(pref)) +
    (pp.enabled ? (" ｜ 个人推送已开启（" + (isCloudMode() ? "云端模式，后台按此偏好推送" : "本机模式未上传云端，后台读不到！") + "）") : "");
  const cache = s.commute_cache || {};
  const amN = Object.keys(activeDriveMap(cache, "am")).length, pmN = Object.keys(activeDriveMap(cache, "pm")).length, flN = Object.keys(activeDriveMap(cache, "flat")).length;
  const amM = cache.meta_am || {}, pmM = cache.meta_pm || {}, flM = cache.meta_flat || {};
  $("amapMask").innerHTML = (s.amap_web_key ? ('已保存个人 Key：<b>' + esc(maskKey(s.amap_web_key)) + '</b>，存在 ' + (isCloudMode() ? '云账号 settings 表' : '当前浏览器 localStorage') + '。') : '未配置个人高德 Key，当前用页面预估/直线粗排。') +
    ' 已缓存算路：早高峰 ' + amN + ' 个' + (commuteRecordTime(amM) ? '（算于 ' + esc(commuteRecordTime(amM)) + '）' : '') +
      '、晚高峰 ' + pmN + ' 个' + (commuteRecordTime(pmM) ? '（算于 ' + esc(commuteRecordTime(pmM)) + '）' : '') +
      '、平峰 ' + flN + ' 个' + (commuteRecordTime(flM) ? '（算于 ' + esc(commuteRecordTime(flM)) + '）' : '') + '。';
  const ownYears = state.customBuildYears || [];
  $("tableBuildYears").innerHTML = ownYears.length ? ownYears.map(function (b) {
    return '<div class="kv"><span>' + esc(b.project_name || "未命名") + '</span><span><b>' + (b.built_year || "—") + '</b> 年' +
      (b.built_year ? ("（约 " + Math.max(0, new Date().getFullYear() - Number(b.built_year)) + ' 年房龄）') : '') +
      '<br><span class="note">' + esc(b.publish_date || "") + (b.source_url || b.url ? ' · <a href="' + esc(b.source_url || b.url) + '" target="_blank" rel="noopener">来源</a>' : '') + '</span>' +
      ' <button type="button" class="warn-btn" data-act="del-year" data-id="' + esc(String(b.id || "")) + '" style="float:right;padding:2px 8px">删除</button></span></div>';
  }).join("") + '<div class="note">个人已核实 ' + ownYears.length + ' 条；另有公共核实基线 ' + ((state.baselineBuildYears || []).length) + ' 条参与房龄计算。</div>' : '<div class="note">你暂未添加个人房龄核实记录（公共基线 ' + ((state.baselineBuildYears || []).length) + ' 条自动参与计算）。</div>';
  const meta = state.snapMeta || s.base_data_meta || {};
  const ex = state.extras || {};
  const pdCount = (ex.pd_projects || []).length;
  const ssbCnt = meta.ssb_projects != null ? meta.ssb_projects : Math.max(0, Object.keys(state.projects).length - pdCount);
  const statusText = ex.ssb_status_label || meta.ssb_status_label || clientSsbLabel(ex.ssb_status);
  const storeDesc = isCloudMode()
    ? '<b>云账号模式（Supabase）</b>：档案与偏好存 profiles（含个人推送 push 配置），Key 与通勤缓存存 settings、房龄存 build_years，均由数据库 RLS 行级安全策略按登录用户隔离。'
    : '<b>本机模式（未登录）</b>：档案/偏好/Key/房龄仅存当前浏览器 localStorage，不调用云库；换设备可用下方「导出/导入备份」。所有页面筛选即时按偏好生效。';
  $("dataSourceNote").innerHTML =
    storeDesc + '<br>当前数据：<b>' + esc(state.snapCur) + '</b>（随申办项目 <b>' + ssbCnt + '</b> / 明珠在线 ' + pdCount + ' / 户型 ' + (meta.door_types || state.evaluated.length) +
    '，本地图片 ' + (state.photoSet ? state.photoSet.size : (meta.photos || 0)) + ' 张），上一轮对比快照 <b>' + esc(state.snapPrev || "无") + '</b>。' +
    (meta.refresh_label ? '<br>本轮刷新说明：' + esc(meta.refresh_label) + '（新拉 ' + (meta.refreshed_count != null ? meta.refreshed_count : "—") + ' 个、复用缓存 ' + (meta.from_cache != null ? meta.from_cache : "—") + ' 个，明细拉取时间逐卡片标注）。' : '') +
    '<br>来源：随申办保租房接口同源字段 + 首页内联详情 + 明珠在线运营机构项目 + 70 天趋势 + 实况评论 + 供应预告；采集端服务器随申办 Cookie 状态（仅影响后台定时采集，与你浏览器打开详情页无关）：<b>' + esc(statusText) + '</b>。' +
    '<br>字段含义：rentFlatNum=可租套数、turnPersonNum=轮候人数、onlineFlatNum=在线套数、totalFlatNum=总套数、areaLow/High=面积区间、rentLow/High=月租区间（均按户型套型原文，非单套）。' +
    (ex.ssb_status && ex.ssb_status !== "ok" ? '<br><span class="err">提示：若随申办 Cookie 失效或触及查询上限，原生可租/轮候环比与预告会走降级路径；请由站点维护者在 GitHub 仓库 Settings → Secrets and variables → Actions 更新 SSB_COOKIE（密码与 Cookie 绝不写进代码或前端）。</span>' : '');
}

function switchTab(t) {
  state.tab = t;
  document.querySelectorAll(".tabs button").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-tab") === t); });
  ["rec", "search", "changes", "launch", "settings"].forEach(function (k) { $("tab-" + k).classList.toggle("hidden", k !== t); });
  if (t === "search") renderSearch();
  if (t === "changes") renderChanges();
  if (t === "launch") renderLaunch();
  window.scrollTo(0, 0);
}

function renderAll() {
  if (!state.profile) return;
  renderRec();
  if (state.tab === "search") renderSearch();
  if (state.tab === "changes") renderChanges();
  renderLaunch();
  renderSettings();
}

/* ---------- 详情弹窗 ---------- */
function openPdDetail(pid) {
  const p = state.pdMap[String(pid)] || {};
  const idx = state.photoIndex[String(pid)] || {};
  const fids = localPhotos(idx.pdphotos || []);
  const cmts = state.commentMap[p.cmt_key || ("pd:" + pid)] || [];
  const mapUrl = (p.lon != null && p.lat != null)
    ? ("https://uri.amap.com/marker?position=" + p.lon + "," + p.lat + "&name=" + encodeURIComponent(p.name || "") + "&coordinate=gaode&callnative=0") : "";
  const gal = fids.length ? '<h3>项目图片 <span class="note">（' + fids.length + ' 张 · 点击放大翻看）</span></h3><div class="gallery">' +
    fids.map(function (fid, i) {
      const url = photoSrc(fid);
      return '<img class="gal-img" loading="lazy" src="' + esc(url) + '" data-act="zoom" data-src="' + esc(url) +
        '" data-gallery="' + esc(fids.map(photoSrc).join(",")) + '" data-idx="' + i + '" alt="项目图片">';
    }).join("") + "</div>" : '<h3>项目图片</h3><div class="note">暂无已抓取图片</div>';
  const html =
    '<button class="modal-close" type="button" data-act="close-detail">×</button>' +
    '<h2>' + esc(p.name || "未标注") + ' <span class="badge ' + (p.status === "待供应" ? "warn" : (p.status === "在建" ? "info" : "ok")) + '">' + esc(p.status || "运营") + '</span>' +
    (p.kz ? ' <span class="badge solid">' + esc(p.kz) + "</span>" : "") + "</h2>" +
    '<div class="note">明珠在线（运营机构）· ' + esc(p.plate || p.district || "") + (p.metro ? " · " + esc(p.metro) : "") +
    (p.metro_distance_m ? "（约 " + p.metro_distance_m + "m）" : "") + "</div>" +
    '<div class="item-actions" style="margin-top:8px">' +
      (p.tel ? '<a class="btn primary" href="tel:' + esc(telDigits(p.tel)) + '">打电话 ' + esc(p.tel) + "</a>" : "") +
      '<a class="btn" href="https://lease.tfworks.cn/" target="_blank" rel="noopener">去房源报表看</a>' +
      (mapUrl ? '<a class="btn" href="' + esc(mapUrl) + '" target="_blank" rel="noopener">高德导航</a>' : "") +
    "</div>" +
    '<h3>关键信息</h3><div class="kv">' +
      "<span>地址</span><span>" + esc(p.addr || "未标注") + "</span>" +
      "<span>租金（分年）</span><span>" + esc(p.rent_raw || "未公布") + "</span>" +
      "<span>户型与套数</span><span>" + esc(p.layout || "未标注") + "</span>" +
      "<span>计划供应</span><span>" + esc(p.supply || "未公布") + "</span>" +
      "<span>发布日期</span><span>" + esc(p.publish || "未标注") + "</span>" +
      (p.former_names ? "<span>曾用名</span><span>" + esc(p.former_names) + "</span>" : "") +
    "</div>" + gal +
    '<h3>实况评论</h3>' +
    (cmts.length ? cmts.map(function (c) {
      return '<div class="cmt-item"><span class="note">' + esc(c.time || "") + " · " + esc(c.author || "") + "</span><div>" + esc(c.text || "") + "</div></div>";
    }).join("") : '<div class="note">暂无评论。</div>');
  $("detailPanel").innerHTML = html;
  $("detailMask").classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function latestAddrCommute(cache, pid) {
  let best = null, bestBucket = "";
  ["am", "pm", "flat"].forEach(function (b) {
    const map = cache["addr_drive_" + b] || {};
    const rec = map[pid];
    if (rec && (!best || commuteRecordTime(rec) > commuteRecordTime(best))) {
      best = rec;
      bestBucket = b;
    }
  });
  return best ? { bucket: bestBucket, rec: best } : null;
}
function addrCommuteResultHtml(pid, pj) {
  const addrs = splitProjectAddresses(pj.projectLocation || "", pj.projectDistrict || "");
  if (addrs.length < 2) return "";
  const cache = (state.settings && state.settings.commute_cache) || {};
  const hit = latestAddrCommute(cache, pid);
  if (!hit) {
    return '<div class="note">尚未逐地址计算。点击下方按钮后，会逐个地理编码并按高德请求当时的实时路况计算；不会预测未来某个工作日的早高峰。</div>';
  }
  const rec = hit.rec;
  const items = Array.isArray(rec.items) ? rec.items : [];
  const mins = items.map(function (x) { return Number(x && x.min); }).filter(function (n) { return !isNaN(n) && n > 0; });
  const summary = mins.length
    ? "成功 " + mins.length + "/" + items.length + " 个；最快约 <b>" + Math.min.apply(null, mins) + "</b> 分钟，最慢约 <b>" + Math.max.apply(null, mins) + "</b> 分钟。"
    : "本轮未取得有效驾车结果。";
  const rows = items.map(function (it) {
    const val = it && !it.fail && it.min != null
      ? "<b>" + esc(it.min) + " 分钟</b> / " + esc(it.km == null ? "?" : it.km) + " km"
      : '<span class="note">未算成（可稍后重试）</span>';
    return "<span>" + esc(it.addr || "") + '</span><span>' + val + "</span>";
  }).join("");
  return '<div class="note" style="margin-bottom:6px">计算时间：' + esc(commuteRecordTime(rec) || "未记录") +
    "（" + esc(bucketLabel(rec.rush || hit.bucket)) + "请求当时路况）。" + summary + "</div>" +
    '<div class="kv addr-commute-grid" style="max-height:280px;overflow:auto;padding-right:4px">' + rows + "</div>";
}
function addrCommuteBlock(pid, pj) {
  const addrs = splitProjectAddresses(pj.projectLocation || "", pj.projectDistrict || "");
  if (addrs.length < 2) return "";
  return "<h3>分地址通勤核算</h3>" +
    '<div class="note">该项目由 <b>' + addrs.length + '</b> 个分散地址聚合，主卡片通勤只对应随申办登记的代表坐标，不能代表所有门牌。以下按具体地址逐个计算；在管家确认实际房源门牌前，仅供板块间比较。</div>' +
    '<div id="addrCommuteBox">' + addrCommuteResultHtml(pid, pj) + "</div>" +
    '<div class="item-actions" style="margin-top:8px">' +
      '<button type="button" class="primary" data-act="calc-addr-commute" data-pid="' + esc(pid) + '">按当前实时路况逐地址重算</button>' +
    "</div>";
}
async function calcAddressCommute(pid, btn) {
  const key = state.settings && state.settings.amap_web_key;
  if (!key) { msg("未配置高德 Web服务 Key，无法逐地址算路。", true); return; }
  const pj = state.projects[pid];
  if (!pj) return;
  const workplace = String((state.profile && state.profile.workplace) || "").trim();
  if (!workplace) { alert("请先在偏好设置中填写工作地。"); return; }
  const oldText = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "正在逐地址地理编码/算路…"; }
  try {
    const cache = deepMerge(defaultCommuteCache(), state.settings.commute_cache || {});
    let destLoc = cache.dest && cache.dest.name === workplace ? cache.dest.loc : "";
    if (!destLoc) {
      let j = await amapCall("v3/geocode/geo", { address: workplace, city: "上海" }, key);
      let gl = j.geocodes || [];
      if (!gl.length) {
        j = await amapCall("v3/place/text", { keywords: workplace, city: "上海", citylimit: "true", offset: "1" }, key);
        const pois = j.pois || [];
        if (pois.length && pois[0].location) destLoc = pois[0].location;
      } else {
        destLoc = gl[0].location;
      }
      if (!destLoc) throw new Error("定位不到工作地，请写得更具体（带区名/路名）");
      cache.dest = { name: workplace, loc: destLoc };
      clearCommuteRouteCaches(cache);
    }
    const addrs = splitProjectAddresses(pj.projectLocation || "", pj.projectDistrict || "");
    if (addrs.length < 2) return;
    const geoAll = cache.addr_geo || {};
    const geoMap = geoAll[pid] || {};
    for (let i = 0; i < addrs.length; i++) {
      const full = addrs[i].full;
      if (!geoMap[full] || (!geoMap[full].loc && !geoMap[full].fail)) {
        try {
          const gj = await amapCall("v3/geocode/geo", { address: full, city: "上海" }, key);
          const g = (gj.geocodes || [])[0];
          if (g && g.location) geoMap[full] = { loc: g.location, date: todayStr(), at: hmNow() };
          else geoMap[full] = { fail: true, date: todayStr(), at: hmNow() };
        } catch (e) {
          if (String(e.message).indexOf("配额") >= 0) throw e;
          geoMap[full] = { fail: true, date: todayStr(), at: hmNow() };
        }
      }
    }
    geoAll[pid] = geoMap;
    cache.addr_geo = geoAll;
    const itemMap = {};
    const entries = [];
    addrs.forEach(function (a) {
      itemMap[a.full] = { addr: a.full, km: null, min: null, fail: true };
      if (geoMap[a.full] && geoMap[a.full].loc) entries.push({ full: a.full, loc: geoMap[a.full].loc });
    });
    for (let i = 0; i < entries.length; i += 90) {
      const chunk = entries.slice(i, i + 90);
      const origins = chunk.map(function (e) { return e.loc; }).join("|");
      const j = await amapCall("v3/distance", { origins: origins, destination: destLoc, type: "1" }, key);
      (j.results || []).forEach(function (r) {
        const idx = Number(r.origin_id) - 1;
        if (idx >= 0 && idx < chunk.length && r.distance && r.duration) {
          const it = itemMap[chunk[idx].full];
          it.km = Math.round(Number(r.distance) / 100) / 10;
          it.min = Math.round(Number(r.duration) / 60);
          it.fail = false;
        }
      });
    }
    const okCount = addrs.filter(function (a) { return !itemMap[a.full].fail; }).length;
    const pk = periodKeyNow();
    const rec = {
      date: todayStr(), at: hmNow(), rush: pk, dest: destLoc,
      total: addrs.length, ok: okCount,
      items: addrs.map(function (a) { return itemMap[a.full]; })
    };
    cache["addr_drive_" + pk] = cache["addr_drive_" + pk] || {};
    cache["addr_drive_" + pk][pid] = rec;
    const saveErr = await saveSettingsPatch({ commute_cache: cache, commute_stale: false });
    if (saveErr) throw saveErr;
    const box = $("addrCommuteBox");
    if (box) box.innerHTML = addrCommuteResultHtml(pid, pj);
    msg("分地址通勤已按当前实时路况计算 " + okCount + "/" + addrs.length + " 个。", false);
  } catch (e) {
    msg("分地址算路失败：" + (e && e.message ? e.message : e), true);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = oldText; }
  }
}

function openDetail(pid, key, nameHint) {
  state.detail = { pid: pid, key: key || null };
  if (state.pdMap[String(pid)]) { openPdDetail(pid); return; }
  const pj = state.projects[pid] || {};
  const rows = state.evaluated.filter(function (x) { return x.pid === pid; });
  const current = rows.find(function (x) { return x.key === key; }) || rows[0];
  const name = pj.projectName || (current && current.project) || nameHint || "未标注";
  const lon = pj.lon !== undefined ? numOrNull(pj.lon) : numOrNull(pj.locationX);
  const lat = pj.lat !== undefined ? numOrNull(pj.lat) : numOrNull(pj.locationY);
  const mapUrl = (lon !== null && lat !== null) ? ("https://uri.amap.com/marker?position=" + lon + "," + lat + "&name=" + encodeURIComponent(name) + "&coordinate=gaode&callnative=0") : "";
  const tel = pj.projectTel || pj.districtTel || "";
  const srcUrl = (current && current.sourceUrl) || ("https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-info?projectId=" + pid + "&supplyWay=2&isQingnian=0");
  const w = pj.windows || {};
  const winRows = [];
  if (w.supplyStart || w.supplyEnd) winRows.push("集中供应：" + esc((w.supplyStart || "?").slice(0, 16)) + " ～ " + esc((w.supplyEnd || "?").slice(0, 16)));
  if (w.acceptStart || w.acceptEnd) winRows.push("集中受理：" + esc((w.acceptStart || "?").slice(0, 16)) + " ～ " + esc((w.acceptEnd || "?").slice(0, 16)));
  const dtRows = rows.slice().sort(function (a, b) { return (b.avail || 0) - (a.avail || 0) || a.tierRank - b.tierRank; }).map(function (x) {
    return '<div class="dt-row' + (current && x.key === current.key ? " cur" : "") + '">' +
      '<span class="dt-name">' + esc(x.layout) + '</span>' +
      '<span>面积 ' + esc(areaTxt(x)) + '</span>' +
      '<span>月租 ' + esc(rentTxt(x)) + '</span>' +
      '<span>可租 <b style="color:' + (x.avail > 0 ? '#3ecf8e' : '#93a4b5') + '">' + (x.avail === null ? "—" : x.avail) + '</b> 套</span>' +
      '<span>轮候 ' + (x.wait === null ? "—" : x.wait) + ' 人</span>' +
      '<span>在线 ' + (x.online === null ? "—" : x.online) + ' 套</span>' +
      '<span>总 ' + (x.total === null ? "—" : x.total) + ' 套</span>' +
      (x.photo ? '<img class="tbl-photo" loading="lazy" src="' + esc(x.photo) + '" data-act="zoom" data-src="' + esc(x.photo) + '" alt="户型图">' : '<span class="note">无图</span>') +
      '</div>';
  }).join("");
  const facs = pj.facilities || {};
  const facHtml = FAC_ORDER.map(function (k) {
    const has = !!facs[k];
    return '<span class="fac ' + (has ? "yes" : "no") + '">' + (has ? "✓ " : "— ") + esc(k) + '</span>';
  }).join("");
  const byRec = findBuildYear(pid, name);
  const yearBlock = byRec
    ? '<div>已核实：<b>' + esc(byRec.built_year) + ' 年</b>（房龄 ' + (new Date().getFullYear() - Number(byRec.built_year)) + ' 年）' + (byRec.source_url ? ' · <a href="' + esc(byRec.source_url) + '" target="_blank" rel="noopener">来源</a>' : "") + ' · ' + esc(byRec.source_date || "") + '</div>'
    : '<div class="note">建成/交付年份未核实（按线索放行，标注为未核实）</div>';
  const cur = current || {};
  const pidIdx = (state.photoIndex || {})[pid] || {};
  const curPlan = current ? (current.planIds || []) : [];
  const curImg = current ? (current.imageIds || []) : [];
  const otherImg = (pidIdx.images || []).filter(function (f) { return curImg.indexOf(f) < 0 && curPlan.indexOf(f) < 0; }).slice(0, 8);
  const galAll = [].concat(curPlan, curImg, otherImg);
  function galGroup(label, ids, offset) {
    if (!ids || !ids.length) return "";
    return '<div class="gal-title">' + esc(label) + ' <span class="note">' + ids.length + ' 张</span></div><div class="gallery">' +
      ids.map(function (fid, i) {
        const url = photoSrc(fid);
        return '<img class="gal-img" loading="lazy" src="' + esc(url) + '" alt="' + esc(label) + '" data-act="zoom" data-src="' + esc(url) + '" data-gallery="' + esc(galAll.join(",")) + '" data-idx="' + (offset + i) + '">';
      }).join("") + '</div>';
  }
  const galleryHtml = galAll.length
    ? '<h3>现场图片 <span class="note">（随申办同源 · 点击可放大翻看）</span></h3>' +
      galGroup("户型图", curPlan, 0) +
      galGroup("实景照片", curImg, curPlan.length) +
      galGroup("本项目其他户型实景", otherImg, curPlan.length + curImg.length)
    : '<h3>现场图片</h3><div class="note">该项目暂无已抓取的图片</div>';
  const dCur = ((state.rawDt || []).find(function (r) { return current && r.item_key === current.key; }) || {}).detail_json || {};
  const subFields = [
    ["在线面积 / 租金", rangeTxt(dCur.onlineAreaLow, dCur.onlineAreaHigh, "㎡") + " · " + rangeTxt(dCur.onlineRentLow, dCur.onlineRentHigh, "元")],
    ["线下面积 / 租金", rangeTxt(dCur.offlineAreaLow, dCur.offlineAreaHigh, "㎡") + " · " + rangeTxt(dCur.offlineRentLow, dCur.offlineRentHigh, "元") + "（" + (dCur.offlineFlatNum == null ? "—" : dCur.offlineFlatNum) + " 套）"],
    ["户型代码 / 可租备注", esc(dCur.doorTypeCode || "—") + " / " + esc(dCur.rentFlatNote == null ? "—" : ("代码 " + dCur.rentFlatNote))]
  ];
  const subBlock = '<h3>当前户型细分字段</h3><div class="kv">' + subFields.map(function (r) {
    return "<span>" + r[0] + "</span><span>" + r[1] + "</span>";
  }).join("") + "</div>";
  const cmts = state.commentMap[pj.cmt_key || ("ssb:" + pid)] || [];
  const cmtBlock = '<h3>实况评论</h3>' + (cmts.length ? cmts.map(function (c) {
    return '<div class="cmt-item"><span class="note">' + esc(c.time || "") + " · " + esc(c.author || "") + "</span><div>" + esc(c.text || "") + "</div></div>";
  }).join("") : '<div class="note">暂无评论。</div>');
  const html =
    '<button class="modal-close" type="button" data-act="close-detail">×</button>' +
    '<h2>' + esc(name) + ' ' + (cur.status ? tierBadge(cur) : "") + ' ' + (cur.avail !== undefined ? availBadge(cur) : "") + '</h2>' +
    '<div class="note">' + esc(pj.projectDistrict || "") + ' · ' + esc(pj.projectLocation || "") + (pj.metro_line ? ' · 地铁 ' + esc(pj.metro_line) : "") + (pj.station ? " " + esc(pj.station) : "") +
      (pj.metro_distance_m ? "（步行约 " + pj.metro_distance_m + "m）" : "") +
      (pj.src === "随申办" ? "" : ' · <span class="badge">' + esc(pj.src || "") + "</span>") + '</div>' +
    '<div class="item-actions" style="margin-top:8px">' +
      (tel ? '<a class="btn primary" href="tel:' + esc(telDigits(tel)) + '">打电话 ' + esc(tel) + '</a>' : "") +
      '<a class="btn primary" href="' + esc(ssbOpenUrl(srcUrl)) + '" target="_blank" rel="noopener">随申办查看/申请</a>' +
      (mapUrl ? '<a class="btn" href="' + esc(mapUrl) + '" target="_blank" rel="noopener">高德导航</a>' : "") +
    '</div>' +
    '<div class="note" style="margin-top:4px">随申办详情需本人登录（Cookie 不跨浏览器共享，未登录直接开旧链接会显示空白页）。点上方按钮进官方入口，用「随申办」App 扫码或账号密码登录后会自动跳回该项目（若刚登录完落到空白页，回本页再点一次即可直达）。</div>' +
    '<h3>关键信息</h3>' +
    '<div class="kv">' +
      '<span>地址</span><span>' + esc(pj.projectLocation || "未标注") + '</span>' +
      '<span>项目电话</span><span>' + (tel ? esc(tel) : "未标注") + (pj.districtTel && pj.districtTel !== tel ? " ｜ 区受理 " + esc(pj.districtTel) : "") + '</span>' +
      '<span>通勤</span><span>' + (cur.tier ? (esc(cur.tier) + " ｜ " + commuteTxt(cur)) : "—") + '</span>' +
      '<span>房龄</span><span>' + yearBlock + '</span>' +
      (winRows.length ? '<span>供应/受理窗口</span><span>' + winRows.join("<br>") + '</span>' : '<span>供应/受理窗口</span><span>未标注（以随申办实时为准）</span>') +
      '<span>明细拉取时间</span><span>' + esc(cur.liveAt || dCur.live_at || pj.live_at || "—") + '（当前户型余量/轮候的实际上次拉取时间；项目页信息更新于 ' + esc(pj.live_at || "—") + '）</span>' +
    '</div>' +
    addrCommuteBlock(pid, pj) +
    galleryHtml +
    '<h3>全部户型与实时余量</h3>' + dtRows +
    '<h3>配套设施</h3><div class="fac-grid">' + facHtml + '</div>' +
    (pj.projectIntroduction ? '<h3>项目介绍</h3><pre>' + esc(pj.projectIntroduction) + '</pre>' : '') +
    (!pj.projectIntroduction && !pj.distributionRule && !pj.projectAccessConditions && !state.textsLoaded ? '<div class="note" style="margin-top:10px">项目介绍与配租规则正在后台加载，完成后自动显示（不影响上方户型与余量浏览）…</div>' : '') +
    ((pj.distributionRule || pj.projectAccessConditions) ? '<details class="fold"><summary>配租规则 / 准入条件（原文）</summary>' +
      (pj.distributionRule ? '<div class="note">配租与退出规则</div><pre>' + esc(pj.distributionRule) + '</pre>' : '') +
      (pj.projectAccessConditions && pj.projectAccessConditions !== pj.distributionRule ? '<div class="note">准入条件</div><pre>' + esc(pj.projectAccessConditions) + '</pre>' : '') +
      '</details>' : '') +
    '<h3>标记建成/交付年份</h3>' +
    '<div class="mini-form">' +
      '<input id="inlineYear" type="number" placeholder="年份 如 2023" value="' + (byRec ? esc(byRec.built_year) : "") + '">' +
      '<input id="inlineUrl" placeholder="官方来源 URL（必填）" value="' + (byRec ? esc(byRec.source_url || "") : "") + '">' +
      '<input id="inlineDate" placeholder="发布日期 YYYY-MM-DD" value="' + (byRec ? esc(byRec.source_date || "") : "") + '">' +
      '<button type="button" class="primary" data-act="save-year" data-project="' + esc(name) + '" data-pid="' + esc(pid) + '">保存年份</button>' +
    '</div>' +
    subBlock + cmtBlock +
    '<p class="note" style="margin-top:10px">临门一脚：先在随申办「我要租房」完成资格预审；点「立即办理」后须在 3 小时内提交材料，超时视为放弃。保租房与现承租市筹是两套体系，但同一时间只能实际承租一处。</p>';

  $("detailPanel").innerHTML = html;
  $("detailMask").classList.remove("hidden");
  document.body.style.overflow = "hidden";
}
function closeDetail() {
  $("detailMask").classList.add("hidden");
  document.body.style.overflow = "";
}
function renderLightbox() {
  const list = state.lightboxList || [];
  if (!list.length) return;
  $("lightboxImg").src = list[state.lightboxIdx];
  $("lbCap").textContent = (state.lightboxIdx + 1) + " / " + list.length;
  $("lbPrev").style.display = list.length > 1 ? "" : "none";
  $("lbNext").style.display = list.length > 1 ? "" : "none";
}
function zoom(src, fids, idx) {
  state.lightboxList = (fids && fids.length) ? fids.map(function (u) { return /^https?:\/\//i.test(String(u)) ? u : photoSrc(u); }) : [src];
  state.lightboxIdx = Math.max(0, Math.min(Number(idx) || 0, state.lightboxList.length - 1));
  renderLightbox();
  $("lightbox").classList.remove("hidden");
}
function stepLightbox(d) {
  const n = (state.lightboxList || []).length;
  if (n < 2) return;
  state.lightboxIdx = (state.lightboxIdx + d + n) % n;
  renderLightbox();
}

/* ---------- 事件 ---------- */
function downloadCsv(rows) {
  const cols = ["project", "district", "layout", "bclass", "areaLow", "areaHigh", "rentLow", "rentHigh", "avail", "wait", "online", "total", "diffLow", "tier", "driveMin", "driveKm", "straightKm", "builtYear", "age", "tel", "address"];
  const head = ["项目", "区", "户型", "房型", "面积下限㎡", "面积上限㎡", "月租下限", "月租上限", "可租套数", "轮候人数", "在线套数", "总套数", "较现住差额(起)", "通勤", "驾车分钟", "驾车km", "直线km", "建成年份", "房龄", "电话", "地址"];
  const csv = [head.join(",")].concat(rows.map(function (r) {
    return cols.map(function (c) { return '"' + String(r[c] == null ? "" : r[c]).replace(/"/g, '""') + '"'; }).join(",");
  })).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" }));
  a.download = "换房作战台_" + todayStr() + ".csv";
  a.click();
}

function syncSearchInputsToPref() {
  if (!$("sMinArea") || !$("sMaxRent")) return;
  const pref = getUserPref();
  const g = pref.gate_toggles || {};
  $("sMinArea").value = (g.area && Number(pref.min_area) > 0) ? String(pref.min_area) : "";
  $("sMaxRent").value = (g.rent && rentCapFor("二房", pref)) ? String(rentCapFor("二房", pref)) : "";
}

function bindEvents() {
  $("tabPwd").onclick = function () { setLoginMode("pwd"); };
  $("tabEmail").onclick = function () { setLoginMode("email"); };
  $("pwdEmail").oninput = function () { $("loginErr").textContent = ""; };
  $("pwdPass").oninput = function () { $("loginErr").textContent = ""; };
  $("pwdPass").onkeydown = function (ev) { if (ev && ev.key === "Enter") doPasswordAuth("login"); };
  $("emailInput").oninput = function () { $("loginErr").textContent = ""; };
  $("btnPwdLogin").onclick = function () { doPasswordAuth("login"); };
  $("btnPwdSignup").onclick = function () { doPasswordAuth("signup"); };
  $("sendEmail").onclick = sendOtpCode;
  $("submitOtp").onclick = submitOtp;
  $("btnLogin").onclick = function () { $("loginErr").textContent = ""; showLogin(); };
  $("btnCloseLogin").onclick = function () { closeLoginModal(); };
  $("btnLogout").onclick = async function () {
    try {
      if (state.session && state.session.access_token) {
        await sbFetch("/auth/v1/logout", { method: "POST", token: state.session.access_token, timeoutMs: 6000 });
      }
    } catch (e) { /* 网络失败也清理本地会话 */ }
    clearSbSession();
    state.session = null; state.mode = "local"; state.userId = ""; state.userLabel = "";
    loadAnonLocalState(); rebuildBuildYears(); syncAmapDest();
    evaluateAll(); computeChanges(); renderAll(); renderAuthUI();
    msg("已退出云账号并清除本机保存的登录令牌，已切回本机模式（本机数据独立保存，不会带出云端账号隐私）。", false);
  };
  $("btnReload").onclick = async function () {
    const btn = this;
    if (btn.disabled) return;
    btn.disabled = true; const oldTxt = btn.textContent; btn.textContent = "加载中…";
    try { await loadAll({ refreshCloud: true }); }
    catch (e) { /* loadAll 已 msg */ }
    finally { btn.disabled = false; btn.textContent = oldTxt; }
  };

  document.querySelectorAll(".tabs button").forEach(function (b) {
    b.onclick = function () { switchTab(b.getAttribute("data-tab")); };
  });
  document.querySelectorAll("#recSeg button").forEach(function (b) {
    b.onclick = function () { state.recMode = b.getAttribute("data-rec"); renderRec(); };
  });
  $("recSort").onchange = function () { state.recSort = this.value; renderRec(); };
  $("commuteMetricSel").onchange = function () { setCommuteView({ metric: this.value }); };
  $("commuteBucketSel").onchange = function () { setCommuteView({ bucket: this.value }); };

  ["sQ", "sDistrict", "sBed", "sMinArea", "sAreaRule", "sMaxRent", "sAvail", "sSort"].forEach(function (id) {
    $(id).oninput = renderSearch; $(id).onchange = renderSearch;
  });
  $("sReset").onclick = function () {
    $("sQ").value = ""; $("sDistrict").value = ""; $("sBed").value = "";
    syncSearchInputsToPref(); $("sAreaRule").value = "low";
    $("sAvail").checked = false; $("sSort").value = "smart";
    renderSearch();
  };
  $("sExport").onclick = function () { downloadCsv(filteredSearch()); };
  $("chgCompare").onchange = function () {
    state.chgCompareMode = this.value === "day" ? "day" : "prev";
    computeChanges(); renderChanges();
  };
  $("chgFocus").onchange = renderChanges;
  $("chgAvailOnly").onchange = renderChanges;
  $("lQ").oninput = renderNotices;
  $("lOnlyNew").onchange = renderNotices;
  $("lRecent7").onchange = renderNotices;
  if ($("lHideLadder")) $("lHideLadder").onchange = renderNotices;
  $("lNoExclude").onchange = renderNotices;
  if ($("wsOnlyFit")) $("wsOnlyFit").onchange = renderWebSources;
  document.addEventListener("click", function (ev) {
    const t = ev.target;
    if (!t || !t.getAttribute) return;
    if (t.getAttribute("data-ws-go-settings") || t.getAttribute("data-act") === "go-settings") switchTab("tab-settings");
  });
  (function () {
    const settingsSection = document.querySelector('#tab-settings');
    if (settingsSection) {
      settingsSection.addEventListener("input", function (ev) {
        const el = ev.target;
        if (el && el.id && el.id.indexOf("pf") === 0) previewActivePrefSummary();
      });
      settingsSection.addEventListener("change", function (ev) {
        const el = ev.target;
        if (el && ((el.getAttribute("name") && (el.getAttribute("name").indexOf("pf") === 0)) || el.id.indexOf("pf") === 0)) previewActivePrefSummary();
      });
    }
  })();
  $("lReset").onclick = function () { $("lQ").value = ""; $("lOnlyNew").checked = true; $("lRecent7").checked = false; if ($("lHideLadder")) $("lHideLadder").checked = !!getUserPref().hide_ladder_price; $("lNoExclude").checked = true; renderNotices(); };
  const lMetric = $("lCommuteMetric"), lBucket = $("lCommuteBucket");
  if (lMetric) lMetric.onchange = function () { setCommuteView({ metric: this.value }); };
  if (lBucket) lBucket.onchange = function () { setCommuteView({ bucket: this.value }); };

  // 档案切换与新增：云端写云表 / 本机写 localStorage（统一用字符串 id 比较，兼容本机字符串 ID）
  $("btnActivateProfile").onclick = async function () {
    const rawId = String($("profileSelect").value || "");
    const target = state.profiles.find(function (p) { return String(p.id) === rawId; });
    if (!target) return;
    if (isCloudMode()) {
      try {
        for (const x of state.profiles) {
          if (x.is_active && String(x.id) !== rawId) {
            await sbUpdate("profiles", x.id, { is_active: false });
          }
        }
        const rows = await sbUpdate("profiles", target.id, { is_active: true });
        state.profiles.forEach(function (p) { p.is_active = String(p.id) === rawId; });
        if (Array.isArray(rows) && rows[0]) Object.assign(target, normalizeProfileRow(rows[0]));
      } catch (e) {
        msg("切换失败：" + e.message, true); return;
      }
    } else {
      state.profiles.forEach(function (p) { p.is_active = String(p.id) === rawId; });
      saveAnonProfiles();
    }
    state.profile = normalizeProfileRow(target);
    syncSearchInputsToPref();
    if ($("lHideLadder")) $("lHideLadder").checked = !!getUserPref().hide_ladder_price;
    evaluateAll(); computeChanges(); renderAll();
    msg("已切换档案「" + target.name + "」。" + (isCloudMode() ? "（已同步云端）" : "（已存本机）"), false);
  };
  $("btnNewProfile").onclick = async function () {
    const cur = state.profile || defaultAnonProfile();
    const payload = {
      name: "新档案 " + todayStr(), is_active: true,
      workplace: cur.workplace || "",
      current_rent: cur.current_rent != null ? cur.current_rent : null,
      current_area: cur.current_area != null ? cur.current_area : null,
      family: cur.family || {},
      preferences: normalizePreferences(cur.preferences || {})
    };
    if (isCloudMode()) {
      try {
        for (const x of state.profiles) {
          if (x.is_active) {
            await sbUpdate("profiles", x.id, { is_active: false });
          }
        }
        const rows = await sbInsert("profiles", payload);
        const created = (Array.isArray(rows) && rows[0]) || null;
        state.profiles.forEach(function (p) { p.is_active = false; });
        if (created) {
          const np = normalizeProfileRow(created);
          state.profiles.push(np); state.profile = np;
        } else {
          const fresh = await fetchCloudRows("profiles", "created_at", true);
          state.profiles = fresh.map(normalizeProfileRow);
          state.profile = state.profiles.find(function (p) { return p.is_active; }) || state.profiles[state.profiles.length - 1];
        }
      } catch (e) { msg("新增档案失败：" + e.message, true); return; }
    } else {
      const np = Object.assign({ id: "loc_" + Date.now() }, payload, { preferences: deepMerge(DEFAULT_PREFERENCES, payload.preferences) });
      state.profiles.forEach(function (p) { p.is_active = false; });
      state.profiles.push(np); state.profile = np;
      saveAnonProfiles();
    }
    syncSearchInputsToPref();
    evaluateAll(); computeChanges(); renderAll();
    msg("已新增并切换档案（复制当前偏好为起点），改好后点保存。", false);
  };
  function readPrefForm() {
    const t1 = Number($("pfTier1").value || 0), t2 = Number($("pfTier2").value || 0), t3 = Number($("pfTier3").value || 0);
    if (!(t1 > 0 && t2 > t1 && t3 > t2)) throw new Error("通勤三档分钟数需递增（如 40 / 60 / 80）");
    const k1 = Number($("pfTier1Km").value || 0), k2 = Number($("pfTier2Km").value || 0), k3 = Number($("pfTier3Km").value || 0);
    if (!(k1 > 0 && k2 > k1 && k3 > k2)) throw new Error("通勤三档公里数需递增（如 20 / 30 / 40）");
    const minArea = Number($("pfMinArea").value || 0), maxArea = Number($("pfMaxArea").value || 0);
    if (!(minArea >= 0 && maxArea >= 0)) throw new Error("建筑面积门槛需为非负数字（0=不限）");
    if (minArea > 0 && maxArea > 0 && maxArea < minArea) throw new Error("面积上限不能小于面积下限");
    const r1 = $("pfRentMax1").value.trim() === "" ? null : Number($("pfRentMax1").value);
    const r2 = $("pfRentMax2").value.trim() === "" ? null : Number($("pfRentMax2").value);
    const r3 = $("pfRentMax3").value.trim() === "" ? null : Number($("pfRentMax3").value);
    if ([r1, r2, r3].some(function (v) { return v !== null && (!(v >= 0)); })) throw new Error("月租上限需为非负数字或留空（空/0=不限）");
    const bigMin = Number($("pfBigTwoMin").value || 100);
    if (!(bigMin > 0)) throw new Error("大两房面积下限需大于 0");
    const bedTypes = [];
    document.querySelectorAll('input[name="pfBedType"]:checked').forEach(function (el) { bedTypes.push(el.value); });
    const districts = [];
    document.querySelectorAll('input[name="pfExclDist"]:checked').forEach(function (el) { districts.push(el.value); });
    const oldPush = (((state.profile || {}).preferences || {}).push) || {};
    const typedKey = $("pfPushKey").value.trim();
    const pushKey = typedKey || oldPush.serverchan_key || "";
    const pushDays = Number($("pfPushGovDays").value || 0);
    if (!(pushDays >= 0 && pushDays <= 365)) throw new Error("官网线索推送天数需在 0–365 之间（0=不限）");
    const pushEnabled = $("pfPushEnabled").checked;
    if (pushEnabled && !pushKey) throw new Error("开启个人推送需填写你的 Server酱 SendKey（SCT 开头）");
    return {
      bedroom_types: bedTypes,
      min_area: minArea, max_area: maxArea,
      rent_max_1br: r1, rent_max_2br: r2, rent_max_3br: r3,
      two_bed_max_rent: r2,
      max_build_age_years: Number($("pfMaxBuildAge").value || 0),
      commute_max_tier: Number($("pfCommuteMaxTier").value || 0),
      base_data_trust: $("pfBaseTrust").checked,
      big_two_exempt: $("pfBigTwoExempt").checked,
      big_two_min_area: bigMin,
      exclude_districts: districts,
      tier1_max_min: t1, tier2_max_min: t2, tier3_max_min: t3,
      tier1_max_km: k1, tier2_max_km: k2, tier3_max_km: k3,
      commute_metric: $("pfCommuteMetric").value || "time",
      gate_toggles: { area: $("pfGateArea").checked, rent: $("pfGateRent").checked, age: $("pfGateAge").checked, commute: $("pfGateCommute").checked },
      hide_ladder_price: $("pfHideLadder").checked,
      hide_talent_only: $("pfHideTalent").checked,
      push: {
        enabled: pushEnabled, serverchan_key: pushKey,
        notices: $("pfPushNotices").checked, opps: $("pfPushOpps").checked, gov_web: $("pfPushGov").checked,
        gov_strict_numbers: $("pfPushGovStrict").checked, gov_no_ssb: $("pfPushGovNoSsb").checked,
        gov_max_age_days: pushDays
      }
    };
  }
  function previewActivePrefSummary() {
    try {
      const pr = normalizePreferences(readPrefForm());
      $("pfActiveSummary").innerHTML = "<b>表单预览（点「保存并重算」后生效）：</b>" + esc(prefSummaryText(pr));
    } catch (e) {
      $("pfActiveSummary").textContent = "偏好预览：" + (e && e.message ? e.message : "");
    }
  }
  function pMsg(t, isErr) { const el = $("profileMsg"); el.textContent = t; el.className = isErr ? "err" : "okmsg"; }
  $("btnSaveProfile").onclick = async function () {
    const btn = this;
    if (!state.profile) return;
    let prefs;
    try { prefs = readPrefForm(); } catch (e) { pMsg(e.message, true); return; }
    const oldWorkplace = String((state.profile && state.profile.workplace) || "");
    const patch = {
      name: $("pName").value.trim() || "未命名档案",
      workplace: $("pWorkplace").value.trim(),
      current_rent: Number($("pRent").value || 0) || null,
      current_area: Number($("pArea").value || 0) || null,
      preferences: normalizePreferences(prefs),
      updated_at: new Date().toISOString()
    };
    btn.disabled = true; btn.textContent = "保存中…";
    let saved = null, saveErr = null;
    try {
      if (isCloudMode()) {
        const rows = await sbUpdate("profiles", state.profile.id, patch);
        saved = (Array.isArray(rows) && rows[0]) || Object.assign({}, state.profile, patch);
      } else {
        saved = Object.assign({}, state.profile, patch);
      }
    } catch (e) { saveErr = e; }
    btn.disabled = false; btn.textContent = "保存并重算";
    if (saveErr) { pMsg("保存失败：" + (saveErr.message || saveErr), true); return; }
    state.profile = normalizeProfileRow(saved);
    if (state.profile.preferences && state.profile.preferences.commute_metric) {
      state.commuteView.metric = state.profile.preferences.commute_metric;
      try { localStorage.setItem(LS_COMMUTE_VIEW, JSON.stringify({ metric: state.commuteView.metric, bucket: state.commuteView.bucket })); } catch (e) {}
    }
    const idx = state.profiles.findIndex(function (p) { return String(p.id) === String(state.profile.id); });
    if (idx >= 0) state.profiles[idx] = state.profile;
    if (!isCloudMode()) saveAnonProfiles();
    syncSearchInputsToPref();
    if ($("lHideLadder")) $("lHideLadder").checked = !!getUserPref().hide_ladder_price;
    evaluateAll(); computeChanges(); renderAll();
    const ready = state.evaluated.filter(function (x) { return x.status === "ready"; }).length;
    const watch = state.evaluated.filter(function (x) { return x.status === "watch"; }).length;
    const changed = String(saved.workplace || "") !== oldWorkplace;
    const where = isCloudMode() ? "已同步云账号" : "已存本机浏览器";
    let pushTip = "";
    if (prefs.push && prefs.push.enabled) pushTip = isCloudMode() ? "个人 Server酱 推送已开启，下一轮后台任务起按你的偏好推送。" : "注意：当前是免登录本机模式，推送设置仅存在本机，云端定时推送不会读取（需登录云账号）。";
    pMsg("✓ 已保存 " + hmNow() + "（" + where + "）｜档案「" + saved.name + "」｜可抢 " + ready + " / 蹲守 " + watch + "，全站已按新偏好重算。" + pushTip, false);
    if (changed && state.settings && state.settings.amap_web_key) {
      pMsg("✓ 已保存并重算；工作地变更，正在按新地址重算通勤…", false);
      await recalcCommute(false);
      pMsg("✓ 已保存 " + hmNow() + "；通勤已按新工作地重算。", false);
    }
  };
  $("btnResetPrefs").onclick = function () {
    const old = state.profile;
    state.profile = Object.assign({}, old, { preferences: deepMerge(DEFAULT_PREFERENCES, {}) });
    renderSettings();
    state.profile = old;
    pMsg("已填入中性默认偏好（全部不限、不排除任何区），需点「保存并重算」才生效。", false);
    previewActivePrefSummary();
  };
  $("btnSaveKey").onclick = async function () {
    const wk = $("amapWebKey").value.trim();
    if (!wk) { $("keyMsg").textContent = "请先输入 Key"; return; }
    const err = await saveSettingsPatch({ amap_web_key: wk, updated_at: new Date().toISOString() });
    if (err) { $("keyMsg").textContent = err.message; return; }
    $("amapWebKey").value = "";
    renderSettings();
    $("keyMsg").textContent = "已保存（" + (isCloudMode() ? "云账号" : "本机浏览器") + "）：当前 Key " + maskKey(state.settings.amap_web_key) + "，点「试算并重算通勤」开始算路。";
  };
  $("btnTestKey").onclick = async function () {
    const typed = $("amapWebKey").value.trim();
    const k = typed || (state.settings && state.settings.amap_web_key);
    if (!k) { $("keyMsg").textContent = "请先填入高德 Web服务 Key"; return; }
    try {
      await amapCall("v3/distance", { origins: "121.5200,31.3000", destination: "121.5300,31.2700", type: "1" }, k);
      if (typed) {
        const serr = await saveSettingsPatch({ amap_web_key: typed, updated_at: new Date().toISOString() });
        if (serr) { $("keyMsg").textContent = serr.message; return; }
        $("amapWebKey").value = ""; renderSettings();
      }
      $("keyMsg").textContent = "Key 校验通过并已保存，开始算路…";
      await recalcCommute(true);
      $("keyMsg").textContent = "通勤重算流程结束：" + hmNow() + "（详情见页面顶部提示）";
    } catch (e) { $("keyMsg").textContent = e.message; }
  };
  $("btnResetCommute").onclick = async function () {
    if (!confirm("确定清空全部早高峰 / 晚高峰 / 平峰驾车缓存吗？（高德 Key 保留）")) return;
    const cache = deepMerge(defaultCommuteCache(), (state.settings && state.settings.commute_cache) || {});
    clearCommuteRouteCaches(cache);
    cache.meta_am = {}; cache.meta_pm = {}; cache.meta_flat = {};
    const err = await saveSettingsPatch({ commute_cache: cache, commute_stale: true });
    if (err) { $("keyMsg").textContent = err.message; return; }
    $("keyMsg").textContent = "已清空全部时段驾车缓存（" + (isCloudMode() ? "云账号" : "本机") + "）。早高峰 07:30–09:30、晚高峰 17:00–19:30、其余时段算平峰，各自独立写入不互相覆盖。";
    evaluateAll(); computeChanges(); renderAll();
  };
  $("btnClearKey").onclick = async function () {
    const err = await saveSettingsPatch({ amap_web_key: "", commute_stale: true });
    if (err) { $("keyMsg").textContent = err.message; return; }
    renderSettings();
    $("keyMsg").textContent = "已清空 Key，通勤回退为直线距离。";
    evaluateAll(); renderAll();
  };
  $("btnAddYear").onclick = async function () {
    const name = $("byName").value.trim(), year = Number($("byYear").value);
    const url = $("byUrl").value.trim(), date = $("byDate").value.trim();
    if (!name || !year || !url || !date) { msg("项目名、年份、官方来源 URL、发布日期均为必填", true); return; }
    if (year < 1900 || year > 2100) { msg("建成年份需在 1900–2100 之间", true); return; }
    const hit = state.evaluated.filter(function (x) { return x.project === name; })[0];
    const err = await saveBuildYear(name, hit ? hit.pid : "", year, url, date);
    if (err) { msg("保存失败：" + (err.message || err), true); return; }
    $("byName").value = $("byYear").value = $("byUrl").value = $("byDate").value = "";
    await reloadYears();
    msg("房龄已保存并重算：" + name + " " + year + " 年（" + (isCloudMode() ? "云账号" : "本机") + "）。", false);
  };

  // 本机备份导出 / 导入
  $("btnExportBackup").onclick = function () {
    const obj = {
      app: "sh-rent-radar", version: 2, exported_at: new Date().toISOString(),
      mode_at_export: state.mode,
      profiles: state.profiles, activeProfileId: state.profile ? state.profile.id : null,
      settings: { amap_web_key: (state.settings && state.settings.amap_web_key) || "", commute_cache: (state.settings && state.settings.commute_cache) || {} },
      build_years: (state.customBuildYears || []).map(function (b) {
        return { project_key: b.project_key || "", project_name: b.project_name, built_year: b.built_year, source_url: b.source_url || "", source_date: b.source_date || "" };
      })
    };
    const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json;charset=utf-8" });
    const u = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = u; a.download = "换房作战台偏好备份_" + todayStr() + ".json";
    document.body.appendChild(a); a.click();
    setTimeout(function () { try { document.body.removeChild(a); URL.revokeObjectURL(u); } catch (e) {} }, 200);
    msg("已导出当前偏好备份 JSON（含明文高德 Key，请妥善保存文件）。", false);
  };
  $("btnImportBackup").onclick = function () { $("importBackupFile").click(); };
  $("importBackupFile").onchange = async function () {
    const f = this.files && this.files[0];
    this.value = "";
    if (!f) return;
    let obj = null;
    try { obj = JSON.parse(await f.text()); } catch (e) { msg("备份文件不是有效 JSON：" + e.message, true); return; }
    if (!obj || typeof obj !== "object" || !Array.isArray(obj.profiles) || !obj.profiles.length) {
      msg("备份文件格式不正确（缺少 profiles 列表）。", true); return;
    }
    if (!confirm("确定导入这份备份吗？将覆盖当前" + (isCloudMode() ? "云账号档案的当前激活档案偏好" : "浏览器本机档案/Key/房龄记录") + "。")) return;
    try {
      const profs = obj.profiles.map(normalizeProfileRow).filter(Boolean);
      const chosen = profs.find(function (p) { return p.is_active; }) || profs[0];
      if (isCloudMode()) {
        const patch = {
          name: chosen.name || "导入档案", workplace: chosen.workplace || "",
          current_rent: Number(chosen.current_rent || 0), current_area: Number(chosen.current_area || 0),
          preferences: deepMerge(DEFAULT_PREFERENCES, chosen.preferences || {}),
          updated_at: new Date().toISOString()
        };
        await sbUpdate("profiles", state.profile.id, patch);
        const k = (obj.settings && obj.settings.amap_web_key != null) ? String(obj.settings.amap_web_key) : null;
        if (k !== null) { const se = await saveSettingsPatch({ amap_web_key: k }); if (se) throw se; }
        const bys = Array.isArray(obj.build_years) ? obj.build_years.slice(0, 100) : [];
        for (const b of bys) {
          if (b && b.project_name && b.built_year && b.source_url && b.source_date) {
            const e2 = await saveBuildYear(b.project_name, b.project_key || "", Number(b.built_year), b.source_url, b.source_date);
            if (e2) throw e2;
          }
        }
        await loadAll({ refreshCloud: true });
      } else {
        profs.forEach(function (p, i) { if (p.id == null || p.id === "") p.id = "loc_imp_" + Date.now() + "_" + i; p.is_active = p === chosen; });
        state.profiles = profs; state.profile = chosen;
        saveAnonProfiles();
        const curS = normalizeSettingsRow(obj.settings || {});
        state.settings = curS; saveAnonSettings();
        if (Array.isArray(obj.build_years)) {
          state.customBuildYears = obj.build_years.filter(function (b) { return b && b.project_name && b.built_year; }).map(function (b, i) {
            return Object.assign({}, b, { id: "locby_imp_" + Date.now() + "_" + i, _own: true });
          });
          saveAnonYears();
        }
        rebuildBuildYears(); syncAmapDest();
        evaluateAll(); computeChanges(); renderAll(); renderAuthUI();
      }
      msg("备份导入完成（当前生效档案：「" + (state.profile && state.profile.name || "") + "」）。", false);
    } catch (e) {
      msg("导入备份失败：" + (e && e.message ? e.message : e), true);
    }
  };

  document.addEventListener("click", async function (e) {
    // 卡片/表格内部的 <a> 链接交给浏览器原生行为（打电话、随申办、高德等），不触发外层卡片弹窗或新窗口逻辑
    const anchor = e.target.closest ? e.target.closest("a") : null;
    if (anchor) return;
    const t = e.target.closest ? e.target.closest("[data-act]") : null;
    if (!t) {
      if (e.target === $("detailMask")) closeDetail();
      if (e.target === $("loginView")) closeLoginModal();
      if (e.target === $("lightbox")) $("lightbox").classList.add("hidden");
      return;
    }
    const act = t.getAttribute("data-act");
    if (act === "zoom") {
      e.stopPropagation();
      const g = t.getAttribute("data-gallery");
      zoom(t.getAttribute("data-src"), g ? g.split(",").filter(Boolean) : null, t.getAttribute("data-idx"));
      return;
    }
    if (act === "detail") { openDetail(t.getAttribute("data-pid"), t.getAttribute("data-key"), t.getAttribute("data-name")); return; }
    if (act === "pd-detail") { const p = t.getAttribute("data-pid"); if (p && state.pdMap[String(p)]) openPdDetail(p); return; }
    if (act === "notice-link") {
      const u = ssbOpenUrl(t.getAttribute("data-url") || SSB_NOTICE_LIST_URL);
      window.open(u, "_blank", "noopener");
      return;
    }
    if (act === "close-detail") { closeDetail(); return; }
    if (act === "close-login") { closeLoginModal(); return; }
    if (act === "recalc-commute") { e.preventDefault(); recalcCommute(true); return; }
    if (act === "calc-addr-commute") { e.preventDefault(); await calcAddressCommute(t.getAttribute("data-pid"), t); return; }
    if (act === "go-launch") { e.preventDefault(); switchTab("launch"); return; }
    if (act === "del-year") {
      const idStr = String(t.getAttribute("data-id") || "");
      const rec = (state.customBuildYears || []).filter(function (b) { return String(b.id) === idStr; })[0];
      if (!rec) return;
      if (!confirm("确定删除「" + rec.project_name + "」的这条个人房龄核实记录（" + rec.built_year + " 年）吗？")) return;
      if (isCloudMode()) {
        try { await sbDelete("build_years", rec.id); }
        catch (err) { msg("删除失败：" + (err && err.message ? err.message : err), true); return; }
      } else {
        state.customBuildYears = state.customBuildYears.filter(function (b) { return String(b.id) !== idStr; });
        saveAnonYears();
      }
      await reloadYears();
      msg("已删除「" + rec.project_name + "」的个人房龄记录" + (rec.project_name ? "（如公共基线有该项目将回退显示基线年份）" : "") + "。", false);
      return;
    }
    if (act === "save-year") {
      const name = t.getAttribute("data-project");
      const year = Number($("inlineYear").value), url = $("inlineUrl").value.trim(), date = $("inlineDate").value.trim();
      if (!year || !url || !date) { alert("年份、官方来源 URL、发布日期均为必填"); return; }
      const pid = t.getAttribute("data-pid") || "";
      const hit = state.evaluated.filter(function (x) { return String(x.pid) === String(pid); })[0] || state.evaluated.filter(function (x) { return x.project === name; })[0];
      const err = await saveBuildYear(name, pid || (hit ? hit.pid : ""), year, url, date);
      if (err) { alert("保存失败：" + (err.message || err)); return; }
      await reloadYears();
      if (!state.detail.pid) closeDetail();
      msg("已保存「" + name + "」建成年份 " + year + " 年。", false);
      return;
    }
  });
  $("lbPrev").onclick = function (e) { e.stopPropagation(); stepLightbox(-1); };
  $("lbNext").onclick = function (e) { e.stopPropagation(); stepLightbox(1); };
  document.addEventListener("keydown", function (e) {
    if (!$("lightbox").classList.contains("hidden")) {
      if (e.key === "ArrowLeft") stepLightbox(-1);
      else if (e.key === "ArrowRight") stepLightbox(1);
      else if (e.key === "Escape") $("lightbox").classList.add("hidden");
      return;
    }
    if (e.key === "Escape") {
      if (!$("loginView").classList.contains("hidden")) closeLoginModal();
      else if (!$("detailMask").classList.contains("hidden")) closeDetail();
    }
  });
}
async function reloadYears() {
  if (isCloudMode()) {
    try { await loadCloudBuildYears(); }
    catch (e) { msg("刷新云房龄台账失败：" + e.message, true); }
  } else {
    saveAnonYears();
  }
  rebuildBuildYears();
  evaluateAll();
  computeChanges();
  renderAll();
  reopenDetailPreserveScroll();
}

async function initApp() {
  setLoginMode("pwd");
  loadAnonLocalState();
  rebuildBuildYears();
  renderAuthUI();
  showApp();
  $("recList").innerHTML = '<div class="card empty">正在加载公开房源数据…</div>';
  try { await loadAll({}); }
  catch (e) { /* loadAll 已写错误提示，保持弹层可重试 */ }
  // 后台静默恢复已存在的云登录会话（不阻塞公开首屏；无会话则保持匿名模式）
  restoreOptionalCloudSession();
}

bindEvents();
initApp();
