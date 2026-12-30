// Read-only simulation of the original DOFPro ORK, with no fitted coefficients.
import java.io.*;
import java.util.*;
import java.nio.file.*;
import info.openrocket.swing.utils.BasicApplication;
import info.openrocket.core.file.GeneralRocketLoader;
import info.openrocket.core.document.*;
import info.openrocket.core.simulation.*;
import info.openrocket.core.motor.*;
import info.openrocket.core.models.wind.PinkNoiseWindModel;
import info.openrocket.core.simulation.listeners.AbstractSimulationListener;
import static info.openrocket.core.simulation.FlightDataType.*;

class ReviewG69 {
    static void run(File input, Path out, String group) throws Exception {
        GeneralRocketLoader reader = new GeneralRocketLoader(input);
        OpenRocketDocument doc = reader.load();
        if (doc.getSimulationCount() != 1) throw new IllegalArgumentException("Expected one configured simulation");
        Simulation s = doc.getSimulation(0);
        SimulationOptions o = s.getOptions();
        o.setRandomSeed(41024);
        if (!group.equals("file")) {
            o.setLaunchIntoWind(false);
            o.getAverageWindModel().setAverage(0);
            o.getAverageWindModel().setStandardDeviation(0);
            o.setISAAtmosphere(false);
            o.setLaunchTemperature(group.equals("June") ? 293.15 : 288.15);
            o.setLaunchPressure(101325);
        }
        // The wind generator in OR 24.12 has a separate random seed.
        // Recreate it with the same mean, direction and deviation from the ORK.
        s.simulate(new AbstractSimulationListener() {
            @Override public boolean isSystemListener() { return true; }
            @Override public void startSimulation(SimulationStatus status) {
                var options = status.getSimulationConditions();
                if (!(options.getWindModel() instanceof PinkNoiseWindModel original)) {
                    throw new IllegalStateException("Unexpected wind model");
                }
                var seeded = new PinkNoiseWindModel(o.getRandomSeed());
                seeded.loadFrom(original);
                options.setWindModel(seeded);
            }
        });
        FlightData data = s.getSimulatedData();
        if (data.getBranchCount()!=1) throw new IllegalArgumentException("Expected one branch");
        FlightDataBranch b = data.getBranch(0);
        var config = doc.getRocket().getSelectedConfiguration();
        if (config.getActiveMotors().size()!=1) throw new IllegalStateException("No unique active motor");
        MotorConfiguration mc = config.getActiveMotors().iterator().next();
        ThrustCurveMotor motor = (ThrustCurveMotor)mc.getMotor();
        if(!motor.getDigest().equals("6227d5161350e795d275be1b8c2d12bc")) throw new IllegalStateException("Unexpected motor");
        try(PrintWriter f=new PrintWriter(Files.newBufferedWriter(out.resolve(group+"-summary.tsv")))) {
            f.println("group\t"+group);
            f.println("airframe_load_warnings\t"+reader.getWarnings());
            f.println("designation\t"+motor.getDesignation());
            f.println("digest\t"+motor.getDigest());
            f.println("motor_wet_kg\t"+motor.getLaunchMass());
            f.println("motor_dry_kg\t"+motor.getBurnoutMass());
            f.println("impulse_Ns\t"+motor.getTotalImpulseEstimate());
            f.println("rod_m\t"+o.getLaunchRodLength());
            f.println("tilt_rad\t"+o.getLaunchRodAngle());
            f.println("temperature_k\t"+o.getLaunchTemperature());
            f.println("pressure_pa\t"+o.getLaunchPressure());
            f.println("wind_m_s\t"+o.getAverageWindModel().getAverage());
            f.println("wind_std_m_s\t"+o.getAverageWindModel().getStandardDeviation());
            f.println("max_step_s\t"+o.getTimeStep());
            f.println("diameter_m\t"+config.getReferenceLength());
            f.println("mass_kg\t"+b.getByIndex(TYPE_MASS,0));
            f.println("cg_m\t"+b.getByIndex(TYPE_CG_LOCATION,0));
            f.println("inertia_kg_m2\t"+b.getByIndex(TYPE_LONGITUDINAL_INERTIA,0));
            f.println("rail_speed_m_s\t"+data.getLaunchRodVelocity());
            f.println("peak_m\t"+data.getMaxAltitude());
            f.println("peak_s\t"+data.getTimeToApogee());
            f.println("max_speed_m_s\t"+data.getMaxVelocity());
            f.println("max_mach\t"+data.getMaxMachNumber());
            f.println("max_accel_m_s2\t"+data.getMaxAcceleration());
            f.println("warnings\t"+data.getWarningSet());
            for(FlightEvent e:b.getEvents()) f.println(e.getType().name()+"_s\t"+e.getTime());
        }
        try(PrintWriter f=new PrintWriter(Files.newBufferedWriter(out.resolve(group+"-details.csv")))){
            f.println("time_s,altitude_m,velocity_m_s,axial_cd,drag_cd,mass_kg,alpha_rad,cg_m,thrust_n");
            FlightDataType[] names={TYPE_TIME, TYPE_ALTITUDE,TYPE_VELOCITY_Z,TYPE_AXIAL_DRAG_COEFF,TYPE_DRAG_COEFF,TYPE_MASS,TYPE_AOA,TYPE_CG_LOCATION,TYPE_THRUST_FORCE};
            for(int i=0; i<b.getLength(); i++){
                StringJoiner row = new StringJoiner(",");
                for(FlightDataType type:names) row.add(String.valueOf(b.getByIndex(type,i)));
                f.println(row);
            }
        }
    }
    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        new BasicApplication().initializeApplication();
        var motors = new info.openrocket.core.database.motor.ThrustCurveMotorSetDatabase();
        try (var db = new ObjectInputStream(ThrustCurveMotor.class.getResourceAsStream("/datafiles/thrustcurves/thrustcurves.ser"))) {
            for (Object item : (List<?>)db.readObject()) {
                ThrustCurveMotor motor=(ThrustCurveMotor)item;
                if (motor.getDigest().equals("6227d5161350e795d275be1b8c2d12bc")) motors.addMotor(motor);
            }
        }
        var presets = new info.openrocket.core.database.ComponentPresetDatabaseLoader();
        presets.startLoading();
        presets.cancelStartupDelay();
        presets.blockUntilLoaded();
        var app = info.openrocket.core.startup.Application.getInjector();
        info.openrocket.core.startup.Application.setInjector(app.createChildInjector(binding -> {
            binding.bind(info.openrocket.core.database.motor.MotorDatabase.class).toInstance(motors);
            binding.bind(info.openrocket.core.database.motor.ThrustCurveMotorSetDatabase.class).toInstance(motors);
            binding.bind(info.openrocket.core.database.ComponentPresetDao.class).toInstance(presets.getDatabase());
        }));
        for(String group:new String[]{"file","June","October"}) run(new File(args[0]),Paths.get(args[1]),group);
    }
}
