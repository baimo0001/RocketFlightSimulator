# Match aerodynamics.GeometryDrag, including operation order at transonic joins.
cdef inline double stagnation(double m):
    cdef double sub=.85*(1.+m*m/4.+pow(m,four)/40.),sup,u
    if m<=.95: return sub
    sup=.85*(1.84-.76/pow(m,two)+.166/pow(m,four)+.035/pow(m,six))
    if m>=1.05: return sup
    u=(m-.95)/.1
    u=u*u*(3.-2.*u)
    return (1.-u)*sub+u*sup


cdef inline double rounded(double m):
    cdef double start
    if m<=.9: return pow(1.-m*m,-.417)-1.
    if m<1.:
        start=pow(1.-pow(.9,two),-.417)-1.
        return start+(1.214-.502+.1095-start)*(m-.9)/.1
    return 1.214-.502/pow(m,two)+.1095/pow(m,four)


cdef class Drag:
    cdef bint geometry, square
    cdef double cd, sine, rough, body, fin, fin_area, sweep, base, powered, contraction, lug
    cdef double trailing, length, exponent, low, slope, sonic_end, end_slope
    cdef const double[:,:] nose

    def __init__(self,a):
        self.geometry=a.mode=='geometry'
        self.cd=a.constant
        if not self.geometry: return
        self.length=a.length
        self.sine=a.sine
        self.rough=.032*a.roughness_ratio**.2
        self.body,self.fin=a.body_friction_ratio,a.fin_friction_ratio
        self.fin_area,self.sweep=a.fin_area_ratio,a.sweep_cos2
        self.base,self.powered=a.base_ratio,a.powered_base_ratio
        self.contraction,self.lug=a.contraction_ratio,a.lug_ratio
        self.square=a.profile=='square'
        self.trailing={'square':1.,'rounded':.5,'airfoil':0.}[a.profile]
        if a.nose_curve is not None:
            self.nose=np.asarray(a.nose_curve[0],dtype=float)
            self.exponent=a.nose_curve[1] or 0.
        else:
            self.nose=np.empty((0,2))
            self.low=.8*pow(self.sine,two)
            self.slope=4./2.4*(1.-.5*self.sine)
            self.exponent=self.slope/max(self.sine-self.low,1.e-12)
            self.sonic_end=2.1*pow(self.sine,two)+.5*self.sine/sqrt(1.3*1.3-1.)
            self.end_slope=-.5*self.sine*1.3/pow(pow(1.3,two)-1.,1.5)

    cdef double pressure(self, double m) except *:
        cdef double u,cube
        cdef Py_ssize_t i
        if self.nose.shape[0]:
            i=interval(self.nose,m)
            if i<0: return self.nose[0,1]*pow(m/self.nose[0,0],self.exponent)
            if i==self.nose.shape[0]-1: return self.nose[i,1]
            return self.nose[i,1]+(self.nose[i+1,1]-self.nose[i,1])*(m-self.nose[i,0])/(self.nose[i+1,0]-self.nose[i,0])
        if m<=1.: return self.low+(self.sine-self.low)*pow(m,self.exponent)
        if m>=1.3: return 2.1*pow(self.sine,two)+.5*self.sine/sqrt(m*m-1.)
        u=(m-1.)/(1.3-1.)
        cube=pow(u,three)
        return max(0., (2.*cube-3.*u*u+1.)*self.sine+(cube-2.*u*u+u)*(1.3-1.)*self.slope
                   +(-2.*cube+3.*u*u)*self.sonic_end+(cube-u*u)*(1.3-1.)*self.end_slope)

    cdef inline double smooth_cf(self,double density,double v,double temp):
        cdef double viscosity=1.716e-5*pow(temp/273.15,1.5)*(273.15+110.4)/(temp+110.4)
        cdef double re=density*v*self.length/viscosity
        return 1./pow(1.5*log(max(re,1.e4))-5.6,two)

    cdef double total(self,double m,double density,double v,double temp,bint powered) except *:
        cdef double smooth,cf,sup,u,friction,wave,base,leading,fins
        if not self.geometry: return self.cd
        smooth=self.smooth_cf(density,v,temp)
        cf=max(smooth,self.rough)*(1.-.1*m*m)
        if m>.8:
            sup=max(smooth/pow(1.+.15*m*m,.58),self.rough/(1.+.18*m*m))
            u=min(1.,(m-.8)/.4)
            u=u*u*(3.-2.*u)
            cf=(1.-u)*cf+u*sup
        friction=cf*self.body+cf*self.fin
        wave=max(0.,self.pressure(m)-self.low)
        base=.12+.13*m*m if m<=1. else .25/m
        leading=stagnation(m) if self.square else rounded(m)
        fins=leading*self.sweep*self.fin_area+self.trailing*base*self.fin_area
        return (friction+self.low+wave+fins+base*(self.powered if powered else self.base)
                +self.lug*stagnation(m)+base*self.contraction)
