"""Deterministic v4 integration and conservation checks. No network or GUI.

The full protocol is 1000 LSODA cases and 100 independent DOP853 repeats.
Use a shorter prefix only to debug locally. The three-platform gate accepts
only complete GitHub Actions runs from the same checkout and workflow attempt.
"""
import argparse
import copy
import hashlib
import json
import math
import os
import platform
import re
import struct
import subprocess
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np
import scipy
from scipy.interpolate import RegularGridInterpolator
from scipy.spatial.transform import Rotation

from rocket import __version__
from rocket.pipeline import run_project
from rocket.project import load_project

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / 'examples/山谷两级与六自由度.json'
PROTOCOL = 'v4.6dof.4'
COUNT = 1000
SEED = (4, 20261227)
FAMILIES = (
    'single_flat', 'single_valley', 'two_flat', 'two_valley', 'three_valley',
    'split', 'glider', 'split_glider', 'powered_release', 'powered_release_split',
)
# Native system, interpreter architecture, Actions runner OS and architecture.
PLATFORMS = {
    'macOS-arm64': ('Darwin', 'arm64', 'macOS', 'ARM64'),
    'macOS-x86_64': ('Darwin', 'x86_64', 'macOS', 'X64'),
    'Windows-x64': ('Windows', 'AMD64', 'Windows', 'X64'),
}
RESIDUAL_LIMITS = dict(quaternion_error=1.e-12, axis_error=1.e-10, torque_error_nm=1.e-9,
                       velocity_error_m_s=1.e-8, mass_error_kg=1.e-10, ground_error_m=1.e-6)
BALANCE_LIMITS = dict(mass_error_kg=1.e-10, linear_error_kg_m_s=1.e-9,
                      angular_error_kg_m2_s=1.e-9, cg_error_m=1.e-9)
LIMITS = dict(landing_mm=1., peak_mm=1., event_ms=1.)


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def encode(obj):
    return json.dumps(obj, allow_nan=False, sort_keys=True, separators=(',', ':')).encode('ascii')


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def selected(index):
    """Rotate the comparison slot in each block so every family gets 10 repeats."""
    block, slot = divmod(index, 10)
    return slot == block % 10


@lru_cache(maxsize=1)
def _demo():
    return load_project(DEMO)


def project(index):
    """Choose a family by slot. All draw values are reproducible integer ratios."""
    p = copy.deepcopy(_demo())
    p.pop('variants', None)
    rng = np.random.Generator(np.random.PCG64([*SEED, index]))

    def draw(lo, hi, scale=1000):
        return int(rng.integers(lo, hi + 1)) / scale

    block, slot = divmod(index, len(FAMILIES))
    alternate = (block + block//10) % 2
    p['rigid_body'].update(spin_deg_s=draw(30, 240, 1) * (-1 if alternate else 1),
                           roll_deg=draw(-180000, 180000))
    p['wind'].update(speed_m_s=draw(100, 1500), direction_deg=draw(0, 359999))
    p['launch'].update(rail_tilt_deg=draw(0, 1500), rail_azimuth_deg=draw(0, 359999))
    p['solver'].update(method='LSODA', output_step_s=.12, max_step_s=.06, rtol=1.e-9, atol=1.e-11)
    if alternate:
        p['rigid_body'].update(inertia_x_factor=1.0005, inertia_y_factor=.9995, inertia_z_factor=1.005)
        p['attitude'].update(thrust_tilt_east_deg=draw(-20, 20), thrust_tilt_north_deg=draw(-20, 20))
    if slot in (0, 1):
        del p['boosters']
    if slot in (0, 2):
        del p['terrain']
    if slot in (4, 7, 9):
        p['boosters'].append(copy.deepcopy(p['boosters'][0]))
    if slot in (5, 6, 7, 9):
        p['separation'].update(enabled=True, layout='side' if slot == 6 else 'split',
                               ejection_speed_m_s=draw(100, 500))
    if slot in (6, 7, 9):
        p['separation'].update(payload_mass_kg=.01, sink_m_s=3.4, glide_m_s=.7,
                               heading_deg=draw(0, 359999))
    if slot in (3, 5, 6, 7, 9):
        p['recovery'].update(mode='ascent_altitude', sample_hz=50., deploy_altitude_m=135.)
    if slot in (4, 7):
        p['boosters'][0].update(separation_speed_m_s=.25, recovery_trigger='apogee',
                                recovery_delay_s=.08, recovery_inflation_s=.15)
        p['boosters'][1].update(recovery_trigger='none')
    if slot in (8, 9):
        # The next motor lights before this detached motor finishes burning.
        stage = p['boosters'][-1]
        stage.update(separation_time_s=draw(520, 580), separation_delay_s=0.,
                     dry_cg_m=.087, propellant_cg_m=.094, separation_speed_m_s=draw(100, 300),
                     recovery_trigger='separation' if alternate else 'apogee',
                     recovery_delay_s=.06, recovery_inflation_s=.18)
    return p


def reference(p):
    """Keep the exact same physical inputs. Start a separate integration."""
    q = copy.deepcopy(p)
    q['solver'].update(method='DOP853', rtol=1.e-10, atol=1.e-12, max_step_s=.025)
    return q


def case_id(index, p):
    return dict(index=index, family=FAMILIES[index % len(FAMILIES)], input_sha256=digest(p),
                reference_sha256=digest(reference(p)) if selected(index) else None)


def schedule(p):
    """Derive boundaries independently from the input curves, without the Stack class."""
    stages = {}
    start = 0.
    for i, cfg in enumerate(p.get('boosters', []), 1):
        burnout = start + cfg['curve'][-1][0]
        drop = (start + cfg['separation_time_s'] if 'separation_time_s' in cfg
                else burnout + cfg['separation_delay_s'])
        stages[f'booster_{i}'] = (start, drop, burnout)
        start = drop + cfg['ignition_delay_s']
    stages['primary'] = (start, None, start + p['motor']['curve'][-1][0])
    return stages


def recovery_parts(p):
    sep = p['separation']
    parts = {}
    if sep['enabled']:
        if sep['layout'] == 'split':
            parts['upper'] = sep['upper_mass_kg']
        if sep['payload_mass_kg']:
            parts['payload'] = sep['payload_mass_kg']
    return parts


def fuel(cfg, times):
    """Reintegrate the input piecewise-linear thrust, without motor.at or its mass table."""
    nodes, thrust = np.asarray(cfg['curve'], dtype=float).T
    area = np.r_[0., np.cumsum(np.diff(nodes) * (thrust[:-1] + thrust[1:]) * .5)]
    t = np.clip(times, nodes[0], nodes[-1])
    k = np.searchsorted(nodes, t, side='right') - 1
    spent = area[k] + (t - nodes[k]) * (thrust[k] + np.interp(t, nodes, thrust)) * .5
    return cfg['propellant_mass_kg'] * (1. - spent / area[-1])


def expected_mass(p, key, times, separation):
    stages, parts = schedule(p), recovery_parts(p)
    if key in parts:
        return np.full_like(times, parts[key])
    if key != 'primary':
        cfg = p['boosters'][int(key.split('_')[1]) - 1]
        return cfg['dry_mass_kg'] + fuel(cfg, times - stages[key][0])
    dry = sum(part['mass_kg'] for part in p['body']['parts']) + p['motor']['dry_mass_kg']
    mass = dry + fuel(p['motor'], times - stages[key][0])
    for i, cfg in enumerate(p.get('boosters', []), 1):
        start, drop, _ = stages[f'booster_{i}']
        mass += np.where(times < drop, cfg['dry_mass_kg'] + fuel(cfg, times - start), 0.)
    if parts:
        mass -= np.where(times >= separation, sum(parts.values()), 0.)
    return mass


def pad_height(p):
    """Rebuild the launch CG from the bill of materials, independently of the solver."""
    motor = p['motor']
    parts = [(item['mass_kg'], item['position_m']) for item in p['body']['parts']]
    parts.extend([(motor['dry_mass_kg'], motor['position_m']),
                  (motor['propellant_mass_kg'], motor['propellant_position_m'])])
    length = p['body']['length_m']
    for stage in reversed(p.get('boosters', [])):
        half = stage['length_m']/2.
        parts.append((stage['dry_mass_kg'], length + stage.get('dry_cg_m', half)))
        parts.append((stage['propellant_mass_kg'], length + stage.get('propellant_cg_m', half)))
        length += stage['length_m']
    vertical = math.cos(math.radians(p['launch']['rail_tilt_deg']))
    return vertical * math.fsum(m*(length-x) for m, x in parts) / math.fsum(m for m, _ in parts)


def check_handoff_height(p, key, child, retained, offset):
    """A solver pair can agree even if both use the wrong ground datum."""
    first = child['samples'][0]
    _near(child['launch_cg_height_m'], offset, key + ' ignition CG height')
    if key.startswith('booster_'):
        i = int(key.split('_')[1])-1
        cfg = p['boosters'][i]
        nose = p['body']['length_m'] + sum(c['length_m'] for c in p['boosters'][i+1:])
        start, drop, _ = schedule(p)[key]
        remaining = float(fuel(cfg, np.array([drop-start]))[0])
        dry, half = cfg['dry_mass_kg'], cfg['length_m']/2.
        position = nose + (dry*cfg.get('dry_cg_m', half) + remaining*cfg.get('propellant_cg_m', half))/(dry+remaining)
    else:
        position = p['separation'][key+'_position_m']
    expected = retained['altitude_m'] + (retained['cg_m']-position)*retained['axis_up']
    _near(first['altitude_m'], expected, key + ' release height', 1.e-7)


def surface(p):
    if 'terrain' not in p:
        return None
    raster = p['terrain']
    interpolator = RegularGridInterpolator((raster['north_m'], raster['east_m']), raster['elevations_m'])
    origin = float(interpolator([[0., 0.]])[0])
    return lambda east, north: interpolator((north, east)) - origin


_SAMPLE_COLUMNS = (
    'time_s', 'east_m', 'north_m', 'altitude_m', 'velocity_east_m_s', 'velocity_north_m_s',
    'velocity_m_s', 'speed_m_s', 'mass_kg', 'qw', 'qx', 'qy', 'qz', 'axis_east', 'axis_north', 'axis_up',
    'omega_x_rad_s', 'omega_y_rad_s', 'omega_z_rad_s', 'inertia_x_kg_m2', 'inertia_y_kg_m2',
    'inertia_z_kg_m2', 'torque_x_nm', 'torque_y_nm', 'torque_z_nm', 'alpha_x_rad_s2',
    'alpha_y_rad_s2', 'alpha_z_rad_s2', 'ground_m', 'agl_m',
)


def _max_abs(values):
    return float(np.max(np.abs(values)))


def _samples(p, key, part, separation, ground):
    """Check every time sample, including all six DOF on each detached trajectory."""
    from operator import itemgetter
    rows = part['samples']
    require(len(rows) >= 2, 'missing trajectory')
    data = np.asarray(list(map(itemgetter(*_SAMPLE_COLUMNS), rows)), dtype=float)
    require(np.isfinite(data).all(), 'non-finite trajectory')
    t, east, north, altitude = data[:, :4].T
    velocity, speed, mass = data[:, 4:7], data[:, 7], data[:, 8]
    q, axis = data[:, 9:13], data[:, 13:16]
    omega, inertia, torque, alpha = (data[:, i:i+3] for i in (16, 19, 22, 25))
    require(np.all(np.diff(t) > 0.), 'non-increasing sample times')
    require(np.all(inertia > 0.) and np.all(mass > 0.), 'non-positive mass or inertia')
    require(np.all(np.diff(mass) <= 1.e-10), 'mass increased')
    z = (np.zeros_like(altitude) if ground is None else ground(east, north)) - pad_height(p)
    clearance = altitude - z
    surface_error = _max_abs(data[:, -2:] - np.column_stack((z, np.maximum(0., clearance))))
    require(np.min(clearance) >= -1.e-6, 'trajectory below ground')
    # SciPy rotates the body +Z vector independently of the production basis().
    computed = Rotation.from_quat(q[:, [1, 2, 3, 0]]).apply([0., 0., 1.])
    # Recover body torque from the actual angular-acceleration RHS, without
    # differentiating the sparse output samples or calling the solver's Euler RHS.
    inferred = inertia*alpha + np.cross(omega, inertia*omega)
    residuals = dict(quaternion_error=_max_abs(np.linalg.norm(q, axis=1)-1.),
                     axis_error=_max_abs(axis-computed),
                     torque_error_nm=_max_abs(torque-inferred),
                     velocity_error_m_s=_max_abs(speed-np.linalg.norm(velocity, axis=1)),
                     mass_error_kg=_max_abs(mass-expected_mass(p, key, t, separation)),
                     ground_error_m=max(surface_error, abs(float(clearance[-1]))))
    return dict(samples=len(rows), begin_s=float(t[0]), landing_s=float(t[-1]),
                start_mass_kg=float(mass[0]), end_mass_kg=float(mass[-1]),
                xy=[float(east[-1]), float(north[-1])], ground_m=float(z[-1]),
                sampled_peak_m=float(np.max(altitude)), **residuals)


def _track(p, key, part, separation, ground):
    primary = key == 'primary'
    info = part['summary'] if primary else part
    require(part['status'] == 'landed', f"status {part['status']}")
    state = _samples(p, key, part, separation, ground)
    require(math.dist(state['xy'], (part['east_m'], part['north_m'])) <= 1.e-7, 'landing endpoint')
    landing = info['flight_time_s' if primary else 'landing_time_s']
    require(abs(landing - state['landing_s']) <= 1.e-8, 'landing time')
    if not primary:
        require(abs(part['release_time_s']-state['begin_s']) <= 1.e-8, 'first sample time')
    if ground is not None:
        require(abs(info['landing_ground_m'] - (state['ground_m'] + pad_height(p))) <= 1.e-6, 'landing DEM elevation')
    events = [(e['event'], e['time_s'], e['altitude_m']) for e in part['events']]
    if primary:
        times = {e['event']: e['time_s'] for e in part['events']}
        samples = {s['time_s']: s for s in part['samples']}
        rail = samples[times['rail_exit']]
        require(abs(rail['roll_rate_deg_s'] - p['rigid_body']['spin_deg_s']) <= 1.e-8, 'rail release spin')
        if 'boosters' in p:
            stages = {s['stage'] for s in part['samples']}
            require(stages == set(range(1, len(p['boosters'])+2)), 'incomplete stage samples')
    return dict(**state, status=part['status'], solver=part['solver_id'], dof=info['degrees_of_freedom'],
                calc_path=part['calc_path'],
                peak_m=info.get('primary_apogee_m', info['apogee_m']),
                peak_s=info.get('primary_apogee_time_s', info['apogee_time_s']),
                deployment_s=info['deployment_time_s'], burnout_s=None if primary else info['burnout_time_s'],
                events=events)


def _near(value, target, name, epsilon=1.e-8):
    require(finite(value) and finite(target) and abs(value-target) <= epsilon,
            f'{name}: {value} != {target}')


def _residuals(data, limits, name):
    for field, limit in limits.items():
        value = data[field]
        require(finite(value) and 0. <= value <= limit, f'{name} {field} {value}')


def _events(key, section):
    events = section['events']
    require(events and events[-1][0] == 'landing', f'{key}: no landing event')
    times, heights = {}, {}
    previous = section['begin_s']
    for name, t, z in events:
        require(isinstance(name, str) and name and name not in times, f'{key}: duplicate event {name}')
        require(finite(t) and finite(z) and t >= previous, f'{key}: event order or non-finite event')
        previous = times[name] = t
        heights[name] = z
    _near(times['landing'], section['landing_s'], f'{key} landing')
    _near(heights['landing'], section['ground_m'], f'{key} ground', 1.e-6)
    if 'apogee' in times:
        _near(times['apogee'], section['peak_s'], f'{key} peak time')
        _near(heights['apogee'], section['peak_m'], f'{key} peak height', 1.e-6)
    else:
        require(section['peak_s'] <= section['begin_s'], f'{key}: missing apogee')
    for tag in ('deployment', 'burnout'):
        if key == 'primary' and tag == 'burnout':
            continue
        recorded = section[tag+'_s']
        if recorded is None:
            require(tag not in times, f'{key}: unexpected {tag}')
        else:
            _near(times[tag], recorded, f'{key} {tag}')
    return times


def _main_events(p, events, stages):
    expected = ['ignition', 'liftoff', 'rail_exit']
    _near(events['ignition'], 0., 'ignition')
    for i, stage in enumerate(p.get('boosters', []), 1):
        _, drop, burnout = stages[f'booster_{i}']
        if burnout <= drop:
            expected.append(f'stage_{i}_burnout')
            _near(events[expected[-1]], burnout, expected[-1])
        expected.extend([f'stage_{i}_separation', f'stage_{i+1}_ignition'])
        _near(events[expected[-2]], drop, expected[-2])
        _near(events[expected[-1]], drop + stage['ignition_delay_s'], expected[-1])
    expected.append('burnout')
    _near(events['burnout'], stages['primary'][2], 'final burnout')
    sampled = p['recovery']['mode'] == 'ascent_altitude'
    trigger = 'recovery_trigger_command' if sampled else 'apogee'
    expected.extend([trigger, 'deployment'])
    _near(events['deployment'], events[trigger] + p['recovery']['delay_s'], 'recovery delay')
    if recovery_parts(p):
        expected.append('separation')
        _near(events['separation'], events['deployment'], 'body separation')
    if sampled:
        expected.append('apogee')
    expected.append('landing')
    require(list(events) == expected, f'primary event sequence: {list(events)} != {expected}')


def _child_events(p, key, section, events, main, stages):
    require(set(events) <= {'burnout', 'deployment', 'apogee', 'landing'}, f'{key} unexpected event')
    if key in recovery_parts(p):
        _near(section['begin_s'], main['separation'], key + ' separation')
        require('burnout' not in events, key + ' has no attached motor')
        if key == 'upper':
            _near(events['deployment'], main['separation'], 'upper deployment')
        else:
            require('deployment' not in events, 'unexpected payload deployment')
        return
    cfg = p['boosters'][int(key.split('_')[1])-1]
    _, drop, burnout = stages[key]
    _near(section['begin_s'], drop, key + ' release')
    if burnout > drop:
        _near(events['burnout'], burnout, key + ' burnout')
        require(section['start_mass_kg'] > section['end_mass_kg'], key + ' detached fuel consumption')
    else:
        require('burnout' not in events, key + ' repeated attached burnout')
    trigger = cfg.get('recovery_trigger', 'separation')
    if trigger == 'none':
        require('deployment' not in events, key + ' unexpected deployment')
    else:
        start = drop if trigger == 'separation' else events['apogee']
        _near(events['deployment'], max(burnout, start + cfg.get('recovery_delay_s', 0.)), key + ' deployment')


def _stage_history(p, result, stages):
    """Verify per-stage impulse partition independently from the piecewise curves."""
    history = result['stage_history']
    if not p.get('boosters'):
        require(not history, 'unexpected stage history')
        return
    require(len(history) == len(stages), 'missing stage history')
    for i, (row, cfg) in enumerate(zip(history, [*p['boosters'], p['motor']], strict=True), 1):
        key = 'primary' if i == len(stages) else f'booster_{i}'
        start, drop, burnout = stages[key]
        require(row['stage'] == i, 'wrong stage number')
        _near(row['ignition_time_s'], start, key + ' ignition')
        _near(row['burnout_time_s'], burnout, key + ' burnout')
        nodes, thrust = np.asarray(cfg['curve'], dtype=float).T
        total = float(np.diff(nodes) @ ((thrust[:-1]+thrust[1:])*.5))
        _near(row['total_impulse_ns'], total, key + ' total impulse')
        _near(row['delivered_impulse_ns'], total, key + ' delivered impulse')
        detached = 0.
        if drop is not None:
            _near(row['separation_time_s'], drop, key + ' separation')
            _near(row['separation_mass_kg'], result['sections'][key]['start_mass_kg'], key + ' separation mass')
            detached = total * float(fuel(cfg, np.array([drop-start]))[0]) / cfg['propellant_mass_kg']
        else:
            require(row['separation_time_s'] is None, 'final stage should not be released')
        _near(row['detached_impulse_ns'], detached, key + ' detached impulse')
        _near(row['attached_impulse_ns'], total-detached, key + ' attached impulse')


def validate_snapshot(p, result):
    """Validate retained evidence again during collection, regardless of the worker's verdict."""
    stages, parts = schedule(p), recovery_parts(p)
    sections = result['sections']
    require(set(sections) == set(stages) | set(parts), 'unexpected or missing flying section')
    require(result['stages'] == len(stages), 'stage count')
    require(result['status'] == 'landed' and result['solver'] == p['solver']['method'], 'status or solver')
    required_checks = {k: t for k, (_, t, _) in stages.items() if k != 'primary'}
    main = _events('primary', sections['primary'])
    _main_events(p, main, stages)
    if parts:
        required_checks['+'.join(parts)] = main['separation']
    checks = result['separation_checks']
    require([c['section'] for c in checks] == list(required_checks), 'absent or reordered separation checks')
    for entry in checks:
        key = entry['section']
        _near(entry['time_s'], required_checks[key], key + ' balance time')
        _residuals(entry, BALANCE_LIMITS, key)
    for key, section in sections.items():
        require(section['status'] == 'landed' and section['dof'] == 6, key + ' status or DOF')
        require(section['solver'] == p['solver']['method'], key + ' wrong solver')
        require(type(section['samples']) is int and section['samples'] >= 2, key + ' missing samples')
        require(len(section['xy']) == 2 and all(map(finite, section['xy'])), key + ' landing point')
        _residuals(section, RESIDUAL_LIMITS, key)
        begin, end = section['begin_s'], section['landing_s']
        require(finite(begin) and finite(end) and 0. <= begin < end <= p['solver']['max_time_s'], key + ' times')
        require(finite(section['peak_m']) and finite(section['peak_s']) and 0. <= section['peak_s'] <= end,
                key + ' peak')
        require(finite(section['sampled_peak_m']) and section['sampled_peak_m'] <= section['peak_m'] + 1.e-6,
                key + ' peak below trajectory')
        expected = expected_mass(p, key, np.array([begin, end]), main.get('separation'))
        _near(section['start_mass_kg'], expected[0], key + ' starting mass', 1.e-10)
        _near(section['end_mass_kg'], expected[1], key + ' landed mass', 1.e-10)
        if key == 'primary':
            _near(begin, 0., 'first time')
        else:
            _child_events(p, key, section, _events(key, section), main, stages)
    propellant = sum(motor['propellant_mass_kg'] for motor in [p['motor'], *p.get('boosters', [])])
    dry = sum(s['end_mass_kg'] for s in sections.values())
    _near(sections['primary']['start_mass_kg'], dry+propellant, 'total mass budget', 1.e-10)
    _near(result['time_s'], sections['primary']['landing_s'], 'primary time')
    _near(result['quaternion_error'], max(s['quaternion_error'] for s in sections.values()), 'norm summary', 1.e-15)
    _near(result['peak_m'], max(s['peak_m'] for k, s in sections.items() if k != 'payload'), 'all-stage peak')
    _stage_history(p, result, stages)


def snapshot(p, flight):
    summary = flight['summary']
    tracks = {'primary': flight}
    tracks.update({f'booster_{i}': child for i, child in enumerate(flight.get('boosters', []), 1)})
    tracks.update({key: flight[key] for key in ('upper', 'payload') if key in flight})
    require(summary.get('stage_separations', 0) == len(p.get('boosters', [])), 'stage separation count')
    require(not flight.get('fixed_fallback'), 'unexpected fallback')
    separation = next((e['time_s'] for e in flight['events'] if e['event'] == 'separation'), None)
    ground = surface(p)
    sections = {}
    offset = pad_height(p)
    _near(summary['launch_cg_height_m'], offset, 'ignition CG height')
    carrier = {row['time_s']: row for row in flight['samples']}
    for key, part in tracks.items():
        try:
            if key != 'primary':
                check_handoff_height(p, key, part, carrier[part['release_time_s']], offset)
                _near(summary[key+'_apogee_m'], part['apogee_m'], key+' peak datum')
            sections[key] = _track(p, key, part, separation, ground)
        except (KeyError, ValueError, TypeError) as error:
            raise ValueError(f'{key}: {error}') from error
    result = dict(status=flight['status'], peak_m=summary['apogee_m'], stages=summary.get('stage_count', 1),
                  solver=flight['solver_id'], time_s=summary['flight_time_s'], sections=sections,
                  quaternion_error=max(s['quaternion_error'] for s in sections.values()),
                  separation_checks=flight['separation_checks'], stage_history=flight.get('stage_history', []))
    validate_snapshot(p, result)
    return result


def differences(left, right):
    """Take the worst error over all tracks, without rounding times or coordinates."""
    a, b = left['sections'], right['sections']
    require(a.keys() == b.keys(), 'different flying sections')
    values = dict(landing_mm=0., peak_mm=1000*abs(left['peak_m']-right['peak_m']), event_ms=0.)
    for key, x in a.items():
        y = b[key]
        require(x['status'] == y['status'] == 'landed', key + ' status mismatch')
        require([e[0] for e in x['events']] == [e[0] for e in y['events']], key + ' event sequence mismatch')
        dt = [abs(x[k]-y[k]) for k in ('begin_s', 'peak_s', 'landing_s')]
        dt.extend(abs(e[1]-f[1]) for e, f in zip(x['events'], y['events'], strict=True))
        delta = dict(landing_mm=1000*math.dist(x['xy'], y['xy']),
                     peak_mm=1000*abs(x['peak_m']-y['peak_m']), event_ms=1000*max(dt))
        for field, error in delta.items():
            require(finite(error), f'{key} non-finite {field}')
            values[field] = max(values[field], error)
    return values


def within_limits(errors):
    return all(finite(errors[k]) and 0. <= errors[k] <= limit for k, limit in LIMITS.items()) and (
        errors['landing_mm'] < LIMITS['landing_mm'])


def run(index):
    p = project(index)
    identity = case_id(index, p)
    try:
        row = dict(**identity, **snapshot(p, run_project(p, compare_models=False)['flight']), errors=[])
        if selected(index):
            q = reference(p)
            require(digest(q) == identity['reference_sha256'], 'changed reference inputs')
            row['reference'] = snapshot(q, run_project(q, compare_models=False)['flight'])
            delta = differences(row, row['reference'])
            row.update(delta)
            if not within_limits(delta):
                row['errors'].append('cross-solver tolerance exceeded')
        require(digest(p) == identity['input_sha256'], 'mutated inputs')
        encode(row)
        return row
    except Exception as exc:
        return dict(**identity, errors=[f'{type(exc).__name__} {exc}'])


def source_manifest():
    """Include physics, configuration, dependencies and both verification programs."""
    sources = [
        ROOT/'requirements.txt', ROOT/'tools/build_native.py', Path(__file__).resolve(),
        ROOT/'tools/ci/v4_platforms.py', DEMO,
    ]
    # Keep optional native providers and new numerical submodules covered. The front
    # end and plot renderers cannot affect this headless run.
    for file in (ROOT/'rocket').rglob('*'):
        if file.suffix not in ('.py', '.pxi', '.pyx') or file.stem.endswith(('_ui', '_report')):
            continue
        if file.stem not in ('gui', 'report', 'replay', 'plot_fonts', 'plot_view', 'ui_style', 'desktop_jobs'):
            sources.append(file)
    hashes = {file.relative_to(ROOT).as_posix(): hashlib.sha256(
        file.read_bytes().replace(b'\r\n', b'\n')).hexdigest() for file in sources}
    require(all('rocket/'+name+'.py' in hashes for name in
                ('kernel', 'rigid', 'terrain', 'section_model', 'stages', 'separation')), 'missing solver source')
    return hashes


def fingerprint():
    return digest(source_manifest())


def _git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, stderr=subprocess.DEVNULL,
                                   text=True, encoding='utf-8').strip()


def batch_identity(ci=False):
    """Local previews carry a revision for audit but never qualify as an Actions batch."""
    try:
        head = _git('rev-parse', 'HEAD')
    except (OSError, subprocess.CalledProcessError):
        head = None
    if not ci:
        return dict(ci=False, commit=head)
    env = os.environ
    require(env.get('GITHUB_ACTIONS') == 'true', 'CI qualification requires GitHub Actions')
    require(head and head == env.get('GITHUB_SHA') and re.fullmatch('[0-9a-f]{40}', head), 'wrong checkout')
    run, attempt = env.get('GITHUB_RUN_ID', ''), env.get('GITHUB_RUN_ATTEMPT', '')
    require(all(re.fullmatch('[1-9][0-9]*', value) for value in (run, attempt)), 'missing Actions run or attempt')
    require(env.get('GITHUB_REPOSITORY') and env.get('GITHUB_WORKFLOW_REF'), 'missing repository or workflow')
    require(not _git('status', '--porcelain', '--untracked-files=all', '--', *source_manifest()),
            'modified qualification sources')
    return dict(ci=True, commit=head, run=run, attempt=int(attempt), repository=env['GITHUB_REPOSITORY'],
                workflow=env['GITHUB_WORKFLOW_REF'])


def environment():
    return dict(system=platform.system(), arch=platform.machine(), system_version=platform.release(),
                implementation=platform.python_implementation(), python=platform.python_version(),
                bits=struct.calcsize('P')*8, numpy=np.__version__, scipy=scipy.__version__,
                runner_os=os.environ.get('RUNNER_OS'), runner_arch=os.environ.get('RUNNER_ARCH'))


def check_environment(info, name):
    fields = ('system', 'arch', 'runner_os', 'runner_arch')
    require(tuple(info[k] for k in fields) == PLATFORMS[name], f'wrong native platform for {name}')
    require(info['implementation'] == 'CPython' and info['python'].startswith('3.12.') and info['bits'] == 64,
            'expected native CPython 3.12')
    require(info['numpy'] == np.__version__ and info['scipy'] == scipy.__version__, 'mixed NumPy or SciPy')


def expected_inputs(count):
    ids = [case_id(i, project(i)) for i in range(count)]
    require(len({item['input_sha256'] for item in ids}) == count, 'repeated project')
    return ids


def require_compiled(row):
    for snapshot in (row, row.get('reference')):
        if snapshot is None:
            continue
        for key, part in snapshot['sections'].items():
            require(part.get('calc_path') == 'compiled', f'{key}: expected compiled six-DOF equations')


def capture(output, count=COUNT, workers=3, native=None):
    require(1 <= count <= COUNT and workers > 0, f'choose 1–{COUNT} cases and positive workers')
    info = environment()
    if native:
        require(count == COUNT, 'CI qualification requires all 1000 cases')
        check_environment(info, native)
    batch = batch_identity(bool(native))
    manifest = source_manifest()
    _demo.cache_clear()
    cases = expected_inputs(count)
    header = dict(protocol=PROTOCOL, version=__version__, source=digest(manifest), files=manifest,
                  count=count, comparisons=sum(selected(i) for i in range(count)), workers=workers,
                  platform=native, environment=info, batch=batch, inputs_sha256=digest(cases),
                  rows_sha256='0'*64)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    failed = 0
    checksum = hashlib.sha256()
    # Reserve exactly 64 bytes of the JSONL header for the final checksum. An
    # interrupted run or mid-run source change cannot yield a valid artifact.
    with output.open('xb') as report:
        report.write(encode(header)+b'\n')
        report.flush()
        with ProcessPoolExecutor(workers) as pool:
            for case, row in zip(cases, pool.map(run, range(count)), strict=True):
                require(all(row.get(k) == value for k, value in case.items()), 'different worker inputs')
                if native and not row['errors']:
                    require_compiled(row)
                line = encode(row)+b'\n'
                report.write(line)
                checksum.update(line)
                report.flush()
                if row['errors']:
                    failed += 1
                    print(row['index'], row['family'], row['errors'], flush=True)
                if (row['index']+1) % 100 == 0:
                    print(row['index']+1, 'completed', failed, 'failed', flush=True)
        require(header['source'] == fingerprint(), 'sources changed during this run')
        require(batch_identity(bool(native)) == batch, 'checkout or workflow batch changed')
        header['rows_sha256'] = checksum.hexdigest()
        report.seek(0)
        report.write(encode(header)+b'\n')
    print(count, 'completed', header['comparisons'], 'cross-solver pairs,', failed, 'failed', flush=True)
    return failed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--count', type=int, default=COUNT, help='local development prefix only')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--platform', choices=PLATFORMS, help='verify native GitHub Actions runner identity')
    args = parser.parse_args()
    try:
        failures = capture(args.output, args.count, args.workers, args.platform)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    raise SystemExit(bool(failures))
