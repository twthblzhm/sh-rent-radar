import datetime
import json
import os
import re
import sys

base = os.path.dirname(os.path.abspath(__file__))
root = os.path.dirname(base)
sys.path.insert(0, base)

import lease_collector as lc  # noqa: E402


def redact(s, ck):
    s = str(s)
    if ck:
        s = s.replace(ck, "***")
    s = re.sub(r"(SESSION=)[^;\s]+", r"\1***", s)
    s = re.sub(r"(shspace_auth_token=)[^;\s]+", r"\1***", s)
    return s[:300]


def dedup_first(cookie):
    seen = set()
    out = []
    for part in cookie.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        k = part.split("=", 1)[0].strip()
        if k in seen:
            continue
        seen.add(k)
        out.append(part)
    return "; ".join(out)


def try_fetch(ck):
    r = {}
    try:
        notices = lc.fetch_ssb_notices(ck)
        r["notices_ok"] = True
        r["notice_count"] = len(notices)
        r["sample"] = [
            {"noticeId": n.get("noticeId"), "name": n.get("projectName"), "plan": str(n.get("planSupplyDate") or "")[:10]}
            for n in notices[:3]
        ]
    except Exception as e:
        r["notices_ok"] = False
        r["notice_error"] = type(e).__name__ + ": " + redact(e, ck)
    try:
        rows = lc.fetch_ssb_list(ck)
        r["list_ok"] = True
        r["list_count"] = len(rows)
    except Exception as e:
        r["list_ok"] = False
        r["list_error"] = type(e).__name__ + ": " + redact(e, ck)
    return r


def main():
    raw = os.environ.get("SSB_COOKIE", "") or ""
    cleaned = lc.clean_cookie(raw)
    deduped = dedup_first(cleaned)
    names = []
    for p in cleaned.split(";"):
        if "=" in p:
            names.append(p.split("=", 1)[0].strip())
    res = {
        "checked_at_bj": (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
        "cookie_names": names,
        "as_is_duplicates": try_fetch(cleaned),
        "dedup_keep_first": try_fetch(deduped),
        "pushplus_secret_present": bool((os.environ.get("PUSHPLUS_TOKEN") or "").strip()),
    }
    os.makedirs(os.path.join(root, "status"), exist_ok=True)
    with open(os.path.join(root, "status", "ssb_probe.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("PROBE V4 DONE")


if __name__ == "__main__":
    main()
