"""Single projected accelerometer channel. Simulator errors are upstream of the estimator."""
import math

import numpy as np

from .atmosphere import G0
from .project import ProjectError


def _uniform(seed, tag, width):
    if seed is None or not width:
        return 0.
    return np.random.default_rng([int(seed), tag]).uniform(-1., 1.) * width


class Accelerometer:
    """A fixed device per trial. Scale acts on specific force, before gravity removal."""

    def __init__(self, config, seed, pad_gravity=G0):
        self.enabled = config.get('accel_errors_enabled', True)
        if not self.enabled:
            config = dict(accel_noise_m_s2=0., accel_bias_std_m_s2=0., accel_pad_zero=False)
            seed = None
        self.pad_gravity = pad_gravity
        self.scale_pct = config.get('accel_scale_bias_pct', 0.) + _uniform(
            seed, 0x53434C45, config.get('accel_scale_error_pct', 0.))
        self.offset_mg = config.get('accel_offset_mg', 0.) + _uniform(
            seed, 0x4F465354, config.get('accel_offset_error_mg', 0.))
        self.gain = 1. + self.scale_pct / 100.
        self.offset = self.offset_mg * (G0 / 1000.)
        self.cal_gain = 1. + config.get('accel_cal_scale_pct', 0.) / 100.
        self.cal_offset = config.get('accel_cal_offset_mg', 0.) * (G0 / 1000.)
        if not (self.gain > 0. and self.cal_gain > 0.):
            raise ProjectError('加速度计灵敏度和标定倍率必须为正数')
        self.effective_gain = self.gain / self.cal_gain
        self.pad_zero = config.get('accel_pad_zero', True)
        # Keep the previous post-calibration bias and frame-noise stream intact.
        self.sigma = config['accel_noise_m_s2']
        self.rng = np.random.default_rng([int(seed), 0x494D5521]) if seed is not None else None
        self.bias = self.rng.normal(0., config['accel_bias_std_m_s2']) if self.rng else 0.
        self.pad_noise = 0.
        count = config.get('accel_pad_samples', 0)
        if self.pad_zero and count and self.rng:
            rng = np.random.default_rng([int(seed), 0x50414421])
            self.pad_noise = rng.normal(0., self.sigma / math.sqrt(count))
        stationary = ((self.effective_gain - 1.) * pad_gravity
                      + (self.offset - self.cal_offset) / self.cal_gain)
        self.pad_correction = stationary + self.pad_noise if self.pad_zero else 0.
        self.rest_error = self.bias + (-self.pad_noise if self.pad_zero else stationary)
        if not all(map(math.isfinite, (self.pad_correction, self.rest_error, self.effective_gain))):
            raise ProjectError('加速度计参数超出计算范围，请检查比例与零偏')

    def raw(self, specific_force):
        """Raw specific force before any per-device correction, in SI units."""
        return self.gain * specific_force + self.offset

    def measure(self, acceleration, gravity=G0):
        # Equivalent to calibrating (a+g), subtracting local g and a measured
        # stationary baseline. This centered form preserves the old unity-gain path.
        a = self.effective_gain * acceleration
        a += (self.effective_gain - 1.) * (gravity - self.pad_gravity)
        a += self.rest_error + (self.rng.normal(0., self.sigma) if self.rng else 0.)
        if not math.isfinite(a):
            raise ProjectError('加速度计读数超出计算范围')
        return a

    def diagnostics(self):
        return dict(accel_errors_enabled=self.enabled, accel_scale_pct=self.scale_pct,
                    accel_offset_mg=self.offset_mg,
                    accel_effective_scale_pct=100.*(self.effective_gain-1.),
                    accel_bias_m_s2=self.bias, accel_pad_zero=self.pad_zero,
                    accel_pad_correction_m_s2=self.pad_correction, accel_rest_error_m_s2=self.rest_error)
