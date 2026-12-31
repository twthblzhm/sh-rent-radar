#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""非随申办官方网页补充源采集（纯标准库，无需 Cookie / 登录态）：
1）市房管局公示公告栏《市筹公共租赁住房（公积金房源）信息》月度官方表（月度轮候参考，非实时保租房库存，默认只上页面不推送）；
2）市房管局“各区动态 / 公租房与保租公示公告”、杨浦区政府官网部门动态里的保租房上新/入市/配租原文报道（线索口径，待电话核实）。

约束：
- 所有面积取原文标注；月度表二房月租区间仅按“原文面积 × 原文平均单价”折算并明确标注“折算参考，非挂牌价”；
- 政府报道正文只有在同一分句内出现“二房/两房/二室/两室/二居/两居”并同时提全面积与元/月租金时，才填二房数值，否则留空不臆测；
- 含首年/阶梯/人才补贴价、涉人才/青年公寓专属口径、闵行、原文未明确区的线索一律不进推送与“符合门槛”筛选；
- 持久化缓存于 status/web_sources_cache.json：已解析文章不重复抓正文；列表增量翻页（遇到早于 cutoff 的整页即停）；
  抓取失败回退缓存并标 cache_at/stale；任何异常以 0 退出，绝不阻断 Pages 发布。
"""
import datetime
import html as _html
import json
import os
import re
import ssl
import sys
import time
import traceback
import urllib.parse
import urllib.request
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import radar_rules as rr  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
ROOT = os.path.dirname(BASE)
STATUS = os.environ.get("RADAR_STATUS_DIR") or os.path.join(ROOT, "status")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
CTX = ssl.create_default_context()
MAX_AGE_DAYS = int(os.environ.get("WEB_SOURCES_MAX_AGE_DAYS", "365"))
MAX_PUSH_AGE_DAYS = int(os.environ.get("WEB_SOURCES_MAX_PUSH_AGE_DAYS", "30"))
MAX_ARTICLE_FETCHES = int(os.environ.get("WEB_SOURCES_MAX_FETCHES", "24"))

MONTHLY_INDEX_URL = "https://fgj.sh.gov.cn/ggzlzfgsgg/index.html"

SEARCH_SITES = [
    {"key": "shyp", "label": "杨浦区政府官网", "site_id": "www.shyp.gov.cn", "district": "杨浦区",
     "allowed_domain": "shyp.gov.cn"},
    {"key": "shhk", "label": "虹口区政府官网", "site_id": "www.shhk.gov.cn", "district": "虹口区",
     "allowed_domain": "shhk.gov.cn"},
    {"key": "jingan", "label": "静安区政府官网", "site_id": "www.jingan.gov.cn", "district": "静安区",
     "allowed_domain": "jingan.gov.cn"},
    {"key": "fgj", "label": "市房管局官网", "site_id": "fgj.sh.gov.cn", "district": "",
     "allowed_domain": "fgj.sh.gov.cn"},
]

DIST_RE = re.compile(r"(浦东新区|黄浦区|徐汇区|长宁区|静安区|普陀区|虹口区|杨浦区|闵行区|宝山区|嘉定区|金山区|松江区|青浦区|奉贤区|崇明区)")
DIST_SHORT_MAP = {
    "浦东": "浦东新区", "黄浦": "黄浦区", "徐汇": "徐汇区", "长宁": "长宁区", "静安": "静安区",
    "普陀": "普陀区", "虹口": "虹口区", "杨浦": "杨浦区", "闵行": "闵行区", "宝山": "宝山区",
    "嘉定": "嘉定区", "松江": "松江区", "青浦": "青浦区", "奉贤": "奉贤区", "金山": "金山区", "崇明": "崇明区",
}
# 仅放有充分把握且市筹月度表常用但未写区名的路名；未列入的宁标“待核”不猜
KNOWN_ROAD_DISTRICT = {
    "鹤霞路": "嘉定区", "金园一路": "嘉定区",
    "康达路": "浦东新区", "瑞阳路": "浦东新区",
}


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def now_s():
    return rr.now_bj().strftime("%Y-%m-%d %H:%M:%S")


def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        raw = r.read()
        charset = "utf-8"
        m = re.search(r"charset=([\w-]+)", r.headers.get("Content-Type", ""), re.I)
        if m:
            charset = m.group(1)
        try:
            return raw.decode(charset, "ignore")
        except LookupError:
            return raw.decode("utf-8", "ignore")


def clean_text(s):
    s = re.sub(r"<script[\s\S]*?</script>", " ", str(s or ""), flags=re.I)
    s = re.sub(r"<style[\s\S]*?</style>", " ", s, flags=re.I)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</p>|</div>|</tr>|</h\d>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    return s.strip()


class TableGrid(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.cur = None
        self.cell = None
        self.attrs = (1, 1)
        self.depth = 0

    def handle_starttag(self, tag, a):
        if tag == "table":
            self.depth += 1
            return
        if self.depth < 1:
            return
        if tag == "tr":
            self.cur = []
        if tag in ("td", "th") and self.cur is not None:
            self.cell = []
            d = dict(a)
            try:
                rs = max(1, int(d.get("rowspan", 1)))
            except (TypeError, ValueError):
                rs = 1
            try:
                cs = max(1, int(d.get("colspan", 1)))
            except (TypeError, ValueError):
                cs = 1
            self.attrs = (rs, cs)

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            txt = re.sub(r"\s+", " ", _html.unescape("".join(self.cell))).strip()
            if self.cur is not None:
                self.cur.append((txt, self.attrs))
            self.cell = None
        if tag == "tr" and self.cur is not None and self.depth >= 1:
            self.rows.append(self.cur)
            self.cur = None
        if tag == "table" and self.depth > 0:
            self.depth -= 1

    def grid(self):
        g, occ = [], {}
        for r_idx, row in enumerate(self.rows):
            c_idx = 0
            for text, (rs, cs) in row:
                while (r_idx, c_idx) in occ:
                    c_idx += 1
                for dr in range(rs):
                    for dc in range(cs):
                        rr_, cc = r_idx + dr, c_idx + dc
                        while len(g) <= rr_:
                            g.append([])
                        while len(g[rr_]) <= cc:
                            g[rr_].append("")
                        g[rr_][cc] = text
                        occ[(rr_, cc)] = True
                c_idx += cs
        return g


def parse_area_range(raw):
    if not raw or re.match(r"^[—–-]", raw):
        return None, None
    nums = []
    for m in re.finditer(r"\d+(?:\.\d+)?", str(raw)):
        try:
            v = float(m.group(0))
            if 5 <= v <= 500:
                nums.append(v)
        except ValueError:
            pass
    if not nums:
        return None, None
    return min(nums), max(nums)


def district_from_addr(addr):
    m = DIST_RE.search(str(addr or ""))
    return m.group(1) if m else ""


def district_from_text(title, body, default=""):
    for m in DIST_RE.finditer(str(title or "") + " " + str(body or "")[:350]):
        return m.group(1)
    for short, full in DIST_SHORT_MAP.items():
        if short in str(title or ""):
            return full
    return default


def resolve_monthly_district(name, addr, org, wechat):
    """返回 (district, src_label)。src_label: 原文 / 运营机构 / 路名归属 / 原文未标。"""
    d = district_from_addr(addr)
    if d:
        return d, "原文"
    d_org = district_from_addr(org or "") or district_from_addr(wechat or "")
    if not d_org:
        combo = str(org or "") + " " + str(wechat or "")
        for short, full in DIST_SHORT_MAP.items():
            if re.search(re.escape(short) + r"(?:区|保租|保障|公租|住房)", combo):
                d_org = full
                break
    if d_org:
        return d_org, "运营机构/公众号"
    for road, dd in KNOWN_ROAD_DISTRICT.items():
        if road in (addr or ""):
            return dd, "路名归属（参考）"
    return "", "原文未标（待核）"


def _col_index(hdr, pred, fallback):
    for i, v in enumerate(hdr):
        if pred(v):
            return i
    return fallback


def parse_monthly_html(html):
    tg = TableGrid()
    tg.feed(html)
    g = tg.grid()
    cap = g[0][0] if g and g[0] else ""
    cm = re.search(r"数据截至([^）)]+)", cap)
    data_cutoff = "数据截至" + cm.group(1).strip() if cm else ""
    # 按“连续表头块”切分为多个段（rowspan 展开后连续 3~4 行表头的 col0 均为“项目名称”，必须合并为同一段表头）
    segs, cur_headers, cur_data = [], [], []
    for r in g:
        if r and r[0] == "项目名称":
            if cur_data:
                segs.append((cur_headers, cur_data))
                cur_headers, cur_data = [], []
            cur_headers.append(r)
        elif cur_headers:
            cur_data.append(r)
    if cur_headers:
        segs.append((cur_headers, cur_data))

    rows = []
    for headers, data_rows in segs:
        if not data_rows:
            continue
        h1 = headers[0]
        h2 = next((r for r in headers if "二房" in r), headers[min(1, len(headers) - 1)])
        h3 = headers[-1]
        q_cols = [i for i, v in enumerate(h2) if v == "二房" and i < 12]
        a_cols = [i for i, v in enumerate(h2) if v == "二房" and i >= 12]
        q2 = q_cols[0] if q_cols else 6
        a2 = a_cols[0] if a_cols else 13
        tot_c = _col_index(h1, lambda v: v == "房源总套数", 2)
        avt_c = _col_index(h1, lambda v: v == "总数（可供）", 3)
        rent_c = _col_index(h1, lambda v: "平均租金" in v, 16)
        org_c = _col_index(h1, lambda v: v == "运营机构", 17)
        tel_c = _col_index(h1, lambda v: "电话" in v, 18)
        wx_c = _col_index(h1, lambda v: "微信" in v, 19)
        sub_hdr = h3[q2] if q2 < len(h3) else ""

        for row in data_rows:
            if not row or not row[0].strip() or row[0].strip() == "项目名称":
                continue
            if row[0].strip().startswith("注") or "合计" == row[0].strip():
                continue
            if len(row) < 17:
                continue
            name = row[0].strip()
            addr = row[1].strip()
            org = row[org_c].strip()
            wx = row[wx_c].strip()
            raw_q = row[q2].strip()
            nq = row[q2 + 1].strip() if q2 + 1 < len(row) else ""
            b2_avail = None
            if "可供" in raw_q:
                b2_q = raw_q
                m_av = re.search(r"可供\s*(\d+)\s*套", raw_q)
                b2_avail = int(m_av.group(1)) if m_av else None
            elif "登记" in sub_hdr:
                b2_q = raw_q if raw_q == nq else ("登记%s/通知%s" % (raw_q, nq))
            else:
                b2_q = ("轮候%s户" % raw_q) if re.search(r"\d", raw_q) else (raw_q or "——")

            area_raw = row[a2].strip()
            al, ah = parse_area_range(area_raw)
            unit_rent = None
            try:
                unit_rent = float(row[rent_c].strip())
            except (TypeError, ValueError):
                unit_rent = None
            est_lo = round(al * unit_rent) if (al is not None and unit_rent is not None) else None
            est_hi = round(ah * unit_rent) if (ah is not None and unit_rent is not None) else est_lo
            dist, dist_src = resolve_monthly_district(name, addr, org, wx)
            excluded_mh = ("闵行" in dist) or ("闵行" in addr) or ("闵行" in org)
            # 硬门槛：非闵行、区明确（含核实过的路名归属）、原文二房面积下限≥60、折算月租上限≤7000（≥100㎡大两房豁免）
            fit = bool(
                not excluded_mh and dist and al is not None and al >= 60
                and (ah is None or ah >= 60) and est_hi is not None
                and (est_hi <= 7000 or al >= 100)
            )
            try:
                total_u = int(float(row[tot_c].strip()))
            except (TypeError, ValueError):
                total_u = None
            rows.append({
                "name": name, "addr": addr, "district": dist or "原文未标区", "district_src": dist_src,
                "total_units": total_u, "avail_total_raw": row[avt_c].strip(), "b2_queue": b2_q,
                "b2_avail": b2_avail, "area2_raw": area_raw, "area_low": al, "area_high": ah,
                "unit_rent": unit_rent, "rent_est_low": est_lo, "rent_est_high": est_hi,
                "org": org, "tel": row[tel_c].strip(), "wechat": wx,
                "fit": fit, "excluded_mh": excluded_mh,
            })
    if not rows:
        raise RuntimeError("monthly table parsed 0 rows")
    return cap, data_cutoff, rows


def collect_monthly_table():
    idx_html = http_get(MONTHLY_INDEX_URL)
    best_href, best_day = "", ""
    for href, text in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>([\s\S]*?)</a>', idx_html):
        t = clean_text(text)
        if "市筹公共租赁住房" in t and "信息" in t:
            m = re.search(r"/ggzlzfgsgg/(\d{8})/[0-9a-z]+\.html", href)
            if m and m.group(1) > best_day:
                best_day, best_href = m.group(1), href
    if not best_href:
        raise RuntimeError("monthly index: no 市筹公共租赁住房 link found")
    url = best_href if best_href.startswith("http") else "https://fgj.sh.gov.cn" + (best_href if best_href.startswith("/") else "/" + best_href)
    html = http_get(url)
    pm = re.search(r"\(\s*(\d{4})年(\d{2})月(\d{2})日\s*\)", html)
    pub_date = "%s-%s-%s" % (pm.group(1), pm.group(2), pm.group(3)) if pm else best_day[:4] + "-" + best_day[4:6] + "-" + best_day[6:8]
    cap, data_cutoff, rows = parse_monthly_html(html)
    return {
        "ok": True, "url": url, "publish_date": pub_date, "caption": cap, "data_cutoff": data_cutoff,
        "fetched_at": now_s(), "cache_at": "", "stale": False, "row_count": len(rows),
        "fit_count": sum(1 for r in rows if r["fit"]), "rows": rows,
    }


BAD_TITLE_RE = re.compile(r"资格审核|审核登录|申请家庭审核|名单公示|拟补贴|补贴名单|办事指南|政策解读|一图读懂|实施办法|管理办法|征求意见|执法检查|资格复审|廉租|公积金房源）信息|公租房房源信息|提案|建议的答复|支持政策|实施细则|农民工工资|保证金|竣工验收|行政许可|施工许可|配套费|常务会议|政策公开|收购二手房|再发力|印发《|工程质量|地块城市更新|二手房收购|房源入账")
EVENT_TITLE_RE = re.compile(r"招聘会|进校园|毕业季|工作例会|专题培训|业务培训|安全隐患|开放月|诚信宣传|主题党日|座谈交流|推介活动|专项治理")
SUPPLY_TITLE_RE = re.compile(r"入市|上新|供应|配租|推出|投运|开业|加推|集中交付|开始受理|申请受理|实物配租|剩余房源|项目清单|套")
SUPPLY_IN_TITLE = re.compile(r"套|入市|上新|供应|配租|开业|投运|推出|房源|项目清单|集中供应|开放申请")


def is_lead_title(title):
    t = str(title or "").strip()
    if len(t) < 5 or BAD_TITLE_RE.search(t):
        return False
    has_bz = ("保租" in t or "保障性租赁住房" in t)
    has_gz_supply = ("公共租赁住房" in t or "公租房" in t) and bool(SUPPLY_TITLE_RE.search(t))
    if not (has_bz or has_gz_supply):
        return False
    if EVENT_TITLE_RE.search(t) and not re.search(r"入市|上新|供应|配租|推出|投运|开业", t):
        return False
    # 标题需含具体供给信号（房源套数/入市/供应/配租/项目清单等），过滤掉仅含“保租”字样的宏观与工程公文
    if not SUPPLY_IN_TITLE.search(t):
        return False
    return True


def href_date(href):
    m = re.search(r"/(\d{4})(\d{2})(\d{2})/", str(href or ""))
    if not m:
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(href or ""))
    return "%s-%s-%s" % (m.group(1), m.group(2), m.group(3)) if m else ""


def http_post_form(url, params, referer):
    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest", "Referer": referer,
    })
    with urllib.request.urlopen(req, timeout=15, context=CTX) as r:
        return r.read().decode("utf-8", "ignore")


def search_official_site(site, cutoff_day):
    """用上海市官方统一搜索 search.sh.gov.cn 检索指定政府站点（无需 Cookie），返回 {url: (title, pub)}。"""
    found = {}
    for kw in ("保租房", "保障性租赁住房"):
        params = {
            "text": kw, "pageNo": "1", "newsPageNo": "1", "pageSize": "20",
            "resourceType": "", "channel": "", "category1": "", "category2": "", "category3": "",
            "category4": "", "category6": "", "category7": site["site_id"], "sortMode": "",
            "searchMode": "", "timeRange": "", "accurateMode": "", "district": "", "street": "",
            "stealthy": "0", "showItemAgency": "false", "searchText": kw,
        }
        referer = "https://search.sh.gov.cn/search?text=" + urllib.parse.quote(kw) + "&siteId=" + site["site_id"]
        raw = http_post_form("https://search.sh.gov.cn/searchResult", params, referer)
        m = re.search(r'id=["\']fetchKey["\'][^>]*value=["\']([^"\']+)["\']', raw)
        if not m:
            continue
        fk = m.group(1)
        for is_top in ("true", "false"):
            u = ("https://search.sh.gov.cn/fetchNewsResult?fetchKey=" + urllib.parse.quote(fk)
                 + "&isTop=" + is_top + "&text=" + urllib.parse.quote(kw) + "&accurateMode=")
            try:
                r2 = urllib.request.urlopen(
                    urllib.request.Request(u, headers={"User-Agent": UA, "X-Requested-With": "XMLHttpRequest", "Referer": referer}),
                    timeout=15, context=CTX).read().decode("utf-8", "ignore")
            except Exception:
                continue
            blocks = re.findall(r'<div class="result result-elm fetch-news-element"[\s\S]*?(?=<div class="result result-elm fetch-news-element"|$)', r2)
            for b in blocks:
                ma = re.search(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*class="[^"]*restitle[^"]*"[^>]*title=["\']([^"\']*)["\']', b)
                if not ma:
                    continue
                href, title = ma.group(1), clean_text(ma.group(2)).strip()
                if site["allowed_domain"] not in href:
                    continue
                if href.startswith("http://"):
                    href = "https://" + href[len("http://"):]
                dm = re.search(r'<font[^>]*>\s*(20\d{2}-\d{2}-\d{2})', b) or re.search(r'(20\d{2}-\d{2}-\d{2})', b)
                pub = dm.group(1) if dm else href_date(href)
                if is_lead_title(title) and (not pub or pub >= cutoff_day):
                    found[href] = (title, pub)
            time.sleep(0.12)
        time.sleep(0.12)
    return found


def window_numbers_in_clause(clause, kw_re, unit_pat):
    lows, highs = [], []
    for m in re.finditer(kw_re, clause):
        w = clause[max(0, m.start() - 30): min(len(clause), m.end() + 35)]
        for nm in re.finditer(unit_pat, w):
            a = float(nm.group(1))
            b = float(nm.group(2)) if nm.group(2) else a
            lows.append(min(a, b))
            highs.append(max(a, b))
    return (min(lows), max(highs)) if lows and highs else (None, None)


def _roads_overlap(ra, rb):
    """路弄对形如 ['杨浦临青路|256']，兼容市辖区前缀差（杨浦临青路 vs 临青路）。"""
    for a in ra or []:
        if "|" not in a:
            continue
        r1, n1 = a.rsplit("|", 1)
        for b in rb or []:
            if "|" not in b:
                continue
            r2, n2 = b.rsplit("|", 1)
            if n1 == n2 and r1 and r2 and (r1 == r2 or r1.endswith(r2) or r2.endswith(r1)):
                return True
    return False


def _roads_overlap_match(wp_projects, addr):
    ra = rr.extract_roads_menpai(addr)
    if not ra or not isinstance(wp_projects, dict) or not wp_projects:
        return []
    hits = []
    for pid, p in wp_projects.items():
        paddr = (p or {}).get("projectLocation") or (p or {}).get("projectAddress") or ""
        if _roads_overlap(ra, rr.extract_roads_menpai(paddr)):
            hits.append(str(pid))
    return hits


def parse_article_lead(url, title, pub_fallback, source_label, default_district, wp_projects):
    html = http_get(url, timeout=14)
    mh1 = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", html, flags=re.I)
    clean_title = clean_text(mh1.group(1)) if mh1 else ""
    if clean_title and 5 <= len(clean_title) <= 90:
        title = clean_title
    # 正文段落；避免尾部“相关推荐/分享到”列表污染
    ps = []
    for m in re.findall(r"<p[^>]*>([\s\S]*?)</p>", html, flags=re.I):
        t = re.sub(r"\s+", " ", clean_text(m)).strip()
        if len(t) >= 10 and not re.match(r"^(来源|责任编辑|扫一扫|版权|分享|打印|关闭窗口)", t):
            ps.append(t)
    body = "。".join(p.rstrip("。；;\n") for p in ps)
    if len(body) < 150:
        body = re.sub(r"\s+", " ", clean_text(html)).strip()
    cut = re.search(r"(分享到|相关推荐|相关阅读|责任编辑|扫一扫关注)", body)
    if cut and cut.start() > len(body) * 0.4:
        body = body[:cut.start()]

    pub = pub_fallback
    if not pub:
        m = re.search(r"(?:发布时间|发布日期|时间)[：:\s]*(\d{4})[年\-/](\d{1,2})[月\-/](\d{1,2})", html)
        if m:
            pub = "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))

    sents = [s.strip() for s in re.split(r"[。；;\n]+", body) if len(s.strip()) >= 6]
    evidence = []
    for s in sents:
        if re.search(r"面积|㎡|平方米|元/月|元/㎡|两房|二房|两居|二居|两室|二室|入市|供应|配租|套房源|电话|地址", s):
            s2 = re.sub(r"\s+", " ", s)
            if s2 not in evidence and len(evidence) < 4:
                evidence.append(s2[:160])

    tels = []
    for tm in re.finditer(r"(?<!\d)(0\d{2,3}[-—]\d{7,8}|1[3-9]\d{9})(?!\d)", body):
        if tm.group(1) not in tels:
            tels.append(tm.group(1))
    for tm in re.finditer(r"电话[^0-9]{0,12}(\d{8})(?!\d)", body):
        if tm.group(1) not in tels:
            tels.append(tm.group(1))
    tels = tels[:4]

    addr = ""
    m_addr = re.search(r"(?:地址|位于|坐落于|地处)[：:\s，,]*([^。；]{4,60}?(?:路|街|大道)\s*\d{1,5}\s*弄(?:\d+号)?)", body)
    if m_addr:
        addr = m_addr.group(1).strip()
    else:
        m_road = re.search(r"([\u4e00-\u9fa5]{2,10}(?:路|街|大道)\s*\d{1,5}\s*弄)", body)
        if m_road:
            addr = m_road.group(1)

    dist = district_from_text(title, body[:350] + " " + addr, default_district)
    kw2 = r"二房|两房|二室|两室|二居|两居"
    bed2_mentioned = bool(re.search(kw2, body))
    area_low = area_high = rent_low = rent_high = None
    if bed2_mentioned:
        als, ahs, rls, rhs = [], [], [], []
        for s in sents:
            if not re.search(kw2, s):
                continue
            # 按逗号/顿号进一步切分句，避免把整项目总区间错配到句末提及的二房上
            clauses = [c for c in re.split(r"[，,]", s) if re.search(kw2, c)] or [s]
            for c in clauses:
                al1, ah1 = window_numbers_in_clause(c, kw2, r"(\d+(?:\.\d+)?)\s*(?:[-~～至]\s*(\d+(?:\.\d+)?))?\s*(?:㎡|平方米)")
                if al1 is not None:
                    als.append(al1)
                    ahs.append(ah1)
                rl1, rh1 = window_numbers_in_clause(c, kw2, r"(\d{3,5})\s*(?:[-~～至]\s*(\d{3,5}))?\s*元\s*/\s*(?:月|每月)")
                if rl1 is not None:
                    rls.append(rl1)
                    rhs.append(rh1)
        if als:
            area_low, area_high = min(als), max(ahs)
        if rls:
            rent_low, rent_high = min(rls), max(rhs)

    subsidy_price = bool(re.search(r"首年\s*\d+|次年\s*\d+|逐年递增|人才阶梯|阶梯补贴", body))
    talent_only = bool(re.search(r"低租金青年公寓|人才公寓|青年驿站", body)) and not re.search(r"面向全市.{0,16}保租房|不强制.{0,10}社保", body)

    on_ssb, ssb_pid = False, ""
    hits = _roads_overlap_match(wp_projects, addr)
    if hits:
        on_ssb = True
        ssb_pid = hits[0] if len(hits) == 1 else ""

    fit = bool(
        dist and dist != "闵行区" and "闵行" not in addr and bed2_mentioned
        and area_low is not None and area_low >= 60 and (area_high is None or area_high >= 60)
        and rent_low is not None and rent_low >= 300 and (rent_low <= 7000 or area_low >= 100)
        and not subsidy_price and not talent_only and not on_ssb
    )
    short_name = re.sub(r"[（(].*?[）)]", "", title).strip()
    short_name = re.sub(r"^(?:上新|关注|重磅)[!！,，\s]*", "", short_name)[:34]
    return {
        "key": url, "title": title, "short_name": short_name, "url": url,
        "source_label": source_label, "district": dist or "原文未标区", "publish_date": pub,
        "addr": addr, "tels": tels, "bed2_mentioned": bed2_mentioned,
        "area_low": area_low, "area_high": area_high, "rent_low": rent_low, "rent_high": rent_high,
        "subsidy_price": subsidy_price, "talent_only": talent_only, "on_ssb": on_ssb, "ssb_pid": ssb_pid,
        "fit": fit, "evidence": evidence, "last_seen": now_s(),
    }


def main():
    os.makedirs(STATUS, exist_ok=True)
    cache_path = os.path.join(STATUS, "web_sources_cache.json")
    cache = load_json(cache_path, {}) or {}
    articles_cache = cache.get("articles") if isinstance(cache.get("articles"), dict) else {}
    discovered = cache.get("discovered") if isinstance(cache.get("discovered"), dict) else {}
    now_dt = rr.now_bj()
    cutoff_day = (now_dt - datetime.timedelta(days=MAX_AGE_DAYS)).strftime("%Y-%m-%d")
    push_cutoff_day = (now_dt - datetime.timedelta(days=MAX_PUSH_AGE_DAYS)).strftime("%Y-%m-%d")

    # 1. 市筹公租房月度表
    prev_monthly = cache.get("monthly")
    try:
        monthly = collect_monthly_table()
        cache["monthly"] = monthly
        print("monthly table ok: %s rows=%d fit=%d" % (monthly.get("publish_date"), monthly["row_count"], monthly["fit_count"]))
    except Exception as e:
        print("monthly table fetch failed (fallback to cache):", type(e).__name__, e)
        if isinstance(prev_monthly, dict) and prev_monthly.get("rows"):
            monthly = dict(prev_monthly)
            monthly["stale"] = True
            monthly["cache_at"] = prev_monthly.get("fetched_at") or ""
            monthly["fetch_error"] = "%s: %s" % (type(e).__name__, str(e)[:120])
        else:
            monthly = {"ok": False, "stale": True, "rows": [], "row_count": 0, "fit_count": 0, "fetch_error": str(e)[:150], "cache_at": ""}

    # 2. 官方统一搜索检索区/市房管局官网保租房线索（按年度窗口展示、30 天内才推）
    wp = load_json(os.path.join(DATA, "web_pack.json"), {}) or {}
    wp_projects = wp.get("projects") or {}
    src_map = {s["key"]: s for s in SEARCH_SITES}
    src_errors = []
    for src in SEARCH_SITES:
        try:
            found = search_official_site(src, cutoff_day)
            print("search site %s candidates=%d" % (src["key"], len(found)))
            for u, (title, pub) in found.items():
                discovered[u] = {"title": title, "pub": pub, "source_key": src["key"]}
        except Exception as e:
            src_errors.append("%s:%s" % (src["key"], type(e).__name__))
            print("source scan failed", src["key"], type(e).__name__, e)

    # 裁剪过旧 discovered
    for u in list(discovered.keys()):
        if (discovered[u].get("pub") or "9999") < cutoff_day and u not in articles_cache:
            discovered.pop(u, None)

    all_urls = set(discovered.keys()) | {u for u, r in articles_cache.items() if (r.get("publish_date") or "") >= cutoff_day}
    ordered = sorted(all_urls, key=lambda u: (discovered.get(u, {}).get("pub") or articles_cache.get(u, {}).get("publish_date") or ""), reverse=True)

    # 先补抓“供应/入市/配租”类新文章正文，每次运行上限 MAX_ARTICLE_FETCHES，其余下轮自动续抓
    unfetched = [u for u in ordered if u not in articles_cache]
    unfetched = sorted(unfetched, key=lambda u: discovered.get(u, {}).get("pub") or "", reverse=True)
    unfetched.sort(key=lambda u: 0 if SUPPLY_TITLE_RE.search(discovered.get(u, {}).get("title", "")) else 1)
    to_fetch = set(unfetched[:MAX_ARTICLE_FETCHES])

    leads, fetches = [], 0
    for u in ordered:
        old = articles_cache.get(u)
        if isinstance(old, dict) and old.get("evidence") is not None:
            rec = dict(old)
            rec["last_seen"] = now_s()
            leads.append(rec)
            articles_cache[u] = rec
            continue
        if u not in to_fetch:
            continue
        dinfo = discovered.get(u) or {}
        src = src_map.get(dinfo.get("source_key")) or SEARCH_SITES[0]
        try:
            fetches += 1
            rec = parse_article_lead(u, dinfo.get("title") or "", dinfo.get("pub") or "", src["label"], src["district"], wp_projects)
            rec["first_seen"] = (old or {}).get("first_seen") or now_s()
            articles_cache[u] = rec
            leads.append(rec)
            time.sleep(0.2)
        except Exception as e:
            print("article parse failed", u, type(e).__name__, e)

    # 按随申办库路弄刷新已缓存条目的 on_ssb（防误推已上架项目）
    for rec in leads:
        if not rec.get("on_ssb") and _roads_overlap_match(wp_projects, rec.get("addr") or ""):
            rec["on_ssb"], rec["fit"] = True, False
    leads = [x for x in leads if not x.get("publish_date") or x["publish_date"] >= cutoff_day]
    leads.sort(key=lambda x: (1 if x.get("fit") else 0, x.get("publish_date") or ""), reverse=True)
    # 同一报道被不同栏目重复转载时按去标点归一标题去重（保留信息量更足的一条）
    seen_titles, dedup_leads = set(), []
    for x in sorted(leads, key=lambda x: (0 if x.get("addr") else 1, -(len(x.get("evidence") or [])))):
        nt = re.sub(r"[^\w一-鿿]", "", x.get("title") or "")[:24]
        if nt and nt in seen_titles:
            continue
        if nt:
            seen_titles.add(nt)
        dedup_leads.append(x)
    leads = sorted(dedup_leads, key=lambda x: (1 if x.get("fit") else 0, x.get("publish_date") or ""), reverse=True)[:60]
    keep_urls = set(x["key"] for x in leads)
    for u in list(articles_cache.keys()):
        if u not in keep_urls and (articles_cache[u].get("publish_date") or "9999") < cutoff_day:
            articles_cache.pop(u, None)

    cache["articles"] = articles_cache
    cache["discovered"] = discovered
    cache["updated_at"] = now_s()
    save_json(cache_path, cache)

    web_sources = {
        "generated_at": now_s(),
        "monthly": monthly,
        "leads": leads,
        "source_errors": src_errors,
        "scanned_sources": [s["label"] for s in SEARCH_SITES],
        "note": "本板块全部来自政府公开网页，不依赖随申办 Cookie；报道为线索口径，以项目电话与随申办正式审核为准。",
    }

    extras_path = os.path.join(DATA, "extras.json")
    extras = load_json(extras_path, None)
    if isinstance(extras, dict):
        extras["web_sources"] = web_sources
        save_json(extras_path, extras)
        print("extras.json updated: leads=%d fit_leads=%d (new fetches=%d)" % (len(leads), sum(1 for x in leads if x.get("fit")), fetches))
    else:
        print("WARN: data/extras.json not found, skip extras write")

    cand_path = os.path.join(STATUS, "notify_candidates.json")
    cand = load_json(cand_path, None)
    if isinstance(cand, dict):
        cand["gov_web"] = [{
            "key": x["key"], "title": x["title"], "name": x.get("short_name") or x["title"],
            "district": x.get("district") or "", "publish_date": x.get("publish_date") or "",
            "addr": x.get("addr") or "", "tels": x.get("tels") or [],
            "area_low": x.get("area_low"), "area_high": x.get("area_high"),
            "rent_low": x.get("rent_low"), "rent_high": x.get("rent_high"),
            "source_label": x.get("source_label") or "", "url": x["key"],
        } for x in leads if x.get("fit") and (x.get("publish_date") or "") >= push_cutoff_day]
        save_json(cand_path, cand)
        print("notify_candidates gov_web=%d" % len(cand["gov_web"]))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(0)
