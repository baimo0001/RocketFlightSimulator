# Return signed smooth/rough skin-friction differences on a provisional
# mesh. The first branch has zero weight above M=1.2, the second below
# M=0.8. Keep both continuous and check the weight at the located root.
def friction_signals(Point point, const double[::1] ts, const double[:,::1] ys):
    cdef Drag drag=point.drag
    cdef Py_ssize_t i, count=ts.shape[0]
    cdef double east, north, x, y, z, v, h, temp, pressure, density, mach, smooth
    cdef double[:,::1] rows
    if point.compat or not drag.geometry or drag.rough<=0.:
        return None
    if ys.shape[0]!=count or ys.shape[1]!=12:
        raise ValueError("Invalid fixed-step state shape")
    data=np.empty((count,3))
    rows=data
    for i in range(count):
        east=north=0.
        point.wind.velocity(ts[i],ys[i,2],&east,&north)
        x,y,z=ys[i,3]-east,ys[i,4]-north,ys[i,5]
        v=sqrt(x*x+y*y+z*z)
        h=min(20000.,max(-500.,point.altitude+ys[i,2]))
        temp=point.temperature-.0065*min(h,11000.)
        pressure=point.pressure*pow(temp/point.temperature,9.80665/(287.05287*.0065))
        if h>11000.:pressure*=exp(-9.80665*(h-11000.)/(287.05287*temp))
        density=pressure/(287.05287*temp)*point.rho0
        mach=v/sqrt(1.4*287.05287*temp)
        smooth=drag.smooth_cf(density,v,temp)
        rows[i,0]=smooth-drag.rough
        rows[i,1]=smooth/pow(1.+.15*mach*mach,.58)-drag.rough/(1.+.18*mach*mach)
        rows[i,2]=mach
    return data
