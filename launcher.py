# -*- coding: utf-8 -*-
"""克鲁赛德战记「疯狂万神殿」自动脚本 —— 图形界面启动器。

双击 exe 打开窗口：
  - 「运行情况」：状态点、层数、硬币、buff/debuff、最近日志
  - 「运行」：启动脚本；暂停中再点一次 = 继续
  - 「暂停」：让脚本在当前动作结束后的安全检查点停下

同一个 exe 带 --worker 参数时运行脚本本体（GUI 内部用）。
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

# ---------------------------------------------------------------- paths
def _base_dir() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = _base_dir()
WORKER_FLAG = '--worker'
PAUSE_FILE = BASE / 'PAUSE'
STOP_FILE = BASE / 'STOP'
STATUS_FILE = BASE / 'status.json'
LOGS_DIR = BASE / 'logs'
UI_STATE_FILE = BASE / 'ui_state.json'
MUTEX_NAME = 'CQPantheonBot-GUI-v1'

# ---------------------------------------------------------------- colors
BG = '#f5f8fe'
CARD = '#ffffff'
BORDER = '#e3e9f6'
BLUE = '#3b6ef0'
BLUE_HOVER = '#5680f5'
BLUE_DARK = '#2f5fd8'
INK = '#151c2e'
SOFT = '#3b4763'
MUTED = '#8a93a8'
FAINT = '#aab3c6'
GREEN = '#2f9e63'
RED = '#e26058'
AMBER = '#d98c1f'

APP_TITLE = '克鲁赛德万神殿脚本'


def _app_version() -> str:
    for p in (Path(getattr(sys, '_MEIPASS', BASE)) / 'version.txt', BASE / 'version.txt'):
        try:
            t = p.read_text(encoding='utf-8').strip()
            if t:
                return t
        except OSError:
            continue
    return ''


APP_VERSION = _app_version()

# ---------------------------------------------------------------- single instance
_MUTEX_HANDLE = None


def _acquire_single_instance():
    """Create the GUI mutex.  Returns False if another window is already open."""
    global _MUTEX_HANDLE
    try:
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            return True                     # cannot create -> do not block startup
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle              # keep it alive for the process lifetime
        return True
    except Exception:  # noqa: BLE001
        return True


def _focus_existing_window() -> bool:
    """Bring the already-open launcher window to the foreground."""
    try:
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lparam):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value.startswith(APP_TITLE):
                found.append(hwnd)
            return True

        user32.EnumWindows(_cb, 0)
        if found:
            user32.ShowWindow(found[0], 9)   # SW_RESTORE
            user32.SetForegroundWindow(found[0])
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


# ---------------------------------------------------------------- helpers
def _read_ui_state() -> dict:
    """Last window position / size (ui_state.json next to the exe)."""
    try:
        d = json.loads(UI_STATE_FILE.read_text(encoding='utf-8-sig'))
        if isinstance(d, dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {}


def _write_ui_state(data: dict) -> None:
    try:
        tmp = UI_STATE_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, UI_STATE_FILE)
    except OSError:
        pass


def _read_status() -> dict:
    try:
        return json.loads(STATUS_FILE.read_text(encoding='utf-8-sig'))
    except Exception:  # noqa: BLE001
        return {}


def _pid_alive(pid) -> bool:
    """True if the given Windows pid is still running."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259              # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return False


def _icon_file():
    """Path to app.ico (bundled with the exe or next to the script)."""
    for p in (Path(getattr(sys, '_MEIPASS', BASE)) / 'app.ico', BASE / 'app.ico'):
        try:
            if p.is_file():
                return p
        except OSError:
            pass
    return None


def _icon_png():
    """Path to the PNG icon (used via wm iconphoto — the only way the
    Windows 11 taskbar button picks up the custom icon for Tk windows)."""
    for p in (Path(getattr(sys, '_MEIPASS', BASE)) / 'icon_src.png',
              BASE / 'icon_src.png'):
        try:
            if p.is_file():
                return p
        except OSError:
            pass
    return None


def _tail_log_lines(n: int = 5) -> list[str]:
    status = _read_status()
    path = None
    lf = status.get('log_file')
    if lf and Path(lf).is_file():
        path = Path(lf)
    if path is None and LOGS_DIR.is_dir():
        logs = sorted(LOGS_DIR.glob('bot_*.log'), key=lambda p: p.stat().st_mtime)
        if logs:
            path = logs[-1]
    if path is None:
        return []
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            lines = [ln.rstrip('\n') for ln in f]
    except OSError:
        return []
    # 只显示信息量高的行（STATE/CHOICE/FLOOR/ERROR/WARN 等），
    # 排除心跳刷屏
    picked = [ln for ln in lines[-2000:] if 'heartbeat:' not in ln]
    return picked[-n:]


_STATE_CN = {
    'popup': '选 buff', 'summary': '结算画面', 'select': '选人界面',
    'main': '活动主界面', 'town': '城镇', 'battle': '战斗中',
    'pause': '暂停菜单', 'fail': '失败结算', 'final_clear': '通关结算',
    'revive': '勇士复活对话框', 'spinner': '加载转圈', 'restarting': '重启游戏',
}


def _friendly_line(line: str):
    """Translate one bot log line into a short Chinese message (None = skip)."""
    m = re.match(r'^\d\d:\d\d:\d\d\s+(\w+)\s+(.*)$', line)
    if not m:
        return None
    lvl, msg = m.group(1), m.group(2)
    if lvl == 'DEBUG':
        return None
    mm = re.search(r'STATE \S+ -> (\S+)\s+floor=(\d+)', msg)
    if mm:
        st, fl = mm.group(1), int(mm.group(2))
        if st == 'battle':
            return f'开始战斗（第 {fl} 层）'
        if st == 'popup':
            return f'选 buff / debuff（第 {fl} 层）'
        if st == 'summary':
            return None          # 紧接着会有「第 N 层通关，+X 金币」
        if st == 'fail':
            return '这一局失败了（GAME OVER）'
        if st == 'final_clear':
            return '通关成功！20 层全部打完'
        if st == 'town':
            return '回到城镇'
        if st == 'main':
            return '进入活动主界面'
        if st == 'select':
            return '进入选人界面'
        if st == 'revive':
            return '出现「勇士复活」对话框'
        if st == 'spinner':
            return '卡在加载转圈…'
        if st == 'signin':
            return '进了「签到奖励」页面 → 点 X 关掉'
        if st == 'title':
            return '游戏标题页（TAP TO START）→ 点一下进入'
        return None
    if 'PAUSE file present' in msg:
        return '已暂停（点「继续」可恢复）'
    if 'CHOICE ' in msg:
        mm = re.search(r'CHOICE (buff|debuff).*-> pick \d+ = (.+)$', msg)
        if mm:
            what = 'buff' if mm.group(1) == 'buff' else 'debuff'
            return f'选了 {what}：{mm.group(2).strip()}'
    if msg.startswith('FLOOR ') and 'CLEARED' in msg:
        mm = re.search(r'FLOOR (\d+) CLEARED.*?\+(\d+)', msg)
        if mm:
            return f'第 {mm.group(1)} 层通关，+{mm.group(2)} 金币'
    if msg.startswith('battle finished'):
        mm = re.search(r'after ([\d.]+)s', msg)
        if mm:
            return f'战斗结束（用时 {float(mm.group(1)):.0f} 秒）'
    if 'starting a new run' in msg:
        return '在活动主界面点「从头开始」'
    if 'selecting team' in msg:
        return '选人：美狄亚 → 艾丽丝 → 亚历山大'
    if 'team ready' in msg:
        return '队伍已选好，点「开始」'
    if 'unfinished run detected' in msg or 'clicking 继续挑战' in msg:
        return '有未完成的局 → 点「继续挑战」'
    if msg.startswith('resumed from previous status.json'):
        mm = re.search(r'floor=(\d+)', msg)
        return f'断点恢复：第 {mm.group(1)} 层' if mm else '断点恢复上次进度'
    if 'black screen' in msg:
        return '画面变黑了 → 自动唤醒屏幕'
    if 'auto-recover #' in msg:
        return '出错卡住了 → 自动重启游戏并继续'
    if 'auto-recover: giving up' in msg:
        return '自动恢复 5 次都失败 → 已停止'
    if 'floor calibrated from the game screen' in msg:
        mm = re.search(r'screen: (\d+) -> (\d+)', msg)
        if mm:
            return f'层数按画面校正：第 {mm.group(1)} 层 → 第 {mm.group(2)} 层'
        return '层数已按画面校正'
    if 'floor label OCR read' in msg:
        mm = re.search(r'read (\d+) but the counted floor is (\d+)', msg)
        if mm:
            return f'层数 OCR 读出 {mm.group(1)}（计数第 {mm.group(2)} 层）→ 下一帧再确认'
        return '层数 OCR 读数和计数不符 → 下一帧再确认'
    if 'splash TAP TO START' in msg:
        return 'TAP TO START 过场 → 点一下继续'
    if 'stuck on TAP TO START splash' in msg:
        return '过场画面卡住了（已停止）'
    if 'screen recovered after wake' in msg:
        return '画面恢复'
    if 'spinner stuck' in msg or 'force-restarted' in msg:
        return '卡在加载转圈 → 强退并重启游戏'
    if 'revive dialog' in msg:
        return '点了「勇士复活」的确认'
    if 'revive mark' in msg:
        return '发现阵亡勇士 → 点复活标记'
    if 'battle on floor' in msg and 'stuck' in msg:
        return '战斗卡住了 → 尝试退出'
    if 'stuck battle exited' in msg:
        return '已退出卡住的战斗'
    return None


def _friendly_log(n: int = 5) -> list[str]:
    """Last n human-readable Chinese activity lines from the log file."""
    raw = _tail_log_lines(600)
    out: list[str] = []
    for ln in raw:
        s = _friendly_line(ln)
        if not s:
            continue
        if out and out[-1] == s:
            continue          # 折叠连续重复（PAUSE 刷屏等）
        out.append(s)
    return out[-n:]


# ---------------------------------------------------------------- GUI
class LauncherApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.proc: subprocess.Popen | None = None
        root.title((APP_TITLE + ' ' + APP_VERSION).strip())
        root.configure(bg=BG)
        self._geom_save_job = None
        self._restore_geometry(root)
        root.minsize(500, 560)
        root.bind('<Configure>', self._on_configure)
        png = _icon_png()
        if png:
            try:
                # Win11: wm iconphoto is what actually sets BOTH the title-bar
                # and the taskbar icon for Tk windows (iconbitmap/WM_SETICON
                # leave the taskbar on the default Tk feather; and mixing
                # iconbitmap with iconphoto breaks it again).
                self._icon_photo = tk.PhotoImage(file=str(png))
                root.iconphoto(True, self._icon_photo)
            except Exception:  # noqa: BLE001
                pass

        # ---------------- header
        head = tk.Frame(root, bg=BG)
        head.pack(fill='x', padx=18, pady=(14, 6))
        tk.Label(head, text=APP_TITLE, bg=BG, fg=INK,
                 font=('Microsoft YaHei UI', 15, 'bold')).pack(side='left')
        tk.Label(head, text=APP_VERSION, bg=BG, fg=FAINT,
                 font=('Microsoft YaHei UI', 10)).pack(side='left', padx=(8, 0), pady=(5, 0))

        # ---------------- 运行情况卡片（无边框白卡片，浅蓝底区分）
        card = tk.Frame(root, bg=CARD)
        card.pack(fill='both', expand=True, padx=18, pady=6)

        tk.Label(card, text='运行情况', bg=CARD, fg=MUTED,
                 font=('Microsoft YaHei UI', 10)).pack(anchor='w', padx=14, pady=(10, 0))

        # 状态行（圆点 + 文本）
        st_row = tk.Frame(card, bg=CARD)
        st_row.pack(fill='x', padx=14, pady=(6, 0))
        self.dot = tk.Canvas(st_row, width=14, height=14, bg=CARD,
                             highlightthickness=0, bd=0)
        self.dot.pack(side='left')
        self.dot_id = self.dot.create_oval(2, 2, 12, 12, fill=FAINT, outline='')
        self.st_label = tk.Label(st_row, text='未运行', bg=CARD, fg=INK,
                                 font=('Microsoft YaHei UI', 13, 'bold'))
        self.st_label.pack(side='left', padx=(6, 0))

        self.stat_label = tk.Label(card, text='', bg=CARD, fg=SOFT,
                                   font=('Microsoft YaHei UI', 10), anchor='w',
                                   justify='left')
        self.stat_label.pack(fill='x', padx=14, pady=(6, 0))

        self.buff_label = tk.Label(card, text='', bg=CARD, fg=SOFT, anchor='w',
                                   justify='left', wraplength=480,
                                   font=('Microsoft YaHei UI', 9))
        self.buff_label.pack(fill='x', padx=14, pady=(2, 0))

        self.debuff_label = tk.Label(card, text='', bg=CARD, fg=SOFT, anchor='w',
                                     justify='left', wraplength=480,
                                     font=('Microsoft YaHei UI', 9))
        self.debuff_label.pack(fill='x', padx=14, pady=(0, 2))

        # 最近动态（中文）
        tk.Label(card, text='最近动态', bg=CARD, fg=MUTED,
                 font=('Microsoft YaHei UI', 10)).pack(anchor='w', padx=14, pady=(8, 0))
        self.log_box = tk.Text(card, height=7, bg='#f7faff', fg=SOFT,
                               font=('Microsoft YaHei UI', 9), relief='flat', bd=0,
                               highlightthickness=0, state='disabled', wrap='word')
        self.log_box.pack(fill='both', expand=True, padx=14, pady=(4, 12))

        # ---------------- 按钮行
        btns = tk.Frame(root, bg=BG)
        btns.pack(fill='x', padx=18, pady=(4, 6))

        self.run_btn = tk.Button(btns, text='▶  运行', command=self.on_run,
                                 bg=BLUE, fg='white', activebackground=BLUE_DARK,
                                 activeforeground='white', relief='flat', bd=0,
                                 font=('Microsoft YaHei UI', 12, 'bold'),
                                 cursor='hand2', padx=24, pady=9)
        self.run_btn.pack(side='left', expand=True, fill='x', padx=(0, 5))
        self.run_btn.bind('<Enter>', lambda e: self._hover(self.run_btn, BLUE_HOVER))
        self.run_btn.bind('<Leave>', lambda e: self._hover(self.run_btn, BLUE))

        self.pause_btn = tk.Button(btns, text='⏸  暂停', command=self.on_pause,
                                   bg=CARD, fg=SOFT, activebackground=BORDER,
                                   activeforeground=INK, relief='flat', bd=0,
                                   highlightbackground=BORDER, highlightthickness=1,
                                   font=('Microsoft YaHei UI', 12, 'bold'),
                                   cursor='hand2', padx=24, pady=9)
        self.pause_btn.pack(side='left', expand=True, fill='x', padx=(5, 0))

        # ---------------- 刷新 buff/debuff（从游戏「状态窗口」读取）
        refresh_row = tk.Frame(root, bg=BG)
        refresh_row.pack(fill='x', padx=18, pady=(0, 4))
        self.refresh_btn = tk.Button(
            refresh_row, text='↻  刷新 buff / debuff（从游戏「状态窗口」读取）',
            command=self.on_refresh, bg=CARD, fg=SOFT, activebackground=BORDER,
            activeforeground=INK, relief='flat', bd=0, highlightbackground=BORDER,
            highlightthickness=1, font=('Microsoft YaHei UI', 10),
            cursor='hand2', padx=10, pady=6)
        self.refresh_btn.pack(fill='x')

        # ---------------- 每局最多刷新次数（积分换算显示）
        # 刷新成本累进：第 1 次 1 分、第 2 次 2 分、第 3 次 3 分 …（整局累计）
        opts = tk.Frame(root, bg=BG)
        opts.pack(fill='x', padx=18, pady=(0, 4))
        tk.Label(opts, text='每局最多刷新 buff：', bg=BG, fg=SOFT,
                 font=('Microsoft YaHei UI', 10)).pack(side='left')
        self.reroll_var = tk.StringVar(value='3')
        self.reroll_entry = tk.Entry(opts, textvariable=self.reroll_var, width=4,
                                     relief='flat', highlightbackground=BORDER,
                                     highlightthickness=1,
                                     font=('Microsoft YaHei UI', 10), justify='center')
        self.reroll_entry.pack(side='left', padx=(2, 4))
        tk.Label(opts, text='次', bg=BG, fg=SOFT,
                 font=('Microsoft YaHei UI', 10)).pack(side='left')
        self.reroll_hint = tk.Label(opts, text='= 6 积分', bg=BG, fg=INK,
                                   font=('Microsoft YaHei UI', 9, 'bold'))
        self.reroll_hint.pack(side='left', padx=(4, 4))
        tk.Label(opts, text='（第1次1、第2次2、第3次3…累加；0=不刷新）',
                 bg=BG, fg=MUTED, font=('Microsoft YaHei UI', 9)).pack(side='left')

        # ---------------- footer
        self.foot = tk.Label(root, text='', bg=BG, fg=FAINT, anchor='w',
                             font=('Microsoft YaHei UI', 9))
        self.foot.pack(fill='x', padx=18, pady=(0, 10))

        root.protocol('WM_DELETE_WINDOW', self.on_close)
        self._last_log_sig = None
        self._last_state_sig = None
        self._tick()

    # ------------------------------------------------------------ UI helpers
    @staticmethod
    def _hover(btn: tk.Button, color: str) -> None:
        btn.configure(bg=color)

    def _set_dot(self, color: str) -> None:
        self.dot.itemconfigure(self.dot_id, fill=color)

    # ------------------------------------------------------------ state
    def _worker_alive(self, status: dict | None = None) -> bool:
        """We consider the bot running if our spawned proc is alive, or the
        pid recorded in status.json (a worker started by a previous GUI)
        is still alive."""
        if self.proc is not None and self.proc.poll() is None:
            return True
        if status is None:
            status = _read_status()
        st = str(status.get('state', ''))
        if st in ('', 'stopped', 'error', 'fatal'):
            return False
        return _pid_alive(status.get('pid'))

    def _refresh(self) -> None:
        status = _read_status()
        alive = self._worker_alive(status)
        paused = PAUSE_FILE.exists()

        # 状态点 + 文本
        if alive and paused:
            dot, txt, col = AMBER, '已暂停', AMBER
        elif alive:
            dot, txt, col = GREEN, '运行中', INK
        else:
            dot, txt, col = FAINT, '未运行', MUTED
        self._set_dot(dot)
        self.st_label.configure(text=txt, fg=col)

        # 统计行
        if status:
            floor = status.get('floor', '?')
            tokens = status.get('run_tokens', 0)
            tot = status.get('total_tokens_all_runs', 0)
            rr = status.get('rerolls_used', 0)
            mx = status.get('max_rerolls', 12)
            self.stat_label.configure(
                text=f'第 {floor} 层   ·   本局硬币 {tokens}   ·   刷新 {rr}/{mx}   ·   累计 {tot}')
            self._set_levels(status.get('buffs') or {}, status.get('debuffs') or {})
        else:
            self.stat_label.configure(text='尚未运行过（点下方「运行」开始）')
            self.buff_label.configure(text='')
            self.debuff_label.configure(text='')

        # 日志尾部
        lines = _friendly_log(5)
        sig = tuple(lines)
        if sig != self._last_log_sig:
            self._last_log_sig = sig
            self.log_box.configure(state='normal')
            self.log_box.delete('1.0', 'end')
            self.log_box.insert('end', '\n'.join(lines) if lines else '（暂无动态）')
            self.log_box.see('end')
            self.log_box.configure(state='disabled')

        # 按钮状态
        if alive and paused:
            self.run_btn.configure(text='▶  继续')
        else:
            self.run_btn.configure(text='▶  运行')
        if not alive:
            self.pause_btn.configure(state='disabled', fg=FAINT)
        else:
            self.pause_btn.configure(state='normal', fg=SOFT)

        lf = status.get('log_file') or ''
        self.foot.configure(text=('日志：' + (Path(lf).name if lf else 'logs/'))
                            if lf else '日志：logs/')
        try:
            self.reroll_hint.configure(
                text='= %d 积分' % self._points_for_rerolls(self._reroll_count()))
        except Exception:  # noqa: BLE001
            pass

    def _set_levels(self, buffs: dict, debuffs: dict) -> None:
        try:
            import buffdata
        except Exception:  # noqa: BLE001
            buffdata = None
        names = []
        for k, v in buffs.items():
            nm = buffdata.BY_ID[k]['name'] if (buffdata and k in buffdata.BY_ID) else k
            names.append(f'{nm} Lv{v}')
        if names:
            self.buff_label.configure(text='buff：' + '、'.join(names))
        else:
            self.buff_label.configure(text='buff：—')
        names = []
        for k, v in debuffs.items():
            nm = buffdata.BY_ID[k]['name'] if (buffdata and k in buffdata.BY_ID) else k
            names.append(f'{nm} Lv{v}')
        if names:
            self.debuff_label.configure(text='debuff：' + '、'.join(names))
        else:
            self.debuff_label.configure(text='debuff：—')

    # ------------------------------------------------------------ actions
    def _reroll_count(self) -> int:
        """Max buff rerolls per run (0 = no rerolls)."""
        try:
            n = int(str(self.reroll_var.get()).strip())
        except Exception:  # noqa: BLE001
            n = 3
        return max(0, min(99, n))

    @staticmethod
    def _points_for_rerolls(count: int) -> int:
        """Cumulative event-point cost: 1st=1, 2nd=2, ... k-th=k."""
        return count * (count + 1) // 2

    def on_run(self) -> None:
        status = _read_status()
        alive = self._worker_alive(status)
        if alive:
            if PAUSE_FILE.exists():
                try:
                    PAUSE_FILE.unlink()
                except OSError:
                    pass
            self._refresh()
            return
        for f in (PAUSE_FILE, STOP_FILE):
            try:
                f.unlink()
            except OSError:
                pass
        max_rr = self._reroll_count()
        gui_pid = str(os.getpid())
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable, WORKER_FLAG, '--auto-start',
                   '--max-rerolls', str(max_rr), '--gui-pid', gui_pid]
        else:
            cmd = [sys.executable, str(Path(__file__).resolve()), WORKER_FLAG,
                   '--auto-start', '--max-rerolls', str(max_rr), '--gui-pid', gui_pid]
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        try:
            self.proc = subprocess.Popen(cmd, cwd=str(BASE), creationflags=flags,
                                         stdin=subprocess.DEVNULL)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f'启动失败：{e}')
            return
        self._refresh()

    def on_pause(self) -> None:
        if not self._worker_alive():
            return
        try:
            PAUSE_FILE.touch()
        except OSError:
            pass
        self._refresh()

    def on_refresh(self) -> None:
        """Refresh buff/debuff from the in-game 状态窗口 (requires the bot stopped)."""
        if self._worker_alive():
            messagebox.showinfo(APP_TITLE,
                                '脚本正在运行中。\n请先「暂停」或停止脚本，再刷新 buff/debuff。')
            return
        sp = getattr(self, '_sync_proc', None)
        if sp is not None and sp.poll() is None:
            return
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable, WORKER_FLAG, '--sync-status']
        else:
            cmd = [sys.executable, str(Path(__file__).resolve()),
                   WORKER_FLAG, '--sync-status']
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        try:
            self._sync_proc = subprocess.Popen(cmd, cwd=str(BASE), creationflags=flags,
                                               stdin=subprocess.DEVNULL)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f'启动失败：{e}')
            return
        self.refresh_btn.configure(state='disabled')

    # ------------------------------------------------------------ 窗口位置记忆
    def _restore_geometry(self, root: tk.Tk) -> None:
        """Reopen the window where the user left it last time."""
        st = _read_ui_state()
        try:
            w = max(500, int(st.get('w') or 560))
            h = max(560, int(st.get('h') or 600))
            x = st.get('x')
            y = st.get('y')
            x = int(x) if x is not None else None
            y = int(y) if y is not None else None
        except (TypeError, ValueError):
            w, h, x, y = 560, 600, None, None
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        # 位置必须在可见屏幕内（避免拔掉副屏后窗口跑出屏幕）
        if (x is not None and y is not None
                and 0 <= x <= sw - 120 and 0 <= y <= sh - 80):
            root.geometry(f'{w}x{h}+{x}+{y}')
        else:
            root.geometry(f'{w}x{h}')

    def _on_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        if self._geom_save_job is not None:
            try:
                self.root.after_cancel(self._geom_save_job)
            except Exception:  # noqa: BLE001
                pass
        self._geom_save_job = self.root.after(500, self._save_geometry)

    def _save_geometry(self) -> None:
        self._geom_save_job = None
        try:
            if self.root.state() == 'iconic':
                return                       # 最小化时坐标无意义
            x, y = self.root.winfo_x(), self.root.winfo_y()
            w, h = self.root.winfo_width(), self.root.winfo_height()
        except Exception:  # noqa: BLE001
            return
        if w < 100 or h < 100:
            return
        _write_ui_state({'x': x, 'y': y, 'w': w, 'h': h})

    def on_close(self) -> None:
        self._save_geometry()
        if self._worker_alive():
            ok = messagebox.askokcancel(
                APP_TITLE,
                '脚本正在运行，关闭窗口将停止脚本。\n确定退出吗？')
            if not ok:
                return
            try:
                STOP_FILE.touch()
            except OSError:
                pass
            # 等它在安全检查点自己停下，最多 2 秒；否则强制结束（包括外部启动的 worker）
            deadline = time.time() + 2.0
            while time.time() < deadline and self._worker_alive():
                try:
                    self.root.update()
                except tk.TclError:
                    break
                time.sleep(0.05)
            if self._worker_alive():
                if self.proc is not None and self.proc.poll() is None:
                    self.proc.terminate()
                pid = _read_status().get('pid')
                if pid and _pid_alive(pid):
                    try:
                        subprocess.run(
                            ['taskkill', '/F', '/PID', str(pid)],
                            capture_output=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    except Exception:  # noqa: BLE001
                        pass
            for f in (PAUSE_FILE, STOP_FILE):
                try:
                    f.unlink()
                except OSError:
                    pass
        self.root.destroy()

    # ------------------------------------------------------------ loop
    def _tick(self) -> None:
        sp = getattr(self, '_sync_proc', None)
        if sp is not None and sp.poll() is not None:
            rc = sp.returncode
            self._sync_proc = None
            self.refresh_btn.configure(state='normal')
            if rc:
                messagebox.showwarning(
                    APP_TITLE,
                    '刷新失败：请确认游戏停在「疯狂万神殿」活动主界面'
                    '（能看到「状态窗口」按钮的画面），然后重试。')
        try:
            self._refresh()
        except Exception:  # noqa: BLE001
            pass
        self.root.after(600, self._tick)


# ---------------------------------------------------------------- worker
def run_worker(argv: list[str]) -> int:
    """Body of the bot when invoked through the exe (--worker mode)."""
    rest = [a for a in argv if a != WORKER_FLAG]
    sys.argv = [sys.argv[0]] + rest
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w', encoding='utf-8')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w', encoding='utf-8')
    import bot
    return bot.main()


def main() -> int:
    if WORKER_FLAG in sys.argv[1:]:
        return run_worker(sys.argv[1:])
    if not _acquire_single_instance():
        # 已经开着窗口了：把它提到前台，本次启动直接退出
        if not _focus_existing_window():
            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo(APP_TITLE, '程序已经在运行了，请切换到已打开的窗口。')
            root.destroy()
        return 0
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    root = tk.Tk()
    LauncherApp(root)
    root.mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main())
