"""Read synchronized pressure and acceleration logs without using simulation truth columns."""
import math
import re
import unicodedata
from collections.abc import Mapping
from itertools import pairwise

from .atmosphere import G0
from .measurements import inspect_csv
from .project import ProjectError


_TIME = ('time', 't', 'timestamp', '时间', '时刻', '时间戳')
_PRESSURE = ('portpressure', 'pressure', 'baropressure', 'staticpressure', 'barometer',
             'baro', 'p', '测压孔压力', '静压孔压力', '气压', '气压计', '气压读数', '大气压', '压力', '静压')
_AXIAL = ('axialspecificforce', 'axialacceleration', 'axialaccel', 'specificforce',
          '箭轴比力', '轴向比力', '轴向加速度', '箭轴加速度', '比力')
_VERTICAL = ('verticalacceleration', 'verticalaccel', '竖直加速度', '垂向加速度',
             '垂直加速度', '垂向净加速度', '去重力垂向加速度')
_GENERIC = ('acceleration', 'accel', 'acc', 'az', 'accelz', 'accz', '加速度', 'z轴加速度')
_UNITS = {
    'time': {'ms': .001, 's': 1.},
    'pressure': {'hPa': 100., 'kPa': 1000., 'Pa': 1.},
    'acceleration': {'m/s2': 1., 'g': G0},
}
_CHANNELS = {'time': _TIME + ('elapsed',), 'pressure': _PRESSURE, 'acceleration': _AXIAL + _VERTICAL + _GENERIC}
_UNIT_SUFFIXES = {
    'time': {'ms': 'ms', 's': 's', '毫秒': 'ms', '秒': 's'},
    'pressure': {'hpa': 'hPa', 'kpa': 'kPa', 'pa': 'Pa', '百帕': 'hPa', '千帕': 'kPa', '帕': 'Pa'},
    'acceleration': {'m/s2': 'm/s2', 'g': 'g'},
}
_EVENTS = {
    'ignition': ('点火',),
    'liftoff': ('起飞', '离地', '实际起飞'),
    'liftoff_detected': ('起飞检测', '检测起飞', '检测到起飞', '起飞确认'),
    'pressure_reference': ('气压参考', '压力参考', '气压参考时刻'),
    'pressure_output': ('气压输出', '压力输出', '气压输出时刻'),
    'command': ('开伞指令', '首伞指令', '首伞触发', 'recovery_trigger_command'),
    'deployment': ('开伞', '出舱', '伞包出舱', '首伞开伞'),
    'inflated': ('充气完成', '充伞完成', '完全充气', 'full_inflation'),
    'apogee': ('最高点', '顶点'),
}


def _normalize(text):
    text = unicodedata.normalize('NFKC', str(text)).casefold().replace('−', '-')
    compact = re.sub(r'[\s_()\[\]·^]', '', text)
    return compact.replace('m/s/s', 'm/s2').replace('ms-2', 'm/s2').replace('ms2', 'm/s2')


_EVENT_KEYS = {_normalize(label): key for key, names in _EVENTS.items() for label in (key, *names)}


def _header(name, kind):
    """Separate the physical unit from common English and Chinese signal names."""
    label = _normalize(name)
    for suffix, unit in _UNIT_SUFFIXES[kind].items():
        if label.endswith(suffix):
            stem = label[:-len(suffix)].rstrip('/')
            # A custom name such as 'reading' or 'ticks' is not a unit declaration.
            separated = any(_normalize(name[i+1:]) == suffix for i, char in enumerate(name)
                            if char in '_ (（[/')
            if stem in _CHANNELS[kind] or separated:
                return stem, unit
    return label, None


def _column(columns, requested, names, kind, label):
    if requested:
        if requested not in columns:
            raise ProjectError(f'{label}列不存在：{requested}')
        return requested
    found = [c for c in columns if _header(c, kind)[0] in names]
    if len(found) != 1:
        raise ProjectError(f'请指定{label}列，并核对单位。')
    return found[0]


def _scale(column, requested, kind, label):
    choices = _UNITS[kind]
    _, hinted = _header(column, kind)
    if requested == 'auto':
        unit = hinted
    else:
        unit = next((u for u in choices if _normalize(u) == _normalize(requested)), None)
    if unit is None:
        raise ProjectError(f'请指定{label}单位，支持 ' + '、'.join(choices))
    if hinted and unit != hinted:
        raise ProjectError(f'{label}列 {column} 与所选单位 {unit} 不一致，请核对表头。')
    return unit, choices[unit]


def _signals(columns, tc, pc, ac, kind):
    if kind not in ('auto', 'axial', 'vertical'):
        raise ProjectError('加速度类型请选择箭轴比力或去重力垂向加速度')
    # The simulator also exports elapsed_s (a second clock), ambient
    # pressure, q, thrust and both acceleration channels. Never read q,
    # ambient pressure, the known thrust or simulated height as measurements.
    if not tc and not any(_header(c, 'time')[0] in _TIME for c in columns):
        tc = _column(columns, None, ('elapsed',), 'time', '时间')
    tc = _column(columns, tc, _TIME, 'time', '时间')
    pc = _column(columns, pc, _PRESSURE, 'pressure', '气压')
    if not ac:
        priorities = {'auto': (_AXIAL, _VERTICAL, _GENERIC),
                      'axial': (_AXIAL, _GENERIC), 'vertical': (_VERTICAL, _GENERIC)}
        for group in priorities[kind]:
            if any(_header(c, 'acceleration')[0] in group for c in columns):
                ac = _column(columns, None, group, 'acceleration', '加速度')
                break
    ac = _column(columns, ac, _AXIAL + _VERTICAL + _GENERIC, 'acceleration', '加速度')
    if len({tc, pc, ac}) != 3:
        raise ProjectError('时间、气压和加速度必须选择不同的列')
    stem = _header(ac, 'acceleration')[0]
    hint = 'axial' if stem in _AXIAL else 'vertical' if stem in _VERTICAL else None
    if kind == 'auto':
        if not hint:
            raise ProjectError('无法从列名判断加速度含义，请明确选择箭轴比力或去重力垂向加速度。')
        kind = hint
    elif hint and kind != hint:
        raise ProjectError('加速度类型与列名不符，请核对轴向和重力处理方式。')
    return tc, pc, ac, kind


def _events(events):
    if events is None:
        return {}
    if not isinstance(events, Mapping):
        raise ProjectError('事件时间应为事件名和秒数的对应表')
    values = {}
    for key, value in events.items():
        if key not in _EVENTS:
            raise ProjectError(f'未知事件 {key}')
        if value is None or value == '':
            continue
        try:
            time = float(value)
        except (TypeError, ValueError, OverflowError):
            time = math.nan
        if isinstance(value, bool) or not math.isfinite(time):
            raise ProjectError(f'{_EVENTS[key][0]}时间须为有限秒数')
        values[key] = time
    return values


def event_delays(events):
    """Only measured pairs identify a delay. Do not infer hardware events from the apogee."""
    stamps = _events(events)
    for chain in (('ignition', 'liftoff', 'liftoff_detected', 'apogee', 'command', 'deployment', 'inflated'),
                  ('pressure_reference', 'pressure_output')):
        sequence = [k for k in chain if k in stamps]
        for earlier, later in pairwise(sequence):
            if stamps[later] < stamps[earlier]:
                raise ProjectError(f'事件顺序错误，{_EVENTS[later][0]}早于{_EVENTS[earlier][0]}')
    result = {}
    for name, start, end in (('liftoff_delay_s', 'liftoff', 'liftoff_detected'),
                             ('filter_delay_s', 'pressure_reference', 'pressure_output'),
                             ('delay_s', 'command', 'deployment'),
                             ('inflation_time_s', 'deployment', 'inflated')):
        if start in stamps and end in stamps:
            delta = stamps[end]-stamps[start]
            if not math.isfinite(delta):
                raise ProjectError('事件时间差超过可计算范围')
            result[name] = delta
    return result


def _marked_events(text, time, stamps, unknown):
    for token in re.split(r'[;,|；，+]', text):
        token = token.strip()
        if not token:
            continue
        key = _EVENT_KEYS.get(_normalize(token))
        if not key:
            unknown.add(token)
        elif key in stamps and stamps[key] != time:
            raise ProjectError(f'同一记录出现多个{_EVENTS[key][0]}事件，请截取单次飞行')
        else:
            stamps[key] = time


def read_port_log(path, *, time_column=None, pressure_column=None, acceleration_column=None,
                  time_unit='auto', pressure_unit='auto', acceleration_unit='auto',
                  acceleration_kind='auto', events=None, accel_calibration=None):
    """Read a CSV in one clock. Manual event timestamps are always supplied in seconds."""
    data = inspect_csv(path)
    columns = data['columns']
    tc, pc, ac, kind = _signals(columns, time_column, pressure_column, acceleration_column, acceleration_kind)
    tu, tf = _scale(tc, time_unit, 'time', '时间')
    pu, pf = _scale(pc, pressure_unit, 'pressure', '气压')
    au, af = _scale(ac, acceleration_unit, 'acceleration', '加速度')
    event_columns = [c for c in columns if _normalize(c) in ('event', 'events', '事件', '事件标记')]
    if len(event_columns) > 1:
        raise ProjectError('请保留一列事件标记')
    stamps, unknown, warnings = {}, set(), []
    times, pressures, accelerations = [], [], []
    for i, row in enumerate(data['rows'], 2):
        try:
            time, pressure, accel = float(row[tc])*tf, float(row[pc])*pf, float(row[ac])*af
        except (TypeError, ValueError, OverflowError) as exc:
            raise ProjectError(f'第 {i} 行时间、气压或加速度不是数值') from exc
        if not all(map(math.isfinite, (time, pressure, accel))):
            raise ProjectError(f'第 {i} 行存在非有限读数')
        if times and time <= times[-1]:
            raise ProjectError(f'第 {i} 行时间重复或倒退，请选择单次连续记录')
        if pressure <= 0:
            raise ProjectError(f'第 {i} 行需要正的绝对气压，请检查测量值和单位')
        times.append(time)
        pressures.append(pressure)
        accelerations.append(accel)
        if event_columns:
            _marked_events(row[event_columns[0]], time, stamps, unknown)
    if unknown:
        warnings.append(f'已忽略 {len(unknown)} 种未识别的事件标记。')
    for key, value in _events(events).items():
        if key in stamps and not math.isclose(stamps[key], value, abs_tol=1.e-9, rel_tol=0.):
            warnings.append(f'{_EVENTS[key][0]}时间已采用手填值覆盖 CSV 标记。')
        stamps[key] = value
    event_delays(stamps)
    if accel_calibration is not None:
        from .accel_calibration import correct_axial
        if kind != 'axial':
            raise ProjectError('六面标定只用于原始箭轴比力。已去重力的垂向加速度不能重复校正。')
        if not isinstance(accel_calibration, dict) or set(accel_calibration) != {'scale_pct', 'offset_mg'}:
            raise ProjectError('请提供六面标定的比例偏差和零偏')
        accelerations = correct_axial(accelerations, **accel_calibration)
        warnings.append(f"原始箭轴比力已按六面标定校正，比例 {accel_calibration['scale_pct']:+.6g}%"
                        f"、零偏 {accel_calibration['offset_mg']:+.6g} mg。")
        data['accel_calibration'] = dict(accel_calibration)
    return {key: data[key] for key in ('source_name', 'source_sha256', 'encoding', 'accel_calibration') if key in data} | dict(
        time_s=times, pressure_pa=pressures, acceleration_m_s2=accelerations,
        acceleration_kind=kind, events=stamps, warnings=warnings,
        time_column=tc, pressure_column=pc, acceleration_column=ac,
        time_unit=tu, pressure_unit=pu, acceleration_unit=au)
