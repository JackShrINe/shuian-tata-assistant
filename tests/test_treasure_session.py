# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the shared capture and input loop with a clock and inert gestures."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import json
import numpy as np
from PIL import Image

from treasure.inventory import Inventory
from treasure.pipeline import Scene, RecognitionIssue
from treasure.vision import Board
from treasure_tab import highlights, percent
import wechat_treasure as wt


def scene(opened=(), stage=4, offset=0, n=5):
    cells = ['.' if i in opened else '?' for i in range(n*n)]
    pieces = [dict(w=1, h=2, count=1)]
    inventory = Inventory((120, 10, 80, 60), pieces, [], [], stage, 1.0)
    board = Board(n, (110+offset, 90, 100, 100), cells, [], [], 8, .95)
    evidence = ''.join(cells)
    return Scene(inventory, board, cells, pieces, str((stage, offset, evidence)), [],
                 evidence, (100+offset, 0, 120, 200))


class Game:
    def __init__(self):
        self.t = 0.
        self.frames = 0
        self.clicks = []
        self.events = []
        self.age = 0.
        self.expire = False
        self.observe = False
        self.stop = SimpleNamespace(is_set=lambda: self.frames > 70, wait=self.wait)

    def wait(self, interval):
        self.t += interval
        return self.stop.is_set()

    def raw_capture(self):
        self.frames += 1
        self.frame_time = self.t-self.age
        return Image.new('RGB', (240, 200))

    def gesture(self, x, y, before_input):
        if self.expire:
            self.t += 1
        if before_input():
            self.clicks.append((self.frames, x, y))
            return True
        return False

    def go(self, snapshots, limit=2):
        clock = SimpleNamespace(perf_counter=lambda: self.t)

        def analyse(_image):
            reading = snapshots(self)
            if isinstance(reading, Exception):
                raise reading
            return reading

        with patch.object(wt, 'time', clock), patch.object(wt, 'analyse', analyse):
            wt.run(self, lambda k, v: self.events.append((k, v)), limit=limit)


class TreasureSessionTests(unittest.TestCase):
    def setUp(self):
        self.game = Game()

    def test_observation_never_clicks_or_resolves_unchanged_board(self):
        self.game.observe = True
        with patch.object(wt, 'calculate', wraps=wt.calculate) as solver:
            self.game.go(lambda g: scene())
            solver.assert_called_once()
        self.assertFalse(self.game.clicks)

    def test_confirm_and_resolve_again_even_after_last_click(self):
        def played(g):
            return scene([((y-100)//20)*5 + (x-120)//20 for _, x, y in g.clicks])
        with patch.object(wt, 'calculate', wraps=wt.calculate) as solver:
            self.game.go(played)
        self.assertEqual(solver.call_count, 3)
        self.assertEqual(len(self.game.clicks), 2)
        self.assertEqual(self.game.clicks[0], (4, 140, 120))
        self.assertGreaterEqual(self.game.clicks[1][0], 9)
        self.assertIn('上限', self.game.events[-1][1])

    def test_pending_cannot_be_confirmed_by_unrelated_cell(self):
        for extra in ([], [0]):
            game = Game()
            with self.assertRaisesRegex(ValueError, '未确认目标格'):
                game.go(lambda g: scene(extra if g.clicks else []))
            self.assertEqual(len(game.clicks), 1)

    def test_obscured_tile_gives_displayable_partial_result_no_clicks(self):
        shown = scene()
        shown.board.cells[2] = '!'
        with self.assertRaisesRegex(ValueError, '反馈截图'):
            self.game.go(lambda g: RecognitionIssue('请玩家点击或反馈截图', shown.inventory, shown.board))
        view = self.game.events[-1][1]
        self.assertIs(view.reading.inventory, shown.inventory)
        self.assertEqual(view.reading.board.cells[2], '!')
        self.assertFalse(self.game.clicks)

    def test_stage_change_or_relocated_board_before_delivery_disarms(self):
        for changed in (scene(stage=5), scene(offset=10), scene(n=6)):
            game = Game()
            with self.assertRaisesRegex(ValueError, '已换关'):
                game.go(lambda g: scene() if g.frames < 4 else changed)
            self.assertFalse(game.clicks)

    def test_sudden_reset_without_title_stops(self):
        with self.assertRaisesRegex(ValueError, '已换关'):
            self.game.go(lambda g: scene([0] if g.frames < 4 else [], stage=None))
        self.assertFalse(self.game.clicks)

    def test_age_checked_at_send_and_after_guard(self):
        for age in (1, 0):
            game = Game()
            game.age, game.expire = age, not age
            with self.assertRaisesRegex(ValueError, '过期'):
                game.go(lambda g: scene())
            self.assertFalse(game.clicks)

    def test_cancel_after_solve(self):
        original = wt.calculate
        def cancel(*args, **kwargs):
            result = original(*args, **kwargs)
            self.game.stop.is_set = lambda: True
            return result
        with patch.object(wt, 'calculate', cancel):
            self.game.go(lambda g: scene())
        self.assertFalse(self.game.clicks)

    def test_limit_and_coordinates(self):
        for limit in (False, 0, 31, 1.1):
            with self.assertRaises(ValueError):
                self.game.go(lambda g: scene(), limit)
        self.assertEqual(self.game.frames, 0)
        with self.assertRaises(ValueError):
            wt._target(scene([1]), 1, (240, 200))
        with self.assertRaises(ValueError):
            wt._target(scene(), 1, (200, 200))

    def test_screenshot_strips_sidebar_and_preserves_viewport(self):
        with TemporaryDirectory() as temp:
            filename = Path(temp)/'测试.json'
            view = wt.View(np.zeros((200, 240, 3), np.uint8), scene())
            view.save(filename)
            self.assertEqual(json.loads(filename.read_text('utf-8'))['viewport'], [100, 0, 120, 200])
            with Image.open(filename.with_suffix('.png')) as image:
                self.assertEqual(image.size, (120, 200))

    def test_highlight_ties_and_avoid_false_100_percent(self):
        self.assertEqual(highlights('?K?H??.?', [1, 0, .4, 1, .6, .6, 0, 0]), ({0,1}, {4,5}))
        self.assertEqual(highlights('?.?', [0, 0, 0]), (set(), set()))
        self.assertEqual(percent(1), '100%')
        for small in (True, False):
            self.assertNotEqual(percent(.9999999, small), '100%')
            self.assertNotEqual(percent(.00001, small), '0%')
