/** Local, headless OpenRocket 24.12 branch recorder. Reads numeric fixtures only. */
import java.io.*;
import java.nio.file.*;
import java.util.*;
import info.openrocket.swing.utils.BasicApplication;
import info.openrocket.core.aerodynamics.*;
import info.openrocket.core.document.Simulation;
import info.openrocket.core.masscalc.RigidBody;
import info.openrocket.core.motor.*;
import info.openrocket.core.rocketcomponent.*;
import info.openrocket.core.rocketcomponent.position.AxialMethod;
import info.openrocket.core.simulation.*;
import info.openrocket.core.simulation.listeners.AbstractSimulationListener;
import info.openrocket.core.util.Coordinate;
import info.openrocket.core.util.GeodeticComputationStrategy;
import static info.openrocket.core.simulation.FlightDataType.*;

class OpenRocket41 extends AbstractSimulationListener {
    static final Properties inputs = new Properties();
    final boolean serial;
    final String mode;
    final double length = v("length_m"), D = v("diameter_m"), L = v("stage_length_m");
    final double bodyMotorX = length - v("motor_length_m") / 2;
    final double stageX = length + L / 2;
    final Rocket rocket = new Rocket();
    final FlightConfigurationId id = new FlightConfigurationId();
    FlightConditions conditions;
    final Path out;

    static double v(String key) {
        return Double.parseDouble(Objects.requireNonNull(inputs.getProperty(key), key));
    }
    static double[] series(String key) {
        return Arrays.stream(inputs.getProperty(key).split(",")).mapToDouble(Double::parseDouble).toArray();
    }
    static void mass(RocketComponent c, double m, double x) {
        c.setMassOverridden(true);
        c.setOverrideMass(m);
        c.setCGOverridden(true);
        c.setOverrideCGX(x);
    }
    OpenRocket41(String name, String variant, Path output) {
        this.serial = name.equals("serial");
        this.mode = variant;
        this.out = output.resolve(name + "-" + variant);
    }

    void installMotor(BodyTube tube, boolean lower) {
        tube.setMotorMount(true);
        double[] t = series("time"), f = series("thrust"), prop = series("fuel");
        double len = lower ? L : v("motor_length_m");
        double dry = v(lower ? "stage_motor_dry_kg" : "motor_dry_kg");
        Coordinate[] cg = new Coordinate[t.length];
        for (int i = 0; i < t.length; i++) cg[i] = new Coordinate(len/2, 0, 0, prop[i]+dry);
        String label = lower ? "Lower" : "Upper";
        ThrustCurveMotor motor = new ThrustCurveMotor.Builder()
            .setManufacturer(Manufacturer.getManufacturer("RFS verification"))
            .setDesignation(label).setDescription("Synthetic comparison, not a physical motor")
            .setMotorType(Motor.Type.SINGLE).setDiameter(v("motor_diameter_m")).setLength(len)
            .setTimePoints(t).setThrustPoints(f).setCGPoints(cg)
            .setStandardDelays(new double[]{0}).setDigest("fixture-"+label).build();
        MotorConfiguration mc = new MotorConfiguration(tube, id);
        mc.setMotor(motor);
        mc.setIgnitionEvent((lower || !serial) ? IgnitionEvent.LAUNCH : IgnitionEvent.BURNOUT);
        if (!lower && serial) mc.setIgnitionDelay(v("separation_delay_s")+v("ignition_delay_s"));
        mc.setEjectionDelay(Double.POSITIVE_INFINITY);
        tube.setMotorConfig(mc, id);
    }

    void addStage(boolean lower) {
        AxialStage stage = new AxialStage();
        stage.setName(lower ? "Booster" : "Sustainer");
        rocket.addChild(stage);
        double cone = v("nose_length_m");
        if (!lower) {
            NoseCone nose = new NoseCone(Transition.Shape.CONICAL, cone, D/2);
            stage.addChild(nose);
            mass(nose,0,0);
        } else {
            StageSeparationConfiguration sep = stage.getSeparationConfigurations().getDefault();
            sep.setSeparationEvent(StageSeparationConfiguration.SeparationEvent.BURNOUT);
            sep.setSeparationDelay(v("separation_delay_s"));
        }
        BodyTube tube = new BodyTube(lower ? L : length-cone, D/2, .001);
        stage.addChild(tube);
        mass(tube, lower ? v("stage_structure_kg") : v("air_mass"), lower ? L/2 : v("air_cg")-cone);
        TrapezoidFinSet fins = new TrapezoidFinSet();
        tube.addChild(fins);
        fins.setFinCount((int)v("fin_count"));
        fins.setRootChord(v("fin_root_m"));
        fins.setTipChord(v("fin_tip_m"));
        fins.setHeight(v("fin_span_m"));
        fins.setSweep(v("fin_sweep_m"));
        fins.setThickness(v("fin_thickness_m"));
        fins.setCrossSection(FinSet.CrossSection.SQUARE);
        fins.setAxialMethod(AxialMethod.TOP);
        fins.setAxialOffset(v("fin_position_m") + (lower ? L-length : -cone));
        mass(fins,0,0);
        Parachute recovery = new Parachute();
        tube.addChild(recovery);
        mass(recovery,0,0);
        recovery.setArea(lower ? v("stage_cda_m2")/v("recovery_cd") : v("recovery_area_m2"));
        recovery.setCDAutomatic(false);
        recovery.setCD(v("recovery_cd"));
        DeploymentConfiguration cfg = recovery.getDeploymentConfigurations().getDefault();
        cfg.setDeployEvent(DeploymentConfiguration.DeployEvent.APOGEE);
        cfg.setDeployDelay(v("recovery_delay_s"));
        installMotor(tube, lower);
    }

    final double[] guide = new double[4];
    @Override public void startSimulation(SimulationStatus s) {
        Coordinate axis = s.getRocketOrientationQuaternion().rotateZ();
        guide[0] = axis.x;
        guide[1] = axis.y;
        guide[2] = axis.z;
        guide[3] = s.getEffectiveLaunchRodLength();
    }

    // Observer only. Store accepted states before integration, separately for
    // each branch. This lets the audit rebuild the angle from ENU vectors.
    final Map<Double, double[]> mainState = new HashMap<>(), boosterState = new HashMap<>();
    @Override public boolean preStep(SimulationStatus s) {
        if (mode.equals("matched") && s.getDeployedRecoveryDevices().isEmpty()) {
            Coordinate axis = s.getRocketOrientationQuaternion().rotateZ();
            Coordinate vel = s.getRocketVelocity();
            Map<Double, double[]> state = s.getConfiguration().isStageActive(0) ? mainState : boosterState;
            state.put(s.getSimulationTime(), new double[]{vel.x, vel.y, axis.x, axis.y, axis.z});
        }
        return true;
    }

    @Override public double preGravityModel(SimulationStatus s) { return v("gravity_m_s2"); }
    @Override public Coordinate preWindModel(SimulationStatus s) {
        // This engine uses v_air = v_ground + wind, with wind a coming-from vector.
        return new Coordinate(-v("wind_east"), -v("wind_north"), 0);
    }
    @Override public FlightConditions postFlightConditions(SimulationStatus s, FlightConditions c) {
        conditions = c;
        return c;
    }

    @Override public RigidBody postMassCalculation(SimulationStatus s, RigidBody b) {
        if (mode.equals("native") || mode.equals("inertia")) return b;
        boolean up = s.getConfiguration().isStageActive(0);
        boolean low = serial && s.getConfiguration().isStageActive(1);
        // OR calls this separately for the structure and for the motor aggregate.
        // Keep OR's own mass and CG. Reconstruct thin-wall inertias at that CG.
        double fixed = (up ? v("air_mass") : 0) + (low ? v("stage_structure_kg") : 0);
        boolean structure = Math.abs(b.getMass() - fixed) < 1e-8;
        double ms = 0, mt = 0;
        if (up && low) {
            // The upper stage remains fully loaded throughout the lower-stage burn.
            ms = structure ? v("air_mass") : v("motor_dry_kg")+v("propellant_kg");
            mt = b.getMass() - ms;
        } else if (up) ms = b.getMass();
        else mt = b.getMass();
        double I = 0, K = 0;
        if (up) {
            double dx = b.cm.x - (structure ? v("air_cg") : bodyMotorX);
            K = structure ? v("air_k") : ms*Math.pow(v("motor_diameter_m")/2,2);
            I = structure ? v("air_i") : ms*Math.pow(v("motor_length_m"),2)/12 + K/2;
            I += ms*dx*dx;
        }
        if (low) {
            double dx = up ? b.cm.x - stageX : 0;
            K += mt*D*D/4;
            I += mt*(L*L/12+D*D/8+dx*dx);
        }
        return new RigidBody(b.cm, K, I, I);
    }

    @Override public AerodynamicForces postAerodynamicCalculation(SimulationStatus s, AerodynamicForces f) {
        if (mode.equals("native")) return f;
        if (Math.abs(conditions.getRefLength()-D)>1e-8) throw new IllegalStateException("reference diameter");
        boolean low = serial && s.getConfiguration().isStageActive(1);
        boolean detached = !s.getConfiguration().isStageActive(0);
        double alpha = conditions.getAOA();
        double cp = v(low ? "stack_cp" : "body_cp");
        double gradient = v(low ? "stack_cna" : "body_cna");
        if (!mode.equals("drag")) {
            f.setCD(v("drag_coefficient"));
            f.setCDaxial(v("drag_coefficient"));
        }
        if (!mode.equals("geometry")) {
            double cn = gradient * alpha;
            if (detached) {
                // The separated cylinder has zero small-angle slope.
                cp = length + L*v("stage_cp_fraction");
                cn = v("stage_normal_cd") * 4 * L/(Math.PI*D) * Math.pow(Math.sin(alpha),2);
                // A zero CP weight makes OpenRocket discard even a finite arm.
                // The secant is nonzero in crossflow but vanishes at alpha=0.
                gradient = (mode.equals("zero_weight") || alpha == 0) ? 0 : cn/alpha;
            }
            boolean damp = !mode.equals("damping_off");
            f.setCP(new Coordinate(cp,0,0,gradient));
            f.setCN(cn);
            f.setCm(cn*cp/D - (damp ? f.getPitchDampingMoment() : 0));
            f.setCside(0);
            f.setCyaw(damp ? -f.getYawDampingMoment() : 0);
        }
        double drive = (mode.equals("roll_off") || detached) ? 0 : v("roll_moment");
        double loss = v("roll_damping") * conditions.getRollRate() * D/(2*Math.max(conditions.getVelocity(),1e-9));
        f.setCrollForce(drive);
        f.setCrollDamp(loss);
        f.setCroll(drive - loss);
        return f;
    }

    void run() throws Exception {
        rocket.createFlightConfiguration(id);
        rocket.setSelectedConfiguration(id);
        addStage(false);
        if (serial) addStage(true);
        rocket.enableEvents();
        rocket.update();
        rocket.getSelectedConfiguration().setAllStages();
        rocket.getSelectedConfiguration().update();
        Simulation sim = new Simulation(rocket);
        sim.setFlightConfigurationId(id);
        SimulationOptions opts = sim.getOptions();
        opts.setLaunchRodLength(v("rail_length_m"));
        opts.setLaunchIntoWind(false);
        opts.setLaunchRodAngle(Math.toRadians(v("rail_tilt_deg")));
        opts.setLaunchRodDirection(Math.toRadians(v("rail_azimuth_deg")));
        opts.getAverageWindModel().setAverage(v("wind_speed_m_s"));
        opts.getAverageWindModel().setDirection(Math.toRadians(v("wind_from_deg")));
        opts.getAverageWindModel().setStandardDeviation(0);
        opts.setLaunchAltitude(v("altitude_m"));
        opts.setISAAtmosphere(true);
        opts.setGeodeticComputation(GeodeticComputationStrategy.FLAT);
        opts.setRandomSeed((int)v("random_seed"));
        opts.setMaxSimulationTime(v("end_s"));
        opts.setTimeStep(v("openrocket_step_s")*(mode.equals("half_step") ? .5 : 1.0));
        sim.simulate(this);
        FlightData data = sim.getSimulatedData();
        if (data.getBranchCount() != (serial ? 2 : 1)) throw new IllegalStateException("branch count");
        Files.createDirectories(out);
        Files.writeString(out.resolve("warnings.txt"), data.getWarningSet().toString());
        Files.writeString(out.resolve("guide.txt"), Arrays.toString(guide));
        Files.writeString(out.resolve("rail.txt"), String.valueOf(data.getLaunchRodVelocity()));
        FlightDataType[] types = {TYPE_TIME, TYPE_ALTITUDE, TYPE_POSITION_X, TYPE_POSITION_Y,
            TYPE_VELOCITY_TOTAL, TYPE_VELOCITY_Z, TYPE_AOA, TYPE_ROLL_RATE, TYPE_MASS, TYPE_CG_LOCATION,
            TYPE_LONGITUDINAL_INERTIA, TYPE_ROTATIONAL_INERTIA, TYPE_CP_LOCATION,
            TYPE_NORMAL_FORCE_COEFF, TYPE_AXIAL_DRAG_COEFF, TYPE_THRUST_FORCE};
        for (int i=0; i<data.getBranchCount(); i++) {
            FlightDataBranch branch = data.getBranch(i);
            try (PrintWriter log = new PrintWriter(Files.newBufferedWriter(out.resolve(i+"-events.csv")))) {
                log.println("event,time");
                for (FlightEvent event : branch.getEvents()) log.println(event.getType().name()+","+event.getTime());
            }
            try (PrintWriter csv = new PrintWriter(Files.newBufferedWriter(out.resolve(i+".csv")))) {
                csv.println("time,z,east,north,speed,vz,alpha_rad,roll,mass,cg,i,k,cp,cn,ca,thrust,vx,vy,ax,ay,az");
                for (int j=0; j<branch.getLength(); j++) {
                    StringJoiner row = new StringJoiner(",");
                    for (FlightDataType type : types) row.add(String.valueOf(branch.getByIndex(type,j)));
                    double[] state = (i == 0 ? mainState : boosterState).get(branch.getByIndex(TYPE_TIME,j));
                    if (state == null) row.add("NaN,NaN,NaN,NaN,NaN");
                    else for (double value : state) row.add(String.valueOf(value));
                    csv.println(row);
                }
            }
        }
    }

    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        new BasicApplication().initializeApplication();
        try (Reader r = Files.newBufferedReader(Paths.get(args[0]))) { inputs.load(r); }
        for (int i=2; i<args.length; i++) {
            String[] parts = args[i].split("/",2);
            new OpenRocket41(parts[0],parts[1],Paths.get(args[1])).run();
        }
    }
}
