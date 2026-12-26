# 命名规则

剧名加年份、`Season 01`、`S01E01` 这套结构是媒体库软件的通用做法。细节依据 Jellyfin 官方文档（TV Shows、Movies）和源码，2026 年 12 月核对；没有逐项核对 Emby 和 Plex，用户用它们又遇到识别问题时，查对应的官方文档。

| 内容 | 名字 |
|---|---|
| 剧文件夹 | `Name (Year)`，Jellyfin 可加 `[tmdbid-123]`、`[imdbid-tt123]`、`[tvdbid-123]` |
| 季文件夹 | `Season 01`，不要缩写成 `S01`；特别篇是 `Season 00` |
| 单集 | `Name (Year) S01E01.mkv` |
| 一个文件多集 | `Name (Year) S01E01-E02.mkv` |
| 一集拆成多个文件 | `Name (Year) S01E01 Part 1.mkv` |
| 同一集多个版本 | `Name (Year) S01E01 - 1080p.mkv` |
| 电影 | `Name (Year)/Name (Year).mkv`；文件夹带 ID 时文件名也要带 |
| 电影多个版本 | `Name (Year) - 2160p.mkv`，前半部分必须和文件夹名完全一致 |

不能用的字符：`< > : " / \ | ? *`。脚本把冒号换成 ` - `，其余去掉。

花絮文件夹（放在作品文件夹里）：`trailers`、`samples`、`behind the scenes`、`deleted scenes`、`interviews`、`scenes`、`shorts`、`featurettes`、`clips`、`other`、`extras`。

## 字幕

字幕必须和视频同名、在同一个文件夹，后面用 `.` 接语言和标记：`Name S01E01.zh-cn.forced.srt`。

| 语言 | 代码 | 常见写法 |
|---|---|---|
| 中文双语 | `ze` | `zh-en`、`chs&eng`、`简体&英文`、`双语` |
| 简体 | `zh-cn` | `chs`、`sc`、`简体` |
| 繁体 | `zh-tw` | `cht`、`tc`、`繁体` |
| 中文，未注明简繁 | `zh` | `chi`、`中文` |
| 英文 | `en` | `eng`、`英文` |

`ze` 是 Jellyfin 自己定义的“Chinese (Bilingual)”，它认不出 `zh-en`。繁英、中日等写成 `.繁英.ze`、`.简日.ze`，前半部分会显示为字幕标题。其他软件不一定认识 `ze`，用户用的不是 Jellyfin 而双语字幕识别不了时，把 `.ze` 改成 `.zh`。标记有 `default`、`forced`、`sdh`。认不出的文字会保留，作为字幕标题显示。
