#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将维护源合并为单文件 index.html（内联 CSS/JS 与内置基础数据包）
可在 CI 新 checkout 环境安全运行：若 data/base_pack.json 尚未由采集器生成，使用空兜底包。"""
import json
import os
import re
import shutil
import subprocess
import tempfile

BASE = os.path.dirname(os.path.abspath(__file__))


def read(name):
    return open(os.path.join(BASE, name), encoding="utf-8").read()


def main():
    html = read("template.html")
    css = read("style.css")
    cfg = read("config.js")
    app = read("app.js")
    ids = set(re.findall(r'id="([^"]+)"', html)) | set(re.findall(r'id="([^"]+)"', app))
    used = set(re.findall(r'\$\("([^"]+)"\)', app))
    missing = used - ids
    assert not missing, "缺失 DOM 元素: %s" % sorted(missing)
    assert "</script" not in app.lower(), "app.js 含 </script> 字面量"

    node = shutil.which("node")
    if node:
        tmp_js = os.path.join(BASE, "_app_syntax_check.js")
        try:
            with open(tmp_js, "w", encoding="utf-8") as f:
                f.write(app)
            r = subprocess.run([node, "--check", tmp_js], capture_output=True, text=True)
            assert r.returncode == 0, "app.js JS 语法检查失败: %s" % (r.stderr or r.stdout)
        finally:
            if os.path.exists(tmp_js):
                os.remove(tmp_js)

    bp_path = os.path.join(BASE, "data", "base_pack.json")
    if os.path.exists(bp_path):
        pack = read("data/base_pack.json")
        try:
            d = json.loads(pack)
        except ValueError:
            d = {"project_rows": [], "notices": [], "exported_at": "fallback", "pack_version": 5}
            pack = json.dumps(d, ensure_ascii=False)
    else:
        d = {"pack_version": 5, "exported_at": "static", "snapshot_at": "",
             "source_label": "公开模式", "projects": 0, "door_types": 0,
             "project_rows": [], "notices": [], "pd_projects": 0}
        pack = json.dumps(d, ensure_ascii=False)
    pack_safe = pack.replace("<", "\\u003c")

    html = html.replace('<link rel="stylesheet" href="style.css">', "<style>\n" + css + "\n</style>")
    html = html.replace('<script src="config.js"></script>', "<script>\n" + cfg + "\n</script>")
    html = html.replace('<script src="app.js"></script>', "<script>\n" + app + "\n</script>")
    html = html.replace("__BASE_PACK__", pack_safe)
    assert "href=\"style.css\"" not in html and "src=\"app.js\"" not in html and "__BASE_PACK__" not in html
    out = os.path.join(BASE, "index.html")
    open(out, "w", encoding="utf-8").write(html)
    print("合并完成：%d 字节｜基础数据 %d 条项目 / %d 条预告 / %s" % (
        len(html), len(d.get("project_rows") or []), len(d.get("notices") or []), d.get("exported_at", "")))


if __name__ == "__main__":
    main()
