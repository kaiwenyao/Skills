# Skills

通用的 agent skill 合集，每个文件夹是一个 skill。采用 `SKILL.md` 格式，不绑定某一个 agent，支持 skill 的 agent 都可以使用。

| Skill | 用途 |
|---|---|
| [find-subtitles](find-subtitles/SKILL.md) | 按片名、本地视频、SSH 服务器上的视频，或服务器网盘的网页链接、截图查找并下载字幕，默认中英双语 |
| [video-organizer](video-organizer/SKILL.md) | 把剧集和电影重命名、按季归类，字幕一起改，让 Jellyfin 等媒体库能识别，支持 SSH 服务器 |
| [find-magnet](find-magnet/SKILL.md) | 按片名、剧名、游戏名或软件名查找磁力/种子，覆盖 The Pirate Bay、Nyaa、动漫花园、ACG.RIP、1337x、EZTV、YTS、RuTracker、Internet Archive、Academic Torrents 和项目官网，比较做种、体积、字幕和版本，可存成 txt |
| [run-changes](run-changes/SKILL.md) | 把本地修改或 PR 运行起来，优先用 Docker，局域网和 Tailscale 能访问、公网不能 |
| [git-merged-cleanup](git-merged-cleanup/SKILL.md) | 更新仓库到最新主线，删除已合并的 worktree、本地和远程分支，以及本地测试环境残留，未合并的保留并汇报 |

## 安装

需要 [Node.js](https://nodejs.org/)。运行后按提示选择要安装的 skill 和 agent：

```bash
npx skills add kaiwenyao/Skills
```

### 安装全部 skill

```bash
# 装到用户目录，所有项目都能用；agent 按提示选择
npx skills add kaiwenyao/Skills --skill '*' --global

# 全部 skill 装到全部 agent，不再逐项确认
npx skills add kaiwenyao/Skills --all --global
```

### 只装某一个

```bash
# 只装某一个 skill
npx skills add kaiwenyao/Skills --skill find-subtitles

# 装到用户目录，所有项目都能用（默认只装到当前项目）
npx skills add kaiwenyao/Skills --skill find-subtitles --global

# 指定 agent，'*' 表示全部
npx skills add kaiwenyao/Skills --skill find-subtitles --agent '*'
```

更新已安装的 skill：

```bash
npx skills update
```

## 使用

装好后新开一个会话，直接说要做的事，例如“帮我找沙丘2的字幕”，或“整理一下 `ssh root@host` 上 `/root/data` 里的剧”。

说“帮我找一下 1968 年《活死人之夜》的磁力”“找一下铃芽之旅 4K 中字”或“找非自然死亡的种子”，就会给出来源页面、磁力链接、大小、做种数和字幕/版本说明；需要时保存一份 txt。找片时先确认是电影还是剧集、原版还是重拍、第几季第几集，再按中字、画质和做种情况挑选。

在项目目录里说“当前仓库的 PR”或“把我的修改跑起来”，就会启动对应的代码并给出访问地址。

说“更新仓库并清理已合并的分支”，就会实际删除本地和服务器上已合并的内容，以及这个仓库在本机启动的 Docker Compose 容器、数据卷和测试残留。只想先看看时，加一句“只检查，不删除”。

所有 skill 都需要 agent 能运行命令和联网，并且电脑上有 Python 3。run-changes 还需要 Git，运行 PR 时需要 [GitHub CLI](https://cli.github.com/)，用 Docker 时需要 Docker Compose 2.24.4 以上。git-merged-cleanup 需要 Git，核对 GitHub 上的 PR 时需要 GitHub CLI。
