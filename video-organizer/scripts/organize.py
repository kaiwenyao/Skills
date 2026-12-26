#!/usr/bin/env python3
"""Rename and move films / TV episodes into the layout media libraries expect. Standard library only.

  organize.py scan  DIR                       list what is there and what each name parses as
  organize.py plan  DIR --title T --year Y --source NAME [--source NAME ...] [options]  -> plan file
  organize.py apply PLAN                      check everything, then rename / move
  organize.py undo  [LOG]                     put the last (or the given) run back

DIR is the library folder that holds the shows or films; NAME is an entry inside it.
Files on another machine: add --ssh "root@host -p 22" to scan and plan.
Nothing is ever deleted or overwritten.
"""
import argparse, json, os, re, shlex, subprocess, sys, time
from pathlib import Path, PurePosixPath as P

VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".m2ts", ".wmv", ".flv", ".webm", ".mpg", ".mpeg", ".rmvb", ".rm", ".iso", ".strm"}
SUBS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup", ".smi"}
AUDIO = {".mka", ".ac3", ".eac3", ".dts", ".aac", ".flac"}
PARTIAL = {".part", ".!qb", ".!ut", ".aria2", ".crdownload", ".downloading", ".tmp"}
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "video-organizer"
SMALL = 300  # MB; a "sample" larger than this is probably the real thing


class Stop(Exception):
    pass


# ---------- shell, local or over ssh ----------

def ssh_args(spec):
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
            raise Stop(f"--ssh 只接受 主机 和 -p / -i / -l / -J，不认识: {x}")
        else:
            host = x
        i += 1
    if not host:
        raise Stop("--ssh 缺少主机名")
    # BatchMode: fail instead of prompting for a password or an unknown host key.
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", *opts, "--", host]


def argv(spec, script, *args):
    """The same POSIX sh script runs locally and remotely; arguments are quoted, never interpolated."""
    local = ["sh", "-c", script, "sh", *args]
    return ssh_args(spec) + [" ".join(map(shlex.quote, local))] if spec else local


def failed(code, err):
    err = err.decode("utf-8", "replace").strip()[-400:]
    return Stop(("SSH 连不上: " if code == 255 else "执行失败: ") + err)


LIST = r"""
d=$1; case "$d" in "~") d=$HOME;; "~/"*) d="$HOME/${d#??}";; esac
cd -- "$d" 2>/dev/null || { echo "打不开文件夹: $d" >&2; exit 3; }
pwd -P; printf '\0'
find . -type d -print0; printf '\0'
find . -type f -print0; printf '\0'
find . -type l -print0; printf '\0'
find . -type f -size +%dk -print0
""" % (SMALL * 1024)


def listing(spec, d):
    r = subprocess.run(argv(spec, LIST, d), capture_output=True, stdin=subprocess.DEVNULL)
    if r.returncode not in (0, 1) or not r.stdout:   # 1: find skipped something unreadable
        raise failed(r.returncode, r.stderr)
    root, rest = r.stdout.split(b"\0", 1)
    dec = lambda b: b.decode("utf-8", "surrogateescape")
    # Four lists of NUL-terminated names, each list closed by one more NUL.
    items, groups = dec(rest).split("\0"), [[]]
    for x in items:
        if x == "" and len(groups) < 4:
            groups.append([])
        elif x:
            groups[-1].append(x)
    groups += [[]] * (4 - len(groups))
    clean = lambda g: {x[2:] for x in g if x != "."}
    dirs, files, links, big = map(clean, groups)
    root = dec(root).rstrip("\n")
    if root == "/":
        raise Stop("不能整理系统根目录")
    return root, dirs, files, links, big


# ---------- reading names ----------

CN = {c: i for i, c in enumerate("零一二三四五六七八九十")}


def num(s):
    if s.isdigit():
        return int(s)
    if "十" in s:
        a, b = s.split("十", 1)
        return (CN.get(a, 1) if a else 1) * 10 + (CN.get(b, 0) if b else 0)
    return CN.get(s, 0)


N = r"(\d{1,3}|[零一二三四五六七八九十]{1,3})"
NOISE = re.compile(r"(?i)\b(?:\d{3,4}[pi]|[48]k|[xh][ ._]?26[456]|(?:8|10|12)[ -]?bits?|(?:19|20)\d\d(?!\d)|\d{3,4}x\d{3,4}|"
                   r"(?:ddp?|aac|ac3|dts|flac|eac3|truehd|opus|ma|hd)[ ._-]?\d(?:[ ._]\d)?|[257][ .]1|\d+(?:\.\d+)?fps|mp4|hi10p?|ma10p)\b|"
                   r"\[[0-9A-Fa-f]{8}\]")


def season_of(name):
    m = (re.search(rf"第\s*{N}\s*[季部]", name) or re.search(r"(?i)\b(?:season|series)[ ._-]*(\d{1,2})\b", name)
         or re.search(r"(?i)(?<![a-z0-9])S(\d{1,2})(?![a-z0-9])", name))
    if m:
        return num(m[1])
    return 0 if re.fullmatch(r"(?i)\s*specials?\s*", name) else None


def seasons_range(name):
    return bool(re.search(r"(?i)S\d{1,2}\s*[-~]\s*S?\d{1,2}(?!\d)|seasons?\s*\d+\s*[-~&]\s*\d+|第?[一二三四五六七八九十\d]+\s*[-~至到]\s*[一二三四五六七八九十\d]+季", name))


def episode_of(stem):
    """(season|None, first, last, sure)"""
    m = re.search(r"(?i)(?<![a-z0-9])S(\d{1,2})[ ._-]*E(?:P)?(\d{1,4})(?:(?:[ ._]*-[ ._]*E?P?|[ ._]*E)(\d{1,4})(?![\dpi]))?", stem)
    if m:
        a = int(m[2])
        b = int(m[3]) if m[3] else a
        return int(m[1]), a, b if a < b <= a + 20 else a, True
    m = re.search(r"(?<![\dA-Za-z])(\d{1,2})x(\d{2,3})(?!\d)", stem)
    if m:
        return int(m[1]), int(m[2]), int(m[2]), True
    m = re.search(rf"第\s*{N}\s*[集话話回]", stem)
    if m:
        return season_of(stem), num(m[1]), num(m[1]), True
    m = re.search(r"(?i)(?<![a-z0-9])E(?:P|pisode)?[ ._-]*(\d{1,4})(?:v\d)?(?![a-z0-9])", stem)
    if m:
        return season_of(stem), int(m[1]), int(m[1]), True
    s = NOISE.sub(" ", stem)
    s = re.sub(r"(?i)(?<![a-z0-9])S\d{1,2}(?![a-z0-9])|第\s*\S{1,3}\s*季|season[ ._-]*\d+", " ", s)
    for pat in (r"[\[【](\d{1,3})(?:v\d)?(?:[ _-]*END)?[\]】]", r"\s-\s(\d{1,3})(?:v\d)?(?=\s|$|\[|\()", r"^\s*(\d{1,3})(?:v\d)?(?=$|[ ._\-\[(])"):
        m = re.findall(pat, s)
        if len(set(m)) == 1:
            return season_of(stem), int(m[0]), int(m[0]), False
    return None


EXTRA = [("trailers", r"trailers?|teasers?|预告|預告"), ("samples", r"samples?|样片"),
         ("behind the scenes", r"behind[ ._-]the[ ._-]scenes|making[ ._-]of|幕后|幕後"),
         ("deleted scenes", r"deleted[ ._-]scenes?|删减片段"), ("interviews", r"interviews?|采访|访谈"),
         ("featurettes", r"featurettes?"),
         ("extras", r"extras?|bonus|花絮|特典|番外花絮|NC(?:OP|ED)\w*|creditless|menu\d*|PV\d*|CM\d*|bloopers?")]
KINDS = {"trailers", "samples", "behind the scenes", "deleted scenes", "interviews", "scenes", "shorts", "featurettes",
         "clips", "other", "extras", "theme-music", "backdrops"}
SPECIAL = re.compile(r"(?i)(?<![a-z0-9])(?:SP|OVA|OAD|special)[ ._-]?\d*(?![a-z])|特别篇|特別篇|番外")


def extra_kind(s, whole):
    for kind, pat in EXTRA:
        rx = rf"(?i)\W*(?:{pat})\W*" if whole else rf"(?i)(?<![a-z0-9])(?:{pat})(?![a-z0-9])"
        if (re.fullmatch if whole else re.search)(rx, s):
            return kind
    return None


def resolution(s):
    m = re.search(r"(?i)(?<!\d)(\d{3,4}[pi])\b|\b(4k|uhd)\b", s)
    return (m[1].lower() if m[1] else "2160p") if m else None


# ---------- subtitle tags. Jellyfin's own codes: ze = Chinese (Bilingual) ----------

LANG = {**dict.fromkeys("chs sc gb zhs zh-cn zh-hans zh_cn 简 简体 简中 简体中文".split(), "zh-cn"),
        **dict.fromkeys("cht tc big5 zht zh-tw zh-hant zh_tw 繁 繁体 繁體 繁中 繁體中文 繁体中文".split(), "zh-tw"),
        **dict.fromkeys("zh chi zho chinese 中文 中字".split(), "zh"),
        **dict.fromkeys("en eng english 英 英文 英语".split(), "en"),
        **dict.fromkeys("ja jp jpn japanese 日 日文 日语".split(), "ja"), **dict.fromkeys("ko kor korean 韩 韩文".split(), "ko")}
FLAGS = {"forced", "foreign", "default", "sdh", "cc", "hi"}
BI = {"ze": "ze", "zh-en": "ze", "zh-hant-en": "繁英.ze", "双语": "ze", "中英": "ze", "中英双语": "ze", "简英": "ze", "简英双语": "ze", "繁英": "繁英.ze", "繁英双语": "繁英.ze",
      **dict.fromkeys("jpsc scjp gbjp jpgb chsjp jpchs chsjpn jpnchs 简日 简日双语".split(), "简日.ze"),
      **dict.fromkeys("jptc tcjp chtjp jpcht chtjpn jpncht 繁日 繁日双语".split(), "繁日.ze")}


def one_tag(t):
    k = t.strip().lower()
    if k in BI:
        return BI[k]
    if k in LANG:
        return LANG[k]
    parts = [LANG.get(x.strip()) for x in re.split(r"[&+_,]|(?<=[a-z\u4e00-\u9fff])-(?=[a-z\u4e00-\u9fff])", k) if x.strip()]
    if len(parts) == 2 and all(parts):
        zh, other = sorted(parts, key=lambda x: not x.startswith("zh"))
        if zh.startswith("zh") and other == "en":
            return "繁英.ze" if zh == "zh-tw" else "ze"
        if zh.startswith("zh"):
            return f"{'繁' if zh == 'zh-tw' else '中'}{ {'ja': '日', 'ko': '韩'}.get(other, other)}.ze"
    return None


def sub_tags(stem, video_stem):
    """Language / flag suffix to keep. Text we don't understand stays as a track title."""
    if video_stem and stem.lower().startswith(video_stem.lower()):
        toks = [t for t in stem[len(video_stem):].split(".") if t.strip(" -_")]
        known = False
    else:   # different release name: only trust recognisable tokens at the end
        toks, known = re.split(r"[.\[\]【】\s]+", stem)[-4:], True
    out = []
    for t in toks:
        t = t.strip(" -_[]()")
        r = one_tag(t) or (t.lower() if t.lower() in FLAGS else None)
        if r and not (out and out[-1].endswith(".ze") and r == "ze"):
            out.append(r)
        elif r:
            continue
        elif known:
            out = []
        elif t:
            out.append(t)
    return "".join("." + x for x in out)


# ---------- plan ----------

def safe(name):
    name = re.sub(r"\s*[:：]\s*", " - ", name)
    name = re.sub(r'[<>"/\\|?*\x00-\x1f]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        raise Stop("片名为空")
    return name


def hidden(p):
    return any(x.startswith((".", "@")) or x.lower() in ("lost+found", "#recycle", "$recycle.bin") for x in P(p).parts)


class Plan:
    def __init__(self, tree):
        self.root, self.dirs, self.files, self.links, self.big = tree
        self.moves, self.skipped, self.guessed, self.taken = [], [], [], {}

    def skip(self, f, why):
        self.skipped.append({"file": f, "why": why})

    def move(self, src, dst):
        if dst in self.taken:
            return self.skip(src, f"和 {self.taken[dst]} 会变成同一个名字")
        self.taken[dst] = src
        self.moves.append((src, dst))

    def members(self, sources):
        out = []
        for s in sources:
            s = s.strip("/")
            if s.startswith("./"):
                s = s[2:]
            if not s or ".." in P(s).parts:
                raise Stop(f"--source 必须是文件夹里的某一项: {s}")
            if s in self.dirs:
                got = [f for f in self.files if f.startswith(s + "/")]
                self.skipped += [{"file": f, "why": "符号链接，移动后可能失效"} for f in sorted(self.links) if f.startswith(s + "/")]
            elif s in self.files:   # a loose file brings its subtitles along
                stem = str(P(s).with_suffix(""))
                got = [f for f in self.files if f == s or (f.startswith(stem + ".") and P(f).suffix.lower() in SUBS | AUDIO | {".nfo"})]
            else:
                raise Stop(f"找不到: {s}")
            out += [(f, s) for f in got if not hidden(f)]
        return sorted(set(out))

    def add(self, item):
        title = re.sub(rf"\s*\({item.get('year')}\)\s*$", "", item["title"])   # tolerate "Dark (2017)" as a title
        base = safe(title) + (f" ({item['year']})" if item.get("year") else "")
        top = base + (f" [{item['id']}]" if item.get("id") else "")
        sources, kind = item["sources"], item.get("type", "show")
        mem = self.members(sources)
        bad = [f for f, _ in mem if P(f).suffix.lower() in PARTIAL]
        if bad:
            raise Stop(f"还有没下载完的文件，先不整理: {bad[0]}")
        disc = [f for f, _ in mem if re.search(r"(?i)(^|/)(BDMV|VIDEO_TS)/", f)]
        others = [], [], []
        vids, subs, side = others
        for f, s in mem:
            ext = P(f).suffix.lower()
            if "\n" in f:
                self.skip(f, "文件名里有换行")
            elif f in disc:
                continue
            elif ext in VIDEO:
                vids.append((f, s))
            elif ext in SUBS:
                subs.append((f, s))
            elif ext in AUDIO or ext == ".nfo" or re.search(r"(?i)-thumb\.(jpg|png)$", f):
                side.append(f)
        if disc and kind == "show":
            self.skip(disc[0], "蓝光或 DVD 原盘结构，剧集里无法自动拆分")
        main = {}
        for f, s in vids:
            inner = P(f).relative_to(s).parts[:-1] if f != s else ()
            stem = P(f).stem
            ep = episode_of(stem)
            ek = next((k for k in (d.lower() if d.lower() in KINDS else extra_kind(d, True) for d in inner) if k), None)
            if not ek and not (ep and ep[3] and not re.search(r"(?i)[ ._-](?:sample|trailer)$", stem)):
                ek = extra_kind(self.strip_title(stem, item), False)
            if ek == "samples" and f in self.big:
                ek = None
            if ek:   # Jellyfin ignores case here, so keep an existing "Featurettes" as it is
                ek = next((d for d in inner if d.lower() in KINDS), ek)
                self.move(f, f"{top}/{ek}/{P(f).name}")
            elif kind == "movie":
                main.setdefault("movie", []).append(f)
            else:
                self.episode(f, s, inner, ep, item, main)
        names = self.name_videos(main, base if kind == "show" else top, top, kind)
        self.follow(subs, names, item, kind)
        for f in side:
            v = max((v for v in names if P(f).parent == P(v).parent and P(f).name.startswith(P(v).stem)), key=len, default=None)
            if v:
                self.move(f, str(P(names[v]).with_suffix("")) + P(f).name[len(P(v).stem):])
        return top, sources, bool(disc) and kind == "movie"

    @staticmethod
    def strip_title(stem, item):
        """A show called 'Extras' or 'Trailer Park Boys' must not look like bonus material."""
        words = re.findall(r"\w+", item["title"])
        return re.sub(r"(?i)" + r"\W+".join(map(re.escape, words)), " ", stem, count=1) if words else stem

    def episode(self, f, s, inner, ep, item, main):
        if not ep:
            why = "特别篇，需要查数据库对应到 S00Exx" if SPECIAL.search(P(f).stem) else "看不出是第几集"
            return self.skip(f, why)
        se, a, b, sure = ep
        if not sure and SPECIAL.search(P(f).stem):
            return self.skip(f, "特别篇，需要查数据库对应到 S00Exx")
        if item.get("season") is not None:
            se = item["season"]
        if se is None:
            se = next((x for x in map(season_of, reversed(inner)) if x is not None), None)
        if se is None and not seasons_range(P(s).name):
            se = season_of(P(s).name)
        if se is None:
            if seasons_range(P(s).name):
                return self.skip(f, "文件夹含多季，看不出这集属于哪一季")
            se = 1
        off = item.get("offset") or 0
        a, b = a + off, b + off
        if a < 0 or (a == 0 and off):
            return self.skip(f, "按偏移量计算后集数不对")
        if not sure:
            self.guessed.append(f"{f} -> S{se:02d}E{a:02d}")
        main.setdefault((se, a, b), []).append(f)

    def name_videos(self, main, base, top, kind):
        names = {}
        for key, fs in sorted(main.items(), key=str):
            if kind == "movie":
                stem = f"{top}/{base}"
            else:
                se, a, b = key
                stem = f"{top}/Season {se:02d}/{base} S{se:02d}E{a:02d}" + (f"-E{b:02d}" if b != a else "")
            labels = [""]
            if len(fs) > 1:
                parts = [re.search(r"(?i)(?<![a-z0-9])(?:part|cd|disc|pt)[ ._-]?(\d)(?!\d)", P(f).stem) for f in fs]
                res = [resolution(P(f).name) or resolution(f) for f in fs]
                if all(res) and len(set(res)) == len(fs):
                    labels = [f" - {r}" for r in res]
                elif kind == "show" and all(parts) and len({m[1] for m in parts}) == len(fs):
                    labels = [f" Part {m[1]}" for m in parts]
                else:
                    for f in fs:
                        self.skip(f, "同一部电影有多个视频，分不清" if kind == "movie" else f"有多个文件都像 S{key[0]:02d}E{key[1]:02d}")
                    continue
            for f, l in zip(fs, labels):
                names[f] = stem + l + P(f).suffix.lower()
                self.move(f, names[f])
        return names

    def follow(self, subs, names, item, kind):
        """Subtitles go next to their video and share its name."""
        by_ep = {}
        if kind == "show":
            for v, dst in names.items():
                m = re.search(r"/Season (\d+)/.* S\d+E(\d+)", dst)
                by_ep.setdefault((int(m[1]), int(m[2])), []).append(v)
        for f, s in subs:
            stem = P(f).stem
            near = [v for v in names if stem.lower().startswith(P(v).stem.lower()) and not P(v).stem[-1:].isdigit() | (stem[len(P(v).stem):][:1].isdigit())]
            near = near or [v for v in names if stem.lower() == P(v).stem.lower() or stem.lower().startswith(P(v).stem.lower() + ".")]
            v = max(near, key=lambda v: (len(P(v).stem), P(v).parent == P(f).parent), default=None)
            matched = P(v).stem if v else None
            if not v and kind == "movie" and len(names) == 1:
                v = next(iter(names))
            if not v and kind == "show":
                tmp = {}
                inner = P(f).relative_to(s).parts[:-1] if f != s else ()
                keep = len(self.skipped), len(self.guessed)
                self.episode(f, s, inner, episode_of(stem), item, tmp)
                del self.skipped[keep[0]:], self.guessed[keep[1]:]
                hit = by_ep.get(next(iter(tmp))[:2], []) if tmp else []
                v = hit[0] if len(hit) == 1 else None
            if not v:
                self.skip(f, "找不到对应的视频")
                continue
            head, ext = str(P(names[v]).with_suffix("")), P(f).suffix.lower()
            tags = sub_tags(stem, matched)
            dst, i = head + tags + ext, 1
            while dst in self.taken:   # two subtitles with the same language: number the track title
                i += 1
                dst = f"{head}.{i}{tags}{ext}"
            self.move(f, dst)


def build(tree, items):
    pl, ops, tops = Plan(tree), [], {}
    dir_ops = []
    for it in items:
        top, sources, disc = pl.add(it)
        first = next((s.strip("/") for s in sources if s.strip("/") in pl.dirs and "/" not in s.strip("/")), None)
        # Rename the folder itself when possible, so posters and other leftovers stay with it.
        if first and first != top and first not in tops.values() and top not in tops:
            exists = next((d for d in pl.dirs if d.lower() == top.lower() and d != first), None)
            if not exists:
                dir_ops.append(("d", first, top))
                tops[top] = first
        if disc and top not in tops and first != top:
            raise Stop("原盘电影需要放在自己的文件夹里")
    ren = {a: b for _, a, b in dir_ops}
    now = lambda f: next((ren[a] + f[len(a):] for a in ren if f.startswith(a + "/")), f)
    # A whole season folder is renamed too, e.g. "S01" -> "Season 01", keeping its artwork.
    by_dir = {}
    for s, d in pl.moves:
        if re.search(r"/Season \d\d/", d) and P(s).suffix.lower() in VIDEO:
            by_dir.setdefault(str(P(now(s)).parent), set()).add(str(P(d).parent))
    all_dirs, seas = {now(d + "/")[:-1] for d in pl.dirs}, {}
    for d, to in sorted(by_dir.items()):
        t = next(iter(to))
        if len(to) == 1 and d != t and P(d).parent == P(t).parent and t not in seas.values() \
                and not any(x == t or (x.lower() == t.lower() and x != d) for x in all_dirs):
            seas[d] = t
    dir_ops += [("d", a, b) for a, b in seas.items()]
    now2 = lambda f: next((seas[a] + g[len(a):] for a in seas if g.startswith(a + "/")), g) if (g := now(f)) else g
    files = [("f", now2(s), d) for s, d in pl.moves if now2(s) != d]
    busy = {s for _, s, _ in files}
    first, last = [], []
    for i, (k, s, d) in enumerate(files):   # A->B while B->C: park A first
        if d in busy and d != s:
            tmp = f"{P(d).parent}/.organizer-{i}.tmp"
            first.append((k, s, tmp))
            last.append((k, tmp, d))
        else:
            first.append((k, s, d))
    # Parked files must leave their old names before anyone takes them.
    first.sort(key=lambda o: not o[2].endswith(".tmp"))
    return pl, dir_ops + first + last


def simulate(tree, ops):
    """Run the plan against the current listing; any clash stops everything before a file is touched."""
    _, dirs, files, links, _ = tree
    dirs, files = set(dirs), set(files) | set(links)
    fold = {x.lower(): x for x in dirs | files}
    emptied = set()
    for k, s, d in ops:
        for x in (s, d):
            if not x or x.startswith(("/", "-")) and x.startswith("/") or ".." in P(x).parts or "\n" in x or "\r" in x:
                raise Stop(f"计划里有不安全的路径: {x!r}")
        have = dirs if k == "d" else files
        if s not in have:
            raise Stop(f"文件和计划对不上了，请重新 plan: {s}")
        clash = fold.get(d.lower())
        if clash and clash != s:
            raise Stop(f"目标已存在，不会覆盖: {d}")
        if len(P(d).name.encode("utf-8", "surrogateescape")) > 255:
            raise Stop(f"文件名太长: {d}")
        if k == "d":
            mv = lambda x: d + x[len(s):] if x == s or x.startswith(s + "/") else x
            dirs, files = {mv(x) for x in dirs}, {mv(x) for x in files}
        else:
            files.remove(s)
            files.add(d)
            emptied.add(str(P(s).parent))
        p = P(d).parent
        while str(p) != ".":
            if str(p) in files:
                raise Stop(f"目标文件夹和文件重名: {p}")
            dirs.add(str(p))
            p = p.parent
        fold = {x.lower(): x for x in dirs | files}
    # Folders this run emptied. Only empty ones are removed (rmdir), never files.
    gone, todo = [], sorted((x for x in emptied if x != "."), key=lambda x: -len(P(x).parts))
    while todo:
        x = todo.pop(0)
        if x in dirs and not any(y.startswith(x + "/") for y in dirs | files):
            dirs.remove(x)
            gone.append(x)
            if str(P(x).parent) != ".":
                todo.append(str(P(x).parent))
    return gone


# ---------- apply / undo ----------

RUN = r"""
cd -- "$1" || exit 3
i=0
while IFS= read -r k && IFS= read -r s && IFS= read -r d; do
  if [ "$k" = r ]; then rmdir -- "./$s" 2>/dev/null; echo "ok $i"; i=$((i+1)); continue; fi
  if [ "$k" = m ]; then mkdir -p -- "./$s" || exit 4; echo "ok $i"; i=$((i+1)); continue; fi
  [ -e "./$s" ] || [ -L "./$s" ] || { echo "不见了: $s" >&2; exit 4; }
  case "$d" in */*) mkdir -p -- "./${d%/*}" || exit 4;; esac
  if [ "$k" = c ]; then
    t="./$d.organizer-case"; [ -e "$t" ] && { echo "临时名已存在: $t" >&2; exit 4; }
    mv -- "./$s" "$t" </dev/null && mv -- "$t" "./$d" </dev/null || exit 4
  else
    if [ -e "./$d" ] || [ -L "./$d" ]; then echo "目标已存在: $d" >&2; exit 4; fi
    mv -- "./$s" "./$d" </dev/null || exit 4
  fi
  echo "ok $i"; i=$((i+1))
done
"""


def execute(spec, root, ops, on_ok):
    lines = "".join(f"{k}\n{s}\n{d}\n" for k, s, d in ops).encode("utf-8", "surrogateescape")
    p = subprocess.Popen(argv(spec, RUN, root), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    import threading
    err = []
    def feed():
        try:
            p.stdin.write(lines)
            p.stdin.close()
        except OSError:
            pass
    ts = [threading.Thread(target=feed), threading.Thread(target=lambda: err.append(p.stderr.read()))]
    [t.start() for t in ts]
    n = 0
    for line in p.stdout:
        if line.startswith(b"ok "):
            n += 1
            on_ok(n)
    p.wait()
    [t.join() for t in ts]
    return n, p.returncode, b"".join(err)


def case(k, s, d):
    return "c" if s.lower() == d.lower() else k


def cmd_apply(a):
    try:
        plan = json.loads(Path(a.plan).read_text())
        spec, root = plan.get("ssh"), plan["root"]
        ops = [tuple(o) for o in plan["ops"]]
    except (OSError, ValueError, KeyError) as e:
        raise Stop(f"读不了计划文件: {e}")
    if not ops:
        print("没有需要改的，已经符合规范。")
        return
    if any(len(o) != 3 or o[0] not in ("d", "f") for o in ops):
        raise Stop('ops 的每一项应为 ["f" 或 "d", 原路径, 新路径]')
    gone = simulate(listing(spec, root), ops)
    run = [(case(k, s, d), s, d) for k, s, d in ops] + [("r", x, "") for x in gone]
    STATE.mkdir(parents=True, exist_ok=True)
    log = STATE / (time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}.json")
    rec = {"ssh": spec, "root": root, "ops": run, "done": 0}
    save = lambda n=0: (rec.update(done=n), log.write_text(json.dumps(rec)))
    save()   # written before the first rename, so a dropped connection can still be undone
    n, code, err = execute(spec, root, run, save)
    moved = sum(k != "r" for k, _, _ in run[:n])
    print(f"完成 {moved}/{len(ops)} 项。撤销: organize.py undo {shlex.quote(str(log))}")
    if n < len(run):
        raise Stop(f"中途停下，之后的都没动。{failed(code, err)}")


def cmd_undo(a):
    logs = sorted(STATE.glob("*.json"))
    if not a.log and not logs:
        raise Stop("没有可撤销的记录")
    log = Path(a.log) if a.log else logs[-1]
    rec = json.loads(log.read_text())
    root, dirs, files, links, _ = listing(rec["ssh"], rec["root"])
    have = dirs | files | links
    # The step after the last confirmed one may have happened just as the connection dropped.
    todo, made = [], []
    for k, s, d in reversed(rec["ops"][:rec["done"] + 1]):
        if k == "r":
            todo.append(("m", s, ""))
            continue
        todo.append((k, d, s))
        made.append(str(P(d).parent))
    if rec["done"] < len(rec["ops"]) and todo and todo[0][0] != "m" and todo[0][1] not in have:
        todo.pop(0)
    back = [o for o in todo if o[0] != "m"]
    if back and back[0][1] not in have:
        raise Stop(f"文件之后又被改动过，不能自动撤销: {back[0][1]}")
    parents = {str(q) for m in made for q in (P(m), *P(m).parents) if str(q) != "."}
    todo += [("r", x, "") for x in sorted(parents, key=lambda x: -len(P(x).parts)) if x not in {s for k, s, _ in rec["ops"] if k == "r"}]
    n, code, err = execute(rec["ssh"], rec["root"], todo, lambda n: None)
    if n < len(todo):
        raise Stop(f"撤销中途停下（完成 {n} 步）。{failed(code, err)}")
    log.rename(log.with_suffix(".undone"))
    print(f"已撤销 {len(back)} 项，恢复原来的名字和位置。")


# ---------- commands ----------

def cmd_scan(a):
    root, dirs, files, links, big = listing(a.ssh, a.dir)
    print(f"根目录: {root}   共 {len(files)} 个文件")
    groups = {}
    for f in sorted(files | links):
        if not hidden(f):
            groups.setdefault(P(f).parts[0] if "/" in f else ".", []).append(f)
    for g, fs in groups.items():
        print(f"\n## {'（直接放在根目录的文件）' if g == '.' else g}")
        for f in fs[: a.limit]:
            ext, note = P(f).suffix.lower(), ""
            if ext in VIDEO:
                e = episode_of(P(f).stem)
                note = "  => " + (f"S{'??' if e[0] is None else '%02d' % e[0]}E{e[1]:02d}" + (f"-E{e[2]:02d}" if e[2] != e[1] else "") + ("" if e[3] else " (猜测)") if e else "没有集数")
            print("  " + (f if g == "." else f[len(g) + 1:]) + (" [链接]" if f in links else "") + note)
        if len(fs) > a.limit:
            print(f"  …… 还有 {len(fs) - a.limit} 个（用 --limit 查看更多）")


def cmd_plan(a):
    if a.items:
        items = json.loads(Path(a.items).read_text())
    else:
        if not a.title or not a.source:
            raise Stop("需要 --title 和 --source，或者 --items")
        items = [dict(type=a.type, title=a.title, year=a.year, id=a.id, season=a.season, offset=a.offset, sources=a.source)]
    for it in items:
        if it.get("id") and not re.fullmatch(r"(?:tmdbid|imdbid|tvdbid)-\w+", it["id"]):
            raise Stop("--id 的格式如 tmdbid-95396")
    tree = listing(a.ssh, a.dir)
    pl, ops = build(tree, items)
    gone = simulate(tree, ops)
    out = Path(a.out) if a.out else STATE / "plans" / (time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    data = {"ssh": a.ssh, "root": tree[0], "ops": ops}
    try:
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except UnicodeEncodeError:   # names that are not valid UTF-8 survive as escapes
        out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"根目录: {(a.ssh + ' : ') if a.ssh else ''}{tree[0]}\n")
    print(f"改名和移动（{len(ops)} 项）:")
    for k, s, d in ops:
        print(f"  {'[文件夹] ' if k == 'd' else ''}{s}\n    -> {d}")
    for title, xs in (("集数是从单独的数字猜的，请核对", pl.guessed), ("保持不动，需要判断", [f"{x['file']}  （{x['why']}）" for x in pl.skipped]),
                      ("移空后会删掉的空文件夹", gone)):
        if xs:
            print(f"\n{title}（{len(xs)}）:\n  " + "\n  ".join(xs))
    print(f"\n计划文件: {out}")


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="backslashreplace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("scan")
    s.add_argument("--limit", type=int, default=60, help="每个文件夹最多列出多少个文件")
    n = sp.add_parser("plan")
    for x in (s, n):
        x.add_argument("dir")
        x.add_argument("--ssh", help="如 'root@host -p 2222' 或 SSH 配置里的别名")
    n.add_argument("--type", choices=("show", "movie"), default="show")
    n.add_argument("--title", help="数据库里的英文名或原名")
    n.add_argument("--year", type=int, help="首播或上映年份")
    n.add_argument("--id", help="可选，如 tmdbid-95396")
    n.add_argument("--source", action="append", help="DIR 里属于这部作品的文件夹或文件，可重复")
    n.add_argument("--season", type=int, help="强制指定季数")
    n.add_argument("--offset", type=int, help="集数加上这个数，如第二季从 26 开始编号时用 -25")
    n.add_argument("--items", help="一次整理多部作品的 JSON 文件")
    n.add_argument("--out", help="计划文件的保存位置")
    y = sp.add_parser("apply")
    y.add_argument("plan")
    u = sp.add_parser("undo")
    u.add_argument("log", nargs="?")
    a = p.parse_args()
    try:
        dict(scan=cmd_scan, plan=cmd_plan, apply=cmd_apply, undo=cmd_undo)[a.cmd](a)
    except Stop as e:
        sys.exit(f"错误: {e}")


if __name__ == "__main__":
    main()
