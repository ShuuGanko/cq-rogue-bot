#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Auto-farm bot for the Crusaders Quest "Crazy Pantheon" roguelike event.

It drives an LDPlayer Android instance through ADB (screenshots + touch input),
using numpy template matching for screen-state recognition and Windows OCR +
keyword rules for the buff/debuff choices.  It is intentionally conservative:
when it sees something it does not understand it saves a screenshot and stops
instead of randomly clicking.
"""
import argparse
import glob
import io
import json
import logging
import math
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from PIL import Image
import numpy as np

def _app_dir():
    """Writable app directory: exe folder when frozen, else the script folder."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


# HERE: writable dir (logs / status.json / PAUSE / STOP live here)
# RES : bundled resources (templates / *.ps1) — inside the PyInstaller
#       onefile bundle when frozen.
HERE = _app_dir()
RES = Path(getattr(sys, '_MEIPASS', HERE))
sys.path.insert(0, str(HERE))
from detect import Detector  # noqa: E402
import buffdata  # noqa: E402

_real_sleep = time.sleep

REWARDS = [1, 1, 1, 1, 10, 3, 3, 3, 3, 30, 9, 9, 9, 9, 90, 12, 12, 12, 12, 120]
# Template / coordinate reference frame.  Actual device screenshots of any
# size / aspect ratio are letterboxed onto this frame before analysis and
# tap coordinates are mapped back to the device inside tap()/swipe().
BASE_SIZE = (1280, 720)
DEFAULT_ADB = r'D:\Program Files\leidian\LDPlayer9\adb.exe'
DEFAULT_SERIAL = 'emulator-5554'
# Common emulator adb endpoints tried when `adb devices` is empty.
ADB_CONNECT_PORTS = (16384, 16416, 16448, 7555, 5555)
# Base (gear-off) speed.  Pass --game-speed 3 (or 4) when 变速齿轮 is on.
# All click/detection intervals are divided by this value.
DEFAULT_GAME_SPEED = 1.0
CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0

# fixed geometry of the 1280x720 event UI
TITLE_BOX = (710, 75, 940, 150)
TOP_BOX = (565, 266, 1150, 375)
BOT_BOX = (565, 386, 1150, 498)
START_XY = (1135, 668)
TAB_ALL_XY = (180, 240)
# Event main menu: 继续挑战 (resume an unfinished run) sits below 从头开始.
# Its text is bright white when enabled and dim grey when disabled.
CONTINUE_BOX = (115, 295, 100, 27)      # text area in the 1280x720 base frame
CONTINUE_XY = (180, 308)                 # button centre in the 1280x720 base frame
# STAGE CLEAR summary: a fallen hero shows a glowing cyan wings-cross mark that
# opens the 勇士复活 dialog (revive for event coins).
REVIVE_MARK_BOX = (565, 328, 90, 70)     # mark area in the 1280x720 base frame
REVIVE_MARK_XY = (610, 363)
# 勇士复活 confirmation dialog: cyan 确认 / orange 取消 buttons.
REVIVE_CONFIRM_RECT = (640, 530, 220, 55)
REVIVE_CANCEL_RECT = (400, 530, 170, 55)
# Event main menu 状态窗口 button + the window's close X (1280x720 base frame).
STATUS_WINDOW_XY = (160, 524)
STATUS_CLOSE_XY = (1223, 47)
# Battle screen top-right label "疯狂万神殿-N" — N is the real floor number,
# used to calibrate the bot's own floor counter (works from any floor).
FLOOR_OCR_BOX = (1050, 0, 1250, 54)
# 签到奖励 (每日签到 / 每日三次) event page — its X close button (1280x720 base).
SIGNIN_CLOSE_XY = (1213, 65)
# Windows OCR misreads the pixel-font digits as look-alike glyphs (seen:
# "疯狂万神殿-17" -> "疯狂万神殿以7").  Map them back before parsing.
_OCR_DIGIT_FIX = str.maketrans({
    '以': '1', 'ｌ': '1', 'l': '1', 'I': '1', '|': '1', '!': '1',
    'O': '0', 'o': '0', 'D': '0',
    'З': '3', 'з': '3',
    'S': '5', 's': '5',
    'B': '8', 'b': '8',
    'Z': '2', 'z': '2',
    'g': '9', 'q': '9',
    '了': '7', 'T': '7',
})
# Clickable regions use (x, y, width, height), with (x, y) the top-left.
BLOCK_RECT = (1093, 608, 94, 102)
OPTION_RECTS = ((484, 271, 661, 102), (484, 393, 661, 102))
CONFIRM_RECT = (1020, 547, 143, 56)
NEXT_AREA_RECT = (666, 623, 197, 41)
# In-battle pause button (top-right), pause menu -> 退出 -> 确定 flow used
# when a battle has been stuck for too long.
BATTLE_PAUSE_XY = (1246, 35)
PAUSE_MENU_REGION = (350, 80, 950, 650)
PAUSE_EXIT_RECT = (508, 447, 260, 70)
EXIT_CONFIRM_REGION = (600, 480, 920, 620)
EXIT_CONFIRM_RECT = (653, 513, 210, 68)
# Base (gear-off) seconds; scaled by --game-speed like other game timing.
BATTLE_STUCK_TIMEOUT = 60.0
# Hero cards in the default All-tab / top-of-list view.
HERO_RECTS = (
    ('medea', (1060, 573, 102, 36)),
    ('alice', (792, 444, 84, 72)),
    ('alexander', (255, 456, 80, 68)),
)
BATTLE_START_TAPS = 3
BATTLE_TAPS_PER_BATCH_MEAN = 5.0
# Keep the old averages while making the distributions non-uniform:
#   old tap_blocks: 65% * U(0.02, 0.11) -> mean 0.04225s per gap
#   old batch gap : U(0, 0.09) + 6% * U(0.15, 0.4) -> mean 0.0615s extra
BATTLE_TAP_GAP_ZERO_CHANCE = 0.35
BATTLE_TAP_GAP_MEAN = 0.065
BATTLE_BATCH_EXTRA_MEAN = 0.0615
HUMAN_WAIT_MEAN = 1.025
HUMAN_WAIT_SIGMA = 0.35
ACTIVITY_HALL_XY = (280, 635)
TOWN_EVENT_XY = (1055, 120)
# After choosing a buff/debuff the game plays a fade / buff-fusion animation
# before showing the next popup or the floor summary.  During that fade the
# pause icon is still visible, so the screen can look like a battle screen.
# Do not start tapping until this grace period has elapsed.
POPUP_TRANSITION_GRACE = 12.0


class BotError(RuntimeError):
    pass


def _iter_adb_candidates():
    """Yield likely adb.exe paths (env vars, PATH, MuMu, LDPlayer)."""
    seen = set()

    def emit(path):
        if not path:
            return None
        path = os.path.normpath(path)
        key = path.lower()
        if key in seen or not os.path.isfile(path):
            return None
        seen.add(key)
        return path

    for env in ('ANDROID_HOME', 'ANDROID_SDK_ROOT'):
        root = os.environ.get(env)
        if root:
            p = emit(os.path.join(root, 'platform-tools', 'adb.exe'))
            if p:
                yield p
    p = emit(shutil.which('adb'))
    if p:
        yield p
    patterns = (
        r'Program Files\Netease\MuMu\nx_main\adb.exe',
        r'Program Files\Netease\MuMu\nx_device\*\shell\adb.exe',
        r'Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe',
        r'Program Files\Netease\MuMu Player 12\shell\adb.exe',
        r'Program Files\Netease\MuMuPlayer\shell\adb.exe',
        r'Program Files\leidian\LDPlayer9\adb.exe',
        r'Program Files\leidian\LDPlayer64\adb.exe',
        r'leidian\LDPlayer9\adb.exe',
        r'LDPlayer\LDPlayer9\adb.exe',
    )
    drives = [f'{c}:' for c in 'CDEFGHIJ' if os.path.exists(f'{c}:\\')]
    for drv in drives:
        for pat in patterns:
            for hit in sorted(glob.glob(os.path.join(drv + '\\', pat))):
                p = emit(hit)
                if p:
                    yield p
    p = emit(DEFAULT_ADB)        # legacy hard-coded default, last resort
    if p:
        yield p


def resolve_adb(explicit=None):
    """Return a runnable adb path: explicit wins, otherwise autodetect."""
    if explicit:
        return explicit
    for cand in _iter_adb_candidates():
        try:
            subprocess.run([cand, 'version'], capture_output=True, timeout=10,
                           creationflags=CREATE_NO_WINDOW)
            return cand
        except Exception:  # noqa: BLE001
            continue
    return 'adb'


def _adb_list_devices(adb):
    """Return serials of online devices as reported by `adb devices`."""
    try:
        r = subprocess.run([adb, 'devices'], capture_output=True, timeout=15,
                           creationflags=CREATE_NO_WINDOW)
        out = r.stdout.decode('utf-8', errors='replace')
    except Exception:  # noqa: BLE001
        return []
    devs = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == 'device':
            devs.append(parts[0])
    return devs


def _pid_alive(pid) -> bool:
    """True if the given Windows pid is still running."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        import ctypes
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


def resolve_serial(adb, explicit=None):
    """Return a connected device serial, auto-detected when not given."""
    devs = _adb_list_devices(adb)
    if explicit:
        if explicit in devs:
            return explicit
        if ':' in explicit:          # host:port may just need adb connect
            try:
                subprocess.run([adb, 'connect', explicit], capture_output=True,
                               timeout=15, creationflags=CREATE_NO_WINDOW)
            except Exception:  # noqa: BLE001
                pass
            if explicit in _adb_list_devices(adb):
                return explicit
        return explicit              # let check_adb() report the problem
    if devs:
        for d in devs:
            if d.startswith('emulator-'):
                return d
        return devs[0]
    for port in ADB_CONNECT_PORTS:
        try:
            subprocess.run([adb, 'connect', f'127.0.0.1:{port}'],
                           capture_output=True, timeout=15,
                           creationflags=CREATE_NO_WINDOW)
        except Exception:  # noqa: BLE001
            continue
        devs = _adb_list_devices(adb)
        if devs:
            return devs[0]
    return DEFAULT_SERIAL


def normalize_text(s):
    return buffdata.norm(s)


class Bot:
    def __init__(self, args):
        self.args = args
        # When the game runs at Nx (变速齿轮), all of our click/detection
        # intervals are divided by N.  Safety timeouts stay in real seconds.
        self.time_scale = 1.0 / max(0.1, float(args.game_speed))
        self.base = HERE
        self.res = RES
        self.tdir = self.res / 'templates'
        self.logs_dir = self.base / 'logs'
        self.decisions_dir = self.logs_dir / 'decisions'
        self.error_dir = self.logs_dir / 'errors'
        self.tmp_dir = self.logs_dir / 'tmp'
        for d in (self.logs_dir, self.decisions_dir, self.error_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        # Raw device screenshot -> 1280x720 base frame mapping, detected on
        # the first capture: (scale, offset_x, offset_y, fitted_w, fitted_h).
        self._screen_size = None
        self._fit = None
        self.stop_file = self.base / 'STOP'
        self.pause_file = self.base / 'PAUSE'
        self.status_file = self.base / 'status.json'
        self.logger = self._setup_logging()
        self.log_hint = ('' if getattr(args, 'no_log', False)
                         else f'请查看日志 {self.log_file.name}。')
        # Normalise the battle screenshot interval; the user's preferred range
        # is 3-4 seconds, but allow any positive range for faster game speeds.
        a = max(0.5, min(self.args.battle_shot_min, self.args.battle_shot_max))
        b = max(a, max(self.args.battle_shot_min, self.args.battle_shot_max))
        self.args.battle_shot_min, self.args.battle_shot_max = a, b
        self.detector = Detector(str(self.tdir))
        self.buffs = self._parse_levels(args.buffs, 'buff')
        self.debuffs = self._parse_levels(args.debuffs, 'debuff')
        self.floor = args.floor
        self.summary_clicked = False
        self.summary_reward_counted = False
        self.run_tokens = 0
        self.auto_select = args.auto_select
        self.auto_start = args.auto_start
        self.args.max_rerolls = max(0, int(self.args.max_rerolls))
        self.rerolls_used = max(0, int(args.rerolls_used))
        self.ignore_select_until = 0.0
        self.revive_tries = 0
        self._revive_confirm_streak = 0
        self._last_wake_try = 0.0
        self._spinner_since = None
        self._tap_start_try_time = 0.0
        self._victory_confirmed = False
        self.gui_pid = int(getattr(args, 'gui_pid', 0) or 0)
        self.action_cooldown_until = 0.0
        self.popup_transition_until = 0.0
        self.last_popup_sig = None
        self.last_popup_choice = None
        self.last_popup_time = 0.0
        self.same_popup_retries = 0
        self.expected_popup_kind = None
        self.last_state = None
        self.state_enter_time = time.time()
        self.unknown_since = None
        self.started_at = time.time()
        self.last_heartbeat = time.time()
        self.last_summary_click_time = 0.0
        self.select_attempts = 0
        self.main_started = False
        self.fail_exit_clicked = False
        self.fail_click_time = 0.0
        self.need_event_entry = False
        self.town_clicked = False
        self.town_click_time = 0.0
        self.main_clicked = False
        self.main_click_time = 0.0
        self.rng = random.Random()
        self.notify_script = self.res / 'notify_win.ps1'
        self.unknown_notified = False
        self.unknown_foreground_checked = False
        self.unknown_tap_start_checked = False
        self.post_settlement_window_until = 0.0
        self.event_splash_until = 0.0
        self.event_splash_last_click = 0.0
        self.pause_notified = False
        self._splash_last_tap = 0.0
        self._calib_floor_done = None
        self._floor_candidate = None
        self._signin_last_tap = 0.0
        self._battle_loading_since = None
        self._title_last_tap = 0.0
        self._recover_count = 0
        self._fatal_notified = False
        self.last_notify_time = 0.0
        self.run_history = []
        self.running = True
        self.ocr_calls = 0
        self.popup_count = 0
        self.battles = 0
        self.decision_log = []
        self.total_tokens_all_runs = 0
        # Make Ctrl+C / termination reasonably graceful.
        signal.signal(signal.SIGINT, self._signal)
        signal.signal(signal.SIGTERM, self._signal)

    # ------------------------------------------------------------------ setup
    def _setup_logging(self):
        self.log_file = self.logs_dir / f"bot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        logger = logging.getLogger('cqbot')
        logger.handlers.clear()
        logger.propagate = False
        if getattr(self.args, 'no_log', False):
            logger.disabled = True
            return logger
        logger.disabled = False
        logger.setLevel(logging.DEBUG)
        fmt = logging.Formatter('%(asctime)s %(levelname)s %(message)s', '%H:%M:%S')
        fh = logging.FileHandler(self.log_file, encoding='utf-8')
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stdout)
        sh.setLevel(logging.INFO)
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        if not getattr(self.args, 'quiet', True):
            logger.addHandler(sh)
        return logger

    @staticmethod
    def _parse_levels(spec, kind):
        result = {}
        if not spec:
            return result
        for part in spec.split(','):
            part = part.strip()
            if not part:
                continue
            if '=' not in part:
                raise BotError(f'bad {kind} spec: {part!r}')
            k, v = part.split('=', 1)
            k = k.strip()
            v = int(v)
            if not v:
                continue
            entry = buffdata.BY_ID.get(k)
            if entry is None or entry['kind'] != kind:
                raise BotError(f'unknown {kind} id: {k}')
            result[k] = v
        return result

    def _signal(self, signum, frame):
        self.logger.warning('signal %s received; stopping after this step', signum)
        self.running = False

    # ------------------------------------------------------------------- adb
    def _run(self, cmd, timeout=30, binary=False):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                               creationflags=CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise BotError(f'timeout running {cmd[:2]}: {e}') from e
        if binary:
            return r.stdout, r.stderr, r.returncode
        return (r.stdout.decode('utf-8', errors='replace'),
                r.stderr.decode('utf-8', errors='replace'), r.returncode)

    def adb_cmd(self, *args, timeout=30):
        return [self.args.adb, '-s', self.args.serial] + list(args)

    def adb(self, *args, timeout=30):
        out, err, rc = self._run(self.adb_cmd(*args), timeout=timeout)
        if rc != 0:
            raise BotError(f'adb {" ".join(args)} failed rc={rc}: {err.strip()}')
        return out

    def adb_shell(self, command, timeout=30):
        return self.adb('shell', command, timeout=timeout)

    def _human_wait_factor(self):
        """Heavy-tailed multiplier with the same mean as U(0.85, 1.20).

        Uniform waiting is itself a recognisable pattern.  A lognormal
        distribution keeps the same average wait but gives many short and a
        few longer gaps, which looks less mechanical.
        """
        mu = math.log(HUMAN_WAIT_MEAN) - 0.5 * HUMAN_WAIT_SIGMA ** 2
        return self.rng.lognormvariate(mu, HUMAN_WAIT_SIGMA)

    def _rect_point(self, rect):
        """Sample a click point in (x, y, w, h), centered on its midpoint.

        Most samples use a Gaussian around the rectangle's centre with a
        randomly varying spread; a small fraction scatters uniformly over
        the clickable region.  This replaces the old uniform Jitter model.
        """
        x, y, w, h = rect
        cx = x + (w - 1) / 2.0
        cy = y + (h - 1) / 2.0
        if self.args.jitter <= 0:
            return int(round(cx)), int(round(cy))
        if self.rng.random() < 0.12:
            return (int(round(x + self.rng.random() * (w - 1))),
                    int(round(y + self.rng.random() * (h - 1))))
        sx = max(1.0, w * self.rng.uniform(0.08, 0.18))
        sy = max(1.0, h * self.rng.uniform(0.08, 0.18))
        for _ in range(10):
            px = self.rng.gauss(cx, sx)
            py = self.rng.gauss(cy, sy)
            if x <= px <= x + w - 1 and y <= py <= y + h - 1:
                return int(round(px)), int(round(py))
        return int(round(cx)), int(round(cy))

    def tap_rect(self, rect, wait=0.0):
        x, y = self._rect_point(rect)
        self.tap(x, y, wait=wait, radius=0)

    def _dev_xy(self, x, y):
        """Map a 1280x720 base coordinate to a real device coordinate."""
        if self._fit is None:
            return int(round(x)), int(round(y))
        scale, ox, oy, _nw, _nh = self._fit
        w, h = self._screen_size
        dx = (x - ox) / scale
        dy = (y - oy) / scale
        dx = min(max(dx, 0.0), w - 1.0)
        dy = min(max(dy, 0.0), h - 1.0)
        return int(round(dx)), int(round(dy))

    def tap(self, x, y, wait=0.0, radius=None):
        jx, jy = self._jitter_xy(x, y, radius)
        dx, dy = self._dev_xy(jx, jy)
        self.adb_shell(f'input tap {dx} {dy}')
        self.logger.debug('tap %s,%s (jittered %s,%s -> device %s,%s)', x, y, jx, jy, dx, dy)
        if wait:
            self.wait(wait * self._human_wait_factor())

    def swipe(self, x1, y1, x2, y2, ms=350, wait=0.0):
        j = int(self.args.jitter * 2)
        if j > 0:
            x1 += self.rng.randint(-j, j)
            y1 += self.rng.randint(-j, j)
            x2 += self.rng.randint(-j, j)
            y2 += self.rng.randint(-j, j)
        dx1, dy1 = self._dev_xy(x1, y1)
        dx2, dy2 = self._dev_xy(x2, y2)
        self.adb_shell(f'input swipe {dx1} {dy1} {dx2} {dy2} {int(ms)}')
        if wait:
            self.wait(wait * self._human_wait_factor())

    def _jitter_xy(self, x, y, radius):
        if radius is None:
            radius = self.args.jitter
        if radius <= 0:
            return int(round(x)), int(round(y))
        return (int(round(x + self.rng.uniform(-radius, radius))),
                int(round(y + self.rng.uniform(-radius, radius))))

    def notify(self, title, message, seconds=8):
        """Show a Windows taskbar/notification-center warning (non-blocking)."""
        if self.args.no_notify:
            self.logger.info('notification suppressed: %s | %s', title, message)
            return
        now = time.time()
        if now - self.last_notify_time < 8.0:
            self.logger.info('notification cooldown; skipping: %s | %s', title, message)
            return
        self.last_notify_time = now
        try:
            subprocess.Popen(
                ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                 '-File', str(self.notify_script), '-Title', title,
                 '-Message', message, '-Seconds', str(seconds)],
                creationflags=CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.logger.warning('desktop notification sent: %s | %s', title, message)
        except Exception as e:  # noqa: BLE001
            self.logger.error('could not send desktop notification: %s', e)

    def check_adb(self):
        out = self.adb('get-state', timeout=10).strip()
        if out != 'device':
            raise BotError(f'device {self.args.serial} is not ready (get-state={out!r})')
        try:
            self.adb_shell('svc power stayon true', timeout=10)
            self.logger.info('ADB ready on %s', self.args.serial)
        except BotError as e:
            self.logger.warning('could not set stayon: %s', e)
        # MuMu rejects `svc power stayon` (rc=139); use the settings API
        # instead: never turn the screen off + stay awake while charging.
        try:
            self.adb_shell('settings put system screen_off_timeout 2147483647', timeout=10)
            self.adb_shell('settings put global stay_on_while_plugged_in 7', timeout=10)
            self.logger.info('screen-off timeout disabled via settings')
        except BotError as e:
            self.logger.warning('could not apply screen timeout settings: %s', e)

    def _normalize_frame(self, img):
        """Letterbox any device screenshot onto the 1280x720 base frame.

        Everything else in the bot (templates, OCR boxes, tap coordinates)
        works in base coordinates; tap()/swipe() map them back through
        self._fit.  16:9 resolutions scale with no padding at all.
        """
        w, h = img.size
        if self._screen_size != (w, h):
            self._screen_size = (w, h)
            bw, bh = BASE_SIZE
            scale = min(bw / w, bh / h)
            nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
            ox, oy = (bw - nw) // 2, (bh - nh) // 2
            self._fit = (scale, ox, oy, nw, nh)
            self.logger.info(
                'screen %dx%d normalised to %dx%d (scale %.4f, offset %d,%d)',
                w, h, bw, bh, scale, ox, oy)
        scale, ox, oy, nw, nh = self._fit
        if (w, h) == BASE_SIZE:
            return img
        resized = img.resize((nw, nh), Image.LANCZOS)
        if (nw, nh) == BASE_SIZE:
            return resized
        canvas = Image.new('RGB', BASE_SIZE, (0, 0, 0))
        canvas.paste(resized, (ox, oy))
        return canvas

    def capture(self, retries=3):
        last_err = None
        for _ in range(retries):
            try:
                out, err, rc = self._run(
                    self.adb_cmd('exec-out', 'screencap', '-p'), timeout=20, binary=True)
                if rc == 0 and out.startswith(b'\x89PNG'):
                    img = Image.open(io.BytesIO(out)).convert('RGB')
                    return self._normalize_frame(img)
                last_err = f'rc={rc} stderr={err.decode("utf-8", errors="replace")[:200]}'
            except Exception as e:  # noqa: BLE001
                last_err = repr(e)
            self.wait(0.35)
        raise BotError(f'could not capture screenshot: {last_err}')

    # -------------------------------------------------------------- utilities
    def wait(self, seconds):
        """Sleep for `seconds` of base-speed time, scaled for 变速齿轮 speed."""
        _real_sleep(max(0.0, float(seconds)) * self.time_scale)

    def scale(self, seconds):
        """Return a duration in real seconds scaled for the current game speed."""
        return max(0.0, float(seconds)) * self.time_scale

    def _check_control_files(self):
        if self.stop_file.exists():
            self.logger.warning('STOP file found; stopping')
            self.running = False
            return False
        if self.gui_pid and not _pid_alive(self.gui_pid):
            self.logger.warning('GUI process %s is gone; stopping', self.gui_pid)
            self.running = False
            return False
        was_paused = False
        while self.pause_file.exists() and self.running:
            was_paused = True
            if self.stop_file.exists():
                self.running = False
                return False
            self.logger.info('PAUSE file present; waiting...')
            self.wait(1.0)
        if was_paused and self.unknown_since is not None:
            # Do not let unknown-timeout elapse during the pause: restart the
            # unknown clock once (only when we actually were paused — doing
            # this on every loop iteration disabled the timeout entirely).
            self.unknown_since = time.time()
        return self.running

    def _save_frame(self, frame, directory, prefix):
        if getattr(self.args, 'no_log', False) and directory == self.decisions_dir:
            return None
        directory.mkdir(parents=True, exist_ok=True)
        name = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.png"
        path = directory / name
        frame.save(path, 'PNG')
        return path

    def _write_status(self, state, message=''):
        data = {
            'updated_at': datetime.now().isoformat(timespec='seconds'),
            'state': state,
            'floor': self.floor,
            'buffs': self.buffs,
            'debuffs': self.debuffs,
            'run_tokens': self.run_tokens,
            'total_tokens_all_runs': self.total_tokens_all_runs,
            'rerolls_used': self.rerolls_used,
            'max_rerolls': self.args.max_rerolls,
            'game_speed': self.args.game_speed,
            'log_file': str(self.log_file),
            'last_message': message,
            'pid': os.getpid(),
        }
        tmp = self.status_file.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        self._replace_status_file(tmp)

    def _replace_status_file(self, tmp):
        """Atomically swap the tmp file into status.json, tolerating readers.

        The GUI polls status.json every 0.6s; on Windows os.replace() then
        occasionally raises PermissionError (WinError 5).  Retry briefly and
        skip the write instead of crashing if the file stays busy.
        """
        for attempt in range(30):
            try:
                os.replace(tmp, self.status_file)
                return
            except PermissionError:
                time.sleep(0.02 + 0.01 * min(attempt, 10))
            except OSError as e:
                self.logger.warning('could not replace status.json: %s', e)
                return
        self.logger.warning('status.json stayed busy after retries; skipped this write')

    def _describe_levels(self, kind):
        d = self.buffs if kind == 'buff' else self.debuffs
        parts = []
        for ident, lv in d.items():
            entry = buffdata.BY_ID.get(ident)
            parts.append(f"{entry['name'] if entry else ident} Lv{lv}")
        return ', '.join(parts) or '(none)'

    def _log_state_change(self, state, info):
        if state != 'revive':
            self._revive_confirm_streak = 0
        if state != 'spinner':
            self._spinner_since = None
        if state != 'splash':
            self._splash_last_tap = 0.0
        if state != 'signin':
            self._signin_last_tap = 0.0
        if state != 'title':
            self._title_last_tap = 0.0
        if state != 'final_clear':
            self._victory_confirmed = False
        if state != self.last_state:
            now = time.time()
            self.logger.info('STATE %s -> %s  floor=%s  run_tokens=%s  info=%s',
                             self.last_state, state, self.floor, self.run_tokens,
                             {k: info['scores'].get(k) for k in info['scores'] if k in (
                                 'popup_confirm', 'summary_next', 'select_vs', 'main_start', 'battle_pause',
                                 'event_splash', 'signin', 'game_title')})
            self.last_state = state
            self.state_enter_time = now
            self.unknown_since = None if state != 'unknown' else now
            self.unknown_notified = False
            self.unknown_foreground_checked = False
            self.unknown_tap_start_checked = False
            self.pause_notified = False
            if state != 'main':
                self.main_clicked = False
            self._write_status(state)
        elif state == 'unknown':
            if self.unknown_since is None:
                self.unknown_since = time.time()
        else:
            self.unknown_since = None

    # --------------------------------------------------------------- OCR logic
    def _crop_for_ocr(self, frame, box, scale):
        c = frame.crop(box)
        if scale != 1:
            c = c.resize((int(c.width * scale), int(c.height * scale)), Image.LANCZOS)
        return c

    def ocr_popup(self, frame):
        """Return {'title': result, 'top': result, 'bottom': result}."""
        specs = [('title', TITLE_BOX, 3), ('top', TOP_BOX, 2), ('bottom', BOT_BOX, 2)]
        paths = []
        for key, box, scale in specs:
            p = self.tmp_dir / f'popup_{key}.png'
            self._crop_for_ocr(frame, box, scale).save(p)
            paths.append(str(p))
        out = self.tmp_dir / 'popup_ocr.json'
        try:
            out.unlink()
        except FileNotFoundError:
            pass
        cmd = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
               '-File', str(self.res / 'ocr_win.ps1'), '-OutFile', str(out)] + paths
        stdout, stderr, rc = self._run(cmd, timeout=self.args.ocr_timeout)
        self.ocr_calls += 1
        if rc != 0:
            raise BotError(f'OCR helper failed rc={rc}: {stderr[:500]}')
        if not out.exists():
            raise BotError(f'OCR helper produced no JSON: stdout={stdout[:300]!r} stderr={stderr[:300]!r}')
        data = json.loads(out.read_text(encoding='utf-8'))
        if isinstance(data, dict):
            data = [data]
        return {Path(item['path']).name.replace('popup_', '').replace('.png', ''): item
                for item in data}

    @staticmethod
    def _lines_text(result):
        return ' | '.join(normalize_text(l.get('text', '')) for l in result.get('lines', []))

    def classify_popup(self, ocr):
        """Return (kind, top_info, bot_info, kind_diag)."""
        title_text = normalize_text(ocr['title'].get('text', ''))
        top_lines = ocr['top'].get('lines', [])
        bot_lines = ocr['bottom'].get('lines', [])
        kinds = {}
        for kind, target in (('buff', '忍耐碎片'), ('debuff', '疯狂碎片')):
            tr = SequenceMatcher(None, title_text, target).ratio()
            tid, tscore, trank = buffdata.classify_lines(top_lines, kind)
            bid, bscore, brank = buffdata.classify_lines(bot_lines, kind)
            kinds[kind] = {
                'title_ratio': tr,
                'top_id': tid, 'top_score': tscore, 'top_ranked': trank,
                'bot_id': bid, 'bot_score': bscore, 'bot_ranked': brank,
                'total': 10.0 * tr + max(0.0, tscore) + max(0.0, bscore),
            }
        kind = max(kinds, key=lambda k: kinds[k]['total'])
        if kinds[kind]['total'] < 6.0 and self.expected_popup_kind:
            kind = self.expected_popup_kind
            self.logger.warning('weak popup-kind evidence, using expected kind %s', kind)
        diag = kinds[kind]
        top_id = diag['top_id']
        bot_id = diag['bot_id']
        # Use the best guess of the classifier when its score is not utterly zero.
        top_conf = diag['top_ranked'][0][1] if diag['top_ranked'] else 0.0
        bot_conf = diag['bot_ranked'][0][1] if diag['bot_ranked'] else 0.0
        if top_id is None and top_conf >= 2.0:
            top_id = diag['top_ranked'][0][0]
            self.logger.warning('low-confidence top card guess: %s (score %.1f)', top_id, top_conf)
        if bot_id is None and bot_conf >= 2.0:
            bot_id = diag['bot_ranked'][0][0]
            self.logger.warning('low-confidence bottom card guess: %s (score %.1f)', bot_id, bot_conf)
        return kind, top_id, bot_id, kinds

    def _popup_signature(self, kind, ocr):
        return (kind,
                normalize_text(ocr['top'].get('text', '')),
                normalize_text(ocr['bottom'].get('text', '')))

    def _read_popup_cards(self, frame):
        """OCR and classify the current buff/debuff popup; raise on OCR failure."""
        try:
            ocr = self.ocr_popup(frame)
            kind, top_id, bot_id, kind_diag = self.classify_popup(ocr)
        except Exception as e:  # noqa: BLE001
            self.logger.error('popup OCR failed: %s', e)
            self._save_frame(frame, self.error_dir, 'popup_ocr_fail')
            raise BotError(f'popup OCR failed: {e}') from e
        return ocr, kind, top_id, bot_id, kind_diag

    def _find_reroll_button(self, frame):
        bgr = self.detector.to_bgr(frame)
        return self.detector.find_template(
            bgr, 'buff_reroll_btn', region=(1100, 150, 1195, 240), thresh=0.75)

    @staticmethod
    def _cost_region(frame):
        # The small number between the red gem and the circular-arrow button.
        # It changes whenever a reroll is actually consumed.
        return frame.crop((1080, 170, 1130, 212))

    @staticmethod
    def _crop_diff(a, b):
        if a.size != b.size:
            return 255.0
        arr_a = np.asarray(a.convert('L'), dtype=np.float32)
        arr_b = np.asarray(b.convert('L'), dtype=np.float32)
        return float(np.abs(arr_a - arr_b).mean())

    def handle_popup(self, frame, info):
        if time.time() < self.action_cooldown_until:
            self.wait(0.15)
            return
        # Let the selection popup finish rendering, then OCR.
        self.wait(0.25)
        frame = self.capture()
        state, info = self.detector.detect(frame)
        if state != 'popup':
            return
        try:
            ocr = self.ocr_popup(frame)
            kind, top_id, bot_id, kind_diag = self.classify_popup(ocr)
        except Exception as e:  # noqa: BLE001
            self.logger.error('popup OCR failed: %s', e)
            self._save_frame(frame, self.error_dir, 'popup_ocr_fail')
            raise BotError(f'popup OCR failed: {e}') from e

        title_txt = self._lines_text(ocr['title'])
        top_txt = self._lines_text(ocr['top'])
        bot_txt = self._lines_text(ocr['bottom'])
        diag = kind_diag[kind]
        self.logger.info('POPUP %s title=[%s] top=[%s] bot=[%s]', kind, title_txt, top_txt, bot_txt)
        self.logger.debug('popup kind scores: %s',
                          {k: round(v['total'], 1) for k, v in kind_diag.items()})
        self.logger.debug('popup top ranked: %s', diag['top_ranked'][:4])
        self.logger.debug('popup bot ranked: %s', diag['bot_ranked'][:4])

        sig = self._popup_signature(kind, ocr)
        now = time.time()
        retry_same = (sig == self.last_popup_sig and now - self.last_popup_time < 60.0)

        if retry_same:
            self.same_popup_retries += 1
            if self.same_popup_retries > 3:
                self._save_frame(frame, self.error_dir, 'popup_stuck')
                raise BotError('same popup still present after 3 retries')
            self.logger.warning('same popup still present (retry %d); re-confirming',
                                self.same_popup_retries)
            if self.same_popup_retries == 2:
                # The first confirm may not have registered with the option selected;
                # try selecting the remembered option once more.
                choice = self.last_popup_choice if self.last_popup_choice in (0, 1) else 0
                self.tap_rect(OPTION_RECTS[choice], wait=0.35)
            self.tap_rect(CONFIRM_RECT, wait=0.5)
            self.action_cooldown_until = time.time() + self.scale(0.8)
            self.popup_transition_until = time.time() + self.scale(POPUP_TRANSITION_GRACE)
            return

        # BUFF-only reroll: keep refreshing until at least one of the two
        # options is in the top three priority tiers (or completes a set),
        # or until the per-run reroll budget is exhausted.
        if kind == 'buff':
            while True:
                if buffdata.is_reroll_target(top_id, self.buffs) or \
                        buffdata.is_reroll_target(bot_id, self.buffs):
                    break
                if self.rerolls_used >= self.args.max_rerolls:
                    self.logger.info(
                        'buff reroll limit reached (%d/%d); keeping the best current option',
                        self.rerolls_used, self.args.max_rerolls)
                    break
                if top_id is None or bot_id is None:
                    self.logger.warning('not rerolling because a card could not be classified')
                    break
                btn = self._find_reroll_button(frame)
                if btn is None:
                    self.logger.warning('buff reroll button not found; keeping current options')
                    break
                if self.stop_file.exists():
                    self.running = False
                    return
                self._save_frame(
                    frame, self.decisions_dir,
                    f'floor{self.floor}_buff_reroll{self.rerolls_used + 1}_before')
                before_sig = sig
                before_cost = self._cost_region(frame)
                self.logger.info(
                    'REROLL_BUFF %d/%d: no top-3 buff; top=[%s] bot=[%s]',
                    self.rerolls_used + 1, self.args.max_rerolls, top_txt, bot_txt)
                self.tap(btn[0], btn[1])
                self.rerolls_used += 1
                self._write_status(
                    'popup', f'rerolled buff {self.rerolls_used}/{self.args.max_rerolls}')
                new_state = None
                cand = frame
                # The game animates the card refresh.  Do not act on a frame
                # from the middle of the flip: the OCR is partial there and
                # used to make the bot spend rerolls on half-read cards or
                # even pick an unclassified option.  Require two consecutive
                # identical reads of the new cards before using the result.
                last_new_sig = None
                last_result = None
                cost_changed = False
                for _attempt in range(6):
                    self.wait(self.rng.uniform(0.35, 0.55))
                    cand = self.capture()
                    st, _ = self.detector.detect(cand)
                    if st != 'popup':
                        self._save_frame(cand, self.error_dir,
                                         f'floor{self.floor}_reroll_state_{st}')
                        raise BotError(
                            f'popup disappeared after buff reroll (state={st})')
                    nocr, nkind, ntop, nbot, nkinds = self._read_popup_cards(cand)
                    if nkind != 'buff':
                        self._save_frame(cand, self.error_dir, 'reroll_kind_changed')
                        raise BotError(f'buff popup changed to {nkind} after reroll')
                    nsig = self._popup_signature('buff', nocr)
                    cost_changed = cost_changed or self._crop_diff(
                        before_cost, self._cost_region(cand)) > 2.0
                    last_result = (cand, nocr, ntop, nbot, nkinds, nsig)
                    if nsig != before_sig:
                        if nsig == last_new_sig:
                            new_state = last_result
                            break
                        last_new_sig = nsig
                    else:
                        last_new_sig = None
                if new_state is None:
                    # Rare case: the refreshed card pair has exactly the same
                    # text as before.  If the cost digit changed we know the
                    # click registered; use the latest settled read.
                    if cost_changed and last_result is not None:
                        new_state = last_result
                        self.logger.warning(
                            'buff reroll cards read the same as before (same pair?); '
                            'using latest read')
                    else:
                        self._save_frame(cand, self.error_dir, 'reroll_no_change')
                        raise BotError('buff reroll did not change the cards or cost')
                frame, ocr, top_id, bot_id, kind_diag, sig = new_state
                kind = 'buff'
                title_txt = self._lines_text(ocr['title'])
                top_txt = self._lines_text(ocr['top'])
                bot_txt = self._lines_text(ocr['bottom'])
                diag = kind_diag[kind]
                self.logger.info(
                    'REROLL_BUFF result %d/%d: top=[%s] bot=[%s]',
                    self.rerolls_used, self.args.max_rerolls, top_txt, bot_txt)
                self.logger.debug('reroll top ranked: %s', diag['top_ranked'][:4])
                self.logger.debug('reroll bot ranked: %s', diag['bot_ranked'][:4])

        # New popup: calculate the decision.
        options = []
        for ident in (top_id, bot_id):
            if ident is None:
                opts = (None, None, 0.0)
            elif kind == 'buff':
                lv = buffdata.next_buff_level(self.buffs, ident)
                opts = (ident, lv, 0.0)
            else:
                lv = buffdata.next_debuff_level(self.debuffs, ident)
                opts = (ident, lv, 0.0)
            options.append(opts)
        # The two OCR scores are already reflected in top_id/bot_id; use
        # confidence only as diagnostics.
        top_conf = diag['top_ranked'][0][1] if diag['top_ranked'] else 0.0
        bot_conf = diag['bot_ranked'][0][1] if diag['bot_ranked'] else 0.0
        if top_id is not None and top_conf < 2.0:
            top_id = None
        if bot_id is not None and bot_conf < 2.0:
            bot_id = None
        options[0] = (top_id, options[0][1], top_conf)
        options[1] = (bot_id, options[1][1], bot_conf)
        try:
            chosen, cdiag = buffdata.choose_option(options, kind, self.buffs, self.debuffs)
        except Exception as e:  # noqa: BLE001
            self.logger.exception('decision failed')
            raise BotError(f'decision failed: {e}') from e
        chosen_id, chosen_lv, _ = options[chosen]
        names = []
        for ident, lv, _ in options:
            if ident is None:
                names.append('?')
            else:
                names.append(f"{buffdata.BY_ID[ident]['name']} Lv{lv}")
        if kind == 'buff':
            score_map = cdiag['scores']
        else:
            score_map = cdiag['scores']
        self.logger.info('CHOICE %s: 1=%s (score %s) | 2=%s (score %s) -> pick %d = %s',
                         kind, names[0], score_map[0][1], names[1], score_map[1][1],
                         chosen + 1, names[chosen])
        self.logger.debug('decision reason: %s', cdiag['reason'])

        # Save evidence before clicking.
        ev = self._save_frame(frame, self.decisions_dir,
                              f'floor{self.floor}_{kind}_{datetime.now().strftime("%H%M%S")}')
        try:
            self.decision_log.append({
                'floor': self.floor, 'kind': kind, 'title': title_txt,
                'top': top_txt, 'bottom': bot_txt,
                'top_id': top_id, 'bot_id': bot_id,
                'chosen': chosen + 1, 'chosen_id': chosen_id,
                'chosen_level': chosen_lv,
                'scores': [
                    {'id': options[i][0],
                     'name': buffdata.BY_ID[options[i][0]]['name'] if options[i][0] else None,
                     'level': options[i][1], 'score': cdiag['scores'][i][1]}
                    for i in (0, 1)],
                'reason': cdiag['reason'],
                'screenshot': str(ev) if ev else None,
                'time': datetime.now().isoformat(timespec='seconds'),
            })
        except Exception:  # noqa: BLE001
            self.logger.exception('could not append decision log')

        # Click the card, then confirm.
        self.tap_rect(OPTION_RECTS[chosen], wait=0.35)
        self.tap_rect(CONFIRM_RECT, wait=0.55)

        # Remember what we picked so an accidental double-handling of the same
        # popup cannot advance our tracked state twice.
        self.last_popup_sig = sig
        self.last_popup_choice = chosen
        self.last_popup_time = time.time()
        self.same_popup_retries = 0
        self.popup_count += 1

        if chosen_id is not None:
            if kind == 'buff':
                if chosen_id in buffdata.SET_IDS:
                    self.buffs[chosen_id] = 1
                else:
                    self.buffs[chosen_id] = min(
                        max(1, chosen_lv or 1), buffdata.MAX_LEVEL.get(chosen_id, 3))
                formed = buffdata.apply_merges(self.buffs)
                if formed:
                    self.logger.info('auto-merged set buff(s): %s', ', '.join(sorted(formed)))
                self.expected_popup_kind = 'debuff'
                self.logger.info('BUFFS now: %s', self._describe_levels('buff'))
            else:
                self.debuffs[chosen_id] = min(max(1, chosen_lv or 1), 3)
                self.expected_popup_kind = None
                self.logger.info('DEBUFFS now: %s', self._describe_levels('debuff'))
        else:
            self.logger.warning('chosen option was unclassified; tracked state may be incomplete')
        self.action_cooldown_until = time.time() + self.scale(0.7)
        self.popup_transition_until = time.time() + self.scale(POPUP_TRANSITION_GRACE)
        self._write_status('popup', f'chose {kind} option {chosen + 1}')

    # -------------------------------------------------------- status window sync
    @staticmethod
    def _lv_from_text(text):
        """Parse 'Lv1/3'-style level text (OCR may return 'LV-l•/3')."""
        s = normalize_text(text or '').lower()
        if 'lv' not in s and '/3' not in s and '/2' not in s:
            return None
        core = s.split('/')[0].replace('lv', '')
        core = core.replace('l', '1').replace('i', '1').replace('|', '1')
        m = re.search(r'\d', core)
        if not m:
            return None
        return max(1, min(3, int(m.group(0))))

    @classmethod
    def _parse_status_window(cls, ocr_result):
        """Parse the 状态窗口 OCR lines into ({buff_id: lv}, {debuff_id: lv})."""
        lines = [l for l in ocr_result.get('lines', []) if (l.get('text') or '').strip()]
        left = [l for l in lines if l.get('x', 0) < 640]     # 忍耐碎片 (buff) column
        right = [l for l in lines if l.get('x', 0) >= 640]   # 疯狂碎片 (debuff) column

        def parse_side(side, kind):
            out = {}
            buf = []
            for l in sorted(side, key=lambda x: x.get('y', 0)):
                t = normalize_text(l.get('text', ''))
                if ('忍耐碎片' in t or '疯狂碎片' in t or '状态窗口' in t
                        or '状窗口' in t or t == '等级'):
                    continue
                buf.append(l)
                lv = cls._lv_from_text(l.get('text', ''))
                if lv is not None:
                    ident, _score, _ranked = buffdata.classify_lines(buf, kind)
                    if ident:
                        out[ident] = max(out.get(ident, 0), lv)
                    buf = []
            return out

        return parse_side(left, 'buff'), parse_side(right, 'debuff')

    def sync_status_from_game(self):
        """Read the in-game 状态窗口 and refresh buffs/debuffs in status.json."""
        self.logger.info('sync-status: reading the in-game 状态窗口 ...')
        frame = self.capture()
        state, _info = self.detector.detect(frame)
        if state != 'main':
            raise BotError('sync-status needs the event main screen on the emulator '
                           f'(current state: {state})')
        self.tap(*STATUS_WINDOW_XY, wait=1.0)
        self.wait(0.6)
        frame = self.capture()
        res = self.ocr_full(frame)
        buffs, debuffs = self._parse_status_window(res)
        self.tap(*STATUS_CLOSE_XY, wait=0.5)

        def describe(d):
            parts = []
            for k, v in d.items():
                e = buffdata.BY_ID.get(k)
                parts.append(f"{e['name'] if e else k} Lv{v}")
            return ', '.join(parts) or '(none)'

        self.logger.info('sync-status: buffs=[%s] debuffs=[%s]', describe(buffs), describe(debuffs))
        # read-modify-write status.json, keeping floor etc.
        try:
            st = json.loads(self.status_file.read_text(encoding='utf-8-sig'))
        except Exception:  # noqa: BLE001
            st = {}
        st['buffs'] = buffs
        st['debuffs'] = debuffs
        st['updated_at'] = datetime.now().isoformat(timespec='seconds')
        st['last_message'] = 'buff/debuff refreshed from 状态窗口'
        tmp = self.status_file.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding='utf-8')
        self._replace_status_file(tmp)
        return buffs, debuffs

    # ---------------------------------------------------------------- battles
    def _battle_tap_count(self):
        # Preserve the old average of five taps per batch while making the
        # batch size itself unpredictable.
        count = int(round(self.rng.gauss(BATTLE_TAPS_PER_BATCH_MEAN, 1.3)))
        return max(2, min(9, count))

    def _battle_tap_gap(self):
        # Old expected gap: 0.65 * mean(U(0.02, 0.11)) = 0.04225s.
        # Keep that mean but use a heavy-tailed gamma for non-zero gaps.
        if self.rng.random() < BATTLE_TAP_GAP_ZERO_CHANCE:
            return 0.0
        gap = self.rng.gammavariate(1.15, BATTLE_TAP_GAP_MEAN / 1.15)
        return min(gap, 0.45)

    def _battle_batch_gap(self):
        # Old expected extra host wait = mean(U(0, 0.09)) + 0.06 * mean(U(0.15, 0.4))
        # = 0.0615s.  Keep the mean; the gamma tail gives irregular pauses.
        extra = self.rng.gammavariate(1.15, BATTLE_BATCH_EXTRA_MEAN / 1.15)
        return min(extra, 1.2)

    def _block_point(self):
        # The requested block rectangle overlaps the bottom-right 返回城镇
        # button of settlement screens (roughly x<=1124, y<=673).  Stray taps
        # can arrive before the next screenshot notices the battle ended, so
        # reject that overlap while staying inside BLOCK_RECT.
        for _ in range(40):
            px, py = self._rect_point(BLOCK_RECT)
            if not (px < 1130 and py < 680):
                return px, py
        return 1150, 690

    def _block_tap_batch(self, count, immediate=True, trailing_gap=False):
        parts = []
        count = max(1, int(count))
        for i in range(count):
            px, py = self._block_point()
            dx, dy = self._dev_xy(px, py)
            parts.append(f'input tap {dx} {dy}')
            if i < count - 1:
                if immediate:
                    # Tiny non-uniform gaps: the first few blocks still go
                    # out immediately, without an exactly regular rhythm.
                    gap = min(self.rng.gammavariate(1.2, 0.015 / 1.2), 0.08)
                else:
                    gap = self._battle_tap_gap()
            elif trailing_gap:
                gap = self._battle_tap_gap()
            else:
                gap = 0.0
            if gap > 0:
                parts.append(f'sleep {gap * self.time_scale:.3f}')
        self.adb_shell('; '.join(parts), timeout=20)

    def tap_blocks_start(self):
        self._block_tap_batch(BATTLE_START_TAPS, immediate=True)

    def tap_blocks(self):
        # trailing_gap matches the old tap_blocks average; the old infinite
        # mode had no extra host wait and no trailing gap.
        self._block_tap_batch(self._battle_tap_count(), trailing_gap=True)

    def tap_blocks_infinite(self):
        self._block_tap_batch(self._battle_tap_count())

    def _template_score(self, frame, name, region=None):
        bgr = self.detector.to_bgr(frame)
        sc, _ = self.detector.match(bgr, name, region=region, score_only=True)
        return sc

    def _find_pause_button(self, frame):
        bgr = self.detector.to_bgr(frame)
        return self.detector.find_template(
            bgr, 'battle_pause', region=(1150, 0, 1280, 100), thresh=0.70)

    def _abandon_stuck_battle(self, elapsed):
        """Pause -> 退出 -> 确定 when a battle keeps running past the limit."""
        self.logger.warning('battle on floor %s stuck for %.0fs; pausing and exiting',
                            self.floor, elapsed)
        self._write_status('battle', f'stuck {elapsed:.0f}s; exiting battle')
        frame = self.capture()
        # 1) top-right pause button
        for attempt in range(3):
            btn = self._find_pause_button(frame)
            if btn is not None:
                self.tap(btn[0], btn[1], wait=0.6, radius=0)
            else:
                self.tap(*BATTLE_PAUSE_XY, wait=0.6)
            frame = self.capture()
            if self._template_score(frame, 'pause_menu', PAUSE_MENU_REGION) >= 0.80:
                break
            self.logger.warning('pause menu not visible after tapping pause (attempt %d)',
                                attempt + 1)
        else:
            self._save_frame(frame, self.error_dir, 'stuck_pause_failed')
            raise BotError('battle was stuck and the pause menu could not be opened')

        # 2) pause menu -> 退出
        for attempt in range(3):
            self.tap_rect(PAUSE_EXIT_RECT, wait=0.6)
            frame = self.capture()
            if self._template_score(frame, 'exit_confirm', EXIT_CONFIRM_REGION) >= 0.78:
                break
            self.logger.warning('exit dialog not visible after tapping 退出 (attempt %d)',
                                attempt + 1)
        else:
            self._save_frame(frame, self.error_dir, 'stuck_exit_failed')
            raise BotError('battle was stuck and the exit confirmation dialog did not appear')

        # 3) exit dialog -> 确定
        for attempt in range(3):
            if self.detector.spinner_present(self.detector.to_bgr(frame)):
                self.logger.info('exit dialog shows a green loading spinner; '
                                 'waiting for it to settle instead of retrying')
                break
            self.tap_rect(EXIT_CONFIRM_RECT, wait=0.6)
            frame = self.capture()
            if self._template_score(frame, 'exit_confirm', EXIT_CONFIRM_REGION) < 0.78:
                break
            if self.detector.spinner_present(self.detector.to_bgr(frame)):
                self.logger.info('exit dialog shows a green loading spinner; '
                                 'waiting for it to settle instead of retrying')
                break
            self.logger.warning('exit dialog still visible after tapping 确定 (attempt %d)',
                                attempt + 1)
        else:
            self._save_frame(frame, self.error_dir, 'stuck_confirm_failed')
            raise BotError('battle was stuck and the exit confirmation could not be dismissed')

        self.logger.warning('stuck battle exited; continuing from event_icon in town')
        # The game resets run progress when exiting mid-battle; mirror that
        # and route back through town (event_icon) like after a settlement.
        self.floor = 1
        self.buffs = {}
        self.debuffs = {}
        self.run_tokens = 0
        self.rerolls_used = 0
        self.summary_clicked = False
        self.summary_reward_counted = False
        self.expected_popup_kind = None
        self.last_popup_sig = None
        self.select_attempts = 0
        self.auto_select = False
        self.fail_exit_clicked = False
        self.need_event_entry = True
        self.town_clicked = False
        self.town_click_time = 0.0
        self.event_splash_until = 0.0
        self.event_splash_last_click = 0.0
        self.popup_transition_until = 0.0
        self.post_settlement_window_until = time.time() + 90.0
        self.action_cooldown_until = time.time() + self.scale(1.0)
        self.battle_started = time.time()
        self._write_status('battle', 'stuck battle exited; heading to event icon')

    def battle_loop(self, frame):
        self.battles += 1
        self.summary_clicked = False
        self.summary_reward_counted = False
        self.battle_started = time.time()
        self.logger.info('battle start: floor %s, team: %s / %s',
                         self.floor, self.buffs, self.debuffs)
        info = {'scores': {}, 'colors': {}}
        taps = 0
        next_shot = self.battle_started + self.rng.uniform(
            self.args.battle_shot_min, self.args.battle_shot_max) * self.time_scale
        self.logger.info('battle screenshot interval: %.1f-%.1fs (adaptive random)',
                         self.args.battle_shot_min, self.args.battle_shot_max)
        infinite_blocks = 'infinite_blocks' in self.buffs
        # The first blocks of a battle matter most.  Send a short burst inside
        # the right-side block rectangle immediately instead of waiting for the
        # first regular randomized batch.
        self.tap_blocks_start()
        self.logger.info(
            'battle start: immediate block burst (%d taps); infinite_blocks=%s',
            BATTLE_START_TAPS, infinite_blocks)
        # Calibrate the floor from the on-screen 疯狂万神殿-N label once per floor
        # (after the opening burst so the OCR call doesn't delay the first taps).
        if self._calib_floor_done != self.floor:
            if self._calibrate_floor(frame):
                self._calib_floor_done = self.floor
        while self.running:
            if self.stop_file.exists():
                self.running = False
                return 'battle', frame, {'scores': {}, 'colors': {}}
            now = time.time()
            if now - self.battle_started >= BATTLE_STUCK_TIMEOUT * self.time_scale:
                self._abandon_stuck_battle(now - self.battle_started)
                return 'unknown', frame, {'scores': {}, 'colors': {}}
            # Screenshot only every 3-4 seconds in battle; taps are batched
            # and sent in between.  The block sampler excludes the small
            # overlap with the bottom-right 返回城镇 button so a trailing tap
            # during the battle-end transition cannot press it.
            if now >= next_shot:
                frame = self.capture()
                img_bgr = self.detector.to_bgr(frame)
                state, info = self.detector.detect(img_bgr)
                if state != 'battle':
                    self.logger.info('battle finished after %.1fs (%d tap cycles), state=%s',
                                     time.time() - self.battle_started, taps, state)
                    return state, frame, info
                if self._calib_floor_done != self.floor:
                    # OCR failed at battle start: retry on later in-battle frames.
                    if self._calibrate_floor(frame):
                        self._calib_floor_done = self.floor
                if self._summary_loading(frame):
                    # A green loading ring in the centre of the battle screen
                    # means the game is loading, not stuck: extend the stuck
                    # timer instead of abandoning the battle (max 90s).
                    if self._battle_loading_since is None:
                        self._battle_loading_since = time.time()
                    if time.time() - self._battle_loading_since < 90.0:
                        self.battle_started = time.time()
                        self.logger.info('battle on floor %s shows a loading spinner; '
                                         'waiting instead of treating it as stuck',
                                         self.floor)
                else:
                    self._battle_loading_since = None
                next_shot = time.time() + self.rng.uniform(
                    self.args.battle_shot_min, self.args.battle_shot_max) * self.time_scale
            if infinite_blocks:
                # Regeneration is about 0.2s per block with this set buff.
                # Don't add the usual extra host wait between batches.
                self.tap_blocks_infinite()
            else:
                self.tap_blocks()
            taps += 1
            # If we are very slow, log a warning, but keep going.
            if taps % 60 == 0:
                self.logger.info('still fighting floor %s... (%.0fs elapsed)',
                                 self.floor, time.time() - self.battle_started)
            if not infinite_blocks:
                self.wait(self.args.tap_delay + self._battle_batch_gap())
        return 'battle', frame, {'scores': {}, 'colors': {}}

    # ---------------------------------------------------------------- summary
    @staticmethod
    def _revive_mark_present(frame):
        """True when the summary shows a fallen hero's cyan revive mark."""
        arr = np.asarray(frame.convert('RGB')).astype(np.int16)
        x, y, w, h = REVIVE_MARK_BOX
        reg = arr[y:y + h, x:x + w]
        r, g, b = reg[:, :, 0], reg[:, :, 1], reg[:, :, 2]
        frac = float(((g > 150) & (b > 150) & (g - r > 20)).mean())
        return frac >= 0.10

    @staticmethod
    def _summary_loading(frame):
        """Green loading ring over the floor-clear summary (next floor loading).

        After 下一个区域 is tapped the game may show a green circular spinner
        on top of the summary for quite a while on a slow PC.  Measured on
        the 1280x720 base frame: spinner ~0.11 green pixel fraction in the
        central box, 0 on a plain summary.
        """
        arr = np.asarray(frame.convert('RGB')).astype(np.int16)
        reg = arr[300:420, 580:720]
        r, g, b = reg[:, :, 0], reg[:, :, 1], reg[:, :, 2]
        frac = float(((g > 90) & (g - r > 30) & (g - b > 30)).mean())
        return frac >= 0.05

    def handle_summary(self, frame, info):
        now = time.time()
        if not self.summary_clicked:
            # fresh visit of this summary: reset the retry bookkeeping
            self.summary_retry_at = 0.0
            self.summary_retries = 0
        if not self.summary_reward_counted:
            reward = REWARDS[self.floor - 1] if 1 <= self.floor <= len(REWARDS) else 0
            self.run_tokens += reward
            self.summary_reward_counted = True
            self.revive_tries = 0
            self.logger.info('FLOOR %s CLEARED: +%s event tokens (run total %s)',
                             self.floor, reward, self.run_tokens)
            self._recover_count = 0
        if self.summary_clicked:
            elapsed = now - self.last_summary_click_time
            if self._summary_loading(frame):
                # The game is loading the next floor (green ring over the
                # summary); it can take a while on a slow PC.  Just wait —
                # no re-tap and no 12s stuck error while it is loading.
                if elapsed > 120.0:
                    self._save_frame(frame, self.error_dir, 'summary_stuck')
                    raise BotError('summary loading spinner stuck for 120s')
                self.wait(0.3)
                return
            if elapsed > 12.0:
                self._save_frame(frame, self.error_dir, 'summary_stuck')
                raise BotError('still on the same floor summary 12s after clicking next area')

            if now >= self.summary_retry_at and self.summary_retries < 5:
                self.summary_retries += 1
                self.logger.warning('next area did not advance; retry #%d', self.summary_retries)
                cx = int(NEXT_AREA_RECT[0] + (NEXT_AREA_RECT[2] - 1) / 2)
                cy = int(NEXT_AREA_RECT[1] + (NEXT_AREA_RECT[3] - 1) / 2)
                self.tap(cx, cy, radius=4)          # 补点用中间 ±4px，别再用大范围随机
                self.summary_retry_at = now + self.scale(1.5)

            self.wait(0.2)
            return
        if time.time() < self.action_cooldown_until:
            self.wait(0.15)
            return
        # A fallen hero on the summary screen can be revived for event coins:
        # click the glowing cyan mark -> 勇士复活 dialog -> confirm -> back here.
        if self._revive_mark_present(frame) and self.revive_tries < 3:
            self.revive_tries += 1
            self.logger.info('fallen hero on floor %s summary; clicking revive mark (%d/3)',
                             self.floor, self.revive_tries)
            self._save_frame(frame, self.decisions_dir, f'floor{self.floor}_revive_mark')
            self.tap(*REVIVE_MARK_XY, wait=self.rng.uniform(0.5, 0.8))
            self.action_cooldown_until = time.time() + self.scale(1.0)
            return
        self.logger.info('advancing from floor %s to floor %s', self.floor, self.floor + 1)
        self.tap_rect(NEXT_AREA_RECT)
        self.last_summary_click_time = time.time()
        self.summary_clicked = True
        self.summary_retry_at = self.last_summary_click_time + self.scale(1.5)
        self.summary_retries = 0
        self.floor += 1
        self.popup_transition_until = 0.0
        self.action_cooldown_until = time.time() + self.scale(1.0)
        self._write_status('summary', f'clicked next area; now floor {self.floor}')
        self.wait(0.9)

    def _force_restart_game(self):
        """am force-stop the game and launch it again (stuck spinner / deadlock)."""
        try:
            self.adb_shell('am force-stop com.nhnent.SKQUEST', timeout=15)
            self.wait(1.0)
            self.adb_shell(
                'monkey -p com.nhnent.SKQUEST -c android.intent.category.LAUNCHER 1',
                timeout=15)
        except BotError as e:
            self.logger.warning('force restart failed: %s', e)
            return False
        # let the normal title-screen / event-entry handling kick in again
        self.post_settlement_window_until = time.time() + 300.0
        self.event_splash_until = 0.0
        self.unknown_since = None
        self.unknown_notified = False
        self.unknown_foreground_checked = False
        self.unknown_tap_start_checked = False
        self._tap_start_try_time = 0.0
        self.need_event_entry = True
        self.town_clicked = False
        self.main_clicked = False
        self.popup_transition_until = 0.0
        self.action_cooldown_until = time.time() + self.scale(2.0)
        self._spinner_since = None
        self._last_wake_try = 0.0
        self.logger.warning('game force-restarted after a stuck loading spinner')
        self._write_status('restarting', 'green spinner stuck -> force restart game')
        return True

    def _auto_recover(self, err):
        """Unattended mode: restart the game and keep going after a fatal error.

        Returns True when the bot should continue running (recovery kicked
        off); False when recovery is disabled or the attempt limit is hit.
        The counter resets as soon as real progress is made (a floor is
        cleared / a new run starts).
        """
        if getattr(self.args, 'no_auto_recover', False):
            return False
        self._recover_count += 1
        if self._recover_count > 5:
            self.logger.error('auto-recover: giving up after %d attempts',
                              self._recover_count - 1)
            return False
        self.logger.warning('auto-recover #%d after: %s (floor %s)',
                            self._recover_count, err, self.floor)
        self.notify('克鲁赛德战记脚本：卡住了，正在自动重启',
                    f'第 {self.floor} 层附近：{str(err)[:120]}。'
                    f'脚本会重启游戏并继续（第 {self._recover_count}/5 次）。',
                    seconds=12)
        self._write_status('recovering',
                           f'auto-recover #{self._recover_count}: {str(err)[:100]}')
        self.wait(1.0)
        return self._force_restart_game()

    def handle_spinner(self, frame, info):
        """Green loading spinner stuck on screen -> force-stop & relaunch the game."""
        now = time.time()
        if self._spinner_since is None:
            self._spinner_since = now
        if now - self._spinner_since < 2.0:
            self.wait(0.3)
            return
        if now < self.action_cooldown_until:
            self.wait(0.3)
            return
        self.logger.warning('green loading spinner stuck for %.0fs; forcing game restart',
                            now - self._spinner_since)
        self._save_frame(frame, self.decisions_dir, f'floor{self.floor}_spinner')
        self._force_restart_game()

    def handle_splash(self, frame, info):
        """疯狂万神殿 'TAP TO START' intro splash: tap to continue.

        This illustration stays on screen until it is tapped.  The old code
        only tapped inside a 30s window after the event icon was clicked, so a
        slow loading PC could leave the bot staring at the splash until the
        unknown-screen timeout.  Now the screen is recognised by template and
        tapped every ~1.5s for as long as it stays up (no time window).
        """
        now = time.time()
        if now - self._splash_last_tap > self.scale(1.5):
            self._splash_last_tap = now
            x = self.rng.randint(320, 960)
            y = self.rng.randint(140, 560)
            self.logger.info('splash TAP TO START: tap (%d,%d) to continue', x, y)
            self.tap(x, y)
            self.wait(0.25)
        if now - self.state_enter_time > 120.0:
            self._save_frame(frame, self.error_dir, 'splash_stuck')
            raise BotError('stuck on TAP TO START splash for 120s')
        self.wait(0.3)

    def handle_signin(self, frame, info):
        """签到奖励 (每日签到 / 每日三次) event page: close it with its X button.

        This page differs from the 疯狂万神殿 main menu, so the normal flow
        can't proceed; tapping the X (top-right) returns to the previous
        screen and the usual state machine continues from there.
        """
        now = time.time()
        if now - self._signin_last_tap > self.scale(1.5):
            self._signin_last_tap = now
            self.logger.info('签到奖励 page detected; tapping its X to close it')
            self.tap(*SIGNIN_CLOSE_XY)
        if now - self.state_enter_time > 30.0:
            self._save_frame(frame, self.error_dir, 'signin_stuck')
            raise BotError('stuck on the 签到奖励 page for 30s')
        self.wait(0.3)

    def handle_title(self, frame, info):
        """《克鲁赛德战记》 title screen ("TAP TO START"): tap to continue.

        Shows after the game restarts (manual or auto restart).  Tapping
        anywhere enters the lobby; the usual town/event flow takes over.
        """
        now = time.time()
        if now - self._title_last_tap > self.scale(2.0):
            self._title_last_tap = now
            self.logger.info('game title screen (TAP TO START): tapping to enter')
            self.tap(640, 570)
        if now - self.state_enter_time > 60.0:
            self._save_frame(frame, self.error_dir, 'title_stuck')
            raise BotError('stuck on the game title screen for 60s')
        self.wait(0.4)

    def handle_revive(self, frame, info):
        """勇士复活 confirmation dialog: confirm to revive the fallen hero."""
        if time.time() < self.action_cooldown_until:
            self.wait(0.15)
            return
        self._revive_confirm_streak += 1
        if self._revive_confirm_streak > 3:
            self.logger.warning('revive dialog still present after 3 confirms; clicking 取消')
            self.tap_rect(REVIVE_CANCEL_RECT)
        else:
            self.logger.info('revive dialog: clicking 确认 to revive the fallen hero '
                             '(costs event coins)')
            self._save_frame(frame, self.decisions_dir, f'floor{self.floor}_revive_confirm')
            self.tap_rect(REVIVE_CONFIRM_RECT)
        self.action_cooldown_until = time.time() + self.scale(1.0)
        self.wait(self.rng.uniform(0.4, 0.7))

    # ------------------------------------------------------ new run / select
    def _start_button_enabled(self, frame):
        arr = np.asarray(frame.convert('RGB'))
        reg = arr[648:696, 1053:1215].astype(np.float32)
        mean = reg.reshape(-1, 3).mean(axis=0)
        return (mean[0] - mean[1]) > 30.0 and mean[0] > 165.0

    def _scroll_to_top(self):
        # scroll the card grid to the top; the tab switch may already reset it
        self.swipe(640, 320, 640, 590, ms=400, wait=0.25)
        self.swipe(640, 320, 640, 590, ms=400, wait=0.25)

    def _find_hero(self, frame, template_name, attempts=3):
        for i in range(attempts):
            frame = self.capture()
            img_bgr = self.detector.to_bgr(frame)
            found = self.detector.find_template(
                img_bgr, template_name, region=(80, 280, 1200, 597), thresh=0.76)
            if found:
                return found, frame
            # Scroll down in the grid and try again.
            self.swipe(640, 550, 640, 320, ms=350, wait=0.35)
        return None, frame

    def select_team(self, frame):
        self.logger.info('selecting team by direct clicks: Medea -> Alice -> Alexander')
        # The selection screen opens on the All tab at the top of the grid;
        # the user-provided rectangles match that layout.  No card/template
        # recognition is needed here, which makes each new run faster.
        for label, rect in HERO_RECTS:
            self.tap_rect(rect, wait=self.rng.uniform(0.55, 0.95))
        frame = self.capture()
        if not self._start_button_enabled(frame):
            self._save_frame(frame, self.error_dir, 'start_not_enabled')
            raise BotError('team selection did not enable the Start button')
        self.logger.info('team ready; clicking start')
        self.wait(self.rng.uniform(0.3, 0.8))
        self.tap(*START_XY, wait=self.rng.uniform(0.4, 0.8))
        self.auto_select = False
        self.ignore_select_until = time.time() + 8.0
        self.action_cooldown_until = time.time() + self.scale(1.0)

    def handle_select(self, frame, info):
        if time.time() < self.ignore_select_until:
            self.wait(0.3)
            return
        if self._start_button_enabled(frame):
            # Usually a retry after clicking Start (the button is sticky).
            self.tap(*START_XY, wait=0.5)
            self.auto_select = False
            self.ignore_select_until = time.time() + 8.0
            self.action_cooldown_until = time.time() + self.scale(1.0)
            return
        if not self.auto_select:
            self.logger.warning('selection screen seen but auto_select is off; waiting')
            if time.time() - self.state_enter_time > 15:
                self._save_frame(frame, self.error_dir, 'select_unexpected')
                raise BotError('on character selection screen but auto_select is off')
            self.wait(0.4)
            return
        self.select_attempts += 1
        if self.select_attempts > 3:
            raise BotError('too many team-selection attempts')
        self.select_team(frame)

    def _report_run_result(self, victory, cleared, coins):
        """Print one result line to the console, regardless of quiet/no-log."""
        if getattr(self.args, 'no_result', False):
            return
        tag = 'STAGE CLEAR' if victory else 'GAME OVER'
        line = (f'[{datetime.now().strftime("%H:%M:%S")}] [{tag}] '
                f'层数：{self.floor} 获得硬币：{coins} 刷新次数：{self.rerolls_used}')
        try:
            print(line, flush=True)
        except Exception:  # noqa: BLE001
            pass

    def handle_fail(self, frame, info, victory=False):
        if not self.fail_exit_clicked:
            if victory and not self._victory_confirmed:
                # 'final_clear' can be a mid-fade summary frame (mis-detected
                # at floors 2/5/16 in past logs -> floor counter got reset to
                # 1 and everything drifted).  Confirm it is STILL a victory
                # summary a moment later before resetting the run.
                self.wait(0.8)
                f2 = self.capture()
                st2, _info2 = self.detector.detect(f2)
                if st2 != 'final_clear':
                    self.logger.warning(
                        'final_clear was a transient frame (now %s); ignoring', st2)
                    return
                self._victory_confirmed = True
                frame = f2
            if victory:
                if not self.summary_reward_counted:
                    reward = REWARDS[self.floor - 1] if 1 <= self.floor <= len(REWARDS) else 0
                    self.run_tokens += reward
                    self.summary_reward_counted = True
                    self.logger.info(
                        'FLOOR %s CLEARED (RUN VICTORY): +%s event tokens (run total %s)',
                        self.floor, reward, self.run_tokens)
                cleared = self.floor
                self.logger.warning(
                    'RUN VICTORY at floor %s; floors cleared=%s, tokens earned this run=%s',
                    self.floor, cleared, self.run_tokens)
            else:
                cleared = max(0, self.floor - 1)
                self.logger.warning('STAGE FAIL at floor %s; run over. Floors cleared=%s, '
                                    'tokens earned this run=%s',
                                    self.floor, cleared, self.run_tokens)
            self.run_history.append({
                'ended_floor': self.floor,
                'victory': bool(victory),
                'floors_cleared': cleared,
                'tokens': self.run_tokens,
                'buffs': dict(self.buffs),
                'debuffs': dict(self.debuffs),
                'time': datetime.now().isoformat(timespec='seconds'),
            })
            self.total_tokens_all_runs += self.run_tokens
            self.logger.info('cumulative tokens this process: %s', self.total_tokens_all_runs)
            coins = sum(REWARDS[:max(0, min(cleared, len(REWARDS)))])
            self._report_run_result(victory, cleared, coins)
            self._save_frame(
                frame, self.decisions_dir,
                f"{'victory' if victory else 'fail'}_floor{self.floor}")
            # Never use 返回城镇: it triggers the game's anti-script check.
            # 活动大厅 returns to the event while keeping the game running.
            self.tap(*ACTIVITY_HALL_XY)
            self.fail_exit_clicked = True
            self.fail_click_time = time.time()
            self.popup_transition_until = 0.0
            self.event_splash_until = 0.0
            # After a settlement the game can show a "Tap to Start" screen on
            # the way back to the event.  Watch unrecognised screens for that
            # wording for a while (see handle_unknown / _try_tap_to_start).
            self.post_settlement_window_until = time.time() + 90.0
            self.need_event_entry = True
            self.town_clicked = False
            self.auto_select = False
            self.floor = 1
            self.buffs = {}
            self.debuffs = {}
            self.run_tokens = 0
            self.rerolls_used = 0
            self.summary_clicked = False
            self.summary_reward_counted = False
            self.expected_popup_kind = None
            self.last_popup_sig = None
            self.select_attempts = 0
            self.action_cooldown_until = time.time() + self.scale(1.0)
            self._write_status('victory' if victory else 'fail',
                               'run over; clicking activity hall')
            self.wait(0.8)
            return
        if time.time() - self.fail_click_time > 12.0:
            self._save_frame(frame, self.error_dir, 'fail_stuck')
            raise BotError('settlement screen did not close after clicking 活动大厅')
        self.wait(0.25)

    def handle_town(self, frame, info):
        if not (self.auto_start or self.need_event_entry):
            self.logger.warning('town screen detected but no event navigation is pending; waiting')
            self.wait(0.3)
            return
        if time.time() - self.state_enter_time < self.scale(1.5):
            # Give the town scene a moment to settle before tapping the event
            # shortcut; a click during its entrance animation can be lost.
            self.wait(0.3)
            return
        if self.town_clicked and time.time() - self.town_click_time < 15.0:
            self.wait(0.25)
            return
        bgr = self.detector.to_bgr(frame)
        found = self.detector.find_template(bgr, 'event_icon', thresh=0.76)
        if found:
            self.logger.info('town: opening the event with event_icon at (%d,%d)',
                             found[0], found[1])
            self.tap(found[0], found[1])
        else:
            self.logger.info('town: opening the event with 奖励&活动')
            self.tap(*TOWN_EVENT_XY)
        self.town_clicked = True
        self.town_click_time = time.time()
        self.event_splash_until = time.time() + 30.0
        self.event_splash_last_click = 0.0
        self.action_cooldown_until = time.time() + self.scale(1.0)
        self.wait(0.8)

    def _continue_challenge_available(self, frame):
        """True when the event menu's 继续挑战 button is enabled.

        Enabled = bright white text; disabled = dim grey text (max luminance
        around 70).  Measured on the 1280x720 base frame.
        """
        arr = np.asarray(frame.convert('L'))
        x, y, w, h = CONTINUE_BOX
        reg = arr[y:y + h, x:x + w]
        return float((reg > 120).mean()) >= 0.03

    def handle_main(self, frame, info):
        self.event_splash_until = 0.0
        if not self.args.auto_start:
            self._save_frame(frame, self.decisions_dir, 'main_screen')
            self.logger.warning('event main screen detected. Re-run with --auto-start '
                                '(after a run has ended) to start a new run; stopping for safety.')
            self.running = False
            return
        if time.time() - self.state_enter_time < self.scale(1.0):
            self.wait(0.2)
            return
        if self.main_clicked:
            if time.time() - self.main_click_time > 10.0:
                self._save_frame(frame, self.error_dir, 'main_stuck')
                raise BotError('still on the event main screen 10s after clicking 从头开始')
            self.wait(0.25)
            return
        if self._continue_challenge_available(frame):
            # An unfinished run is waiting: continue it instead of restarting.
            # Restore floor / buffs from the previous status.json so the
            # accounting matches the resumed run.
            self._restore_from_prev_status()
            self.logger.info('unfinished run detected: clicking 继续挑战 at %s', CONTINUE_XY)
            self.tap(*CONTINUE_XY, wait=self.rng.uniform(0.8, 1.3))
            self.fail_exit_clicked = False
            self.post_settlement_window_until = 0.0
            self.popup_transition_until = 0.0
            self.need_event_entry = False
            self.town_clicked = False
            self.main_clicked = True
            self.main_click_time = time.time()
            self.auto_select = False
            self.select_attempts = 0
            self.ignore_select_until = time.time() + self.scale(1.0)
            self.action_cooldown_until = time.time() + self.scale(1.0)
            self._write_status('battle', 'clicked 继续挑战')
            return
        self.logger.info('starting a new run from the event main menu')
        self._recover_count = 0
        self.fail_exit_clicked = False
        self.post_settlement_window_until = 0.0
        self.popup_transition_until = 0.0
        self.need_event_entry = False
        self.town_clicked = False
        self.tap(160, 240, wait=self.rng.uniform(0.8, 1.3))
        self.main_clicked = True
        self.main_click_time = time.time()
        self.floor = 1
        self.buffs = {}
        self.debuffs = {}
        self.run_tokens = 0
        self.rerolls_used = 0
        self.summary_clicked = False
        self.summary_reward_counted = False
        self.expected_popup_kind = None
        self.auto_select = True
        self.select_attempts = 0
        self.ignore_select_until = time.time() + self.scale(1.0)
        self.action_cooldown_until = time.time() + self.scale(1.0)
        self._write_status('select', 'clicked start-from-beginning')

    # ---------------------------------------------------------------- unknowns
    def handle_pause(self, frame, info):
        """An unexpected pause menu (e.g. user pressed pause).  Do not fight it."""
        if time.time() - self.state_enter_time > 8.0 and not self.pause_notified:
            self.pause_notified = True
            self.notify('克鲁赛德战记脚本：游戏被暂停',
                        f'第 {self.floor} 层检测到暂停菜单，脚本正在等待。'
                        f'请查看模拟器；点击“继续”后脚本会自动接上。',
                        seconds=15)
        self.wait(0.5)

    def _game_is_foreground(self):
        try:
            # Android 10+ uses topResumedActivity / ResumedActivity;
            # older builds use mResumedActivity.  Match all of them.
            out = self.adb_shell(
                "dumpsys activity activities | grep -E "
                "'mResumedActivity|topResumedActivity|ResumedActivity' | head -5", timeout=8)
        except BotError:
            return None
        return ('com.nhnent.SKQUEST' in out) or ('SKQUEST' in out)

    def ocr_full(self, frame):
        """OCR the whole 1280x720 screen (used only for the Tap-to-Start fallback)."""
        p = self.tmp_dir / 'full_screen.png'
        out = self.tmp_dir / 'full_screen_ocr.json'
        frame.save(p)
        if out.exists():
            out.unlink()
        cmd = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
               '-File', str(self.res / 'ocr_win.ps1'), '-OutFile', str(out), str(p)]
        stdout, stderr, rc = self._run(cmd, timeout=self.args.ocr_timeout)
        if rc != 0 or not out.exists():
            raise BotError(f'full-screen OCR failed rc={rc}: {stderr[:300]}')
        data = json.loads(out.read_text(encoding='utf-8'))
        if isinstance(data, dict):
            data = [data]
        return data[0] if data else {'text': '', 'lines': []}

    def _read_floor_from_screen(self, frame):
        """OCR the '疯狂万神殿-N' label (battle screen top-right); return N or None."""
        try:
            img = self._crop_for_ocr(frame, FLOOR_OCR_BOX, 4)
            p = self.tmp_dir / 'floor_label.png'
            img.save(p)
            out = self.tmp_dir / 'floor_label_ocr.json'
            if out.exists():
                out.unlink()
            cmd = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                   '-File', str(self.res / 'ocr_win.ps1'), '-OutFile', str(out), str(p)]
            stdout, stderr, rc = self._run(cmd, timeout=self.args.ocr_timeout)
            self.ocr_calls += 1
            if rc != 0 or not out.exists():
                return None
            data = json.loads(out.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                data = [data]
            text = normalize_text(data[0].get('text', '')) if data else ''
            tail = text.split('万神殿', 1)[-1] if '万神殿' in text else text
            tail = tail.translate(_OCR_DIGIT_FIX)
            m = re.search(r'(\d{1,2})', tail)
            if m:
                n = int(m.group(1))
                if 1 <= n <= 20:
                    return n
        except Exception as e:  # noqa: BLE001
            self.logger.warning('floor label OCR failed: %s', e)
        return None

    def _calibrate_floor(self, frame):
        """Sync self.floor with the floor number the game itself shows.

        The battle screen top-right (疯狂万神殿-N) is the ground truth.  This
        keeps the floor / token accounting correct no matter where the bot
        attaches: mid-run start, pause-resume, or a missed floor transition.
        """
        n = self._read_floor_from_screen(frame)
        if n is None:
            self.logger.info('floor label OCR: could not read the floor number '
                             '(keeping counted floor %s)', self.floor)
            return False
        if n == self.floor:
            self._floor_candidate = None
            self.logger.info('floor label on screen confirms floor %s', n)
            return True
        if self._floor_candidate == n:
            # The same number read on two frames in a row -> trust the screen.
            # (Handles both a missed/skipped floor and the game rolling back
            # to an earlier floor after an auto-restart / 继续挑战.)
            self._floor_candidate = None
            self.logger.warning('floor calibrated from the game screen: %s -> %s '
                                '(confirmed on 2 readings; run tokens reset to %s)',
                                self.floor, n,
                                sum(REWARDS[:max(0, min(n - 1, len(REWARDS)))]))
            self.floor = n
            self.run_tokens = sum(REWARDS[:max(0, min(self.floor - 1, len(REWARDS)))])
            self._write_status('battle', f'floor calibrated to {n}')
            return True
        # A single conflicting reading could be an OCR misread (e.g. 17 -> 以7):
        # remember it and confirm on the next frame before trusting it.
        self._floor_candidate = n
        self.logger.warning('floor label OCR read %s but the counted floor is %s; '
                            're-checking on the next frame before trusting it',
                            n, self.floor)
        return False

    def _try_tap_to_start(self, frame):
        """Click a 'Tap to Start' prompt after a settlement if the game shows one."""
        try:
            res = self.ocr_full(frame)
        except Exception as e:  # noqa: BLE001
            self.logger.warning('Tap-to-Start OCR check failed: %s', e)
            return False
        text = normalize_text(res.get('text', ''))
        low = text.lower()
        hits = ('taptostart' in low or 'taptostar' in low or '点击开始' in text
                or '点击屏幕开始' in text or ('tap' in low and 'start' in low))
        if not hits:
            return False
        target = None
        for line in res.get('lines', []):
            lt = normalize_text(line.get('text', ''))
            ll = lt.lower()
            if ('taptostart' in ll or 'taptostar' in ll or '点击开始' in lt
                    or '点击屏幕' in lt or ('tap' in ll and 'start' in ll)):
                target = line
                break
        if target:
            cx = target['x'] + target['w'] / 2.0
            cy = target['y'] + target['h'] / 2.0
        else:
            cx, cy = 640, 360
        self.logger.warning('Tap-to-Start screen detected; tapping (%d,%d)', cx, cy)
        self._save_frame(frame, self.decisions_dir, 'tap_to_start')
        self.tap(cx, cy, wait=0.4)
        return True

    def _frame_luma(self, frame):
        """Mean luminance of the frame (0 = pure black)."""
        try:
            return float(np.asarray(frame.convert('L')).mean())
        except Exception:  # noqa: BLE001
            return 255.0

    def _wake_screen(self):
        """Wake a black/off screen.  On MuMu a KEYCODE_WAKEUP restores the game picture."""
        try:
            self.adb_shell('input keyevent KEYCODE_WAKEUP', timeout=8)
            self.adb_shell('wm dismiss-keyguard', timeout=8)
            return True
        except BotError as e:
            self.logger.warning('could not wake screen: %s', e)
            return False

    def _bring_game_to_front(self):
        try:
            self.adb_shell(
                'monkey -p com.nhnent.SKQUEST -c android.intent.category.LAUNCHER 1',
                timeout=10)
            return True
        except BotError as e:
            self.logger.warning('could not bring game to front: %s', e)
            return False

    def handle_unknown(self, frame, info):
        if time.time() < self.popup_transition_until:
            # Poll faster while the next popup / summary is fading in.
            self.wait(0.25)
            return
        if self.unknown_since is None:
            self.unknown_since = time.time()
        elapsed = time.time() - self.unknown_since
        if elapsed > self.args.unknown_timeout:
            self._save_frame(frame, self.error_dir, 'unknown_screen')
            raise BotError(f'unrecognized screen for {elapsed:.0f}s')
        # Black screen (MuMu: the game may stay in the foreground while the
        # picture is black; a KEYCODE_WAKEUP restores it).  Try to wake it up;
        # if the game is not in the foreground, bring it back.
        if self._frame_luma(frame) < 6.0:
            now = time.time()
            if now - self._last_wake_try > self.scale(3.0):
                self._last_wake_try = now
                self.logger.warning('black screen (luma %.1f); sending KEYCODE_WAKEUP',
                                    self._frame_luma(frame))
                self._wake_screen()
                if self._game_is_foreground() is False:
                    self.logger.warning('game is not in the foreground; relaunching it')
                    self._bring_game_to_front()
                self.wait(0.5)
            else:
                self.wait(0.3)
            return
        if (time.time() < self.post_settlement_window_until
                and elapsed > self.scale(0.7)
                and time.time() - self._tap_start_try_time > 5.0):
            self._tap_start_try_time = time.time()
            self.unknown_tap_start_checked = True
            if self._try_tap_to_start(frame):
                self.wait(0.3)
                return
        # Entering the event from town/activity hall shows an illustrated
        # "疯狂万神殿" intro screen that stays until the screen is tapped.
        # Its title is stylised enough that full-screen OCR may not read it,
        # so poll with random safe central taps while this window is active.
        if time.time() < self.event_splash_until:
            now = time.time()
            if (elapsed > self.scale(0.5)
                    and now - self.event_splash_last_click > self.scale(1.5)):
                x = self.rng.randint(320, 960)
                y = self.rng.randint(140, 560)
                self.event_splash_last_click = now
                self.logger.info('event intro screen: random tap (%d,%d) to continue', x, y)
                self.tap(x, y)
                self.wait(0.25)
                return
        if elapsed > 4.0 and not self.unknown_foreground_checked:
            self.unknown_foreground_checked = True
            fg = self._game_is_foreground()
            self.logger.info('unrecognised screen for %.0fs; game_in_foreground=%s', elapsed, fg)
            if fg is False:
                self.notify('克鲁赛德战记脚本：游戏似乎已关闭或离开前台',
                            f'第 {self.floor} 层附近未识别画面持续 {elapsed:.0f} 秒。'
                            f'请查看模拟器；脚本会继续等待，若仍无法识别将停止并再次通知。',
                            seconds=15)
        self.wait(0.7)

    # -------------------------------------------------------------------- run
    def _restore_from_prev_status(self):
        """Resume floor / buffs from the previous status.json on re-attach.

        When the bot is restarted in the middle of a run (summary / battle /
        popup on screen) the floor is not known from the command line unless
        --floor was passed explicitly.  The last status.json remembers it
        (plus buffs, debuffs and the reroll counter), so restore those
        instead of restarting the accounting at floor 1.
        """
        if self.args.floor != 1:
            return                       # explicit --floor wins
        try:
            prev = json.loads(self.status_file.read_text(encoding='utf-8-sig'))
        except Exception:  # noqa: BLE001
            return
        try:
            prev_floor = int(prev.get('floor') or 1)
        except (TypeError, ValueError):
            return
        if prev_floor <= 1:
            return
        self.floor = prev_floor
        if not self.buffs:
            self.buffs = {k: int(v) for k, v in (prev.get('buffs') or {}).items()
                          if k in buffdata.BY_ID}
        if not self.debuffs:
            self.debuffs = {k: int(v) for k, v in (prev.get('debuffs') or {}).items()
                            if k in buffdata.BY_ID}
        if not self.args.rerolls_used:
            self.rerolls_used = max(0, int(prev.get('rerolls_used') or 0))
        self.logger.info(
            'resumed from previous status.json: floor=%s buffs=[%s] debuffs=[%s] rerolls=%s',
            self.floor, self._describe_levels('buff'),
            self._describe_levels('debuff'), self.rerolls_used)

    def run(self):
        self.logger.info('=' * 70)
        self.logger.info('CQ Pantheon bot starting; log=%s', self.log_file)
        self.args.adb = resolve_adb(self.args.adb)
        self.args.serial = resolve_serial(self.args.adb, self.args.serial)
        self.logger.info('adb=%s serial=%s', self.args.adb, self.args.serial)
        self.logger.info('args: %s', vars(self.args))
        self.check_adb()
        if getattr(self.args, 'sync_status', False):
            self.sync_status_from_game()
            return 0
        frame = self.capture()
        state, info = self.detector.detect(frame)
        self.logger.info('initial state=%s info=%s', state, info)
        # Restart mid-run (summary / battle / popup on screen) -> restore the
        # floor & buffs remembered in the previous status.json.  Must happen
        # BEFORE _log_state_change, which rewrites status.json.
        if state in ('summary', 'battle', 'popup'):
            self._restore_from_prev_status()
        self._log_state_change(state, info)
        if state == 'summary':
            self.summary_clicked = False
            self.summary_reward_counted = True
            self.run_tokens = sum(REWARDS[:max(0, min(self.floor, len(REWARDS)))])
            self.logger.info('attached at floor %s summary; seeding run_tokens=%s',
                             self.floor, self.run_tokens)
        elif state == 'battle':
            self.summary_clicked = False
            self.summary_reward_counted = False
            self.run_tokens = sum(REWARDS[:max(0, self.floor - 1)])
        else:
            self.run_tokens = sum(REWARDS[:max(0, self.floor - 1)])
        self._write_status(state, 'started')

        while self.running:
            if not self._check_control_files():
                break
            now = time.time()
            if now - self.last_heartbeat > 60:
                self.last_heartbeat = now
                self.logger.info('heartbeat: state=%s floor=%s tokens(run)=%s buffs=%s debuffs=%s',
                                 self.last_state, self.floor, self.run_tokens,
                                 self._describe_levels('buff'), self._describe_levels('debuff'))
            try:
                frame = self.capture()
                state, info = self.detector.detect(frame)
                self._log_state_change(state, info)
                if state == 'battle':
                    if time.time() < self.popup_transition_until:
                        # The fade/fusion animation after a popup still shows
                        # the pause icon; do not mistake it for a real battle.
                        self.logger.debug('post-popup transition looks like battle; polling')
                        self.wait(0.25)
                        continue
                    state, frame, info = self.battle_loop(frame)
                    self._log_state_change(state, info)
                    continue
                elif state == 'popup':
                    self.handle_popup(frame, info)
                elif state == 'revive':
                    self.handle_revive(frame, info)
                elif state == 'spinner':
                    self.handle_spinner(frame, info)
                elif state == 'splash':
                    self.handle_splash(frame, info)
                elif state == 'signin':
                    self.handle_signin(frame, info)
                elif state == 'title':
                    self.handle_title(frame, info)
                elif state == 'summary':
                    self.handle_summary(frame, info)
                elif state == 'select':
                    self.handle_select(frame, info)
                elif state == 'main':
                    self.handle_main(frame, info)
                elif state == 'fail':
                    self.handle_fail(frame, info)
                elif state == 'final_clear':
                    self.handle_fail(frame, info, victory=True)
                elif state == 'town':
                    self.handle_town(frame, info)
                elif state == 'pause':
                    self.handle_pause(frame, info)
                elif state == 'unknown':
                    self.handle_unknown(frame, info)
                else:
                    self.wait(0.2)
                if not self.running:
                    break
                if state != self.last_state and time.time() < self.action_cooldown_until:
                    self.wait(0.2)
            except BotError as e:
                self.logger.error('BOT ERROR: %s', e)
                try:
                    self._save_frame(self.capture(), self.error_dir, 'bot_error')
                except Exception:  # noqa: BLE001
                    pass
                if self._auto_recover(e):
                    continue
                self._fatal_notified = True
                self.notify('克鲁赛德战记脚本：无法继续',
                            f'第 {self.floor} 层附近：{str(e)[:160]}。'
                            f'请查看模拟器。{self.log_hint}',
                            seconds=18)
                self._write_status('error', str(e))
                return 2
            except KeyboardInterrupt:
                self.logger.warning('keyboard interrupt')
                break
            except Exception as e:  # noqa: BLE001
                self.logger.exception('unexpected error: %s', e)
                self._fatal_notified = True
                self.notify('克鲁赛德战记脚本：出现异常',
                            f'第 {self.floor} 层附近：{repr(e)[:160]}。'
                            f'{self.log_hint}',
                            seconds=18)
                try:
                    self._save_frame(self.capture(), self.error_dir, 'unexpected_error')
                except Exception:  # noqa: BLE001
                    pass
                self._write_status('error', repr(e))
                return 3
        # On exit, if we were mid-run, save a bit of state.
        self.logger.info('bot stopped. floor=%s buffs=%s debuffs=%s run_tokens=%s',
                         self.floor, self.buffs, self.debuffs, self.run_tokens)
        # persist decision log for later inspection
        if not getattr(self.args, 'no_log', False):
            try:
                (self.logs_dir / f'decisions_{datetime.now().strftime("%Y%m%d_%H%M%S")}.json').write_text(
                    json.dumps(self.decision_log, ensure_ascii=False, indent=2), encoding='utf-8')
            except Exception:  # noqa: BLE001
                pass
        self._write_status('stopped', 'bot stopped')
        return 0


def build_parser():
    p = argparse.ArgumentParser(description='CQ Crazy Pantheon auto-farm bot')
    p.add_argument('--adb', default=None,
                   help='adb.exe path; autodetected (MuMu / LDPlayer / PATH) when omitted')
    p.add_argument('--serial', default=None,
                   help='device serial; autodetected (first online emulator) when omitted')
    p.add_argument('--floor', type=int, default=1,
                   help='current floor (for reward accounting / attach state)')
    p.add_argument('--buffs', default='', help='seed buffs, e.g. block_speed=1,special_crit=1')
    p.add_argument('--debuffs', default='', help='seed debuffs, e.g. enemy_phys_def=2')
    p.add_argument('--auto-select', action='store_true', help='perform team selection if the select screen is seen')
    p.add_argument('--auto-start', action='store_true',
                   help='click "from scratch" on the event main screen and start a new run')
    p.add_argument('--strict', action='store_true', help='stop on uncertain popup classification')
    p.add_argument('--tap-delay', type=float, default=0.03,
                   help='base seconds between battle tap batches (extra delay is heavy-tailed)')
    p.add_argument('--battle-shot-min', type=float, default=3.0,
                   help='minimum seconds between screenshots during battle')
    p.add_argument('--battle-shot-max', type=float, default=4.0,
                   help='maximum seconds between screenshots during battle')
    p.add_argument('--game-speed', type=float, default=DEFAULT_GAME_SPEED,
                   help='game speed set in 变速齿轮 (default 1; use 3 when gear is on); '
                        'all click/detection '
                        'intervals are divided by this value')
    p.add_argument('--max-rerolls', type=int, default=12,
                   help='maximum number of buff rerolls per run (reroll cost is '
                        'cumulative: 1st=1, 2nd=2, 3rd=3 ... 万神殿积分; the GUI '
                        'takes a points budget instead and converts it to this count)')
    p.add_argument('--rerolls-used', type=int, default=0,
                   help='buff rerolls already used this run (for resuming mid-run)')
    p.add_argument('--jitter', type=int, default=4,
                   help='random pixel offset for non-rectangle buttons; 0 = exact centers')
    p.add_argument('--no-notify', action='store_true',
                   help='disable Windows taskbar/notification warnings')
    p.add_argument('--quiet', '--no-console', '--hide-console', dest='quiet',
                   action='store_true',
                   help='suppress console log output (the log file is still written)')
    p.add_argument('--no-log', '--no-logs', dest='no_log', action='store_true',
                   help='disable all logging (no log file, no decision JSON) and do not '
                        'save screenshots to logs/decisions')
    p.add_argument('--no-result', dest='no_result', action='store_true',
                   help='do not print the per-run result line (floor / coins / rerolls) '
                        'to the console')
    p.add_argument('--sync-status', action='store_true',
                   help='open the in-game 状态窗口 once, refresh buffs/debuffs in '
                        'status.json and exit (needs the event main screen on screen)')
    p.add_argument('--gui-pid', type=int, default=0,
                   help='exit when this GUI process no longer exists (set by the launcher)')
    p.add_argument('--ocr-timeout', type=float, default=45.0)
    p.add_argument('--unknown-timeout', type=float, default=180.0)
    p.add_argument('--no-auto-recover', action='store_true',
                   help='do not auto-restart the game and continue after a fatal error')
    return p


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:  # noqa: BLE001
        pass
    args = build_parser().parse_args()
    bot = Bot(args)
    try:
        rc = bot.run()
    except BotError as e:
        bot.logger.error('fatal: %s', e)
        if not bot._fatal_notified:
            bot._fatal_notified = True
            bot.notify('克鲁赛德战记脚本：无法启动/无法继续',
                       f'{str(e)[:160]}。{bot.log_hint}',
                       seconds=18)
        bot._write_status('fatal', str(e))
        rc = 2
    except Exception as e:  # noqa: BLE001
        bot.logger.exception('fatal unexpected: %s', e)
        if not bot._fatal_notified:
            bot._fatal_notified = True
            bot.notify('克鲁赛德战记脚本：出现异常',
                       f'{repr(e)[:160]}。{bot.log_hint}',
                       seconds=18)
        bot._write_status('fatal', repr(e))
        rc = 3
    if not args.quiet:
        print('BOT EXIT', rc)
    return rc


if __name__ == '__main__':
    sys.exit(main())
