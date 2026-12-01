"""calibrate_m1.fit: 한쪽으로 쏠린 점수를 온도+bias가 되돌리는지 (가짜 숫자)"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from calibrate_m1 import ece, fit, softmax  # noqa: E402


def _fake(n=4000, seed=0):
    r = np.random.default_rng(seed)
    y = r.choice(3, n, p=[0.2, 0.4, 0.4])
    z = r.normal(size=(n, 3))
    z[np.arange(n), y] += 1.5
    z[:, 0] += 1.0  # 0번 등급(즉시 119)을 부풀림: 가중 손실로 학습한 모델처럼
    return z, y


def test_bias_fixes_shift_and_sums_to_zero():
    z, y = _fake()
    t0, b0 = fit(z, y, with_bias=False)
    t1, b1 = fit(z, y, with_bias=True)
    assert np.allclose(b0, 0) and abs(b1.sum()) < 1e-9
    assert b1[0] < 0  # 부풀린 등급을 깎는 쪽
    zt, yt = _fake(seed=1)
    e_temp = ece(softmax(zt / t0)[:, 0], (yt == 0).astype(float))
    e_bias = ece(softmax(zt / t1 + b1)[:, 0], (yt == 0).astype(float))
    assert e_bias < e_temp / 2


def test_float32_logits_still_move():
    z, y = _fake()
    t, b = fit(z.astype(np.float32).astype(np.float64), y, with_bias=True)
    assert abs(t - 1.0) > 1e-3 or np.abs(b).max() > 1e-3
