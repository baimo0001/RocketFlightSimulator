"""Offline viewer. Only the display fields are embedded in the HTML."""
import json
from pathlib import Path
import tempfile
import webbrowser


def _frame(sample):
    # t, E, N, U, vertical speed, clearance, stage, thrust, spin, quaternion
    s = sample
    row = [s['time_s'], s.get('east_m', 0), s.get('north_m', 0), s['altitude_m'],
           s['velocity_m_s'], s.get('agl_m', s['altitude_m']), s.get('stage', 1),
           s.get('thrust_n'), s.get('roll_rate_deg_s')]
    if s.get('qw') is not None:
        row.extend(s[k] for k in ('qw', 'qx', 'qy', 'qz'))
    return [round(float(x), 9) if x is not None else None for x in row]


def _grid(project, tracks, offset=0.):
    from .terrain import Terrain

    rows = [row for track in tracks for row in track['frames']]
    bounds = [(min(r[i] for r in rows), max(r[i] for r in rows)) for i in (1, 2, 3)]
    radius = max(5., *(hi - lo for lo, hi in bounds))
    ground = Terrain(project['terrain'], project['launch']['altitude_m']) if 'terrain' in project else None

    def axis(i, nodes):
        low, high = bounds[i]
        middle = (low + high) / 2
        span = max(radius * .45, (high - low) * .7)
        a, b = middle - span, middle + span
        if nodes:
            a, b = max(a, nodes[0]), min(b, nodes[-1])
            inside = [v for v in nodes if a < v < b]
            if 8 <= len(inside) <= 48:
                return [a, *inside, b]
        regular = [a + (b - a) * k / 32 for k in range(33)]
        if nodes and len(inside) < 8:
            regular.extend(inside)
        if a < 0 < b:
            regular.append(0.)
        return sorted(set(regular))

    x = axis(0, ground and ground.x)
    y = axis(1, ground and ground.y)
    flat = -offset if offset else 0
    z = [[round(ground.height(e, n) - offset, 5) if ground else flat for e in x] for n in y]
    return dict(x=x, y=y, z=z)


def replay_data(result):
    from .report import event_label, flight_sections, section_event_rows, STATUS_LABELS

    f, p = result['flight'], result['project']
    if not f.get('samples'):
        raise ValueError('缺少飞行采样，无法回放。')
    tracks, inactive = [], []
    extra = ('omega_x_rad_s', 'omega_y_rad_s', 'omega_z_rad_s', 'remaining_propellant_kg',
             'recovery_cda_m2')
    for key, label, section in flight_sections(f):
        samples = section.get('samples')
        status = section.get('status', '未取得状态')
        info = dict(id=key, label=label, status=STATUS_LABELS.get(status, status))
        if not samples or status == 'not_released':
            inactive.append(info)
            continue
        tracks.append(dict(**info, frames=[_frame(s) for s in samples],
                           motion=[[round(float(s[k]), 9) if s.get(k) is not None else None
                                    for k in extra] for s in samples]))
    rows = section_event_rows(f)
    events = [[round(e['time_s'], 9), event_label(f, e), e['event']] for _, e in rows]
    offset = f.get('summary', {}).get('launch_cg_height_m', 0.)
    return dict(tracks=tracks, grid=_grid(p, tracks, offset), events=events, inactive=inactive,
                eventSections=[key for key, _ in rows],
                terrain='terrain' in p, rigid=f['samples'][0].get('qw') is not None,
                status=STATUS_LABELS.get(f['status'], f['status']))


def export_replay(result, path):
    template = (Path(__file__).with_name('assets') / 'flight_replay.html').read_text(encoding='utf-8')
    data = json.dumps(replay_data(result), ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).replace('<', r'\u003c')
    if result['flight'].get('summary', {}).get('launch_cg_height_m'):
        template = template.replace('相对高度以发射点为零', '所有轨迹的相对高度以点火整箭重心为零')
    target = Path(path)
    target.write_text(template.replace('__FLIGHT_DATA__', data),
                      encoding='utf-8')
    return target


def open_replay(result):
    target = export_replay(result, Path(tempfile.mkdtemp(prefix='rocket-replay-')) / 'replay.html')
    if not webbrowser.open(target.as_uri()):
        raise OSError(f'浏览器未打开，可手动打开 {target}')
    return target
