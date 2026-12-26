# Skills

通用的 agent skill 合集，每个文件夹是一个 skill。采用 `SKILL.md` 格式，不绑定某一个 agent，支持 skill 的 agent 都可以使用。

| Skill | 用途 |
|---|---|
| [find-subtitles](find-subtitles/SKILL.md) | 按片名、本地视频或 SSH 服务器上的视频查找并下载字幕，默认中英双语 |

## 安装

需要 [Node.js](https://nodejs.org/)。运行后按提示选择要安装的 skill 和 agent：

```bash
npx skills add kaiwenyao/Skills
```

常用写法：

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

装好后新开一个会话，直接说“帮我找沙丘2的字幕”即可。

`find-subtitles` 需要 agent 能运行命令和联网，并且电脑上有 Python 3。
