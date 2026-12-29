"""Closed-form checks of the Python RHS, independent of the compiled solver."""
import math

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.project import default_project


def vehicle(**settings):
    p = default_project()
    p['rigid_body'] = settings
    p['launch']['variable_gravity'] = False
    p['wind'].update(mode='constant', speed_m_s=0.)
    return FlightDynamics(p, build_motor(p), {}, build_models(p), (0., 0., 1.), {})


def state(speed=0., pitch=0., spin=0.):
    return np.array([0., 0., 0., 0., 0., speed, math.cos(pitch/2), 0.,
                     math.sin(pitch/2), 0., 0., 0., spin])


def test_ten_precession_cycles_converge_to_the_complex_solution():
    d = vehicle()
    # Dry vehicle, stationary in still air. Integrate the rotational subsystem
    # of the real RHS with all external moments identically zero.
    y = state(spin=3.)
    y[10:12] = (.63, -.24)
    fields = d.evaluate(2., y, details=True)['rigid']
    i = fields['inertia_x_kg_m2']
    assert i == fields['inertia_y_kg_m2']
    lam = (fields['inertia_z_kg_m2']-i)*y[12]/i
    t = np.linspace(0., 20*math.pi/abs(lam), 1001)
    exact = complex(*y[10:12])*np.exp(1j*lam*t)

    def rhs(time, attitude):
        return d.evaluate(time+2., (0.,)*6+tuple(attitude))[6:]

    errors = []
    for tolerance in [1.e-7, 1.e-8, 1.e-9, 1.e-10]:
        sol = solve_ivp(rhs, (0., t[-1]), y[6:], t_eval=t, method='DOP853',
                        rtol=tolerance, atol=tolerance*.01)
        assert sol.success
        transverse = sol.y[4]+1j*sol.y[5]
        phase = np.abs(np.angle(transverse/exact))
        errors.append(phase[-1])
        assert np.max(phase) < tolerance*100
        assert np.max(np.abs(abs(transverse)-abs(exact))) < tolerance*100
        assert np.all(sol.y[6] == y[12])
        assert np.max(np.abs(np.linalg.norm(sol.y[:4], axis=0)-1.)) < tolerance*100
    assert all(a > b for a, b in zip(errors, errors[1:], strict=False)), errors
    assert errors[-1] < 1.e-8


@pytest.mark.parametrize('spin,drive', [(-6., .012), (5., -.02), (12., 0.)])
def test_roll_uses_diameter_twice_in_the_damping_term(spin, drive):
    d = vehicle(roll_moment=drive, roll_damping=.35, inertia_z_factor=1.8)
    v = 42.
    out = d.evaluate(3., state(v, spin=spin), details=True)
    diameter = d.p['body']['diameter_m']
    q = .5*out['air'].density*v*v
    expected = q*math.pi*diameter**3/4 * (drive-.35*spin*diameter/(2*v))
    assert out['rigid']['torque_z_nm'] == pytest.approx(expected, rel=2.e-14)
    assert out['derivative'][12] == pytest.approx(expected/out['rigid']['inertia_z_kg_m2'], rel=2.e-14)


def test_small_pitch_error_is_restoring_with_the_correct_arm():
    d = vehicle()
    v, eps = 37., 1.e-6
    near = [d.evaluate(3., state(v, pitch=x), details=True) for x in (-eps, eps)]
    pitch = [row['derivative'][11]*row['rigid']['inertia_y_kg_m2'] for row in near]
    row = near[0]
    slope = (pitch[1]-pitch[0])/(2*eps)
    cn, cp = row['coefficients'].normal_gradient, row['coefficients'].cp_m
    area = math.pi*d.p['body']['diameter_m']**2/4
    expected = -.5*row['air'].density*v*v*area*cn*(cp-row['mass'].cg_m)
    assert slope < 0.
    assert slope == pytest.approx(expected, rel=1.e-10)


def test_terminal_descent_balances_weight_with_body_plus_open_chute():
    d = vehicle()
    d.deployments['primary'] = 2.
    p, chute = d.p['body'], d.p['recovery']
    cda = (chute['area_m2']*chute['drag_coefficient']
           + p['drag_scale']*p['drag_coefficient']*math.pi*p['diameter_m']**2/4)
    mass = sum(part['mass_kg'] for part in p['parts']) + d.p['motor']['dry_mass_kg']
    v = math.sqrt(2*mass*9.80665/(d.models.atmosphere.at(0.).density*cda))
    assert d.evaluate(4., state(-v))[5] == pytest.approx(0., abs=1.e-12)
    assert d.evaluate(4., state(-v*.99))[5] < 0. < d.evaluate(4., state(-v*1.01))[5]


@pytest.mark.parametrize('t', [.02, .1, .9, 1.44, 2.])
def test_propellant_mass_first_moment_and_three_inertia_derivatives(t):
    d = vehicle(inertia_x_factor=.8, inertia_y_factor=1.25, inertia_z_factor=1.6)
    y = state(25.)
    motor = d.p['motor']
    times, forces = zip(*motor['curve'], strict=True)
    impulse = sum((b[0]-a[0])*(a[1]+b[1])/2 for a, b in
                  zip(motor['curve'], motor['curve'][1:], strict=False))
    mdot = -motor['propellant_mass_kg']*np.interp(t, times, forces, right=0.)/impulse
    mass = d.mass.at(t)
    arm = motor['propellant_position_m'] - mass.cg_m
    transverse = mdot*(motor['length_m']**2/12 + motor['diameter_m']**2/8 + arm**2)
    axial = mdot*motor['diameter_m']**2/4
    predicted = [mdot, mdot*arm/mass.mass_kg, .8*transverse, 1.25*transverse, 1.6*axial]

    def properties(time):
        row = d.evaluate(time, y, details=True)
        return np.array([row['mass'].mass_kg, row['mass'].cg_m,
                         *(row['rigid'][f'inertia_{k}_kg_m2'] for k in 'xyz')])

    h = 1.e-5
    assert mass.mass_flow_kg_s == pytest.approx(-mdot, abs=1.e-14)
    np.testing.assert_allclose((properties(t+h)-properties(t-h))/(2*h), predicted,
                               rtol=5.e-8, atol=2.e-11)
