# SPDX-License-Identifier: GPL-3.0-only
"""One bound WeChat window. Offline analysis has no input path."""
from dataclasses import asdict, dataclass
from pathlib import Path
import json
import time
import cv2
import numpy as np

from treasure.pipeline import (ActionGate, RecognitionIssue, Scene, Stability,
                               analyse, calculate, fingerprint, recommend)
from treasure.solver import Result, SolveLimit
from treasure.viewport import game_viewport


@dataclass
class View:
    image: np.ndarray
    reading: Scene | RecognitionIssue
    result: Result | None = None
    note: str = ''

    def surface(self):
        rect = getattr(self.reading, 'viewport', None) or game_viewport(self.image)
        x, y, w, h = rect
        return self.image[y:y+h, x:x+w], rect

    def save(self, path):
        image, rect = self.surface()
        scene = self.reading
        data = dict(viewport=rect, note=self.note,
                    inventory=scene.inventory.to_dict() if scene.inventory else None,
                    board=scene.board.to_dict() if scene.board else None,
                    cells=getattr(scene, 'cells', None),
                    remaining_unlocated=getattr(scene, 'remaining', None),
                    result=asdict(self.result) if self.result else None)
        text = json.dumps(data, indent=2, ensure_ascii=False, default=lambda n: n.item())
        ok, pixels = cv2.imencode('.png', image)
        if not ok:
            raise ValueError('截图保存失败')
        Path(path).with_suffix('.png').write_bytes(pixels.tobytes())
        Path(path).write_text(text, encoding='utf-8')


def from_file(path, stop):
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('图片读取失败')
    try:
        scene = analyse(image)
        return View(image, scene, calculate(scene, stop=stop))
    except RecognitionIssue as issue:
        return View(image, issue, note=str(issue))


def _target(scene, index, size):
    x, y = map(round, scene.board.center(index))
    bx, by, bw, bh = scene.board.box
    vx, vy, vw, vh = scene.viewport
    if (scene.board.cells[index] != '?' or
            not 0 <= vx <= bx < x < bx+bw <= vx+vw <= size[0] or
            not 0 <= vy <= by < y < by+bh <= vy+vh <= size[1]):
        raise ValueError('格子位置异常，请重新识别棋盘')
    return x, y


def run(session, emit, *, limit=10):
    """Publish stable views. A paid input requires a fresh, matching post-solve frame."""
    if type(limit) is not int or not 1 <= limit <= 30:
        raise ValueError('挖掘上限应为 1 到 30 次')
    stop = session.stop
    auto = not session.observe
    stable, gate = Stability(), ActionGate(limit)
    cached = result = last_view = initial = previous = pending = error_since = None
    stage = None
    last_stable = time.perf_counter()

    def publish(view, key):
        nonlocal last_view
        if key != last_view:
            emit('treasure', view)
            last_view = key

    def step():
        nonlocal cached, result, initial, previous, pending, stage, error_since, last_stable
        raw = session.raw_capture()
        captured = session.frame_time
        image = cv2.cvtColor(np.asarray(raw), cv2.COLOR_RGB2BGR)
        now = time.perf_counter()
        if stop.is_set():
            return False
        try:
            scene = analyse(image)
            if not stable.observe(scene, fingerprint(image, scene)):
                publish(View(image, scene, note='正在确认棋盘…'), ('wait', scene.key))
                return True
            last_stable = now
            if auto:
                # A title may be unreadable. A board reset still ends this run.
                if initial is None:
                    initial = scene
                if (scene.board.n != initial.board.n or
                        any(abs(a-b) > 8 for a, b in zip(initial.viewport, scene.viewport)) or
                        any(abs(a-b) > 8 for a, b in zip(initial.board.box, scene.board.box)) or
                        (stage and scene.inventory.stage and stage != scene.inventory.stage) or
                        (previous and any(a == '.' and b == '?' for a, b in zip(previous, scene.evidence_key)))):
                    raise ValueError('已换关或棋盘位置发生变化，请核对后再启动')
                stage = stage or scene.inventory.stage
                previous = scene.evidence_key
            if auto and pending is not None and scene.board.cells[pending] == '?':
                # A different tile opening is not an acknowledgement of our click.
                publish(View(image, scene, note='等待目标格打开…'), ('pending', scene.key))
                return True
            if cached != scene.key:
                publish(View(image, scene, note='正在计算推荐位置…'), ('solve', scene.key))
                result = calculate(scene, stop=stop)
                cached = scene.key
                error_since = None
                publish(View(image, scene, result), ('ready', scene.key))
                return True
        except RecognitionIssue as issue:
            stable.clear()
            if error_since is None:
                error_since = now
            publish(View(image, issue, note=str(issue)), ('issue', str(issue)))
            if auto and now-error_since >= 2.5:
                raise ValueError(str(issue)) from issue
            return True
        except SolveLimit as issue:
            publish(View(image, scene, note=str(issue)), ('limit', scene.key))
            raise

        error_since = None
        publish(View(image, scene, result), ('ready', scene.key))
        if not auto:
            return True
        now = time.perf_counter()
        if gate.pending is not None and now-gate.at < 1.2:
            return True
        index, _, reason = recommend(scene, result)
        if index is None or gate.sent >= limit:
            message = reason if index is None else f'已挖 {gate.sent} 次，达到本次上限'
            emit('status', message)
            emit('log', message)
            return False
        if not gate.check(scene.evidence_key, now):
            return True
        x, y = _target(scene, index, raw.size)

        def current():
            return not stop.is_set() and time.perf_counter()-captured <= .65

        if not current() or not session.gesture(x, y, before_input=current):
            if stop.is_set():
                return False
            raise ValueError('画面已过期，请检查窗口后重试')
        gate.commit(scene.evidence_key, time.perf_counter())
        pending = index
        stable.clear()
        cached = None
        row, col = divmod(index, scene.board.n)
        message = f'已挖第 {row+1} 行第 {col+1} 列 · {gate.sent}/{limit}，正在复查'
        emit('status', message)
        emit('log', message)
        publish(View(image, scene, note='等待挖掘结果…'), ('sent', gate.sent))
        return True

    emit('status', '自动挖宝 · 等待稳定画面' if auto else '正在观察 · 不点击')
    while not stop.is_set():
        now = time.perf_counter()
        if gate.pending is not None and now-gate.at > 8:
            raise ValueError('8 秒内未确认目标格已挖开，已停止以免重复消耗')
        if auto and now-last_stable > 12:
            raise ValueError('棋盘持续变化，已停止点击')
        if not step() or stop.wait(.24):
            break
