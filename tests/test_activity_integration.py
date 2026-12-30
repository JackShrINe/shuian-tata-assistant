from pathlib import Path
import sys,tempfile,threading,unittest
from unittest.mock import Mock,call,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from audio_alert import AudioPlayer
import app

class CustomAudioTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform=='win32','Windows audio')
    def test_selected_wav_is_played_asynchronously(self):
        source=Path(__file__).resolve().parents[1]/'assets/hunt/shaman_alert.wav'
        player=AudioPlayer()
        with patch('winsound.PlaySound') as play:
            player.play(str(source))
        self.assertEqual(Path(play.call_args.args[0]),source)
        import winsound
        self.assertTrue(play.call_args.args[1]&winsound.SND_ASYNC)

    @unittest.skipUnless(sys.platform=='win32','Windows audio')
    def test_mp3_rewinds_cached_alias_without_opening_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'我的 提示音.mp3';source.write_bytes(b'test')
            player=AudioPlayer()
            with patch.object(player,'command') as command,patch('winsound.PlaySound'):
                player.play(str(source));player.play(str(source))
            commands=[call.args[0] for call in command.call_args_list]
            self.assertEqual(sum(c.startswith('open ') for c in commands),1)
            self.assertEqual(sum(c.startswith('seek ') for c in commands),2)

    def test_missing_or_unsupported_files_are_rejected(self):
        with self.assertRaises(ValueError):AudioPlayer.validate('missing.wav')
        with tempfile.NamedTemporaryFile(suffix='.txt') as source:
            with self.assertRaises(ValueError):AudioPlayer.validate(source.name)

    @patch('audio_alert.MAC',True)
    @patch('audio_alert.subprocess.Popen')
    def test_mac_sound_restarts_and_stops_without_shell(self,popen):
        default,custom=Mock(),Mock()
        default.poll.return_value=custom.poll.return_value=None
        popen.side_effect=[default,custom]
        player=AudioPlayer()
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'我的 提示音.mp3';source.touch()
            player.play();player.play(str(source))
            self.assertEqual(popen.call_args_list,[call(['/usr/bin/afplay','/System/Library/Sounds/Ping.aiff']),
                                                    call(['/usr/bin/afplay',str(source.resolve())])])
            default.terminate.assert_called_once()
            player.stop();player.stop()
            custom.terminate.assert_called_once()

class ActivityExclusionTests(unittest.TestCase):
    def ui(self):
        ui=app.App.__new__(app.App);ui.worker=None;return ui

    def test_adb_fishing_worker_blocks_other_activity(self):
        ui=self.ui();ui.worker=Mock();ui.worker.is_alive.return_value=True
        self.assertTrue(ui.busy())
        with patch('app.messagebox.showinfo'):
            self.assertFalse(ui.idle())

    def test_other_activity_blocks_adb_fishing(self):
        ui=self.ui();ui.worker=Mock();ui.worker.is_alive.return_value=True;ui.get_session=Mock()
        with patch('app.messagebox.showinfo'):
            ui.start_fishing()
        ui.get_session.assert_not_called()

    def test_stop_signals_shared_adb_worker(self):
        ui=self.ui();ui.stop=threading.Event();ui.status=Mock()
        ui.request_stop();self.assertTrue(ui.stop.is_set())

    @patch('app.ui.MAC',True)
    def test_mac_stop_reads_only_simultaneous_modifiers(self):
        ui=self.ui();ui.stop=threading.Event();ui.closed=Mock();ui.q=Mock()
        ui.closed.is_set.side_effect=[False,False,False,True]
        quartz=Mock(kCGEventFlagMaskControl=1,kCGEventFlagMaskAlternate=2,kCGEventFlagMaskCommand=4)
        quartz.CGEventSourceFlagsState.side_effect=[3,7,7]
        with patch.dict(sys.modules,{'Quartz':quartz}):
            ui.hotkey()
        self.assertTrue(ui.stop.is_set())
        ui.q.put.assert_called_once()

    @patch('app.ui.MAC',True)
    def test_mac_delays_clicking_for_foreground_switch(self):
        ui=self.ui();ui.wechat=True;ui.begin=Mock();ui.activity_log=Mock()
        ui.activity_mode=Mock();ui.activity_mode.get.return_value=next(iter(app.ACTIVITY_MODES))
        ui.stream_server=Mock()
        source=Mock(profile={'region':[0,0,1,1]})
        ui.run_activity('扫描角色栏',Mock(),session=source)
        self.assertEqual(ui.begin.call_args.args[-1],3)
        self.assertFalse(source.observe)
        ui.run_activity('仅观察',Mock(),session=source,observe=True)
        self.assertEqual(ui.begin.call_args.args[-1],0)
        self.assertTrue(source.observe)
