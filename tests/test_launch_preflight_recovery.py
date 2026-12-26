"""Launch alerts take precedence over recovery targets without changing the flight."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rocket.kernel import integrate_flight
from rocket.model_sensitivity import annotate
from rocket.motor import build_motor
from rocket.pipeline import run_project
from rocket.preflight import priority_lines, rail_check_lines, record_boost_axis
from rocket.project import default_project, load_project
from rocket.report import summary_text
from rocket.trigger_sensor import HeightSensor
from rocket.validity import assess, summarize_diagnostics


def _example(name='双段分离回收'):
    return load_project(Path(__file__).resolve().parents[1] / 'examples' / (name + '.json'))


@pytest.mark.parametrize('name', ['上升定高侧面开伞', '起飞定时顶部开伞', '双段分离回收'])
def test_launch_review_precedes_recovery_in_report_and_gui(name):
    result = run_project(_example(name), compare_models=False)
    flight = result['flight']
    assert {'rail_speed_failure', 'thrust_weight_failure'} <= set(flight['assessment']['launch_flags'])
    for overview in (True, False):
        text = summary_text(result, include_overview=overview)
        header = text[:text.index('箭体最高点')]
        assert '【需复核】' in header
        assert header.count('越界 · 离轨速度') == header.count('越界 · 平均推重比') == 1
        assert '提示 · 离轨速度' not in header and '提示 · 平均推重比' not in header
        assert '离轨至燃尽' in header and '相对竖直向上' in header
        assert '开伞空速' not in header


def test_rail_only_view_respects_custom_profile_and_omits_unobserved_phases():
    project = _example()
    profile = project['site_rules']
    profile.update(name='本地档案', notice='本地检查说明')
    for row in profile['rules']:
        row['enabled'] = row['id'] == 'rail_speed_warning'
        if row['enabled']:
            row.update(threshold=8.25, message='本地离轨提醒')
    flight = integrate_flight(project, build_motor(project), retain_samples=False, stop_at_rail_exit=True)
    annotate(flight, reason='incomplete')
    lines = rail_check_lines(flight)
    assert '本地档案' in lines[0] and '本地检查说明' in lines[-1]
    assert '触发 < 8.25' in lines[1] and '本地离轨提醒' in lines[1]
    assert any(line.startswith('平均推重比') for line in lines)
    assert any(line.startswith('离轨攻角') for line in lines)
    assert not any(word in '\n'.join(lines) for word in ('越界', '未取得', '最高高度', '落地', '部署'))
    assert 'boost_axis_tilt_deg' not in flight['summary']['phase_metrics']['guide']
    project['site_rules']['rules'].clear()
    checked = integrate_flight(project, build_motor(project), retain_samples=False, ascent_only=True)
    assert '【需复核】' not in '\n'.join(priority_lines(checked))


def test_missing_rail_exit_reports_the_failure_without_fake_angles():
    project = _example()
    project['motor']['curve'] = [[0, 0], [1, .1], [2, 0]]
    flight = integrate_flight(project, build_motor(project), retain_samples=False, stop_at_rail_exit=True)
    text = '\n'.join(rail_check_lines(flight))
    assert '未建立离地上升段' in text and '未取得离轨事件' in text
    assert '离轨攻角' not in text and '偏角' not in text


def test_guide_segment_does_not_consume_frame_at_almost_simultaneous_exit():
    # Frame 75 is due at rail exit, a few picoseconds after the burnout seam.
    # Consuming it on the locked side would postpone the command by a full frame.
    burnout = 1.5
    release = burnout + 3.5e-11
    config = dict(default_project()['recovery'], sample_hz=75 / release, average_samples=5)
    sensor = HeightSensor(config, 0., 1., {}, retain=True)

    def state(times):
        result = np.zeros((12, len(times)))
        result[2] = 10. * times
        result[5] = 10.
        return result

    guided = SimpleNamespace(t=(0., burnout), sol=state)
    exiting = SimpleNamespace(t=(burnout, release), sol=state)
    assert sensor.scan(guided, np.inf) is None
    assert sensor.count == 75 and not sensor.samples[-1]['armed']
    assert sensor.scan(exiting, release) == pytest.approx(release, abs=1.e-14)
    assert sensor.count == 76 and sensor.samples[-1]['armed']


def test_axis_tracks_only_accepted_boost_nodes_including_burnout():
    times = np.array([0., .1, .2, .3])
    states = np.zeros((12, 4))
    states[6:9] = np.array([[0, 0, 1], [0, 2, 0], [2, 0, -2], [0, 0, -1]]).T
    stats = {}
    record_boost_axis(stats, times, states, .2)
    assert stats['boost_axis_tilt_deg'] == pytest.approx(135.)
    assert stats['boost_axis_tilt_time_s'] == .2
    record_boost_axis(stats, times[:2] + .2, states[:, :2], .25)
    record_boost_axis(stats, times + .3, states, .25)
    assert stats['boost_axis_tilt_time_s'] == .2


def test_downward_axis_is_detected_between_output_samples_independently_of_attack_angle():
    project = _example()
    project['wind'].update(mode='constant', speed_m_s=20.)
    project['solver']['output_step_s'] = 100.
    motor = build_motor(project)
    coarse = integrate_flight(project, motor, ascent_only=True)
    project['solver']['output_step_s'] = .01
    full = integrate_flight(project, motor, retain_samples=False)
    stats = coarse['summary']['phase_metrics']['free']
    assert coarse['summary']['max_alpha_deg'] < 90. < stats['boost_axis_tilt_deg']
    peak_time = stats['boost_axis_tilt_time_s']
    assert peak_time not in {sample['time_s'] for sample in coarse['samples']}
    events = {event['event']: event['time_s'] for event in coarse['events']}
    assert events['rail_exit'] < peak_time < events['burnout']
    assert full['summary']['phase_metrics']['free']['boost_axis_tilt_deg'] == stats['boost_axis_tilt_deg']
    assert 'boost_axis_down' in full['assessment']['launch_flags']
    assert '头部曾朝下' in '\n'.join(priority_lines(full))
    counts = summarize_diagnostics([dict(assessment=full['assessment'], **full['summary'])])
    assert counts['launch_flags']['boost_axis_down'] == 1


def test_geometric_warning_is_advisory_and_never_uses_attack_angle_as_axis():
    stats = dict(boost_axis_tilt_deg=90.)
    summary = dict(rail_exit_speed_m_s=25., max_alpha_deg=180., phase_metrics={'free': stats})
    assert 'boost_axis_down' not in assess(summary, 'landed', 'B')['launch_flags']
    stats['boost_axis_tilt_deg'] = 90.01
    assessment = assess(summary, 'landed', 'B')
    assert 'boost_axis_down' in assessment['launch_flags']
    assert assessment['safety_pass'] and assessment['overall_pass']
    for mode in ('A', 'fixed'):
        assert 'boost_axis_down' not in assess(summary, 'landed', mode)['launch_flags']


def test_conventional_recovery_and_simplified_attitudes_do_not_gain_axis_data():
    project = default_project()
    motor = build_motor(project)
    original = integrate_flight(project, motor, retain_samples=False)
    assert priority_lines(original) == []
    assert 'boost_axis_tilt_deg' not in original['summary']['phase_metrics']['free']
    project['recovery'].update(mode='liftoff_timer', timer_s=2.)
    for mode in ('A', 'fixed'):
        project['attitude']['mode'] = mode
        flight = integrate_flight(project, motor, retain_samples=False, ascent_only=True)
        assert 'boost_axis_tilt_deg' not in flight['summary']['phase_metrics']['free']
        assert '请用 B 档复核' in '\n'.join(priority_lines(flight))
