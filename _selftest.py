# -*- coding: utf-8 -*-
"""Quick self-test for the new adb autodetect + resolution mapping."""
import sys, logging
sys.path.insert(0, r'C:\Users\ShuuGanko\Desktop\cq_rogue')
import bot
from PIL import Image

adb = bot.resolve_adb(None)
print('resolved adb:', adb)
serial = bot.resolve_serial(adb, None)
print('resolved serial:', serial)

class Dummy:
    pass

d = Dummy()
d._screen_size = None
d._fit = None
d.logger = logging.getLogger('selftest')

# 960x540 device screenshot -> 1280x720 base frame
img = Image.new('RGB', (960, 540), (10, 20, 30))
out = bot.Bot._normalize_frame(d, img)
print('normalized size:', out.size, 'fit:', d._fit)
assert out.size == (1280, 720)
print('dev_xy(640,360) ->', bot.Bot._dev_xy(d, 640, 360))
print('dev_xy(1280,720) ->', bot.Bot._dev_xy(d, 1280, 720))
assert bot.Bot._dev_xy(d, 640, 360) == (480, 270)

# odd aspect ratio (e.g. 2400x1080 phone) -> letterboxed
d2 = Dummy(); d2._screen_size = None; d2._fit = None; d2.logger = logging.getLogger('t')
img2 = Image.new('RGB', (2400, 1080), (0, 0, 0))
out2 = bot.Bot._normalize_frame(d2, img2)
print('2400x1080 ->', out2.size, 'fit:', d2._fit)
print('dev_xy(640,360) ->', bot.Bot._dev_xy(d2, 640, 360))
print('ALL OK')
