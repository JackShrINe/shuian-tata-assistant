# SPDX-License-Identifier: GPL-3.0-only
"""Find the fishing surface in a client screenshot and confirm it against game controls."""
from functools import lru_cache

import cv2
import numpy as np

from .config import ROOT
from .vision import Detector


@lru_cache(maxsize=1)
def _detector():
    return Detector(ROOT / "assets/templates")


def _spans(mask):
    transitions = np.diff(np.r_[False, mask, False].astype(np.int8))
    return zip(np.flatnonzero(transitions == 1), np.flatnonzero(transitions == -1))


def _row_edges(image, left, right):
    """Strong horizontal seams include window chrome and the game canvas boundaries."""
    stripe = image[:, left:right]
    differences = cv2.absdiff(stripe[1:], stripe[:-1]).max(axis=2).mean(axis=1)
    ordered = np.argsort(differences)[::-1]
    edges = [0, len(image)]
    for i in ordered:
        y = int(i) + 1
        if differences[i] < 12 or len(edges) >= 35:
            break
        if all(abs(y - edge) > 2 for edge in edges):
            edges.append(y)
    colored = stripe.max(axis=2).astype(np.int16) - stripe.min(axis=2) > 30
    for start, end in _spans(colored.mean(axis=1) > .08):
        if end - start > len(image) * .35:
            edges.extend((int(start), int(end)))
    return sorted(set(edges))


def _candidates(image):
    height, width = image.shape[:2]
    # Work in a capped resolution for seams only. Classification uses original pixels.
    scale = min(1.0, 900 / max(height, width))
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    h, w = small.shape[:2]
    chroma = small.max(axis=2).astype(np.int16) - small.min(axis=2)
    color_fraction = (chroma > 30).mean(axis=0)
    spans = {(0, w)}
    for threshold in (.08, .22, .35):
        columns = color_fraction > threshold
        for left, right in _spans(columns):
            if .30 * h < right - left <= .65 * h:
                spans.add((int(left), int(right)))
    candidates = {}
    for left, right in spans:
        cw = right - left
        if not .30 * h < cw <= .65 * h:
            continue
        # A WeChat title bar spans the entire game column, including with its
        # services sidebar open. The dark bottom strip belongs to the game.
        stripe = small[:, left:right]
        white = (stripe.min(axis=2) > 235) & ((stripe.max(axis=2)-stripe.min(axis=2)) < 15)
        rows = white.mean(axis=1) > .55
        for start, end in _spans(rows):
            # Toolbar text can split the white header into two white bands.
            # Don't stop above the second band.
            if np.count_nonzero(rows[end:end+round(.025*h)]) > .01*h:
                continue
            if start < .05*h and .018*h < end-start < .12*h and 1.72 < (h-end)/cw < 1.89:
                box = (round(left*width/w), round(end*height/h), round(right*width/w), height)
                candidates[box] = -1
        edges = _row_edges(small, left, right)
        # Full game (including the bottom in-game bar) is about 9:16.
        for top in edges:
            for bottom in edges:
                ratio = (bottom - top) / cw
                if not 1.735 < ratio < 1.85:
                    continue
                box = (round(left*width/w), round(top*height/h),
                       round(right*width/w), round(bottom*height/h))
                priority = abs(ratio - 598/336)
                candidates[box] = min(priority, candidates.get(box, priority))
    # If the title bar is visible, game animations must not shift the crop
    # to a stronger in-game seam or to a stroke of the title itself.
    bars = [(box, p) for box, p in candidates.items() if p < 0]
    return bars or sorted(candidates.items(), key=lambda item: item[1])


def locate_fishing_crop(frame, detector=None):
    """Return (x, y, width, height) relative to the client. Refuse unconfirmed scenes."""
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3 or min(frame.shape[:2]) < 100:
        raise ValueError("游戏窗口画面不完整，请打开钓鱼页面。")
    image = frame[:, :, :3]
    detector = detector or _detector()
    winner = None
    best_score = 0.0
    for (left, top, right, bottom), priority in _candidates(image):
        obs, normalized = detector.detect(image[top:bottom, left:right])
        if obs.state == "UNKNOWN":
            continue
        if priority < 0:
            return left, top, right-left, bottom-top
        if obs.confidence < .74:
            continue
        # A template may match anywhere inside the detector's tolerance. Prefer
        # the crop which puts the control at its registered position.
        names = {"IDLE": ("idle",), "WAIT": ("wait",), "BITE": ("bite",),
                 "TIMING": ("cap", "cap_left"),
                 "RESULT": ("claim_title",) if obs.variant == "claim" else ("weight",)}
        scores = []
        for name in names[obs.state]:
            template, (x1, y1, x2, y2), pad = detector.templates[name]
            roi = normalized[y1-pad:y2+pad, x1-pad:x2+pad]
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED))
            scores.append(score - .012 * (abs(x-pad) + abs(y-pad)))
        score = max(scores)
        if score > best_score:
            best_score = score
            winner = (left, top, right-left, bottom-top)
    if winner is None:
        raise ValueError("请进入钓鱼页面，待钓鱼按钮或结算画面出现后再试。")
    return winner
