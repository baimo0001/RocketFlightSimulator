"""The fast interior steps must preserve every RK45 sample and solver decision."""

import json
import os
from pathlib import Path

import numpy as np
import pytest

from rocket import capped
from rocket.kernel import _Flight, integrate_flight
from rocket.motor import build_motor
from rocket.project import load_project
from tools.v2_invariants import fixture


def edit(cd):
    p = load_project(Path(__file__).resolve().parent / 'fixtures/v16/project.json')
    p['attitude']['mode'] = 'B'
    p['wind']['speed_m_s'] = 3.
    p['body']['drag_coefficient'] = cd
    return p


def capture(p):
    times = np.arange(0, p['solver']['max_time_s'], .33)
    f = integrate_flight(p, build_motor(p), {'skip_risk': True}, observation_times=times)
    return json.dumps(f, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def test_only_directed_terminal_events_are_eligible(monkeypatch):
    def event(t, y):
        return y[2]

    monkeypatch.setattr(capped, 'CappedStep', object)
    event.direction, event.terminal = 1, False
    assert not capped.supported([event])
    event.direction, event.terminal = 0, True
    assert not capped.supported([event])
    event.direction = -1
    monkeypatch.setattr(capped.scipy, '__version__', 'unverified')
    assert not capped.supported([event])


@pytest.mark.skipif(not capped.supported([]) or os.getenv('NEBULA_PURE_PYTHON') == '1',
                    reason='Requires native Point and the pinned RK45')
@pytest.mark.parametrize('case', ['light', 'middle', 'heavy', 22, 42, 46, 68, 72, 222])
def test_compiled_steps_match_scipy_byte_for_byte(case, monkeypatch):
    if isinstance(case, str):
        p = edit({'light': .49, 'middle': .50, 'heavy': .51}[case])
    else:
        p = fixture(case, 'matrix')
        p['solver']['method'] = 'RK45'
    real = capped.CappedStep
    attempts = []

    class Probe:
        def __init__(self, *args):
            self.trial = real(*args)

        def advance(self):
            taken = self.trial.advance()
            attempts.append(taken)
            return taken

    with monkeypatch.context() as slow:
        slow.setattr(capped, 'CappedStep', None)
        slow.setattr(_Flight, '_descent_sampler', lambda self: None)
        expected = capture(p)
    monkeypatch.setattr(capped, 'CappedStep', Probe)
    actual = capture(p)
    assert any(attempts) and not all(attempts)
    assert actual == expected


@pytest.mark.skipif(not capped.supported([]) or os.getenv('NEBULA_PURE_PYTHON') == '1',
                    reason='Requires native Point and the pinned RK45')
def test_min_step_doubles_at_power_of_two():
    # The last step before t=1 is representable. After crossing t=1 the
    # controller must reject the cap as too small, just like SciPy.
    import math

    p = edit(.5)
    run = _Flight(p, build_motor(p), {}, None, None, None, False, False, False)
    cap = 12 * math.ulp(0.5)
    fast, slow = [
        capped.RK45(run.fast, 1 - cap, run.state, 1.1, max_step=cap, first_step=cap)
        for _ in range(2)
    ]
    trial = capped.CappedStep(run.fast.__self__, fast)
    assert trial.advance()
    slow.step()
    assert fast.t == slow.t == 1.
    assert not trial.advance()
    assert fast.step() == slow.step()
    assert fast.status == slow.status == 'failed'
