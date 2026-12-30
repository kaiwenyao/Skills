"""Offline self-check: python3 scripts/test_magnet.py"""
import argparse, hashlib, tempfile
from pathlib import Path
import magnet as m

info = b"d6:lengthi5e4:name5:a.iso12:piece lengthi1e6:pieces20:" + b"x" * 20 + b"e"
raw = b"d8:announce9:http://t/4:info" + info + b"8:url-list9:http://w/e"
r = m.parse_torrent(raw, "https://x/a.torrent")
assert r["magnet"] == f"magnet:?xt=urn:btih:{hashlib.sha1(info).hexdigest()}&dn=a.iso&tr=http%3A%2F%2Ft%2F&ws=http%3A%2F%2Fw%2F"
for bad in (b"<html>no</html>", b"", b"d4:info", raw[:60]):
    try:
        m.parse_torrent(bad, "u")
        raise SystemExit(f"accepted {bad!r}")
    except m.MagnetError:
        pass
with tempfile.TemporaryDirectory() as d:
    a = argparse.Namespace(name="../a/b", magnet=r["magnet"], page="p", torrent=None, license=None, out=d)
    one, two = Path(m.save(a)["saved"]), Path(m.save(a)["saved"])
    assert one != two and one.parent == two.parent == Path(d) and r["magnet"] in one.read_text(encoding="utf-8")
print("ok")
