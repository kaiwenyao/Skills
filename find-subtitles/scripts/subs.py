#!/usr/bin/env python3
"""Search, fetch and save subtitles. Standard library only.

  subs.py search --title "Severance" --zh "人生切割术" --season 2 --episode 1 [--video FILE]
  subs.py fetch  URL [--video FILE]      download + unpack into a temp folder, describe each file
  subs.py locate (--url LINK | --path "/page/path") [--see "a file name on the page"] [--ssh HOST]
                                         turn a path shown by a web drive into the real folder on the machine
  subs.py save   FILE --lang zh-en (--video VIDEO | --name BASE) [--out DIR]

Video on another machine: add --ssh "root@host -p 22" and give --video as the path on that machine.
"""
import argparse, difflib, hashlib, html, io, json, os, re, shlex, shutil, subprocess, sys, tempfile, time, unicodedata, zipfile
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UA = "subtitle-finder/1.0"
TIMEOUT = 20
MAX_BYTES = 50 * 1024 * 1024
MAX_UNPACKED = 200 * 1024 * 1024
SUB_EXT = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup"}
TEXT_EXT = {".srt", ".ass", ".ssa", ".vtt"}
CONFIG = Path.home() / ".config/find-subtitles/config.json"
# Only these hosts may be fetched, so a link inside a page cannot redirect us elsewhere.
HOSTS = ("assrt.net", "subtitlecat.com", "addic7ed.com", "opensubtitles.com", "shooter.cn")
OS_API = "https://api.opensubtitles.com/api/v1"
q = urllib.parse.quote


class SubError(Exception):
    pass


def http(url, data=None, headers=None, retry=True):
    # Quote stray spaces / non-ASCII in the path without double-quoting existing escapes.
    url = q(url, safe=":/?&=%+@,;~!$'()*#[]")
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=12 if retry else TIMEOUT) as r:
            body = r.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise SubError("文件超过 50 MB，不像字幕，已放弃")
            return body, r.geturl(), r.headers
    except urllib.error.HTTPError as e:
        if e.code in (502, 503, 504) and retry:   # brief hiccups are common; one polite retry
            time.sleep(3)
            return http(url, data, headers, retry=False)
        raise SubError(f"HTTP {e.code}")
    except OSError as e:   # URLError and TimeoutError are both OSErrors
        if retry and isinstance(getattr(e, "reason", e), TimeoutError):   # sites stall now and then
            return http(url, data, headers, retry=False)
        raise SubError(f"连接失败: {getattr(e, 'reason', e)}")


def page(url):
    return http(url)[0].decode("utf-8", "replace")


def text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def first(pat, s, default=""):
    m = re.search(pat, s, re.S)
    return m.group(1) if m else default


def os_key():
    if os.environ.get("OPENSUBTITLES_API_KEY"):
        return os.environ["OPENSUBTITLES_API_KEY"]
    try:
        return json.loads(CONFIG.read_text()).get("opensubtitles_api_key")
    except (OSError, ValueError):
        return None


# ---------- video, local or over ssh ----------

def ssh_args(spec):
    """'ssh root@host -p 2222' -> argv. Only plain connection options are accepted."""
    parts = shlex.split(spec)
    if parts[:1] == ["ssh"]:
        parts = parts[1:]
    opts, host, i = [], None, 0
    while i < len(parts):
        x = parts[i]
        if x in ("-p", "-i", "-l", "-J") and i + 1 < len(parts):
            opts += [x, parts[i + 1]]
            i += 2
            continue
        if re.fullmatch(r"-p\d+", x):
            opts.append(x)
        elif x.startswith("-") or host:
            raise SubError(f"--ssh 只接受 主机 和 -p / -i / -l / -J，不认识: {x}")
        else:
            host = x
        i += 1
    if not host:
        raise SubError("--ssh 缺少主机名")
    # BatchMode: fail instead of prompting for a password or an unknown host key.
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", *opts, "--", host]


def remote(spec, script, *args, data=b""):
    """Run a POSIX sh script on the other machine; arguments are quoted, never interpolated."""
    script = 'v=$1; case "$v" in "~/"*) v="$HOME/${v#??}";; esac\n' + script
    cmd = " ".join(["sh", "-c", shlex.quote(script), "sh", *map(shlex.quote, args)])
    try:
        r = subprocess.run(ssh_args(spec) + [cmd], input=data, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise SubError("SSH 连接超时")
    if r.returncode == 255:
        raise SubError("SSH 连不上: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
    if r.returncode == 44:
        raise SubError(f"服务器上找不到视频文件: {args[0]}")
    if r.returncode:
        raise SubError("服务器上执行失败: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
    return r.stdout


def video_blocks(a):
    """(size, four 4 KB blocks) used by Shooter's fingerprint."""
    spots = lambda n: (4096, n // 3 * 2, n // 3, n - 8192)
    if a.ssh:
        size = int(remote(a.ssh, '[ -f "$v" ] || exit 44; stat -Lc %s "$v" 2>/dev/null || stat -Lf %z "$v"', a.video))
        if size < 8192:
            raise SubError("视频文件太小")
        b = remote(a.ssh, 'shift; for o; do tail -c "+$((o + 1))" "$v" | head -c 4096; done', a.video, *map(str, spots(size)))
        return [b[i:i + 4096] for i in range(0, 16384, 4096)]
    size = os.path.getsize(a.video)
    if size < 8192:
        raise SubError("视频文件太小")
    out = []
    with open(a.video, "rb") as f:
        for off in spots(size):
            f.seek(off)
            out.append(f.read(4096))
    return out


def video_duration(a):
    if not a.video:
        return None
    probe = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    if a.ssh:
        s = remote(a.ssh, '[ -f "$v" ] || exit 44; PATH="$PATH:/usr/local/bin:/opt/homebrew/bin"; ' + " ".join(probe) + ' "$v" 2>/dev/null || true', a.video).decode()
    elif os.path.isfile(a.video) and shutil.which("ffprobe"):
        s = subprocess.run(probe + [a.video], capture_output=True, text=True).stdout
    else:
        return None
    return float(s) if re.fullmatch(r"[\d.]+\s*", s) else None


# ---------- locate: web drive path -> folder on the machine ----------

# Where a drive's root may sit: mount points, folders mapped into containers, and shallow folders.
# Only the Mounts section of docker inspect is read; its environment section may hold secrets.
ROOTS_SH = r"""
T=; command -v timeout >/dev/null 2>&1 && T="timeout 15"
{
  if [ -r /proc/mounts ]; then
    while read -r _ m f _; do
      case "$f" in proc|sysfs|cgroup*|devpts|tmpfs|devtmpfs|overlay|squashfs|mqueue|securityfs|debugfs|tracefs|pstore|bpf|configfs|fusectl|hugetlbfs|autofs|nsfs|ramfs|binfmt_misc|efivarfs|rpc_pipefs|fuse.lxcfs|fuse.gvfsd-fuse|fuse.portal) continue;; esac
      printf '%b\n' "$m"
    done < /proc/mounts
  fi
  if command -v docker >/dev/null 2>&1; then
    ids=$($T docker ps -q 2>/dev/null </dev/null)
    [ -n "$ids" ] && $T docker inspect -f '{{range .Mounts}}{{println .Source}}{{end}}' $ids 2>/dev/null </dev/null
  fi
  printf '%s\n' "$HOME"
} | while IFS= read -r m; do
  case "$m" in
    /run/media/*) ;;
    ""|/|/etc|/etc/*|/proc|/proc/*|/sys|/sys/*|/dev|/dev/*|/run|/run/*|/boot|/boot/*|/usr|/usr/*) continue;;
  esac
  [ -d "$m" ] && printf '%s\0' "$m"
done
printf '//\0'   # mounts and mapped folders end here, plain shallow folders follow
if [ "$(uname)" = Darwin ]; then
  $T find /Volumes "$HOME" -maxdepth 1 -type d ! -name '.*' ! -name Library -print0 2>/dev/null
else
  $T find / -xdev -maxdepth 3 \( -path /proc -o -path /sys -o -path /dev -o -path /run -o -path /usr -o -path /etc -o -path /boot -o -path /bin -o -path /sbin -o -path /lib -o -path '/lib[0-9]*' -o -path /tmp -o -path /var/lib -o -path /var/cache -o -path /snap -o -name '.*' \) -prune -o -type d -print0 2>/dev/null
fi
true
"""
LIST_SH = r"""
T=; command -v timeout >/dev/null 2>&1 && T="timeout 45"
$T xargs -0 sh -c '[ $# -gt 0 ] && find -L "$@" -mindepth 1 -maxdepth 1 -print0 2>/dev/null; true' sh
true
"""
# Second try only: walk deeper, but for a limited time, because a cloud mount answers slowly.
DEEP_SH = r"""
T=; command -v timeout >/dev/null 2>&1 && T="timeout 22"
if [ "$(uname)" = Darwin ]; then
  find /Volumes -mindepth 2 -maxdepth 6 -name '.*' -prune -o -print0 2>/dev/null
  find "$HOME" -maxdepth 5 ! -path "$HOME" \( -name '.*' -o -path "$HOME/Library" \) -prune -o -print0 2>/dev/null
else
  $T find / -xdev -maxdepth 7 \( -path /proc -o -path /sys -o -path /dev -o -path /run -o -path /usr -o -path /etc -o -path /boot -o -path /bin -o -path /sbin -o -path /lib -o -path '/lib[0-9]*' -o -path /tmp -o -path /var/lib -o -path /var/cache -o -path /snap -o -name '.*' -o -name node_modules \) -prune -o -print0 2>/dev/null
  $T xargs -0 sh -c '[ $# -gt 0 ] && find "$@" -mindepth 1 -maxdepth 5 -name ".*" -prune -o -print0 2>/dev/null; true' sh
fi
true
"""
INFO_SH = r"""
for o; do
  k=file; [ -d "$o" ] && k=dir; d=$o; [ $k = file ] && d=${o%/*}
  w=no; [ -w "$d" ] && w=yes
  i=$(stat -Lc %d:%i "$o" 2>/dev/null || stat -Lf %d:%i "$o" 2>/dev/null)
  printf '%s %s %s\n' $k $w "$i"
done
"""


def shell(a, script, *args, data=b""):
    if a.ssh:
        return remote(a.ssh, script, *args, data=data)
    try:
        return subprocess.run(["sh", "-c", script, "sh", *args], input=data, capture_output=True, timeout=60).stdout
    except subprocess.TimeoutExpired:
        raise SubError("查找超时")


def names(b):
    return [x for x in b.decode("utf-8", "surrogateescape").split("\0") if x]


def children(a, dirs):
    out = {d: [] for d in dirs}
    if dirs:
        data = "".join(d + "\0" for d in dirs).encode("utf-8", "surrogateescape")
        for x in names(shell(a, LIST_SH, data=data)):
            d, _, n = x.rpartition("/")
            if (d or "/") in out:
                out[d or "/"].append(n)
    return out


def alike(want, have):
    """How well a name read off a page fits a real one. Tolerates cut-off names and small misreadings."""
    if want == have:
        return 1.0
    w, h = (unicodedata.normalize("NFKC", unicodedata.normalize("NFC", x)).casefold() for x in (want, have))
    if w == h:
        return 0.98
    cut = re.split(r"\s*(?:…|\.{3,})\s*", w, maxsplit=1)   # NFKC turns … into ...
    if len(cut) == 2:
        return 0.9 if len("".join(cut)) >= 3 and len(h) >= len("".join(cut)) and h.startswith(cut[0]) and h.endswith(cut[1]) else 0
    strip = lambda x: re.sub(r"[\W_]+", "", x)
    if strip(w) and strip(w) == strip(h):
        return 0.95
    # A different number means a different season, episode or year, never a misreading.
    nums = lambda x: re.findall(r"\d+|[一二三四五六七八九十]", x)
    ratio = difflib.SequenceMatcher(None, w, h).ratio()
    return ratio * 0.9 if len(w) >= 5 and ratio >= 0.85 and nums(w) == nums(h) else 0


def best(want, have):
    scored = [(alike(want, n), n) for n in have]
    top = max((s for s, _ in scored), default=0)
    return [(s, n) for s, n in scored if s and s == top]


def page_paths(url):
    """Every path a web drive may have put in its address: the path itself, ?dir=/x, #/x, cloudreve://my/x."""
    u = urllib.parse.urlsplit(url)
    frag = urllib.parse.urlsplit(u.fragment.lstrip("!"))
    raw = [u.path, frag.path] + [v for s in (u.query, frag.query) for _, v in urllib.parse.parse_qsl(s)]
    out = []
    for i, x in enumerate(raw):
        x = urllib.parse.unquote(x)
        if re.search(r"%[0-9A-Fa-f]{2}", x):
            x = urllib.parse.unquote(x)
        x = re.sub(r"^[a-z]+://[^/]*", "", x)
        if i < 2 or "/" in x:
            out.append(x)
    return out


def match(a, wants, roots, kids):
    """Folders whose path ends like the page's path. Returns (complete matches, partly matching folders)."""
    full = lambda d, n: d.rstrip("/") + "/" + n
    found, partial, live = {}, {}, []
    for wi, want in enumerate(wants):
        for d in roots:
            for i, c in enumerate(want):
                live += [(full(d, n), wi, i, i + 1, s) for s, n in best(c, kids.get(d, []))]
    while live:   # one level per round, so a slow cloud mount is only asked about folders that fit
        nxt = {}
        for path, wi, start, at, score in live:
            got = (at - start, score / (at - start))
            if at == len(wants[wi]):
                found[path] = max(found.get(path, (0, 0)), got)
            else:
                partial[path] = max(partial.get(path, (0, 0)), got)
                k = (path, wi, at)
                if k not in nxt or nxt[k][0] > start:
                    nxt[k] = (start, score)
        kids.update(children(a, [d for d in dict.fromkeys(k[0] for k in nxt) if d not in kids]))
        live = [(full(d, n), wi, start, at + 1, score + s) for (d, wi, at), (start, score) in nxt.items()
                for s, n in best(wants[wi][at], kids[d])]
    return found, partial


def judge(a, wants, roots, kids):
    found, partial = match(a, wants, roots, kids) if wants else ({d: (0, 0) for d in roots}, {})
    pool = found or partial
    if wants:
        pool = dict(sorted(pool.items(), key=lambda x: (-x[1][0], -x[1][1], len(x[0])))[:300])
        kids.update(children(a, [d for d in pool if d not in kids]))
    near = lambda path: kids.get(path) or (kids.get(path.rpartition("/")[0], []) if a.see else [])
    rows = []
    for path, (n, score) in pool.items():
        missing = [s for s in a.see if not best(s, near(path))]
        if wants or len(missing) < len(a.see):
            rows.append(dict(path=path, matched=n, score=round(score, 2), seen=len(a.see) - len(missing), missing=missing))
    rows.sort(key=lambda x: (-x["seen"], -x["matched"], -x["score"], len(x["path"])))
    rows, out, ids = rows[:12], [], set()
    if rows:
        paths = [x["path"] for x in rows]
        info = shell(a, "shift\n" + INFO_SH, "-", *paths) if a.ssh else shell(a, INFO_SH, *paths)
        for x, line in zip(rows, info.decode().splitlines()):
            kind, w, ino = (line.split(" ") + [""])[:3]
            if ino and ino in ids:   # the same folder reached through a bind mount or a link
                continue
            ids.add(ino)
            ls = sorted(kids.get(x["path"], []))
            x.update(kind=kind, writable=w == "yes", count=len(ls), entries=ls[:15])
            out.append(x)
    rank = lambda x: (x["seen"], x["matched"])
    # Sure only when nothing else fits as well and there is more to go on than one folder name.
    sure = bool(found and out and not (a.see and not out[0]["seen"]) and (len(out) == 1 or rank(out[0]) > rank(out[1]))
                and (out[0]["seen"] or out[0]["matched"] >= 2))
    return sure, bool(found), out


def cmd_locate(a):
    wants = []
    for x in [a.path] if a.path else page_paths(a.url or ""):
        c = [y.strip() for y in re.split(r"/|\\", x) if y.strip() not in ("", ".", "..")]
        if c and c not in wants:
            wants.append(c)
    if not wants and not a.see:
        raise SubError("链接里没有文件夹路径。请用 --path 写页面上显示的路径，或用 --see 写页面上能看到的文件名")
    ls = names(shell(a, ROOTS_SH))
    mounts = ls[:ls.index("//")] if "//" in ls else []
    roots = list(dict.fromkeys(x for x in ls if x != "//"))[:4000]
    kids = children(a, roots)
    sure, exact, out = judge(a, wants, roots, kids)
    if not sure:
        data = "".join(d + "\0" for d in dict.fromkeys(mounts)).encode("utf-8", "surrogateescape")
        try:
            deep = names(shell(a, DEEP_SH, data=data))
        except SubError:
            deep = []
        more = {}
        for x in dict.fromkeys(deep):
            d, _, n = x.rpartition("/")
            more.setdefault(d or "/", []).append(n)
        for d, ns in more.items():
            kids[d] = list(dict.fromkeys(kids.get(d, []) + ns))
        if more:
            s2, e2, o2 = judge(a, wants, list(dict.fromkeys(roots + list(more))), kids)
            if o2 and (e2 or not exact):
                sure, exact, out = s2, e2, o2
    res = dict(host=a.ssh or "本机", page=["/" + "/".join(w) for w in wants], sure=sure, candidates=out[:6])
    if not out:
        res["note"] = "没找到。可能网盘没有挂载成文件夹（只能在网页里访问），也可能链接里只有编号没有路径。用 --see 加页面上的文件名再试"
    elif not exact:
        res["note"] = "只对上了前面一部分路径，后面的没找到；看 entries 里有没有相近的名字"
    elif not sure:
        res["note"] = "不能确定是哪一个：用 --see 加几个页面上的文件名再试，还分不清就问用户"
    print(json.dumps(res, ensure_ascii=False, indent=1).encode("utf-8", "backslashreplace").decode())


# ---------- search ----------

def tag(a):
    if a.season is None:
        return ""
    return f"S{a.season:02d}" + (f"E{a.episode:02d}" if a.episode is not None else "")


def queries(a):
    """Titles to try, most specific first."""
    out = []
    for t in (a.title, a.zh):
        if t:
            out.append(" ".join(x for x in (t, tag(a) or (str(a.year) if a.year else "")) if x))
    out += [t for t in (a.title, a.zh) if t]
    return list(dict.fromkeys(out))


def until_found(a, fn, qs=None):
    for s in qs or queries(a):
        r = fn(s)
        if r:
            return r
    return []


def s_assrt(a):
    def run(s):
        t = page("https://assrt.net/sub/?searchword=" + urllib.parse.quote_plus(s))
        out = []
        for b in t.split("subitem_hover')\" onmouseout")[1:]:
            href = first(r'href="(/xml/sub/[^"]+)"', b)
            if not href:
                continue
            dl = first(r"location\.href='(/download/[^']+)'", b)
            out.append(dict(
                title=html.unescape(first(r'class="introtitle"[^>]*title="([^"]*)"', b)),
                release=text(first(r"版本：(.*?)</span>\s*</div>", b)),
                langs=text(first(r"语言：(.*?)</span>", b)), format=text(first(r"格式：(.*?)</span>", b)),
                origin=text(first(r"来源：(.*?)</span>", b)), downloads=first(r"下载次数：(\d+)", b),
                url="https://assrt.net" + (dl or href)))
        return out
    # The site matches on every word, so search both titles and merge.
    seen, out = set(), []
    qs = queries(a)
    specific = qs[: len([x for x in (a.title, a.zh) if x])]
    for r in (run(s) for s in specific):
        out += [x for x in r if not (x["url"] in seen or seen.add(x["url"]))]
    return out or until_found(a, run, qs[len(specific):])


def s_subhd(a):
    def run(s):
        t = page("https://subhd.tv/search/" + q(s))
        out = []
        for b in re.split(r'<div class="bg-white shadow-sm rounded-3 mb-4">', t)[1:]:
            ids = re.findall(r"""href=['"](/a/\w+)['"][^>]*>(.*?)</a>""", b, re.S)
            if ids:
                out.append(dict(title=text(ids[0][1]), release=text(ids[-1][1]),
                                langs=" ".join(re.findall(r'<span class="p-1 fw-bold">([^<]+)</span>', b)),
                                format=" ".join(re.findall(r'<span class="p-1 text-secondary">(\w+)</span>', b)),
                                origin=text(first(r'<span class="rounded p-1[^>]*>([^<]+)</span>', b)),
                                url="https://subhd.tv" + ids[0][0], manual=True))
        return out
    return until_found(a, run)


def s_r3sub(a):
    def run(s):
        t = page("https://r3sub.com/search.php?s=" + urllib.parse.quote_plus(s))
        out = []
        for b in t.split('<div class="movie movie--preview')[1:]:
            href = first(r'href="(show\.php\?id=\w+)"', b)
            if href:
                out.append(dict(title=text(first(r'movie__title[^>]*>(.*?)</a>', b)),
                                release=text(first(r'<p class="movie__option">(.*?)</p>', b)),
                                langs=" ".join(re.findall(r'btn--shine">([^<]+)<', b)),
                                format=" ".join(re.findall(r'btn--warning">([^<]+)<', b)),
                                origin=text(first(r'btn--danger">([^<]+)<', b)),
                                url="https://r3sub.com/" + href, manual=True))
        return out
    return until_found(a, run, [t for t in (a.title, a.zh) if t])


def s_subtitlecat(a):
    def run(s):
        t = page("https://www.subtitlecat.com/index.php?search=" + urllib.parse.quote_plus(s))
        out = []
        for href, name, rest in re.findall(r'<td><a href="/?(subs/[^"]+)">(.*?)</a>(.*?)</td>', t, re.S):
            out.append(dict(release=text(name), langs=text(rest).strip("()"),
                            origin="机翻站：只有原文语言是原始字幕", url="https://www.subtitlecat.com/" + href))
        return out
    return until_found(a, run)


def s_addic7ed(a):
    if not a.title:
        raise SubError("需要英文片名（--title）")
    t = page("https://www.addic7ed.com/srch.php?Submit=Search&search=" + urllib.parse.quote_plus(a.title))
    hits = re.findall(r'<a href="/?((?:serie|movie)/[^"]+)"[^>]*>(.*?)</a>', t, re.S)
    if a.season is not None:
        num = str(a.episode) if a.episode is not None else r"\d+"
        hits = [h for h in hits if re.match(rf"serie/[^/]+/{a.season}/{num}/", h[0])]
    hits = list(dict.fromkeys(hits))
    if a.episode is None:   # listing only: opening every episode page would hammer the site
        return [dict(title=text(n), url="https://www.addic7ed.com/" + h, page=True) for h, n in hits]
    out = []
    for h, n in hits[:3]:
        out += addic_versions("https://www.addic7ed.com/" + h, text(n))
    return out


def addic_versions(url, title=""):
    out = []
    for v in re.split(r"(?=Version [^<]{1,120}?, Duration)", page(url))[1:]:
        rel = first(r"Version (.*?), Duration", v)
        for lang, body in re.findall(r'class="language">([^<]+)(.*?)(?=class="language">|$)', v, re.S):
            links = re.findall(r'href="(/(?:original|updated)/[^"]+)"', body)
            done = "Completed" in body and not re.search(r"\d% Completed", body)
            if links and done and re.search("English|Chinese", lang):
                out.append(dict(title=title, release=rel, langs=lang.strip(), format="srt",
                                url="https://www.addic7ed.com" + links[-1]))
    return out


def s_opensubtitles(a):
    key = os_key()
    if not key:
        raise SubError("未配置 API key，跳过（见 references/sources.md）")
    p = {"query": a.title or a.zh, "languages": "en,ze,zh-cn,zh-tw"}
    if a.year:
        p["year"] = a.year
    if a.season is not None:
        p["season_number"] = a.season
    if a.episode is not None:
        p["episode_number"] = a.episode
    if a.langs:
        p["languages"] = a.langs
    u = OS_API + "/subtitles?" + urllib.parse.urlencode(sorted(p.items()))
    out = []
    for x in json.loads(http(u, headers={"Api-Key": key})[0]).get("data", []):
        x = x["attributes"]
        for f in x["files"][:1]:
            out.append(dict(title=x["feature_details"].get("movie_name", ""), release=x["release"],
                            langs=x["language"], downloads=x["download_count"],
                            machine=bool(x["ai_translated"] or x["machine_translated"]),
                            url=f"{OS_API}/download?file_id={f['file_id']}"))
    return out


def s_shooter(a):
    if not a.video or not (a.ssh or os.path.isfile(a.video)):
        raise SubError("只能按视频文件匹配，这次没有视频文件，跳过")
    md5 = [hashlib.md5(b).hexdigest() for b in video_blocks(a)]
    out = []
    for lang in ("Chn", "Eng"):
        # Send the fingerprint only; the real file name stays on this computer.
        d = urllib.parse.urlencode(dict(filehash=";".join(md5), pathinfo="video.mkv", format="json", lang=lang))
        b = http("https://www.shooter.cn/api/subapi.php", d.encode())[0]
        if len(b) < 5:
            continue
        for x in json.loads(b):
            for f in x.get("Files") or []:
                out.append(dict(release="视频指纹完全匹配", langs=lang, format=f["Ext"], url=f["Link"]))
    return out


SOURCES = dict(assrt=s_assrt, subhd=s_subhd, opensubtitles=s_opensubtitles, r3sub=s_r3sub,
               addic7ed=s_addic7ed, shooter=s_shooter, subtitlecat=s_subtitlecat)


def ep_match(c, a):
    """True/False when the name states a season/episode, None when it doesn't."""
    s = f"{c.get('title', '')} {c.get('release', '')}"
    m = re.search(r"(?i)\bS(\d{1,2})(?:[ ._-]?E(\d{1,3}))?(?!\d)|\b(\d{1,2})x(\d{2})\b", s)
    if a.season is None or not m:
        return None
    se, ep = int(m[1] or m[3]), m[2] or m[4]
    if se != a.season:
        return False
    return None if a.episode is None or ep is None else int(ep) == a.episode


def cmd_search(a):
    def one(item):
        name, fn = item
        try:
            return name, fn(a), None
        except SubError as e:
            return name, [], str(e)
        except Exception as e:  # one broken site must not sink the others
            return name, [], f"解析失败，网站可能改版: {type(e).__name__}: {e}"
    with ThreadPoolExecutor(len(SOURCES)) as ex:
        res = list(ex.map(one, SOURCES.items()))
    out = {"sources": {}, "candidates": []}
    for name, items, err in res:
        good = []
        for c in items:
            m = ep_match(c, a)
            if m is False:
                continue
            if m:
                c["episode_match"] = True
            if name != "subtitlecat" and MACHINE.search(f"{c.get('origin', '')} {c.get('title', '')} {c.get('release', '')}"):
                c["machine"] = True
            good.append(c)
        dropped = len(items) - len(good)
        out["sources"][name] = err or f"{len(good)} 条" + (f"（另有 {dropped} 条季集不符，已去掉）" if dropped else "")
        for c in good[: a.limit]:
            out["candidates"].append({"source": name, **{k: v for k, v in c.items() if v not in ("", None, False)}})
    print(json.dumps(out, ensure_ascii=False, indent=1))


# ---------- fetch ----------

def decode(b):
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", "replace")
    for enc in ("utf-8-sig", "gb18030", "big5"):
        try:
            s = b.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc == "gb18030":   # Big5 bytes often decode as GB18030 garbage: prefer the likelier reading
            try:
                alt = b.decode("big5")
                if common(alt) > common(s):
                    return alt
            except UnicodeDecodeError:
                pass
        return s
    return b.decode("utf-8", "replace")


def common(s):
    return sum(s.count(c) for c in "的我你是不了在他有人這这就說说嗎吗們们")


SIMP = set("这们说对时会来为个国过还没发问让给从话谁现见样点开关长头边门马东车书买卖听觉认识应该")
TRAD = set("這們說對時會來為個國過還沒發問讓給從話誰現見樣點開關長頭邊門馬東車書買賣聽覺認識應該")


def cues(s, ext):
    """[(end_seconds, text)]"""
    ts = r"(\d+):(\d\d):(\d\d)[.,]\d+"
    out = []
    if ext in (".ass", ".ssa"):
        for line in s.splitlines():
            if line.startswith("Dialogue:"):
                f = line.split(",", 9)
                m = re.match(ts, f[2].strip()) if len(f) == 10 else None
                body = re.sub(r"\{[^}]*\}", "", f[9]) if m else ""
                if m and not re.match(r"\s*m -?\d", body):   # skip vector drawings
                    out.append((int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]), body.replace("\\N", "\n")))
    else:
        for b in re.split(r"\n\s*\n", s.replace("\r\n", "\n").replace("\r", "\n")):
            m = re.search(r"-->\s*(?:(\d+):)?(\d\d):(\d\d)[.,]\d+[^\n]*\n?(.*)", b, re.S)
            if m:
                out.append((int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3]), re.sub(r"<[^>]+>", "", m[4])))
    return out


MACHINE = re.compile(r"(?i)智能体|自主生成|机器翻译|機器翻譯|机翻|機翻|AI\s*(?:翻译|翻譯|生成|字幕|听译)|"
                     r"machine[- ]translat|(?:AI|auto)[- ](?:generated|translated)|translated by (?:AI|google|chatgpt|deepl)")


def describe(p, duration=None):
    ext = p.suffix.lower()
    d = {"file": str(p), "format": ext[1:]}
    if ext not in TEXT_EXT:
        return {**d, "note": "图形或二进制字幕，无法检查语言"}
    s = decode(p.read_bytes())
    p.write_text(s, encoding="utf-8", newline="")   # normalise to UTF-8 so players don't show mojibake
    cs = [c for c in cues(s, ext) if c[1].strip()]
    if not cs:
        return {**d, "lang": "unknown", "note": "没有读到字幕内容，可能是错误页面或损坏"}
    n = len(cs)
    zh = sum(bool(re.search(r"[\u4e00-\u9fff]", t)) for _, t in cs) / n
    kana = sum(bool(re.search(r"[\u3040-\u30ff]", t)) for _, t in cs) / n
    lat = sum(len(re.findall(r"[A-Za-z']{2,}", t)) >= 2 for _, t in cs) / n
    en = sum(len(re.findall(r"(?i)\b(?:the|you|and|to|is|it|of|that|what|this)\b", t)) > 0 for _, t in cs) / n
    body = "".join(t for _, t in cs)
    hant = sum(c in TRAD for c in body) > sum(c in SIMP for c in body)
    if kana > .2:
        lang = "ja"
    elif zh > .3:
        lang = ("zh-Hant" if hant else "zh") + ("-en" if lat > .25 and en > .15 else "")
    elif lat > .3:
        lang = "en" if en > .2 else "other-latin"
    else:
        lang = "unknown"
    # Credits sit at the very start or end; looking further in would catch dialogue.
    credit = next((t for _, t in cs[:4] + cs[-4:] if MACHINE.search(t)), None)
    if credit or MACHINE.search(p.name):
        d["machine"] = re.sub(r"\s+", " ", credit or p.name)[:100]
    end = max(e for e, _ in cs)
    d.update(lang=lang, cues=n, last_cue=f"{end // 3600}:{end % 3600 // 60:02d}:{end % 60:02d}",
             sample=[re.sub(r"\s+", " ", t)[:80] for _, t in cs[n // 2: n // 2 + 2]])
    if duration:
        d["video_length"] = f"{int(duration) // 3600}:{int(duration) % 3600 // 60:02d}:{int(duration) % 60:02d}"
        if end > duration + 5:
            d["warning"] = "字幕比视频还长，版本很可能不对"
        elif end < duration * .8:
            d["warning"] = "字幕结束得太早，可能不完整或版本不对"
    return d


def unpack(b, name, out):
    """Write the subtitle files found in b into out. Archives are untrusted: keep base names only."""
    def put(n, data):
        n = re.sub(r'[\x00-\x1f/\\:]', "_", re.split(r"[/\\]", n)[-1]) or "subtitle"
        p, i = out / n, 1
        while p.exists():
            i += 1
            p = out / f"{Path(n).stem} ({i}){Path(n).suffix}"
        p.write_bytes(data)

    if b[:4] == b"PK\x03\x04":
        total = 0
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            for i in z.infolist():
                n = i.filename
                if not i.flag_bits & 0x800:   # old Chinese zips store GBK names
                    try:
                        n = n.encode("cp437").decode("gb18030")
                    except UnicodeError:
                        pass
                if Path(n).suffix.lower() in SUB_EXT and "__MACOSX" not in n:
                    total += i.file_size
                    if total > MAX_UNPACKED:
                        raise SubError("压缩包解开后过大，已放弃")
                    put(n, z.read(i))
    elif b[:4] == b"Rar!" or b[:6] == b"7z\xbc\xaf\x27\x1c":
        tar = shutil.which("bsdtar")
        if not tar:
            raise SubError("需要 bsdtar 才能解开 rar/7z（macOS 自带）")
        with tempfile.TemporaryDirectory() as tmp:
            arc, d = Path(tmp, "a"), Path(tmp, "x")
            arc.write_bytes(b)
            d.mkdir()
            r = subprocess.run([tar, "-xf", str(arc), "-C", str(d)], capture_output=True, timeout=60)
            for f in sorted(d.rglob("*")):
                if f.is_file() and not f.is_symlink() and f.suffix.lower() in SUB_EXT:
                    put(f.name, f.read_bytes())
            if r.returncode and not any(out.iterdir()):
                raise SubError("解压失败: " + r.stderr.decode("utf-8", "replace")[:200])
    else:
        head = b[:300].lstrip().lower()
        if head.startswith((b"<!doctype", b"<html")):
            raise SubError("拿到的是网页而不是字幕，可能需要登录、验证或已达下载上限")
        if Path(name).suffix.lower() not in SUB_EXT:
            name += ".ass" if b"[script info]" in b[:400].lower() else ".srt"
        put(name, b)


def cmd_fetch(a):
    host = urllib.parse.urlparse(a.url).hostname or ""
    if not any(host == h or host.endswith("." + h) for h in HOSTS):
        raise SubError(f"{host} 不支持自动下载，请把链接给用户手动下载")
    out = Path(tempfile.mkdtemp(prefix="find-subtitles-"))
    jobs, note = [(a.url, None, {})], None
    if "assrt.net/xml/sub/" in a.url:
        dl = first(r"(/download/\d+/[^'\"]+)", page(a.url))
        if not dl:
            raise SubError("详情页里没有下载链接")
        jobs = [("https://assrt.net" + dl, None, {})]
    elif "subtitlecat.com" in host and a.url.endswith(".html"):
        t = page(a.url)
        links = dict(re.findall(r'id="download_([\w-]+)"[^>]*href="([^"]+)"', t))
        jobs = [("https://www.subtitlecat.com" + links[k], None, {}) for k in ("zh-CN", "zh-TW", "en") if k in links]
        note = "Subtitle Cat 上现成的语言: " + ", ".join(links) + "。非原文语言都是机翻。"
        if not jobs:
            raise SubError(note + "没有现成的中文或英文")
    elif "addic7ed.com" in host:
        if "/serie/" in a.url or "/movie/" in a.url:
            print(json.dumps({"versions": addic_versions(a.url)}, ensure_ascii=False, indent=1))
            return
        jobs = [(a.url, None, {"Referer": "https://www.addic7ed.com/"})]
    elif "opensubtitles.com" in host:
        fid, key = first(r"file_id=(\d+)", a.url), os_key()
        if not key:
            raise SubError("未配置 OpenSubtitles API key")
        r = json.loads(http(OS_API + "/download", json.dumps({"file_id": int(fid)}).encode(),
                            {"Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"})[0])
        jobs = [(r["link"], r.get("file_name"), {})]
    for url, name, hdr in jobs:
        b, final, h = http(url, headers=hdr)
        name = name or urllib.parse.unquote(
            first(r'filename="?([^";]+)', h.get("Content-Disposition") or "") or urllib.parse.urlparse(final).path.split("/")[-1])
        unpack(b, name, out)
    dur = video_duration(a)
    files = [describe(p, dur) for p in sorted(out.iterdir())]
    if not files:
        raise SubError("压缩包里没有字幕文件")
    if a.video and dur is None:
        note = (note or "") + "没能读取视频时长（那台机器上可能没有 ffprobe），请自行判断 last_cue 是否合理。"
    print(json.dumps({**({"note": note} if note else {}), "files": files}, ensure_ascii=False, indent=1))


# ---------- save ----------

SAVE_SH = r"""
out=$2 base=$3 lang=$4 ext=$5
if [ -n "$v" ]; then
  [ -f "$v" ] || exit 44
  [ -n "$out" ] || out=$(dirname -- "$v")
  if [ -z "$base" ]; then base=$(basename -- "$v"); base=${base%.*}; fi
fi
case "$out" in "~/"*) out="$HOME/${out#??}";; esac
mkdir -p -- "$out" && cd -- "$out" || exit 1
tmp="./.find-subtitles.$$"
trap 'rm -f -- "$tmp"' EXIT
cat > "$tmp" || exit 1
[ "$(wc -c < "$tmp")" -eq "$6" ] || { echo "传输不完整" >&2; exit 1; }
n="$base$lang$ext" i=1
while [ -e "./$n" ]; do
  if cmp -s -- "$tmp" "./$n"; then printf '%s/%s\n' "$(pwd)" "$n"; exit 0; fi
  i=$((i + 1)); n="$base.$i$lang$ext"
done
mv -- "$tmp" "./$n" && printf '%s/%s\n' "$(pwd)" "$n"
"""


def save_remote(a, src):
    if not a.video and not (a.out and a.name):
        raise SubError("存到服务器需要 --video，或者同时给出 --out 和 --name")
    data = src.read_bytes()
    base = re.sub(r"[/\x00-\x1f]+", " ", a.name or "").strip(" .")
    out = remote(a.ssh, SAVE_SH, a.video or "", a.out or "", base, "." + a.lang if a.lang else "",
                 src.suffix.lower(), str(len(data)), data=data)
    print(f"{ssh_args(a.ssh)[-1]}:{out.decode('utf-8', 'replace').strip()}")


def cmd_save(a):
    if a.ssh:
        if Path(a.file).suffix.lower() not in SUB_EXT or not Path(a.file).is_file():
            raise SubError("不是字幕文件: " + a.file)
        return save_remote(a, Path(a.file))
    src, video = Path(a.file), Path(a.video).expanduser() if a.video else None
    if video and not video.is_file():
        raise SubError("找不到视频文件: " + a.video)
    if not (video or a.name):
        raise SubError("需要 --video 或 --name")
    # Players auto-load a subtitle that sits next to the video and shares its name.
    out = Path(a.out).expanduser() if a.out else video.parent if video else Path.home() / "Downloads"
    if src.suffix.lower() not in SUB_EXT or not src.is_file():
        raise SubError("不是字幕文件: " + a.file)
    out.mkdir(parents=True, exist_ok=True)
    base = re.sub(r'[/\\:\x00-\x1f\s]+', " ", a.name).strip(" .") if a.name else video.stem
    stem = base + (f".{a.lang}" if a.lang else "")
    dst, i = out / (stem + src.suffix.lower()), 1
    while dst.exists():   # never overwrite what the user already has
        if dst.read_bytes() == src.read_bytes():
            break
        i += 1
        dst = out / f"{base}.{i}{'.' + a.lang if a.lang else ''}{src.suffix.lower()}"
    if not dst.exists():
        shutil.copyfile(src, dst)
    print(dst)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("search")
    s.add_argument("--title", help="英文/原文片名")
    s.add_argument("--zh", help="中文片名")
    s.add_argument("--year", type=int)
    s.add_argument("--season", type=int)
    s.add_argument("--episode", type=int)
    s.add_argument("--video", help="本地视频路径（供射手匹配）")
    s.add_argument("--langs", help="OpenSubtitles 语言代码，如 ja,en")
    s.add_argument("--limit", type=int, default=12, help="每个来源最多几条")
    f = sp.add_parser("fetch")
    f.add_argument("url")
    f.add_argument("--video", help="本地视频路径（核对时长）")
    v = sp.add_parser("save")
    v.add_argument("file")
    v.add_argument("--video", help="本地视频路径：默认存到视频旁边并与它同名")
    v.add_argument("--name", help="没有视频文件时的文件名，不含扩展名")
    v.add_argument("--lang", default="", help="zh / zh-Hant / en / zh-en ...")
    v.add_argument("--out", help="用户指定的文件夹；默认视频所在文件夹，没有视频则 ~/Downloads")
    l = sp.add_parser("locate")
    l.add_argument("--url", help="网盘页面的链接")
    l.add_argument("--path", help="页面上显示的路径，如 /夸克/剧集/Severance；名字被截断时保留省略号")
    l.add_argument("--see", action="append", default=[], help="页面上能看到的文件或文件夹名，可重复，用来核实")
    for x in (s, f, v, l):
        x.add_argument("--ssh", help="视频在另一台机器上时的连接方式，如 'root@host -p 2222' 或 ssh 配置里的别名")
    a = p.parse_args()
    if a.cmd == "search" and not (a.title or a.zh):
        p.error("至少给出 --title 或 --zh")
    if a.cmd == "locate" and not (a.url or a.path or a.see):
        p.error("至少给出 --url、--path 或 --see")
    try:
        {"locate": cmd_locate, "search": cmd_search, "fetch": cmd_fetch, "save": cmd_save}[a.cmd](a)
    except SubError as e:
        sys.exit(f"错误: {e}")


if __name__ == "__main__":
    main()
