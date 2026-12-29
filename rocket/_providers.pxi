# Scalar equivalents of the built-in providers. Keep Python's power semantics
# even for integer exponents (some compilers replace pow(x,2) with x*x).
cdef volatile double two = 2.
cdef volatile double three = 3.
cdef volatile double four = 4.
cdef volatile double six = 6.


cdef inline Py_ssize_t interval(const double[:, :] rows, double x):
    cdef Py_ssize_t lo=0, hi=rows.shape[0], mid
    while lo < hi:
        mid = (lo+hi)//2
        if x < rows[mid,0]:
            hi = mid
        else:
            lo = mid+1
    return lo-1


NEAR_GROUND_WIND = True

cdef class Wind:
    cdef const double[:, :] table, gusts
    cdef double east, north, reference, exponent, step, ramp

    def __init__(self, wind):
        if hasattr(wind, 'gusts'):
            self.east, self.north = wind.east, wind.north
            self.reference, self.exponent = wind.reference_height, wind.exponent
            self.step = wind.step
            self.ramp = wind.ramp_height_m
            self.table = np.asarray(wind.table, dtype=float).reshape(-1,3)
            self.gusts = np.asarray(wind.gusts, dtype=float).reshape(-1,2)
        else:
            self.east, self.north = wind.east_m_s, wind.north_m_s
            self.table=np.empty((0,3))
            self.gusts=np.empty((0,2))
            self.reference = 1.

    cdef void velocity(self, double t, double h, double* east, double* north) except *:
        cdef Py_ssize_t i, last=self.table.shape[0]-1
        cdef double u
        h=max(0.,h)
        if last < 0:
            u = pow(h/self.reference,self.exponent) if self.exponent else 1.
            if h<self.ramp and self.exponent>0.:
                u=pow(self.ramp/self.reference,self.exponent)*(h/self.ramp)
            east[0],north[0] = self.east*u,self.north*u
        else:
            i=interval(self.table,h)
            if i<0 or i==last:
                i=max(0,i)
                east[0],north[0]=self.table[i,1],self.table[i,2]
            else:
                u=(h-self.table[i,0])/(self.table[i+1,0]-self.table[i,0])
                east[0]=self.table[i,1]+u*(self.table[i+1,1]-self.table[i,1])
                north[0]=self.table[i,2]+u*(self.table[i+1,2]-self.table[i,2])
        if self.gusts.shape[0]:
            u=max(0.,min(t/self.step,self.gusts.shape[0]-1.00000001))
            i=<Py_ssize_t>u
            u-=i
            east[0]+=self.gusts[i,0]+u*(self.gusts[i+1,0]-self.gusts[i,0])
            north[0]+=self.gusts[i,1]+u*(self.gusts[i+1,1]-self.gusts[i,1])


cdef struct MotorState:
    double thrust, mass, cg, inertia, flow, remaining


cdef class MotorTable:
    cdef const double[:, :] knots
    cdef double dry, moment, second, fuel_x, fuel_second, factor, shift, length, prop, finish, tf
    cdef bint proportional

    def __init__(self,d,terminal=False):
        if terminal:
            m,engine = d.loaded.mass,d.motor.motors[-1]
        else:
            m,engine = getattr(d.mass, 'loaded', d.mass),d.motor
        self.dry,self.moment,self.second = m.dry,m.moment,m.second
        self.factor,self.shift,self.length = m.factor,m.shift,m.length
        self.fuel_x = m.fuel_x
        self.fuel_second = m.fuel_x*m.fuel_x+m.fuel_intrinsic
        self.finish,self.tf = engine.duration,d.tf
        self.proportional = engine.mode == 'curve_proportional'
        if self.proportional:
            self.prop=engine.propellant_mass_kg/engine.total_impulse_ns
        # Never linearly interpolate CG or inertia. They are nonlinear in
        # remaining mass, which itself can be quadratic between thrust knots.
        flows = np.maximum(0.,-np.diff(engine.remaining)/np.diff(engine.time))
        self.knots=np.column_stack((engine.time,engine.thrust,engine.remaining,np.r_[flows,0.])).astype(float)

    cdef MotorState at(self,double t) except *:
        cdef Py_ssize_t i
        cdef double dt,u,thrust=0.,remaining=0.,flow=0.,m,cg,inertia
        cdef MotorState s
        if t<self.knots[0,0]:
            remaining=self.knots[0,2]
        elif t<=self.finish:
            i=min(interval(self.knots,t),self.knots.shape[0]-2)
            dt=t-self.knots[i,0]
            u=dt/(self.knots[i+1,0]-self.knots[i,0])
            thrust=self.knots[i,1]+u*(self.knots[i+1,1]-self.knots[i,1])
            if self.proportional:
                remaining=max(0.,self.knots[i,2]-self.prop*(self.knots[i,1]+thrust)*dt/2.)
                if t<self.finish: flow=self.prop*thrust
            else:
                remaining=self.knots[i,2]+u*(self.knots[i+1,2]-self.knots[i,2])
                if t<self.finish: flow=self.knots[i,3]
        m=self.dry+remaining
        cg=(self.moment+remaining*self.fuel_x)/m
        if not 0.<=cg+self.shift<=self.length:
            raise ProjectError('抽样后的重心超出箭体长度，不能作为有效试验')
        inertia=self.second+remaining*self.fuel_second-m*cg*cg
        s.mass,s.cg=m*self.factor,cg+self.shift
        s.inertia,s.flow=max(inertia*self.factor,1.e-12),flow*self.factor
        s.remaining=remaining
        s.thrust=thrust*self.tf
        return s


cdef class Recovery:
    cdef const double[:, :] devices
    cdef bint replace
    cdef dict deployed

    def __init__(self, d):
        system=d.models.recovery
        self.deployed=d.deployments
        self.replace=system.replace_drogue
        self.devices=np.array([(c.inflation_time_s,c.area_m2,c.drag_coefficient)
                              for c in system.chutes],dtype=float).reshape(-1,3)

    cdef double cda(self,double t) except *:
        cdef double elapsed,u,total=0.
        cdef Py_ssize_t i
        for i in range(self.devices.shape[0]):
            elapsed=t-<double>self.deployed.get('primary' if i==0 else 'main',float('inf'))
            if elapsed<0.: continue
            u=min(1.,elapsed/self.devices[i,0]) if self.devices[i,0]>0. else 1.
            u=u*u*(3.-2.*u)
            if i==1 and self.replace: total*=1.-u
            total+=u*self.devices[i,1]*self.devices[i,2]
        return total
