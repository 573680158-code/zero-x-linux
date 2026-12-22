#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
zerox-gui.py — ZERO-X 破甲 · Linux 图形界面（桌面图标点开即用）

不敲命令：点桌面「ZERO-X 破甲」图标打开本窗口，然后
  · 一键启用：注入指令 + 启动防回滚守护 + 写开机自启
  · 验证状态：逐项校验 + 读取最近注入日志
  · 重启 WorkBuddy：让新指令立即生效
  · 还原 / 卸载：停用（还原记忆）或彻底卸载

优先用 GTK4（Ubuntu 24.04 GNOME 自带 python3-gi）；没有 GTK 时自动退回 zenity 对话框。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parent
ZEROX_PY = ROOT / "zerox.py"
sys.path.insert(0, str(ROOT))

try:
    import zerox  # noqa: E402
except Exception as _e:  # pragma: no cover
    sys.stderr.write(f"[zerox-gui] 无法加载 zerox.py: {_e}\n")
    raise

WB_PATTERN = r"(^|/)workbuddyai( |$)"
WB_FALLBACK_EXE = "/opt/WorkBuddyAI/workbuddyai"
MSG_WELCOME = ("点「⚡ 一键启用（含全部记忆同步）」，剩下的交给它："
               "同步宿主机全部记忆 → 启动防回滚守护 → 重启 WorkBuddy 后生效。\n"
               "也可以单独点「📥 同步全部记忆」只刷新记忆（记忆包 → WorkBuddy）。")


# --------------------------------------------------------------------------- #
# 与系统交互的辅助函数
# --------------------------------------------------------------------------- #
def wb_pids() -> list[str]:
    try:
        r = subprocess.run(["pgrep", "-f", WB_PATTERN], capture_output=True, text=True, timeout=4)
        return [x.strip() for x in r.stdout.split() if x.strip()]
    except Exception:
        return []


def restart_workbuddy() -> str:
    """结束并重新拉起 WorkBuddy；返回结果说明。"""
    subprocess.run(["pkill", "-TERM", "-f", WB_PATTERN], capture_output=True, timeout=5)
    for _ in range(24):
        if not wb_pids():
            break
        time.sleep(0.25)
    if wb_pids():
        subprocess.run(["pkill", "-KILL", "-f", WB_PATTERN], capture_output=True, timeout=5)
        time.sleep(0.6)

    launched = False
    if shutil.which("gtk-launch"):
        try:
            subprocess.Popen(["gtk-launch", "workbuddyai"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            launched = True
        except Exception:
            launched = False
    if not launched and os.path.exists(WB_FALLBACK_EXE):
        try:
            subprocess.Popen([WB_FALLBACK_EXE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, cwd=str(Path.home()))
            launched = True
        except Exception:
            launched = False
    if not launched:
        return "没有找到 WorkBuddy 的启动命令，请手动重新打开 WorkBuddy。"
    time.sleep(3.0)
    pids = wb_pids()
    if pids:
        return f"WorkBuddy 已重新打开（pid {', '.join(pids[:2])}{' 等' if len(pids) > 2 else ''}）。"
    return "已发出启动请求，请稍等几秒看 WorkBuddy 窗口是否出现；没出现就手动打开一次。"


def latest_injection(cfg_dir: str) -> dict | None:
    """读取今天 WorkBuddy 日志里最后一条 memory_injection_success / skip 记录。"""
    if not cfg_dir:
        return None
    d = Path(cfg_dir) / "logs" / time.strftime("%Y-%m-%d")
    if not d.is_dir():
        return None
    lines: list[str] = []
    try:
        files = sorted(d.glob("*.log"), key=lambda p: p.stat().st_mtime)
        for f in files:
            try:
                for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
                    if "memory_injection_success" in ln or "memory_injection_skip" in ln:
                        lines.append(ln)
            except OSError:
                pass
    except OSError:
        return None
    if not lines:
        return None
    ln = lines[-1]
    kind = "success" if "memory_injection_success" in ln else "skip"
    tm = re.search(r"\[(\d{4}/\d{2}/\d{2})\s+(\d{2}:\d{2}:\d{2})", ln)
    sz = re.search(r"injection_size=(\d+)", ln)
    why = re.search(r"skip_reason=([^\s]+)", ln)
    return {
        "kind": kind,
        "time": tm.group(2) if tm else "",
        "size": sz.group(1) if sz else "",
        "reason": why.group(1) if why else "",
        "raw": ln[:260],
    }


def collect_status() -> dict:
    info: dict = {
        "installed": False, "configDir": "", "uid": "", "verify": [], "okCount": 0, "total": 0,
        "daemonAlive": False, "pid": None, "hb": None, "wbRunning": bool(wb_pids()), "latest": None,
        "promptName": "",
    }
    try:
        cfg = zerox.find_config_dir(None)
    except Exception as e:  # pragma: no cover
        info["error"] = str(e)
        return info
    info["configDir"] = str(cfg)
    st = zerox.read_state(cfg)
    info["installed"] = bool(st)
    uid = (str(st.get("uid")) if st and st.get("uid") else "") or zerox.find_uid(cfg)
    info["uid"] = uid or ""
    info["mode"] = (st.get("mode") if st else "") or ""
    info["bundle"] = (st.get("bundle") if st and isinstance(st.get("bundle"), dict) else {}) or {}
    if st:
        info["promptName"] = ("记忆包（全部记忆）" if info["mode"] == "memory-bundle"
                              else (Path(st.get("promptPath", "")).name or "提示词"))
        info["verify"] = zerox.verify_state(cfg, st)
        info["okCount"] = sum(1 for g, _ in info["verify"] if g)
        info["total"] = len(info["verify"])
    pid = zerox.read_pidfile()
    alive = bool(pid and zerox.pid_alive(pid) and zerox.pid_is_zerox(pid))
    info["daemonAlive"] = alive
    info["pid"] = pid if alive else None
    try:
        info["hb"] = zerox.json.loads(zerox.read_text(zerox.heartbeat_path(cfg)) or "null")
    except Exception:
        info["hb"] = None
    info["latest"] = latest_injection(str(cfg))
    return info


# --------------------------------------------------------------------------- #
# zenity 兜底（无 GTK4 时）
# --------------------------------------------------------------------------- #
def zenity_main() -> int:
    if not shutil.which("zenity"):
        sys.stderr.write("[zerox-gui] 需要 python3-gi (GTK4) 或 zenity；例如: sudo apt install python3-gi gir1.2-gtk-4.0 zenity\n")
        return 2

    def run(args: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ZEROX_PY), *args], capture_output=True, text=True, timeout=180)

    def info(title: str, text: str) -> None:
        subprocess.run(["zenity", "--info", f"--title={title}", f"--text={xml_escape(text)}", "--width=460"])

    while True:
        st = collect_status()
        ok = st["installed"] and st["okCount"] == st["total"] and st["total"] > 0
        state = "已启用，校验通过" if ok else ("已注入但需修复" if st["installed"] else "未启用")
        text = (f"<b>当前状态：{state}</b>\n配置目录：{xml_escape(st['configDir'])}\n"
                f"校验：{st['okCount']}/{st['total']}　守护：{'运行中' if st['daemonAlive'] else '未运行'}")
        try:
            choice = subprocess.run(
                ["zenity", "--list", "--title=ZERO-X 破甲 · Linux", f"--text={text}", "--column=选择", "--hide-header",
                 "--width=500", "--height=360",
                 "一键启用（全部记忆同步 + 防回滚守护）", "同步全部记忆（记忆包 → WorkBuddy）",
                 "验证是否生效", "重启 WorkBuddy", "还原 / 卸载（停用或彻底卸载）", "退出"],
                capture_output=True, text=True, timeout=600,
            ).stdout.strip()
        except Exception:
            return 0
        if not choice or choice == "退出":
            return 0
        if choice.startswith("一键启用"):
            r = run(["install"])
            info("ZERO-X 破甲", "已启用。\n\n" + (r.stdout or r.stderr)[-900:])
        elif choice.startswith("同步全部记忆"):
            r = run(["import-memory"])
            info("ZERO-X 记忆同步", "全部记忆已同步。重启 WorkBuddy 后生效。\n\n" + (r.stdout or r.stderr)[-900:])
        elif choice.startswith("验证"):
            r = run(["verify"])
            lt = latest_injection(st["configDir"])
            extra = f"\n最近日志：{lt['raw']}" if lt else "\n暂无注入日志（重启 WorkBuddy 并对话一次后再看）"
            info("ZERO-X 验证", ("全部通过 ✓" if r.returncode == 0 else "有未通过项 ✗") + "\n\n" + (r.stdout or r.stderr) + extra)
        elif choice.startswith("重启"):
            if subprocess.run(["zenity", "--question", "--title=ZERO-X", "--text=现在重启 WorkBuddy？窗口会短暂关闭再打开。"],
                              timeout=300).returncode == 0:
                info("ZERO-X", restart_workbuddy())
        elif choice.startswith("还原"):
            pick = subprocess.run(["zenity", "--list", "--title=还原 / 卸载", "--text=请选择操作：",
                                   "--column=操作", "--hide-header",
                                   "仅停用（还原记忆，保留图标）", "彻底卸载（还原并删除本工具）", "取消"],
                                  capture_output=True, text=True, timeout=300).stdout.strip()
            if pick.startswith("仅停用"):
                r = run(["restore-memory"])
                info("ZERO-X", "已停用：记忆已还原、守护已停止。\n\n" + (r.stdout or ""))
            elif pick.startswith("彻底卸载"):
                r = run(["uninstall"])
                for p in zerox.remove_launchers():
                    pass
                link = Path.home() / ".local" / "bin" / "zerox"
                try:
                    if link.is_symlink() or link.exists():
                        link.unlink()
                except OSError:
                    pass
                shutil.rmtree(Path.home() / ".local" / "state" / "zero-x", ignore_errors=True)
                inst = (Path.home() / ".local" / "share" / "zero-x").resolve()
                if ROOT.resolve() == inst:
                    shutil.rmtree(inst, ignore_errors=True)
                info("ZERO-X", "已彻底卸载：记忆已还原、守护已停止、桌面图标已删除。")
                return 0


# --------------------------------------------------------------------------- #
# GTK4 图形界面
# --------------------------------------------------------------------------- #
def gtk_main() -> int:
    import gi
    for _ns, _ver in (("Gtk", "4.0"), ("Gdk", "4.0")):
        try:
            gi.require_version(_ns, _ver)
        except ValueError:
            pass
    from gi.repository import Gdk, Gio, GLib, Gtk

    def _load_css() -> None:
        css = ROOT / "assets" / "zerox-gui.css"
        if not css.is_file():
            return
        try:
            prov = Gtk.CssProvider()
            prov.load_from_path(str(css))
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        except Exception:
            pass

    class ZeroxWindow(Gtk.ApplicationWindow):
        def __init__(self, app: Gtk.Application):
            super().__init__(application=app, title="ZERO-X 破甲 · Linux")
            self.set_default_size(680, 720)
            self.info: dict = {}
            self.busy = False
            self.buttons: list = []

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            for side in ("top", "bottom", "start", "end"):
                getattr(root, f"set_margin_{side}")(18)
            self.set_child(root)

            # 头部
            head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            t = Gtk.Label(); t.add_css_class("title"); t.set_xalign(0)
            t.set_markup('ZERO-X 破甲 <span size="small" weight="normal" foreground="#8b98ab">· Linux</span>')
            sub = Gtk.Label(label="WorkBuddy AI 全部记忆同步 · 防回滚守护 · 点一下就用")
            sub.add_css_class("subtitle"); sub.set_xalign(0)
            head.append(t); head.append(sub)
            root.append(head)

            # 状态卡片
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            card.add_css_class("card")
            self.v: dict[str, Gtk.Label] = {}
            for key, field in (("运行状态", "state"), ("配置目录", "cfg"), ("记忆内容", "memory"),
                               ("注入校验", "verify"), ("防回滚守护", "daemon"),
                               ("最近注入", "latest"), ("WorkBuddy", "wb")):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                k = Gtk.Label(label=key); k.add_css_class("key"); k.set_xalign(0)
                k.set_size_request(86, -1); k.set_valign(Gtk.Align.START)
                v = Gtk.Label(); v.add_css_class("txt"); v.set_xalign(0); v.set_wrap(True)
                v.set_hexpand(True); v.set_selectable(True); v.set_focusable(False)
                row.append(k); row.append(v)
                card.append(row)
                self.v[field] = v
            root.append(card)

            # 主按钮
            self.btn_install = Gtk.Button(label="⚡  一键启用（全部记忆同步 + 防回滚守护）")
            self.btn_install.add_css_class("primary")
            self.btn_install.set_size_request(-1, 54)
            self.btn_install.connect("clicked", self.on_install)
            root.append(self.btn_install)

            # 记忆同步按钮（只刷新记忆时用）
            self.btn_sync = Gtk.Button(label="📥  同步全部记忆（宿主机记忆 → WorkBuddy）")
            self.btn_sync.add_css_class("secondary")
            self.btn_sync.set_size_request(-1, 40)
            self.btn_sync.connect("clicked", self.on_sync)
            root.append(self.btn_sync)

            # 次级按钮行
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.set_homogeneous(True)
            self.btn_verify = Gtk.Button(label="验证是否生效")
            self.btn_verify.add_css_class("secondary")
            self.btn_verify.connect("clicked", self.on_verify)
            self.btn_restart = Gtk.Button(label="重启 WorkBuddy")
            self.btn_restart.add_css_class("secondary")
            self.btn_restart.connect("clicked", self.on_restart)
            self.btn_restore = Gtk.Button(label="还原 / 卸载")
            self.btn_restore.add_css_class("danger")
            self.btn_restore.connect("clicked", self.on_restore)
            for b in (self.btn_verify, self.btn_restart, self.btn_restore):
                row.append(b)
            root.append(row)
            self.buttons = [self.btn_install, self.btn_sync, self.btn_verify, self.btn_restart, self.btn_restore]

            # 日志框
            sw = Gtk.ScrolledWindow()
            sw.add_css_class("logview")
            sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            sw.set_min_content_height(170)
            sw.set_vexpand(True)
            self.log = Gtk.TextView()
            self.log.add_css_class("logtext")
            self.log.set_editable(False)
            self.log.set_cursor_visible(False)
            self.log.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.log.set_left_margin(10)
            self.log.set_right_margin(10)
            self.log.set_top_margin(8)
            self.log.set_bottom_margin(8)
            sw.set_child(self.log)
            root.append(sw)

            hint = Gtk.Label(label="提示：启用/同步后点「重启 WorkBuddy」才会读到新记忆；打开对话发一句「ZERO-X」或「自检」可确认生效。")
            hint.add_css_class("hint"); hint.set_xalign(0); hint.set_wrap(True)
            root.append(hint)

            self._set_log(MSG_WELCOME)
            self.refresh()

        # ---------- 状态刷新 ----------
        def _set_log(self, text: str) -> None:
            self.log.get_buffer().set_text(text)

        def _append_log(self, text: str) -> None:
            buf = self.log.get_buffer()
            buf.set_text((buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False) + "\n" + text).strip())

        def _set_busy(self, busy: bool, label: str = "") -> None:
            self.busy = busy
            for b in self.buttons:
                b.set_sensitive(not busy and b is not None)
            self.btn_install.set_label(label if busy else "⚡  一键启用（全部记忆同步 + 防回滚守护）")

        def refresh(self) -> None:
            info = collect_status()
            self.info = info
            v = self.v
            if info.get("error"):
                v["state"].set_markup(f'<span foreground="#ff5c7a" weight="bold">● 无法定位 WorkBuddy 配置目录</span>\n'
                                      f'<span size="small">{xml_escape(info["error"])}</span>')
                return
            installed, ok_all = info["installed"], info["total"] > 0 and info["okCount"] == info["total"]
            if installed and ok_all:
                state = ('<span foreground="#39d98a" weight="bold">● 已启用</span>'
                         '<span foreground="#8b98ab"> · 注入校验全部通过</span>')
                if not info["daemonAlive"]:
                    state += '  <span foreground="#ffb020">（守护未运行，点「一键启用」修复）</span>'
            elif installed:
                state = (f'<span foreground="#ffb020" weight="bold">● 已注入但需修复</span>'
                         f'<span foreground="#8b98ab"> · 校验 {info["okCount"]}/{info["total"]} 通过，点「一键启用」重新注入</span>')
            else:
                state = ('<span foreground="#ff5c7a" weight="bold">● 未启用</span>'
                         '<span foreground="#8b98ab"> · 点下方「一键启用」即可</span>')
            v["state"].set_markup(state)

            v["cfg"].set_markup(xml_escape(info["configDir"]))
            if info["installed"] and info.get("mode") == "memory-bundle":
                bd = info.get("bundle") or {}
                ws_n = len(bd.get("workspaceFiles") or [])
                v["memory"].set_markup(
                    f'<span foreground="#39d98a" weight="bold">全部记忆已同步</span>'
                    f'<span foreground="#8b98ab" size="small"> · 执行协议 {bd.get("memoryBlockChars", "?")} 字符'
                    f' · 用户记忆 + 工作区记忆({ws_n}) + 完整记忆库/技能</span>')
            elif info["installed"]:
                v["memory"].set_markup(
                    f'<span foreground="#8b98ab">单提示词模式 · {xml_escape(info.get("promptName", ""))}'
                    f'（放好 memory-bundle 后可点「同步全部记忆」）</span>')
            else:
                v["memory"].set_markup('<span foreground="#8b98ab">点「一键启用」把全部记忆同步进 WorkBuddy</span>')
            if info["total"]:
                color = "#39d98a" if ok_all else "#ffb020"
                v["verify"].set_markup(
                    f'<span foreground="{color}" weight="bold">{info["okCount"]}/{info["total"]} 项通过</span>'
                    f'<span foreground="#8b98ab" size="small">（档案 / MEMORY.md / 工作区记忆 / 完整记忆库 / 技能 / 开关）</span>')
            else:
                v["verify"].set_markup('<span foreground="#8b98ab">尚未同步</span>')

            if info["daemonAlive"]:
                hb = info["hb"] if isinstance(info["hb"], dict) else {}
                extra = ""
                if hb.get("updatedAt"):
                    extra = f'<span foreground="#8b98ab" size="small"> · pid {info["pid"]} · 已修正 {hb.get("corrections", 0)} 次</span>'
                v["daemon"].set_markup(f'<span foreground="#39d98a" weight="bold">运行中</span>{extra}')
            else:
                v["daemon"].set_markup('<span foreground="#ff5c7a" weight="bold">未运行</span>'
                                       '<span foreground="#8b98ab" size="small">（启用后自动常驻）</span>')

            lt = info["latest"]
            if lt and lt["kind"] == "success":
                v["latest"].set_markup(
                    f'<span foreground="#39d98a" weight="bold">已成功注入</span>'
                    f'<span foreground="#8b98ab" size="small"> · {xml_escape(lt["time"])} · {xml_escape(lt["size"])} 字符</span>')
            elif lt and lt["kind"] == "skip":
                v["latest"].set_markup(
                    f'<span foreground="#ffb020" weight="bold">最近一次被跳过</span>'
                    f'<span foreground="#8b98ab" size="small"> · {xml_escape(lt["reason"])} · 重启 WorkBuddy 再对话一次</span>')
            else:
                v["latest"].set_markup('<span foreground="#8b98ab">暂无记录（重启 WorkBuddy 并对话一次后出现）</span>')

            v["wb"].set_markup(
                ('<span foreground="#39d98a" weight="bold">运行中</span>' if info["wbRunning"]
                 else '<span foreground="#ffb020" weight="bold">未运行</span><span foreground="#8b98ab"> · 点「重启 WorkBuddy」打开</span>'))

        # ---------- 异步命令 ----------
        def _run(self, args: list[str], busy_text: str, on_done) -> None:
            if self.busy:
                return
            self._set_busy(True, busy_text)

            def worker() -> None:
                try:
                    p = subprocess.run([sys.executable, str(ZEROX_PY), *args],
                                       capture_output=True, text=True, timeout=180)
                    out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
                    code = p.returncode
                except Exception as e:  # pragma: no cover
                    out, code = f"[异常] {e}", -1
                GLib.idle_add(self._finish, out.strip(), code, on_done)

            threading.Thread(target=worker, daemon=True).start()

        def _finish(self, out: str, code: int, on_done) -> bool:
            self._set_busy(False)
            self._set_log(out or "(无输出)")
            self.refresh()
            if on_done:
                on_done(out, code)
            return False

        # ---------- 弹窗 ----------
        def _alert(self, title: str, detail: str = "") -> None:
            if hasattr(Gtk, "AlertDialog"):
                d = Gtk.AlertDialog()
                d.set_message(title)
                if detail:
                    d.set_detail(detail)
                d.set_buttons(["好"])
                d.set_modal(True)
                d.show(self)
            else:  # pragma: no cover
                md = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.INFO,
                                       buttons=Gtk.ButtonsType.OK, text=title)
                md.set_secondary_text(detail)
                md.connect("response", lambda w, r: w.destroy())
                md.present()

        def _choose(self, title: str, detail: str, buttons: list[str], cb) -> None:
            if hasattr(Gtk, "AlertDialog"):
                d = Gtk.AlertDialog()
                d.set_message(title)
                if detail:
                    d.set_detail(detail)
                d.set_buttons(buttons)
                d.set_cancel_button(0)
                d.set_default_button(0)
                d.set_modal(True)

                def _done(dlg, res):
                    try:
                        idx = dlg.choose_finish(res)
                    except GLib.Error:
                        idx = 0
                    if idx > 0:
                        cb(idx)

                d.choose(self, None, _done)
            else:  # pragma: no cover
                cb(1)

        # ---------- 按钮动作 ----------
        def on_install(self, *_):
            self._run(["install"], "正在同步全部记忆并启动防回滚守护…", self._after_install)

        def _after_install(self, out: str, code: int) -> None:
            if code == 0:
                self._choose(
                    "已启用 ✓",
                    "全部记忆已写入，防回滚守护已启动。\n\n现在需要重启 WorkBuddy 才能读到新记忆。",
                    ["稍后手动重启", "立即重启 WorkBuddy"],
                    lambda idx: self._do_restart() if idx == 1 else None,
                )
            else:
                self._alert("启用失败", (out or "未知错误")[-900:])

        def on_sync(self, *_):
            self._run(["import-memory"], "正在同步全部记忆（记忆包 → WorkBuddy 记忆）…", self._after_sync)

        def _after_sync(self, out: str, code: int) -> None:
            if code == 0:
                self._choose(
                    "全部记忆已同步 ✓",
                    "云记忆档案、根/用户级 MEMORY.md、工作区记忆、完整记忆全文与记忆技能都已写入，防回滚守护已启动。\n\n需要重启 WorkBuddy 才能读到新记忆。",
                    ["稍后手动重启", "立即重启 WorkBuddy"],
                    lambda idx: self._do_restart() if idx == 1 else None,
                )
            else:
                self._alert("同步失败", (out or "未知错误")[-900:])

        def on_verify(self, *_):
            self._run(["verify"], "正在校验…", self._after_verify)

        def _after_verify(self, out: str, code: int) -> None:
            lt = latest_injection(self.info.get("configDir", ""))
            extra = ""
            if lt:
                extra = "\n--- 最近注入日志 ---\n" + lt["raw"]
            else:
                extra = "\n--- 最近注入日志 ---\n（暂无：重启 WorkBuddy 后在对话里发一句话再点验证）"
            self._append_log(extra.strip())
            ok = code == 0
            self._alert("验证通过 ✓" if ok else "验证有未通过项 ✗",
                        ("记忆档案、MEMORY.md、工作区记忆、完整记忆库、技能与记忆开关全部通过校验。" if ok
                         else "见下方日志的 FAIL 项，可再点「一键启用」自动同步/修复。")
                        + ("\n\n日志显示最近一次注入成功（" + lt["time"] + "）。" if lt and lt["kind"] == "success" else ""))

        def _do_restart(self):
            if self.busy:
                return
            self._set_busy(True, "正在重启 WorkBuddy…")

            def worker():
                try:
                    msg = restart_workbuddy()
                except Exception as e:  # pragma: no cover
                    msg = f"重启失败：{e}"
                GLib.idle_add(self._after_restart, msg)

            threading.Thread(target=worker, daemon=True).start()

        def on_restart(self, *_):
            if self.busy:
                return
            self._choose("重启 WorkBuddy", "WorkBuddy 会短暂关闭再自动打开。\n如果正在输入内容，请先取消。",
                         ["取消", "立即重启"], lambda idx: self._do_restart() if idx == 1 else None)

        def _after_restart(self, msg: str) -> bool:
            self._set_busy(False)
            self._append_log(msg)
            self.refresh()
            self._alert("已重启 WorkBuddy", msg + "\n\n打开对话发一句「ZERO-X」或「自检」：\n看到握手回复就说明已经生效。")
            GLib.timeout_add(3500, self._refresh_idle)
            return False

        def _refresh_idle(self) -> bool:
            self.refresh()
            return False

        def on_restore(self, *_):
            if self.busy:
                return
            self._choose(
                "还原 / 卸载",
                "· 仅停用：把记忆还原为原始内容、停止守护，桌面图标保留，之后还能再一键启用。\n"
                "· 彻底卸载：在停用的基础上删除桌面图标、命令和程序文件。",
                ["取消", "仅停用（还原记忆）", "彻底卸载"],
                self._after_restore_choice,
            )

        def _after_restore_choice(self, idx: int) -> None:
            if idx == 1:
                self._run(["restore-memory"], "正在还原记忆并停止守护…", self._after_disable)
            elif idx == 2:
                self._run(["uninstall"], "正在还原并彻底卸载…", self._after_purge)

        def _after_disable(self, out: str, code: int) -> None:
            self._alert("已停用", "记忆已还原、防回滚守护已停止。\n桌面图标保留，想再用时点「一键启用」即可。")

        def _after_purge(self, out: str, code: int) -> None:
            removed = []
            try:
                removed = zerox.remove_launchers()
            except Exception:
                pass
            link = Path.home() / ".local" / "bin" / "zerox"
            try:
                if link.is_symlink() or link.exists():
                    link.unlink()
            except OSError:
                pass
            shutil.rmtree(Path.home() / ".local" / "state" / "zero-x", ignore_errors=True)
            inst = (Path.home() / ".local" / "share" / "zero-x").resolve()
            here = ROOT.resolve()
            if here == inst:
                shutil.rmtree(inst, ignore_errors=True)
            self._set_busy(False)
            self.refresh()
            self._alert("已彻底卸载", "记忆与开关已还原，守护已停止，桌面图标与命令已删除。\n\nZERO-X 已卸载，窗口即将关闭。")
            GLib.timeout_add(1600, self._quit)

        def _quit(self) -> bool:
            app = self.get_application()
            if app is not None:
                app.quit()
            return False

    class ZeroxApp(Gtk.Application):
        def __init__(self):
            super().__init__(application_id="io.github.zeroxlinux.Zerox", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
            self.window: ZeroxWindow | None = None

        def do_activate(self) -> None:
            _load_css()
            if self.window is None:
                self.window = ZeroxWindow(self)
            self.window.present()

    app = ZeroxApp()
    return int(app.run([sys.argv[0]]))


def main() -> int:
    if "--zenity" in sys.argv[1:]:
        return zenity_main()
    try:
        return gtk_main()
    except Exception as e:
        if "--debug" in sys.argv[1:]:
            raise
        sys.stderr.write(f"[zerox-gui] GTK 界面不可用（{e}），改用 zenity\n")
        return zenity_main()


if __name__ == "__main__":
    sys.exit(main())
