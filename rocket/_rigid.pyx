"""Standard B six-DOF off-rail equations. Python reference: dynamics.FlightDynamics.

The integrator owns all discontinuities. Only the ordered 13-state derivative
and the small set of accepted-node diagnostics are evaluated here.
"""
from libc.math cimport sqrt, atan2, fabs, pow, exp, sin, cos, log, isfinite, INFINITY
from math import hypot, sumprod, radians, tan
import numpy as np

from .mass import MassState
from .atmosphere import AirState
from .environment import flow_numbers
from .project import ProjectError
from .aerodynamics import AeroCoefficients

include "_providers.pxi"
include "_drag.pxi"
include "_loads.pxi"


cdef struct Basis:
    double xe, xn, xu, ye, yn, yu, ze, zn, zu


cdef inline Basis axes(double w, double x, double y, double z) except *:
    # hypot and sumprod must retain CPython's extended-precision accumulation.
    cdef double norm = hypot(w,x,y,z)
    if not isfinite(norm) or norm<1.e-12:
        raise ProjectError('姿态四元数无效。')
    w,x,y,z=w/norm,x/norm,y/norm,z/norm
    cdef Basis r
    r.xe,r.xn,r.xu=1.-2.*(y*y+z*z),2.*(x*y+w*z),2.*(x*z-w*y)
    r.ye,r.yn,r.yu=2.*(x*y-w*z),1.-2.*(x*x+z*z),2.*(y*z+w*x)
    r.ze,r.zn,r.zu=2.*(x*z+w*y),2.*(y*z-w*x),1.-2.*(x*x+y*y)
    return r


cdef inline tuple derivative(const double[:] s, double ax, double ay, double az,
                             double l, double m, double n, double ix, double iy, double iz):
    # qdot uses the integrator state, not the normalized frame above.
    cdef double w=s[6],x=s[7],y=s[8],z=s[9],a=s[10],b=s[11],c=s[12]
    return (s[3],s[4],s[5],ax,ay,az,
            -.5*(x*a+y*b+z*c),.5*(w*a+y*c-z*b),.5*(w*b+z*a-x*c),.5*(w*c+x*b-y*a),
            (l+(iy-iz)*b*c)/ix, (m+(iz-ix)*a*c)/iy, (n+(ix-iy)*a*b)/iz)


cdef struct Air:
    double density, gravity, temperature, pressure, east, north


cdef class Atmosphere:
    cdef Wind wind
    cdef object terrain
    cdef double altitude, temperature, pressure, density_factor
    cdef bint variable

    def __init__(self, models, altitude):
        from .terrain import GroundWind
        from .atmosphere import atmosphere

        wind=models.wind
        if type(wind) is GroundWind:
            self.terrain=wind.ground
            wind=wind.base
        self.wind=Wind(wind)
        air=models.atmosphere
        self.altitude=altitude
        self.temperature=air.temperature_k+air.temperature_offset_k
        self.pressure=air.sea_level_pressure_pa
        if air.ground_pressure_pa is not None:
            ground=atmosphere(air.ground_altitude_m,self.temperature,self.pressure)[1]
            self.pressure*=air.ground_pressure_pa/ground
        self.density_factor=air.density_factor
        self.variable=air.variable_gravity

    cdef Air at(self, double t, const double[:] s) except *:
        cdef double alt=self.altitude+s[2], h=min(20000.,max(-500.,alt))
        cdef double temp=self.temperature-.0065*min(h,11000.)
        cdef double pressure=self.pressure*pow(temp/self.temperature,9.80665/(287.05287*.0065))
        cdef double local=s[2]
        cdef Air a
        if h>11000.:
            pressure*=exp(-9.80665*(h-11000.)/(287.05287*temp))
        a.temperature,a.pressure=temp,pressure
        a.density=pressure/(287.05287*temp)*self.density_factor
        a.gravity=9.80665
        if self.variable:
            a.gravity*=pow(6371000./(6371000.+alt),two)
        if self.terrain is not None:
            local-=<double>self.terrain.height(s[0],s[1])
        self.wind.velocity(t,local,&a.east,&a.north)
        return a


cdef struct Vehicle:
    double mass, cg, inertia, flow, thrust, ix, iy, iz


cdef class RigidPoint:
    cdef Atmosphere env
    cdef Drag drag
    cdef Angular angular
    cdef Recovery recovery
    cdef MotorTable motor
    cdef dict deployments
    cdef object coefficients, stage, components, dynamics
    cdef double scale,area,nozzle,damp,jet,diameter,tilt_x,tilt_y,offset_x,offset_y
    cdef double fx,fy,fz,dry_z,fuel_r2,mass_factor,spin,roll_damping
    cdef double removed,removed_center,removed_inertia,released_z

    cdef bint terminal
    cdef double ignition, cutoff, shift

    def __init__(self,d,staged=False,terminal=False):
        self.dynamics=d
        self.env=Atmosphere(d.models,d.p['launch']['altitude_m'])
        self.angular=Angular(d)
        self.drag=Drag(d.aero)
        self.recovery=Recovery(d)
        self.deployments=d.deployments
        if staged and not terminal:
            self.stage=d
        else:
            self.motor=MotorTable(d,terminal)
            self.terminal=terminal
            if terminal:
                self.ignition=d.motor.starts[-1]
                self.cutoff=d.motor.stops[-1]
                self.shift=d.loaded.shift
            if d.p.get('separation',{}).get('enabled'):
                self.removed=d.mass.removed
                self.removed_center=d.mass.center
                self.removed_inertia=d.mass.inertia
        self.coefficients=d.aero.coeffs(0.,0.,0.)
        self.components=d.aero.components
        self.scale,self.area=d.scale,d.area
        self.nozzle=(d.p['body']['length_m'] if d.p['motor']['nozzle_position_m'] is None
                     else d.p['motor']['nozzle_position_m'])
        a=d.p['attitude']
        self.damp,self.jet=a['pitch_damping_factor'],a['jet_damping_factor']
        self.tilt_x=tan(radians(a['thrust_tilt_east_deg']+d.env.get('thrust_tilt_east_deg',0.)))
        self.tilt_y=tan(radians(a['thrust_tilt_north_deg']+d.env.get('thrust_tilt_north_deg',0.)))
        self.offset_x,self.offset_y=a['thrust_offset_east_m'],a['thrust_offset_north_m']
        r=d.rigid
        self.diameter=r.diameter
        self.dry_z,self.fuel_r2,self.mass_factor=r.dry_z,r.fuel_r2,r.factor
        self.released_z=r.released_z
        self.fx,self.fy,self.fz=(r.config['inertia_x_factor'],r.config['inertia_y_factor'],r.config['inertia_z_factor'])
        self.spin,self.roll_damping=r.config['roll_moment'],r.config['roll_damping']

    cdef Vehicle vehicle(self,double t) except *:
        cdef MotorState state
        cdef Vehicle v
        cdef double offset,base,attached
        cdef bint released
        if self.stage is not None:
            # The stack owns the active motor, ignition clock and inertia at
            # both sides of a release. Reuse that single implementation.
            thrust,fuel,_=self.stage.motor.at(t)
            mass=self.stage.mass.at(t)
            v.thrust=thrust*self.stage.tf
            v.mass,v.cg,v.inertia,v.flow=mass
            v.ix,v.iy,v.iz=self.stage.principal(t,mass,fuel)
            return v
        state=self.motor.at(t-self.ignition)
        v.mass,v.cg,v.inertia,v.flow=state.mass,state.cg,state.inertia,state.flow
        v.thrust=state.thrust
        if self.terminal:
            # No boosters remain. As in StackedMass, scale after the primary
            # inertia floor and preserve the absolute burnout boundary.
            v.mass*=self.mass_factor
            v.cg+=self.shift
            v.inertia*=self.mass_factor
            v.flow*=self.mass_factor
            if not 0.<=v.cg<=self.motor.length:
                raise ProjectError('分级后的重心超出当前箭体。')
            if self.motor.proportional and t>=self.cutoff:
                v.thrust=0.
        released=t>=<double>self.deployments.get('primary',INFINITY)
        if self.removed and released:
            attached=v.mass
            v.mass-=self.removed
            if not v.mass>0.:
                raise ProjectError('分离后箭体质量必须为正。')
            offset=v.cg-self.removed_center
            v.cg+=self.removed*offset/v.mass
            v.inertia=v.inertia-self.removed_inertia-self.removed*offset*offset*attached/v.mass
            if not (0.<=v.cg<=self.motor.length and v.inertia>0.):
                raise ProjectError('分离后箭体重心或惯量无效，请核对部件表与分离物的质量和位置。')
        base=state.inertia*self.mass_factor if self.terminal else state.inertia
        v.ix=v.inertia+base*(self.fx-1.)
        v.iy=v.inertia+base*(self.fy-1.)
        v.iz=(self.dry_z+self.fuel_r2*state.remaining)*self.mass_factor*self.fz
        if released:
            v.iz-=self.released_z
        if (v.ix<=0. or v.iy<=0. or v.iz<=0. or
                not isfinite(v.ix) or not isfinite(v.iy) or not isfinite(v.iz)):
            raise ProjectError('三轴惯量无效，请核对分离件的尺寸、质量和惯量倍率。')
        return v

    cdef object diagnostic(self, Vehicle body, Basis r, double speed, double alpha, double q,
                           double mach, double cd, double damping, double chute, bint deployed):
        cdef double stiffness,frequency,cg=body.cg
        if deployed:
            stiffness=q*self.area*sum([g*(x-cg) for g,x in self.components])
            frequency=sqrt(max(0.,stiffness)/body.inertia)
            ratio=damping/(2.*body.inertia*frequency) if frequency>0. else 0.
        else:
            stiffness=q*self.area*self.angular.pitch_slope(alpha,cg,mach,False)
            frequency=sqrt(fabs(stiffness)/body.inertia)
            ratio=None
            if stiffness>0.:
                ratio=damping/(2.*body.inertia*frequency)
        coeff=self.coefficients
        if self.drag.geometry:
            coeff=AeroCoefficients(cd,coeff.normal_gradient,coeff.cp_m)
        return dict(mass=MassState(body.mass,cg,body.inertia,body.flow),coefficients=coeff,
                    axis=(r.ze,r.zn,r.zu),speed=speed,alpha=alpha,q=q,mach=mach,cda=chute,
                    natural_frequency=frequency,damping_ratio=ratio,
                    frequency_adjacent_discontinuity=False)

    def point(self,double t,const double[:] s,bint summary=False,bint sample=False):
        if s.shape[0]!=13:
            raise ValueError('Expected 13 rigid-body state elements')
        cdef Basis r=axes(s[6],s[7],s[8],s[9])
        cdef Air air=self.env.at(t,s)
        cdef Vehicle body=self.vehicle(t)
        cdef double a=r.ze,b=r.zn,c=r.zu
        cdef double x=s[3]-air.east,y=s[4]-air.north,z=s[5]
        cdef double speed=sqrt(x*x+y*y+z*z)
        cdef double q=.5*air.density*speed*speed,qa=q*self.area
        cdef double mach=speed/sqrt(1.4*287.05287*air.temperature)
        cdef double cd=self.drag.total(mach,air.density,speed,air.temperature,body.thrust>0.)
        cdef double u=a*x+b*y+c*z
        cdef double px=x-u*a,py=y-u*b,pz=z-u*c
        cdef double lateral=sqrt(px*px+py*py+pz*pz)
        cdef double alpha=atan2(lateral,u) if speed>1.e-12 else 0.
        cdef double lever=self.nozzle-body.cg,damping=0.,chute=0.
        cdef bint deployed=(t+1.e-10>=<double>self.deployments.get('primary',INFINITY)
                            or t+1.e-10>=<double>self.deployments.get('main',INFINITY))
        if deployed:
            chute=self.recovery.cda(t)
        if speed>1.e-9:
            damping=qa/speed*self.angular.damping_sum(body.cg)*self.damp
        damping+=self.jet*body.flow*pow(lever,two)
        if summary:
            return self.diagnostic(body,r,speed,alpha,q,mach,cd,damping,chute,deployed)

        cdef double tx=a+self.tilt_x*r.xe+self.tilt_y*r.ye
        cdef double ty=b+self.tilt_x*r.xn+self.tilt_y*r.yn
        cdef double tz=c+self.tilt_x*r.xu+self.tilt_y*r.yu
        cdef double norm=sqrt(tx*tx+ty*ty+tz*tz)
        tx,ty,tz=body.thrust*(tx/norm),body.thrust*(ty/norm),body.thrust*(tz/norm)
        cdef Loads load
        cdef double fe,fn,fu,axial,normal,drag,torque,lx,ly,lz,me,mn,mu
        cdef double l=0.,m=0.,n=0.,spin=0.,roll
        if deployed:
            load.axial,load.cn,load.pitch=cd,0.,0.
            drag=-.5*air.density*(self.scale*cd*self.area+chute)*speed
            fe,fn,fu=drag*x,drag*y,drag*z
        else:
            spin=self.spin
            load=self.angular.load(alpha,cd,body.cg,mach)
            normal=-qa*load.cn/lateral if lateral>1.e-12 else 0.
            axial=qa*self.scale*load.axial
            fe,fn,fu=-axial*a+normal*px,-axial*b+normal*py,-axial*c+normal*pz
            torque=qa*load.pitch/lateral if lateral>1.e-12 else 0.
            lx=-lever*a+self.offset_x*r.xe+self.offset_y*r.ye
            ly=-lever*b+self.offset_x*r.xn+self.offset_y*r.yn
            lz=-lever*c+self.offset_x*r.xu+self.offset_y*r.yu
            me=torque*(b*pz-c*py)+(ly*tz-lz*ty)
            mn=torque*(c*px-a*pz)+(lz*tx-lx*tz)
            mu=torque*(a*py-b*px)+(lx*ty-ly*tx)
            moments=(me,mn,mu)
            l=sumprod((r.xe,r.xn,r.xu),moments)
            m=sumprod((r.ye,r.yn,r.yu),moments)
            n=sumprod((a,b,c),moments)
        roll=qa*self.diameter*(spin-self.roll_damping*s[12]*self.diameter/(2.*max(speed,1.e-9)))
        l,m,n=l-damping*s[10],m-damping*s[11],n+roll
        rates=derivative(s,(tx+fe)/body.mass,(ty+fn)/body.mass,(tz+fu)/body.mass-air.gravity,
                         l,m,n,body.ix,body.iy,body.iz)
        if not sample:
            return rates

        # Only published samples need the Python drag decomposition, sensor
        # fields and pressure traces. Reuse the same forces and frame as RHS.
        d=self.dynamics
        frame=((r.xe,r.xn,r.xu),(r.ye,r.yn,r.yu),(a,b,c))
        omega=(s[10],s[11],s[12])
        enu=(sumprod((r.xe,r.ye,a),omega),sumprod((r.xn,r.yn,b),omega),sumprod((r.xu,r.yu,c),omega))
        rigid=d.rigid.sample((s[6],s[7],s[8],s[9]),omega,(body.ix,body.iy,body.iz),
                             (l,m,n),rates,frame,air.gravity)
        state=AirState(air.density,air.pressure,air.temperature,sqrt(1.4*287.05287*air.temperature))
        _,reynolds=flow_numbers(state,speed,d.p['body']['length_m'])
        coeff=d._coefficients(mach,reynolds,alpha,body.thrust)
        _,remaining,pressure=d.motor.at(t)
        return dict(rigid=rigid,air=state,q=q,mach=mach,reynolds=reynolds,coefficients=coeff,
                    mass=MassState(body.mass,body.cg,body.inertia,body.flow),thrust=body.thrust,
                    pressure=pressure,remaining=remaining,cda=chute,alpha=alpha,axis=frame[2],omega=enu,
                    derivative=rates,drag_vertical=fu,signed_axial=load.axial,cn=load.cn,
                    normal_force_n=qa*load.cn,pitch_moment_nm=qa*load.pitch)


include "_section.pxi"
