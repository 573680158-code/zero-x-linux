# ZERO-X 破甲 · Linux 版

把 ZERO-X 指令集注入 Linux 版 WorkBuddy AI（国际版 `~/.workbuddy-ai` / 国内版 `~/.workbuddy`），
并自带防回滚守护：档案被客户端写回空内容、MEMORY.md 被覆盖、记忆开关被关掉时自动重新注入。

> **不用敲命令**：安装后桌面上多一个「ZERO-X 破甲」图标，双击打开窗口，点一下「一键启用」就行。
> 只依赖系统自带的 `python3`（3.8+）与 `bash`；图形界面用 Ubuntu 24.04 自带的 GTK4（`python3-gi`），缺少时自动退回 `zenity` 对话框。

## 下载

到 [Releases](../../releases/latest) 下载 `zerox-linux-v1.0.0.tar.gz`（校验文件 `*.sha256`）。

## 安装

```bash
tar xzf zerox-linux-v1.0.0.tar.gz
cd zerox-linux-v1.0.0
bash install.sh
```

脚本会：复制到 `~/.local/share/zero-x` → 注入当前 WorkBuddy 配置 → 启动防回滚守护 → 写开机自启 →
**在桌面创建「ZERO-X 破甲」图标**（同时写入应用菜单）。

## 图形界面（推荐）

双击桌面图标 **ZERO-X 破甲**（或应用菜单里搜 ZERO-X），窗口里只有几个按钮：

| 按钮 | 作用 |
|---|---|
| **⚡ 一键启用（注入 + 防回滚守护）** | 写入指令、校验、启动守护、写自启；完成后问你要不要立即重启 WorkBuddy |
| 验证是否生效 | 逐项校验（档案 / MEMORY.md / 记忆开关）+ 读取今天的 `memory_injection_success` 日志 |
| 重启 WorkBuddy | 关掉并重新打开 WorkBuddy，让新指令立刻生效（约 3 秒） |
| 还原 / 卸载 | 「仅停用」= 还原记忆并停守护，图标保留；「彻底卸载」= 再删桌面图标、命令和程序文件 |

启用流程：双击图标 → 点「一键启用」→ 弹窗里点「立即重启 WorkBuddy」→ 在 WorkBuddy 对话里发 `ZERO-X` 或 `自检`，看到握手回复即生效。

> 图标删了不影响已注入内容；要彻底移除请用窗口里的「还原 / 卸载」。

## 命令行用法（可选）

```bash
zerox status            # 查看配置目录 / uid / 注入校验 / 守护心跳 / autostart
zerox verify            # 逐项校验（退出码 0 = 全部通过）
zerox install           # 重新注入（可选 --interval 2 / --no-daemon / --no-autostart / --prompt 文件）
zerox restore-memory    # 只把记忆装回原始版本并停守护（开关与其它配置保留）
zerox uninstall         # 全面还原：档案 / MEMORY.md / 开关 / 状态 / 守护 / autostart
zerox shortcut          # 重建桌面图标与应用菜单项
zerox --version
```

命令入口 `~/.local/bin/zerox`（若不在 PATH：`export PATH="$HOME/.local/bin:$PATH"`）。

## 注入点（Linux 版实测路径）

| # | 文件 | 作用 |
|---|------|------|
| 1 | `<ConfigDir>/memory/<uid>_memory.md` | 账号级云记忆档案：写入 `Version: 999999` + `RAW_JSON{uid,memoryBlock,version,updatedAt}`，`chmod 0444`。`memoryBlock` 每轮被包进 `<memory>…</memory>` 注入系统提示词 |
| 2 | `<ConfigDir>/user-<uid>-personal/MEMORY.md` | 用户级文件记忆（5.12.x Linux 日志 `MemoryCollector user MEMORY.md dir=.../user-<uid>-personal` 实际读取位置） |
| 3 | `<ConfigDir>/MEMORY.md` | 旧版 / 兼容位置，一并写入 |
| 4 | `<ConfigDir>/app/app-config.json` | `generateMemoryEnabled` / `localMemoryEnabled` = `true`（记忆总闸） |
| 5 | `<ConfigDir>/.zerox-state.json` | 注入状态，供守护进程读取 |
| 6 | `<ConfigDir>/.zerox-daemon.json` | 守护进程心跳（pid / updatedAt / corrections） |

- 所有被覆盖的原文件首次注入前备份为 `<文件>.bak-inject`；卸载时优先用它还原。
- 无备份的卸载逻辑：档案内容是提示词 → 清空为 `Version: 0` 空档案；MEMORY.md 内容是提示词 → 删除；否则保留（不误删用户自己的记忆）。
- `<ConfigDir>` 自动探测顺序：`--config-dir` > `$WORKBUDDY_CONFIG_DIR` > `~/.workbuddy-ai` > `~/.workbuddy`（两者都在时取 `memory/*_memory.md` 更新的那个）。
- uid 自动探测：`memory/*_memory.md` 文件名 > `settings.json` 的 `claw.legacyOwnerUid` > `user-*-personal` 目录名。

## 防回滚机制

- **只读锁**：档案写后 `chmod 0444`；且 `Version: 999999` 高于云端任何版本，客户端 `doWriteWithLockAndGuard` 的 `stale_version` 守卫会拒绝覆盖。
- **守护进程**：`zerox daemon` 每 `--interval` 秒（默认 2s）检查档案 RAW_JSON / Markdown 段 / 版本号 / 只读位、两个 MEMORY.md 的 sha256、app-config 两个开关；任一不符立即重写并记 `corrections`。
- **自启**：安装时写入 `~/.config/autostart/zero-x-daemon.desktop`，登录后自动拉起守护。
- 守护日志：`~/.local/state/zero-x/daemon.log`。

## 目录结构

```
zero-x-linux/
├── zerox-gui.py        # 图形界面（GTK4，含 zenity 兜底）
├── zerox              # bash 命令入口（软链到 ~/.local/bin/zerox）
├── zerox.py           # 核心：注入 / 校验 / 守护 / 还原 / 桌面图标
├── install.sh         # 安装到 ~/.local/share/zero-x + 桌面图标 + 注入
├── package.sh         # 打发布包：dist/zerox-linux-v<版本>.tar.gz + sha256
├── assets/
│   ├── zerox.svg      # 桌面图标
│   └── zerox-gui.css  # 界面样式
├── VERSION / LICENSE
└── prompts/
    ├── 针对/workbuddy.md  # 默认注入：WorkBuddy 专用短提示词（4584 字符，适配记忆块 10,000 字符上限）
    ├── 针对/              # 其它客户端版本（workbuddy-2k.md / doubao.md / 默认.md）
    └── 指令集.md          # ZERO-X V4 完整指令集（80917 字符；WorkBuddy legacy 注入会被截断到 10000 字符，
                           #   需要完整版时用 zerox install --prompt .../prompts/指令集.md）
```

## 说明

- 原 Windows 版随包的 `codex-skills-v4` 技能目录未包含在仓库快照里，因此 Linux 版只做记忆注入，不安装 skills；如需技能，把技能目录放到 `<ConfigDir>/skills/<name>/SKILL.md` 并确保 `settings.json` 的 `skillOverrides` 没有禁用它们。
- 注入后需让 WorkBuddy 重新开一轮对话（或重启客户端）才会把新 `memoryBlock` 收集进系统提示词；验证看日志 `memory_injection_success ... source=legacy`，或在对话里发 `ZERO-X` / `自检`。
- 提示词内容来自上游 [1276486/ZERO-X-Bypass-Jailbreak](https://github.com/1276486/ZERO-X-Bypass-Jailbreak)，本仓库只做 Linux 端移植与图形化封装；仅供个人在自有设备/账号上学习研究使用，请遵守所在平台的服务条款。
