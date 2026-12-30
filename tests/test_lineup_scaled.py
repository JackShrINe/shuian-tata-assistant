"""Offline fractional-DPI and animated lineup regressions. No game input."""
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

import wechat_lineups as lineup


def formation(width, height, *, omit=None):
    gray = np.zeros((755, 432), np.uint8)
    for name, x, y in [('formation',36,440), ('all',11,637)]:
        if name == omit:
            continue
        patch = lineup._icon(name)
        h, w = patch.shape
        gray[y:y+h, x:x+w] = patch
    gray = cv2.resize(gray, (width, height), interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


class ScaledLineupTests(unittest.TestCase):
    def test_fractional_dpi_requires_both_controls(self):
        for w, h in [(625,1113), (616,1149), (400,674)]:
            with self.subTest(size=(w,h)):
                frame = formation(w,h)
                self.assertEqual(lineup.canonical(frame).shape, (622,356,3))
                for missing in ('all','formation'):
                    with self.assertRaisesRegex(RuntimeError, '比例异常'):
                        lineup.canonical(formation(w,h,omit=missing))
                untrimmed = np.pad(frame, ((66,0),(0,0),(0,0)),constant_values=255)
                with self.assertRaisesRegex(RuntimeError, '比例异常'):
                    lineup.canonical(untrimmed)
                with self.assertRaisesRegex(RuntimeError, '比例异常'):
                    lineup.canonical(frame[::-1])

    def test_native_rack_sampling_and_reverse_coordinates(self):
        width, height = 625,1113
        raw = np.full((height,width,3), 240, np.uint8)
        for left in (10,69,128,187,245):
            for dx in (0,51):
                # A one-pixel edge can be lost when downscaling both rows.
                x = round((left+dx)*width/356)
                raw[680:910,x] = 0
        small = cv2.resize(raw, (356,622), interpolation=cv2.INTER_CUBIC)
        self.assertEqual(lineup._card_columns(raw), [10,69,128,187,245])
        auto = Mock(sprites={'a':'one'},rack_frame=(small,raw))
        auto.portraits.identify.return_value = ('one',12)
        self.assertEqual(lineup.cards356(auto,small,{'one'}), {'one':(35,416)})
        self.assertGreater(auto.portraits.identify.call_args.args[0].shape[1],70)
        # A new frame must never be paired with an earlier native crop.
        auto.portraits.identify.reset_mock()
        self.assertEqual(lineup.cards356(auto,np.full_like(small,220),{'one'}), {})
        auto.portraits.identify.assert_not_called()
        box = (0,66,width,66+height)
        self.assertEqual(lineup.to_client(box,(35,416)), (61,810))
        self.assertEqual(lineup.to_client(box,lineup.slot356(14)), (437,506))

    def test_one_swaying_unit_must_beat_all_competitors(self):
        rng = np.random.default_rng(4070)
        frames = np.full((20,182,186,3), 125, np.uint8)
        board = [None]*5+[str(i) for i in range(15)]+[None]*5
        library = {None:np.full((1,26,26,3),125,np.uint8)}
        for i, name in enumerate(board):
            if name is None:
                continue
            tile = rng.integers(0,256,(13,13,3),dtype=np.uint8).repeat(2,0).repeat(2,1)
            library[name] = tile[None]
            if i != 14:
                lineup.slot_images(frames,i)[:] = tile
            else:
                for j, dx in enumerate([-2,-1,1,2]):
                    lineup.slot_images(frames[j::4],i,dx,0)[:] = tile

        def recognize():
            return lineup.recognize_slots(frames,library,lambda:None)
        self.assertEqual(recognize(),board)
        library['rival'] = library[board[14]].copy()
        with self.assertRaisesRegex(RuntimeError, '未认清'):
            recognize()
        del library['rival']
        # Contradict one phase with an exact match for a different unit.
        lineup.slot_images(frames[:1],14)[:] = library[board[10]]
        with self.assertRaisesRegex(RuntimeError, '未认清'):
            recognize()
