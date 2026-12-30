# 来源说明

2026 年 12 月实测。站点域名、反爬策略和接口会变；先运行 `magnet.py search`，以返回的 `sources` 状态为准。某来源长期 0 条或“查询失败”时，再看对应小节排查。

## 脚本内置来源

| 来源 | `--source` 键 | 擅长 | 搜索方式 | 做种/体积 | 备注 |
|---|---|---|---|---|---|
| The Pirate Bay | `thepiratebay` | 电影、欧美剧、游戏、软件、音乐、4K Remux | apibay JSON | 有 | 网页详情由 JS 渲染，脚本走 apibay；搜索很模糊，需按词元过滤 |
| Nyaa | `nyaa` | 动画、日影、日剧、生肉、粉丝字幕组 | HTML，按做种数排序 | 有 | 中文字幕版本最集中；语言/音轨写在简介和文件名里 |
| 动漫花园 DMHY | `dmhy` | 中文动画字幕组、剧场版、新番 | RSS | 无 | 磁力在 enclosure 里，可能是 base32 hash，脚本转成 hex |
| ACG.RIP | `acg` | 中文动画/剧场版资源聚合 | RSS + `.torrent` | RSS 无，脚本解析种子 | 需要为候选种子解析出磁力，比 TPB/Nyaa 稍慢 |
| Internet Archive | `archive` | 老电影、档案、音乐、书、公共数据集 | advancedsearch JSON | 无做种数，有下载次数 | 只列带 `licenseurl` 的条目；`license`/`rights` 是上传者填写的元数据 |
| Academic Torrents | `academic` | 论文、研究数据集 | database.xml | 无 | 按标题词集合匹配 |
| 项目官网 | 用 `torrent <URL>` | Linux、开源软件、开源游戏 | 官网 `.torrent` | 无 | 优先官网文件，第三方重打包可能被改动 |

`auto` 默认组合见 `SKILL.md`。需要只查一个来源时用 `--source thepiratebay`；跨来源对比用 `--source all` 或逗号列表。

## The Pirate Bay（apibay）

- 搜索：`https://apibay.org/q.php?q=<关键词>&cat=0`
- 详情：`https://apibay.org/t.php?id=<id>`
- 文件列表：`https://apibay.org/f.php?id=<id>`
- 页面链接：`https://thepiratebay.org/description.php?id=<id>`

关键字段：`id`、`name`、`info_hash`（40 位 hex）、`size`（字节）、`seeders`、`leechers`、`added`（Unix 时间戳）、`category`、`username`、`status`（`vip` / `trusted` / `member`）、`imdb`、`num_files`、`descr`。

注意点：

- `q.php` 是模糊匹配。搜 `Weathering with You` 会返回标题里带 `You` 的无关电影，搜 `Harry Potter S01E03` 会返回 `Harry Potter Wizards of Baking S01E03`。脚本会要求查询词全部出现在标题中，同名综艺和衍生节目仍要 `--exclude`。
- 没有结果时返回单条 `id: "0"`、`info_hash` 全 0 的占位项；脚本已过滤。
- 详情页 HTML 只有空壳，直接 curl 页面拿不到大小和 hash；用 `t.php` / `f.php` 或 `magnet.py inspect`。
- 旧条目的 `f.php` 可能是空列表，此时以 `t.php` 的标题、大小和描述为准。
- 分类 ID 常查：`201/207/211` 普通/HD/4K 电影，`205/208/212` 普通/HD/4K 剧集，`401` PC 游戏，`301/302/303` 软件，`101/104` 音乐/FLAC，`601` 电子书。脚本会把分类转成可读名称。
- 磁力由 `info_hash` + 显示名 + 公共 tracker 生成；优先使用脚本返回的 `magnet` 字段，不要手改 hash。

## Nyaa

- 搜索：`https://nyaa.si/?f=0&c=0_0&q=<关键词>&s=seeders&o=desc`
- 详情：`https://nyaa.si/view/<id>`
- 种子下载：`https://nyaa.si/download/<id>.torrent`

注意点：

- 返回通常是 gzip 压缩的 HTML；脚本已带 `Accept-Encoding: gzip` 并自动解压。手写抓取时 curl 要加 `--compressed`。
- 搜索页每行有：分类、标题、下载/磁力、体积、发布时间、`seeders`、`leechers`、`completed`。脚本解析成 `seeders`、`leechers`、`completed`、`size`、`date` 等字段。
- 标题里的语言标记不总是完整：`Multi-Subs` 可能不含中文。必须看详情页简介或 `inspect` 的 `files`：
  - 中文相关：`简日双语`、`繁日双语`、`简繁日外挂`、`中日英内封`、`中英双语`、`简体`、`繁体`、`CHS`/`CHT`。
  - 容器/字幕：`内封`（字幕轨在 MKV 里，IINA 可直接切换）、`外挂`（附带 `.ass`/`.srt`）、`PGS`（图形字幕）、`ASS`/`SRT`。
  - 音轨：`Dual Audio` 常有日语+英语配音；只写 `Japanese` 就是日语原声。`Multi-Audio` 的语言看简介。
- 文件列表里出现多个 `EP01`～`EP10` 才是全集包；MagicStar 等发布还会把每集的 `Chs.srt`、`Cht.srt`、`Eng.srt`、`Jpn.srt` 分开列出来。
- 常见发布组/标签（只作检索线索，实际以简介为准）：
  - 中文动画/剧场版：`LoliHouse`、`喵萌奶茶屋`、`VCB-Studio`、`DBD-Raws`、`LoliHouse & VCB-Studio`。
  - 日剧/日影/动画英字或中字：`MagicStar`、`Judas`、`EMBER`、`Anime Time`、`DB`、`Beatrice-Raws`、`Arg0`、`Moozzi2`。
  - 欧美影视：`CHDWEB`、`BONE`、`OFT`、`HONE`、`CAKES`、`MeGusta`、`TBK`、`NeoNoir`、`FGT`、`hallowed`。
- 2026 剧版《Harry Potter》在 Nyaa 上可能只有单集或没有；优先回 TPB 查 `S01E01`/`S01E02`。2018 日剧《Unnatural》在 TPB 没有合适结果，但 Nyaa 有 MagicStar 1080p 中字全集。

## 动漫花园 DMHY

- 搜索 RSS：`https://share.dmhy.org/topics/rss/rss.xml?keyword=<关键词>`
- 每个 `<item>` 的 `title`、`link`、`pubDate`、`category`、`author` 和 `enclosure url`（磁力）。
- RSS 不提供做种数和体积；适合补充中文粉丝字幕组版本，例如 `[简体内嵌]`、`[繁日双语]`、`[简繁内封]`。
- 磁力里可能是 32 位 base32 hash 和空 `dn`；脚本转成 40 位 hex 并补上标题。原始磁力也保留 tracker。
- 结果按发布时间倒序；和 TPB/Nyaa 的同名版本对比后再推荐，不要仅凭标题写“高清”就选。

## ACG.RIP

- 搜索 RSS：`https://acg.rip/.xml?term=<关键词>`
- 每个 `<item>` 给 `title`、`link`、`pubDate`、`enclosure url`（`.torrent`）和 `torrent:contentLength`（字节）。
- 脚本会对筛选出的前 `--limit` 条下载 `.torrent` 并解析成磁力；如果某条 `magnet` 为 null 且有 `error`，说明那个种子解析失败，换其他来源。
- 适合中文动画/剧场版；没有做种数，体积以 RSS 的 `contentLength` 或解析结果为准。

## Internet Archive / Academic Torrents / 项目官网

- Internet Archive 搜索接口：`https://archive.org/advancedsearch.php`，筛选 `format:"Archive BitTorrent"` 和 `licenseurl:*`。结果有 `page`、`torrent`、`magnet`、`size_mb`、`license`、`rights`、`downloads`；`license` 是上传者填写的内容，和标题、年份、文件列表一起核对。
- Academic Torrents 数据文件：`https://academictorrents.com/database.xml`。结果有 `page`、`torrent`、`magnet`、`size_mb`；无做种数。
- 项目官网：找 `releases.ubuntu.com`、各类 `download` / `releases` 页面上的 `.torrent` 链接，然后运行：

```bash
python3 scripts/magnet.py torrent "https://example.org/releases/foo.torrent"
```

脚本会从种子文件的 `info` 字典计算 SHA-1 并拼接 tracker / webseed；只有 v2 哈希的种子会提示直接使用 `.torrent` 地址。

## 补充索引（脚本未接入，手动检索）

这些站点可作 TPB/Nyaa 的补充；域名会变，打不开时换镜像或直接用浏览器访问。

| 站点 | 常用入口 | 适合 | 备注 |
|---|---|---|---|
| 1337x | `https://1337x.to/` | 综合影视、游戏、软件 | 搜索页可能要求浏览器通过 Cloudflare；`/search/<关键词>/1/` |
| EZTV | `https://eztvx.to/`（`eztv.re` 会跳转） | 英美剧单集/整季 | 以英文剧为主，可配合 `inspect` 查 TPB/Nyaa 同版本是否有中字 |
| YTS | `https://yts.lt/` 或 `https://yts.pw/` | 电影 1080p/2160p 小体积 | 域名经常更换，以浏览器实际打开为准 |
| RuTracker | `https://rutracker.org/` | 俄语区综合资源、冷门电影/软件 | 通常要注册；适合前几个来源都没有的冷门片 |

手动站拿到磁力后，仍可用 `magnet.py save` 保存；不要把不稳定的镜像 URL 写死进 skill 脚本。

## 发布名关键词速查

| 关键词 | 含义 |
|---|---|
| `S01E01` / `S01E01-E02` | 第 1 季第 1 集 / 一次包含前两集；季集以这个为准 |
| `Theatrical` / `Extended` | 公映剪辑 / 加长版；两者时长和字幕时间轴可能不同 |
| `1080p` / `2160p` / `4K` | 分辨率；2160p 常含 HDR/DV，需要显示设备或色调映射 |
| `WEB-DL` / `WEBRip` / `BluRay` / `BDRip` / `REMUX` | 来源链；Remux 是原盘无损重封装，体积最大 |
| `x264` / `H.264` / `AVC` | 兼容性较好的编码；老设备优先 |
| `x265` / `H.265` / `HEVC` / `AV1` | 同体积更高压缩率；AV1 需要较新的播放器/硬件 |
| `HDR` / `HDR10` / `DV` / `Dolby Vision` | 高动态范围格式；SDR 屏幕可能偏色 |
| `DTS-HD MA` / `DTS-X` / `FLAC` / `DDP5.1` / `AAC` | 音轨格式；FLAC/DTS-HD 常出现在蓝光压制 |
| `Dual Audio` / `Multi-Audio` | 多音轨，注意是否含原声；不一定是中配 |
| `Chs` / `Cht` / `CHS` / `CHT` | 简体中文 / 繁体中文 |
| `内封` / `外挂` / `PGS` / `ASS` / `SRT` | 字幕轨在视频内 / 单独文件 / 图形字幕 / 特效字幕 / 文本字幕 |
| `REPACK` / `PROPER` | 修复版；同组同片优先于旧版 |
| `CAM` / `TS` / `HDTS` / `hardsub` | 枪版或硬字幕，画质通常差，避开当首选 |

## 排障

- `查询失败: HTTP 403`：Nyaa/1337x/ACG 可能要求浏览器 UA 或人机验证。先换其他来源；手动浏览器打开详情页。
- `查询失败: 连接失败`：域名被墙/迁移或临时不可达；换备用域名，或改用其他内置来源。
- The Pirate Bay 结果全是无关片：增加 `--exclude`，或把季名、年份写进 `--title`（如 `Harry Potter and the Philosophers Stone S01E01`）。
- Nyaa 结果少：换英文名、罗马音、日文原名分别搜；不要只用一个中文译名。
- 脚本输出的 `seeders` 与网页上略有差异：两边刷新时间不同，都是近似快照。以回复时脚本查询值为准并注明“查询时”。
- 要改解析逻辑：各来源在 `scripts/magnet.py` 中是独立函数（`search_tpb`、`search_nyaa`、`search_dmhy`、`search_acg`、`search_archive`、`search_academic`、`inspect_tpb`、`inspect_nyaa`），改完运行 `python3 scripts/test_magnet.py`。
