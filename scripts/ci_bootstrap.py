#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub Actions 首次引导：从现有站点（凭公开分享码）取回采集脚本与全部图片。

之后这两部分会由工作流提交回仓库，后续运行不再需要本脚本重复下载。
"""
import concurrent.futures
import glob
import http.cookiejar
import json
import os
import sys
import urllib.request

BASE = os.environ.get("SHARE_BASE", "https://sh-rent-radar.app.workbuddy.host").rstrip("/")
CODE = os.environ.get("SHARE_CODE", "54I7FOAJ6P")
ROOT = os.getcwd()
WEB = os.path.join(ROOT, "housing-radar-web")
PHOTOS = os.path.join(WEB, "data", "photos")

cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
op.addheaders = [("User-Agent", "Mozilla/5.0 (X11; Linux x86_64) rent-radar-ci")]


def fetch(url, timeout=60):
    return op.open(url, timeout=timeout).read()


def ensure_session():
    try:
        fetch(BASE + "/?sharecode=" + CODE, timeout=30).read()
        return True
    except Exception as exc:
        print("sharecode session failed:", exc)
        return False


def ensure_code():
    os.makedirs(WEB, exist_ok=True)
    for fn in ("lease_collector.py", "ssb_collector.py"):
        p = os.path.join(WEB, fn)
        if os.path.exists(p) and os.path.getsize(p) > 3000:
            print("code ok:", fn, os.path.getsize(p))
            continue
        try:
            b = fetch(BASE + "/" + fn)
            if len(b) < 3000:
                raise RuntimeError("too small: %d" % len(b))
            open(p, "wb").write(b)
            print("code fetched:", fn, len(b))
        except Exception as exc:
            print("code fetch failed:", fn, exc)
            sys.exit(1)


def ensure_photos():
    os.makedirs(PHOTOS, exist_ok=True)
    try:
        idx = json.loads(fetch(BASE + "/data/photo_index.json").decode("utf-8"))
    except Exception as exc:
        print("photo_index fetch failed:", exc)
        return
    fids = set()
    for pid, v in (idx or {}).items():
        for k in ("plans", "images", "pdphotos"):
            for f in (v.get(k) or []):
                if f:
                    fids.add(str(f))
    todo = [f for f in sorted(fids)
            if not (os.path.exists(os.path.join(PHOTOS, f + ".jpg"))
                    and os.path.getsize(os.path.join(PHOTOS, f + ".jpg")) > 500)]
    print("photos: index=%d local=%d todo=%d" % (
        len(fids), len(glob.glob(os.path.join(PHOTOS, "*.jpg"))), len(todo)))
    if not todo:
        return

    def one(fid):
        p = os.path.join(PHOTOS, fid + ".jpg")
        try:
            b = fetch("%s/data/photos/%s.jpg" % (BASE, fid), timeout=45)
            if b and len(b) > 500:
                open(p, "wb").write(b)
                return 1
        except Exception:
            pass
        return 0

    ok = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        for i, r in enumerate(pool.map(one, todo), 1):
            ok += r
            if i % 500 == 0:
                print("photos %d / %d ok=%d" % (i, len(todo), ok))
    print("photos downloaded: %d / %d" % (ok, len(todo)))


if __name__ == "__main__":
    if not ensure_session():
        print("continue without session? code/photos may fail")
    ensure_code()
    ensure_photos()
