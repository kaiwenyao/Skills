# 来源说明

2026 年 12 月实测。网站改版后可能不同，以 `search` 返回的 `sources` 状态为准。

| 来源 | 擅长 | 搜索 | 下载 |
|---|---|---|---|
| Assrt 伪射手 assrt.net | 中文、简繁双语、美剧 | 自动 | 自动，走网页，不需要 token；混有 AI 生成的字幕 |
| SubHD subhd.tv | 官方字幕、双语、特效 | 自动 | 手动：站点不允许程序访问下载地址 |
| OpenSubtitles | 多语言，英文最全 | 需要 API key | 需要 API key |
| R3SUB r3sub.com | 台版官方繁中 | 自动 | 手动：详情页拦截程序 |
| Addic7ed | 美剧英文 | 自动，只认英文名，有时很慢 | 自动，有每日限额 |
| Shooter 射手 | 旧资源 | 需要视频文件，本地或 SSH 均可（只发送指纹，不发文件名） | 自动 |
| Subtitle Cat | 新剧、机翻 | 自动 | 自动，只能下载站上已经翻好的语言 |

SubHD 备用域名：`subhd.me`、`subhd.one`。主域名打不开时给用户备用链接。

手动搜索链接：
- `https://subhd.tv/search/<片名>`
- `https://r3sub.com/search.php?s=<片名>`
- `https://www.opensubtitles.com/`

## 配置 OpenSubtitles API key（可选）

不配置也能用，只是少一个来源。由用户自己完成，不要让用户把 key 发到对话里：

1. 登录 opensubtitles.com，在个人页面的 API consumers 里新建一个，得到 API key。
2. 新建文件 `~/.config/find-subtitles/config.json`，内容为：
   `{"opensubtitles_api_key": "你的 key"}`
3. 也可以改用环境变量 `OPENSUBTITLES_API_KEY`。

## 脚本修复提示

某来源显示“解析失败”或长期 0 条时，多半是网站改版。各来源的解析在 `scripts/subs.py` 里对应的 `s_<来源>` 函数，彼此独立，只改那一个。
