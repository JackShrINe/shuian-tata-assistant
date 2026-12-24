# SPDX-License-Identifier: GPL-3.0-only
# tt_toolbox navigation.py, extracted locate()
import cv2
def locate(gray, template, bounds, threshold=.86, *, lit=False):
    x, y, right, bottom = bounds
    height, width = template.shape
    if width > right - x or height > bottom - y:
        return None
    view = gray[y:bottom, x:right]
    _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(view, template, cv2.TM_CCOEFF_NORMED))
    if score < threshold:
        return None
    if lit and view[dy:dy+height, dx:dx+width][template >= 212].mean() < 180:
        return None
    return x + dx + width // 2, y + dy + height // 2
