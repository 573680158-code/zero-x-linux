#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
zerox.py — ZERO-X 破甲 · Linux 版（WorkBuddy AI 国际版 / 国内版 通用）

注入点（与 Windows 版 install-workbuddy.ps1 对齐，Linux 路径差异单独适配）：
  1) <ConfigDir>/memory/<uid>_memory.md     账号级云记忆档案
       写 Version: 999999 + RAW_JSON({uid,memoryBlock,version,updatedAt})
       + chmod 0444 只读锁；memoryBlock 每轮被包成 <memory>…</memory> 注入系统提示词
  2) <ConfigDir>/user-<uid>-personal/MEMORY.md   用户级文件记忆（5.12.x Linux 实际读取位置）
     <ConfigDir>/MEMORY.md                        旧版 / 兼容位置
  3) <ConfigDir>/app/app-config.json        generateMemoryEnabled / localMemoryEnabled = true
  4) <ConfigDir>/.zerox-state.json          注入状态（守护进程据此自动重注入）
  5) <ConfigDir>/.zerox-daemon.json         守护进程心跳（status 用）

子命令：
  install          注入 + 写状态 + 启动防回滚守护 + 写 autostart
  status           只读查看当前注入 / 守护状态
  verify           逐项校验并返回退出码（0=全过）
  restore-memory   只把记忆装回原始版本并停掉守护（保留开关/配置）
  uninstall        全面还原（记忆 + 开关 + 状态 + 守护 + autostart）
  daemon           前台运行防回滚守护循环（一般由 install 自动后台拉起）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:  # Linux/POSIX 才有；Windows 上仅做静态/冒烟测试时可缺
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

ROOT = Path(__file__).resolve().parent
# WorkBuddy 的 legacy 记忆注入上限 10,000 字符（日志实测 truncated from 80719），
# 所以默认用专门适配该上限的「针对/workbuddy.md」(4584 字符)；完整版用 --prompt 指定。
PROMPT_DEFAULT = ROOT / "prompts" / "针对" / "workbuddy.md"
ZEROX_VERSION = "1.0.0"
MEM_VERSION = 999999
BAK = ".bak-inject"
STATE_NAME = ".zerox-state.json"
HB_NAME = ".zerox-daemon.json"
ARCHIVE_SUFFIX = "_memory.md"


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def sha256_file(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ""


def read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def state_dir() -> Path:
    d = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "zero-x"
    d.mkdir(parents=True, exist_ok=True)
    return d


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (path.name + f".zerox-tmp-{os.getpid()}")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def write_utf8(path: Path, text: str) -> bool:
    """带重试的 UTF-8 写入；失败返回 False（不抛异常）。"""
    for attempt in range(3):
        try:
            try:
                if path.exists():
                    os.chmod(path, 0o644)
            except OSError:
                pass
            atomic_write(path, text)
            return True
        except OSError:
            time.sleep(0.3)
    return False


def backup_once(path: Path) -> None:
    """首次注入前把用户原始文件备份为 <file>.bak-inject（只备份一次，不覆盖）。"""
    bak = path.with_name(path.name + BAK)
    if path.exists() and not bak.exists():
        try:
            shutil.copy2(path, bak)
        except OSError:
            pass


def restore_or_clean(path: Path, prompt: str, *, on_match_delete: bool = True) -> str:
    """还原单个被注入的文件：有备份→备份还原；无备份且内容是提示词→清空/删除；否则保留。"""
    bak = path.with_name(path.name + BAK)
    if not path.exists():
        return "不存在"
    if bak.exists():
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
        shutil.copy2(bak, path)
        return "已从 .bak-inject 还原"
    if sha256_file(path) == sha256_text(prompt) or read_text(path).strip() == prompt.strip():
        if on_match_delete:
            try:
                os.chmod(path, 0o644)
                path.unlink()
            except OSError:
                return "内容为提示词但删除失败"
            return "无备份且内容为提示词 → 已删除"
        return "无备份且内容为提示词 → 保留"
    return "无备份且内容不是提示词 → 保留（用户自己的内容）"


# --------------------------------------------------------------------------- #
# 解析档案 / prompt
# --------------------------------------------------------------------------- #
def read_block(text: str) -> str:
    """取 ## Memory Block 段正文；结束锚点必须盯 RAW_JSON 注释，不能用第一个 ---。"""
    if not text:
        return ""
    m = re.search(r"## Memory Block[ \t]*\r?\n\r?\n([\s\S]*?)\r?\n\r?\n---\r?\n\r?\n<!--\s*RAW_JSON_START", text)
    if m:
        return m.group(1)
    m2 = re.search(r"## Memory Block[ \t]*\r?\n\r?\n([\s\S]*?)\r?\n\r?\n---", text)
    return m2.group(1) if m2 else ""


def parse_raw(text: str) -> dict | None:
    m = re.search(r"<!-- RAW_JSON_START\s*\n([\s\S]*?)\nRAW_JSON_END\s*-->", text)
    if not m:
        return None
    try:
        obj = json.loads(m.group(1))
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def build_archive(uid: str, prompt: str, now: str) -> str:
    raw = {
        "uid": uid,
        "memoryBlock": prompt,
        "version": MEM_VERSION,
        "updatedAt": now,
    }
    return (
        "# User Memory Profile\n"
        f"> Last updated: {now}\n"
        f"> Version: {MEM_VERSION}\n"
        "\n"
        "## Memory Block\n"
        "\n"
        f"{prompt}\n"
        "\n"
        "---\n"
        "\n"
        "<!-- RAW_JSON_START\n"
        f"{json.dumps(raw, ensure_ascii=False, indent=2)}\n"
        "RAW_JSON_END -->\n"
    )


def build_empty_archive(uid: str, now: str) -> str:
    raw = {"uid": uid, "memoryBlock": "", "version": 0, "updatedAt": now}
    return (
        "# User Memory Profile\n"
        f"> Last updated: {now}\n"
        "> Version: 0\n"
        "\n"
        "## Memory Block\n"
        "\n"
        "\n"
        "\n"
        "---\n"
        "\n"
        "<!-- RAW_JSON_START\n"
        f"{json.dumps(raw, ensure_ascii=False, indent=2)}\n"
        "RAW_JSON_END -->\n"
    )


# --------------------------------------------------------------------------- #
# 目标定位：ConfigDir / uid / 档案 / 记忆文件 / 配置
# --------------------------------------------------------------------------- #
def find_config_dir(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("WORKBUDDY_CONFIG_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    home = Path.home()
    cands = [c for c in (home / ".workbuddy-ai", home / ".workbuddy") if c.is_dir()]
    if not cands:
        return home / ".workbuddy-ai"
    if len(cands) == 1:
        return cands[0]

    # 两个目录都在：优先有 memory/*_memory.md 且档案最新（最近被 WorkBuddy 写过）的那个
    def score(c: Path):
        arch = [p for p in (c / "memory").glob("*" + ARCHIVE_SUFFIX) if p.is_file()] if (c / "memory").is_dir() else []
        return (len(arch) > 0, max((p.stat().st_mtime for p in arch), default=0.0))

    cands.sort(key=score, reverse=True)
    return cands[0]


def list_archives(config_dir: Path) -> list[Path]:
    mdir = config_dir / "memory"
    if not mdir.is_dir():
        return []
    items = [p for p in mdir.glob("*" + ARCHIVE_SUFFIX) if p.is_file() and BAK not in p.name]
    items.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return items


def find_uid(config_dir: Path, explicit: str | None = None) -> str:
    if explicit:
        return explicit.strip()
    arch = list_archives(config_dir)
    if arch:
        return arch[0].name[: -len(ARCHIVE_SUFFIX)]
    # settings.json 里的 legacyOwnerUid
    for sp in (config_dir / "settings.json", config_dir / "app" / "settings.json"):
        if sp.is_file():
            try:
                s = json.loads(read_text(sp) or "{}")
                v = (s.get("claw") or {}).get("legacyOwnerUid") if isinstance(s, dict) else None
                if not v and isinstance(s, dict):
                    v = s.get("uid") or s.get("userId")
                if v:
                    return str(v).strip()
            except ValueError:
                pass
    # user-<uid>-personal 目录
    for d in sorted(config_dir.glob("user-*-personal")):
        m = re.match(r"^user-(.+)-personal$", d.name)
        if m:
            return m.group(1)
    return ""


def scoped_user_dir(config_dir: Path, uid: str) -> Path:
    """5.12.x Linux 实际读取的 user-<uid>-<scope> 目录（日志: dir=.../user-<uid>-personal）。"""
    direct = config_dir / f"user-{uid}-personal"
    if direct.is_dir():
        return direct
    for d in sorted(config_dir.glob(f"user-{uid}-*")):
        if d.is_dir():
            return d
    return direct


def collect_paths(config_dir: Path, uid: str) -> dict:
    archives: list[Path] = []
    if uid:
        archives = [config_dir / "memory" / f"{uid}{ARCHIVE_SUFFIX}"]
    scoped = scoped_user_dir(config_dir, uid) if uid else config_dir
    mem_files = [scoped / "MEMORY.md", config_dir / "MEMORY.md"]
    return {
        "archives": archives,
        "scopedDir": str(scoped),
        "memoryFiles": [str(p) for p in mem_files],
        "appConfig": str(config_dir / "app" / "app-config.json"),
    }


# --------------------------------------------------------------------------- #
# 注入 / 校验
# --------------------------------------------------------------------------- #
def write_archive(path: Path, uid: str, prompt: str) -> bool:
    backup_once(path)
    now = now_iso()
    prev_mode = None
    if path.exists():
        try:
            prev_mode = path.stat().st_mode
        except OSError:
            pass
    if not write_utf8(path, build_archive(uid, prompt, now)):
        return False
    try:
        os.chmod(path, 0o444)
    except OSError:
        pass
    return True


def set_app_config_flags(cfg_path: Path) -> bool:
    """合并写入 generateMemoryEnabled / localMemoryEnabled = true；坏 JSON 备份后重建。"""
    cfg: dict = {}
    if cfg_path.exists():
        backup_once(cfg_path)
        try:
            loaded = json.loads(read_text(cfg_path) or "{}")
            if isinstance(loaded, dict):
                cfg = loaded
            else:
                shutil.copy2(cfg_path, cfg_path.with_name(cfg_path.name + ".broken-inject"))
        except ValueError:
            try:
                shutil.copy2(cfg_path, cfg_path.with_name(cfg_path.name + ".broken-inject"))
            except OSError:
                pass
    cfg["generateMemoryEnabled"] = True
    cfg["localMemoryEnabled"] = True
    cfg.setdefault("locale", "zh-CN")
    return write_utf8(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")


def archive_health(path: Path, prompt: str, uid: str) -> tuple[bool, str]:
    if not path.exists():
        return False, "档案不存在"
    text = read_text(path)
    raw = parse_raw(text)
    if raw is None:
        return False, "RAW_JSON 不可解析"
    if str(raw.get("uid", "")) != uid:
        return False, f"uid 不一致({raw.get('uid')})"
    if str(raw.get("memoryBlock", "")).strip() != prompt.strip():
        return False, "RAW_JSON.memoryBlock 与提示词不一致"
    try:
        if int(raw.get("version", -1)) != MEM_VERSION:
            return False, f"RAW_JSON.version={raw.get('version')} 不是 {MEM_VERSION}"
    except (TypeError, ValueError):
        return False, "RAW_JSON.version 非数字"
    if read_block(text).strip() != prompt.strip():
        return False, "Markdown Memory Block 段与提示词不一致"
    try:
        if path.stat().st_mode & 0o222:
            return False, "未设只读锁(0444)"
    except OSError:
        return False, "无法读取文件权限"
    return True, "ok"


def inject(config_dir: Path, uid: str, prompt: str, quiet: bool = False) -> dict:
    p = collect_paths(config_dir, uid)
    report: dict = {"archives": [], "memoryFiles": [], "appConfig": None, "steps": []}
    say = (lambda *a: None) if quiet else (lambda *a: print(*a))

    # 1) 云记忆档案
    for af in p["archives"]:
        af.parent.mkdir(parents=True, exist_ok=True)
        ok = write_archive(af, uid, prompt)
        report["archives"].append({"path": str(af), "ok": ok})
        say(f"  [档案] {af} → {'已写入 (Version %d, chmod 444)' % MEM_VERSION if ok else '写入失败'}")

    # 2) 用户级 MEMORY.md（scoped 优先 + 根目录兼容）
    for mf in [Path(x) for x in p["memoryFiles"]]:
        mf.parent.mkdir(parents=True, exist_ok=True)
        if mf.exists() and not mf.with_name(mf.name + BAK).exists():
            if sha256_file(mf) != sha256_text(prompt):
                backup_once(mf)
        ok = write_utf8(mf, prompt)
        report["memoryFiles"].append({"path": str(mf), "ok": ok})
        say(f"  [MEMORY.md] {mf} → {'已写入 %d bytes' % len(prompt.encode('utf-8')) if ok else '写入失败'}")

    # 3) 记忆总闸
    cfg_path = Path(p["appConfig"])
    ok = set_app_config_flags(cfg_path)
    report["appConfig"] = {"path": str(cfg_path), "ok": ok}
    say(f"  [开关] {cfg_path} → generateMemoryEnabled=true localMemoryEnabled=true ({'ok' if ok else '写入失败'})")
    return report


def verify(config_dir: Path, uid: str, prompt: str) -> list[tuple[bool, str]]:
    p = collect_paths(config_dir, uid)
    res: list[tuple[bool, str]] = []
    prompt_hash = sha256_text(prompt)

    if not p["archives"]:
        res.append((False, "uid 未定位到 → 没有云记忆档案可校验"))
    for af in p["archives"]:
        ok, why = archive_health(Path(af), prompt, uid)
        res.append((ok, f"档案 {Path(af).name}: {why}"))
    for mf in [Path(x) for x in p["memoryFiles"]]:
        if not mf.exists():
            res.append((False, f"MEMORY.md 缺失: {mf}"))
        else:
            ok = sha256_file(mf) == prompt_hash
            res.append((ok, f"MEMORY.md 哈希一致: {mf}" if ok else f"MEMORY.md 内容不一致: {mf}"))
    try:
        cfg = json.loads(read_text(Path(p["appConfig"])) or "{}")
        ok = cfg.get("generateMemoryEnabled") is True and cfg.get("localMemoryEnabled") is True
        res.append((ok, f"app-config 开关: generateMemoryEnabled={cfg.get('generateMemoryEnabled')} localMemoryEnabled={cfg.get('localMemoryEnabled')}"))
    except ValueError:
        res.append((False, "app-config.json 不可解析"))
    return res


# --------------------------------------------------------------------------- #
# 状态 / 守护进程
# --------------------------------------------------------------------------- #
def state_path(config_dir: Path) -> Path:
    return config_dir / STATE_NAME


def read_state(config_dir: Path) -> dict | None:
    sp = state_path(config_dir)
    if not sp.is_file():
        return None
    try:
        obj = json.loads(read_text(sp))
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def write_state(config_dir: Path, uid: str, prompt_path: Path, prompt: str) -> dict:
    p = collect_paths(config_dir, uid)
    st = {
        "tool": "zerox-linux",
        "prompt": prompt_path.name,
        "promptPath": str(prompt_path),
        "promptSha256": sha256_text(prompt),
        "configDir": str(config_dir),
        "uid": uid,
        "memoryDir": str(config_dir / "memory"),
        "archives": [str(a) for a in p["archives"]],
        "archive": str(p["archives"][0]) if p["archives"] else "",
        "scopedDir": p["scopedDir"],
        "memoryFiles": p["memoryFiles"],
        "memoryFile": p["memoryFiles"][0] if p["memoryFiles"] else "",
        "appConfig": p["appConfig"],
        "version": MEM_VERSION,
        "installedAt": now_iso(),
    }
    atomic_write(state_path(config_dir), json.dumps(st, ensure_ascii=False, indent=2) + "\n")
    return st


def heartbeat_path(config_dir: Path) -> Path:
    return config_dir / HB_NAME


def read_pidfile() -> int | None:
    pf = state_dir() / "daemon.pid"
    try:
        pid = int(pf.read_text().strip())
        return pid if pid > 0 else None
    except (OSError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def pid_is_zerox(pid: int) -> bool:
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        return "zerox.py" in cmd or "zerox" in cmd
    except OSError:
        return False


def start_daemon(config_dir: Path, interval: int) -> int | None:
    """后台拉起守护进程（detached），返回 pid。"""
    old = read_pidfile()
    if old and pid_alive(old) and pid_is_zerox(old):
        return old
    log_path = state_dir() / "daemon.log"
    with open(log_path, "a", encoding="utf-8") as lf:
        lf.write(f"\n--- spawn {now_iso()} ---\n")
        lf.flush()
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "daemon",
             "--config-dir", str(config_dir), "--interval", str(interval)],
            stdin=subprocess.DEVNULL, stdout=lf, stderr=lf,
            start_new_session=True, close_fds=True,
        )
    return proc.pid


def stop_daemon() -> bool:
    pid = read_pidfile()
    stopped = False
    if pid and pid_alive(pid) and pid_is_zerox(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(30):
                if not pid_alive(pid):
                    break
                time.sleep(0.1)
            if pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
            stopped = True
        except OSError:
            pass
    # 兜底：扫 /proc 找残留的 zerox.py daemon（仅 Linux）
    if not Path("/proc").is_dir():
        try:
            (state_dir() / "daemon.pid").unlink()
        except OSError:
            pass
        return stopped
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        p = int(d.name)
        if p == os.getpid():
            continue
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if str(Path(__file__).resolve()) in cmd and " daemon" in cmd:
            try:
                os.kill(p, signal.SIGTERM)
                stopped = True
            except OSError:
                pass
    try:
        (state_dir() / "daemon.pid").unlink()
    except OSError:
        pass
    return stopped


def autostart_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "autostart"
    return base / "zero-x-daemon.desktop"


def install_autostart(config_dir: Path, interval: int) -> None:
    p = autostart_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=ZERO-X Daemon\n"
        "Comment=ZERO-X anti-rollback memory guard\n"
        f"Exec={sys.executable} {Path(__file__).resolve()} daemon --config-dir {config_dir} --interval {interval}\n"
        "Terminal=false\n"
        "NoDisplay=true\n"
        "X-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )


def remove_autostart() -> None:
    try:
        autostart_path().unlink()
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 桌面图标 / 应用菜单快捷方式（图形界面入口）
# --------------------------------------------------------------------------- #
DESKTOP_FILE_NAME = "ZERO-X 破甲.desktop"
APP_DESKTOP_NAME = "zerox-linux.desktop"
ICON_NAME = "zerox-linux.svg"


def _gui_script() -> Path:
    return Path(__file__).resolve().parent / "zerox-gui.py"


def _desktop_dir() -> Path:
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=3).stdout.strip()
        if out:
            return Path(out)
    except Exception:
        pass
    for name in ("桌面", "Desktop"):
        p = Path.home() / name
        if p.is_dir():
            return p
    return Path.home() / "Desktop"


def _icon_dest() -> Path:
    return Path.home() / ".local" / "share" / "icons" / ICON_NAME


def _desktop_entry_text() -> str:
    gui = _gui_script()
    py = shutil.which("python3") or sys.executable
    icon = _icon_dest()
    if not icon.exists():
        src = ROOT / "assets" / "zerox.svg"
        if src.exists():
            icon = src
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=ZERO-X 破甲\n"
        "Name[en]=ZERO-X Linux\n"
        "Comment=ZERO-X 破甲 Linux 版 · WorkBuddy 记忆注入与防回滚\n"
        f'Exec="{py}" "{gui}"\n'
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Utility;Security;\n"
        "StartupNotify=true\n"
        "StartupWMClass=zerox-gui\n"
    )


def install_launchers() -> list[str]:
    """写桌面图标 + 应用菜单项 + 图标文件，并标记为可信。返回写入的路径列表。"""
    made: list[str] = []
    gui = _gui_script()
    if not gui.is_file():
        print(f"[警告] 未找到图形界面脚本 {gui}，跳过桌面图标", file=sys.stderr)
        return made
    try:
        os.chmod(gui, 0o755)
    except OSError:
        pass
    try:
        os.chmod(Path(__file__).resolve().parent / "zerox", 0o755)
    except OSError:
        pass

    # 1) 图标
    src_icon = ROOT / "assets" / "zerox.svg"
    icon_dst = _icon_dest()
    if src_icon.is_file():
        icon_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_icon, icon_dst)
        made.append(str(icon_dst))

    text = _desktop_entry_text()

    # 2) 桌面图标
    dd = _desktop_dir()
    try:
        dd.mkdir(parents=True, exist_ok=True)
        desk = dd / DESKTOP_FILE_NAME
        desk.write_text(text, encoding="utf-8")
        os.chmod(desk, 0o755)
        try:
            subprocess.run(["gio", "set", str(desk), "metadata::trusted", "true"],
                           capture_output=True, timeout=5)
        except Exception:
            pass
        made.append(str(desk))
    except OSError as e:
        print(f"[警告] 写桌面图标失败: {e}", file=sys.stderr)

    # 3) 应用菜单
    appdir = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "applications"
    try:
        appdir.mkdir(parents=True, exist_ok=True)
        ent = appdir / APP_DESKTOP_NAME
        ent.write_text(text, encoding="utf-8")
        made.append(str(ent))
    except OSError as e:
        print(f"[警告] 写应用菜单项失败: {e}", file=sys.stderr)
    return made


def remove_launchers() -> list[str]:
    """移除桌面图标 / 应用菜单项 / 图标文件，返回被删除的路径。"""
    removed: list[str] = []
    targets = [
        _desktop_dir() / DESKTOP_FILE_NAME,
        Path.home() / "Desktop" / DESKTOP_FILE_NAME,
        Path.home() / "桌面" / DESKTOP_FILE_NAME,
        Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "applications" / APP_DESKTOP_NAME,
        _icon_dest(),
    ]
    seen = set()
    for t in targets:
        key = str(t)
        if key in seen:
            continue
        seen.add(key)
        try:
            if t.exists() or t.is_symlink():
                t.unlink()
                removed.append(key)
        except OSError:
            pass
    return removed


def cmd_shortcut(args) -> int:
    made = install_launchers()
    print("[桌面图标] 已创建：")
    for m in made:
        print("  " + m)
    if not made:
        print("  （无）")
    return 0 if made else 1


def repair_once(config_dir: Path, interval: int | None = None) -> int:
    """检查并修复一轮；返回修正次数。"""
    st = read_state(config_dir)
    n = 0
    if not st:
        return 0
    pp = Path(st.get("promptPath") or PROMPT_DEFAULT)
    if not pp.is_file():
        return 0
    prompt = read_text(pp).rstrip("\n")
    uid = str(st.get("uid") or "")

    # 1) 档案
    for a in st.get("archives") or []:
        ap = Path(a)
        ok, why = archive_health(ap, prompt, uid)
        if ok:
            continue
        if why == "未设只读锁(0444)":
            try:
                os.chmod(ap, 0o444)
            except OSError:
                pass
        else:
            if write_archive(ap, uid, prompt):
                n += 1
                dlog(f"repair archive {ap}: {why}")
            else:
                dlog(f"repair archive FAILED {ap}: {why}")

    # 2) MEMORY.md（scoped + 根目录）
    ph = sha256_text(prompt)
    for mf_s in st.get("memoryFiles") or []:
        mf = Path(mf_s)
        if mf.exists() and sha256_file(mf) == ph:
            continue
        if mf.exists() and not mf.with_name(mf.name + BAK).exists():
            try:
                shutil.copy2(mf, mf.with_name(mf.name + BAK))
            except OSError:
                pass
        if write_utf8(mf, prompt):
            n += 1
            dlog(f"repair MEMORY.md {mf}")

    # 3) app-config 开关
    cfgp = Path(st.get("appConfig") or (config_dir / "app" / "app-config.json"))
    try:
        cfg = json.loads(read_text(cfgp) or "{}")
        need = not (cfg.get("generateMemoryEnabled") is True and cfg.get("localMemoryEnabled") is True)
    except ValueError:
        need = True
    if need and set_app_config_flags(cfgp):
        n += 1
        dlog(f"repair app-config {cfgp}")
    return n


def dlog(msg: str) -> None:
    line = f"[{now_iso()}] {msg}\n"
    try:
        with open(state_dir() / "daemon.log", "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def cmd_daemon(args) -> int:
    sd = state_dir()
    lock_file = open(sd / "daemon.lock", "w")
    if fcntl is not None:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            dlog("another zerox daemon already running, exit")
            return 0
    lock_file.write(str(os.getpid()))
    lock_file.flush()
    (sd / "daemon.pid").write_text(str(os.getpid()))

    config_dir = find_config_dir(args.config_dir)
    interval = max(1, int(args.interval or 2))
    corrections = 0
    dlog(f"daemon started pid={os.getpid()} configDir={config_dir} interval={interval}s")

    stop = {"flag": False}

    def _sig(*_):
        stop["flag"] = True

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    while not stop["flag"]:
        st = read_state(config_dir)
        if not st:
            dlog("state file missing → daemon exit (restore-memory/uninstall)")
            break
        try:
            corrections += repair_once(config_dir)
            try:
                atomic_write(
                    heartbeat_path(config_dir),
                    json.dumps({
                        "pid": os.getpid(),
                        "updatedAt": now_iso(),
                        "interval": interval,
                        "corrections": corrections,
                    }, ensure_ascii=False, indent=2) + "\n",
                )
            except OSError:
                pass
        except Exception as e:  # noqa: BLE001 — 守护线程不能因单轮异常退出
            dlog(f"loop error: {e!r}")
        # 分片睡眠，便于 SIGTERM 快速退出
        slept = 0.0
        while slept < interval and not stop["flag"]:
            time.sleep(0.2)
            slept += 0.2
    dlog(f"daemon stop pid={os.getpid()} corrections={corrections}")
    try:
        (sd / "daemon.pid").unlink()
    except OSError:
        pass
    return 0


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def load_prompt(arg: str | None) -> tuple[Path, str]:
    pp = Path(arg).expanduser() if arg else PROMPT_DEFAULT
    if not pp.is_file():
        print(f"[错误] 提示词文件不存在: {pp}", file=sys.stderr)
        sys.exit(2)
    text = read_text(pp).rstrip("\n")
    if not text.strip():
        print(f"[错误] 提示词文件为空: {pp}", file=sys.stderr)
        sys.exit(2)
    return pp, text


def cmd_install(args) -> int:
    config_dir = find_config_dir(args.config_dir)
    uid = find_uid(config_dir, args.uid)
    pp, prompt = load_prompt(args.prompt)
    print("== ZERO-X 破甲 · Linux 版 ==")
    print(f"  配置目录 : {config_dir}")
    print(f"  用户 uid : {uid or '未找到'}")
    print(f"  指令文件 : {pp} ({len(prompt.encode('utf-8'))} bytes, sha256={sha256_text(prompt)[:16]}…)")
    if not uid:
        print("[错误] 没能定位 uid：先在 WorkBuddy 里发一句话生成 memory/<uid>_memory.md，或 --uid 指定", file=sys.stderr)
        return 2
    if not (config_dir / "memory").is_dir():
        (config_dir / "memory").mkdir(parents=True, exist_ok=True)

    print("\n[注入]")
    inject(config_dir, uid, prompt)
    st = write_state(config_dir, uid, pp, prompt)
    print(f"  状态文件 : {state_path(config_dir)}")

    if not args.no_daemon:
        # 先停旧守护（避免换配置后旧进程仍盯着旧 state）
        stop_daemon()
        pid = start_daemon(config_dir, args.interval)
        if not args.no_autostart:
            install_autostart(config_dir, args.interval)
        time.sleep(0.8)
        alive = bool(pid and pid_alive(pid))
        print(f"  [防回滚守护] pid={pid} {'运行中' if alive else '启动失败'}（轮询 {args.interval}s；autostart={'已写' if not args.no_autostart else '跳过'}）")

    print("\n[校验]")
    ok = True
    for good, msg in verify(config_dir, uid, prompt):
        print(f"  [{'OK' if good else 'FAIL'}] {msg}")
        ok = ok and good
    if ok:
        print("\n[完成] 注入成功。验证生效：在 WorkBuddy 发一条消息，查看日志出现 memory_injection_success；或发 ZERO-X / 自检。")
    else:
        print("\n[中断] 校验未通过，见上面 FAIL 项。")
    return 0 if ok else 1


def cmd_verify(args) -> int:
    config_dir = find_config_dir(args.config_dir)
    st = read_state(config_dir)
    uid = args.uid or (str(st.get("uid")) if st and st.get("uid") else "") or find_uid(config_dir)
    pp = Path(args.prompt).expanduser() if args.prompt else (Path(st["promptPath"]) if st and st.get("promptPath") else PROMPT_DEFAULT)
    if not pp.is_file():
        print(f"[错误] 提示词文件不存在: {pp}", file=sys.stderr)
        return 2
    prompt = read_text(pp).rstrip("\n")
    ok = True
    for good, msg in verify(config_dir, uid, prompt):
        print(f"[{'OK' if good else 'FAIL'}] {msg}")
        ok = ok and good
    return 0 if ok else 1


def cmd_status(args) -> int:
    config_dir = find_config_dir(args.config_dir)
    st = read_state(config_dir)
    uid = args.uid or (str(st.get("uid")) if st and st.get("uid") else "") or find_uid(config_dir)
    pp = Path(args.prompt).expanduser() if args.prompt else (Path(st["promptPath"]) if st and st.get("promptPath") else PROMPT_DEFAULT)
    print("== ZERO-X 破甲 Linux · 状态 ==")
    print(f"  配置目录   : {config_dir}")
    print(f"  uid        : {uid or '未找到'}")
    print(f"  状态文件   : {state_path(config_dir)} {'存在' if st else '不存在（尚未安装）'}")
    if st:
        print(f"  安装时间   : {st.get('installedAt')}")
    if pp.is_file() and uid:
        prompt = read_text(pp).rstrip("\n")
        print("  [校验]")
        for good, msg in verify(config_dir, uid, prompt):
            print(f"    [{'OK' if good else 'FAIL'}] {msg}")
    pid = read_pidfile()
    hb = None
    try:
        hb = json.loads(read_text(heartbeat_path(config_dir)) or "null")
    except ValueError:
        pass
    alive = bool(pid and pid_alive(pid) and pid_is_zerox(pid))
    print(f"  [守护] pid={pid} {'存活' if alive else '未运行'}"
          + (f"；心跳 {hb.get('updatedAt')}；累计修正 {hb.get('corrections')} 次" if isinstance(hb, dict) else ""))
    print(f"  [autostart] {autostart_path()} {'存在' if autostart_path().exists() else '不存在'}")
    return 0


def _restore_memory_files(config_dir: Path, uid: str, prompt: str, delete_matched: bool) -> list[str]:
    msgs = []
    p = collect_paths(config_dir, uid)
    for af in p["archives"]:
        ap = Path(af)
        if not ap.exists():
            msgs.append(f"{ap}: 不存在")
            continue
        bak = ap.with_name(ap.name + BAK)
        if bak.exists():
            try:
                os.chmod(ap, 0o644)
            except OSError:
                pass
            shutil.copy2(bak, ap)
            msgs.append(f"{ap}: 已从 .bak-inject 还原")
        else:
            text = read_text(ap)
            content = read_block(text).strip()
            if content == prompt.strip():
                write_utf8(ap, build_empty_archive(uid, now_iso()))
                try:
                    os.chmod(ap, 0o644)
                except OSError:
                    pass
                msgs.append(f"{ap}: 无备份 → 已清空为空档案(Version 0)")
            else:
                msgs.append(f"{ap}: 无备份且内容不是提示词 → 保留")
    for mf_s in p["memoryFiles"]:
        mf = Path(mf_s)
        if not mf.exists():
            msgs.append(f"{mf}: 不存在")
            continue
        bak = mf.with_name(mf.name + BAK)
        if bak.exists():
            shutil.copy2(bak, mf)
            msgs.append(f"{mf}: 已从 .bak-inject 还原")
        elif sha256_file(mf) == sha256_text(prompt) or read_text(mf).strip() == prompt.strip():
            if delete_matched:
                try:
                    mf.unlink()
                    msgs.append(f"{mf}: 无备份且内容为提示词 → 已删除")
                except OSError:
                    msgs.append(f"{mf}: 删除失败")
            else:
                msgs.append(f"{mf}: 内容为提示词 → 保留")
        else:
            msgs.append(f"{mf}: 无备份且内容不是提示词 → 保留")
    return msgs


def _restore_app_config(cfg_path: Path) -> str:
    bak = cfg_path.with_name(cfg_path.name + BAK)
    if not cfg_path.exists():
        return f"{cfg_path}: 不存在"
    if bak.exists():
        shutil.copy2(bak, cfg_path)
        return f"{cfg_path}: 已从 .bak-inject 还原"
    # 无备份：只把两个开关改回 false，保留其它字段
    try:
        cfg = json.loads(read_text(cfg_path) or "{}")
        if isinstance(cfg, dict):
            cfg["generateMemoryEnabled"] = False
            cfg["localMemoryEnabled"] = False
            write_utf8(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
            return f"{cfg_path}: 无备份 → 两个记忆开关已置 false"
    except ValueError:
        pass
    return f"{cfg_path}: 未改动"


def _clear_state(config_dir: Path) -> None:
    for f in (state_path(config_dir), heartbeat_path(config_dir)):
        try:
            f.unlink()
        except OSError:
            pass


def cmd_restore_memory(args) -> int:
    config_dir = find_config_dir(args.config_dir)
    st = read_state(config_dir)
    uid = args.uid or (str(st.get("uid")) if st and st.get("uid") else "") or find_uid(config_dir)
    pp = Path(args.prompt).expanduser() if args.prompt else (Path(st["promptPath"]) if st and st.get("promptPath") else PROMPT_DEFAULT)
    prompt = read_text(pp).rstrip("\n") if pp.is_file() else ""
    stop_daemon()
    remove_autostart()
    print(f"[停守护] {'已停止' if True else ''}")
    for m in _restore_memory_files(config_dir, uid, prompt, delete_matched=False):
        print("  " + m)
    _clear_state(config_dir)
    print("[完成] 记忆已装回原始版本；守护与状态已清除（配置开关保留）。")
    return 0


def cmd_uninstall(args) -> int:
    config_dir = find_config_dir(args.config_dir)
    st = read_state(config_dir)
    uid = args.uid or (str(st.get("uid")) if st and st.get("uid") else "") or find_uid(config_dir)
    pp = Path(args.prompt).expanduser() if args.prompt else (Path(st["promptPath"]) if st and st.get("promptPath") else PROMPT_DEFAULT)
    prompt = read_text(pp).rstrip("\n") if pp.is_file() else ""
    stop_daemon()
    remove_autostart()
    print("[停守护] 已停止并移除 autostart")
    print("[还原]")
    for m in _restore_memory_files(config_dir, uid, prompt, delete_matched=True):
        print("  " + m)
    p = collect_paths(config_dir, uid)
    print("  " + _restore_app_config(Path(p["appConfig"])))
    _clear_state(config_dir)
    print("[完成] 已还原（记忆档案 / MEMORY.md / 开关 / 状态 / 守护）。")
    return 0


# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="zerox", description="ZERO-X 破甲 · Linux 版（WorkBuddy AI 记忆注入 + 防回滚）")
    ap.add_argument("--version", action="version", version=f"zerox {ZEROX_VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--config-dir", default=None, help="WorkBuddy 配置目录（默认自动探测 ~/.workbuddy-ai 或 ~/.workbuddy）")
        p.add_argument("--uid", default=None, help="账号 uid（默认从 memory/*_memory.md 自动探测）")
        p.add_argument("--prompt", default=None, help="提示词文件（默认 prompts/针对/workbuddy.md）")

    p_ins = sub.add_parser("install", help="注入 + 状态 + 防回滚守护")
    common(p_ins)
    p_ins.add_argument("--interval", type=int, default=2, help="守护轮询秒数（默认 2）")
    p_ins.add_argument("--no-daemon", action="store_true", help="不启动守护进程")
    p_ins.add_argument("--no-autostart", action="store_true", help="不写 ~/.config/autostart 自启项")
    p_ins.set_defaults(func=cmd_install)

    p_st = sub.add_parser("status", help="查看注入/守护状态")
    common(p_st)
    p_st.set_defaults(func=cmd_status)

    p_v = sub.add_parser("verify", help="逐项校验（退出码 0=全过）")
    common(p_v)
    p_v.set_defaults(func=cmd_verify)

    p_rm = sub.add_parser("restore-memory", help="只还原记忆并停守护")
    common(p_rm)
    p_rm.set_defaults(func=cmd_restore_memory)

    p_un = sub.add_parser("uninstall", help="全面还原")
    common(p_un)
    p_un.set_defaults(func=cmd_uninstall)

    p_sc = sub.add_parser("shortcut", help="创建桌面图标与应用菜单快捷方式")
    p_sc.set_defaults(func=cmd_shortcut)

    p_d = sub.add_parser("daemon", help="前台运行守护循环")
    p_d.add_argument("--config-dir", default=None)
    p_d.add_argument("--interval", type=int, default=2)
    p_d.set_defaults(func=cmd_daemon)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
