"""Offline WeChat fishing checks. Use only synthetic frames and mock input."""
import sys
import threading
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fishing_adb as fish
from visual import BlankFrame

_, _, Detector, _, _ = fish.components()
from fisher.phase import PhaseClock
from fisher.vision import Observation


def timing_frame(detector):
    # One visible end cap, shifted 11 px right and 12 px down. During a
    # button flash only 13% of the button area is purple. No player images.
    image = np.full((598, 336, 3), (225, 215, 130), np.uint8)
    image[460:470, 134:200] = (190, 40, 190)
    image[406:423, 91:274] = (25, 25, 25)
    image[409:420, 100:271] = (120, 75, 55)
    image[409:420, 129:201] = (0, 230, 240)
    image[400:425, 159:172] = (0, 0, 225)
    cap, (x, y, r, b), _ = detector.templates['cap_left']
    image[y+12:b+12, x+11:r+11] = cap
    return image


def client_image(detector):
    window = Image.new('RGB', (536, 638), 'white')
    window.paste(Image.fromarray(timing_frame(detector)[:, :, ::-1]), (200, 40))
    return window


class DetectionTests(unittest.TestCase):
    def setUp(self):
        self.detector = Detector(fish.SOURCE/'assets/templates')

    def test_shifted_track_and_split_yellow_during_button_flash(self):
        frame = timing_frame(self.detector)
        obs, _ = self.detector.detect(frame)
        self.assertEqual(obs.state, 'TIMING')
        self.assertEqual(obs.marker, 165)
        self.assertEqual(obs.target, (129, 200))
        self.assertLess(obs.track_left, obs.target[0])
        self.assertGreater(obs.track_right, obs.target[1])
        # Purple feedback above a still-visible track must suppress input.
        frame[356:362, 88:253] = (190, 40, 190)
        self.assertEqual(self.detector.detect(frame)[0].state, 'UNKNOWN')

    def test_first_frame_moves_left_before_a_bounce(self):
        phase = PhaseClock(.606)
        phase.observe(0, .65)
        phase.observe(.1, .5894)
        self.assertEqual(phase.direction_at(.1), -1)
        self.assertAlmostEqual(phase.position_at(.2), .5288)
        self.assertEqual(phase.direction_at(1.), 1)

    def test_entry_wait_is_directional_bounded_and_shorter_for_narrow_targets(self):
        defaults, controller, *_ = fish.components()
        for target, marker, going_left in [
                ((110,180),110,False), ((110,180),180,True), ((110,112),110,False)]:
            phase = controller(dict(defaults, input_latency_ms=0, entry_settle_ms=60)).phase
            phase.track = (0, 200)
            phase.target = target
            if going_left:
                phase.clock.observe(-.04, marker/200 + .04*phase.clock.rate)
            phase.clock.observe(0, marker/200)
            plan = phase.plan(0)
            expected = min(.06, (target[1]-target[0])/(3*200*phase.clock.rate))
            self.assertAlmostEqual(plan['send_at'], expected)
            self.assertAlmostEqual(phase.plan(expected)['send_at'], expected)
            self.assertLess(plan['send_at'], plan['valid_until'])
            self.assertLess(phase.plan(expected+.001)['send_at'], expected+.002)

    def test_first_blank_then_toolbar_and_sidebar_without_recalibration(self):
        backend = Mock(profile={}, observe=True, frame_time=1.)
        backend.raw_capture.side_effect = [Image.new('RGB', (536, 638)), client_image(self.detector)]
        player = fish.WeChatFishing(backend)
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        with patch.object(fish, 'time') as clock:
            clock.perf_counter.return_value = 1.
            fish.run(player, stop, Mock(), observe=True)
        self.assertEqual(backend.raw_capture.call_count, 2)
        self.assertEqual(player.crop, (200, 40, 536, 638))
        self.assertEqual(backend.profile, {})
        backend.tap.assert_not_called()
        backend.gesture.assert_not_called()

    def test_unconfirmed_manual_region_is_rejected(self):
        backend = Mock(profile={'region': [0, 0, 1, 1]})
        backend.raw_capture.return_value = Image.new('RGB', (336, 598))
        backend.box.return_value = (0, 0, 336, 598)
        player = fish.WeChatFishing(backend)
        player.detector = self.detector
        with self.assertRaises(ValueError):
            player.capture_bgr()
        self.assertIsNone(player.crop)

    def test_detect_to_send_once_per_pass_and_skip_obscured_float(self):
        # Full-size flash: recognisable track, but no usable marker. Follow
        # it with two clear views of the same pass over the yellow zone.
        frame = timing_frame(self.detector)
        frame[460:500, 134:200] = (190, 40, 190)
        frame[400:425, 159:172] = (120, 75, 55)
        hidden = Image.fromarray(frame[:, :, ::-1])
        visible = Image.fromarray(timing_frame(self.detector)[:, :, ::-1])
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, False, True]
        backend = Mock(profile={}, observe=False, frame_time=1., press_time=1.03)
        backend.raw_capture.side_effect = [hidden, visible, visible]
        def gesture(x, y, before_input):
            self.assertEqual(backend.raw_capture.call_count, 2)
            self.assertEqual((x, y), (168, 493))
            return before_input()
        backend.gesture.side_effect = gesture
        with patch.object(fish, 'time') as clock, patch.object(
            fish, 'timing_ready', partial(fish.timing_ready, now=clock.perf_counter)
        ):
            clock.perf_counter.return_value = 1.03
            fish.run(fish.WeChatFishing(backend), stop, Mock(), observe=False, input_latency=35)
        backend.gesture.assert_called_once()


class InputTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.backend = Mock(observe=False, press_time=1.05, stop=self.stop, profile={})
        self.player = fish.WeChatFishing(self.backend)
        self.player.crop = (200, 40, 536, 638)
        self.player.frame_time = 1.

    def test_moved_game_ignores_old_action_point_and_uses_claim_button(self):
        self.backend.profile = {'region': [0, 0, 1, 1], 'points': {'fish_action': [.5, .8]}}
        self.backend.box.return_value = (0, 0, 536, 638)
        self.backend.gesture.side_effect = lambda x, y, before_input: before_input()
        for obs, y in [(Observation('TIMING'), 533), (Observation('RESULT', variant='claim'), 568)]:
            check = Mock(return_value=True)
            self.assertTrue(self.player.send(obs, check))
            self.backend.gesture.assert_called_with(368, y, before_input=check)
            self.assertEqual(self.player.press_time, 1.05)
        self.backend.tap.assert_not_called()
        self.backend.box.return_value = self.player.crop
        self.backend.tap.side_effect = lambda name, before_input: before_input()
        self.assertFalse(self.player.send(Observation('TIMING'), lambda: False))
        self.backend.tap.assert_called_once()

    def test_observe_never_sends(self):
        self.backend.observe = True
        with self.assertRaises(RuntimeError):
            self.player.send(Observation('BITE'), lambda: True)
        self.backend.tap.assert_not_called()
        self.backend.gesture.assert_not_called()

    def test_space_rechecks_focus_age_and_stop_at_key_down(self):
        keyboard = self.player.keyboard = Mock(interrupted=False, last_key_down_at=1.04)
        keyboard.foreground_matches.return_value = False
        obs = Observation('TIMING')
        with self.assertRaises(RuntimeError):
            self.player.send(obs, lambda: True)
        keyboard.tap_space.assert_not_called()
        keyboard.foreground_matches.return_value = True
        keyboard.tap_space.side_effect = lambda hwnd, hold, cancel, guard: guard()
        with patch.object(fish, 'time') as clock:
            clock.perf_counter.return_value = 1.21
            self.assertFalse(self.player.send(obs, lambda: True))
            clock.perf_counter.return_value = 1.04
            self.assertTrue(self.player.send(obs, lambda: True))
            self.assertEqual(self.player.press_time, 1.04)
            self.stop.set()
            self.assertFalse(self.player.send(obs, lambda: True))

    def test_waiting_for_hit_must_not_outlive_frame_or_cancellation(self):
        ctrl, stop = Mock(), Mock()
        ctrl.phase.plan.return_value = {'action': 'HIT', 'send_at': 1.21, 'valid_until': 1.4}
        stop.is_set.return_value = False
        for cancelled, frame_time in [(False, 1.), (True, 1.1)]:
            now = [1.15]
            def wait(delay):
                now[0] += delay
                return cancelled
            stop.wait.side_effect = wait
            self.assertFalse(fish.timing_ready(ctrl, stop, now=lambda: now[0], frame_time=frame_time))


class CaptureRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.image = client_image(Detector(fish.SOURCE/'assets/templates'))
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.backend = Mock(observe=False, profile={}, frame_time=1., press_time=1.03)
        self.player = fish.WeChatFishing(self.backend)
        self.log = Mock()

    def play(self, frames, timestamps):
        self.stop.wait.side_effect = [False]*(len(frames)-1)+[True]
        clock = Mock()
        clock.perf_counter.return_value = 1.
        samples = iter(zip(frames, timestamps))
        def capture():
            frame, now = next(samples)
            self.backend.frame_time = now
            clock.perf_counter.return_value = now+.03
            if isinstance(frame, Exception):
                raise frame
            return frame
        self.backend.raw_capture.side_effect = capture
        presses = []
        def gesture(x, y, before_input):
            if not before_input():
                return False
            self.backend.press_time = clock.perf_counter()
            presses.append(self.backend.raw_capture.call_count)
            return True
        self.backend.gesture.side_effect = gesture
        with patch.object(fish, 'time', clock), patch.object(
            fish, 'timing_ready', partial(fish.timing_ready, now=clock.perf_counter)
        ):
            fish.run(self.player, self.stop, self.log, observe=False, input_latency=35)
        return presses

    def test_initial_blank_needs_two_new_float_samples(self):
        frames = [BlankFrame(), BlankFrame(), self.image, self.image]
        self.assertEqual(self.play(frames, [1., 1.07, 1.12, 1.16]), [4])
        self.assertEqual(self.player.crop, (200, 40, 536, 638))
        self.assertEqual(sum('重新取得截图' in text for _, text in
                             (m.args for m in self.log.call_args_list)), 1)

    def test_blank_during_same_pass_cannot_unlock_hit(self):
        frames = [self.image, BlankFrame(), self.image, self.image, self.image]
        self.assertEqual(self.play(frames, [1., 1.1, 1.5, 1.55, 1.6]), [1])

    def test_continuous_blank_pauses_and_never_sends(self):
        with self.assertRaisesRegex(BlankFrame, '连续 3 秒'):
            self.play([BlankFrame(), BlankFrame(), BlankFrame()], [1., 2., 4.1])
        self.backend.gesture.assert_not_called()

    def test_stop_interrupts_retry_and_other_errors_propagate(self):
        self.assertEqual(self.play([BlankFrame()], [1.]), [])
        self.stop.wait.assert_called_once_with(.035)
        with self.assertRaisesRegex(RuntimeError, '窗口已改变'):
            self.play([BlankFrame(), RuntimeError('窗口已改变')], [1., 1.1])
        self.backend.gesture.assert_not_called()

    def test_capture_gap_preserves_cast_and_confirmation_deadline(self):
        defaults, controller, *_ = fish.components()
        ctrl = controller(dict(defaults, timing_mode='phase', continuous_fishing=False, max_casts=1))
        ctrl.reset(0)
        ctrl.step(Observation('IDLE'), .1)
        ctrl.step(Observation('IDLE'), .2)
        ctrl.commit('CAST', .6)
        ctrl.capture_gap()
        self.assertEqual(ctrl.cast_count, 1)
        self.assertEqual(ctrl.pending_ack, ('IDLE', .6))
        self.assertIsNone(ctrl.step(Observation('IDLE'), 1.).action)
        self.assertIsNone(ctrl.step(Observation('IDLE'), 1.3).action)
        ctrl.step(Observation('WAIT'), 1.4)
        self.assertFalse(ctrl.step(Observation('WAIT'), 1.5).pause)
        self.assertEqual(ctrl.step(Observation('BITE', confidence=.9), 2.).action, 'HOOK')

    def test_animation_cannot_fall_back_to_a_stale_automatic_region(self):
        self.backend.profile = {'region_auto': True, 'region': [0, .03, 1, 1]}
        self.backend.raw_capture.return_value = self.image
        self.player.detector = Mock()
        self.player.detector.detect.return_value = (Observation('UNKNOWN'), None)
        with self.assertRaises(ValueError):
            self.player.capture_bgr()
        self.backend.box.assert_not_called()
        self.assertIsNone(self.player.crop)

    def test_no_reframing_on_animation_inside_visible_toolbar(self):
        from fisher.autocrop import locate_fishing_crop
        image = np.full((1179,625,3), 255, np.uint8)
        image[31:37,150:475] = 0
        image[66:] = (200,160,90)
        image[89:94] = 0
        detector = Mock()
        detector.detect.return_value = (Observation('UNKNOWN'), None)
        with self.assertRaises(ValueError):
            locate_fishing_crop(image, detector)
        for call in detector.detect.call_args_list:
            self.assertLessEqual(abs(call.args[0].shape[0]-1113), 1)
        detector.detect.return_value = (Observation('BITE', confidence=.73), None)
        self.assertLessEqual(abs(locate_fishing_crop(image, detector)[1]-66), 1)


if __name__ == '__main__':
    unittest.main()
