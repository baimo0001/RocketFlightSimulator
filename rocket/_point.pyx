"""B-mode off-rail RHS and accepted-node diagnostics for built-in providers."""
from libc.math cimport sqrt, atan2, fabs, pow, exp, copysign, sin, cos, log
import numpy as np
from .mass import MassState
from math import degrees
from .atmosphere import dynamic_viscosity
from .project import ProjectError
from .aerodynamics import AeroCoefficients

include "_providers.pxi"
include "_drag.pxi"
include "_loads.pxi"


PAYLOAD_SEPARATION = True


cdef class Point:
    cdef double re,rn,ru
    cdef Wind wind
    cdef Drag drag
    cdef MotorTable motor
    cdef Angular angular
    cdef Recovery recovery
    cdef dict deployments
    cdef object coefficients
    cdef double scale, area, altitude, rho0, temperature, pressure
    cdef double nozzle, damp, jet, diameter, multiplier
    cdef double removed, removed_center, removed_inertia
    cdef bint ref, compat, variable

    def __init__(self,d):
        self.re,self.rn,self.ru=d.rail
        self.motor=MotorTable(d)
        self.angular=Angular(d)
        self.drag=Drag(d.aero)
        self.wind=Wind(d.models.wind)
        self.recovery=Recovery(d)
        self.deployments=d.deployments
        if d.p.get('separation', {}).get('enabled'):
            self.removed=d.mass.removed
            self.removed_center=d.mass.center
            self.removed_inertia=d.mass.inertia
        self.coefficients=d.aero.coeffs(0.,0.,0.)
        self.scale=d.scale
        self.area=d.area
        self.altitude=d.p['launch']['altitude_m']
        air=d.models.atmosphere
        self.rho0=air.density_factor
        self.temperature=air.temperature_k+air.temperature_offset_k
        self.pressure=air.sea_level_pressure_pa
        self.variable=air.variable_gravity
        self.nozzle=d.p['motor']['nozzle_position_m'] if d.p['motor']['nozzle_position_m'] is not None else d.p['body']['length_m']
        self.damp=d.p['attitude']['pitch_damping_factor']
        self.jet=d.p['attitude']['jet_damping_factor']
        self.diameter=d.p['body']['diameter_m']
        self.multiplier=d.multiplier
        self.ref=d.reference_damping
        self.compat=d.compatible

    def point(self,double t,const double[:] y,bint summary=False):
        cdef double state[12]
        cdef double f[12]
        cdef int idx
        for idx in range(12): state[idx]=y[idx]
        result=self.evaluate(t,state,summary,f)
        if summary: return result
        return (f[0],f[1],f[2],f[3],f[4],f[5],f[6],f[7],f[8],f[9],f[10],f[11])

    def descent_sample(self,double t,const double[:] y,dict template):
        """Refresh a post-burn, constant-drag sample after recovery has begun."""
        if y.shape[0]!=12:
            raise ValueError("Expected 12 axis state elements")
        if (self.compat or self.ref or self.removed or self.drag.geometry
                or t<=self.motor.finish or 'primary' not in self.deployments
                or t<self.deployments['primary']):
            return None
        cdef double state[12]
        cdef double f[12]
        cdef int idx
        for idx in range(12): state[idx]=y[idx]
        return self.evaluate(t,state,False,f,template)

    cdef object evaluate(self,double t,const double* y,bint summary,double* f,dict template=None):
        cdef double vx=y[3],vy=y[4],vz=y[5],a=y[6],b=y[7],c=y[8],i=y[9],j=y[10],k=y[11]
        cdef double east=0.,north=0.
        self.wind.velocity(t,y[2],&east,&north)
        cdef double x=vx-east,n=vy-north,z=vz
        cdef double v=sqrt(x*x+n*n+z*z), norm=sqrt(a*a+b*b+c*c)
        cdef double alt=self.altitude+y[2]
        cdef double h=min(20000.,max(-500.,alt))
        cdef double temp=self.temperature-.0065*min(h,11000.)
        cdef double pressure=self.pressure*pow(temp/self.temperature,9.80665/(287.05287*.0065))
        cdef double density,gravity=9.80665
        if h>11000.:pressure*=exp(-9.80665*(h-11000.)/(287.05287*temp))
        density=pressure/(287.05287*temp)*self.rho0
        if self.variable:gravity*=pow(6371000./(6371000.+alt),two)
        cdef double q=.5*density*v*v, mach=v/sqrt(1.4*287.05287*temp)
        cdef MotorState mass=self.motor.at(t)
        cdef double m=mass.mass,cg=mass.cg,inertia=mass.inertia,flow=mass.flow
        cdef double offset
        if self.removed and 'primary' in self.deployments and t>=<double>self.deployments['primary']:
            # Same retained CG and transverse inertia as SeparatingMass.subtract.
            m-=self.removed
            if not m>0.:
                raise ProjectError('分离后箭体质量必须为正。')
            offset=cg-self.removed_center
            cg+=self.removed*offset/m
            inertia=inertia-self.removed_inertia-self.removed*offset*offset*mass.mass/m
            if not (0.<=cg<=self.motor.length and inertia>0.):
                raise ProjectError('分离后箭体重心或惯量无效，请核对部件表与分离物的质量和位置。')
        cdef double thrust=mass.thrust,cd=self.drag.total(mach,density,v,temp,thrust>0.)
        if norm<=1.e-15:a,b,c=0.,0.,1.
        else:a,b,c=a/norm,b/norm,c/norm
        # FlightDynamics normalizes the thrust direction a second time.
        norm=sqrt(a*a+b*b+c*c)
        cdef double tx=thrust*(a/norm),ty=thrust*(b/norm),tz=thrust*(c/norm)
        cdef double proj=i*a+j*b+k*c
        i,j,k=i-proj*a,j-proj*b,k-proj*c
        cdef double u=a*x+b*n+c*z
        cdef double px=x-u*a,py=n-u*b,pz=z-u*c
        cdef double lateral=sqrt(px*px+py*py+pz*pz)
        cdef double alpha=atan2(lateral,u) if v>1.e-12 else 0.
        cdef double chute=0.,factor,normal,axial,cn,pitch,ax,ay,az
        cdef double nx=b*pz-c*py,ny=c*px-a*pz,nz=a*py-b*px
        cdef double rate,cap,coefficient,torque,mx,my,mz,dx,dy,dz,lx,ly,lz,lever=self.nozzle-cg
        cdef double damping=0.,frequency=0.,stiffness,qa=q*self.area
        cdef bint adjacent=False
        cdef Loads load
        ratio=None
        # A replay query before separation must see the intact force law too.
        if self.deployments and (not self.removed or t+1.e-10>=<double>self.deployments['primary']):
            chute=self.recovery.cda(t)
            if not summary:
                factor=-.5*density*((0. if self.compat else self.scale*cd*self.area)+chute)*v
                f[0],f[1],f[2]=vx,vy,vz
                f[3],f[4],f[5]=(tx+factor*x)/m,(ty+factor*n)/m,(tz+factor*z)/m-gravity
                f[6]=f[7]=f[8]=f[9]=f[10]=f[11]=0.
                if template is not None:
                    # Mass, CG, inertia, motor data, constant drag components
                    # and zero lift/moment are invariant in this phase only.
                    row=template.copy()
                    row.update(
                        time_s=t,altitude_m=max(0.,y[2]),velocity_m_s=vz,
                        acceleration_m_s2=f[5],drag_n=factor*z,dynamic_pressure_pa=q,
                        mach=mach,density_kg_m3=density,
                        reynolds=density*v*self.motor.length/dynamic_viscosity(temp),
                        east_m=y[0],north_m=y[1],
                        speed_m_s=sqrt(sum([pow(vx,two),pow(vy,two),pow(vz,two)])),
                        velocity_east_m_s=vx,velocity_north_m_s=vy,
                        axis_east=a,axis_north=b,axis_up=c,
                        omega_east_rad_s=i,omega_north_rad_s=j,omega_up_rad_s=k,
                        alpha_deg=degrees(alpha),recovery_cda_m2=chute)
                    return row
                return None
        else:
            if not self.ref and v>1.e-9:
                damping=qa/v*self.angular.damping_sum(cg)*self.damp
            if not self.compat:damping+=self.jet*flow*pow(lever,two)
            if summary:
                adjacent=self.angular.adjacent_discontinuity(alpha,mach)
                stiffness=qa*self.angular.pitch_slope(alpha,cg,mach,adjacent)
                frequency=sqrt(fabs(stiffness)/inertia)
                if stiffness>0. and not self.ref:
                    ratio=damping/(2.*inertia*frequency)
            else:
                load=self.angular.load(alpha,cd,cg,mach)
                cn,pitch=load.cn,load.pitch
                normal=-qa*cn/lateral if lateral>1.e-12 else 0.
                axial=qa*self.scale*load.axial
                ax=(tx+(-axial*a+normal*px))/m
                ay=(ty+(-axial*b+normal*py))/m
                az=(tz+(-axial*c+normal*pz))/m-gravity
                if self.ref and lateral>=.001:
                    rate=(nx*i+ny*j+nz*k)/lateral
                    cap=(pitch+cn*cg)/self.diameter
                    coefficient=copysign(min(max(cap,0.),self.multiplier*pow(rate/v,two)),rate)
                    pitch-=self.diameter*coefficient
                torque=qa*pitch/lateral if lateral>1.e-12 else 0.
                lx,ly,lz=-lever*a,-lever*b,-lever*c
                mx=torque*nx+(ly*tz-lz*ty)
                my=torque*ny+(lz*tx-lx*tz)
                mz=torque*nz+(lx*ty-ly*tx)
                proj=mx*a+my*b+mz*c
                dx=(mx-proj*a-damping*i)/inertia
                dy=(my-proj*b-damping*j)/inertia
                dz=(mz-proj*c-damping*k)/inertia
                f[0],f[1],f[2]=vx,vy,vz
                f[3],f[4],f[5]=ax,ay,az
                f[6],f[7],f[8]=j*c-k*b,k*a-i*c,i*b-j*a
                f[9],f[10],f[11]=dx,dy,dz
                return None
        coeff=self.coefficients
        if self.drag.geometry:
            coeff=AeroCoefficients(cd,coeff.normal_gradient,coeff.cp_m)
        return dict(mass=MassState(m,cg,inertia,flow),coefficients=coeff,speed=v,alpha=alpha,q=q,mach=mach,
                    cda=chute,natural_frequency=frequency,damping_ratio=ratio,
                    frequency_adjacent_discontinuity=adjacent)

    # Experimental fixed mesh. The caller bounds the mesh and checks the
    # accepted natural period. Nodes/derivatives also define the dense output.
    cdef void derivative(self,double t,double* y,double* f,bint guided) except *:
        cdef int i
        cdef double along, velocity
        self.evaluate(t,y,False,f)
        if guided:
            along=f[3]*self.re+f[4]*self.rn+f[5]*self.ru
            velocity=y[3]*self.re+y[4]*self.rn+y[5]*self.ru
            if y[0]*self.re+y[1]*self.rn+y[2]*self.ru<=0. and velocity<=0. and along<=0.:
                velocity=along=0.
            f[0],f[1],f[2]=velocity*self.re,velocity*self.rn,velocity*self.ru
            f[3],f[4],f[5]=along*self.re,along*self.rn,along*self.ru
            for i in range(6,12): f[i]=0.

    def steps(self,const double[::1] ts,const double[::1] y0,bint guided,
              const double[:,::1] a,const double[::1] b,const double[::1] c):
        cdef Py_ssize_t i, count=ts.shape[0]
        cdef int stage,j,k
        cdef double slopes[12][12]
        cdef double tmp[12]
        cdef double h,t,coef
        if (count<2 or y0.shape[0]!=12 or a.shape[0]!=12 or a.shape[1]!=12
                or b.shape[0]!=12 or c.shape[0]!=12):
            raise ValueError("Invalid fixed-step input shape")
        out=np.empty((count,12))
        deriv=np.empty_like(out)
        cdef double[:,::1] values=out, f=deriv
        for j in range(12): values[0,j]=y0[j]
        for i in range(count-1):
            t=ts[i]
            h=ts[i+1]-t
            if h<=0.: raise ValueError('Non-increasing mesh')
            self.derivative(t,&values[i,0],slopes[0],guided)
            for j in range(12): f[i,j]=slopes[0][j]
            for stage in range(1,12):
                for j in range(12): tmp[j]=0.
                for k in range(stage):
                    coef=a[stage,k]
                    if coef!=0.:
                        for j in range(12): tmp[j]+=coef*slopes[k][j]
                for j in range(12): tmp[j]=values[i,j]+h*tmp[j]
                self.derivative(t+h*c[stage],tmp,slopes[stage],guided)
            for j in range(12):
                tmp[j]=0.
                for k in range(12): tmp[j]+=b[k]*slopes[k][j]
                values[i+1,j]=values[i,j]+h*tmp[j]
        self.derivative(ts[count-1],&values[count-1,0],&f[count-1,0],guided)
        return out,deriv

include "_friction.pxi"

include "_capped.pxi"
