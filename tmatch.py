# -*- coding: utf-8 -*-
"""Numpy implementation of cv2.matchTemplate(..., TM_CCOEFF_NORMED).

The bot only needs this one OpenCV function, while cv2 costs ~45 MB in the
onefile exe (cv2.pyd + bundled ffmpeg dll).  This module reimplements it with
numpy FFT correlation + integral images.
"""
from __future__ import annotations

import numpy as np


def _window_sum(a: np.ndarray, h: int, w: int) -> np.ndarray:
    """Sum over every h x w window of `a` (valid mode) via an integral image."""
    H, W = a.shape
    cs = np.zeros((H + 1, W + 1), np.float64)
    cs[1:, 1:] = a.cumsum(axis=0).cumsum(axis=1)
    return (cs[h:, w:] - cs[:H - h + 1, w:]
            - cs[h:, :W - w + 1] + cs[:H - h + 1, :W - w + 1])


def match_ccoeff_normed(image: np.ndarray, tpl: np.ndarray) -> np.ndarray:
    """Same contract as cv2.matchTemplate(image, tpl, cv2.TM_CCOEFF_NORMED).

    image : HxW or HxWxC (uint8 / float)
    tpl   : hxw or hxwxC, same channel count as image
    Returns (H-h+1) x (W-w+1) float32 result map with values in [-1, 1].
    """
    I = np.asarray(image, dtype=np.float32)
    T = np.asarray(tpl, dtype=np.float32)
    if I.ndim == 2:
        I = I[:, :, None]
    if T.ndim == 2:
        T = T[:, :, None]
    H, W, C = I.shape
    h, w, _ = T.shape
    if h > H or w > W:
        return np.zeros((0, 0), np.float32)

    n = float(h * w)
    out = np.zeros((H - h + 1, W - w + 1), np.float64)
    den_i = np.zeros((H - h + 1, W - w + 1), np.float64)
    den_t = 0.0

    for c in range(C):
        Ic = np.asarray(I[:, :, c], dtype=np.float64)
        Tc = np.asarray(T[:, :, c], dtype=np.float64)
        sT = float(Tc.sum())
        sTT = float((Tc * Tc).sum())
        den_t += sTT - sT * sT / n

        sI = _window_sum(Ic, h, w)
        sII = _window_sum(Ic * Ic, h, w)
        den_i += sII - sI * sI / n

        f_img = np.fft.rfft2(Ic)
        f_tpl = np.fft.rfft2(Tc[::-1, ::-1], s=(H, W))
        conv = np.fft.irfft2(f_img * f_tpl, s=(H, W))
        out += conv[h - 1:, w - 1:] - sI * sT / n

    den = np.sqrt(np.maximum(den_i, 0.0) * max(den_t, 0.0))
    res = np.zeros_like(out)
    valid = den > 1e-9
    res[valid] = out[valid] / den[valid]
    return np.clip(res, -1.0, 1.0).astype(np.float32)
