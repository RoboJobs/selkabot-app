"""The sound comparison of the take sync check, on synthetic signals."""

import numpy as np

from sw.take_sync_check import AUDIO_RATE, ENVELOPE_HZ, best_offset, envelope


def _noise(n: int, seed: int = 1) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(n)


def test_envelope_is_the_loudness_at_100_hz_with_mean_removed():
    samples = np.full(AUDIO_RATE, 1000, dtype=np.int16)  # one second, constant
    env = envelope(samples)
    assert len(env) == ENVELOPE_HZ
    assert np.allclose(env, 0.0)


def test_silence_has_no_envelope_and_no_offset():
    assert len(envelope(np.zeros(10, dtype=np.int16))) == 0
    silent = np.zeros(3000)
    assert best_offset(silent, silent, -1.0, 1.0) is None


def test_the_sound_offset_is_recovered_when_tpv_started_first():
    fpv = envelope(np.round(_noise(AUDIO_RATE * 30) * 1000).astype(np.int16))
    lag = 37  # samples: 0.37 s
    # TPV sample j holds FPV sample j - lag, so TPV started 0.37 s first.
    tpv = np.concatenate([np.zeros(lag), fpv])[: len(fpv)]
    found = best_offset(fpv, tpv, 0.0, 1.0)
    assert found is not None
    assert abs(found.offset_s - 0.37) < 0.011
    assert found.correlation > 0.9


def test_a_search_range_that_excludes_the_truth_gives_a_weaker_match():
    fpv = envelope(np.round(_noise(AUDIO_RATE * 30) * 1000).astype(np.int16))
    tpv = np.concatenate([np.zeros(37), fpv])[: len(fpv)]
    inside = best_offset(fpv, tpv, 0.0, 1.0)
    outside = best_offset(fpv, tpv, 2.0, 3.0)
    assert outside is not None and outside.correlation < inside.correlation
