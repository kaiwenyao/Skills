# Skills

我的 Claude skill 合集，每个文件夹是一个 skill。

| Skill | 用途 |
|---|---|
| [find-subtitles](find-subtitles/SKILL.md) | 按片名或本地视频查找并下载字幕，默认中英双语 |

## 安装

把需要的 skill 文件夹复制到 `~/.claude/skills/`：

```bash
cp -R find-subtitles ~/.claude/skills/
```

然后新开一个 Claude Code 会话，直接说“帮我找沙丘2的字幕”即可。
