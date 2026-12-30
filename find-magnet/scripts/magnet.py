#!/usr/bin/env python3
"""Find torrents, inspect releases, and save magnet links. Standard library only.

  magnet.py search  --title "Suzume" [--alt "铃芽之旅"] [--year 2022] [--type anime]
                    [--source auto|all|thepiratebay,nyaa,dmhy,acg,archive,academic] [--limit 8]
  magnet.py inspect URL                      release details and file list for a TPB or Nyaa page
  magnet.py torrent URL                      turn a project's official .torrent into a magnet link
  magnet.py save    --name NAME --magnet MAGNET --page URL [--source TEXT] [--size TEXT]
                    [--seeders N] [--leechers N] [--note TEXT] [--torrent URL] [--license TEXT] [--out DIR]
"""
import argparse
import base64
import gzip
import hashlib
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) magnet-finder/2.0"
MAX_BYTES = 50 * 1024 * 1024
IA_TRACKERS = ["http://bt1.archive.org:6969/announce", "http://bt2.archive.org:6969/announce"]
AT_TRACKERS = ["https://academictorrents.com/announce.php"]
TPB_TRACKERS = [
    "udp://tracker.opentrackr.org:1337",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.bittor.pw:1337/announce",
    "udp://public.popcorn-tracker.org:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://exodus.desync.com:6969",
    "udp://open.demonii.com:1337/announce",
    "udp://glotorrents.pw:6969/announce",
    "udp://tracker.coppersurfer.tk:6969",
    "udp://torrent.gresille.org:80/announce",
    "udp://p4p.arenabg.com:1337",
    "udp://tracker.internetwarriors.net:1337",
]
TPB_CATEGORIES = {
    "101": "Audio > Music", "102": "Audio > Audio books", "103": "Audio > Sound clips",
    "104": "Audio > FLAC", "105": "Audio > Other", "199": "Audio > Other",
    "201": "Video > Movies", "202": "Video > Movies DVDR", "203": "Video > Music videos",
    "204": "Video > Movie clips", "205": "Video > TV shows", "206": "Video > Handheld",
    "207": "Video > HD Movies", "208": "Video > HD TV-Shows", "209": "Video > 3D",
    "210": "Video > CAM/TS", "211": "Video > UHD/4K Movies", "212": "Video > UHD/4K TV",
    "299": "Video > Other", "301": "Applications > Windows", "302": "Applications > Mac",
    "303": "Applications > UNIX", "304": "Applications > Handheld", "305": "Applications > IOS",
    "306": "Applications > Android", "399": "Applications > Other", "401": "Games > PC",
    "402": "Games > Mac", "403": "Games > PSx", "404": "Games > XBOX360", "405": "Games > Wii",
    "406": "Games > Handheld", "407": "Games > IOS", "408": "Games > Android",
    "499": "Games > Other", "601": "Other > E-books", "602": "Other > Comics",
    "603": "Other > Pictures", "604": "Other > Covers", "605": "Other > Physibles",
    "606": "Other > Other",
}
ACG_SIZE = "{http://xmlns.ezrss.it/0.1/}contentLength"
ARCHIVE_MEDIA = {"movies": "movies", "tv": "movies", "anime": "movies", "games": "software",
                 "software": "software", "audio": "audio", "texts": "texts", "data": "data"}
ALL_SOURCES = ["thepiratebay", "nyaa", "dmhy", "acg", "archive", "academic"]
SOURCE_NAMES = {"thepiratebay": "thepiratebay.org", "nyaa": "nyaa.si", "dmhy": "dmhy.org",
                "acg": "acg.rip", "archive": "archive.org", "academic": "academictorrents.com"}
SOURCE_ALIASES = {
    "tpb": "thepiratebay", "thepiratebay": "thepiratebay", "thepiratebay.org": "thepiratebay",
    "piratebay": "thepiratebay", "nyaa": "nyaa", "nyaa.si": "nyaa", "dmhy": "dmhy",
    "dmhy.org": "dmhy", "acg": "acg", "acg.rip": "acg", "acgrip": "acg",
    "archive": "archive", "archive.org": "archive", "academic": "academic",
    "academictorrents": "academic", "academictorrents.com": "academic",
}
quote = urllib.parse.quote


class MagnetError(Exception):
    pass


def http(url, headers=None):
    if not url.startswith("https://"):
        raise MagnetError("只接受 https 地址")
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Encoding": "gzip", **(headers or {})
    })
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            body = r.read(MAX_BYTES + 1)
            encoding = (r.headers.get("Content-Encoding") or "").lower()
    except urllib.error.HTTPError as e:
        raise MagnetError(f"HTTP {e.code}")
    except OSError as e:
        raise MagnetError(f"连接失败: {getattr(e, 'reason', e)}")
    if len(body) > MAX_BYTES:
        raise MagnetError("响应超过 50 MB，已放弃")
    try:
        if encoding == "gzip":
            body = gzip.decompress(body)
        elif encoding == "deflate":
            try:
                body = zlib.decompress(body)
            except zlib.error:
                body = zlib.decompress(body, -zlib.MAX_WBITS)
    except (OSError, zlib.error) as e:
        raise MagnetError(f"响应解压失败: {e}")
    return body


def text_page(url):
    return http(url).decode("utf-8", "replace")


def strip_tags(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def first(pattern, text, default=""):
    match = re.search(pattern, text or "", re.S)
    return match.group(1) if match else default


def clean_description(raw):
    s = html.unescape(raw or "")
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_size(value):
    """'2.5 GiB' / '806.29 MiB' -> bytes. Returns None when unknown."""
    m = re.fullmatch(r"\s*([\d.]+)\s*([KMGTP]?i?B|B)\s*", value or "", re.I)
    if not m:
        return None
    units = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12,
             "KIB": 1024, "MIB": 1024 ** 2, "GIB": 1024 ** 3, "TIB": 1024 ** 4}
    try:
        return int(float(m.group(1)) * units[m.group(2).upper()])
    except (ValueError, KeyError):
        return None


def fmt_size(num_bytes):
    if not num_bytes:
        return None
    if num_bytes >= 2 ** 30:
        return f"{num_bytes / 2 ** 30:.2f} GiB"
    if num_bytes >= 2 ** 20:
        return f"{num_bytes / 2 ** 20:.1f} MiB"
    if num_bytes >= 2 ** 10:
        return f"{num_bytes / 2 ** 10:.1f} KiB"
    return f"{num_bytes} B"


def magnet(infohash, name, trackers=(), webseeds=()):
    return (f"magnet:?xt=urn:btih:{infohash.lower()}&dn={quote(name, safe='')}"
            + "".join(f"&tr={quote(t, safe='')}" for t in trackers)
            + "".join(f"&ws={quote(w, safe='')}" for w in webseeds))


def extract_infohash(raw):
    match = re.search(r"xt=urn:btih:([0-9A-Za-z]+)", raw or "")
    if not match:
        return ""
    value = match.group(1)
    if len(value) == 32:
        try:
            return base64.b32decode(value.upper()).hex()
        except (ValueError, base64.binascii.Error):
            return value.lower()
    return value.lower()


def normalize_magnet(raw, name):
    """Normalize a page's magnet (including base32 hashes) to a hex-hash magnet."""
    infohash = extract_infohash(raw)
    if not infohash:
        return raw
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)
    return magnet(infohash, name, query.get("tr", []), query.get("ws", []))


def date_from_epoch(value):
    n = to_int(value)
    return datetime.fromtimestamp(n, timezone.utc).isoformat() if n else None


def rfc_date(value):
    try:
        return parsedate_to_datetime(value).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return value or None


def words(s):
    return re.findall(r"\w+", s.lower())


def matches_title(title, query):
    """Every meaningful query word must appear in the release name.

    The Pirate Bay's search is fuzzy (searching 'Weathering with You' also returns
    unrelated titles containing 'You'), so every index adapter filters before sorting.
    """
    need = words(query)
    if not need:
        return False
    have = set(words(title))
    compact = "".join(words(title))
    return all(word in have or word in compact for word in need)


def is_excluded(title, excludes=()):
    return any(matches_title(title, phrase) for phrase in (excludes or ()) if words(phrase))


def tpb_allowed(kind, category):
    if not kind or kind == "data":
        return True
    c = to_int(category)
    video = {201, 202, 203, 204, 205, 207, 208, 209, 210, 211, 212, 299}
    if kind == "movies":
        return c in {201, 202, 203, 204, 207, 209, 210, 211, 299}
    if kind == "tv":
        return c in {205, 208, 212}
    if kind == "anime":
        return c in video
    if kind == "audio":
        return 100 <= c < 200
    if kind == "software":
        return 300 <= c < 400
    if kind == "games":
        return 400 <= c < 500
    if kind == "texts":
        return c in {601, 602}
    return True


def nyaa_allowed(kind, category):
    if not kind or kind in ("software", "games", "data"):
        return True
    c = (category or "").lower()
    if kind == "anime":
        return c.startswith("anime")
    if kind in ("movies", "tv"):
        return c.startswith("live action")
    if kind == "audio":
        return c.startswith("audio")
    if kind == "texts":
        return c.startswith("literature")
    return True


# ---------- Internet Archive / Academic Torrents ----------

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

    found = ask(base + " AND licenseurl:*", limit)
    hidden = ask(base + " AND NOT licenseurl:*", 0)["numFound"]
    results = []
    for d in found["docs"]:
        if not d.get("btih"):
            continue
        ident, name = d["identifier"], str(d.get("title", d["identifier"]))
        size = d.get("item_size", 0)
        results.append({
            "source": "archive.org", "title": name, "year": d.get("year"), "creator": d.get("creator"),
            "type": d.get("mediatype"), "license": d.get("licenseurl"), "rights": d.get("rights"),
            "size_mb": round(size / 1e6), "size": fmt_size(size), "seeders": None, "leechers": None,
            "downloads": d.get("downloads"), "info_hash": str(d["btih"]).lower(),
            "page": f"https://archive.org/details/{ident}",
            "torrent": f"https://archive.org/download/{ident}/{ident}_archive.torrent",
            "magnet": magnet(d["btih"], name, IA_TRACKERS, ["https://archive.org/download/"])})
    return results, f"找到 {found['numFound']} 条带 license 字段的；另有 {hidden} 条没有该字段，未列出"


def search_academic(title, limit):
    need, results = set(words(title)), []
    for it in ET.fromstring(http("https://academictorrents.com/database.xml")).iter("item"):
        name, h = it.findtext("title", ""), it.findtext("infohash", "")
        if need <= set(words(name)) and re.fullmatch(r"[0-9a-f]{40}", h):
            size = to_int(it.findtext("size"))
            results.append({
                "source": "academictorrents.com", "title": name, "type": it.findtext("category"),
                "license": None, "size_mb": round(size / 1e6), "size": fmt_size(size),
                "seeders": None, "leechers": None, "info_hash": h,
                "page": f"https://academictorrents.com/details/{h}",
                "torrent": f"https://academictorrents.com/download/{h}.torrent",
                "magnet": magnet(h, name, AT_TRACKERS)})
    return results[:limit], f"找到 {len(results)} 条"


# ---------- The Pirate Bay via apibay ----------

def parse_tpb(data, limit=8, kind=None):
    if not isinstance(data, list):
        return []
    rows = []
    for d in data:
        if str(d.get("id")) in ("", "0") or not d.get("info_hash"):
            continue
        if not tpb_allowed(kind, d.get("category")):
            continue
        size = to_int(d.get("size"))
        infohash = str(d["info_hash"]).lower()
        name = str(d.get("name", ""))
        category = str(d.get("category", ""))
        rows.append({
            "source": "thepiratebay.org", "id": str(d["id"]), "title": name,
            "category": TPB_CATEGORIES.get(category, f"category {category}"),
            "size_mb": round(size / 1e6), "size": fmt_size(size),
            "seeders": to_int(d.get("seeders")), "leechers": to_int(d.get("leechers")),
            "added": to_int(d.get("added")), "date": date_from_epoch(d.get("added")),
            "uploader": d.get("username") or None, "status": d.get("status") or None,
            "info_hash": infohash, "page": f"https://thepiratebay.org/description.php?id={d['id']}",
            "magnet": magnet(infohash, name, TPB_TRACKERS)})
    rows.sort(key=lambda r: (-r["seeders"], -r["added"]))
    return rows[:limit]


def search_tpb(queries, limit, excludes=(), kind=None):
    seen, errors = {}, []
    for query in queries:
        try:
            data = json.loads(http("https://apibay.org/q.php?" + urllib.parse.urlencode({"q": query, "cat": 0})))
        except (MagnetError, ValueError) as e:
            errors.append(f"{query}: {e}")
            continue
        for row in parse_tpb(data, 1000, kind):
            if matches_title(row["title"], query) and not is_excluded(row["title"], excludes):
                seen[row["id"]] = row
    if not seen and errors:
        raise MagnetError("；".join(errors))
    rows = sorted(seen.values(), key=lambda r: (-r["seeders"], -r["added"]))[:limit]
    status = f"找到 {len(seen)} 条，按做种数显示前 {len(rows)} 条"
    if errors:
        status += "；部分查询失败: " + "；".join(errors)
    return rows, status


# ---------- Nyaa ----------

def parse_nyaa_rows(page, kind=None):
    rows = []
    for match in re.finditer(r"<tr[^>]*>(.*?)</tr>", page or "", re.S):
        row = match.group(1)
        if "/view/" not in row:
            continue
        view = re.search(r'<a href="/view/(\d+)"[^>]*>(.*?)</a>', row, re.S)
        mag = re.search(r'href="(magnet:[^"]+)"', row)
        cells = re.findall(r'<td class="text-center"[^>]*>(.*?)</td>', row, re.S)
        if not view or not mag or len(cells) < 6:
            continue
        tid = int(view.group(1))
        name = strip_tags(view.group(2))
        cat = re.search(r'<a href="/\?c=[^"]+" title="([^"]*)"', row)
        category = html.unescape(cat.group(1)) if cat else None
        if not nyaa_allowed(kind, category):
            continue
        magnet_url = html.unescape(mag.group(1))
        size_text, date_text = strip_tags(cells[1]), strip_tags(cells[2])
        size_bytes = parse_size(size_text)
        rows.append({
            "source": "nyaa.si", "id": tid, "title": name,
            "category": category,
            "size_mb": round(size_bytes / 1e6) if size_bytes else None, "size": size_text,
            "seeders": to_int(strip_tags(cells[3])), "leechers": to_int(strip_tags(cells[4])),
            "completed": to_int(strip_tags(cells[5])), "date": date_text,
            "info_hash": extract_infohash(magnet_url),
            "page": f"https://nyaa.si/view/{tid}", "torrent": f"https://nyaa.si/download/{tid}.torrent",
            "magnet": magnet_url})
    return rows


def search_nyaa(queries, limit, excludes=(), kind=None):
    seen, errors = {}, []
    for query in queries:
        url = "https://nyaa.si/?" + urllib.parse.urlencode(
            {"f": "0", "c": "0_0", "q": query, "s": "seeders", "o": "desc"})
        try:
            page = text_page(url)
        except MagnetError as e:
            errors.append(f"{query}: {e}")
            continue
        for row in parse_nyaa_rows(page, kind):
            if matches_title(row["title"], query) and not is_excluded(row["title"], excludes):
                seen[row["id"]] = row
    if not seen and errors:
        raise MagnetError("；".join(errors))
    rows = sorted(seen.values(), key=lambda r: (-r["seeders"], -r.get("completed", 0)))[:limit]
    status = f"找到 {len(seen)} 条，按做种数显示前 {len(rows)} 条"
    if errors:
        status += "；部分查询失败: " + "；".join(errors)
    return rows, status


# ---------- DMHY / ACG.RIP RSS ----------

def parse_dmhy_feed(raw):
    root = ET.fromstring(raw)
    rows = []
    for it in root.findall("./channel/item"):
        title = (it.findtext("title") or "").strip()
        link = it.findtext("link") or it.findtext("guid") or ""
        if link.startswith("http://share.dmhy.org/"):
            link = "https://" + link[len("http://"):]
        enc = it.find("enclosure")
        raw_magnet = enc.get("url") if enc is not None else ""
        if not raw_magnet.startswith("magnet:"):
            continue
        m = normalize_magnet(raw_magnet, title)
        rows.append({
            "source": "dmhy.org", "title": title, "category": it.findtext("category"),
            "uploader": it.findtext("author") or None, "size_mb": None, "size": None,
            "seeders": None, "leechers": None, "date": rfc_date(it.findtext("pubDate", "")),
            "info_hash": extract_infohash(m), "page": link, "torrent": None, "magnet": m})
    return rows


def search_dmhy(queries, limit, excludes=()):
    seen, errors = {}, []
    for query in queries:
        url = "https://share.dmhy.org/topics/rss/rss.xml?" + urllib.parse.urlencode({"keyword": query})
        try:
            rows = parse_dmhy_feed(http(url))
        except (MagnetError, ET.ParseError) as e:
            errors.append(f"{query}: {e}")
            continue
        for row in rows:
            if matches_title(row["title"], query) and not is_excluded(row["title"], excludes):
                seen[row["page"] or row["info_hash"]] = row
    if not seen and errors:
        raise MagnetError("；".join(errors))
    rows = sorted(seen.values(), key=lambda r: r.get("date") or "", reverse=True)[:limit]
    status = f"找到 {len(seen)} 条，按发布时间显示前 {len(rows)} 条（RSS 不提供做种数/体积）"
    if errors:
        status += "；部分查询失败: " + "；".join(errors)
    return rows, status


def parse_acg_feed(raw):
    root = ET.fromstring(raw)
    rows = []
    for it in root.findall("./channel/item"):
        title = (it.findtext("title") or "").strip()
        link = it.findtext("link") or it.findtext("guid") or ""
        enc = it.find("enclosure")
        torrent = enc.get("url") if enc is not None else None
        size = to_int(it.findtext(ACG_SIZE))
        rows.append({
            "source": "acg.rip", "title": title, "category": None, "uploader": None,
            "size_mb": round(size / 1e6) if size else None, "size": fmt_size(size),
            "seeders": None, "leechers": None, "date": rfc_date(it.findtext("pubDate", "")),
            "page": link, "torrent": torrent, "magnet": None, "info_hash": None})
    return rows


def search_acg(queries, limit, excludes=()):
    seen, errors = {}, []
    for query in queries:
        url = "https://acg.rip/.xml?" + urllib.parse.urlencode({"term": query})
        try:
            rows = parse_acg_feed(http(url))
        except (MagnetError, ET.ParseError) as e:
            errors.append(f"{query}: {e}")
            continue
        for row in rows:
            if matches_title(row["title"], query) and not is_excluded(row["title"], excludes):
                seen[row["page"] or row["title"]] = row
    if not seen and errors:
        raise MagnetError("；".join(errors))
    rows = sorted(seen.values(), key=lambda r: r.get("date") or "", reverse=True)[:limit]

    def fetch(row):
        if not row.get("torrent"):
            return row
        try:
            parsed = parse_torrent(http(row["torrent"]), row["torrent"])
            row.update(magnet=parsed["magnet"], info_hash=extract_infohash(parsed["magnet"]),
                       size_mb=parsed["size_mb"], size=fmt_size(parsed["size_bytes"]))
        except MagnetError as e:
            row["error"] = str(e)
        return row

    if rows:
        with ThreadPoolExecutor(max_workers=min(4, len(rows))) as pool:
            rows = list(pool.map(fetch, rows))
    status = f"找到 {len(seen)} 条，按发布时间显示前 {len(rows)} 条（RSS 不提供做种数）"
    if errors:
        status += "；部分查询失败: " + "；".join(errors)
    return rows, status


# ---------- torrent files ----------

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
    infohash = hashlib.sha1(raw[start:end]).hexdigest()
    return {"title": name, "size_mb": round(size / 1e6), "size_bytes": size, "torrent": url,
            "info_hash": infohash, "magnet": magnet(infohash, name, trackers, seeds)}


# ---------- inspect detail pages ----------

def inspect_nyaa(tid):
    url = f"https://nyaa.si/view/{tid}"
    page = text_page(url)
    title = html.unescape(first(r"<title>(.*?)</title>", page)).replace(" :: Nyaa", "").strip()
    raw_desc = first(r'<div[^>]*id="torrent-description"[^>]*>(.*?)</div>', page)
    description = clean_description(raw_desc)
    files = []
    block = first(r'<div class="torrent-file-list[^"]*"[^>]*>(.*?)</div>', page)
    for name, size in re.findall(
            r'<li[^>]*>\s*<i class="fa fa-file"></i>(.*?)\s*<span class="file-size">\((.*?)\)</span>', block, re.S):
        files.append({"name": strip_tags(name), "size": strip_tags(size)})
    magnet_url = html.unescape(first(r'href="(magnet:[^"]+)"', page))
    return {"source": "nyaa.si", "id": str(tid), "title": title, "description": description,
            "files": files, "page": url, "torrent": f"https://nyaa.si/download/{tid}.torrent",
            "info_hash": extract_infohash(magnet_url), "magnet": magnet_url}


def inspect_tpb(tid):
    d = json.loads(http(f"https://apibay.org/t.php?id={tid}"))
    if not isinstance(d, dict) or str(d.get("id")) in ("", "0"):
        raise MagnetError("The Pirate Bay 没有这个条目")
    files = []
    try:
        listing = json.loads(http(f"https://apibay.org/f.php?id={tid}"))
        for item in listing if isinstance(listing, list) else []:
            name = item.get("name")
            size = item.get("size")
            name = name[0] if isinstance(name, list) and name else name
            size = size[0] if isinstance(size, list) and size else size
            if name:
                files.append({"name": strip_tags(str(name)), "size": fmt_size(to_int(size))})
    except (MagnetError, ValueError):
        pass
    name = d.get("name", "")
    infohash = str(d.get("info_hash", "")).lower()
    size = to_int(d.get("size"))
    return {"source": "thepiratebay.org", "id": str(d["id"]), "title": name,
            "description": clean_description(d.get("descr", "")), "files": files,
            "size": fmt_size(size), "size_mb": round(size / 1e6),
            "seeders": to_int(d.get("seeders")), "leechers": to_int(d.get("leechers")),
            "uploader": d.get("username") or None, "status": d.get("status") or None,
            "page": f"https://thepiratebay.org/description.php?id={d['id']}",
            "info_hash": infohash, "magnet": magnet(infohash, name, TPB_TRACKERS)}


def inspect(a):
    url = a.url.strip()
    m = re.search(r"nyaa\.si/view/(\d+)", url)
    if m:
        return inspect_nyaa(m.group(1))
    m = re.search(r"(?:thepiratebay\.org/description\.php|apibay\.org/t\.php)\?[^#]*\bid=(\d+)", url)
    if m:
        return inspect_tpb(m.group(1))
    raise MagnetError("inspect 目前支持 Nyaa 和 The Pirate Bay 的详情页 URL")


# ---------- search orchestration ----------

def parse_sources(spec):
    if not spec or spec == "auto":
        return None
    if spec == "all":
        return list(ALL_SOURCES)
    result = []
    for part in re.split(r"[,\s]+", spec.strip()):
        if not part:
            continue
        key = SOURCE_ALIASES.get(part.lower())
        if not key:
            raise MagnetError(f"不认识的来源: {part}")
        if key not in result:
            result.append(key)
    return result or None


def default_sources(kind):
    if kind is None:
        return list(ALL_SOURCES)
    if kind in ("movies", "tv", "anime", "audio"):
        return ["thepiratebay", "nyaa", "dmhy", "acg", "archive"]
    if kind in ("software", "games"):
        return ["thepiratebay", "archive"]
    return ["archive", "academic"]


def search(a):
    if not words(a.title):
        raise MagnetError("片名为空")
    titles = []
    for title in [a.title] + list(a.alt or []):
        if title and title not in titles:
            titles.append(title)
    index_queries = []
    for title in titles:
        for query in [title, f"{title} {a.year}" if a.year and str(a.year) not in title else None]:
            if query and query not in index_queries:
                index_queries.append(query)
    sources = parse_sources(a.source) or default_sources(a.type)
    jobs = {}
    if "thepiratebay" in sources:
        jobs["thepiratebay.org"] = (search_tpb, index_queries, a.limit, a.exclude, a.type)
    if "nyaa" in sources:
        jobs["nyaa.si"] = (search_nyaa, index_queries, a.limit, a.exclude, a.type)
    if "dmhy" in sources:
        jobs["dmhy.org"] = (search_dmhy, index_queries, a.limit, a.exclude)
    if "acg" in sources:
        jobs["acg.rip"] = (search_acg, index_queries, a.limit, a.exclude)
    if "archive" in sources:
        jobs["archive.org"] = (search_archive, a.title, ARCHIVE_MEDIA.get(a.type, a.type), a.year, a.limit)
    if "academic" in sources:
        jobs["academictorrents.com"] = (search_academic, a.title, a.limit)
    out = {"sources": {}, "results": []}
    with ThreadPoolExecutor(max_workers=max(1, min(6, len(jobs)))) as pool:
        futures = {name: pool.submit(*job) for name, job in jobs.items()}
        for name, f in futures.items():
            try:
                rows, out["sources"][name] = f.result()
                out["results"] += rows
            except (MagnetError, ValueError, KeyError, ET.ParseError) as e:
                out["sources"][name] = f"查询失败: {e}"
    return out


# ---------- save ----------

def save(a):
    if not re.match(r"magnet:\?xt=urn:btih:(?:[0-9a-fA-F]{40}|[A-Z2-7]{32})(?:&|$)", a.magnet):
        raise MagnetError("磁力链接不完整")
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", a.name).strip(" .")[:80] or "magnet"
    lines = [a.name]
    if a.source:
        lines.append(f"来源: {a.source}")
    lines.append(f"来源页面: {a.page}")
    if a.size:
        lines.append(f"大小: {a.size}")
    if a.seeders is not None:
        lines.append(f"做种: {a.seeders}" + (f" / 下载: {a.leechers}" if a.leechers is not None else ""))
    if a.note:
        lines.append(f"备注: {a.note}")
    if a.license:
        lines.append(f"license: {a.license}")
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
    s.add_argument("--alt", action="append", default=[], help="其他语言的片名，可重复；中文/原文名很重要")
    s.add_argument("--exclude", action="append", default=[], help="排除标题中包含这些词的条目，可重复")
    s.add_argument("--type", choices=["movies", "tv", "anime", "software", "games", "audio", "texts", "data"])
    s.add_argument("--year", type=int)
    s.add_argument("--source", default="auto", help="auto / all / 或逗号分隔: thepiratebay,nyaa,dmhy,acg,archive,academic")
    s.add_argument("--limit", type=int, default=8, help="每个来源最多返回多少条")
    i = sub.add_parser("inspect")
    i.add_argument("url", help="Nyaa 或 The Pirate Bay 的详情页 URL")
    t = sub.add_parser("torrent")
    t.add_argument("url")
    v = sub.add_parser("save")
    for name in ("name", "magnet", "page"):
        v.add_argument(f"--{name}", required=True)
    v.add_argument("--source")
    v.add_argument("--size")
    v.add_argument("--seeders", type=int)
    v.add_argument("--leechers", type=int)
    v.add_argument("--note")
    v.add_argument("--torrent")
    v.add_argument("--license")
    v.add_argument("--out", default="~/Downloads")
    a = p.parse_args()
    try:
        if a.cmd == "search":
            result = search(a)
        elif a.cmd == "inspect":
            result = inspect(a)
        elif a.cmd == "save":
            result = save(a)
        else:
            result = parse_torrent(http(a.url), a.url)
            result.pop("size_bytes", None)
    except MagnetError as e:
        sys.exit(f"错误: {e}")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
