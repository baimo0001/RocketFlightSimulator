"""Diagonal three-axis calibration using independent, labelled static records."""
import math
from statistics import fmean
import unicodedata

from .atmosphere import G0
from .measurements import inspect_csv
from .project import ProjectError

AXES = 'XYZ'
FACES = tuple(sign+axis for axis in AXES for sign in '+-')


def _label(text):
    return unicodedata.normalize('NFKC', text).strip().lower().replace('−', '-').replace(' ', '')


def _axis_column(columns, axis):
    names = (axis.lower(), 'a'+axis.lower(), 'accel'+axis.lower(), 'acc'+axis.lower())
    choices = []
    for col in columns:
        label = _label(col).replace('_', '').replace('^', '').replace('(', '').replace(')', '')
        for unit, factor in (('mg', G0/1000), ('g', G0), ('m/s2', 1.), ('ms2', 1.)):
            if label.endswith(unit) and label[:-len(unit)].rstrip('/') in names:
                choices.append((col, factor))
    if len(choices) != 1:
        raise ProjectError(f'六面 CSV 需要一列 {axis} 轴读数，单位为 g、mg 或 m/s²，如 a{axis.lower()}_g')
    return choices[0]


def read_six_faces(path, reference_m_s2=G0):
    """Fit each axis from the two opposed means. Each pose gets equal weight."""
    if not isinstance(reference_m_s2, (float, int)) or isinstance(reference_m_s2, bool) or not (
            math.isfinite(reference_m_s2) and reference_m_s2 > 0.):
        raise ProjectError('六面标定参考重力须为有限正数')
    data = inspect_csv(path)
    labels = [c for c in data['columns'] if _label(c) in ('face', 'pose', '面', '朝向', '姿态')]
    if len(labels) != 1:
        raise ProjectError('需要一列 face 标明六个静态朝向')
    channels = [_axis_column(data['columns'], axis) for axis in AXES]
    groups = {face: [] for face in FACES}
    for i, row in enumerate(data['rows'], 2):
        face = _label(row[labels[0]]).upper()
        if len(face) == 2 and face[-1] in '+-':
            face = face[::-1]
        if face not in groups:
            raise ProjectError(f'第 {i} 行朝向无效，须为 +X、-X、+Y、-Y、+Z 或 -Z')
        try:
            values = tuple(float(row[col])*factor for col, factor in channels)
        except (ValueError, OverflowError) as exc:
            raise ProjectError(f'第 {i} 行加速度不是数值') from exc
        if not all(map(math.isfinite, values)):
            raise ProjectError(f'第 {i} 行存在非有限读数')
        groups[face].append(values)
    missing = [k for k, group in groups.items() if not group]
    if missing:
        raise ProjectError('六面数据缺少 ' + '、'.join(missing))
    try:
        means = {k: [fmean(axis) for axis in zip(*group, strict=True)] for k, group in groups.items()}
        fits = {}
        for j, axis in enumerate(AXES):
            pos, neg = means['+'+axis][j], means['-'+axis][j]
            gain = (pos-neg)/(2.*reference_m_s2)
            bias = (pos+neg)*.5
            if not .5 < gain < 1.5:
                raise ProjectError(f'{axis} 轴正反面差值与参考重力不符，请检查朝向、单位和量程')
            residuals = [(row[j]-bias)/gain for face, row in means.items() if face[-1] != axis]
            fits[axis] = dict(scale_pct=(gain-1.)*100., offset_mg=bias/G0*1000.,
                              transverse_rms_mg=math.hypot(*residuals)/2./G0*1000.)
            if not all(map(math.isfinite, fits[axis].values())):
                raise ProjectError(f'{axis} 轴六面标定结果超出范围')
    except (OverflowError, ZeroDivisionError) as exc:
        raise ProjectError('六面标定数据超出计算范围') from exc
    return dict(axes=fits, samples={k: len(v) for k, v in groups.items()},
                reference_m_s2=reference_m_s2, source_sha256=data['source_sha256'])


def axis_settings(fit, axis, *, corrected):
    """An oriented channel maps the selected sensor axis to positive rocket-up."""
    axis = axis.upper()
    if axis in FACES:
        sign, key = (-1 if axis[0] == '-' else 1), axis[1]
    elif axis in tuple(AXES):
        sign, key = 1, axis
    else:
        raise ProjectError('请指定所用加速度计轴及方向')
    row = fit['axes'][key]
    scale, bias = row['scale_pct'], sign * row['offset_mg']
    return dict(accel_scale_bias_pct=scale, accel_offset_mg=bias,
                accel_cal_scale_pct=scale if corrected else 0., accel_cal_offset_mg=bias if corrected else 0.)


def correct_axial(values, scale_pct, offset_mg):
    """Apply an external calibration to already oriented, gravity-inclusive raw readings."""
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
               for v in (scale_pct, offset_mg)) or scale_pct <= -100.:
        raise ProjectError('六面标定系数无效')
    gain = 1. + scale_pct/100.
    corrected = [(x-offset_mg*(G0/1000.))/gain for x in values]
    if not all(map(math.isfinite, corrected)):
        raise ProjectError('校正后加速度超出范围')
    return corrected
