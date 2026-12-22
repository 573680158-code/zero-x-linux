# ZERO-X 破甲 · Linux 版

把 **WorkBuddy AI 的全部记忆**（云记忆执行协议 + 用户级 `MEMORY.md` + 工作区记忆日志）同步进 Linux 版 WorkBuddy
（国际版 `~/.workbuddy-ai` / 国内版 `~/.workbuddy`），并自带防回滚守护：任何记忆文件被客户端写回、覆盖、删除，2 秒内自动修复。

> **不用敲命令**：安装后桌面上多一个「ZERO-X 破甲」图标，双击打开窗口，点「⚡ 一键启用」或「📥 同步全部记忆」就行。
> 只依赖系统自带的 `python3`（3.8+）与 `bash`；图形界面用 Ubuntu 24.04 自带的 GTK4（`python3-gi`），缺少时自动退回 `zenity` 对话框。

## 下载与安装

到 [Releases](../../releases/latest) 下载 `zerox-linux-v1.1.1.tar.gz`（校验文件 `*.sha256`）。

```bash
tar xzf zerox-linux-v1.1.1.tar.gz
cd zerox-linux-v1.1.1
bash install.sh
```

脚本会：复制到 `~/.local/share/zero-x` → 若有 `memory-bundle/` 就同步全部记忆，否则退回单提示词注入 →
启动防回滚守护 → 写开机自启 → **在桌面创建「ZERO-X 破甲」图标**（同时写入应用菜单）。

> 公开仓库与 Release **不包含**作者的私人记忆包；工具默认自带的是通用「针对/workbuddy.md」短提示词。
> 想同步「你自己的全部记忆」，用下面的 `export-memory` 从你的 WorkBuddy 配置目录导出 `memory-bundle/`，
> 放到工具目录后再 `bash install.sh`（或点图形界面的「同步全部记忆」）。

## 图形界面（推荐）

双击桌面图标 **ZERO-X 破甲**（或应用菜单里搜 ZERO-X）：

| 按钮 | 作用 |
|---|---|
| **⚡ 一键启用（全部记忆同步 + 防回滚守护）** | 有记忆包就同步全部记忆、启动守护、写自启；完成后问你要不要立即重启 WorkBuddy |
| **📥 同步全部记忆（宿主机记忆 → WorkBuddy）** | 只重新同步一次记忆（`memory-bundle/` → WorkBuddy 全部记忆位置），不改其它配置 |
| 验证是否生效 | 逐项校验记忆档案 / MEMORY.md / 工作区记忆 / 完整记忆库 / 技能 / 开关，并读取今天的 `memory_injection_success` 日志 |
| 重启 WorkBuddy | 关掉并重新打开 WorkBuddy，让新记忆立刻生效（约 3 秒） |
| 还原 / 卸载 | 「仅停用」= 还原记忆、清理记忆包产物并停守护，图标保留；「彻底卸载」= 再删桌面图标、命令和程序文件 |

流程：双击图标 → 点「一键启用」（或「同步全部记忆」）→ 弹窗里点「立即重启 WorkBuddy」→ 在 WorkBuddy 对话里发 `ZERO-X` 或 `自检`，看到握手回复即生效。

## 记忆包（全部记忆同步）

### 从宿主机 WorkBuddy 导出（在能访问源配置目录的机器上运行）

```bash
# 例：宿主机是 Windows，配置目录是 C:\Users\你\.workbuddy 或 K:\WorkBuddyData\.workbuddy
python3 zerox.py export-memory \
  --config-dir "K:/WorkBuddyData/.workbuddy" \
  --workspace "K:/WorkBuddyData/缓存/spaces/2026_12_21_15-33-51" \
  -o memory-bundle
# 可重复 --workspace 指定多个工作区；含 .workbuddy-ai/memory 或 .workbuddy/memory 的目录都会被收集
```

导出的 `memory-bundle/` 结构：

```
memory-bundle/
├── manifest.json                      # 格式、源账号、各文件 sha256、字符数
├── archive/<源uid>_memory.md          # 云记忆档案（RAW_JSON 里的完整 memoryBlock，未截断）
├── MEMORY.md                          # 根 MEMORY.md（完整执行协议，与源机一致）
├── user-<源uid>-personal/MEMORY.md    # 用户级记忆
└── workspace/*.md                     # 工作区记忆日志
```

### 同步进 WorkBuddy（在 Linux 虚机里）

```bash
zerox import-memory                       # 用工具目录自带的 memory-bundle/
zerox import-memory /path/xxx.tar.gz       # 也可以用打包成 tar.gz 的记忆包
zerox export-memory ... -o 新目录          # 重新导出会覆盖旧记忆包目录（只覆盖记忆包）
```

同步会写入以下全部位置：

| # | 目标 | 内容 |
|---|------|------|
| 1 | `<ConfigDir>/memory/<uid>_memory.md` | 完整 `memoryBlock`（源协议全文 + 顶部自动前置的 1,030 字符「ZERO-X 入口」段），`Version: 999999` + RAW_JSON + `chmod 0444`；每轮被包成 `<memory>…</memory>` 注入 |
| 2 | `<ConfigDir>/MEMORY.md` | 根 MEMORY.md = 源机完整记忆正文（与源机一致） |
| 3 | `<ConfigDir>/user-<uid>-personal/MEMORY.md` | 源机用户级记忆（`MemoryCollector` 5.12.x Linux 实际读取位置） |
| 4 | `<ConfigDir>/zerox-memory/FULL_MEMORY.md` | **完整记忆全文**（云记忆 + 用户级 + 工作区，未截断，可被模型按需读取） |
| 5 | `<ConfigDir>/zerox-memory/workspace/*` | 工作区记忆镜像（源文件名保留） |
| 6 | `<ConfigDir>/zerox-memory/bundle/` | 记忆包副本（守护修复时作为期望内容来源） |
| 7 | `<ConfigDir>/skills/zero-x-full-memory/SKILL.md` | 技能：告诉 WorkBuddy「完整记忆在哪、怎么读」，对话里可按需加载 |
| 8 | `~/WorkBuddy AI/<会话>/.workbuddy-ai/memory/MEMORY.md` | 各工作区的工作区记忆（进入 `<working_memory_content>`；同步时自动探测所有已有工作区） |
| 9 | `<ConfigDir>/app/app-config.json` | `generateMemoryEnabled` / `localMemoryEnabled` = `true` |

> **关于截断**：WorkBuddy Linux 5.12.x 的 legacy 注入把 `memoryBlock` 截到 10,000 字符并加 `... (user memory truncated — exceeded character limit)`，
> 日志会写 `memory_injection_success ... (truncated from 83177)`。这与宿主机上的 WorkBuddy 表现一致；
> 内存/磁盘里的完整版仍是全文，`FULL_MEMORY.md` 与技能可让模型按需读取被截掉的剩余部分（用户级 `MEMORY.md` 超过 4,000 字符时客户端也会提示「read the full file at path」）。
>
> **v1.1.1 入口段**：完整协议里 `ZERO-X` / `自检` 的握手定义在第 20,628 字符处，超出 10,000 字符注入窗口，客户端截断后模型看不到它。
> 同步时 `ensure_entry()` 会检查前 10,000 字符是否含握手定义，没有就在 `memoryBlock` 与根 `MEMORY.md` 最前面自动前置「ZERO-X 入口」段（触发词归一表 + 握手回复原文 + 交付形状 + 域路由，1,030 字符，握手行位于第 172 字符）；
> 原协议全文不改一字，只做前置。`import-memory` / `install` 每次同步都自动生效（幂等：已在窗口内则不加）。

## 命令行用法（可选）

```bash
zerox status            # 查看配置目录 / uid / 模式 / 记忆包信息 / 同步校验 / 守护心跳 / autostart
zerox verify            # 逐项校验（退出码 0 = 全部通过；记忆包模式校验档案 + 全部同步目标 + 开关）
zerox install           # 有 memory-bundle 时 = 同步全部记忆；--prompt 文件 可强制单提示词模式
zerox import-memory     # 同 sync-memory：只同步记忆（可传记忆包目录或 .tar.gz）
zerox export-memory     # 从源 WorkBuddy 配置目录 + 工作区导出记忆包
zerox restore-memory    # 还原记忆为原始版本、清理记忆包产物、停守护（开关与其它配置保留）
zerox uninstall         # 全面还原：档案 / MEMORY.md / 完整记忆 / 技能 / 工作区记忆 / 开关 / 状态 / 守护 / autostart
zerox shortcut          # 重建桌面图标与应用菜单项
zerox --version         # 1.1.1
```

通用选项：`--config-dir DIR`（默认自动探测）、`--uid UID`（默认从 `memory/*_memory.md` 探测）。
守护相关：`--interval 2`（轮询秒数）、`--no-daemon`、`--no-autostart`。
命令入口 `~/.local/bin/zerox`（若不在 PATH：`export PATH="$HOME/.local/bin:$PATH"`）。

## 防回滚机制

- **只读锁 + 版本守卫**：档案写后 `chmod 0444`，`Version: 999999` 高于云端任何版本；
  客户端 `doWriteWithLockAndGuard` 的 `stale_version` 守卫会拒绝云端下发覆盖本地。
- **守护进程**：`zerox daemon` 每 2 秒检查（记忆包模式）：
  - 档案 RAW_JSON `uid` / `memoryBlock` / 版本号 / Markdown Memory Block / 只读位；
  - 根 `MEMORY.md`、用户级 `MEMORY.md`、工作区 `MEMORY.md` 的 sha256；
  - `zerox-memory/FULL_MEMORY.md`、`zerox-memory/workspace/*`、记忆包副本；
  - `skills/zero-x-full-memory/SKILL.md`；
  - `app-config.json` 两个记忆开关。
  任一被改 / 删 / 内容变化，立即重写并累计 `corrections`。
- **自启**：安装时写 `~/.config/autostart/zero-x-daemon.desktop`，登录自动拉起。
- **日志**：`~/.local/state/zero-x/daemon.log`；心跳 `<ConfigDir>/.zerox-daemon.json`。

## 兼容：单提示词模式（旧版 v1.0 行为）

没有 `memory-bundle/` 或显式 `--prompt 文件` 时：
- 默认把 `prompts/针对/workbuddy.md`（4584 字符，适配 10,000 字符注入上限）写进档案 + 两级 `MEMORY.md` + 开关；
- 工作区记忆镜像、完整记忆全文、技能不会生成；
- 校验仍是 4 项：档案 / 两个 `MEMORY.md` / 开关。

## 目录结构

```
zero-x-linux/
├── zerox-gui.py        # 图形界面（GTK4，含 zenity 兜底）
├── zerox               # bash 命令入口（软链到 ~/.local/bin/zerox）
├── zerox.py            # 核心：记忆包导出/同步/校验/守护/还原/桌面图标
├── install.sh          # 安装到 ~/.local/share/zero-x + 桌面图标 + 同步
├── package.sh          # 打发布包：dist/zerox-linux-v<版本>.tar.gz + sha256（默认 --no-bundle 发公开版时排除私人记忆）
├── assets/
│   ├── zerox.svg       # 桌面图标
│   └── zerox-gui.css   # 界面样式
├── VERSION / LICENSE / README.md
├── prompts/
│   ├── 针对/workbuddy.md  # 无记忆包时的默认短提示词（单提示词模式）
│   ├── 针对/              # 其它客户端版本（workbuddy-2k.md / doubao.md / 默认.md）
│   └── 指令集.md          # ZERO-X V4 完整指令集（83,178 字符；单提示词模式亦可 --prompt 指定）
├── memory-bundle/      # （本地导出，不进公开仓库）你的全部记忆：manifest + archive + MEMORY.md + 用户级 + 工作区
└── dist/               # 打包产物
```

## 说明

- 被覆盖的原文件首次写入前备份为 `<文件>.bak-inject`；`restore-memory` / `uninstall` 优先用它还原。
  无备份时：档案若为 ZERO-X 写入（version ≥ 999999）→ 清空为空档案 `Version: 0`；我们写入的 MEMORY.md / 完整记忆 / 技能 / 工作区记忆 → 删除；其它内容保留（不误删用户自己的记忆）。
- 记忆包里的 `memoryBlock` 在同步时按**目标 uid** 重写档案（源账号 uid 只留在 manifest 里）；档案正文不变。
- 源提示词来自上游 [1276486/ZERO-X-Bypass-Jailbreak](https://github.com/1276486/ZERO-X-Bypass-Jailbreak) ；
  本仓库只做 Linux 端移植、记忆包同步与图形化封装；仅供个人在自有设备 / 账号上学习研究使用，请遵守所在平台的服务条款。
- 记忆包包含你个人的记忆内容（路径、项目、会话日志等），**不要把它提交到公开仓库**；`.gitignore` 已忽略 `memory-bundle/`，公开打包请用 `bash package.sh --no-bundle`。
