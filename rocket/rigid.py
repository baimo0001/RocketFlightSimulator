"""Body-to-ENU Hamilton quaternion [w,x,y,z], body Z towards the nose."""
import math

from .project import ProjectError

DEFAULTS = dict(roll_deg=0., spin_deg_s=0., roll_moment=0., roll_damping=.12,
                inertia_x_factor=1., inertia_y_factor=1., inertia_z_factor=1.)


def validate(config):
    if not isinstance(config, dict) or set(config)-DEFAULTS.keys():
        raise ProjectError('六自由度配置存在未知字段。')
    for key, value in config.items():
        low, high = ((.01, 100.) if key.startswith('inertia') else {
            'roll_deg': (-360., 360.), 'spin_deg_s': (-36000., 36000.),
            'roll_moment': (-2., 2.), 'roll_damping': (0., 50.),
        }[key])
        if type(value) not in (int, float) or not low <= value <= high:
            raise ProjectError(f'六自由度参数 {key} 须在 {low:g} 到 {high:g} 之间。')


def normalized(q):
    norm = math.hypot(*q)
    if not math.isfinite(norm) or norm < 1.e-12:
        raise ProjectError('姿态四元数无效。')
    return tuple(float(v)/norm for v in q)


def initial(axis, roll_deg):
    """Shortest rotation from ENU up to the rail, followed by body roll."""
    x, y, z = axis
    w, a, b, _ = normalized((1.+z, -y, x, 0.)) if z > -1.+1.e-12 else (0., 1., 0., 0.)
    angle = math.radians(roll_deg)/2
    c, s = math.cos(angle), math.sin(angle)
    return w*c, a*c+b*s, b*c-a*s, w*s


def basis(q):
    w, x, y, z = normalized(q)
    return ((1-2*(y*y+z*z), 2*(x*y+w*z), 2*(x*z-w*y)),
            (2*(x*y-w*z), 1-2*(x*x+z*z), 2*(y*z+w*x)),
            (2*(x*z+w*y), 2*(y*z-w*x), 1-2*(x*x+y*y)))


def qdot(q, omega):
    w, x, y, z = q
    a, b, c = omega
    return (-.5*(x*a+y*b+z*c), .5*(w*a+y*c-z*b),
            .5*(w*b+z*a-x*c), .5*(w*c+x*b-y*a))


def euler_rates(omega, moments, inertia):
    a, b, c = omega
    i, j, k = inertia
    l, m, n = moments
    return ((l+(j-k)*b*c)/i, (m+(k-i)*a*c)/j, (n+(i-j)*a*b)/k)


class RigidBody:
    def __init__(self, project, env):
        self.config = {**DEFAULTS, **project['rigid_body']}
        body, motor = project['body'], project['motor']
        self.diameter = body['diameter_m']
        self.factor = env.get('mass_factor', 1.)
        self.fuel_r2 = (motor['diameter_m']/2)**2
        self.dry_z = (sum(part['mass_kg']*part.get('radius_m', self.diameter/2)**2
                          for part in body['parts'])+motor['dry_mass_kg']*self.fuel_r2)

        from .section_model import released_parts
        self.removable = released_parts(project, env)
        self.released_z = sum(part.inertia[2] for part in self.removable.values())

    def inertia(self, mass, fuel, extra_z=0., *, primary=None, released=False):
        # An optional measured multiplier corrects the terminal assembly only.
        # Parallel-axis terms and detached components must never be scaled twice.
        c = self.config
        base = mass.inertia_kg_m2 if primary is None else primary
        ix = mass.inertia_kg_m2 + base*(c['inertia_x_factor']-1.)
        iy = mass.inertia_kg_m2 + base*(c['inertia_y_factor']-1.)
        iz = (self.dry_z+self.fuel_r2*fuel)*self.factor*c['inertia_z_factor']+extra_z
        if released:
            iz -= self.released_z
        if not all(math.isfinite(v) and v > 0 for v in (ix, iy, iz)):
            raise ProjectError('三轴惯量无效，请核对分离件的尺寸、质量和惯量倍率。')
        return ix, iy, iz

    def rates(self, q, omega, axes, torque, damping, pressure_area, airspeed, inertia, deployed):
        a, b, c = omega
        # Variable mass uses the outflow carrying its local angular momentum.
        # Existing pitch/yaw damping includes the separate jet contribution.
        d, cfg = self.diameter, self.config
        spin = 0. if deployed else cfg['roll_moment']
        roll = pressure_area*d*(spin-cfg['roll_damping']*c*d/(2*max(airspeed, 1.e-9)))
        l, m, n = (math.sumprod(axis, torque) for axis in axes)
        moments = (l-damping*a, m-damping*b, n+roll)
        return qdot(q, omega)+euler_rates(omega, moments, inertia), moments

    def sample(self, q, omega, inertia, moments, derivative, axes, gravity):
        # An ideal accelerometer at the CG reads a - g, in body axes.
        ax, ay, az = derivative[3:6]
        force = (ax, ay, az+gravity)
        fx, fy, fz = (math.sumprod(axis, force) for axis in axes)
        row = self.fields(q, omega, inertia, moments, derivative[10:])
        row.update(acceleration_east_m_s2=ax, acceleration_north_m_s2=ay,
                   specific_force_x_m_s2=fx, specific_force_y_m_s2=fy, specific_force_z_m_s2=fz)
        return row

    @staticmethod
    def fields(q, omega, inertia, moments, angular_acceleration):
        w, x, y, z = normalized(q)
        a, b, c = omega
        return dict(alpha_x_rad_s2=angular_acceleration[0], alpha_y_rad_s2=angular_acceleration[1],
                    alpha_z_rad_s2=angular_acceleration[2], qw=w, qx=x, qy=y, qz=z, omega_x_rad_s=a, omega_y_rad_s=b,
                    omega_z_rad_s=c, roll_rate_deg_s=math.degrees(c),
                    inertia_x_kg_m2=inertia[0], inertia_y_kg_m2=inertia[1], inertia_z_kg_m2=inertia[2],
                    torque_x_nm=moments[0], torque_y_nm=moments[1], torque_z_nm=moments[2])
