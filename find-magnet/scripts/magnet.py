#!/usr/bin/env python3
"""Find legally shared torrents and save magnet links. Standard library only.

  magnet.py search  --title "Night of the Living Dead" [--type movies] [--year 1968] [--limit 8]
  magnet.py torrent URL                      turn a project's official .torrent into a magnet link
  magnet.py save    --name NAME --magnet MAGNET --page URL [--torrent URL] [--license TEXT] [--out DIR]
"""
import argparse, hashlib, json, re, sys, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
IA_TRACKERS = ["http://bt1.archive.org:6969/announce", "http://bt2.archive.org:6969/announce"]
AT_TRACKERS = ["https://academictorrents.com/announce.php"]
quote = urllib.parse.quote


class MagnetError(Exception):
    pass


def http(url):
    if not url.startswith("https://"):
        raise MagnetError("只接受 https 地址")
    req = urllib.request.Request(url, headers={"User-Agent": "magnet-finder/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            body = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise MagnetError(f"HTTP {e.code}")
    except OSError as e:
        raise MagnetError(f"连接失败: {getattr(e, 'reason', e)}")
    if len(body) > MAX_BYTES:
        raise MagnetError("响应超过 50 MB，已放弃")
    return body


def magnet(infohash, name, trackers=(), webseeds=()):
    return (f"magnet:?xt=urn:btih:{infohash}&dn={quote(name, safe='')}"
            + "".join(f"&tr={quote(t, safe='')}" for t in trackers)
            + "".join(f"&ws={quote(w, safe='')}" for w in webseeds))


def words(s):
    return re.findall(r"\w+", s.lower())


def search_archive(title, kind, year, limit):
    base = f'title:({" AND ".join(words(title))}) AND format:"Archive BitTorrent"'
    if kind:
        base += f" AND mediatype:{kind}"
    if year:
        base += f" AND year:{year}"

    def ask(query, rows):
        params = {"q": query, "rows": rows, "output": "json", "sort[]": "downloads desc",
                  "fl[]": "identifier,title,year,creator,btih,licenseurl,rights,item_size,downloads,mediatype"}
        return json.loads(http("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(params)))["response"]

    # Anyone can upload here, so only items that state a licence are returned; the rest are just counted.
    found = ask(base + " AND licenseurl:*", limit)
    hidden = ask(base + " AND NOT licenseurl:*", 0)["numFound"]
    results = []
    for d in found["docs"]:
        if not d.get("btih"):
            continue
        ident, name = d["identifier"], str(d.get("title", d["identifier"]))
        results.append({
            "source": "archive.org", "title": name, "year": d.get("year"), "creator": d.get("creator"),
            "type": d.get("mediatype"), "license": d.get("licenseurl"), "rights": d.get("rights"),
            "size_mb": round(d.get("item_size", 0) / 1e6), "downloads": d.get("downloads"),
            "page": f"https://archive.org/details/{ident}",
            "torrent": f"https://archive.org/download/{ident}/{ident}_archive.torrent",
            "magnet": magnet(d["btih"], name, IA_TRACKERS, ["https://archive.org/download/"])})
    return results, f"找到 {found['numFound']} 条有授权声明的；另有 {hidden} 条没有授权声明，未列出"


def search_academic(title, limit):
    need, results = set(words(title)), []
    for it in ET.fromstring(http("https://academictorrents.com/database.xml")).iter("item"):
        name, h = it.findtext("title", ""), it.findtext("infohash", "")
        if need <= set(words(name)) and re.fullmatch(r"[0-9a-f]{40}", h):
            results.append({
                "source": "academictorrents.com", "title": name, "type": it.findtext("category"), "license": None,
                "size_mb": round(int(it.findtext("size") or 0) / 1e6),
                "page": f"https://academictorrents.com/details/{h}",
                "torrent": f"https://academictorrents.com/download/{h}.torrent",
                "magnet": magnet(h, name, AT_TRACKERS)})
    return results[:limit], f"找到 {len(results)} 条"


def search(a):
    if not words(a.title):
        raise MagnetError("片名为空")
    jobs = {"archive.org": (search_archive, a.title, a.type, a.year, a.limit)}
    if a.type in (None, "data", "texts"):
        jobs["academictorrents.com"] = (search_academic, a.title, a.limit)
    out = {"sources": {}, "results": []}
    with ThreadPoolExecutor() as pool:
        futures = {name: pool.submit(*job) for name, job in jobs.items()}
        for name, f in futures.items():
            try:
                rows, out["sources"][name] = f.result()
                out["results"] += rows
            except (MagnetError, ValueError, KeyError, ET.ParseError) as e:
                out["sources"][name] = f"查询失败: {e}"
    return out


def bdecode(b, i=0, spans=None):
    """Return (value, end). `spans` receives the byte range of each top-level dict value."""
    c = b[i:i + 1]
    if c == b"i":
        end = b.index(b"e", i)
        return int(b[i + 1:end]), end + 1
    if c in (b"l", b"d"):
        items, i = [], i + 1
        while b[i:i + 1] != b"e":
            start = i
            v, i = bdecode(b, i)
            if spans is not None and len(items) % 2:
                spans[items[-1]] = (start, i)
            items.append(v)
        return (items if c == b"l" else dict(zip(items[::2], items[1::2]))), i + 1
    colon = b.index(b":", i)
    end = colon + 1 + int(b[i:colon])
    if not colon < end <= len(b):
        raise ValueError("字符串长度不对")
    return b[colon + 1:end], end


def parse_torrent(raw, url):
    spans = {}
    try:
        meta, _ = bdecode(raw, 0, spans)
        info = meta[b"info"]
        name = info[b"name"].decode("utf-8", "replace")
        if b"pieces" not in info:
            raise MagnetError("只有 v2 哈希的种子，请直接给用户 .torrent 地址")
        tiers = meta.get(b"announce-list") or [[meta[b"announce"]] if b"announce" in meta else []]
        trackers = list(dict.fromkeys(t.decode() for tier in tiers for t in tier))
        seeds = meta.get(b"url-list") or []
        seeds = [s.decode() for s in ([seeds] if isinstance(seeds, bytes) else seeds)]
        size = info.get(b"length") or sum(f[b"length"] for f in info.get(b"files", []))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise MagnetError("这个地址返回的不是有效的 .torrent 文件")
    start, end = spans[b"info"]
    return {"title": name, "size_mb": round(size / 1e6), "torrent": url,
            "magnet": magnet(hashlib.sha1(raw[start:end]).hexdigest(), name, trackers, seeds)}


def save(a):
    if not re.match(r"magnet:\?xt=urn:btih:[0-9a-fA-F]{40}(&|$)", a.magnet):
        raise MagnetError("磁力链接不完整")
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", a.name).strip(" .")[:80] or "magnet"
    lines = [a.name, f"来源页面: {a.page}"]
    if a.license:
        lines.append(f"授权: {a.license}")
    if a.torrent:
        lines.append(f"种子文件: {a.torrent}")
    body = "\n".join(lines + ["", a.magnet, ""])
    n = 1
    while True:
        path = out / (f"{stem}.magnet.txt" if n == 1 else f"{stem} ({n}).magnet.txt")
        try:
            with path.open("x", encoding="utf-8") as f:   # "x": never overwrite the user's file
                f.write(body)
            return {"saved": str(path)}
        except FileExistsError:
            n += 1


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("--title", required=True)
    s.add_argument("--type", choices=["movies", "software", "audio", "texts", "data"])
    s.add_argument("--year", type=int)
    s.add_argument("--limit", type=int, default=8)
    t = sub.add_parser("torrent")
    t.add_argument("url")
    v = sub.add_parser("save")
    for name in ("name", "magnet", "page"):
        v.add_argument(f"--{name}", required=True)
    v.add_argument("--torrent")
    v.add_argument("--license")
    v.add_argument("--out", default="~/Downloads")
    a = p.parse_args()
    try:
        result = search(a) if a.cmd == "search" else save(a) if a.cmd == "save" else parse_torrent(http(a.url), a.url)
    except MagnetError as e:
        sys.exit(f"错误: {e}")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
