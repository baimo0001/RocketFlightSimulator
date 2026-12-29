// Local OpenRocket 24.12 database, indexed strictly by the digests in the ORK files.
// Never read serialized data from a downloaded project or a flight log.
import java.io.ObjectInputStream;
import java.util.*;
import info.openrocket.core.motor.ThrustCurveMotor;

class MotorInputs {
    public static void main(String[] args) throws Exception {
        Set<String> wanted = new TreeSet<>(Arrays.asList(args));
        try (ObjectInputStream db = new ObjectInputStream(ThrustCurveMotor.class
                .getResourceAsStream("/datafiles/thrustcurves/thrustcurves.ser"))) {
            for (Object entry : (List<?>) db.readObject()) {
                ThrustCurveMotor motor = (ThrustCurveMotor) entry;
                if (!wanted.remove(motor.getDigest())) continue;
                System.out.printf(Locale.ROOT, "%s\t%s\t%s\t%s\t%s\t%s\t%s%n",
                    motor.getDigest(), motor.getLaunchMass(), motor.getBurnoutMass(),
                    motor.getLength(), motor.getDiameter(), Arrays.toString(motor.getTimePoints()),
                    Arrays.toString(motor.getThrustPoints()));
            }
        }
        if (!wanted.isEmpty()) throw new IllegalStateException("Missing motor digests: " + wanted);
    }
}
