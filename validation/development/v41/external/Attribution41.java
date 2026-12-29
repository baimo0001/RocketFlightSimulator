/** Post-score sensitivity probes for the frozen teaching fixtures. These
 * listener overrides deliberately change equations and never enter score.py. */
import java.io.Reader;
import java.nio.file.*;
import java.util.*;
import info.openrocket.core.aerodynamics.AerodynamicForces;
import info.openrocket.core.masscalc.RigidBody;
import info.openrocket.core.simulation.*;
import info.openrocket.core.util.Coordinate;
import info.openrocket.swing.utils.BasicApplication;

class Attribution41 extends OpenRocket41 {
    final Set<String> changes;
    final double[] time = series("time"), fuel = series("fuel"), thrust = series("thrust");
    final double burnout = time[time.length - 1];
    final double impulse;
    RigidBody structure, total;

    Attribution41(String name, String variant, Path output) {
        super(name, variant, output);
        changes = Set.of(variant.split("_"));
        double sum = 0;
        for (int i=1; i<time.length; i++) sum += (time[i]-time[i-1])*(thrust[i]+thrust[i-1])/2;
        impulse = sum;
    }

    @Override public RigidBody postMassCalculation(SimulationStatus s, RigidBody b) {
        RigidBody part = super.postMassCalculation(s,b);
        double dry = (s.getConfiguration().isStageActive(0) ? v("air_mass") : 0)
            + (serial && s.getConfiguration().isStageActive(1) ? v("stage_structure_kg") : 0);
        if (Math.abs(part.getMass()-dry) < 1e-8) structure = part;
        else total = structure.add(part);
        return part;
    }

    @Override public boolean preStep(SimulationStatus s) {
        // No separation impulse. Translate the two CGs exactly once at release.
        if (changes.contains("split") && serial && Math.abs(s.getSimulationTime()-burnout)<1e-9) {
            boolean main = s.getConfiguration().isStageActive(0);
            if (main && s.getConfiguration().isStageActive(1)) throw new IllegalStateException("not separated");
            double engine = v("motor_dry_kg")+fuel[0];
            double body = v("air_mass")+engine, stage = v("stage_structure_kg")+v("stage_motor_dry_kg");
            double x = (v("air_mass")*v("air_cg")+engine*bodyMotorX)/body;
            double parent = (body*x+stage*stageX)/(body+stage);
            Coordinate dr = s.getRocketOrientationQuaternion().rotateZ().multiply(parent-(main ? x : stageX));
            s.setRocketPosition(s.getRocketPosition().add(dr));
            s.setRocketVelocity(s.getRocketVelocity().add(s.getRocketRotationVelocity().cross(dr)));
        }
        return super.preStep(s);
    }

    @Override public AccelerationData postAccelerationCalculation(SimulationStatus s, AccelerationData a) {
        if (!changes.contains("gyro") || !s.isLaunchRodCleared() || !s.getDeployedRecoveryDevices().isEmpty()) return a;
        var rotation = s.getRocketOrientationQuaternion();
        Coordinate w = rotation.invRotate(s.getRocketRotationVelocity());
        double factor = (1-total.getRotationalInertia()/total.getLongitudinalInertia())*w.z;
        Coordinate extra = rotation.rotate(new Coordinate(w.y*factor,-w.x*factor,0));
        return new AccelerationData(null,null,a.getLinearAccelerationWC(),
            a.getRotationalAccelerationWC().add(extra),rotation);
    }

    double flow(double t, boolean low) {
        if (t < 0 || t >= burnout) return 0;
        int i = Arrays.binarySearch(time,t);
        if (i < 0) i = -i-2;
        double dt = time[i+1]-time[i];
        if (!low) return (fuel[i]-fuel[i+1])/dt;
        double force = thrust[i]+(thrust[i+1]-thrust[i])*(t-time[i])/dt;
        return force*fuel[0]/impulse;
    }

    @Override public AerodynamicForces postAerodynamicCalculation(SimulationStatus s,AerodynamicForces f) {
        super.postAerodynamicCalculation(s,f);
        boolean low = serial && s.getConfiguration().isStageActive(1);
        boolean detached = !s.getConfiguration().isStageActive(0);
        double vAir = conditions.getVelocity(), angle = conditions.getAOA();
        if (vAir<1e-8) return f;
        double x = total.cm.x, cp = f.getCP().x;
        double rho = conditions.getAtmosphericConditions().getDensity(), area = conditions.getRefArea();
        double pitch = conditions.getPitchRate(), yaw = conditions.getYawRate();
        double qsd = 0.5*rho*area*vAir*vAir*D;
        if (!detached && changes.contains("normal")) {
            double cn = v(low ? "stack_cna":"body_cna")*Math.sin(angle)*Math.cos(angle);
            f.setCm(f.getCm()+(cn-f.getCN())*cp/D);
            f.setCN(cn);
        }
        if (!detached && changes.contains("damp")) {
            double fin = v(low ? "stack_cna":"body_cna")-2, nose = 2*v("nose_length_m")/3;
            double xFin = (cp*(2+fin)-nose*2)/fin;
            double arms = 2*Math.pow(nose-x,2) + fin*Math.pow(xFin-x,2);
            double t = s.getSimulationTime()-(serial && !low ? burnout : 0);
            double nozzle = length+(low ? L : 0);
            double damping = 0.5*rho*area*vAir*arms + flow(t,low)*Math.pow(nozzle-x,2);
            f.setCm(f.getCN()*cp/D - damping*pitch/qsd);
            f.setCyaw(damping*yaw/qsd);
        }
        if (detached && changes.contains("axial")) {
            double c = Math.cos(angle);
            f.setCDaxial(v("drag_coefficient")*Math.abs(c)*c);
        }
        if (detached && changes.contains("flow")) {
            // Resolve omega cross r at the CP in OpenRocket's incidence plane.
            double u = vAir*Math.sin(angle) + pitch*(x-cp), w = -yaw*(x-cp);
            double k = v("stage_normal_cd")*D*L*Math.hypot(u,w)/(area*vAir*vAir);
            f.setCm(f.getCm()+(k*u-f.getCN())*cp/D);
            f.setCyaw(f.getCyaw()+k*w*cp/D);
            f.setCN(k*u);
            f.setCside(k*w);
        }
        if (detached && changes.contains("section")) {
            // Default unpowered cylinder damping in rocket/section_loads.py.
            double damping = .5*rho*v("stage_normal_cd")*D*L*L*L*.2*(vAir+L*Math.hypot(pitch,yaw));
            f.setCm(f.getCN()*cp/D - damping*pitch/qsd);
            f.setCyaw(f.getCside()*cp/D + damping*yaw/qsd);
        }
        return f;
    }

    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        new BasicApplication().initializeApplication();
        try (Reader r = Files.newBufferedReader(Paths.get(args[0]))) { inputs.load(r); }
        for (int i=2; i<args.length; i++) {
            String[] parts = args[i].split("/",2);
            new Attribution41(parts[0],parts[1],Paths.get(args[1])).run();
        }
    }
}
