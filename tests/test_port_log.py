"""Pressure-log ingestion, unit semantics and independently measured event pairs."""
import hashlib
import json
import sys

import pytest

from rocket.atmosphere import G0
from rocket.port_log import event_delays, read_port_log
from rocket.project import ProjectError


def write(tmp_path, text, encoding='utf-8-sig'):
    csv_path = tmp_path/'首飞.csv'
    csv_path.write_text(text, encoding=encoding)
    return csv_path


def test_changed_file_is_rejected_before_loading_solver(tmp_path, monkeypatch):
    from rocket.port_ui import _fit

    path = write(tmp_path, 'time_s,pressure_pa,axial_specific_force_m_s2\n'
                 '0,101224,9.8\n0.02,101222,12\n0.04,101220,15\n')
    original = read_port_log(path)['source_sha256']
    path.write_bytes(path.read_bytes().replace(b'101224', b'101225'))
    monkeypatch.setitem(sys.modules, 'rocket.port_fit', None)
    with pytest.raises(ProjectError, match='重新导入'):
        _fit({}, path, {}, original, None, None)


def test_previous_sensor_export_uses_only_the_port_and_acceleration(tmp_path):
    header = ('time_s,elapsed_s,altitude_m,pressure_error_m,ambient_pressure_pa,dynamic_pressure_pa,'
              'port_pressure_pa,vertical_acceleration_m_s2,axial_specific_force_m_s2,thrust_n\n')
    path = write(tmp_path, header + ''.join(
        f'{i*.02},bad,bad,bad,bad,bad,{101325-i},{i-10},{i},bad\n' for i in range(8)))
    data = read_port_log(path)
    assert data['time_s'] == pytest.approx([i*.02 for i in range(8)])
    assert data['pressure_pa'] == [101325-i for i in range(8)]
    assert data['acceleration_m_s2'] == list(range(8))
    assert data['acceleration_kind'] == 'axial'
    assert data['source_name'] == path.name
    assert data['source_sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert json.loads(json.dumps(data, allow_nan=False)) == data
    assert read_port_log(path, acceleration_kind='vertical')['acceleration_m_s2'] == list(range(-10, -2))
    assert read_port_log(path, acceleration_column='vertical_acceleration_m_s2')['acceleration_kind'] == 'vertical'
    assert event_delays(data['events']) == {}


@pytest.mark.parametrize('delimiter', [',', ';', '\t'])
def test_chinese_units_and_same_row_events(tmp_path, delimiter):
    text = '''# 记录
时间（ms）,气压 [hPa],箭轴比力(g),事件
-20,1013.25,1,点火
0,1013.24,1.02,起飞
20,1013.2,2,检测到起飞
40,1013.1,1.5,气压参考
60,1013,0.5,气压输出
1200,1000,0,最高点|开伞指令
1300,1000.1,0,出舱
1700,1000.2,1,充气完成
'''
    path = write(tmp_path, text.replace(',', delimiter), 'gb18030')
    r = read_port_log(path)
    assert r['encoding'] == 'GB18030'
    assert r['time_s'] == pytest.approx([-.02, 0., .02, .04, .06, 1.2, 1.3, 1.7])
    assert r['acceleration_m_s2'][2] == 2*G0
    assert r['pressure_pa'][0] == 101325
    assert r['events']['apogee'] == r['events']['command'] == 1.2
    assert event_delays(r['events']) == pytest.approx(
        dict(liftoff_delay_s=.02, filter_delay_s=.02, delay_s=.1, inflation_time_s=.4))
    r = read_port_log(path, events={'inflated': 1.625, 'ignition': ''})
    assert event_delays(r['events'])['inflation_time_s'] == pytest.approx(.325)
    assert len(r['warnings']) == 1


def test_explicit_selection_and_external_events_after_last_sample(tmp_path):
    path = write(tmp_path, 'ticks,raw,reading,event\n200,100,0,ignition\n'
                           '210,99.9,1,liftoff\n220,99.8,2,burnout\n')
    data = read_port_log(path, time_column='ticks', time_unit='ms', pressure_column='raw', pressure_unit='kPa',
                         acceleration_column='reading', acceleration_unit='m/s²', acceleration_kind='vertical',
                         events={'command': 1., 'deployment': 1.2, 'inflated': None})
    assert data['time_s'] == pytest.approx([.2, .21, .22])
    assert data['events']['ignition'] == .2
    assert data['pressure_pa'] == pytest.approx([100000., 99900., 99800.])
    assert '未识别' in data['warnings'][0]
    assert event_delays(data['events']) == pytest.approx({'delay_s': .2})


def test_unitless_and_generic_acceleration_require_user_choice(tmp_path):
    path = write(tmp_path, 'time,pressure,acceleration\n0,101325,1\n1,101200,2\n2,101000,0\n')
    with pytest.raises(ProjectError, match='加速度'):
        read_port_log(path)
    with pytest.raises(ProjectError, match='单位'):
        read_port_log(path, acceleration_kind='axial')
    data = read_port_log(path, time_unit='s', pressure_unit='Pa', acceleration_unit='g', acceleration_kind='axial')
    assert data['acceleration_m_s2'] == [G0, G0*2, 0.]


@pytest.mark.parametrize('middle', ['0,100,2', '-1,100,2', 'nan,100,2', '1,0,1',
                                     '1,inf,3', '1,-1,2', '1,100,nan', '1,100,', '1,100,1e309'])
def test_invalid_samples_fail_at_source(tmp_path, middle):
    path = write(tmp_path, 'time_s,pressure_kpa,vertical_acceleration_m_s2\n0,101.3,0\n'
                 + middle + '\n2,99.8,1\n')
    with pytest.raises(ProjectError, match='第 3 行'):
        read_port_log(path)


@pytest.mark.parametrize('kwargs', [dict(time_unit='ms'), dict(pressure_unit='psi'),
                                    dict(acceleration_unit='g'), dict(acceleration_kind='vertical'),
                                    dict(acceleration_column='unknown'), dict(pressure_column='time_s')])
def test_conflicting_metadata_is_rejected(tmp_path, kwargs):
    path = write(tmp_path, 'time_s,pressure_pa,axial_specific_force_m_s2\n0,100000,0\n1,99000,2\n2,98000,2\n')
    with pytest.raises(ProjectError):
        read_port_log(path, **kwargs)


@pytest.mark.parametrize('events', [dict(ignition=1., deployment=.5), dict(apogee=1.5, command=1.),
                                    dict(pressure_reference=1., pressure_output=.5), dict(ignition=float('nan')),
                                    dict(liftoff=True), dict(unknown=1.), dict(inflated='not available')])
def test_event_order_and_values(events):
    with pytest.raises(ProjectError):
        event_delays(events)


def test_zero_delay_is_distinct_from_missing_pairs():
    assert event_delays({'apogee': 2., 'deployment': 2.1}) == {}
    assert event_delays({'command': 2., 'deployment': 2.}) == {'delay_s': 0.}


def test_repeated_event_or_multiple_pressure_signals_require_clarification(tmp_path):
    path = write(tmp_path, 'time_s,pressure_pa,port_pressure_pa,箭轴比力(m/s²),event\n'
                 '0,100000,100001,0,liftoff\n1,99000,99001,2,liftoff\n2,98000,98001,2,apogee\n')
    with pytest.raises(ProjectError, match='指定气压列'):
        read_port_log(path)
    with pytest.raises(ProjectError, match='多个起飞'):
        read_port_log(path, pressure_column='port_pressure_pa')
