"""Loads at a detached body's own CG, using body XYZ with Z towards its nose."""
import math

from .atmosphere import G0
from .rigid import RigidBody, basis, euler_rates, qdot
from .section_model import section_config
from .stages import booster_properties, stage_attitude


def _transform(axes, vector):
    return tuple(math.sumprod(row, vector) for row in zip(*axes, strict=True))


class SectionLoads:
    """The attached vehicle never evaluates these forces after handing off a body."""

    def __init__(self, run, name, index):
        self.run, self.name, self.index = run, name, index
        self.wind, self.atmosphere = run.models.wind, run.models.atmosphere
        self.gravity = getattr(self.atmosphere, 'gravity', lambda h: G0)
        self.altitude = run.launch['altitude_m']
        self.factor = run.env.get('mass_factor', 1.)
        self.diameter = run.p['body']['diameter_m']
        self.area = math.pi*(self.diameter/2.)**2
        self.stage = None if index is None else run.motor.config[index]
        self.body = section_config(run.p, name, self.stage)
        self.length = self.body['length_m']
        self.scale = run.env.get('cd_factor', 1.)
        self.burnout = None
        if index is not None:
            self.motor = run.motor.motors[index]
            self.ignition = run.motor.starts[index]
            self.burnout = run.motor.stops[index]
            self.scale *= self.stage.get('drag_scale', 1.)
            self.settings = stage_attitude(run.p, self.stage)
            angles = ('thrust_tilt_east_deg', 'thrust_tilt_north_deg')
            x, y = (math.tan(math.radians(self.settings[k]+run.env.get(k, 0.))) for k in angles)
            norm = math.hypot(x, y, 1.)
            self.direction = (x/norm, y/norm, 1./norm)
            self.part = booster_properties(self.stage, 0., self.diameter, self.factor)
        else:
            self.part = run.dynamics.rigid.removable[name]
        if name == 'payload':
            sep = run.p['separation']
            heading = math.radians(sep['heading_deg'])
            self.sink = sep['sink_m_s']
            glide = sep['glide_m_s']
            self.trim = math.hypot(glide, self.sink)
            self.target = (glide*math.sin(heading)/self.trim, glide*math.cos(heading)/self.trim,
                           -self.sink/self.trim)

    def properties(self, t):
        if self.index is None or t >= self.burnout:
            return self.part, 0., 0.
        force, fuel, _ = self.motor.at(t-self.ignition)
        body = booster_properties(self.stage, fuel, self.diameter, self.factor)
        return body, force*self.run.dynamics.tf, fuel*self.factor

    def _trim(self, velocity, axes, omega, gravity, roll):
        # Reduced-order fixed-wing trim. The transient horizontal glide follows
        # the instantaneous nose. At trim the specified air glide/sink is exact.
        axis = axes[2]
        rate = gravity/self.sink
        force = tuple(self.part.mass*rate*(goal-actual) for goal, actual in
                      zip((self.trim*axis[0], self.trim*axis[1], 0.), velocity, strict=True))
        x, y, z = (math.sumprod(a, self.target) for a in axes)
        # Use the shortest pitch/yaw rotation. A half turn has no unique axis.
        cross = math.hypot(x, y)
        angle = math.atan2(cross, z)
        sx, sy = (-y/cross, x/cross) if cross > 1.e-12 else (1., 0.)
        freq = gravity/self.trim
        damping = 2.*freq*(.8+self.body['angular_damping'])
        l, m = (self.part.inertia[i]*(freq**2*angle*d-damping*omega[i])
                for i, d in enumerate((sx, sy)))
        return force, (l, m, roll), 0.

    def _body_loads(self, rho, velocity, axes, omega, body, speed, thrust, cda, roll):
        x, y, z = (math.sumprod(a, velocity) for a in axes)
        a, b, _ = omega
        cfg, length, d = self.body, self.length, self.diameter
        cg = body.cg+self.run.env.get('cg_shift_m', 0.) if self.stage else length/2.
        cp = cg-length*cfg['cp_fraction']
        # Crossflow at the pressure centre includes omega cross r.
        u, v = x+b*cp, y-a*cp
        scale = .5*rho*self.scale
        cross = scale*cfg['normal_cd']*d*length
        lateral = -cross*math.hypot(u, v)
        fx, fy = lateral*u, lateral*v
        fz = -scale*cfg['axial_cd']*self.area*abs(z)*z
        damp = cross*length**2*cfg['angular_damping']*(speed+length*math.hypot(a, b))
        l, m, n = -cp*fy, cp*fx, roll
        if thrust:
            tx, ty, tz = (thrust*k for k in self.direction)
            fx, fy, fz = fx+tx, fy+ty, fz+tz
            rx, ry = self.settings['thrust_offset_east_m'], self.settings['thrust_offset_north_m']
            arm = cg-length
            l, m, n = l+ry*tz-arm*ty, m+arm*tx-rx*tz, n+rx*ty-ry*tx
            mdot = thrust/self.run.dynamics.tf*self.motor.propellant_mass_kg/self.motor.total_impulse_ns
            damp += self.settings['jet_damping_factor']*self.factor*mdot*arm**2
        chute_load = 0.
        if cda:
            arm = cg-length*cfg['attachment_fraction']
            u, v = x+b*arm, y-a*arm
            speed_at_tether = math.hypot(u, v, z)
            drag = -.5*rho*cda*speed_at_tether
            chute_load = -drag*speed_at_tether
            fx, fy, fz = fx+drag*u, fy+drag*v, fz+drag*z
            l, m = l-arm*drag*v, m+arm*drag*u
        return _transform(axes, (fx, fy, fz)), (l-damp*a, m-damp*b, n), chute_load

    def evaluate(self, t, y, cda, detailed=False):
        body, thrust, fuel = self.properties(t)
        altitude = self.altitude+y[2]
        rho = self.atmosphere.at(min(20000., max(-500., altitude))).density
        gravity = self.gravity(altitude)
        wind = self.wind.velocity(t, y[:3])
        velocity = (y[3]-wind[0], y[4]-wind[1], y[5]-wind[2])
        speed = math.hypot(*velocity)
        rate, fields = (), {}
        if self.run.rigid:
            quat, omega = y[6:10], y[10:13]
            axes = basis(quat)
            d = self.diameter
            roll = .5*rho*self.area*d*speed*(speed*self.body['roll_moment']
                                              -.5*d*self.body['roll_damping']*omega[2])
            if self.name == 'payload':
                force, moments, chute_load = self._trim(velocity, axes, omega, gravity, roll)
            else:
                force, moments, chute_load = self._body_loads(
                    rho, velocity, axes, omega, body, speed, thrust, cda, roll)
            alpha = euler_rates(omega, moments, body.inertia)
            rate = qdot(quat, omega)+alpha
            if detailed:
                fields = RigidBody.fields(quat, omega, body.inertia, moments, alpha)
                ae, an, au = axes[2]
                we, wn, wu = _transform(axes, omega)
                fields.update(axis_east=ae, axis_north=an, axis_up=au, omega_east_rad_s=we,
                              omega_north_rad_s=wn, omega_up_rad_s=wu)
        else:
            # Compatibility path for a stack with quaternion mode switched off.
            body_cda = self.body['axial_cd']*self.area*self.scale
            force = tuple(-.5*rho*(body_cda+cda)*speed*v for v in velocity)
            chute_load = .5*rho*cda*speed**2
        fx, fy, fz = force
        derivative = (y[3], y[4], y[5], fx/body.mass, fy/body.mass, fz/body.mass-gravity)+rate
        if not detailed:
            return derivative
        fields.update(mass_kg=body.mass, thrust_n=thrust, remaining_propellant_kg=fuel,
                      recovery_cda_m2=cda, chute_force_n=chute_load, airspeed_m_s=speed,
                      acceleration_east_m_s2=derivative[3], acceleration_north_m_s2=derivative[4],
                      acceleration_m_s2=derivative[5])
        if self.stage:
            fields.update(stage=self.index+1, cg_m=body.cg+self.run.env.get('cg_shift_m', 0.))
        return fields
