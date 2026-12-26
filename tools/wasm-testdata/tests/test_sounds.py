"""Tests of the sound synthesiser (ttd/sounds.py)."""
import io
import math
import struct
import unittest
import wave

from ttd import sounds


def samples(data):
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, sounds.RATE)
        raw = w.readframes(w.getnframes())
    return [v / 32767.0 for (v,) in struct.iter_unpack("<h", raw)]


def crossings(values):
    """Times the signal goes from below zero to zero or above."""
    return sum(1 for a, b in zip(values, values[1:]) if a < 0 <= b)


def rms(values):
    return math.sqrt(sum(v * v for v in values) / len(values))


class Sounds(unittest.TestCase):
    def test_format_is_what_the_mixer_wants(self):
        for data in (sounds.silence(), sounds.blip(), sounds.sweep(100, 200, 0.1), sounds.whoosh(), sounds.clash(),
                     sounds.flame_loop(), sounds.thud()):
            with wave.open(io.BytesIO(data)) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getcomptype()),
                                 (1, 2, 22050, "NONE"))
            self.assertEqual(data[:4], b"RIFF")

    def test_silence(self):
        self.assertEqual(samples(sounds.silence()), [0.0] * 1102)
        self.assertEqual(len(samples(sounds.silence(0.25))), 5512)

    def test_blip_has_its_pitch_length_and_volume(self):
        s = samples(sounds.blip(880, 0.5, 0.25))
        self.assertEqual(len(s), 11025)
        self.assertAlmostEqual(crossings(s), 440, delta=2)
        self.assertAlmostEqual(max(abs(v) for v in s), 0.25, delta=0.005)
        # fades in and out, so that it does not click
        self.assertEqual(s[0], 0.0)
        self.assertLess(abs(s[-1]), 0.005)
        self.assertLess(max(abs(v) for v in s[:20]), 0.05)

    def test_sweep_moves_between_its_two_pitches(self):
        up = samples(sounds.sweep(200, 1600, 1.0, 0.5))
        half = len(up) // 2
        self.assertGreater(crossings(up[half:]), 1.5 * crossings(up[:half]))
        self.assertAlmostEqual(crossings(up), 900, delta=10)      # the mean of the two, for a second
        down = samples(sounds.sweep(1600, 200, 1.0, 0.5))
        self.assertGreater(crossings(down[:half]), 1.5 * crossings(down[half:]))
        self.assertLessEqual(max(abs(v) for v in up), 0.5)

    def test_noise_based_sounds_repeat_for_a_seed(self):
        for make in (sounds.whoosh, sounds.clash, sounds.flame_loop):
            self.assertEqual(make(seed=5), make(seed=5))
            self.assertNotEqual(make(seed=5), make(seed=6))

    def test_whoosh_swells_and_dies_away(self):
        s = samples(sounds.whoosh(0.4))
        self.assertEqual(len(s), 8820)
        third = len(s) // 3
        self.assertGreater(rms(s[third:2 * third]), 2 * rms(s[:third // 4]))
        self.assertGreater(rms(s[third:2 * third]), 2 * rms(s[-third // 4:]))

    def test_clash_rings_and_decays(self):
        s = samples(sounds.clash(0.4))
        quarter = len(s) // 4
        self.assertGreater(rms(s[:quarter]), 4 * rms(s[-quarter:]))
        self.assertGreater(max(abs(v) for v in s), 0.2)
        self.assertLess(max(abs(v) for v in s), 1.0)              # not clipped

    def test_flame_loop_joins_up(self):
        s = samples(sounds.flame_loop(1.0))
        self.assertEqual(len(s), 22050 - 2205)                    # the faded-in tenth is taken off the end
        steps = sorted(abs(b - a) for a, b in zip(s, s[1:]))
        seam = abs(s[0] - s[-1])
        # going round the loop is a step like any other in the sound
        self.assertLessEqual(seam, steps[int(len(steps) * 0.999)])
        self.assertGreater(rms(s), 0.01)

    def test_thud_is_low_and_short(self):
        s = samples(sounds.thud(0.2, freq=80.0))
        self.assertEqual(len(s), 4410)
        # the pitch falls from 80 Hz to nothing: half the cycles of a steady 80 Hz
        self.assertAlmostEqual(crossings(s), 0.2 * 80 / 2, delta=1)
        self.assertGreater(rms(s[:1000]), 5 * rms(s[-1000:]))

    def test_loud_samples_are_limited_not_wrapped(self):
        raw = sounds._wav([2.0, -2.0, 0.5, -0.5, 0.0])
        self.assertEqual(samples(raw), [1.0, -1.0, 16383 / 32767.0, -16383 / 32767.0, 0.0])

    def test_envelope(self):
        self.assertEqual(sounds._env(0, 100), 0.0)
        self.assertEqual(sounds._env(1, 100), 1.0)                # attack over the first hundredth
        self.assertEqual(sounds._env(50, 100), 1.0)
        self.assertAlmostEqual(sounds._env(90, 100), 0.5)         # release over the last fifth
        self.assertEqual(sounds._env(0, 100, attack=0), 1.0)
        self.assertEqual(sounds._env(99, 100, release=0), 1.0)


if __name__ == "__main__":
    unittest.main()
