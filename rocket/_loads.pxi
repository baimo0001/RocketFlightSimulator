cdef struct Loads:
    double axial, cn, pitch


cdef class Angular:
    cdef double base, first, force, center, fin, fin_x, symmetric, sym_first
    cdef double cap, start
    cdef bint compat
    cdef const double[:,:] components

    def __init__(self,d):
        import math
        a=d.angular
        self.compat=d.compatible
        self.base,self.first,self.force,self.center=a.base,a.first,a.force,a.center
        self.fin,self.fin_x=a.fin,a.fin_x
        self.symmetric=self.base-self.fin
        self.sym_first=self.first-self.fin*self.fin_x
        self.cap,self.start=math.radians(20.),math.radians(80.)
        self.components=np.asarray(d.aero.components,dtype=float)

    cdef Loads load(self,double a,double cd,double cg,double mach) except *:
        cdef Loads load
        cdef double u=min(1.,max(0.,(a-self.start)/self.cap))
        cdef double s=sin(a),c,gate,side,fins,symmetric
        load.axial=cd*(1.-2.*u*u*(3.-2.*u))
        if self.compat:
            gate=pow(mach/.05,two) if mach<.05 and a>0.7853981633974483 else 1.
            side=self.force*gate*s*fabs(s)
            fins=self.fin*min(a,self.cap)
            symmetric=self.symmetric*s
            load.cn=symmetric+fins+side
            load.pitch=(self.sym_first*s-symmetric*cg+fins*(self.fin_x-cg)+side*(self.center-cg))
        else:
            c=cos(a)
            load.cn=self.base*s*c+self.force*s*fabs(s)
            load.pitch=(self.first-self.base*cg)*s*c+self.force*(self.center-cg)*s*fabs(s)
        return load

    cdef bint adjacent_discontinuity(self,double a,double mach) noexcept:
        return self.compat and mach<.05 and fabs(a-0.7853981633974483)<=1.e-6

    cdef double pitch_slope(self,double a,double cg,double mach,bint adjacent) noexcept:
        # Mirror AngularLoads.pitch_slope and ReferenceLoads.pitch_slope.
        cdef double c=cos(a),s=sin(a),gate,fin,arm,body,left,right
        cdef double side=self.force*(self.center-cg)
        if not self.compat:
            return (self.first-self.base*cg)*(c*c-s*s)+side*(2.*fabs(s)*c)
        arm=self.sym_first-self.symmetric*cg
        if adjacent:
            body=arm*cos(0.7853981633974483)
            left=body+side
            right=body+side*pow(mach/.05,two)
            return right if fabs(right)>fabs(left) else left
        gate=pow(mach/.05,two) if mach<.05 and a>0.7853981633974483 else 1.
        fin=self.fin*(self.fin_x-cg) if a<=self.cap else 0.
        return arm*c+fin+side*gate*(2.*fabs(s)*c)

    cdef double damping_sum(self,double cg) except *:
        # CPython 3.12 uses compensated summation for float inputs.
        cdef double total=0.,correction=0.,item,tmp
        cdef Py_ssize_t idx
        for idx in range(self.components.shape[0]):
            item=self.components[idx,0]*pow(self.components[idx,1]-cg,two)
            tmp=total+item
            if fabs(total)>=fabs(item):
                correction+=(total-tmp)+item
            else:
                correction+=(item-tmp)+total
            total=tmp
        return total+correction
