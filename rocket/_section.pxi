# Integral rates for independently flying bodies. Detailed records and opening
# loads stay with SectionLoads.evaluate. Memoryviews are always length-checked.
cdef class SectionPoint:
    cdef Atmosphere env
    cdef object loads,target
    cdef bint payload,booster
    cdef double mass,cg,ix,iy,iz,burnout,shift,area,length,diameter,scale
    cdef double roll_moment,roll_damping,angular,trim,sink
    cdef double axial,normal,cp_fraction,attachment,tx,ty,tz,rx,ry,tf,prop,impulse,jet

    def __init__(self,loads):
        self.loads=loads
        self.env=Atmosphere(loads.run.models,loads.altitude)
        self.booster=loads.index is not None
        self.payload=loads.name=='payload'
        self.shift=loads.run.env.get('cg_shift_m',0.)
        self.mass,self.cg=loads.part.mass,loads.part.cg
        self.ix,self.iy,self.iz=loads.part.inertia
        self.area,self.length,self.diameter,self.scale=loads.area,loads.length,loads.diameter,loads.scale
        c=loads.body
        self.roll_moment,self.roll_damping,self.angular=c['roll_moment'],c['roll_damping'],c['angular_damping']
        if self.payload:
            self.trim,self.sink,self.target=loads.trim,loads.sink,loads.target
        else:
            self.axial,self.normal=c['axial_cd'],c['normal_cd']
            self.cp_fraction,self.attachment=c['cp_fraction'],c['attachment_fraction']
        if self.booster:
            self.burnout=loads.burnout
            self.tx,self.ty,self.tz=loads.direction
            self.rx,self.ry=loads.settings['thrust_offset_east_m'],loads.settings['thrust_offset_north_m']
            self.tf=loads.run.dynamics.tf
            self.prop,self.impulse=loads.motor.propellant_mass_kg,loads.motor.total_impulse_ns
            self.jet=loads.settings['jet_damping_factor']*loads.factor

    def point(self, double t, const double[:] s, double cda):
        if s.shape[0]!=13:
            raise ValueError('Expected 13 detached rigid-body state elements')
        cdef Basis r=axes(s[6],s[7],s[8],s[9])
        cdef Air air=self.env.at(t,s)
        cdef double rho=air.density,d=self.diameter,h=self.length
        cdef double e=s[3]-air.east,no=s[4]-air.north,up=s[5]
        cdef double a=s[10],b=s[11],c=s[12],speed=hypot(e,no,up)
        cdef double mass=self.mass,cg=self.cg,ix=self.ix,iy=self.iy,iz=self.iz,thrust=0.
        cdef double l,m,n=.5*rho*self.area*d*speed*(speed*self.roll_moment-.5*d*self.roll_damping*c)
        cdef double x,y,z,fe,fn,fu,fx,fy,fz,drag,arm,cross,rate,damping
        cdef double u,v,lateral,scale,angle,sx,sy,freq,tx,ty,tz,mdot
        if self.payload:
            rate=air.gravity/self.sink
            fe=mass*rate*(self.trim*r.ze-e)
            fn=mass*rate*(self.trim*r.zn-no)
            fu=mass*rate*(0.-up)
            x=sumprod((r.xe,r.xn,r.xu),self.target)
            y=sumprod((r.ye,r.yn,r.yu),self.target)
            z=sumprod((r.ze,r.zn,r.zu),self.target)
            cross=hypot(x,y)
            angle=atan2(cross,z)
            if cross>1.e-12:
                sx,sy=-y/cross,x/cross
            else:
                sx,sy=1.,0.
            freq=air.gravity/self.trim
            damping=2.*freq*(.8+self.angular)
            l=ix*(pow(freq,two)*angle*sx-damping*a)
            m=iy*(pow(freq,two)*angle*sy-damping*b)
        else:
            if self.booster and t<self.burnout:
                part,thrust,_=self.loads.properties(t)
                mass,cg=part.mass,part.cg
                ix,iy,iz=part.inertia
            # The reference here is the NumPy float64 state returned by SciPy.
            # Its mixed sumprod uses an ordinary ordered three-term sum.
            x=r.xe*e+r.xn*no+r.xu*up
            y=r.ye*e+r.yn*no+r.yu*up
            z=r.ze*e+r.zn*no+r.zu*up
            cg=cg+self.shift if self.booster else h/2.
            arm=cg-h*self.cp_fraction
            u,v=x+b*arm,y-a*arm
            scale=.5*rho*self.scale
            cross=scale*self.normal*d*h
            lateral=-cross*hypot(u,v)
            fx,fy=lateral*u,lateral*v
            fz=-scale*self.axial*self.area*fabs(z)*z
            damping=cross*pow(h,two)*self.angular*(speed+h*hypot(a,b))
            l,m=-arm*fy,arm*fx
            if thrust:
                tx,ty,tz=thrust*self.tx,thrust*self.ty,thrust*self.tz
                fx,fy,fz=fx+tx,fy+ty,fz+tz
                arm=cg-h
                l,m,n=l+self.ry*tz-arm*ty,m+arm*tx-self.rx*tz,n+self.rx*ty-self.ry*tx
                mdot=thrust/self.tf*self.prop/self.impulse
                damping+=self.jet*mdot*pow(arm,two)
            if cda:
                arm=cg-h*self.attachment
                u,v=x+b*arm,y-a*arm
                drag=-.5*rho*cda*hypot(u,v,z)
                fx,fy,fz=fx+drag*u,fy+drag*v,fz+drag*z
                l,m=l-arm*drag*v,m+arm*drag*u
            fe=r.xe*fx+r.ye*fy+r.ze*fz
            fn=r.xn*fx+r.yn*fy+r.zn*fz
            fu=r.xu*fx+r.yu*fy+r.zu*fz
            l,m=l-damping*a,m-damping*b
        return derivative(s,fe/mass,fn/mass,fu/mass-air.gravity,l,m,n,ix,iy,iz)
