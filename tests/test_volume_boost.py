import unittest

import numpy as np

from media_categorizer.volume_boost import Tempo, amplify


class VolumeTests(unittest.TestCase):
    def test_gain_is_linear_and_saturates_instead_of_wrapping(self):
        samples = np.array([[.25, -.25], [.875, -.875]], dtype='f')
        np.testing.assert_array_equal(amplify(samples, 1.5), [[.375, -.375], [1, -1]])
        np.testing.assert_array_equal(amplify(samples, 2.), [[.5, -.5], [1, -1]])
        np.testing.assert_array_equal(samples[0], [.25, -.25])

    def test_tempo_keeps_pitch_duration_and_channels_at_each_player_rate(self):
        hz = 48000
        tone = np.sin(np.arange(hz) * (2*np.pi*440/hz)).astype('f')
        stereo = np.stack((tone, tone / 2), axis=-1)
        for rate in (.5, 1., 1.5, 2., 3.):
            with self.subTest(rate=rate):
                processor = Tempo(hz, rate)
                output = np.concatenate([processor.process(stereo[i:i+1114])
                                         for i in range(0, hz, 1114)])
                self.assertAlmostEqual(len(output) / hz, 1 / rate, delta=.055)
                np.testing.assert_allclose(output[:, 1], output[:, 0] / 2)
                freq = np.abs(np.fft.rfft(output[:, 0])).argmax() * hz / len(output)
                self.assertAlmostEqual(freq, 440., delta=4)
