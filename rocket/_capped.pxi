"""Fast interior steps for the built-in 12-state RK45 equation."""

from libc.math cimport isfinite, nextafter, INFINITY


cdef class CappedStep:
    # Keep NumPy's dot products, strides and operation order. Even a fused
    # multiply-add in the stage state can change the next adaptive decision.
    cdef Point point
    cdef object solver, buffer, slopes
    cdef double[::1] work
    cdef double[:,::1] k
    cdef const double[::1] nodes
    cdef tuple products, weights
    cdef double atol, rtol, cap

    def __init__(self, Point point not None, solver):
        self.point = point
        self.solver = solver
        self.slopes = solver.K
        self.k = solver.K
        self.nodes = solver.C
        self.buffer = np.empty(12)
        self.work = self.buffer
        self.atol, self.rtol, self.cap = solver.atol, solver.rtol, solver.max_step
        if (solver.K.shape != (7, 12) or solver.C.shape != (6,) or
                solver.A.shape != (6, 5) or solver.B.shape != (6,) or
                solver.E.shape != (7,) or self.atol <= 0 or self.rtol <= 0):
            raise ValueError("Unexpected RK45 tableau or tolerance")
        self.products = tuple(solver.K[:s].T.dot for s in range(1, 8))
        self.weights = tuple(solver.A[s, :s] for s in range(1, 6)) + (solver.B, solver.E)

    def advance(self):
        """Accept only a step whose successor will also be capped by max_step.

        Otherwise leave time, state and FSAL slope untouched for SciPy. Its
        step() always overwrites the scratch tableau before reading each row.
        """
        cdef object s = self.solver
        cdef double t = s.t
        cdef double end = t + self.cap
        cdef double h = end - t
        cdef double tmp[12]
        cdef double norm2 = 0., e, scale
        cdef int i, j
        cdef const double[::1] y, f
        if (s.h_abs < self.cap or end >= s.t_bound or h < 0.99 * self.cap
                or self.cap < 10.0 * (nextafter(t, INFINITY) - t)):
            return False
        y, f = s.y, s.f
        if y.shape[0] != 12 or f.shape[0] != 12:
            raise ValueError("Bad state dimension")
        for j in range(12):
            self.k[0, j] = f[j]
        for i in range(6):
            self.products[i](self.weights[i], self.buffer)
            for j in range(12):
                tmp[j] = y[j] + h * self.work[j]
            self.point.evaluate(t + (self.nodes[i + 1] * h if i < 5 else h),
                                tmp, False, &self.k[i + 1, 0])
        self.products[6](self.weights[6], self.buffer)
        for j in range(12):
            scale = self.atol + max(fabs(y[j]), fabs(tmp[j])) * self.rtol
            e = (h * self.work[j]) / scale
            norm2 += e * e
        # sqrt(1/12) < 0.29. Even allowing for roundoff, the pinned RK45
        # controller proposes >1.14 h. Never decide borderline trials here.
        if not isfinite(norm2) or norm2 >= 1.0:
            return False
        for j in range(12):
            self.work[j] = tmp[j]
        s.t_old, s.y_old = s.t, s.y
        s.t, s.y, s.f = end, self.buffer.copy(), self.slopes[6].copy()
        # SciPy tests > max_step before < min_step. Preserve the first
        # branch even if the new time crosses a power of two and its ulp doubles.
        s.h_previous, s.h_abs = h, nextafter(self.cap, INFINITY)
        s.nfev += 6
        return True
