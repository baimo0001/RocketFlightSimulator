"""Mass, impulse and independent trajectory checks for separated recovery."""
import math
import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from rocket.accelerator import Point, bind
from rocket.atmosphere import G0, StandardAtmosphere
from rocket.dynamics import FlightDynamics
from rocket.kernel import integrate_flight
from rocket.mass import MassModel, SeparatingMass
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.project import ProjectError, default_project, validate_project


def velocity(sample):
    return np.array([sample[key] for key in ('velocity_east_m_s', 'velocity_north_m_s', 'velocity_m_s')])


class SeparationTests(unittest.TestCase):
    def setUp(self):
        self.p = default_project()
        self.motor = build_motor(self.p)
        self.p['recovery'].update(mode='ascent_altitude', deploy_altitude_m=90., delay_s=.1,
                                  inflation_time_s=.5, area_m2=.04)
        self.config = self.p['separation']
        self.config.update(enabled=True, layout='split', heading_deg=90., ejection_speed_m_s=2.)
        self.p['solver'].update(max_step_s=.08, output_step_s=.25)

    def fly(self, env=None, **options):
        validate_project(self.p)
        return integrate_flight(self.p, self.motor, env, **options)

    def test_point_masses_are_already_present_and_removed_only_once(self):
        self.config.update(payload_mass_kg=.04)
        loaded = MassModel(self.p, self.motor, mass_factor=1.12, cg_shift_m=.002)
        times = {}
        model = SeparatingMass(loaded, self.p, dict(mass_factor=1.12, cg_shift_m=.002), times)
        t = self.motor.duration + 1.
        original = loaded.at(t)
        self.assertEqual(original, model.at(t))
        times.update(primary=t, main=t+1.)
        retained = model.at(t)
        self.assertEqual(model.at(t-1.e-12), loaded.at(t-1.e-12))
        self.assertEqual(model.at(t+2.), retained)
        self.assertAlmostEqual(retained.mass_kg, original.mass_kg - (.04+.025)*1.12)
        components = [(retained.mass_kg, retained.cg_m), (.04*1.12, .272), (.025*1.12, .112)]
        self.assertAlmostEqual(sum(m*x for m, x in components), original.mass_kg*original.cg_m)
        self.assertAlmostEqual(retained.inertia_kg_m2 + sum(m*(x-original.cg_m)**2 for m, x in components),
                               original.inertia_kg_m2, places=13)

    def test_invalid_mass_position_and_moments_are_rejected(self):
        for key, value in [('upper_mass_kg', 0.), ('payload_mass_kg', -.001),
                           ('upper_mass_kg', .18), ('upper_position_m', .86),
                           ('upper_mass_kg', .12)]:
            with self.subTest(key=key, value=value):
                p = dict(self.p, separation=dict(self.config, **{key: value}))
                with self.assertRaises(ProjectError):
                    validate_project(p)

    def test_empty_side_and_tethered_top_preserve_single_body(self):
        self.p['wind']['speed_m_s'] = 3.
        self.config['enabled'] = False
        original = self.fly()
        for layout in ('side', 'top'):
            with self.subTest(layout=layout):
                self.config.update(enabled=True, layout=layout)
                result = self.fly()
                self.assertNotIn('upper', result)
                self.assertNotIn('payload', result)
                self.assertNotIn('separation', [e['event'] for e in result['events']])
                self.assertEqual(result['samples'], original['samples'])

    def test_canopy_exit_uses_the_selected_direction_without_changing_drag(self):
        self.config.update(layout='side', canopy_speed_m_s=3.)
        side = self.fly()
        self.config['layout'] = 'top'
        top = self.fly()
        self.assertEqual(side['samples'], top['samples'])
        vz = side['summary']['deployment_airspeed_m_s']
        for flight, axis, angle, airspeed in (
            (side, [1., 0., 0.], 90., math.hypot(vz, 3.)),
            (top, [0., 0., 1.], 180., vz+3.),
        ):
            summary = flight['summary']
            rho = StandardAtmosphere().at(summary['deployment_altitude_m']).density
            np.testing.assert_allclose(summary['canopy_exit_direction_enu'], axis, atol=1.e-12)
            self.assertAlmostEqual(summary['canopy_exit_flow_angle_deg'], angle)
            self.assertAlmostEqual(summary['canopy_exit_airspeed_m_s'], airspeed)
            self.assertAlmostEqual(summary['canopy_exit_q_pa'], .5*rho*airspeed**2)
            self.assertEqual(summary['opening_load_estimate_n'], side['summary']['opening_load_estimate_n'])

    def test_impulse_and_landing_energy_for_all_layouts(self):
        for layout, glider in [('side', .04), ('top', .04), ('split', 0.), ('split', .04)]:
            with self.subTest(layout=layout, payload=glider):
                self.config.update(layout=layout, payload_mass_kg=glider)
                result = self.fly(dict(mass_factor=1.04))
                events = {row['event']: row for row in result['events']}
                release = events['deployment']['time_s']
                self.assertEqual(events['separation']['time_s'], release)
                body = next(row for row in result['samples'] if row['time_s'] == release)
                parts = [body]
                for name in ('upper', 'payload'):
                    if name in result:
                        child = result[name]
                        self.assertEqual(child['status'], 'landed')
                        self.assertEqual(child['release_time_s'], release)
                        self.assertAlmostEqual(child['samples'][0]['altitude_m'], body['altitude_m'])
                        self.assertAlmostEqual(child['samples'][-1]['altitude_m'], 0., places=7)
                        self.assertAlmostEqual(child['landing_energy_j'],
                                               .5*child['mass_kg']*child['landing_speed_m_s']**2)
                        parts.append(child['samples'][0])
                initial_mass = MassModel(self.p, self.motor, mass_factor=1.04).at(release).mass_kg
                self.assertAlmostEqual(sum(s['mass_kg'] for s in parts), initial_mass)
                before = np.array([0., 0., events['deployment']['velocity_m_s']])
                after = sum(s['mass_kg']*velocity(s) for s in parts)
                np.testing.assert_allclose(after, initial_mass*before, atol=1.e-10)
                expected = [2., 0., 0.] if layout == 'side' else [0., 0., 2.]
                np.testing.assert_allclose(velocity(parts[-1])-velocity(body), expected, atol=1.e-10)
                self.assertAlmostEqual(result['summary']['landing_energy_j'],
                                       .5*body['mass_kg']*result['summary']['landing_speed_m_s']**2)

    def test_glider_agrees_with_constant_wind_closed_form(self):
        self.config.update(layout='side', payload_mass_kg=.04, glide_m_s=2.5, heading_deg=0.)
        self.p['launch']['variable_gravity'] = False
        self.p['wind'].update(mode='constant', speed_m_s=1.5, direction_deg=270.)
        child = self.fly()['payload']
        first = child['samples'][0]
        sink = self.config['sink_m_s']
        tau, vz = sink/G0, first['velocity_m_s']
        peak_time = tau*math.log1p(vz/sink)
        self.assertAlmostEqual(child['apogee_time_s']-child['release_time_s'], peak_time, delta=1.e-5)
        self.assertAlmostEqual(child['apogee_m'], first['altitude_m']+tau*vz-sink*peak_time, delta=1.e-5)
        dt = child['airtime_s']
        correction = -tau*math.expm1(-dt/tau)
        self.assertAlmostEqual(first['altitude_m']+(vz+sink)*correction-sink*dt, 0., delta=1.e-5)
        for key, speed in [('east', 1.5), ('north', 2.5)]:
            expected = first[key+'_m'] + speed*dt + (first['velocity_'+key+'_m_s']-speed)*correction
            self.assertAlmostEqual(child[key+'_m'], expected, delta=1.e-5)

    def test_upper_chute_matches_constant_density_quadratic_drag_solution(self):
        self.p['recovery']['inflation_time_s'] = 0.
        air = StandardAtmosphere().at(0.)
        atmosphere = SimpleNamespace(at=lambda h: air, gravity=lambda h: G0)
        models = replace(build_models(self.p), atmosphere=atmosphere)
        upper = self.fly(models=models)['upper']
        first = upper['samples'][0]
        vz = first['velocity_m_s']
        cda = self.config['split_cd']*self.config['split_area_m2']
        terminal = math.sqrt(2*upper['mass_kg']*G0/(air.density*cda))
        peak_time = terminal/G0*math.atan(vz/terminal)
        peak = first['altitude_m'] + .5*terminal**2/G0*math.log1p((vz/terminal)**2)
        descent = terminal/G0*math.acosh(math.exp(G0*peak/terminal**2))
        self.assertAlmostEqual(upper['apogee_m'], peak, delta=1.e-5)
        self.assertAlmostEqual(upper['airtime_s'], peak_time+descent, delta=1.e-5)
        self.assertAlmostEqual(upper['landing_speed_m_s'], terminal, delta=1.e-5)
        self.assertAlmostEqual(upper['opening_load_estimate_n'],
                               .5*air.density*cda*vz**2*self.p['recovery']['opening_coefficient'])

    def test_common_peak_before_release_is_preserved(self):
        self.p['recovery'].update(mode='apogee', delay_s=.5)
        result = self.fly()
        upper = result['upper']
        self.assertEqual(upper['apogee_m'], result['summary']['apogee_m'])
        self.assertEqual(upper['apogee_time_s'], result['summary']['apogee_time_s'])
        self.assertGreater(upper['apogee_m'], upper['samples'][0]['altitude_m'])

    def test_truncation_and_missed_trigger_do_not_manufacture_landings(self):
        self.config.update(payload_mass_kg=.04)
        self.p['solver']['max_time_s'] = 25.
        result = self.fly(retain_samples=False)
        self.assertEqual(result['status'], 'landed')
        self.assertIsNone(result['summary']['max_drift_m'])
        for name in ('upper', 'payload'):
            self.assertEqual(result[name]['status'], 'truncated')
            self.assertEqual(result[name]['samples'], [])
            for key in ('landing_time_s', 'east_m', 'north_m', 'airtime_s', 'landing_energy_j'):
                self.assertIsNone(result[name][key])
        self.p['recovery'].update(deploy_altitude_m=1000., fallback_s=0.)
        missed = self.fly()
        self.assertIsNone(missed['summary']['canopy_exit_airspeed_m_s'])
        self.assertIsNone(missed['summary']['canopy_exit_q_pa'])
        self.assertEqual(missed['upper']['status'], 'not_released')
        self.assertEqual(missed['payload']['status'], 'not_released')
        self.assertEqual(missed['samples'][-1]['mass_kg'], MassModel(self.p, self.motor).dry)

    def test_recoil_can_define_apogee_and_unlock_the_main_immediately(self):
        self.config['enabled'] = False
        self.p['recovery']['mode'] = 'none'
        control = self.fly(ascent_only=True, retain_samples=False)
        when = control['summary']['apogee_time_s']-.01
        self.config['enabled'] = True
        self.p['motor']['ejection_delay_s'] = when-self.motor.burnout_time
        self.p['recovery'].update(mode='motor_delay', delay_s=0.)
        self.p['recovery']['main'].update(enabled=True, mode='altitude', deploy_altitude_m=1000.)
        result = self.fly()
        events = {e['event']: e for e in result['events']}
        self.assertGreater(events['deployment']['velocity_m_s'], 0.)
        self.assertLess(events['separation']['velocity_m_s'], 0.)
        self.assertAlmostEqual(events['apogee']['time_s'], when)
        self.assertAlmostEqual(events['main_deployment']['time_s'], when)
        self.assertEqual(result['status'], 'landed')
        short = self.fly(ascent_only=True)
        self.assertEqual(short['status'], 'apogee')
        self.assertAlmostEqual(short['summary']['flight_time_s'], when)
        self.assertIsNone(short['upper']['landing_time_s'])
        self.assertEqual(short['upper']['status'], 'apogee')
        self.assertGreater(short['upper']['apogee_time_s'], when)
        self.assertAlmostEqual(short['summary']['apogee_m'], result['summary']['apogee_m'], places=6)

    @unittest.skipUnless(Point and os.environ.get('NEBULA_PURE_PYTHON') != '1', 'Compiled solver required')
    def test_compiled_release_state_and_fixed_mesh_match_python(self):
        from rocket import _point
        if not getattr(_point, 'PAYLOAD_SEPARATION', False):
            self.skipTest('Old local extension')
        self.config.update(payload_mass_kg=.04)
        env = dict(mass_factor=.97, cg_shift_m=.002)
        deployed = {}
        d = FlightDynamics(self.p, self.motor, env, build_models(self.p, env), (0., 0., 1.), deployed)
        fast = bind(d, False)
        state = np.array([0., 0., 90., 1., 0., 25., 0., 0., 1., 0., .02, 0.])
        for t in (1.99, 2., 2.1, 3., 1.99):
            if t >= 2.:
                deployed['primary'] = 2.
            np.testing.assert_allclose(fast(t, state, True)['mass'], d.mass.at(t), rtol=1.e-13)
            np.testing.assert_allclose(fast(t, state), d.evaluate(t, state), atol=1.e-12)
        with patch.object(_point, 'PAYLOAD_SEPARATION', False):
            self.assertIsNone(bind(d, False))
        with patch.dict(os.environ, NEBULA_PURE_PYTHON='1'):
            reference = self.fly(env, retain_samples=False)
        self.p['solver']['method'] = 'fixed-DOP853'
        fixed = self.fly(dict(env, fixed_mesh=True), retain_samples=False)
        self.assertEqual(fixed['solver_id'], 'fixed-DOP853')
        for key in ('apogee_m', 'upper_apogee_m', 'payload_apogee_m', 'flight_time_s', 'landing_energy_j'):
            self.assertAlmostEqual(fixed['summary'][key], reference['summary'][key], delta=.001)
