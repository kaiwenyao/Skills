"""Offline self-check: python3 scripts/test_magnet.py"""
import argparse
import hashlib
import tempfile
from pathlib import Path

import magnet as m

# --- .torrent parsing and magnet construction ---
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

# --- fuzzy TPB search filtering ---
assert m.matches_title("Weathering.with.You.2019.1080p.BluRay", "Weathering with You 2019")
assert not m.matches_title("You.Can.See.Everything.2026.1080p", "Weathering with You 2026")
assert m.matches_title("Harry Potter and the Philosophers Stone S01E01 1080p", "Harry Potter S01E01")
assert m.is_excluded("Harry Potter Wizards of Baking S01E03", ["Wizards of Baking"])
assert not m.matches_title("Harry Potter Wizards of Baking S01E03", "Harry Potter and the Philosophers Stone S01E03")

# --- Pirate Bay JSON ---
tpb = [
    {"id": "0", "name": "No results returned", "info_hash": "0" * 40, "seeders": "0"},
    {"id": "1", "name": "Suzume 2022 1080p Japanese WEB-DL HEVC x265 5.1 BONE", "info_hash": "5441C36C12D343DD6DEAEAA47F30B81C44A217CC",
     "size": str(1825361101), "seeders": "102", "leechers": "5", "added": "1790000000", "category": "207", "username": "BONE", "status": "vip"},
    {"id": "2", "name": "Suzume 2022 1080p BluRay", "info_hash": "a" * 40, "size": "1000000000",
     "seeders": "10", "leechers": "2", "added": "1780000000", "category": "207"},
]
rows = m.parse_tpb(tpb, 5)
assert [x["id"] for x in rows] == ["1", "2"]
assert [x["id"] for x in m.parse_tpb(tpb, 5, kind="movies")] == ["1", "2"]
assert m.parse_tpb(tpb, 5, kind="tv") == []
assert rows[0]["seeders"] == 102 and rows[0]["size"] == "1.70 GiB"
assert rows[0]["magnet"].startswith("magnet:?xt=urn:btih:5441c36c12d343dd6deaeaa47f30b81c44a217cc&dn=Suzume")
assert rows[0]["page"] == "https://thepiratebay.org/description.php?id=1"

# --- Nyaa rows ---
nyaa_html = """
<tr class="danger">
  <td><a href="/?c=1_2" title="Anime - English-translated"><img></a></td>
  <td colspan="2"><a href="/view/1688954#comments">4</a>
    <a href="/view/1688954" title="ignored">[Anime Time] Suzume No Tojimari [1080p][HEVC 10bit x265][AAC][Multi Sub]</a></td>
  <td class="text-center"><a href="/download/1688954.torrent"></a>
    <a href="magnet:?xt=urn:btih:9ac4d0376599a96734d2264db0e5cd9ec8127538&amp;dn=Suzume&amp;tr=udp%3A%2F%2Ftracker.example%3A80"></a></td>
  <td class="text-center">2.5 GiB</td>
  <td class="text-center" data-timestamp="1688324650">2023-07-02 19:04</td>
  <td class="text-center">85</td><td class="text-center">0</td><td class="text-center">30107</td>
</tr>
"""
nyaa_rows = m.parse_nyaa_rows(nyaa_html)
assert len(nyaa_rows) == 1
assert len(m.parse_nyaa_rows(nyaa_html, kind="anime")) == 1
assert m.parse_nyaa_rows(nyaa_html, kind="tv") == []
n = nyaa_rows[0]
assert n["id"] == 1688954 and n["seeders"] == 85 and n["completed"] == 30107
assert n["size"] == "2.5 GiB" and n["category"] == "Anime - English-translated"
assert n["info_hash"] == "9ac4d0376599a96734d2264db0e5cd9ec8127538" and "&amp;" not in n["magnet"]

# --- DMHY RSS: base32 info hash normalized to hex, trackers kept ---
dmhy_rss = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><item>
<title>[Prejudice-Studio] 铃芽之旅 Suzume no Tojimari [简体内嵌]</title>
<link>http://share.dmhy.org/topics/view/708332.html</link>
<pubDate>Tue, 02 Dec 2025 13:02:48 +0800</pubDate>
<enclosure url="magnet:?xt=urn:btih:VDH6S2WXXDSVJ3WO7NH3L6XKLGMM66MJ&amp;dn=&amp;tr=udp%3A%2F%2Ftracker.example%3A80" type="application/x-bittorrent"/>
<author>MoYuanCN</author><category>動畫</category>
</item></channel></rss>""".encode()
d_rows = m.parse_dmhy_feed(dmhy_rss)
assert len(d_rows) == 1
assert d_rows[0]["info_hash"] == "a8cfe96ad7b8e554eecefb4fb5faea5998cf7989"
assert d_rows[0]["magnet"].startswith("magnet:?xt=urn:btih:a8cfe96ad7b8e554eecefb4fb5faea5998cf7989&dn=")
assert d_rows[0]["page"].startswith("https://share.dmhy.org/") and d_rows[0]["seeders"] is None

# --- ACG.RIP RSS ---
acg_rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torrent="http://xmlns.ezrss.it/0.1/"><channel><item>
<title>[Prejudice-Studio] 铃芽之旅 [1080P][简体内嵌]</title>
<link>https://acg.rip/t/342991</link><pubDate>Tue, 02 Dec 2025 04:59:58 +0000</pubDate>
<enclosure url="https://acg.rip/t/342991.torrent" type="application/x-bittorrent"/>
<torrent:contentLength>2306346220</torrent:contentLength>
</item></channel></rss>""".encode()
a_rows = m.parse_acg_feed(acg_rss)
assert len(a_rows) == 1 and a_rows[0]["size_mb"] == 2306 and a_rows[0]["torrent"].endswith(".torrent")

# --- magnet/size helpers ---
assert m.parse_size("806.29 MiB") == int(806.29 * 1024 * 1024)
assert m.extract_infohash("magnet:?xt=urn:btih:VDH6S2WXXDSVJ3WO7NH3L6XKLGMM66MJ") == "a8cfe96ad7b8e554eecefb4fb5faea5998cf7989"
assert m.normalize_magnet("magnet:?xt=urn:btih:VDH6S2WXXDSVJ3WO7NH3L6XKLGMM66MJ&tr=udp%3A%2F%2Ft%3A80", "片名").startswith(
    "magnet:?xt=urn:btih:a8cfe96ad7b8e554eecefb4fb5faea5998cf7989&dn=")

# --- save: never overwrite, optional metadata, base32 accepted ---
with tempfile.TemporaryDirectory() as d:
    a = argparse.Namespace(name="../a/b", magnet=r["magnet"], page="https://example.test/p",
                           source="example", size="2.5 GiB", seeders=10, leechers=2, note="中英字幕",
                           torrent=None, license=None, out=d)
    one, two = Path(m.save(a)["saved"]), Path(m.save(a)["saved"])
    text = one.read_text(encoding="utf-8")
    assert one != two and one.parent == two.parent == Path(d)
    assert r["magnet"] in text and "做种: 10 / 下载: 2" in text and "备注: 中英字幕" in text
    b = argparse.Namespace(name="base32", magnet="magnet:?xt=urn:btih:VDH6S2WXXDSVJ3WO7NH3L6XKLGMM66MJ",
                           page="p", source=None, size=None, seeders=None, leechers=None, note=None,
                           torrent=None, license=None, out=d)
    assert Path(m.save(b)["saved"]).exists()
print("ok")
