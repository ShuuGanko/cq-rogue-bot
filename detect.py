# -*- coding: utf-8 -*-
"""Screen-state detection for the CQ Pantheon bot (1280x720 game frame).

Template matching is done with tmatch.match_ccoeff_normed (numpy FFT) —
same numbers as cv2.matchTemplate(TM_CCOEFF_NORMED), but lets the onefile
exe drop the ~45MB OpenCV dependency.
"""
import os

import numpy as np
from PIL import Image

import tmatch

# Fixed-position UI templates: restricting the search area keeps detect()
# fast now that matching is numpy FFT based (verified against 140 saved
# screenshots: main_start always at (60,208); battle_pause at (1218,8)).
MAIN_START_REGION = (20, 170, 340, 330)
BATTLE_PAUSE_REGION = (1150, 0, 1280, 100)
SELECT_VS_REGION = (480, 10, 800, 250)


class Detector:
    def __init__(self, template_dir):
        self.tdir = template_dir
        self.tpls = {}
        for name in ['main_start', 'select_vs', 'battle_pause', 'popup_confirm',
                     'summary_next', 'summary_fail_title', 'town_shop',
                     'pause_menu', 'pause_continue', 'buff_reroll_btn',
                     'summary_next_disabled', 'event_icon', 'exit_confirm',
                     'event_splash', 'signin_tab', 'game_title']:
            p = os.path.join(template_dir, name + '.png')
            if os.path.exists(p):
                # BGR layout (same as the old cv2.imread path)
                rgb = np.asarray(Image.open(p).convert('RGB'))
                self.tpls[name] = np.ascontiguousarray(rgb[:, :, ::-1])

    @staticmethod
    def to_bgr(pil_image):
        return np.ascontiguousarray(np.asarray(pil_image.convert('RGB'))[:, :, ::-1])

    @staticmethod
    def color_frac(img_bgr, box, rgb, tol=25):
        x1, y1, x2, y2 = box
        reg = img_bgr[y1:y2, x1:x2].astype(np.int16)
        target = np.array(rgb[::-1], dtype=np.int16)  # RGB -> BGR
        d = np.abs(reg - target).max(axis=2)
        return float((d <= tol).mean())

    @staticmethod
    def blue_dom_frac(img_bgr, box, margin=4):
        """Fraction of pixels where blue is clearly the dominant channel.

        The active "下一个区域" button is lavender/purple, so this stays true
        even when the whole summary is darkened by the buff-fusion overlay.
        The inactive button is warm gray (B is not dominant)."""
        x1, y1, x2, y2 = box
        reg = img_bgr[y1:y2, x1:x2].astype(np.int16)
        b, g, r = reg[:, :, 0], reg[:, :, 1], reg[:, :, 2]
        return float(((b > g + margin) & (b > r + margin)).mean())

    @staticmethod
    def spinner_present(img_bgr):
        """Green circular loading spinner (e.g. after tapping 退出 -> 确定).

        The spinner sits in the centre of a dimmed screen: bright green pixels
        in a ring + a dark box (mean luma < 60).  The green buff-card block is
        much brighter (~88), so the luma test separates the two.
        """
        reg = img_bgr[340:415, 600:700].astype(np.int16)
        b, g, r = reg[:, :, 0], reg[:, :, 1], reg[:, :, 2]
        green = ((g > 120) & (g - r > 40) & (g - b > 40)).mean()
        if green < 0.05:
            return False
        return float(reg.mean()) < 60.0

    def match(self, img_bgr, name, region=None, score_only=False):
        tpl = self.tpls.get(name)
        if tpl is None:
            return 0.0, None
        if region:
            x1, y1, x2, y2 = region
            sub = img_bgr[y1:y2, x1:x2]
        else:
            sub = img_bgr
            x1 = y1 = 0
        if sub.shape[0] < tpl.shape[0] or sub.shape[1] < tpl.shape[1]:
            return 0.0, None
        res = tmatch.match_ccoeff_normed(sub, tpl)
        if res.size == 0:
            return 0.0, None
        flat = int(np.argmax(res))
        my, mx_ = divmod(flat, res.shape[1])
        score = float(res[my, mx_])
        if score_only:
            return score, None
        return score, (int(mx_ + x1), int(my + y1))

    def detect(self, image):
        """Return (state, info dict).

        image may be a PIL RGB image or a BGR numpy array.
        States: popup, summary, select, main, battle, unknown.
        """
        if not isinstance(image, np.ndarray):
            img = self.to_bgr(image)
        else:
            img = image

        info = {'scores': {}, 'colors': {}}
        # 1) buff/debuff popup: cyan confirm button (exact-ish color + template)
        cf = self.color_frac(img, (1020, 545, 1155, 601), (74, 203, 231), 22)
        sc, _ = self.match(img, 'popup_confirm', region=(980, 520, 1180, 625), score_only=True)
        info['colors']['confirm_cyan'] = cf
        info['scores']['popup_confirm'] = round(sc, 3)
        if cf >= 0.45 and sc >= 0.65:
            return 'popup', info

        # 1b) 勇士复活 confirmation dialog: cyan 确认 button centred on a dimmed
        #     summary screen (same colour as the buff confirm button).
        rv = self.color_frac(img, (640, 528, 860, 590), (74, 203, 231), 22)
        info['colors']['revive_cyan'] = rv
        if rv >= 0.30:
            if self.spinner_present(img):
                # the 退出确认 dialog (same cyan button position) with a green
                # loading spinner on top -> loading / stuck, not a revive
                return 'spinner', info
            return 'revive', info

        # 2) defeat summary ("STAGE FAIL") and clear summary
        sc, _ = self.match(img, 'summary_fail_title', region=(300, 40, 1000, 200),
                           score_only=True)
        info['scores']['summary_fail'] = round(sc, 3)
        if sc >= 0.72:
            return 'fail', info

        # 3) floor-clear summary: active next-area button.  Do not use an
        # absolute lavender threshold: the buff-fusion overlay darkens the
        # whole summary screen and made the active button look like the
        # inactive one.  Blue dominance survives the dimming; the real
        # disabled button (and the failure screen) is beige/warm.
        rf = self.color_frac(img, (657, 598, 885, 670), (156, 138, 214), 22)
        bf = self.blue_dom_frac(img, (657, 598, 885, 670))
        sc, _ = self.match(img, 'summary_next', region=(620, 570, 920, 690), score_only=True)
        info['colors']['next_lavender'] = rf
        info['colors']['next_blue_frac'] = bf
        info['scores']['summary_next'] = round(sc, 3)
        if bf >= 0.40 and sc >= 0.65:
            return 'summary', info

        # 3b) final victory settlement: identical layout, but "下一个区域"
        # is inactive (the same disabled button seen on the failure summary).
        # The failure title is matched above, so this catches the win screen
        # without depending on OCR of the big title.
        sc_dis, _ = self.match(img, 'summary_next_disabled', region=(620, 570, 920, 690),
                               score_only=True)
        info['scores']['summary_next_disabled'] = round(sc_dis, 3)
        if sc_dis >= 0.80 and bf < 0.15:
            return 'final_clear', info

        # 4) character selection
        sc, loc = self.match(img, 'select_vs', region=SELECT_VS_REGION)
        info['scores']['select_vs'] = round(sc, 3)
        if sc >= 0.75:
            return 'select', info

        # 5) event main menu
        sc, loc = self.match(img, 'main_start', region=MAIN_START_REGION)
        info['scores']['main_start'] = round(sc, 3)
        if sc >= 0.75:
            return 'main', info

        # 6) town screen
        sc, loc = self.match(img, 'town_shop', region=(0, 540, 250, 720))
        info['scores']['town_shop'] = round(sc, 3)
        if sc >= 0.75:
            return 'town', info

        # 7) in-battle pause menu (used to distinguish a real party wipe
        #    from a false alarm in the HP-bar detector)
        sc, _ = self.match(img, 'pause_continue', region=(450, 200, 860, 345),
                           score_only=True)
        info['scores']['pause_continue'] = round(sc, 3)
        if sc >= 0.80:
            return 'pause', info

        # 8) battle (pause button, fixed top-right corner)
        sc, loc = self.match(img, 'battle_pause', region=BATTLE_PAUSE_REGION)
        info['scores']['battle_pause'] = round(sc, 3)
        if sc >= 0.70:
            return 'battle', info

        # 9) 疯狂万神殿 "TAP TO START" intro splash (shown after entering the
        #    event from town / activity hall).  Fixed full-screen illustration
        #    with the stylised 疯狂万神殿 title + TAP TO START; tap to continue.
        sc, _ = self.match(img, 'event_splash', region=(350, 380, 980, 720),
                           score_only=True)
        info['scores']['event_splash'] = round(sc, 3)
        if sc >= 0.75:
            return 'splash', info

        # 10) 签到奖励 (每日签到 / 每日三次) page: an off-path event window
        #     (both tabs share the left sidebar '签到奖励' calendar tab).
        #     The bot closes it with its X button and continues.
        sc, _ = self.match(img, 'signin_tab', region=(0, 0, 400, 250),
                           score_only=True)
        info['scores']['signin'] = round(sc, 3)
        if sc >= 0.75:
            return 'signin', info

        # 11) 《克鲁赛德战记》 game title screen ("TAP TO START") — shows after
        #     the game restarts; tap anywhere to enter the lobby.
        sc, _ = self.match(img, 'game_title', region=(200, 280, 1120, 500),
                           score_only=True)
        info['scores']['game_title'] = round(sc, 3)
        if sc >= 0.75:
            return 'title', info

        return 'unknown', info

    def find_template(self, img_bgr, name, region=None, thresh=0.78):
        sc, loc = self.match(img_bgr, name, region=region)
        if loc is not None and sc >= thresh:
            tpl = self.tpls[name]
            return (loc[0] + tpl.shape[1] // 2, loc[1] + tpl.shape[0] // 2, sc)
        return None
