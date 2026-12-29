#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""随申办本机采集器 · 脱敏 JSON 导出（供网站「随申办数据导入」使用）

原理参考 TJiangF/Notify_Bot：
- getProjectList / getNotice / hxInfoByProjectId / getHxPhoto
- 同 Cookie（SSB_COOKIE 环境变量，仅留本机，绝不写入导出文件或上传）

用法：
  export SSB_COOKIE="SESSION=...; shspace_auth_token=..."   # Windows PowerShell: $env:SSB_COOKIE="..."
  python ssb_collector.py --once --photos [--max-detail 40]

--photos 会下载户型图到 data/photos/，并把图片以 base64 内联进导出 JSON
（网站「台账 → 随申办数据导入」会上传到本人云存储并在卡片/明细显示）。
输出：data/ssb_export_YYYY-MM-DD.json（不含任何凭据、账号或个人身份）
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
CACHE = os.path.join(DATA, "ssb_cache.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
HOST = "https://zwdt.sh.gov.cn"
LIST_API = HOST + "/smzy/shspacelife/bzf/getProjectList"
NOTICE_API = HOST + "/smzy/shspacelife/bzf/getNotice"
DETAIL_API = HOST + "/smzy/shspacelife/bzf/hxInfoByProjectId"
PHOTO_API = HOST + "/smzy/shspacelife/bzf/getHxPhoto"
REFERER_LIST = HOST + "/smzy/sh_zf_onething_mobile/rent-house/assurance-find"
REFERER_DETAIL = HOST + "/smzy/sh_zf_onething_mobile/rent-house/assurance-info"

_last = [0.0]
_pace_lock = threading.Lock()


def pace():
    with _pace_lock:
        wait = _last[0] + 0.36 - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()


def get_cookie():
    ck = os.environ.get("SSB_COOKIE", "").strip()
    if not ck:
        sys.exit("未设置 SSB_COOKIE 环境变量。请在本机终端设置后再运行；本工具绝不代抓或保存 Cookie。")
    if "SESSION=" not in ck or "shspace_auth_token=" not in ck:
        sys.exit("SSB_COOKIE 看起来不完整（需包含 SESSION 与 shspace_auth_token）。")
    return ck


def post_form(url, fields, cookie, referer):
    pace()
    boundary = "----wbRadar" + str(int(time.time() * 1000))
    chunks = []
    for k, v in fields.items():
        chunks.append("--" + boundary + "\r\n")
        chunks.append('Content-Disposition: form-data; name="' + k + '"\r\n\r\n')
        chunks.append(str(v) + "\r\n")
    chunks.append("--" + boundary + "--\r\n")
    body = "".join(chunks).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "multipart/form-data; boundary=" + boundary,
        "Origin": HOST, "Referer": referer, "User-Agent": UA, "Cookie": cookie
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    if "data" not in j:
        m = str(j.get("message") or j.get("url") or j)
        code_s = str(j.get("code") or "")
        url_s = str(j.get("url") or "")
        if "查询次数" in m or "上限" in m:
            raise RuntimeError("随申办查询次数上限：" + m)
        if (any(w in (m + url_s).lower() for w in ("登录", "登陆", "会话", "token", "鉴权", "auth", "login", "未授权"))
                or code_s in ("401", "403", "-1")):
            raise RuntimeError("随申办会话失效或鉴权失败：" + m + "（Cookie 可能已失效，请在 Secrets/本机环境更新 SSB_COOKIE）")
        raise RuntimeError("随申办接口返回异常：" + m[:120])
    inner = j["data"]
    return json.loads(inner) if isinstance(inner, str) else inner


def fetch_list(cookie, page_size=500):
    param = {"districtId": "", "doorType": "", "rentHigh": "", "rentLow": "",
             "searchWord": "", "street": [], "supplyWay": "", "ringRdId": "",
             "orderBy": "", "isAsc": True}
    out = []
    page = 1
    size = max(50, min(1000, int(page_size or 500)))
    while True:
        body = post_form(LIST_API, {"params": json.dumps(
            {"pageNo": page, "pageSize": size, "param": param}, ensure_ascii=False)},
            cookie, REFERER_LIST)
        d = body.get("data") or {}
        res = d.get("results") or []
        total = int(d.get("totalCount") or 0)
        out.extend(res)
        if not res or len(res) < size or (total and page * size >= total):
            break
        page += 1
    return out


def fetch_notice(cookie):
    body = post_form(NOTICE_API, {"params": json.dumps(
        {"pageNo": 1, "pageSize": 100, "param": {"noticeId": ""}}, ensure_ascii=False)},
        cookie, REFERER_LIST)
    return (body.get("data") or {}).get("results") or []


def fetch_detail(pid, cookie):
    body = post_form(DETAIL_API, {"projectId": str(pid)}, cookie,
                     REFERER_DETAIL + "?projectId=" + str(pid) + "&supplyWay=2&isQingnian=0")
    return body.get("data") or {}


def fetch_photo(file_id, cookie):
    fid = str(file_id or "").strip()
    if not fid or not re.match(r"^[0-9a-zA-Z_-]{8,80}$", fid):
        return None
    pace()
    req = urllib.request.Request(PHOTO_API + "?doorTypeFileId=" + urllib.parse.quote(fid), headers={
        "Origin": HOST, "Referer": REFERER_DETAIL, "User-Agent": UA, "Cookie": cookie
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def collect_file_ids(detail):
    """兼容随申办详情的多种户型图结构，避免只扫顶层键导致一张图都抓不到。

    实测公开报表口径为 doorTypes:[{doorType:{...}, files:[{fileId, fileKind}]}]；
    随申办 hxInfoByProjectId 亦可能把图片放在 files / fileList / doorTypeFiles，
    或直接用 fileId / doorTypeFileId / photoId 字段。
    """
    found = []

    def take(v):
        if isinstance(v, str) and re.match(r"^[0-9a-zA-Z_-]{8,80}$", v.strip()) and v.strip() not in found:
            found.append(v.strip())

    def walk(node, depth=0):
        if depth > 6:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                lk = str(k).lower()
                if isinstance(v, str) and any(w in lk for w in ("fileid", "photoid", "file_id", "photo_id")):
                    take(v)
                elif v is not None and not isinstance(v, (str, int, float, bool)):
                    walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1)

    dts = (detail or {}).get("doorTypes") or (detail or {}).get("hxList") or []
    for dt in dts:
        if not isinstance(dt, dict):
            continue
        walk(dt.get("files") or dt.get("fileList") or dt.get("doorTypeFiles") or [])
        walk(dt.get("doorType") or {})
        walk({k: v for k, v in dt.items() if k not in ("files", "fileList", "doorTypeFiles", "doorType")})
    if not found:
        walk((detail or {}).get("files") or (detail or {}).get("fileList") or [])
    return found


def load_cache():
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except (OSError, ValueError):
        return {"details": {}, "photos": {}}


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="抓一轮并导出 JSON")
    ap.add_argument("--photos", action="store_true", help="同时下载户型图到 data/photos/")
    ap.add_argument("--max-detail", type=int, default=40, help="单轮最多拉多少个项目详情（默认40，控制风控）")
    ap.add_argument("--page-size", type=int, default=500, help="列表分页大小（50-1000，默认500）")
    args = ap.parse_args()
    if not args.once:
        ap.print_help()
        return

    cookie = get_cookie()
    cache = load_cache()
    print("[1/4] 抓取随申办项目列表…")
    rows = fetch_list(cookie, page_size=args.page_size)
    print("    项目/户型条目：%d" % len(rows))
    if not rows:
        sys.exit("随申办列表为空（Cookie 可能失效或被风控），中止导出，退出码 1。")
    print("[2/4] 抓取供应预告…")
    notices = fetch_notice(cookie)
    print("    预告：%d" % len(notices))

    # 只对本轮需要的项目拉详情：一档/二档区或有在线套数，按指纹变化才重拉
    focus = []
    seen_focus = set()
    for r in rows:
        dist = str(r.get("districtName") or r.get("district") or "")
        online = r.get("onlineFlatNum") or r.get("online") or 0
        rent_low = r.get("rentLow")
        try:
            hit_rent = rent_low is not None and float(rent_low) <= 8000
        except (TypeError, ValueError):
            hit_rent = False
        if (dist in ("杨浦区", "虹口区", "黄浦区", "静安区", "普陀区", "宝山区", "长宁区", "徐汇区", "浦东新区")
                or int(online or 0) > 0 or hit_rent):
            pid = str(r.get("projectId") or "")
            if pid and pid not in seen_focus:
                seen_focus.add(pid)
                sig = "%s|%s|%s|%s|%s" % (r.get("onlineFlatNum"), r.get("totalFlatNum"),
                                       r.get("rentLow"), r.get("rentHigh"), r.get("houseTypeName"))
                focus.append((pid, sig))
    print("[3/4] 详情候选 %d 个，本轮最多拉 %d 个…" % (len(focus), args.max_detail))
    details = {}
    for pid, sig in focus[:args.max_detail]:
        cached = cache["details"].get(pid)
        if cached and cached.get("sig") == sig:
            details[pid] = cached["data"]
            continue
        try:
            d = fetch_detail(pid, cookie)
            cache["details"][pid] = {"sig": sig, "data": d}
            details[pid] = d
        except Exception as exc:
            print("    详情失败 %s：%s" % (pid, str(exc)[:120]))
        if len(details) % 10 == 0:
            save_json(CACHE, cache)
    save_json(CACHE, cache)

    photo_files = {}
    photos_base64 = {}
    photo_meta = {"file_ids": 0, "downloaded": 0, "inlined": 0, "failed": 0,
                  "skipped_large": 0, "inline_limit_bytes": 8 * 1024 * 1024,
                  "single_limit_bytes": 400 * 1024}
    if args.photos:
        print("[4/4] 下载户型图（并内联到导出 JSON，供网站直接显示）…")
        os.makedirs(os.path.join(DATA, "photos"), exist_ok=True)
        all_ids = []
        for pid, d in details.items():
            for fid in collect_file_ids(d):
                if fid not in all_ids:
                    all_ids.append(fid)
        photo_meta["file_ids"] = len(all_ids)
        inlined_bytes = 0
        for fid in all_ids:
            local_rel = cache["photos"].get(fid)
            local_abs = os.path.join(BASE, local_rel) if local_rel else ""
            if not (local_abs and os.path.exists(local_abs)):
                try:
                    raw = fetch_photo(fid, cookie)
                    if not raw:
                        photo_meta["failed"] += 1
                        print("    图片为空 %s" % fid[:8])
                        continue
                    local_rel = "data/photos/" + fid + ".jpg"
                    local_abs = os.path.join(DATA, "photos", fid + ".jpg")
                    open(local_abs, "wb").write(raw)
                    cache["photos"][fid] = local_rel
                    photo_meta["downloaded"] += 1
                except Exception as exc:
                    photo_meta["failed"] += 1
                    print("    图片失败 %s：%s" % (fid[:8], str(exc)[:100]))
                    continue
            photo_files[fid] = local_rel
            size = os.path.getsize(local_abs)
            if size > photo_meta["single_limit_bytes"]:
                photo_meta["skipped_large"] += 1
                continue
            if inlined_bytes + size > photo_meta["inline_limit_bytes"]:
                photo_meta["skipped_large"] += 1
                continue
            import base64
            with open(local_abs, "rb") as f:
                photos_base64[fid] = "data:image/jpeg;base64," + base64.b64encode(f.read()).decode("ascii")
            inlined_bytes += size
            photo_meta["inlined"] += 1
        save_json(CACHE, cache)
        print("    户型图：fileId %d 个 / 本轮新下载 %d 张 / 内联 %d 张 / 失败 %d 张 / 超限未内联 %d 张" % (
            photo_meta["file_ids"], photo_meta["downloaded"], photo_meta["inlined"],
            photo_meta["failed"], photo_meta["skipped_large"]))

    today = dt.datetime.now().strftime("%Y-%m-%d")
    export = {
        "exported_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source": "ssb_local_collector",
        "project_rows": rows,
        "notices": notices,
        "details": details,
        "photo_files": photo_files,
        "photos_base64": photos_base64,
        "photo_meta": photo_meta,
        "_note": "本文件不含任何 Cookie、token 或个人身份信息，可导入换房作战台网站；photos_base64 为户型图 base64，仅本机采集产生。"
    }
    out = os.path.join(DATA, "ssb_export_%s.json" % today)
    save_json(out, export)
    print("导出完成：%s（%d 条列表 / %d 条预告 / %d 个项目详情 / %d 张内联图片）" % (
        out, len(rows), len(notices), len(details), photo_meta["inlined"]))
    print("请在网站「台账 → 随申办数据导入」选择此文件导入。")


if __name__ == "__main__":
    main()
