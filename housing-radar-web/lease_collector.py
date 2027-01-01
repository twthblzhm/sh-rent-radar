#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
随申办保租房「完整库」采集器 v3（经 lease.tfworks.cn 登录取数）

v3 在 v2 全量 972 随申办项目 / 1773 户型基础上，补齐排查出的全部遗漏：
1) 登录后首页 HTML 全量解析：6214 个 .pdcell（含地铁精确距离、供应/受理原文、曾用名、
   已下架标记）、pdkz 在线/可租套数、62 个「明珠在线」运营机构项目（含 10 待供应 + 2 在建、
   分年阶梯租金、板块、发布日、户型套数分布）、234 个 /api/pdphoto 图片路径、70 天 TREND。
2) /api/comments 实况评论（全量或快速增量）、/api/nearby 距离与最近地铁、/api/geosuggest。
3) /api/doortype_photo 全量下载（--all-photos，6818 张）+ /api/pdphoto 234 张，并同步 SQLite photos 表。
4) 户型 online/offline 8 个区间、doorTypeCode、rentFlatNote、完整 files 明细全部落库；
   changes 拓宽到项目级字段与户型名称/面积/备注/图片变化。
5) 随申办原生 getNotice / getProjectList（需 SSB_COOKIE），拿到计划供应日期等首发预告；
   无 Cookie 时用首页「待供应/在建」项目自动生成预告，不再让 notices 为空。

用法：
  export LEASE_EMAIL="..."; export LEASE_PW="..."
  [export SSB_COOKIE="SESSION=...; shspace_auth_token=..."]
  python lease_collector.py --once --photos --comments            # 常规刷新（+全量评论）
  python lease_collector.py --once --all-photos --comments        # 全量图片（6818 + 234）+ 评论
  python lease_collector.py --once --use-cache                    # 离线用缓存生成快照
  python lease_collector.py --once --photos-only --core-pids core.json

产出：
  data/radar.db                 完整库 + 项目/户型/图片/评论/趋势快照 + 变化记录
  data/db_rows_<snapkey>.json   云数据库 listings 行（项目 + 户型，含完整 detail_json）
  data/extras.json              云数据库 radar_extras 行（pd/trend/comments/photo_index/notices）
  data/base_pack.json           轻量内嵌清单（版本、计数、notices）
  data/photos/<fileId>.jpg      静态图片（含 pd_<pid>_<uuid>.jpg）
  data/last_run.json            本轮摘要
"""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import html as html_lib
import http.cookiejar
import json
import os
import random
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
ARCHIVE = os.path.join(os.path.dirname(BASE), "archive")
LEASE_DIR = os.path.join(ARCHIVE, "lease")
PHOTO_DIR = os.path.join(DATA, "photos")
DB_PATH = os.path.join(ARCHIVE, "radar.db")
HOST = "https://lease.tfworks.cn"
SSB_HOST = "https://zwdt.sh.gov.cn"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
T1 = {"杨浦区", "虹口区", "黄浦区", "静安区", "普陀区", "宝山区"}
T2 = {"长宁区", "徐汇区", "浦东新区"}
OWNER_ID = "2137222869652865024"
SKIP_DB_ROWS = False
PHOTO_BASE = "https://twthblzhm.github.io/sh-rent-radar/data/photos/"
SSB_FIND_URL = "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-find"
MIN_SSB_HOME_COUNT = 800  # 首页随申办项目护栏阈值：正常约985，低于此判定解析异常中止本轮

_lock = threading.Lock()
_last = [0.0]


def pace(min_gap=0.22):
    """请求间隔：全局串行节流 + 轻微随机抖动，避免高频固定节奏。"""
    with _lock:
        gap = min_gap + random.uniform(0.0, 0.06)
        wait = _last[0] + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()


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


def load_local_credentials():
    """从部署目录外的本机凭据文件补齐环境变量（绝不写入导出文件或部署包）。"""
    path = os.path.join(os.path.dirname(BASE), ".wb_credentials")
    cfg = load_json(path, {}) or {}
    for k in ("LEASE_EMAIL", "LEASE_PW", "SSB_COOKIE"):
        if not os.environ.get(k) and cfg.get(k):
            os.environ[k] = str(cfg[k]).strip()


def clean(s):
    s = html_lib.unescape(str(s or ""))
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip()


class Lease(object):
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def login(self, email, pw):
        body = urllib.parse.urlencode({"email": email, "pw": pw}).encode("utf-8")
        req = urllib.request.Request(HOST + "/login", data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": HOST, "Referer": HOST + "/login", "User-Agent": UA,
        })
        with self.opener.open(req, timeout=30) as resp:
            resp.read()
        if "session" not in [c.name for c in self.jar]:
            raise RuntimeError("登录未拿到 session cookie（账号或密码可能不对）")

    def raw(self, path, timeout=40, accept="application/json, image/*, */*"):
        pace()
        req = urllib.request.Request(HOST + path, headers={
            "User-Agent": UA, "Referer": HOST + "/", "Accept": accept,
        })
        with self.opener.open(req, timeout=timeout) as resp:
            return resp.read()

    def json(self, path):
        raw = self.raw(path)
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise RuntimeError("返回非 JSON（登录态可能已失效）：" + raw[:120].decode("utf-8", "ignore"))

    def text(self, path):
        return self.raw(path, accept="text/html,*/*").decode("utf-8", "ignore")


# ---------------- 登录首页全量解析 ----------------
ITEM_RE = re.compile(r'<li class="pditem" ([^>]*?)>(.*?)</li>', re.S)
CELL_RE = re.compile(r'<div class="pdcell"><b>([^<]+)</b>(.*?)</div>', re.S)
PDPHOTO_RE = re.compile(r'/api/pdphoto\?path=([^"\'&<>]+)')
TREND_RE = re.compile(r"var TREND\s*=\s*(\[.*?\]);", re.S)


def parse_homepage(html_text):
    """解析登录后首页：随申办 972 + 明珠在线 62 项目全部内联字段 + 70 天趋势。"""
    home = {"ssb": {}, "pd": {}, "trend": [], "logged_in": False}
    m = re.search(r"LOGGED_IN\s*=\s*(\d)", html_text)
    home["logged_in"] = bool(m and m.group(1) == "1")
    mt = TREND_RE.search(html_text)
    if mt:
        try:
            home["trend"] = json.loads(mt.group(1))
        except ValueError:
            pass
    for attr_str, body in ITEM_RE.findall(html_text):
        attrs = dict(re.findall(r'(data-[a-z0-9_-]+)="([^"]*)"', attr_str))
        mid = re.search(r'id="house-(ssb|pd)-(\d+)"', attr_str)
        if not mid:
            continue
        src, pid = mid.group(1), mid.group(2)
        cells = {}
        for lab, txt in CELL_RE.findall(body):
            k = clean(lab)
            v = clean(txt)
            if k and v and k not in cells:
                cells[k] = v
        kz = clean(re.search(r'class="pdkz">([^<]*)<', body).group(1)) if re.search(r'class="pdkz">([^<]*)<', body) else ""
        addr = clean(re.search(r'class="addr-link"[^>]*>([^<]*)<', body).group(1)) if re.search(r'class="addr-link"[^>]*>([^<]*)<', body) else ""
        tel = ""
        mtel = re.search(r'·\s*([0-9]{3,4}-?[0-9]{7,8})', clean(body))
        if mtel:
            tel = mtel.group(1)
        badges = [clean(x) for x in re.findall(r'class="badge [^"]+">([^<]+)<', body)]
        chips = [clean(x) for x in re.findall(r'class="pdhz-chip">([^<]*)<', body)]
        pdpaths = []
        for raw_p in PDPHOTO_RE.findall(body):
            p = urllib.parse.unquote(raw_p)
            if "/" in p:
                pdir, fname = p.split("/", 1)
                fid = "pd_%s_%s" % (pdir, fname)
                if fid not in pdpaths:
                    pdpaths.append((fid, fname, p))
        metro_cell = cells.get("地铁", "")
        dm = re.search(r"约\s*(\d+)\s*m", metro_cell, re.I)
        rec = {
            "pid": pid, "src": src, "key": attrs.get("data-key", ""),
            "name": clean(attrs.get("data-name", "")),
            "pmin": attrs.get("data-pmin") or None, "pmax": attrs.get("data-pmax") or None,
            "tags": attrs.get("data-tags", ""), "door": attrs.get("data-door", ""),
            "district": attrs.get("data-d", ""), "metro": attrs.get("data-metro", ""),
            "status": attrs.get("data-status", ""), "fy": attrs.get("data-fy", ""),
            "cells": cells, "kz": kz, "addr": addr, "tel": tel,
            "badges": badges, "chips": chips,
            "metro_distance_m": int(dm.group(1)) if dm else None,
            "former_names": cells.get("曾用名", ""),
            "listing_status": cells.get("状态", attrs.get("data-status", "")),
            "pdphotos": pdpaths,
            "cmt_key": ("%s:%s" % (src, pid)),
        }
        home[src][pid] = rec
    return home


def discover_projects(api, home=None):
    """首页（972 随申办 + 62 明珠在线） ∪ /api/map_all。"""
    found = {}
    if home:
        for src, table in (("ssb", home["ssb"]), ("pd", home["pd"])):
            for pid, rec in table.items():
                found[pid] = dict(rec, projectId=pid, src="随申办" if src == "ssb" else "明珠在线",
                                  from_home=True)
    else:
        try:
            html_text = api.text("/")
            home = parse_homepage(html_text)
            for src, table in (("ssb", home["ssb"]), ("pd", home["pd"])):
                for pid, rec in table.items():
                    found[pid] = dict(rec, projectId=pid, src="随申办" if src == "ssb" else "明珠在线",
                                      from_home=True)
        except Exception as exc:
            print("    首页解析失败：%s" % str(exc)[:120])
    try:
        d = api.json("/api/map_all")
        for h in (d.get("houses") or []):
            if not h.get("id"):
                continue
            pid = str(h["id"])
            rec = found.setdefault(pid, {"projectId": pid, "src": h.get("src") or ""})
            rec["name"] = rec.get("name") or h.get("name") or ""
            rec["addr"] = rec.get("addr") or h.get("addr") or ""
            rec["lng"] = h.get("lng")
            rec["lat"] = h.get("lat")
            rec["lines"] = h.get("lines") or []
            rec["station"] = h.get("station") or ""
            rec["in_map"] = True
    except Exception as exc:
        print("    map_all 失败：%s" % str(exc)[:120])
    return found


def cached_online_sum(d):
    total = 0
    for it in (d.get("doorTypes") or []):
        t = it.get("doorType") if isinstance(it.get("doorType"), dict) else it
        try:
            total += int(float((t or {}).get("onlineFlatNum") or 0))
        except (TypeError, ValueError):
            pass
    return total


def parse_kz(kz):
    """解析首页 pdkz（如 '在线 5557 套'）；解析不到返回 None（None 绝不触发重拉）。"""
    s = str(kz or "").strip()
    if not s:
        return None
    m = re.search(r"(?<!\d)(\d+)(?!\.)", s)
    return int(m.group(1)) if m else None


def mtime_str(path):
    try:
        return dt.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return ""


def native_sig(x):
    """随申办原生项目清单的同源字段签名（只与上一轮原生清单比，绝不与 lease 明细口径比）。"""
    return [intg(x.get("rentFlatNum")), intg(x.get("turnPersonNum")),
            intg(x.get("onlineFlatNum")), num(x.get("rentLow"))]


def smart_refresh_plan(home, ssb_pids, native_rows, prev_native, smart_slice=120):
    """--smart 三层触发 + 按最久未拉取轮转的兜底切片：
    1) 无有效本地缓存 -> 拉；2) 首页在线数变化(kz=None不触发) -> 拉；
    3) 随申办原生 rentFlatNum/turnPersonNum/onlineFlatNum/rentLow 较上一轮原生快照变化 -> 拉；
    4) 其余按缓存实际拉取时间升序补拉 smart_slice 个，平滑摊薄请求。
    返回 (refresh_set, reasons_dict)。
    """
    out = set()
    reasons = {"no_cache": 0, "home_online_change": 0, "native_rent_turn_change": 0,
               "rotation_slice": 0, "kz_missing_skipped": 0}
    ssb_home = (home or {}).get("ssb") or {}
    native_by_pid = {str(x.get("projectId") or ""): native_sig(x) for x in (native_rows or []) if x.get("projectId")}
    rotation = []
    for pid in ssb_pids:
        path = os.path.join(LEASE_DIR, "dt_%s.json" % pid)
        cached = load_json(path)
        if not (cached and cached.get("ok") and isinstance(cached.get("doorTypes"), list) and cached["doorTypes"]):
            out.add(pid)
            reasons["no_cache"] += 1
            continue
        kz = parse_kz((ssb_home.get(pid) or {}).get("kz"))
        if kz is not None and kz != cached_online_sum(cached):
            out.add(pid)
            reasons["home_online_change"] += 1
            continue
        ncur = native_by_pid.get(pid)
        nprev = prev_native.get(pid)
        if ncur is not None and nprev is not None and list(ncur) != list(nprev):
            out.add(pid)
            reasons["native_rent_turn_change"] += 1
            continue
        if kz is None:
            reasons["kz_missing_skipped"] += 1
        ts = cached.get("fetched_at") or mtime_str(path)
        rotation.append((ts, pid))
    if smart_slice and smart_slice > 0 and rotation:
        rotation.sort(key=lambda x: x[0])
        for ts, pid in rotation[:smart_slice]:
            if pid not in out:
                out.add(pid)
                reasons["rotation_slice"] += 1
    return out, reasons


def fetch_doortypes(api, pid, refresh=True):
    path = os.path.join(LEASE_DIR, "dt_%s.json" % pid)
    cached = load_json(path)
    if not refresh and cached and cached.get("ok") and isinstance(cached.get("doorTypes"), list):
        return cached, True
    last_err = None
    for attempt in range(3):
        try:
            d = api.json("/api/doortypes?projectId=" + urllib.parse.quote(str(pid)))
            if not d.get("ok"):
                last_err = str(d)[:120]
                break
            now_s = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
            d["fetched_at"] = now_s
            for it in (d.get("doorTypes") or []):
                if isinstance(it, dict):
                    it["live_at"] = now_s
            save_json(path, d)
            return d, False
        except Exception as exc:
            last_err = str(exc)[:150]
            time.sleep(1.2 * (attempt + 1))
    if cached and cached.get("ok") and isinstance(cached.get("doorTypes"), list):
        # 刷新失败回落缓存：显式标记 _stale_fallback，不再静默冒充本轮新拉
        out = dict(cached)
        out["_stale_fallback"] = last_err or "unknown"
        return out, True
    return {"ok": False, "error": last_err}, False


def fetch_comments(api, keys, only_keys=None):
    """拉 /api/comments?key=，并发探测实况评论。"""
    target = list(dict.fromkeys(list(only_keys or []) + list(keys or [])))
    out = {}
    def one(k):
        try:
            r = api.json("/api/comments?key=" + urllib.parse.quote(k))
            if isinstance(r, list) and r:
                return k, r
        except Exception:
            pass
        return k, None
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for k, r in pool.map(one, target):
            if r:
                out[k] = r
    return out


def clean_cookie(raw):
    """把多行 / 带 'cookie:' 前缀的粘贴内容规范成单行 Cookie 头，避免 Invalid header value。"""
    parts = []
    for line in (raw or "").replace("\r", "").split("\n"):
        line = line.strip()
        if not line:
            continue
        if line.lower().startswith("cookie:"):
            line = line.split(":", 1)[1].strip()
        line = line.rstrip(";").strip()
        if line:
            parts.append(line)
    return "; ".join(parts)


def ssb_post(url, fields, cookie, referer):
    import ssb_collector as ssb
    return ssb.post_form(url, fields, cookie, referer)


def fetch_ssb_notices(cookie):
    """随申办原生供应预告（计划供应日期等），需 SSB_COOKIE。"""
    cookie = clean_cookie(cookie)
    param = {"pageNo": 1, "pageSize": 200, "param": {"noticeId": ""}}
    body = ssb_post(SSB_HOST + "/smzy/shspacelife/bzf/getNotice",
                    {"params": json.dumps(param, ensure_ascii=False)},
                    cookie, SSB_HOST + "/smzy/sh_zf_onething_mobile/rent-house/assurance-find")
    return (body.get("data") or {}).get("results") or []


def fetch_ssb_list(cookie):
    import ssb_collector as ssb
    return ssb.fetch_list(clean_cookie(cookie))


def _notice_sem_key(name, supply_date):
    """预告跨来源去重键：TF 镜像没有 noticeId，只能用归一化项目名+供应日。"""
    norm = re.sub(r"[\s（）()【】\[\]·・,，。.\-]", "", clean(name or ""))
    return "%s|%s" % (norm, str(supply_date or "")[:10])


def parse_tf_notice_html(html_text):
    """解析 lease.tfworks.cn 首页公开的「随申办·供应预告」表。

    TF 未提供预告 JSON 接口，首页 HTML 由上游服务端渲染；未登录也能看到该摘要表。
    返回字段对齐 getNotice 原始行，_via=tf_html 仅用于来源标记，不参与推送主键。
    """
    if not html_text or 'id="sec-notice"' not in html_text:
        return []
    seg = html_text.split('id="sec-notice"', 1)[1]
    seg = re.split(r'id="sec-(?:ssb|pd|trend|chg|all)"', seg, maxsplit=1)[0]
    tbody = re.search(r"<tbody[^>]*>([\s\S]*?)</tbody>", seg, re.I)
    block = tbody.group(1) if tbody else seg
    rows = []
    for tr in re.findall(r"<tr[^>]*>([\s\S]*?)</tr>", block, re.I):
        cells = [clean(x) for x in re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", tr, re.I)]
        if len(cells) < 6:
            continue
        name = re.sub(r"^[\s🆕*]+", "", cells[0]).strip()
        date = cells[1].strip()
        if not name or name == "项目" or "计划供应日" in cells[1]:
            continue
        if not re.search(r"[一-龥A-Za-z0-9]", name):
            continue
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            date = ""
        rows.append({
            "noticeId": "",
            "projectName": name,
            "planSupplyDate": date,
            "planRentLevel": cells[2],
            "projectAddress": cells[3],
            "contact": cells[4],
            "orgName": cells[5],
            "_via": "tf_html",
        })
    return rows


def merge_notice_raw(*groups):
    """按 项目名+供应日 合并多组原始预告；先传入的组优先保留 noticeId 等富字段。"""
    merged = []
    index = {}
    for group in groups:
        for n in group or []:
            if not isinstance(n, dict):
                continue
            key = _notice_sem_key(n.get("projectName"), n.get("planSupplyDate"))
            if key == "|":
                continue
            if key in index:
                base = merged[index[key]]
                for k, v in n.items():
                    if k == "_via":
                        continue
                    if v not in (None, "", [], {}) and base.get(k) in (None, "", [], {}):
                        base[k] = v
                # 缓存行可能缺 noticeId，后到的原生/镜像行若有 ID 则补上
                if not base.get("noticeId") and n.get("noticeId"):
                    base["noticeId"] = n["noticeId"]
                continue
            index[key] = len(merged)
            item = dict(n)
            merged.append(item)
    return merged


def norm_ssb_notice(n, projects):
    """把随申办原生 getNotice 行统一成前端预告卡片结构，并尽量回挂本地项目 ID。"""
    name = clean(n.get("projectName") or "")
    pid = ""
    def norm_name(s):
        return re.sub(r"[\s（）()【】\[\]·・,，。.-]", "", clean(s))

    if name:
        nname = norm_name(name)
        for k, pr in projects.items():
            if pr.get("src") == "明珠在线":
                continue
            pn = clean(pr.get("projectName") or "")
            if pn and pn == name:
                pid = k
                break
        if not pid and len(nname) >= 4:
            # 子串匹配仅在归一名 >=4 字且候选唯一时采用，避免匹配到同名前缀错误项目
            cands = []
            for k, pr in projects.items():
                if pr.get("src") == "明珠在线":
                    continue
                pn = clean(pr.get("projectName") or "")
                npn = norm_name(pn)
                if pn and len(npn) >= 4 and (npn in nname or nname in npn):
                    cands.append(k)
            if len(cands) == 1:
                pid = cands[0]
    if pid:
        url = "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-info?projectId=%s&supplyWay=2&isQingnian=0" % pid
    else:
        url = SSB_FIND_URL
    return {
        "pid": pid, "noticeId": n.get("noticeId"), "projectName": name,
        "projectAddress": n.get("projectAddress") or "",
        "planRentLevel": n.get("planRentLevel") or "",
        "planSupplyDate": str(n.get("planSupplyDate") or "")[:10],
        "orgName": n.get("orgName") or "",
        "contact": n.get("contact") or n.get("phone") or "",
        "projectTarget": n.get("projectTargetValue") or "",
        "introduction": n.get("introduction") or "",
        "status": "供应预告", "source": "ssb_notice", "url": url,
        "via": "tf_mirror" if n.get("_via") == "tf_html" else "ssb_native",
    }


def ssb_status_label(status):
    s = str(status or "")
    if s == "ok":
        return "正常（随申办 Cookie 有效）"
    if not s or s.startswith("no_cookie"):
        return "未配置 SSB_COOKIE（未启用随申办原生接口）"
    if "查询次数" in s or "上限" in s:
        return "触发随申办查询次数上限（本轮已降级缓存）"
    if "会话" in s or "鉴权" in s or "Cookie" in s or "登录" in s or "token" in s.lower():
        return "随申办 Cookie 已失效或鉴权失败（请在仓库 Secrets 更新 SSB_COOKIE）"
    if s.startswith("partial_list"):
        return "随申办原生清单数量偏少（已降级部分清单，未更新环比基线）"
    if s.startswith("error:"):
        return "随申办接口异常（已降级缓存）：" + s[6:70]
    return s[:100]


# ---------------- 字段抽取 ----------------
FAC_KEYS = ("washingMachine", "refrigerator", "airConditioner", "wardrobe", "television",
            "heater", "bed", "broadband", "naturalGas", "heating", "sofa", "table")
FAC_NAMES = {"washingMachine": "洗衣机", "refrigerator": "冰箱", "airConditioner": "空调",
             "wardrobe": "衣柜", "television": "电视", "heater": "热水器", "bed": "床",
             "broadband": "宽带", "naturalGas": "燃气", "heating": "暖气", "sofa": "沙发", "table": "餐桌"}


def bedroom_class(name):
    s = str(name or "")
    if "二" in s or "两" in s:
        return "二房"
    if "三" in s:
        return "三房"
    if "一" in s:
        return "一房"
    if "单" in s:
        return "单间"
    return "多居室/其他"


def parse_coords(p):
    ll = str(p.get("lonLat") or "")
    m = re.match(r"^\s*([0-9.]+)\s*,\s*([0-9.]+)\s*$", ll)
    if m:
        return float(m.group(1)), float(m.group(2))
    try:
        if p.get("locationX") and p.get("locationY"):
            return float(p.get("locationX")), float(p.get("locationY"))
    except (TypeError, ValueError):
        pass
    return None, None


def project_struct(pid, p, live_at, ref):
    lon, lat = parse_coords(p)
    fac = {FAC_NAMES[k]: (str(p.get(k)) == "1") for k in FAC_KEYS}
    cells = ref.get("cells") or {}
    is_pd = ref.get("src") in ("明珠在线", "pd")
    src_label = "明珠在线" if is_pd else "随申办"
    # 随申办沿用 lonLat（与 v2 完全一致，避免通勤缓存坐标漂移）；pd 用 map_all 坐标
    out_lon = lon if (lon is not None or not is_pd) else ref.get("lng")
    out_lat = lat if (lat is not None or not is_pd) else ref.get("lat")
    return {
        "projectId": str(pid),
        "projectName": p.get("projectName") or ref.get("name") or "未标注",
        "projectLocation": p.get("projectLocation") or ref.get("addr") or "",
        "projectDistrict": p.get("projectDistrict") or ref.get("district") or (cells.get("板块") or ""),
        "projectDistrictId": p.get("projectDistrictId") or "",
        "plate": cells.get("板块") or "",
        "supplyWay": p.get("supplyWay") or "",
        "rentLevel": p.get("rentLevel") or "",
        "rentRaw": cells.get("租金") or "",
        "projectTel": p.get("projectTel") or ref.get("tel") or "",
        "districtTel": p.get("districtTel") or (ref.get("native") or {}).get("districtTel") or "",
        "ringRoad": (ref.get("native") or {}).get("ringRoad") or "",
        "street": (ref.get("native") or {}).get("street") or "",
        "rentLayout": (ref.get("native") or {}).get("layout") or "",
        "lon": out_lon, "lat": out_lat,
        "metro": ref.get("lines") or ([ref.get("metro")] if ref.get("metro") else []),
        "metro_line": ref.get("metro") or "",
        "station": ref.get("station") or "",
        "metro_distance_m": ref.get("metro_distance_m"),
        "tags": ref.get("tags") or "",
        "badges": ref.get("badges") or [],
        "former_names": ref.get("former_names") or "",
        "listing_status": ref.get("listing_status") or "",
        "kz_text": ref.get("kz") or "",
        "home_cells": cells,
        "chips": ref.get("chips") or [],
        "pd_photos": [x[0] for x in (ref.get("pdphotos") or [])],
        "cmt_key": ref.get("cmt_key") or "",
        "src": src_label,
        "projectIntroduction": p.get("projectIntroduction") or "",
        "distributionRule": p.get("distributionRule") or "",
        "projectAccessConditions": p.get("projectAccessConditions") or "",
        "facilities": fac,
        "hasVideo": str(p.get("hasVideo") or "") == "1",
        "windows": {
            "supplyStart": p.get("concentRateSupplyStartDay") or "",
            "supplyEnd": p.get("concentRateSupplyEndDay") or "",
            "acceptStart": p.get("concentRateAcceptStartDay") or "",
            "acceptEnd": p.get("concentRateAcceptEndDay") or "",
            "homeSupply": cells.get("供应") or "",
            "homeAccept": cells.get("受理") or "",
            "publish": cells.get("发布") or "",
        },
        "live_at": live_at,
    }


def door_struct(it, live_at):
    t = it.get("doorType") if isinstance(it.get("doorType"), dict) else it
    t = t or {}
    files = [{"fileId": f.get("fileId"), "kind": str(f.get("fileKind") or ""), "name": f.get("fileName") or "",
              "doorTypeId": f.get("doorTypeId") or "", "pictureType": f.get("doorPictureType")}
             for f in (it.get("files") or []) if isinstance(f, dict) and f.get("fileId")]
    plans = [f["fileId"] for f in files if f["kind"] == "1"]
    imgs = [f["fileId"] for f in files if f["kind"] == "2"]
    return {
        "doorTypeId": t.get("doorTypeId") or "",
        "projectId": t.get("projectId") or "",
        "doorTypeName": t.get("doorTypeName") or "",
        "doorTypeCode": t.get("doorTypeCode") or "",
        "planTotalFlatNum": t.get("planTotalFlatNum"),
        "areaLow": t.get("areaLow"), "areaHigh": t.get("areaHigh"),
        "rentLow": t.get("rentLow"), "rentHigh": t.get("rentHigh"),
        "totalFlatNum": t.get("totalFlatNum"),
        "rentFlatNum": t.get("rentFlatNum"),
        "turnPersonNum": t.get("turnPersonNum"),
        "onlineFlatNum": t.get("onlineFlatNum"),
        "offlineFlatNum": t.get("offlineFlatNum"),
        "onlineAreaLow": t.get("onlineAreaLow"), "onlineAreaHigh": t.get("onlineAreaHigh"),
        "onlineRentLow": t.get("onlineRentLow"), "onlineRentHigh": t.get("onlineRentHigh"),
        "offlineAreaLow": t.get("offlineAreaLow"), "offlineAreaHigh": t.get("offlineAreaHigh"),
        "offlineRentLow": t.get("offlineRentLow"), "offlineRentHigh": t.get("offlineRentHigh"),
        "rentFlatNote": t.get("rentFlatNote"),
        "files": files,
        "planFiles": plans, "imageFiles": imgs,
        "live_at": live_at,
        "detail_fetched_at": live_at,
    }


def num(v):
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def intg(v):
    x = num(v)
    return int(x) if x is not None else None


# ---------------- SQLite ----------------
DOOR_EXTRA_COLS = (
    ("door_type_code", "TEXT"), ("online_area_low", "REAL"), ("online_area_high", "REAL"),
    ("online_rent_low", "REAL"), ("online_rent_high", "REAL"),
    ("offline_area_low", "REAL"), ("offline_area_high", "REAL"),
    ("offline_rent_low", "REAL"), ("offline_rent_high", "REAL"),
    ("raw_files_json", "TEXT"),
)


def db_open():
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(ARCHIVE, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS projects(
      pid TEXT PRIMARY KEY, name TEXT, district TEXT, address TEXT,
      project_tel TEXT, district_tel TEXT, lon REAL, lat REAL,
      metro TEXT, intro TEXT, rule TEXT, access_cond TEXT,
      facilities_json TEXT, windows_json TEXT, rent_level TEXT, supply_way TEXT,
      raw_json TEXT, first_seen TEXT, last_seen TEXT, updated_at TEXT
    );
    CREATE TABLE IF NOT EXISTS door_types(
      pid TEXT, dt_id TEXT, name TEXT, bedroom_class TEXT,
      area_low REAL, area_high REAL, rent_low REAL, rent_high REAL,
      total INTEGER, plan_total INTEGER, online INTEGER, rent_flat INTEGER, turn INTEGER, offline INTEGER,
      note INTEGER, files_json TEXT, photo_file_id TEXT, live_at TEXT,
      first_seen TEXT, last_seen TEXT, updated_at TEXT,
      PRIMARY KEY(pid, dt_id)
    );
    CREATE TABLE IF NOT EXISTS snapshots(
      snap_at TEXT, pid TEXT, dt_id TEXT,
      rent_flat INTEGER, turn INTEGER, online INTEGER, total INTEGER,
      rent_low REAL, rent_high REAL, area_low REAL, area_high REAL,
      PRIMARY KEY(snap_at, pid, dt_id)
    );
    CREATE TABLE IF NOT EXISTS project_snapshots(
      snap_at TEXT, pid TEXT, name TEXT, tel TEXT, district_tel TEXT,
      intro TEXT, rule TEXT, access_cond TEXT, windows_json TEXT,
      facilities_json TEXT, tags TEXT, status TEXT, raw_json TEXT,
      PRIMARY KEY(snap_at, pid)
    );
    CREATE TABLE IF NOT EXISTS dt_file_snapshots(
      snap_at TEXT, pid TEXT, dt_id TEXT, dt_name TEXT, area_high REAL,
      note INTEGER, files_sig INTEGER, PRIMARY KEY(snap_at, pid, dt_id)
    );
    CREATE TABLE IF NOT EXISTS changes(
      snap_at TEXT, pid TEXT, dt_id TEXT, project TEXT, dt_name TEXT,
      field TEXT, old_val TEXT, new_val TEXT
    );
    CREATE TABLE IF NOT EXISTS photos(
      file_id TEXT PRIMARY KEY, pid TEXT, dt_id TEXT, kind TEXT,
      path TEXT, bytes INTEGER, status TEXT, fetched_at TEXT
    );
    CREATE TABLE IF NOT EXISTS pd_projects(
      pid TEXT PRIMARY KEY, src TEXT, name TEXT, status TEXT, district TEXT, plate TEXT,
      addr TEXT, tel TEXT, metro TEXT, metro_distance_m INTEGER,
      rent_raw TEXT, supply TEXT, publish TEXT, layout TEXT, kz TEXT,
      former_names TEXT, chips_json TEXT, cells_json TEXT, pdphotos_json TEXT,
      lon REAL, lat REAL, live_at TEXT, updated_at TEXT
    );
    CREATE TABLE IF NOT EXISTS trend(
      d TEXT PRIMARY KEY, ssb INTEGER, online INTEGER, pd INTEGER, kzts INTEGER
    );
    CREATE TABLE IF NOT EXISTS comments(
      key TEXT, author TEXT, time TEXT, text TEXT, images_json TEXT, live_at TEXT,
      PRIMARY KEY(key, time, text)
    );
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS native_state(pid TEXT PRIMARY KEY, payload TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_changes_snap ON changes(snap_at);
    """)
    for col, typ in DOOR_EXTRA_COLS:
        try:
            con.execute("ALTER TABLE door_types ADD COLUMN %s %s" % (col, typ))
        except sqlite3.OperationalError:
            pass
    con.commit()
    return con


def last_snapshot(con):
    r = con.execute("SELECT MAX(snap_at) FROM snapshots").fetchone()
    return r[0] if r and r[0] else None


def write_snapshot(con, snap_at, live_at, projects, door_rows, files_by_dt, changed_pids,
                   home=None, comments=None, notices=None, ssb_notices=None):
    prev = last_snapshot(con)
    prev_map = {}
    if prev and prev != snap_at:
        for row in con.execute("SELECT pid, dt_id, rent_flat, turn, online, total, rent_low, rent_high, area_low, area_high FROM snapshots WHERE snap_at=?", (prev,)):
            prev_map[(row[0], row[1])] = row[2:]
    prev_proj = {}
    if prev and prev != snap_at:
        try:
            for row in con.execute("SELECT pid, name, tel, district_tel, intro, rule, access_cond, windows_json, facilities_json, tags, status FROM project_snapshots WHERE snap_at=?", (prev,)):
                prev_proj[row[0]] = row[1:]
        except sqlite3.OperationalError:
            pass
    now_iso = dt.datetime.now().isoformat(timespec="seconds")

    # projects
    for pr in projects.values():
        con.execute("""INSERT INTO projects(pid,name,district,address,project_tel,district_tel,lon,lat,metro,intro,rule,access_cond,
                       facilities_json,windows_json,rent_level,supply_way,raw_json,first_seen,last_seen,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(pid) DO UPDATE SET name=excluded.name,district=excluded.district,address=excluded.address,
              project_tel=excluded.project_tel,district_tel=excluded.district_tel,lon=excluded.lon,lat=excluded.lat,
              metro=excluded.metro,intro=excluded.intro,rule=excluded.rule,access_cond=excluded.access_cond,
              facilities_json=excluded.facilities_json,windows_json=excluded.windows_json,rent_level=excluded.rent_level,
              supply_way=excluded.supply_way,raw_json=excluded.raw_json,last_seen=excluded.last_seen,updated_at=excluded.updated_at""",
                  (pr["projectId"], pr["projectName"], pr["projectDistrict"], pr["projectLocation"], pr["projectTel"],
                   pr["districtTel"], pr["lon"], pr["lat"], json.dumps(pr["metro"], ensure_ascii=False),
                   pr["projectIntroduction"], pr["distributionRule"], pr["projectAccessConditions"],
                   json.dumps(pr["facilities"], ensure_ascii=False), json.dumps(pr["windows"], ensure_ascii=False),
                   str(pr["rentLevel"]), str(pr["supplyWay"]), json.dumps(pr, ensure_ascii=False),
                   now_iso, now_iso, now_iso))
        con.execute("""INSERT OR REPLACE INTO project_snapshots(snap_at,pid,name,tel,district_tel,intro,rule,access_cond,
                       windows_json,facilities_json,tags,status,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (snap_at, pr["projectId"], pr["projectName"], pr["projectTel"], pr["districtTel"],
                     pr["projectIntroduction"], pr["distributionRule"], pr["projectAccessConditions"],
                     json.dumps(pr["windows"], ensure_ascii=False), json.dumps(pr["facilities"], ensure_ascii=False),
                     pr["tags"], pr["listing_status"], json.dumps(pr, ensure_ascii=False)))
    changes = []
    # 项目级字段变更（新增项目以 snapshots 上一轮是否出现为准，避免旧库无 project_snapshots 时误报）
    if prev and prev != snap_at:
        prev_pids = set(k[0] for k in prev_map)
        pfields = ("name", "tel", "district_tel", "intro", "rule", "access_cond", "windows_json", "facilities_json", "tags", "status")
        for pid, pr in projects.items():
            old = prev_proj.get(pid)
            new = (pr["projectName"], pr["projectTel"], pr["districtTel"], pr["projectIntroduction"],
                   pr["distributionRule"], pr["projectAccessConditions"], json.dumps(pr["windows"], ensure_ascii=False),
                   json.dumps(pr["facilities"], ensure_ascii=False), pr["tags"], pr["listing_status"])
            if old is None and pid not in prev_pids:
                changes.append((snap_at, pid, "", pr["projectName"], "", "__new_project__", "", ""))
            elif old is not None:
                for i, f in enumerate(pfields):
                    if old[i] != new[i]:
                        changes.append((snap_at, pid, "", pr["projectName"], "", "project_" + f,
                                        str(old[i] or "")[:400], str(new[i] or "")[:400]))
    # door types + snapshots
    cur_keys = set()
    prev_dt_info = {}
    if prev and prev != snap_at:
        try:
            for row in con.execute("SELECT pid,dt_id,dt_name,area_high,note,files_sig FROM dt_file_snapshots WHERE snap_at=?", (prev,)):
                prev_dt_info[(row[0], row[1])] = row[2:]
        except sqlite3.OperationalError:
            pass
    for pid, ds in door_rows.items():
        for d in ds:
            dt_id = d["doorTypeId"] or ("%s|%s" % (d["doorTypeName"], d["areaLow"]))
            cur_keys.add((pid, dt_id))
            bc = bedroom_class(d["doorTypeName"])
            files = {"plans": d["planFiles"], "images": d["imageFiles"], "detail": d["files"]}
            photo_id = d["planFiles"][0] if d["planFiles"] else None
            con.execute("""INSERT INTO door_types(pid,dt_id,name,bedroom_class,area_low,area_high,rent_low,rent_high,total,plan_total,
                             online,rent_flat,turn,offline,note,files_json,photo_file_id,live_at,first_seen,last_seen,updated_at,
                             door_type_code,online_area_low,online_area_high,online_rent_low,online_rent_high,
                             offline_area_low,offline_area_high,offline_rent_low,offline_rent_high,raw_files_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(pid,dt_id) DO UPDATE SET name=excluded.name,bedroom_class=excluded.bedroom_class,
                  area_low=excluded.area_low,area_high=excluded.area_high,rent_low=excluded.rent_low,rent_high=excluded.rent_high,
                  total=excluded.total,plan_total=excluded.plan_total,online=excluded.online,rent_flat=excluded.rent_flat,
                  turn=excluded.turn,offline=excluded.offline,note=excluded.note,files_json=excluded.files_json,
                  photo_file_id=excluded.photo_file_id,live_at=excluded.live_at,last_seen=excluded.last_seen,updated_at=excluded.updated_at,
                  door_type_code=excluded.door_type_code,online_area_low=excluded.online_area_low,online_area_high=excluded.online_area_high,
                  online_rent_low=excluded.online_rent_low,online_rent_high=excluded.online_rent_high,
                  offline_area_low=excluded.offline_area_low,offline_area_high=excluded.offline_area_high,
                  offline_rent_low=excluded.offline_rent_low,offline_rent_high=excluded.offline_rent_high,
                  raw_files_json=excluded.raw_files_json""",
                      (pid, dt_id, d["doorTypeName"], bc, num(d["areaLow"]), num(d["areaHigh"]), num(d["rentLow"]), num(d["rentHigh"]),
                       intg(d["totalFlatNum"]), intg(d["planTotalFlatNum"]), intg(d["onlineFlatNum"]), intg(d["rentFlatNum"]),
                       intg(d["turnPersonNum"]), intg(d["offlineFlatNum"]), intg(d["rentFlatNote"]),
                       json.dumps(files, ensure_ascii=False), photo_id, live_at, now_iso, now_iso, now_iso,
                       str(d["doorTypeCode"] or ""), num(d["onlineAreaLow"]), num(d["onlineAreaHigh"]),
                       num(d["onlineRentLow"]), num(d["onlineRentHigh"]), num(d["offlineAreaLow"]), num(d["offlineAreaHigh"]),
                       num(d["offlineRentLow"]), num(d["offlineRentHigh"]), json.dumps(d["files"], ensure_ascii=False)))
            vals = (intg(d["rentFlatNum"]), intg(d["turnPersonNum"]), intg(d["onlineFlatNum"]), intg(d["totalFlatNum"]),
                    num(d["rentLow"]), num(d["rentHigh"]), num(d["areaLow"]), num(d["areaHigh"]))
            con.execute("INSERT OR REPLACE INTO snapshots(snap_at,pid,dt_id,rent_flat,turn,online,total,rent_low,rent_high,area_low,area_high) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (snap_at, pid, dt_id) + vals)
            fids_sorted = sorted(str(x) for x in (d["planFiles"] + d["imageFiles"]))
            f_sig = (int.from_bytes(hashlib.md5(",".join(fids_sorted).encode("utf-8")).digest()[:8], "big")
                     & 0x7FFFFFFFFFFFFFFF)
            con.execute("INSERT OR REPLACE INTO dt_file_snapshots(snap_at,pid,dt_id,dt_name,area_high,note,files_sig) VALUES(?,?,?,?,?,?,?)",
                        (snap_at, pid, dt_id, d["doorTypeName"], num(d["areaHigh"]), intg(d["rentFlatNote"]), f_sig))
            if prev and prev != snap_at:
                pname = projects.get(pid, {}).get("projectName") or ""
                old = prev_map.get((pid, dt_id))
                if old is None:
                    changes.append((snap_at, pid, dt_id, pname, d["doorTypeName"], "__new_dt__", "", ""))
                else:
                    names = ("rent_flat", "turn", "online", "total", "rent_low", "rent_high", "area_low", "area_high")
                    for i, f in enumerate(names):
                        if old[i] != vals[i]:
                            changes.append((snap_at, pid, dt_id, pname, d["doorTypeName"], f,
                                            "" if old[i] is None else str(old[i]), "" if vals[i] is None else str(vals[i])))
                prev_dt = prev_dt_info.get((pid, dt_id))
                if prev_dt:
                    pname = projects.get(pid, {}).get("projectName") or ""
                    for f, o, n in (("door_type_name", prev_dt[0], d["doorTypeName"]),
                                    ("area_high_new", prev_dt[1], num(d["areaHigh"])),
                                    ("rent_flat_note", prev_dt[2], intg(d["rentFlatNote"])),
                                    ("files_sig", prev_dt[3], f_sig)):
                        ov = "" if o is None else str(o)
                        nv = "" if n is None else str(n)
                        if ov != nv:
                            changes.append((snap_at, pid, dt_id, pname, d["doorTypeName"], f, ov, nv))
    if prev and prev != snap_at:
        rm_meta = {}
        for row in con.execute("SELECT pid, dt_id, name, area_low, area_high, rent_low FROM door_types"):
            rm_meta[(row[0], row[1])] = row[2:]
        for (pid, dt_id) in prev_map:
            if (pid, dt_id) not in cur_keys:
                m = rm_meta.get((pid, dt_id)) or ("", None, None, None)
                pname_rm = projects.get(pid, {}).get("projectName") or ""
                changes.append((snap_at, pid, dt_id, pname_rm, m[0] or "", "__removed_dt__",
                                json.dumps({"areaLow": m[1], "areaHigh": m[2], "rentLow": m[3]}, ensure_ascii=False), ""))
    for ch in changes:
        con.execute("INSERT INTO changes(snap_at,pid,dt_id,project,dt_name,field,old_val,new_val) VALUES(?,?,?,?,?,?,?,?)", ch)
    # pd / trend / comments
    if home:
        write_home_tables(con, home, projects, live_at, now_iso)
    if comments:
        write_comments(con, comments, live_at)
    con.commit()
    return prev, changes


def write_home_tables(con, home, projects, live_at, now_iso):
    for pid, rec in home.get("pd", {}).items():
        cells = rec.get("cells") or {}
        pr = projects.get(pid) or {}
        con.execute("""INSERT INTO pd_projects(pid,src,name,status,district,plate,addr,tel,metro,metro_distance_m,
                       rent_raw,supply,publish,layout,kz,former_names,chips_json,cells_json,pdphotos_json,lon,lat,live_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(pid) DO UPDATE SET src=excluded.src,name=excluded.name,status=excluded.status,
              district=excluded.district,plate=excluded.plate,addr=excluded.addr,tel=excluded.tel,
              metro=excluded.metro,metro_distance_m=excluded.metro_distance_m,rent_raw=excluded.rent_raw,
              supply=excluded.supply,publish=excluded.publish,layout=excluded.layout,kz=excluded.kz,
              former_names=excluded.former_names,chips_json=excluded.chips_json,cells_json=excluded.cells_json,
              pdphotos_json=excluded.pdphotos_json,lon=excluded.lon,lat=excluded.lat,live_at=excluded.live_at,
              updated_at=excluded.updated_at""",
                    (pid, rec.get("src", "pd"), rec.get("name", ""), rec.get("status", ""),
                     rec.get("district", ""), cells.get("板块", ""), rec.get("addr", ""), rec.get("tel", ""),
                     cells.get("地铁", "") or rec.get("metro", ""), rec.get("metro_distance_m"),
                     cells.get("租金", ""), cells.get("供应", ""), cells.get("发布", ""),
                     cells.get("户型", "") or rec.get("fy", ""), rec.get("kz", ""),
                     rec.get("former_names", ""), json.dumps(rec.get("chips") or [], ensure_ascii=False),
                     json.dumps(cells, ensure_ascii=False), json.dumps([x[0] for x in (rec.get("pdphotos") or [])], ensure_ascii=False),
                     pr.get("lon"), pr.get("lat"), live_at, now_iso))
    for t in home.get("trend") or []:
        if t.get("d"):
            con.execute("INSERT OR REPLACE INTO trend(d,ssb,online,pd,kzts) VALUES(?,?,?,?,?)",
                        (t["d"], intg(t.get("ssb")), intg(t.get("online")), intg(t.get("pd")), intg(t.get("kzts"))))
    con.commit()


def write_comments(con, comments, live_at):
    for k, items in (comments or {}).items():
        for it in items:
            con.execute("INSERT OR REPLACE INTO comments(key,author,time,text,images_json,live_at) VALUES(?,?,?,?,?,?)",
                        (k, str(it.get("author") or ""), str(it.get("time") or ""), str(it.get("text") or ""),
                         json.dumps(it.get("images") or [], ensure_ascii=False), live_at))
    con.commit()


def sync_photos_table(con, pid_by_fid=None):
    if not os.path.isdir(PHOTO_DIR):
        return 0
    now_iso = dt.datetime.now().isoformat(timespec="seconds")
    pid_by_fid = pid_by_fid or {}
    n = 0
    for fn in os.listdir(PHOTO_DIR):
        if not fn.endswith(".jpg"):
            continue
        fid = fn[:-4]
        path = os.path.join(PHOTO_DIR, fn)
        pid, dt_id, kind = pid_by_fid.get(fid, ("", "", ""))
        con.execute("""INSERT INTO photos(file_id,pid,dt_id,kind,path,bytes,status,fetched_at)
            VALUES(?,?,?,?,?,?,'ok',?)
            ON CONFLICT(file_id) DO UPDATE SET pid=excluded.pid,dt_id=excluded.dt_id,kind=excluded.kind,
              path=excluded.path,bytes=excluded.bytes,status='ok',fetched_at=excluded.fetched_at""",
                    (fid, pid, dt_id, kind, path, os.path.getsize(path), now_iso))
        n += 1
    con.commit()
    return n


def prune_old_snapshots(con, keep_recent=5, keep_days=7):
    """裁剪历史快照但保留最近 keep_recent 轮 + 最近 keep_days 天每天最早一轮（早间基准）。"""
    all_snaps = [r[0] for r in con.execute("SELECT DISTINCT snap_at FROM snapshots ORDER BY snap_at DESC")]
    if len(all_snaps) <= keep_recent + keep_days:
        return 0
    keep = list(all_snaps[:keep_recent])
    by_day = {}
    for s in all_snaps:
        by_day.setdefault(s[:10], []).append(s)
    for day in sorted(by_day.keys(), reverse=True)[:keep_days]:
        keep.append(min(by_day[day]))
    keep_set = sorted(set(keep))
    ph = ",".join(["?"] * len(keep_set))
    removed = 0
    for tbl in ("snapshots", "project_snapshots", "dt_file_snapshots", "changes"):
        try:
            cur = con.execute("DELETE FROM %s WHERE snap_at NOT IN (%s)" % (tbl, ph), keep_set)
            removed += max(0, cur.rowcount or 0)
        except sqlite3.OperationalError:
            pass
    con.commit()
    if removed > 0:
        try:
            con.execute("VACUUM")
        except sqlite3.OperationalError:
            pass
    return removed


def load_native_state(con):
    out = {}
    try:
        for pid, payload in con.execute("SELECT pid, payload FROM native_state"):
            try:
                out[str(pid)] = json.loads(payload)
            except ValueError:
                continue
    except sqlite3.OperationalError:
        pass
    return out


def save_native_state(con, native_rows):
    items = [(str(x.get("projectId")), json.dumps(native_sig(x))) for x in native_rows if x.get("projectId")]
    with con:
        con.execute("DELETE FROM native_state")
        con.executemany("INSERT OR REPLACE INTO native_state(pid, payload) VALUES(?,?)", items)


def build_exports(con, snap_at, live_at, projects, door_rows, home=None, comments=None,
                  ssb_notices=None, ssb_list_count=0, ssb_status="no_cookie", extra_meta=None):
    snapkey = re.sub(r"[^0-9]", "", snap_at)[:12]
    rows = []
    for pid, pr in projects.items():
        ds = door_rows.get(pid) or []
        rents = [num(d["rentLow"]) for d in ds if num(d["rentLow"]) is not None]
        areas = [num(d["areaLow"]) for d in ds if num(d["areaLow"]) is not None]
        types = []
        for d in ds:
            n = d["doorTypeName"]
            if n and n not in types:
                types.append(n)
        rows.append({
            "owner_id": OWNER_ID, "item_key": "v2p|" + pid, "snapshot_date": snap_at,
            "source_type": "ssb_proj", "project_key": pid, "project": pr["projectName"],
            "township": pr["projectDistrict"], "layout": "、".join(types) or None,
            "bedroom_class": None, "area": round(min(areas), 2) if areas else None,
            "rent": round(min(rents), 2) if rents else None, "floor": None, "move_in": None,
            "built_year": None, "built_year_raw": None,
            "source_url": "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-info?projectId=%s&supplyWay=2&isQingnian=0" % pid,
            "source_date": snap_at[:10], "detail_json": pr, "photo_ref": None,
        })
    for pid, ds in door_rows.items():
        pname = (projects.get(pid) or {}).get("projectName") or "未标注"
        district = (projects.get(pid) or {}).get("projectDistrict") or ""
        for d in ds:
            dt_id = d["doorTypeId"] or ("%s|%s" % (d["doorTypeName"], d["areaLow"]))
            fid = d["planFiles"][0] if d["planFiles"] else None
            purl = (PHOTO_BASE + fid + ".jpg") if fid and os.path.exists(os.path.join(PHOTO_DIR, fid + ".jpg")) else None
            dj = {k: v for k, v in d.items() if k != "files"}
            dj["photo_file_id"] = fid
            dj["photo_url"] = purl
            rows.append({
                "owner_id": OWNER_ID, "item_key": "v2d|%s|%s" % (pid, dt_id),
                "snapshot_date": snap_at, "source_type": "ssb_dt", "project_key": pid,
                "project": pname, "township": district, "layout": d["doorTypeName"] or None,
                "bedroom_class": bedroom_class(d["doorTypeName"]),
                "area": num(d["areaLow"]), "rent": num(d["rentLow"]),
                "floor": None, "move_in": None, "built_year": None, "built_year_raw": None,
                "source_url": "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-info?projectId=%s&supplyWay=2&isQingnian=0" % pid,
                "source_date": snap_at[:10], "detail_json": dj, "photo_ref": purl,
            })
    out_rows = os.path.join(DATA, "db_rows_%s.json" % snapkey)
    if not SKIP_DB_ROWS:
        save_json(out_rows, rows)

    home = home or {"pd": {}, "trend": []}
    pd_list = []
    notices = [norm_ssb_notice(n, projects) for n in (ssb_notices or [])]
    for pid, rec in home.get("pd", {}).items():
        cells = rec.get("cells") or {}
        p = projects.get(pid) or {}
        pd_list.append({
            "pid": pid, "name": rec.get("name"), "status": rec.get("status"),
            "district": rec.get("district"), "plate": cells.get("板块", ""),
            "addr": rec.get("addr"), "tel": rec.get("tel"),
            "metro": cells.get("地铁", "") or rec.get("metro", ""),
            "metro_distance_m": rec.get("metro_distance_m"),
            "rent_raw": cells.get("租金", ""), "supply": cells.get("供应", ""),
            "publish": cells.get("发布", ""), "layout": cells.get("户型", "") or rec.get("fy", ""),
            "kz": rec.get("kz"), "chips": rec.get("chips") or [], "badges": rec.get("badges") or [],
            "former_names": rec.get("former_names", ""), "listing_status": rec.get("listing_status", ""),
            "pdphotos": [x[0] for x in (rec.get("pdphotos") or [])],
            "lon": p.get("lon"), "lat": p.get("lat"), "cmt_key": rec.get("cmt_key", ""),
        })
        if rec.get("status") in ("待供应", "在建"):
            notices.append({
                "pid": pid, "projectName": rec.get("name"), "planSupplyDate": cells.get("供应", ""),
                "planRentLevel": cells.get("租金", ""), "projectAddress": rec.get("addr", ""),
                "contact": rec.get("tel", ""), "orgName": "", "status": rec.get("status"),
                "layout": cells.get("户型", ""), "publishDate": cells.get("发布", ""),
                "source": "lease_home_pd",
            })
    extra_meta = extra_meta or {}
    status_label = ssb_status_label(ssb_status)
    ssb_proj_count = sum(1 for p in projects.values() if p.get("src") != "明珠在线")
    summary_counts = {
        "projects": len(projects), "door_types": sum(len(v) for v in door_rows.values()),
        "pd_projects": len(pd_list), "ssb_projects": ssb_proj_count,
        "trend_days": len(home.get("trend") or []),
        "comments": len([1 for k, v in (comments or {}).items() for it in v]),
        "photos": len([f for f in os.listdir(PHOTO_DIR) if f.endswith(".jpg")]) if os.path.isdir(PHOTO_DIR) else 0,
        "refreshed_count": extra_meta.get("refreshed_count", 0),
        "from_cache": extra_meta.get("from_cache", 0),
        "stale_fallback": extra_meta.get("stale_fallback", 0),
        "refresh_reasons": extra_meta.get("refresh_reasons") or {},
        "refresh_label": extra_meta.get("refresh_label") or "",
    }
    # extras 不再重复塞 photo_index（前端主读 photo_index.json，旧站亦如此），省约 300KB
    extras = {
        "owner_id": OWNER_ID, "exported_at": live_at, "snapshot_at": snap_at,
        "pd_projects": pd_list, "trend": home.get("trend") or [],
        "comments": [dict({"key": k}, **it) for k, items in (comments or {}).items() for it in items],
        "notices": notices,
        "ssb_notices": ssb_notices or [], "ssb_list_count": ssb_list_count, "ssb_status": ssb_status,
        "ssb_status_label": status_label, "summary": summary_counts,
    }
    save_json(os.path.join(DATA, "extras.json"), extras)
    pack = {
        "pack_version": 5, "exported_at": live_at, "snapshot_at": snap_at,
        "source_label": "随申办实时·完整库 v3（登录采集，%s）" % live_at,
        "projects": len(projects), "door_types": sum(len(v) for v in door_rows.values()),
        "pd_projects": len(pd_list), "photos": extras["summary"]["photos"],
        "project_rows": [], "notices": notices,
        "extras_file": "data/extras.json", "ssb_notice_status": ssb_status,
        "ssb_status_label": status_label,
    }
    save_json(os.path.join(DATA, "base_pack.json"), pack)
    # 静态快照包：前端优先直读，免去大包云库导入；prev_dt 只保留增量比对所需字段
    snaps = [r[0] for r in con.execute("SELECT DISTINCT snap_at FROM snapshots ORDER BY snap_at")]
    prev_snap = snaps[snaps.index(snap_at) - 1] if snap_at in snaps and snaps.index(snap_at) > 0 else ""
    prev_dt = {}
    if prev_snap:
        for r in con.execute("SELECT pid,dt_id,rent_flat,turn,rent_low FROM snapshots WHERE snap_at=?", (prev_snap,)):
            prev_dt["v2d|%s|%s" % (r[0], r[1])] = {"rentFlatNum": r[2], "turnPersonNum": r[3], "rentLow": r[4]}
    cur_keys = set()
    for pid, ds in door_rows.items():
        for d in ds:
            dt_id = d["doorTypeId"] or ("%s|%s" % (d["doorTypeName"], d["areaLow"]))
            cur_keys.add("v2d|%s|%s" % (pid, dt_id))
    dt_lookup = {}
    for r in con.execute("SELECT pid, dt_id, name, area_low, area_high, rent_low, bedroom_class FROM door_types"):
        dt_lookup["v2d|%s|%s" % (r[0], r[1])] = r[2:]
    db_pmeta = {r[0]: (r[1] or "", r[2] or "") for r in con.execute("SELECT pid, name, district FROM projects")}

    def removed_display(keys, base_map):
        out = []
        for k in sorted(keys):
            r = dt_lookup.get(k)
            if not r:
                continue
            prev_item = base_map.get(k) or {}
            if (prev_item.get("rentFlatNum") or 0) <= 0:
                continue
            pid_r = k.split("|")[1] if "|" in k else ""
            pj = projects.get(pid_r) or {}
            pm = db_pmeta.get(pid_r, ("", ""))
            out.append({
                "key": k, "pid": pid_r, "project": pj.get("projectName") or pm[0] or "未标注",
                "district": pj.get("projectDistrict") or pm[1], "layout": r[0] or "",
                "areaLow": r[1], "areaHigh": r[2], "rentLow": prev_item.get("rentLow") or r[4],
                "bclass": r[5] or bedroom_class(r[0]),
                "prevRentLow": prev_item.get("rentLow"), "prevAvail": prev_item.get("rentFlatNum"),
                "prevTurn": prev_item.get("turnPersonNum"),
            })
        out.sort(key=lambda x: (x["project"], x["layout"]))
        return out[:300]

    today_prefix = snap_at[:10]
    day_snaps = [s for s in snaps if s.startswith(today_prefix) and s[11:16] >= "06:00"]
    if not day_snaps:
        day_snaps = [s for s in snaps if s.startswith(today_prefix)]
    day_snap = day_snaps[0] if day_snaps else ""
    day_base_dt = {}
    if day_snap and day_snap != snap_at:
        for r in con.execute("SELECT pid,dt_id,rent_flat,turn,rent_low FROM snapshots WHERE snap_at=?", (day_snap,)):
            day_base_dt["v2d|%s|%s" % (r[0], r[1])] = {"rentFlatNum": r[2], "turnPersonNum": r[3], "rentLow": r[4]}
    removed_list = removed_display(set(prev_dt.keys()) - cur_keys, prev_dt)
    day_removed_list = removed_display(set(day_base_dt.keys()) - cur_keys, day_base_dt) if day_base_dt else []
    save_json(os.path.join(DATA, "delta_prev.json"), {
        "prev_snapshot_at": prev_snap, "prev_dt": prev_dt,
        "day_base_snapshot_at": day_snap, "day_base_dt": day_base_dt,
        "removed_list": removed_list, "day_removed_list": day_removed_list,
    })

    # 旧站兼容保留 rows（latest_snapshot.json），但同样剥掉前端不读的 files 明细瘦身
    for r in rows:
        if isinstance(r.get("detail_json"), dict) and "files" in r["detail_json"]:
            r["detail_json"] = {k: v for k, v in r["detail_json"].items() if k != "files"}
    save_json(os.path.join(DATA, "latest_snapshot.json"), {
        "snap_at": snap_at, "prev_snapshot_at": prev_snap, "rows": rows,
        "meta": {"projects": len(projects), "door_types": summary_counts["door_types"],
                 "pd_projects": len(pd_list), "photos": summary_counts["photos"],
                 "ssb_projects": ssb_proj_count, "ssb_notice_status": ssb_status,
                 "ssb_status_label": status_label, "exported_at": live_at,
                 "refreshed_count": summary_counts["refreshed_count"], "from_cache": summary_counts["from_cache"],
                 "stale_fallback": summary_counts["stale_fallback"], "refresh_label": summary_counts["refresh_label"]},
    })

    # 新前端专用精简核心包 + 非首屏必需的项目长文本独立包
    web_projects = {pid: {k: v for k, v in pr.items()
                         if k not in ("projectIntroduction", "distributionRule", "projectAccessConditions", "home_cells")}
                    for pid, pr in projects.items()}
    web_items = []
    for r in rows:
        if r["source_type"] != "ssb_dt":
            continue
        dj = r["detail_json"]
        web_items.append({
            "key": r["item_key"], "pid": r["project_key"], "project": r["project"],
            "township": r["township"], "layout": r["layout"], "bclass": r["bedroom_class"],
            "detail_json": dj,
        })
    save_json(os.path.join(DATA, "web_pack.json"), {
        "v": 2, "snap_at": snap_at, "prev_snapshot_at": prev_snap,
        "meta": dict(summary_counts, ssb_notice_status=ssb_status, ssb_status_label=status_label,
                     photos=summary_counts["photos"], exported_at=live_at),
        "projects": web_projects, "items": web_items,
    })
    project_texts = {}
    for pid, pr in projects.items():
        tx = {k: pr.get(k) or "" for k in ("projectIntroduction", "distributionRule", "projectAccessConditions")}
        if any(tx.values()):
            project_texts[pid] = tx
    save_json(os.path.join(DATA, "project_texts.json"), project_texts)
    return out_rows, len(rows), extras


# ---------------- 图片 ----------------
def photo_plan(projects, door_rows):
    order, seen = [], set()
    for tier_only in (True, False):
        for pid, ds in door_rows.items():
            pr = projects.get(pid) or {}
            dist = pr.get("projectDistrict") or ""
            if dist not in T1 and dist not in T2:
                continue
            if tier_only and dist not in T1:
                continue
            for d in ds:
                name = d["doorTypeName"] or ""
                if not re.search(r"二居|三居|二室|三室|两室|两居", name):
                    continue
                ah = num(d["areaHigh"])
                if ah is None or ah < 60:
                    continue
                for fid in d["planFiles"]:
                    if fid in seen:
                        continue
                    seen.add(fid)
                    order.append((pid, fid))
    return order


def photo_plan_all(projects, door_rows, core_pids=None, all_photos=False):
    """返回 [(pid, fid, kind)]；all_photos=True 时返回全部 6818 张。"""
    seen, out = set(), []
    if all_photos:
        for pid, ds in door_rows.items():
            for d in ds:
                for fid in d["planFiles"]:
                    if fid not in seen:
                        seen.add(fid); out.append((pid, fid, "1"))
                for fid in d["imageFiles"]:
                    if fid not in seen:
                        seen.add(fid); out.append((pid, fid, "2"))
        return out
    for pid, fid in photo_plan(projects, door_rows):
        if fid not in seen:
            seen.add(fid)
            out.append((pid, fid, "1"))
    core = set(str(x) for x in (core_pids or []))
    focus = [pid for pid, ds in door_rows.items() if pid in core]
    others = [pid for pid, ds in door_rows.items() if pid not in core]
    for round_no, pid_list in enumerate((focus, others)):
        for pid in pid_list:
            pr = projects.get(pid) or {}
            if pr.get("projectDistrict") not in (T1 | T2):
                continue
            for d in door_rows[pid]:
                imgs = d.get("imageFiles") or []
                if round_no == 1 and not (d.get("planFiles") or []):
                    continue
                cap = 6 if round_no == 0 else 0
                for fid in imgs[:cap]:
                    if fid in seen:
                        continue
                    seen.add(fid)
                    out.append((pid, fid, "2"))
    return out


def write_photo_index(projects, door_rows, home=None):
    idx = {}
    for pid, ds in door_rows.items():
        plans = [fid for d in ds for fid in (d.get("planFiles") or [])
                 if os.path.exists(os.path.join(PHOTO_DIR, fid + ".jpg"))]
        images = [fid for d in ds for fid in (d.get("imageFiles") or [])
                  if os.path.exists(os.path.join(PHOTO_DIR, fid + ".jpg"))]
        if plans or images:
            idx[pid] = {"plans": list(dict.fromkeys(plans)), "images": list(dict.fromkeys(images))}
    for pid, rec in ((home or {}).get("pd") or {}).items():
        pds = [x[0] for x in (rec.get("pdphotos") or [])
               if os.path.exists(os.path.join(PHOTO_DIR, x[0] + ".jpg"))]
        if pds:
            e = idx.setdefault(pid, {"plans": [], "images": []})
            e["pdphotos"] = list(dict.fromkeys(pds))
    save_json(os.path.join(DATA, "photo_index.json"), idx)
    return idx


def download_photos(api, projects, door_rows, core_pids=None, all_photos=False, home=None):
    plan = photo_plan_all(projects, door_rows, core_pids, all_photos)
    pd_plan = []
    for pid, rec in ((home or {}).get("pd") or {}).items():
        for fid, fname, path in (rec.get("pdphotos") or []):
            pd_plan.append((pid, fid, "pd", "/api/pdphoto?path=" + urllib.parse.quote(path, safe="/")))
    os.makedirs(PHOTO_DIR, exist_ok=True)
    jobs = [(pid, fid, kind, "/api/doortype_photo?fileId=" + urllib.parse.quote(fid)) for pid, fid, kind in plan] + pd_plan
    todo = [j for j in jobs if not (os.path.exists(os.path.join(PHOTO_DIR, j[1] + ".jpg"))
                                   and os.path.getsize(os.path.join(PHOTO_DIR, j[1] + ".jpg")) > 500)]

    def fetch_one(job):
        pid, fid, kind, url = job
        path = os.path.join(PHOTO_DIR, fid + ".jpg")
        try:
            raw = api.raw(url, timeout=45)
            if not raw or len(raw) < 500 or raw[:3] not in (b"\xff\xd8\xff", b"\x89PN"):
                return False
            with open(path, "wb") as f:
                f.write(raw)
            return True
        except Exception:
            return False

    new = fail = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for i, ok in enumerate(pool.map(fetch_one, todo), 1):
            if ok:
                new += 1
            else:
                fail += 1
            if i % 200 == 0:
                print("    下载进度 %d / %d（新 %d，失败 %d）" % (i, len(todo), new, fail))
    idx = write_photo_index(projects, door_rows, home)
    total_imgs = len([f for f in os.listdir(PHOTO_DIR) if f.endswith(".jpg")])
    print("    图片清单 %d 张（户型+实景+pdphoto），新下载 %d，失败 %d；有图项目 %d，本地图片总数 %d" % (
        len(jobs), new, fail, len(idx), total_imgs))
    return total_imgs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--photos", action="store_true", help="下载缺失的优先户型图与实景照片")
    ap.add_argument("--all-photos", action="store_true", help="下载全部 6818 张户型/实景 + 234 张 pdphoto")
    ap.add_argument("--photos-only", action="store_true", help="仅补图并重建 photo_index.json，不写新快照")
    ap.add_argument("--comments", action="store_true", help="全量探测 /api/comments（约 2 分钟）")
    ap.add_argument("--comments-fast", action="store_true", help="只探测已知有评论与待供应/在建项目的评论")
    ap.add_argument("--core-pids", default="", help="核心候选 pid 列表 JSON 文件（实景照片优先）")
    ap.add_argument("--use-cache", action="store_true", help="不请求接口，仅用 data/lease/dt_*.json 生成快照")
    ap.add_argument("--no-refresh", action="store_true", help="有缓存的用缓存，没缓存的才请求")
    ap.add_argument("--smart", action="store_true", help="智能增量：只重拉首页在线数变化/新增项目，每 N 小时自动全量一次")
    ap.add_argument("--full-every-hours", type=float, default=6.0, help="智能模式下的全量刷新间隔（小时）")
    ap.add_argument("--snap-label", default="", help="快照时间标签，默认当前时间 YYYY-MM-DD HH:MM")
    ap.add_argument("--workers", type=int, default=4, help="并发数（强制上限 4）")
    ap.add_argument("--smart-slice", type=int, default=120, help="--smart 下按最久未拉取轮转兜底补拉的项目数（默认120，0关闭）")
    ap.add_argument("--skip-db-rows", action="store_true", help="不写大体积 db_rows_*.json（CI 建议开启）")
    ap.add_argument("--max-projects", type=int, default=0)
    args = ap.parse_args()
    if not args.once:
        ap.print_help()
        return
    args.workers = max(1, min(4, int(args.workers or 4)))
    global SKIP_DB_ROWS
    SKIP_DB_ROWS = bool(args.skip_db_rows)
    load_local_credentials()
    os.makedirs(LEASE_DIR, exist_ok=True)
    os.makedirs(PHOTO_DIR, exist_ok=True)
    snap_at = args.snap_label or dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    live_at = snap_at

    api = None
    universe = {}
    home = {"ssb": {}, "pd": {}, "trend": []}
    ssb_notices, ssb_list_count, ssb_status, native_rows = [], 0, "no_cookie", []
    tf_notices = []
    native_list_ok = False
    cached_pids = sorted(os.path.basename(f)[3:-5] for f in os.listdir(LEASE_DIR) if re.match(r"dt_\d+\.json$", f))
    if args.use_cache:
        for pid in cached_pids:
            universe[pid] = {"projectId": pid, "src": "随申办"}
        print("[1/4] 离线模式：本地缓存 %d 个项目" % len(universe))
    else:
        email = os.environ.get("LEASE_EMAIL", "").strip()
        pw = os.environ.get("LEASE_PW", "").strip()
        if not email or not pw:
            sys.exit("未设置 LEASE_EMAIL / LEASE_PW 环境变量（账号密码只在环境变量里）。")
        api = Lease()
        print("[1/4] 登录 lease.tfworks.cn 并全量解析首页 + map_all…")
        api.login(email, pw)
        html_text = api.text("/")
        home = parse_homepage(html_text)
        save_json(os.path.join(DATA, "home_parsed.json"), home)
        if home.get("logged_in") is not True or len(home.get("ssb") or {}) < MIN_SSB_HOME_COUNT:
            msg = ("首页护栏中止：LOGGED_IN=%s，随申办项目数=%d（阈值 >=%d），疑似登录失效或页面结构异常；"
                   "本轮不写快照、不更新原生基线、不拉户型明细。" % (
                       home.get("logged_in"), len(home.get("ssb") or {}), MIN_SSB_HOME_COUNT))
            print("    " + msg)
            fail_info = {"ts": live_at, "status": "aborted_guard", "error": msg}
            save_json(os.path.join(DATA, "last_run.json"), fail_info)
            save_json(os.path.join(DATA, "ci_status.json"), {
                "status": "aborted_guard", "summary": {"snap_at": live_at, "failed_projects": -1},
                "guard_message": msg,
            })
            sys.exit(2)
        universe = discover_projects(api, home)
        print("    首页：随申办 %d + 明珠在线 %d；趋势 %d 天；并集 %d（本地缓存 %d）" % (
            len(home["ssb"]), len(home["pd"]), len(home["trend"]), len(universe), len(cached_pids)))
        tf_notices = parse_tf_notice_html(html_text)
        if tf_notices:
            print("    TF 首页预告表：%d 条（Cookie 缺失/失效时作为镜像兜底）" % len(tf_notices))
        # 随申办原生接口（Cookie）：供应预告 + 官方项目清单，补上 lease 首页尚未收录的新上架项目
        cookie = clean_cookie(os.environ.get("SSB_COOKIE", ""))
        if cookie:
            try:
                native_rows = fetch_ssb_list(cookie)
                ssb_notices = fetch_ssb_notices(cookie)
                ssb_list_count = len(native_rows)
                ssb_status = "ok" if len(native_rows) >= MIN_SSB_HOME_COUNT else "partial_list"
                native_list_ok = len(native_rows) >= MIN_SSB_HOME_COUNT
                added_native = 0
                for x in native_rows:
                    pid = str(x.get("projectId") or "")
                    if not pid:
                        continue
                    ref = universe.get(pid)
                    if ref is None:
                        ref = universe[pid] = {"projectId": pid, "src": "随申办", "from_native": True}
                        added_native += 1
                    ref["native"] = {
                        "ringRoad": x.get("ringRdName") or "", "street": x.get("streetName") or "",
                        "districtTel": x.get("districtTel") or "",
                        "supplyWay": str(x.get("supplyWay") or ""),
                        "layout": x.get("rentDoorTypeName") or "",
                        "district": x.get("districtName") or "",
                    }
                    if not ref.get("name"):
                        ref["name"] = x.get("projectName") or ""
                    if not ref.get("addr"):
                        ref["addr"] = x.get("projectLocation") or ""
                    if not ref.get("district"):
                        ref["district"] = x.get("districtName") or ""
                    if not ref.get("tel"):
                        ref["tel"] = x.get("projectTel") or ""
                native_notice_count = len(ssb_notices)
                if not ssb_notices and tf_notices:
                    ssb_notices = tf_notices
                print("    随申办原生：getNotice %d 条；getProjectList %d 条（新增未上架项目 %d 个）" % (
                    native_notice_count, ssb_list_count, added_native))
                save_json(os.path.join(DATA, "ssb_notices_cache.json"),
                          {"fetched_at": live_at, "list_count": ssb_list_count, "notices": ssb_notices})
            except Exception as exc:
                ssb_status = "error:" + str(exc)[:100]
                cached = load_json(os.path.join(DATA, "ssb_notices_cache.json"), {}) or {}
                if cached.get("notices"):
                    ssb_notices = cached["notices"]
                    ssb_list_count = cached.get("list_count") or ssb_list_count
                    ssb_status = ssb_status + "|cache@" + str(cached.get("fetched_at") or "")
                    print("    随申办原生接口失败：%s" % str(exc)[:100])
                    print("    随申办原生失败，沿用缓存预告 %d 条（抓取于 %s）" % (len(ssb_notices), cached.get("fetched_at")))
                else:
                    print("    随申办原生接口失败：%s" % ssb_status)
                before_merge = len(ssb_notices)
                ssb_notices = merge_notice_raw(ssb_notices, tf_notices)
                if tf_notices and len(ssb_notices) > before_merge:
                    ssb_status += "|+tf"
                    print("    TF 首页预告表补充 %d 条（合并后 %d 条）" % (
                        len(ssb_notices) - before_merge, len(ssb_notices)))
        if not cookie and tf_notices:
            ssb_notices = tf_notices
            print("    未配置 SSB_COOKIE，使用 TF 首页预告表 %d 条作为供应预告" % len(tf_notices))
    if args.max_projects:
        universe = dict(list(universe.items())[:args.max_projects])
    ssb_pids = [pid for pid, ref in universe.items() if ref.get("src") in ("随申办", "ssb") or not ref.get("src")]
    if args.use_cache:
        ssb_pids = [pid for pid in cached_pids]

    print("[2/4] 拉取各随申办项目全字段户型数据（%d 个，明珠在线 %d 个不走此接口）…" % (
        len(ssb_pids), len(universe) - len(ssb_pids)))
    raw_details = {}
    from_cache = 0
    failed = []
    if args.use_cache:
        for pid in ssb_pids:
            d = load_json(os.path.join(LEASE_DIR, "dt_%s.json" % pid))
            if d and d.get("ok"):
                raw_details[pid] = d
                from_cache += 1
            else:
                failed.append((pid, "无缓存"))
    refresh_reasons = {}
    refresh_label = "全量/常规刷新"
    stale_fallback = 0
    if args.use_cache:
        pass
    else:
        refresh_all = not args.no_refresh
        refresh_pids = None
        smart_label = "全量刷新"
        con_plan = db_open()
        prev_native = load_native_state(con_plan)
        con_plan.close()
        if not native_list_ok and not args.no_refresh:
            # 随申办原生接口鉴权失败/未登录：明细接口共用同一 Cookie 会话，强拉必然同样失败。
            # 直接读缓存明细，不触发 6 小时全量或智能增量，也不更新 last_full.json（避免把失败轮记成有效全量）。
            refresh_all = False
            refresh_pids = None
            refresh_reasons = {"skipped_ssb_auth": len(ssb_pids)}
            smart_label = ("随申办原生鉴权未通过（Cookie失效/未配置），跳过 %d 个项目的明细强拉，直接读缓存；更新 Cookie 后自动恢复"
                           % len(ssb_pids))
        elif args.smart and not args.no_refresh:
            lf = load_json(os.path.join(DATA, "last_full.json"), {}) or {}
            last_at = lf.get("at") or ""
            need_full = True
            if last_at:
                try:
                    hours = (dt.datetime.now() - dt.datetime.strptime(last_at, "%Y-%m-%d %H:%M")).total_seconds() / 3600.0
                    need_full = hours >= args.full_every_hours
                except ValueError:
                    need_full = True
            if need_full:
                refresh_all = True
                refresh_reasons = {"scheduled_full": len(ssb_pids)}
                smart_label = "距上次全量已超 %g 小时，本轮全量 %d 个项目" % (args.full_every_hours, len(ssb_pids))
            else:
                refresh_all = False
                refresh_pids, refresh_reasons = smart_refresh_plan(
                    home, ssb_pids, native_rows if native_list_ok else [], prev_native, args.smart_slice)
                smart_label = ("智能增量：本轮重拉 %d / %d 个项目（无缓存 %d、首页在线变化 %d、原生可租/轮候变化 %d、轮转兜底 %d；解析不到在线数跳过 %d）"
                               % (len(refresh_pids), len(ssb_pids), refresh_reasons.get("no_cache", 0),
                                  refresh_reasons.get("home_online_change", 0),
                                  refresh_reasons.get("native_rent_turn_change", 0),
                                  refresh_reasons.get("rotation_slice", 0),
                                  refresh_reasons.get("kz_missing_skipped", 0)))
        refresh_label = smart_label
        print("    %s" % smart_label)

        def work(pid):
            do_refresh = refresh_all if refresh_pids is None else (pid in refresh_pids)
            return pid, fetch_doortypes(api, pid, refresh=do_refresh)

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = [pool.submit(work, pid) for pid in ssb_pids]
            done = 0
            for fut in concurrent.futures.as_completed(futs):
                pid, (d, was_cached) = fut.result()
                done += 1
                if d.get("ok"):
                    raw_details[pid] = d
                    if was_cached:
                        from_cache += 1
                        if d.get("_stale_fallback"):
                            stale_fallback += 1
                else:
                    failed.append((pid, d.get("error")))
                if done % 150 == 0:
                    print("    已取 %d / %d（失败 %d，缓存命中 %d）" % (done, len(ssb_pids), len(failed), from_cache))
        print("    成功 %d（其中缓存兜底 %d），失败 %d" % (len(raw_details), from_cache, len(failed)))

    projects, door_rows = {}, {}
    for pid, d in raw_details.items():
        p = d.get("project") or {}
        proj_ft = d.get("fetched_at") or mtime_str(os.path.join(LEASE_DIR, "dt_%s.json" % pid)) or live_at
        projects[pid] = project_struct(pid, p, live_at, universe.get(pid) or {})
        door_rows[pid] = [door_struct(it, it.get("live_at") or proj_ft) for it in (d.get("doorTypes") or [])]
    # 明珠在线项目纳入统一项目表（无户型明细，以首页内联字段为准）
    for pid, ref in universe.items():
        if pid not in projects and ref.get("src") in ("明珠在线", "pd"):
            projects[pid] = project_struct(pid, {}, live_at, ref)
            door_rows[pid] = []

    core_pids = load_json(args.core_pids, []) if args.core_pids else []
    known_comments = load_json(os.path.join(DATA, "comments.json"), {})
    comments = dict(known_comments)
    if args.photos_only:
        email = os.environ.get("LEASE_EMAIL", "").strip()
        pw = os.environ.get("LEASE_PW", "").strip()
        if not email or not pw:
            sys.exit("未设置 LEASE_EMAIL / LEASE_PW 环境变量。")
        api = Lease(); api.login(email, pw)
        print("[补图] 核心候选 %d 个，全量=%s…" % (len(core_pids), args.all_photos))
        download_photos(api, projects, door_rows, core_pids, args.all_photos, home)
        pid_by_fid = {}
        for pid, ds in door_rows.items():
            for d in ds:
                for fid in d["planFiles"]:
                    pid_by_fid[fid] = (pid, d["doorTypeId"], "1")
                for fid in d["imageFiles"]:
                    pid_by_fid[fid] = (pid, d["doorTypeId"], "2")
        for pid, rec in (home.get("pd") or {}).items():
            for fid, _, _ in (rec.get("pdphotos") or []):
                pid_by_fid[fid] = (pid, "", "pd")
        con = db_open()
        print("    photos 表同步 %d 张" % sync_photos_table(con, pid_by_fid))
        con.close()
        return

    if api is not None and (args.comments or args.comments_fast):
        all_keys = [r.get("cmt_key") for r in home["ssb"].values()] + [r.get("cmt_key") for r in home["pd"].values()]
        if args.comments:
            print("[2b] 全量探测评论接口（%d 个 key）…" % len(all_keys))
            comments = fetch_comments(api, all_keys)
        else:
            con_c = db_open()
            try:
                row_p = con_c.execute("SELECT v FROM meta WHERE k='comment_probe_at'").fetchone()
                probe_map = json.loads(row_p[0]) if row_p and row_p[0] else {}
            except Exception:
                probe_map = {}
            con_c.close()
            fast = list(known_comments.keys())
            for r in home["pd"].values():
                if r.get("status") in ("待供应", "在建") and r.get("cmt_key"):
                    fast.append(r["cmt_key"])
            all_cmt_keys = list(dict.fromkeys([k for k in all_keys if k]))
            never = sorted([k for k in all_cmt_keys if k not in probe_map])
            stale_sorted = sorted([k for k in all_cmt_keys if k in probe_map and k not in fast],
                                  key=lambda k: probe_map.get(k) or "")
            rotation_keys = never[:120] + stale_sorted[:60]
            fast = list(dict.fromkeys(fast + rotation_keys))
            now_s = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
            for k in rotation_keys:
                probe_map[k] = now_s
            con_c = db_open()
            with con_c:
                con_c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('comment_probe_at',?)",
                              (json.dumps(probe_map, ensure_ascii=False),))
            con_c.close()
            print("[2b] 快速探测评论（%d 个 key：含已知 %d、零评论盲区轮转 %d）…" % (
                len(fast), len(known_comments), len(rotation_keys)))
            delta = fetch_comments(api, [], fast)
            # 增量探测非空则覆盖；已知 key 本轮返回空不清空历史（避免接口偶发空数据丢评论）
            comments.update(delta)
        save_json(os.path.join(DATA, "comments.json"), comments)
        print("    非空评论 %d 个 key" % len(comments))

    con = db_open()
    prune_old_snapshots(con, keep_recent=5, keep_days=7)
    if (not args.use_cache) and (not args.max_projects) and native_list_ok:
        save_native_state(con, native_rows)
        print("    已更新原生可租/轮候基线（%d 个项目，供下轮同源环比）" % len(native_rows))
    prev, changes = write_snapshot(con, snap_at, live_at, projects, door_rows, None, None,
                                   home=home, comments=comments)
    print("[3/4] 快照 %s 已入库：%d 项目 / %d 户型 / %d 明珠在线 / %d 趋势天；上一快照 %s，变化 %d 条" % (
        snap_at, len(projects), sum(len(v) for v in door_rows.values()), len(home["pd"]),
        len(home["trend"]), prev or "无", len(changes)))

    if args.photos or args.all_photos:
        print("[3b] 补齐图片…")
        total_imgs = download_photos(api, projects, door_rows, core_pids, args.all_photos, home)
    else:
        write_photo_index(projects, door_rows, home)
        total_imgs = len([f for f in os.listdir(PHOTO_DIR) if f.endswith(".jpg")]) if os.path.isdir(PHOTO_DIR) else 0
    pid_by_fid = {}
    for pid, ds in door_rows.items():
        for d in ds:
            for fid in d["planFiles"]:
                pid_by_fid[fid] = (pid, d["doorTypeId"], "1")
            for fid in d["imageFiles"]:
                pid_by_fid[fid] = (pid, d["doorTypeId"], "2")
    for pid, rec in (home.get("pd") or {}).items():
        for fid, _, _ in (rec.get("pdphotos") or []):
            pid_by_fid[fid] = (pid, "", "pd")
    sync_photos_table(con, pid_by_fid)

    delta = {"added_dt": 0, "removed_dt": 0, "rent_flat_up": 0, "rent_flat_down": 0, "rent_flat_zero_to_pos": 0,
             "turn_up": 0, "turn_down": 0, "rent_changed": 0, "project_fields": 0,
             "new_projects": 0, "detail_changes": 0}
    for ch in changes:
        f, o, n = ch[5], ch[6], ch[7]
        if f == "__new_dt__":
            delta["added_dt"] += 1
        elif f == "__removed_dt__":
            delta["removed_dt"] += 1
        elif f == "__new_project__":
            delta["new_projects"] += 1
        elif f.startswith("project_"):
            delta["project_fields"] += 1
        elif f in ("door_type_name", "area_high_new", "rent_flat_note", "files_sig"):
            delta["detail_changes"] += 1
        elif f == "rent_flat":
            if (o in ("", "0")) and n not in ("", "0"):
                delta["rent_flat_zero_to_pos"] += 1
            if o != "" and n != "" and int(float(n)) > int(float(o)):
                delta["rent_flat_up"] += 1
            if o != "" and n != "" and int(float(n)) < int(float(o)):
                delta["rent_flat_down"] += 1
        elif f == "turn":
            if o != "" and n != "" and int(float(n)) > int(float(o)):
                delta["turn_up"] += 1
            if o != "" and n != "" and int(float(n)) < int(float(o)):
                delta["turn_down"] += 1
        elif f in ("rent_low", "rent_high"):
            delta["rent_changed"] += 1
    refreshed_count = max(0, len(raw_details) - from_cache) if not args.use_cache else 0
    extra_meta = {"refreshed_count": refreshed_count, "from_cache": from_cache,
                  "stale_fallback": stale_fallback, "refresh_reasons": refresh_reasons,
                  "refresh_label": refresh_label}
    rows_path, nrows, extras = build_exports(con, snap_at, live_at, projects, door_rows, home,
                                             comments, ssb_notices, ssb_list_count, ssb_status,
                                             extra_meta=extra_meta)
    summary = {
        "snap_at": snap_at, "prev_snap_at": prev, "projects": len(projects),
        "door_types": sum(len(v) for v in door_rows.values()),
        "pd_projects": len(home["pd"]), "trend_days": len(home["trend"]),
        "photos_total": total_imgs, "failed_projects": len(failed),
        "from_cache": from_cache, "refreshed_count": refreshed_count,
        "stale_fallback": stale_fallback, "refresh_reasons": refresh_reasons,
        "refresh_label": refresh_label, "changes": len(changes), "delta": delta,
        "db_rows_file": (rows_path if not args.skip_db_rows else ""), "db_rows": (nrows if not args.skip_db_rows else 0),
        "extras": extras["summary"],
        "ssb_notice_status": ssb_status, "ssb_status": ssb_status,
        "ssb_status_label": ssb_status_label(ssb_status),
        "snapshots": [r[0] for r in con.execute("SELECT DISTINCT snap_at FROM snapshots ORDER BY snap_at")],
    }
    save_json(os.path.join(DATA, "last_run.json"), summary)
    if api is not None and not args.use_cache and native_list_ok and (not args.smart or refresh_all):
        save_json(os.path.join(DATA, "last_full.json"), {"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                         "refreshed": len(ssb_pids)})
    con.close()
    print("[4/4] 导出：%s（%d 行）+ extras.json；本地图片 %d" % (rows_path, nrows, total_imgs))
    print("    本轮变化：%s" % json.dumps(delta, ensure_ascii=False))
    print("    已有快照：%s" % ", ".join(summary["snapshots"][-5:]))


if __name__ == "__main__":
    main()
