import java.io.IOException;
import java.io.PrintWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import net.sf.openrocket.aerodynamics.*;
import net.sf.openrocket.logging.WarningSet;
import net.sf.openrocket.models.atmosphere.ExtendedISAModel;
import net.sf.openrocket.rocketcomponent.*;

/** Post-flight observer, compiled only for the 23.09 comparison. */
final class DragGrid {
    static void write(FlightConfiguration config, Path output) throws IOException {
        ExtendedISAModel isa = new ExtendedISAModel();
        BarrowmanCalculator aero = new BarrowmanCalculator();
        try (PrintWriter out = new PrintWriter(Files.newBufferedWriter(output.resolve("drag.csv")))) {
            for (double m : new double[]{.03, .1, .2, .3})
            for (int angle : new int[]{0, 5, 17, 30, 45, 80})
            for (int height : new int[]{0, 200, 500}) {
                FlightConditions fc = new FlightConditions(config);
                fc.setAtmosphericConditions(isa.getConditions(height));
                fc.setMach(m);
                fc.setAOA(Math.toRadians(angle));
                double re = fc.getVelocity() * config.getLengthAerodynamic()
                    / fc.getAtmosphericConditions().getKinematicViscosity();
                Map<RocketComponent,AerodynamicForces> forces =
                    aero.getForceAnalysis(config, fc, new WarningSet());
                AerodynamicForces total = forces.get(config.getRocket());
                // Per instance, in the order nose, forward tube, contraction, aft tube, fin.
                double[][] parts = new double[5][4];
                for (var item : forces.entrySet()) {
                    RocketComponent part = item.getKey();
                    if (part instanceof ComponentAssembly) continue;
                    int slot;
                    if (part instanceof NoseCone) slot = 0;
                    else if (part instanceof BodyTube)
                        slot = ((BodyTube) part).getPreviousSymmetricComponent() instanceof NoseCone ? 1 : 3;
                    else if (part instanceof Transition) slot = 2;
                    else if (part instanceof FinSet) slot = 4;
                    else throw new IOException("Unmapped component: " + part.getClass());
                    if (parts[slot][0] != 0) throw new IOException("Repeated component");
                    var f = item.getValue();
                    parts[slot] = new double[]{config.getActiveInstances().get(part).size(),
                        f.getFrictionCD(), f.getPressureCD(), f.getBaseCD()};
                }
                out.print(m + "," + angle + "," + height + "," + re + "," +
                          total.getCD() + "," + total.getCDaxial());
                for (double[] part : parts)
                    for (double value : part) out.print("," + value);
                out.println();
            }
            if (out.checkError()) throw new IOException("Incomplete force grid");
        }
    }
}
