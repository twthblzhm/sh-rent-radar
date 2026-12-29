#!/usr/bin/env python3
"""One-off byte-exact repair for transcription drift in pushed files; self-verifying via SHA-256."""
import hashlib
import pathlib
import sys

ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1]

EXPECTED = {
    "housing-radar-web/lease_collector.py": "818ffd3301245eab8d69d1a5591618ea88aa13e48776b9eb8f433cd817b2955b",
    "housing-radar-web/app.js": "941e29f31a31409a7f0a701a9ac53e5ef873b0b20ad4caf755cdc643f0a9dba2",
}


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def repair_lease(raw):
    lines = raw.splitlines(keepends=True)
    n1 = n2 = 0
    out = []
    for line in lines:
        if line.startswith(b"PDPHOTO_RE = re.compile(") and b"&<>" not in line:
            assert line.count(b"<>]+)") == 1, "PDPHOTO_RE pattern not unique"
            line = line.replace(b"<>]+)", b"&<>]+)", 1)
            n1 += 1
        elif line.lstrip().startswith(b"badges = [clean(x) for x in re.findall(") and b'[^"]+">(' not in line:
            assert line.count(b'[^"]+>(') == 1, "badge pattern not unique"
            line = line.replace(b'[^"]+>(', b'[^"]+">(', 1)
            n2 += 1
        out.append(line)
    res = b"".join(out)
    print("lease repairs:", n1, n2, "delta_bytes:", len(res) - len(raw))
    assert n1 == 1 and n2 == 1, (n1, n2)
    return res


def repair_appjs(raw):
    lines = raw.splitlines(keepends=True)
    idxs = []
    for i in range(1, len(lines)):
        if lines[i].strip() == b"});" and lines[i - 1].lstrip().startswith(b"msg(") and lines[i - 1].rstrip().endswith(b", false);"):
            idxs.append(i)
    print("app.js candidate idxs:", [i + 1 for i in idxs])
    assert len(idxs) == 1, idxs
    i = idxs[0]
    lines[i] = lines[i].replace(b"});", b"};", 1)
    return b"".join(lines)


def main():
    p1 = ROOT / "housing-radar-web/lease_collector.py"
    p2 = ROOT / "housing-radar-web/app.js"
    b1 = repair_lease(p1.read_bytes())
    b2 = repair_appjs(p2.read_bytes())
    h1, h2 = sha256(b1), sha256(b2)
    print("lease sha256:", h1)
    print("app.js sha256:", h2)
    assert h1 == EXPECTED["housing-radar-web/lease_collector.py"], "lease sha256 mismatch after repair"
    assert h2 == EXPECTED["housing-radar-web/app.js"], "app.js sha256 mismatch after repair"
    p1.write_bytes(b1)
    p2.write_bytes(b2)
    print("BYTE-EXACT REPAIR VERIFIED OK")


if __name__ == "__main__":
    main()
