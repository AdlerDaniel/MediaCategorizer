"""Playback policies independent of a native window. See --verify-mpv for D3D."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from media_categorizer.mpv_player import MpvAudio, MpvPlayer, PreloadBudget


class PlayerPolicyTests(unittest.TestCase):
    def test_idle_load_retry_and_decoder_lateness(self):
        with patch.object(PreloadBudget, 'times', side_effect=[(0,0), (12,100), (95,200), (185,300)]), \
                patch('media_categorizer.mpv_player.time.monotonic') as clock:
            clock.return_value = 10.
            budget = PreloadBudget()
            clock.return_value = 10.3
            self.assertTrue(budget.busy(None))
            clock.return_value = 10.6
            self.assertTrue(budget.busy(None))  # cooldown
            clock.return_value = 11.1
            self.assertFalse(budget.busy(None))
            self.assertTrue(budget.busy(SimpleNamespace(late_until=12.)))

    def test_gain_and_silent_preload(self):
        backend = Mock()
        audio = MpvAudio(backend)
        self.assertEqual(audio.volume(), 1.)
        audio.setMuted(True)
        audio.setVolume(1.75)
        backend.set.assert_called_with('volume', 175.)
        self.assertTrue(audio.isMuted())
        audio.setVolume(3.)
        backend.set.assert_called_with('volume', 200.)
        audio.setMuted(False)
        self.assertEqual(audio.volume(), 2.)
        audio.setVolume(-1.)
        backend.set.assert_called_with('volume', 0.)

    def test_mirror_in_output_coordinates_after_phone_rotation(self):
        backend = SimpleNamespace(handle=True, rotation=0, mirror=False, limit=True,
                                  base_rotation=270, ready=False, set=Mock())
        MpvPlayer.transform(backend, 0, True, True)
        name, shaders = backend.set.call_args.args
        self.assertEqual(name, 'glsl-shaders')
        self.assertIn('preview.glsl', shaders)
        self.assertTrue(shaders.endswith('mirror.glsl'))
        MpvPlayer.transform(backend, 90, False, False)
        backend.set.assert_any_call('video-rotate', 90)
        backend.set.assert_called_with('glsl-shaders', '')

    def test_coalesce_seek_until_loaded(self):
        backend = SimpleNamespace(loaded=False, command=Mock())
        for position in (100, 900, 500):
            MpvPlayer.setPosition(backend, position)
        backend.command.assert_not_called()
        self.assertEqual(backend.pending_seek, 500)
