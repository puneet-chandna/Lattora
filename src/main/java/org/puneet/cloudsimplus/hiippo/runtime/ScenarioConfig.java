package org.puneet.cloudsimplus.hiippo.runtime;

import org.puneet.cloudsimplus.hiippo.placement.Objective;
import org.puneet.cloudsimplus.hiippo.placement.PlacementAlgorithm;
import org.puneet.cloudsimplus.hiippo.placement.PlacementPlan;
import org.puneet.cloudsimplus.hiippo.scenario.*;
import java.io.IOException;
import java.math.BigDecimal;
import java.nio.file.*;
import java.util.*;
import static org.puneet.cloudsimplus.hiippo.runtime.StrictJson.*;

/**
 * Versioned static scenario configuration: strict JSON in, resolved document and generation spec out.
 * Every rejection is a single JSON-path-addressed sentence shared verbatim with the Python model.
 * {@code placementFile} is the path as written, or null without {@code Given}; {@code placement} is null until that file was read.
 */
public record ScenarioConfig(String name,long masterSeed,int replications,List<String> algorithms,
                             PlacementAlgorithm.Effort optimizer,Objective objective,long powerMaxWSum,
                             GenerationSpec generationSpec,Request request,
                             String configSha256,String canonicalJson,String placementFile,PlacementFile placement) implements StaticCampaign {
    public static final int CONFIG_VERSION=1;
    /** A run with {@link CpuSharing} has another version, because an older reader would call its CPU use full. */
    public static final int SCHEMA_VERSION=3, SHARED_CPU_SCHEMA_VERSION=4;
    public static final String PHASE="scenario";
    public static final String PROTOCOL="static_scenario_v3";
    public static final String CONFIG_NAME="[a-z][a-z0-9._-]{0,63}", VM_LABEL="[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,63}",
        HOST_NAME="[A-Za-z0-9]([A-Za-z0-9 ._:/-]{0,251}[A-Za-z0-9._:/-])?";
    /** Used when a document omits {@code algorithms}; the added baselines and controls are opt-in. */
    public static final List<String> DEFAULT_ALGORITHMS=List.of("HO","GA","FirstFit","BestFit");
    public static final String MODEL_LIMITS="Only constant full utilization (1.0), one cloudlet per VM, VmSchedulerSpaceShared, "
        +"CloudletSchedulerSpaceShared, no migrations, no overcommit, a single simultaneous release and a linear idle-to-max power "
        +"curve over the host's own total MIPS are simulated. PE, MIPS, RAM, bandwidth and storage limits are static reservation "
        +"admission checks; they are not simulated network or storage contention.";
    /** The same for a run with overcommit or with less than full CPU use. */
    public static final String SHARED_MODEL_LIMITS="Every VM uses the same constant part of its CPU (workload.utilization) all the time. A host may promise up to "
        +"overcommit.cpu times its cores to VMs (VmSchedulerTimeShared), but they never need more CPU than it has. Short peaks, waiting for a core and the cost "
        +"of switching between VMs are not simulated, so real VMs may be slower. Only one cloudlet per VM, CloudletSchedulerSpaceShared, no migrations, a single "
        +"simultaneous release and a linear idle-to-max power curve over the host's own total MIPS are simulated. PE, MIPS, RAM, bandwidth and storage limits are "
        +"static reservation admission checks; they are not simulated network or storage contention.";
    public static final String EVIDENCE_LIMIT="Scalar traces check order, budgets and eligible-best consistency; they cannot "
        +"independently replay discarded candidates or guarantee detection of coherent non-best scalar tampering.";
    public static final String ALLOCATION_TIMING="End-to-end search including synchronous buffered scalar trace writing; "
        +"not pure CPU or directly comparable to frozen allocation timing.";
    public static final int OBJECTIVE_VERSION=Objective.VERSION;
    public static final String SLA_UNSUPPORTED="objective.kind sla is unsupported: constant full utilization predicts zero SLA violations for every feasible placement; use power, utilization or weighted until a contention model is supported";
    public static final int MAX_HOST_CLASSES=16, MAX_HOSTS=100000, MAX_HOST_PES=4000000, MAX_VMS=100000, MAX_REPLICATIONS=10000,
        MAX_DECLARED_VALUES=4096, MIN_SECONDS=1, MAX_SECONDS=1440, EXACT_EVENT_DIVISOR=8;

    /** The exact request document that was resolved; compared by content, never by identity. */
    public record Request(byte[] bytes) {
        public Request { bytes=Objects.requireNonNull(bytes).clone(); }
        @Override public byte[] bytes() { return bytes.clone(); }
        @Override public boolean equals(Object other) { return other instanceof Request request && Arrays.equals(bytes,request.bytes); }
        @Override public int hashCode() { return Arrays.hashCode(bytes); }
        @Override public String toString() { return "Request["+bytes.length+" bytes]"; }
    }

    private static final List<String> DEMANDS=List.of("pes","mips_per_pe","ram_mib","bw_mbps","storage_mib");
    private static final Map<String,int[]> HOST_FIELDS=Map.ofEntries(
        Map.entry("count",new int[]{1,MAX_HOSTS}), Map.entry("pes",new int[]{1,Integer.MAX_VALUE}),
        Map.entry("mips_per_pe",new int[]{1,Integer.MAX_VALUE}), Map.entry("ram_mib",new int[]{1,Integer.MAX_VALUE}),
        Map.entry("bw_mbps",new int[]{1,Integer.MAX_VALUE}), Map.entry("storage_mib",new int[]{1,Integer.MAX_VALUE}),
        Map.entry("idle_w",new int[]{1,Integer.MAX_VALUE}));
    private static final List<String> HOST_KEYS=List.of("count","pes","mips_per_pe","ram_mib","bw_mbps","storage_mib","idle_w","max_w");
    private static final List<String> TOP_KEYS=List.of("config_version","name","master_seed","replications","algorithms","placement","objective","unused_hosts","optimizer","hosts","overcommit","vms","workload");
    private static final List<String> OPTIMIZER_KEYS=List.of("population","iterations");
    private static final List<String> OBJECTIVE_KEYS=List.of("kind","weights");
    private static final List<String> WEIGHT_KEYS=List.of("power","utilization");
    private static final List<String> LISTED_KEYS=List.of("count","label","pes","mips_per_pe","ram_mib","bw_mbps","storage_mib","length_seconds");
    private static final List<String> WORKLOAD_KEYS=List.of("length_seconds","utilization","release_seconds");

    public ScenarioConfig {
        Objects.requireNonNull(name); Objects.requireNonNull(algorithms); Objects.requireNonNull(objective);
        Objects.requireNonNull(generationSpec); Objects.requireNonNull(request); Objects.requireNonNull(configSha256);
        Objects.requireNonNull(canonicalJson);
        algorithms=List.copyOf(algorithms);
        if(replications<1 || replications>MAX_REPLICATIONS) throw new IllegalArgumentException("Invalid replication count");
        if(powerMaxWSum<1) throw new IllegalArgumentException("Predicted power normalization must be positive");
        if(!sha256(request.bytes()).equals(configSha256))
            throw new IllegalArgumentException("Requested configuration does not match its recorded digest");
    }

    public static ScenarioConfig load(Path file) throws IOException { return load(file,null); }
    /** {@code checked}: the launcher's own copy of the placement that it checked, or null for the file that the configuration names. */
    public static ScenarioConfig load(Path file,Path checked) throws IOException {
        var config=resolve(read(file));
        if(checked!=null && config.placementFile==null) throw new IllegalArgumentException("--placement is unused: algorithms has no Given");
        if(config.placementFile==null) return config;
        var inputs=ScenarioGenerator.configuredInputs(config.masterSeed,PHASE,config.name,0,config.generationSpec);
        var placement=PlacementFile.load(checked,file.toAbsolutePath().getParent(),config.placementFile,config.generationSpec,inputs);
        return new ScenarioConfig(config.name,config.masterSeed,config.replications,config.algorithms,config.optimizer,config.objective,config.powerMaxWSum,
            config.generationSpec,config.request,config.configSha256,config.canonicalJson,config.placementFile,placement);
    }
    /** Resolve an already-read request document without the placement file that it can name; used by {@link #load} and by exact-parity tests. */
    static ScenarioConfig resolve(byte[] bytes) {
        return resolve(parse(bytes),sha256(bytes),new Request(bytes));
    }
    private static byte[] read(Path file) throws IOException {
        try { return Files.readAllBytes(file); }
        catch(IOException|RuntimeException error) {
            throw new IOException("config file is missing or unreadable: "+file,error);
        }
    }
    private static ScenarioConfig resolve(Map<String,Object> document,String sha256,Request request) {
        unknown(document,TOP_KEYS,"");
        if(!integer(document.get("config_version"),1,1)) throw new IllegalArgumentException("config_version must be the integer 1");
        String name=string(document.get("name"));
        if(name==null || !name.matches(CONFIG_NAME))
            throw new IllegalArgumentException("name must be a string matching "+CONFIG_NAME);
        BigDecimal seed=number(document.get("master_seed"));
        if(seed==null || !integral(seed) || !fits(seed,Long.MIN_VALUE,Long.MAX_VALUE))
            throw new IllegalArgumentException("master_seed must be a signed 64-bit integer");
        if(!integer(document.get("replications"),1,MAX_REPLICATIONS))
            throw new IllegalArgumentException("replications must be an integer from 1 to "+MAX_REPLICATIONS);
        int replications=number(document.get("replications")).intValueExact();
        List<String> algorithms=algorithms(document.get("algorithms"));
        Objective objective=objective(document.get("objective")).withUnusedHostsIdle(unusedHostsIdle(document.get("unused_hosts")));
        PlacementAlgorithm.Effort optimizer=optimizer(document.get("optimizer"),algorithms);
        List<GenerationSpec.HostClass> hostClasses=hostClasses(document.get("hosts"));
        int hostCount=0; long powerMaxWSum=0, hostPes=0;
        for(var hostClass:hostClasses) {
            hostCount=Math.addExact(hostCount,hostClass.count());
            powerMaxWSum=Math.addExact(powerMaxWSum,Math.multiplyExact((long)hostClass.count(),hostClass.maxW()));
            hostPes+=(long)hostClass.count()*hostClass.pes();
        }
        if(hostCount<1 || hostCount>MAX_HOSTS)
            throw new IllegalArgumentException("total host count must be from 1 to "+MAX_HOSTS);
        // CloudSim Plus holds one object per PE; four million fit in a 512 MiB heap.
        if(hostPes>MAX_HOST_PES)
            throw new IllegalArgumentException("total host PE count must not exceed "+MAX_HOST_PES);
        int overcommit=overcommit(document.get("overcommit"));
        boolean list=document.get("vms") instanceof List<?> entries && !entries.isEmpty();
        // A speed that does not fit the utilization is named with one that does, so both are needed at once. A wrong utilization is named later.
        int used=document.get("workload") instanceof Map<?,?> work?percent(work.get("utilization"),1,100):100;
        if(used<0) used=100;
        final GenerationSpec spec;
        if(list) {
            var listed=listed((List<?>)document.get("vms"),hostClasses,used);
            if(!(document.get("workload") instanceof Map<?,?> raw)) throw new IllegalArgumentException("workload must be an object with utilization and release_seconds");
            var declared=unknown(raw,WORKLOAD_KEYS,"workload");
            if(declared.get("length_seconds")!=null) throw new IllegalArgumentException("workload.length_seconds is unused: every listed VM declares its own length_seconds");
            spec=new GenerationSpec(hostClasses,null,null,listed,CpuSharing.of(overcommit,utilization(declared)));
        } else {
            var demands=demands(document.get("vms"),hostClasses,used); var workload=workload(document.get("workload"));
            spec=new GenerationSpec(hostClasses,demands,workload,List.of(),CpuSharing.of(overcommit,utilization(cast((Map<?,?>)document.get("workload")))));
        }
        if((long)spec.vmCount()*hostCount>Integer.MAX_VALUE)
            throw new IllegalArgumentException("vms.count multiplied by total host count must not exceed "+Integer.MAX_VALUE);
        if((long)replications*algorithms.size()>Integer.MAX_VALUE)
            throw new IllegalArgumentException("replications multiplied by algorithms must not exceed "+Integer.MAX_VALUE);
        try {
            // Values are ascending, so the last of each sampled field is the largest demand any VM can draw.
            if(!list) Math.multiplyExact((long)spec.vms().pes().getLast(),ScenarioGenerator.work(spec.vms().mipsPerPe().getLast(),spec.longestSeconds(),spec.cpu()));
            for(var vm:spec.listed()) Math.multiplyExact((long)vm.pes(),ScenarioGenerator.work(vm.mipsPerPe(),vm.lengthSeconds(),spec.cpu()));
        } catch(ArithmeticException error) {
            throw new IllegalArgumentException("a VM's workload length in MI does not fit a signed 64-bit integer",error);
        }
        if(optimizer!=null) {
            int search=0, baseline=0;
            for(String algorithm:algorithms) if(Algorithms.named(algorithm).searches()) search++; else baseline++;
            long budget=(long)optimizer.population()+3L*optimizer.population()*optimizer.iterations();
            if((long)replications*(search*budget+baseline)>Integer.MAX_VALUE)
                throw new IllegalArgumentException("total expected evaluations must not exceed "+Integer.MAX_VALUE);
        }
        String placement=placement(document.get("placement"),algorithms);
        if(placement!=null && !list && replications!=1)
            throw new IllegalArgumentException("placement needs the same VMs in every replication: list your own VMs or set replications to 1");
        return new ScenarioConfig(name,seed.longValueExact(),replications,algorithms,optimizer,objective,powerMaxWSum,
            spec,request,sha256,canonical(name,seed.longValueExact(),replications,algorithms,optimizer,objective,
            powerMaxWSum,spec,placement),placement,null);
    }
    private static String placement(Object value,List<String> algorithms) {
        boolean used=algorithms.contains(Algorithms.GIVEN.name());
        if(value==null) {
            if(used) throw new IllegalArgumentException("placement is required when algorithms has Given");
            return null;
        }
        if(!used) throw new IllegalArgumentException("placement is unused: algorithms has no Given");
        String file=value instanceof Map<?,?> declared?string(unknown(declared,List.of("file"),"placement").get("file")):null;
        if(file==null || !file.matches("[^\\x00\\ud800-\\udfff]+")) throw new IllegalArgumentException("placement.file must be the name of a file");
        return file;
    }

    /** Hosts without a VM are powered off by default; {@code idle} keeps them on for the whole run. */
    private static boolean unusedHostsIdle(Object value) {
        if(value!=null && !value.equals("off") && !value.equals("idle")) throw new IllegalArgumentException("unused_hosts must be off or idle");
        return "idle".equals(value);
    }
    private static Objective objective(Object value) {
        if(value==null) return Objective.power();
        if(!(value instanceof Map<?,?>)) throw new IllegalArgumentException("objective must be an object with a kind");
        @SuppressWarnings("unchecked") var declared=unknown((Map<String,Object>)value,OBJECTIVE_KEYS,"objective");
        Object rawKind=declared.get("kind");
        if(!(rawKind instanceof String kind) || !List.of("power","utilization","sla","weighted").contains(kind))
            throw new IllegalArgumentException("objective.kind must be one of power,utilization,sla,weighted");
        if(kind.equals("sla")) throw new IllegalArgumentException(SLA_UNSUPPORTED);
        Object rawWeights=declared.get("weights");
        if(!kind.equals("weighted")) {
            if(rawWeights!=null) throw new IllegalArgumentException("objective.weights is only valid when objective.kind is weighted");
            return kind.equals("power")?Objective.power():Objective.utilization();
        }
        if(!(rawWeights instanceof Map<?,?>)) throw new IllegalArgumentException("objective.weights is required when objective.kind is weighted");
        var weights=cast((Map<?,?>)rawWeights);
        for(String key:weights.keySet()) {
            if(key.equals("sla")) throw new IllegalArgumentException("objective.weights.sla is unsupported: constant full utilization cannot predict SLA differences");
            if(!WEIGHT_KEYS.contains(key)) throw new IllegalArgumentException("unknown field: objective.weights."+key);
        }
        BigDecimal power=number(weights.get("power")), utilization=number(weights.get("utilization"));
        if(power==null || utilization==null || !weight(power) || !weight(utilization)
            || power.add(utilization).compareTo(BigDecimal.ONE)!=0)
            throw new IllegalArgumentException("objective.weights must contain power and utilization numbers from 0.0 to 1.0 whose sum is exactly 1.0");
        return Objective.weighted(power.doubleValue(),utilization.doubleValue());
    }
    private static boolean weight(BigDecimal value) {
        return value.compareTo(BigDecimal.ZERO)>=0 && value.compareTo(BigDecimal.ONE)<=0;
    }
    private static List<String> algorithms(Object value) {
        if(value==null) return DEFAULT_ALGORITHMS;
        if(!(value instanceof List<?> declared) || declared.isEmpty())
            throw new IllegalArgumentException("algorithms must be a non-empty array without duplicates, drawn from "+String.join(",",Algorithms.NAMES));
        var selected=new TreeSet<Integer>();
        for(var entry:declared) {
            int index=entry instanceof String text?Algorithms.NAMES.indexOf(text):-1;
            if(index<0 || !selected.add(index))
                throw new IllegalArgumentException("algorithms must be a non-empty array without duplicates, drawn from "+String.join(",",Algorithms.NAMES));
        }
        var ordered=new ArrayList<String>();
        for(int index:selected) ordered.add(Algorithms.NAMES.get(index));
        return List.copyOf(ordered);
    }
    private static boolean search(List<String> algorithms) { return algorithms.stream().anyMatch(name->Algorithms.named(name).searches()); }
    private static PlacementAlgorithm.Effort optimizer(Object value,List<String> algorithms) {
        if(!search(algorithms)) {
            if(value!=null) throw new IllegalArgumentException("optimizer is unused: no search algorithm is configured");
            return null;
        }
        if(!(value instanceof Map<?,?>)) throw new IllegalArgumentException("optimizer is required when a search algorithm is configured");
        @SuppressWarnings("unchecked") var document=unknown((Map<String,Object>)value,OPTIMIZER_KEYS,"optimizer");
        int population=Integer.MIN_VALUE, iterations=Integer.MIN_VALUE;
        Object rawPopulation=document.get("population");
        if(integer(rawPopulation,2,Integer.MAX_VALUE)) population=number(rawPopulation).intValueExact();
        if(population==Integer.MIN_VALUE || population%2!=0)
            throw new IllegalArgumentException("optimizer.population must be an even integer of at least 2");
        Object rawIterations=document.get("iterations");
        if(integer(rawIterations,1,Integer.MAX_VALUE)) iterations=number(rawIterations).intValueExact();
        if(iterations==Integer.MIN_VALUE)
            throw new IllegalArgumentException("optimizer.iterations must be an integer of at least 1");
        try {
            if(Math.addExact(population,Math.multiplyExact(3,Math.multiplyExact(population,iterations)))>Integer.MAX_VALUE)
                throw new IllegalArgumentException("evaluation budget must not exceed "+Integer.MAX_VALUE);
        } catch(ArithmeticException error) { throw new IllegalArgumentException("evaluation budget must not exceed "+Integer.MAX_VALUE,error); }
        return new PlacementAlgorithm.Effort(population,iterations);
    }
    private static List<GenerationSpec.HostClass> hostClasses(Object value) {
        if(!(value instanceof List<?> classes) || classes.size()>MAX_HOST_CLASSES)
            throw new IllegalArgumentException("hosts must be an array of at most "+MAX_HOST_CLASSES+" classes");
        var result=new ArrayList<GenerationSpec.HostClass>(); var places=new HashMap<String,String>();
        for(int index=0;index<classes.size();index++) {
            String path="hosts["+index+"]";
            if(!(classes.get(index) instanceof Map<?,?> raw))
                throw new IllegalArgumentException(path+".count must be an integer from 1 to "+MAX_HOSTS);
            @SuppressWarnings("unchecked") var declared=unknown((Map<String,Object>)raw,concat(HOST_KEYS,List.of("names")),path);
            int[] values=new int[HOST_KEYS.size()];
            for(int field=0;field<HOST_KEYS.size();field++) {
                String key=HOST_KEYS.get(field);
                int[] bounds=HOST_FIELDS.getOrDefault(key,new int[]{0,Integer.MAX_VALUE});
                int minimum=key.equals("max_w")?values[HOST_KEYS.indexOf("idle_w")]:bounds[0];
                if(!integer(declared.get(key),minimum,bounds[1]))
                    throw new IllegalArgumentException(path+"."+key+" must be an integer from "+minimum+" to "+bounds[1]);
                values[field]=number(declared.get(key)).intValueExact();
            }
            try { Math.multiplyExact((long)values[1],(long)values[2]); }
            catch(ArithmeticException error) {
                throw new IllegalArgumentException(path+".pes multiplied by mips_per_pe must not exceed "+Long.MAX_VALUE,error);
            }
            result.add(new GenerationSpec.HostClass(values[0],values[1],values[2],values[3],values[4],values[5],values[6],values[7],
                declared.get("names")==null?null:hostNames(declared.get("names"),values[0],path,places)));
        }
        for(int index=0;index<result.size();index++) if(!places.isEmpty() && result.get(index).names()==null)
            throw new IllegalArgumentException("hosts["+index+"].names is missing: either all hosts have a name, or none");
        return List.copyOf(result);
    }
    /** The user's own names of the hosts of one group, which no algorithm uses. {@code places} has the names so far. */
    private static List<String> hostNames(Object value,int count,String path,Map<String,String> places) {
        if(!(value instanceof List<?> names) || names.size()!=count)
            throw new IllegalArgumentException(path+".names must be a list with as many names as count: "+count);
        var result=new ArrayList<String>();
        for(var entry:names) {
            String place=path+".names["+result.size()+"]", name=string(entry);
            if(name==null || !name.matches(HOST_NAME)) throw new IllegalArgumentException(place+" must be a string matching "+HOST_NAME);
            String other=places.putIfAbsent(name,place);
            if(other!=null) throw new IllegalArgumentException(place+" is "+name+", and so is "+other+". Every host needs another name");
            result.add(name);
        }
        return result;
    }
    private static GenerationSpec.VmDemands demands(Object value,List<GenerationSpec.HostClass> hostClasses,int used) {
        if(!(value instanceof Map<?,?>))
            throw new IllegalArgumentException("vms.count must be an integer from 1 to "+MAX_VMS);
        @SuppressWarnings("unchecked") var declared=unknown((Map<String,Object>)value,
            List.copyOf(concat(List.of("count"),DEMANDS)),"vms");
        if(!integer(declared.get("count"),1,MAX_VMS))
            throw new IllegalArgumentException("vms.count must be an integer from 1 to "+MAX_VMS);
        var lists=new ArrayList<List<Long>>();
        for(String field:DEMANDS) {
            var resolved=values(declared.get(field),1,Integer.MAX_VALUE,"vms."+field,
                "vms."+field+" must be a non-empty non-decreasing integer list or a min/max integer range",
                "vms."+field+" must not declare more than "+MAX_DECLARED_VALUES+" values");
            if(field.equals("mips_per_pe")) for(long declaredValue:resolved) exact("vms",declaredValue,used,hostClasses);
            admissible("vms",field,resolved.getLast(),hostClasses);
            lists.add(resolved);
        }
        var pes=new ArrayList<Integer>(); for(long drawn:lists.get(0)) pes.add((int)drawn);
        return new GenerationSpec.VmDemands(number(declared.get("count")).intValueExact(),List.copyOf(pes),lists.get(1),
            lists.get(2),lists.get(3),lists.get(4));
    }
    /** The simulator advances in 0.125 s steps, so the speed that a VM uses must divide them exactly. {@code used} is its part of the promised speed in percent. */
    private static void exact(String path,long mips,int used,List<GenerationSpec.HostClass> hostClasses) {
        long step=speedStep(used);
        if(mips%step==0) return;
        if(used==100) throw new IllegalArgumentException(path+".mips_per_pe value "+mips+" must be a multiple of "
            +EXACT_EVENT_DIVISOR+": the 0.125 s event interval must stay exact");
        long fastest=0; for(var hostClass:hostClasses) fastest=Math.max(fastest,hostClass.mipsPerPe());
        String advice="";
        // The measured use stays if a host is fast enough for one of the speeds that fit it.
        for(int use=used;use<=100 && advice.isEmpty();use++) {
            long nearest=nearest(mips,speedStep(use),fastest);
            if(nearest>0) advice=". Use "+nearest+(use==used?"":" with a utilization of "+CpuSharing.text(use));
        }
        throw new IllegalArgumentException(path+".mips_per_pe value "+mips+" at utilization "+CpuSharing.text(used)+" must be a multiple of "+step
            +", like that of every other VM, so that the simulated times stay exact"+advice);
    }
    /** Both the speed and the used part of it are multiples of 8 if the speed is a multiple of this. */
    private static long speedStep(int used) {
        long whole=100*EXACT_EVENT_DIVISOR/gcd(100*EXACT_EVENT_DIVISOR,used);
        return whole/gcd(whole,EXACT_EVENT_DIVISOR)*EXACT_EVENT_DIVISOR;
    }
    private static long gcd(long a,long b) { return b==0?a:gcd(b,a%b); }
    /** The multiple of {@code step} next to {@code mips} that a host can offer, the lower one of two, or 0. */
    private static long nearest(long mips,long step,long fastest) {
        long lower=Math.min(mips,fastest)/step*step, upper=lower+step;
        return upper<=fastest && (lower==0 || upper-mips<mips-lower)?upper:lower;
    }
    private static void admissible(String path,String field,long demanded,List<GenerationSpec.HostClass> hostClasses) {
        long largest=0; for(var hostClass:hostClasses) largest=Math.max(largest,hostField(hostClass,field));
        if(demanded>largest)
            throw new IllegalArgumentException(path+"."+field+" value "+demanded+" exceeds every host class "+field+" ("+largest+")");
    }
    private static int bounded(Map<String,Object> declared,String path,String field,int minimum,int maximum) {
        if(!integer(declared.get(field),minimum,maximum))
            throw new IllegalArgumentException(path+"."+field+" must be an integer from "+minimum+" to "+maximum);
        return number(declared.get(field)).intValueExact();
    }
    /** The user's own VMs, in file order; {@code count} defaults to 1 and {@code label} is only recorded. */
    private static List<GenerationSpec.ListedVm> listed(List<?> entries,List<GenerationSpec.HostClass> hostClasses,int used) {
        var result=new ArrayList<GenerationSpec.ListedVm>(); long total=0;
        for(int index=0;index<entries.size();index++) {
            String path="vms["+index+"]";
            if(!(entries.get(index) instanceof Map<?,?> raw)) throw new IllegalArgumentException(path+" must be an object");
            var declared=unknown(raw,LISTED_KEYS,path);
            int count=declared.get("count")==null?1:bounded(declared,path,"count",1,MAX_VMS);
            String label=string(declared.get("label"));
            if(declared.get("label")!=null && (label==null || !label.matches(VM_LABEL)))
                throw new IllegalArgumentException(path+".label must be a string matching "+VM_LABEL);
            int[] values=new int[DEMANDS.size()];
            for(int field=0;field<values.length;field++) {
                values[field]=bounded(declared,path,DEMANDS.get(field),1,Integer.MAX_VALUE);
                if(DEMANDS.get(field).equals("mips_per_pe")) exact(path,values[field],used,hostClasses);
                admissible(path,DEMANDS.get(field),values[field],hostClasses);
            }
            int seconds=bounded(declared,path,"length_seconds",MIN_SECONDS,MAX_SECONDS);
            result.add(new GenerationSpec.ListedVm(count,label,values[0],values[1],values[2],values[3],values[4],seconds)); total+=count;
        }
        if(total>MAX_VMS) throw new IllegalArgumentException("total VM count must be from 1 to "+MAX_VMS);
        return result;
    }
    private static GenerationSpec.Workload workload(Object value) {
        if(!(value instanceof Map<?,?>))
            throw new IllegalArgumentException("workload.length_seconds must be a non-empty non-decreasing integer list or a min/max integer range from "+MIN_SECONDS+" to "+MAX_SECONDS);
        @SuppressWarnings("unchecked") var declared=unknown((Map<String,Object>)value,WORKLOAD_KEYS,"workload");
        var message="workload.length_seconds must be a non-empty non-decreasing integer list or a min/max integer range from "+MIN_SECONDS+" to "+MAX_SECONDS;
        var seconds=new ArrayList<Integer>();
        for(long drawn:values(declared.get("length_seconds"),MIN_SECONDS,MAX_SECONDS,"workload.length_seconds",message,message))
            seconds.add((int)drawn);
        return new GenerationSpec.Workload(List.copyOf(seconds));
    }
    /** The ratio in percent. The limit keeps out what nobody runs; {@link CpuSharing} keeps the real need within the host. */
    private static int overcommit(Object value) {
        if(value==null) return 100;
        if(!(value instanceof Map<?,?> declared)) throw new IllegalArgumentException("overcommit must be an object with cpu");
        int percent=percent(unknown(declared,List.of("cpu"),"overcommit").get("cpu"),100,100*CpuSharing.MAX_OVERCOMMIT);
        if(percent<0) throw new IllegalArgumentException("overcommit.cpu must be a number from 1 to "+CpuSharing.MAX_OVERCOMMIT+" with at most 2 decimals");
        return percent;
    }
    /** A number with at most two decimals as whole percent, or -1 if it is anything else. */
    private static int percent(Object value,int minimum,int maximum) {
        BigDecimal declared=number(value);
        if(declared==null || declared.signum()<=0 || declared.compareTo(BigDecimal.valueOf(maximum,2))>0) return -1;
        var percent=declared.movePointRight(2);
        return integer(percent,minimum,maximum)?percent.intValueExact():-1;
    }
    /** The part of its CPU that every VM uses, in percent. */
    private static int utilization(Map<String,Object> declared) {
        int percent=percent(declared.get("utilization"),1,100);
        if(percent<0) throw new IllegalArgumentException("workload.utilization must be a number from 0.01 to 1 with at most 2 decimals: the part of its CPU that every VM uses all the time");
        if(!equalsNumber(declared.get("release_seconds"),0))
            throw new IllegalArgumentException("workload.release_seconds must be 0.0: a single simultaneous release is the only simulated model");
        return percent;
    }
    private static boolean equalsNumber(Object value,long expected) {
        return value instanceof BigDecimal declared && declared.compareTo(BigDecimal.valueOf(expected))==0;
    }
    /** Ascending resolved list: an explicit list keeps its weights, a min/max range expands to [min..max]. */
    private static List<Long> values(Object value,int minimum,int maximum,String path,String message,String countMessage) {
        List<Long> resolved=new ArrayList<>();
        if(value instanceof List<?> declared) {
            if(declared.isEmpty()) throw new IllegalArgumentException(message);
            long previous=minimum-1L;
            for(var entry:declared) {
                BigDecimal number=number(entry);
                if(number==null || !integral(number) || !fits(number,minimum,maximum) || number.longValueExact()<previous)
                    throw new IllegalArgumentException(message);
                previous=number.longValueExact(); resolved.add(previous);
            }
        } else if(value instanceof Map<?,?> declared) {
            unknown(cast(declared),List.of("min","max"),path);
            BigDecimal min=number(declared.get("min")), max=number(declared.get("max"));
            if(min==null || max==null || !integral(min) || !integral(max) || !fits(min,minimum,maximum) || !fits(max,minimum,maximum)
                || min.longValueExact()>max.longValueExact())
                throw new IllegalArgumentException(message);
            // Count before expanding: a bounded range must never allocate before its own cap is checked.
            if(max.subtract(min).longValueExact()+1>MAX_DECLARED_VALUES) throw new IllegalArgumentException(countMessage);
            for(long number=min.longValueExact();number<=max.longValueExact();number++) resolved.add(number);
        } else throw new IllegalArgumentException(message);
        if(resolved.size()>MAX_DECLARED_VALUES) throw new IllegalArgumentException(countMessage);
        return List.copyOf(resolved);
    }
    private static long hostField(GenerationSpec.HostClass hostClass,String field) {
        return switch(field) {
            case "pes" -> hostClass.pes(); case "mips_per_pe" -> hostClass.mipsPerPe(); case "ram_mib" -> hostClass.ramMiB();
            case "bw_mbps" -> hostClass.bwMbps(); default -> hostClass.storageMiB();
        };
    }
    private static String canonical(String name,long masterSeed,int replications,List<String> algorithms,PlacementAlgorithm.Effort optimizer,
                                    Objective objective,long powerMaxWSum,GenerationSpec spec,String placement) {
        var document=new LinkedHashMap<String,Object>();
        document.put("config_version",CONFIG_VERSION); document.put("name",name); document.put("master_seed",masterSeed);
        document.put("replications",replications); document.put("algorithms",algorithms);
        if(placement!=null) document.put("placement",Map.of("file",placement));
        var objectiveRecord=new LinkedHashMap<String,Object>();
        objectiveRecord.put("kind",objective.kindName()); objectiveRecord.put("version",OBJECTIVE_VERSION);
        var weights=new LinkedHashMap<String,Object>();
        weights.put("power",objective.powerWeight()); weights.put("utilization",objective.utilizationWeight());
        objectiveRecord.put("weights",weights);
        var normalization=new LinkedHashMap<String,Object>();
        normalization.put("power",Objective.POWER_NORMALIZATION); normalization.put("power_max_w_sum",powerMaxWSum);
        normalization.put("utilization",Objective.UTILIZATION_NORMALIZATION);
        objectiveRecord.put("normalization",normalization);
        document.put("objective",objectiveRecord); document.put("unused_hosts",objective.unusedHostsIdle()?"idle":"off");
        if(optimizer!=null) {
            var record=new LinkedHashMap<String,Object>(); record.put("population",optimizer.population()); record.put("iterations",optimizer.iterations());
            document.put("optimizer",record);
        }
        var hosts=new ArrayList<Map<String,Object>>();
        for(var hostClass:spec.hostClasses()) {
            var record=new LinkedHashMap<String,Object>();
            record.put("count",hostClass.count()); record.put("pes",hostClass.pes()); record.put("mips_per_pe",hostClass.mipsPerPe());
            record.put("ram_mib",hostClass.ramMiB()); record.put("bw_mbps",hostClass.bwMbps()); record.put("storage_mib",hostClass.storageMiB());
            record.put("idle_w",hostClass.idleW()); record.put("max_w",hostClass.maxW());
            if(hostClass.names()!=null) record.put("names",hostClass.names());
            hosts.add(record);
        }
        document.put("hosts",hosts); var cpu=spec.cpu();
        if(cpu!=null && cpu.overcommitPercent()>100) document.put("overcommit",Map.of("cpu",cpu.overcommit()));
        var length=new LinkedHashMap<String,Object>(); var vms=spec.vms();
        if(vms!=null) {
            var demands=new LinkedHashMap<String,Object>();
            demands.put("count",vms.count()); demands.put("pes",vms.pes()); demands.put("mips_per_pe",vms.mipsPerPe());
            demands.put("ram_mib",vms.ramMiB()); demands.put("bw_mbps",vms.bwMbps()); demands.put("storage_mib",vms.storageMiB());
            document.put("vms",demands);
            length.put("length_seconds",spec.workload().lengthSeconds());
        } else {
            var entries=new ArrayList<Map<String,Object>>();
            for(var vm:spec.listed()) {
                var record=new LinkedHashMap<String,Object>(); record.put("count",vm.count());
                if(vm.label()!=null) record.put("label",vm.label());
                record.put("pes",vm.pes()); record.put("mips_per_pe",vm.mipsPerPe()); record.put("ram_mib",vm.ramMiB());
                record.put("bw_mbps",vm.bwMbps()); record.put("storage_mib",vm.storageMiB()); record.put("length_seconds",vm.lengthSeconds());
                entries.add(record);
            }
            document.put("vms",entries);
        }
        length.put("utilization",cpu==null?1.0:cpu.utilization()); length.put("release_seconds",0.0);
        document.put("workload",length);
        return new com.google.gson.GsonBuilder().serializeNulls().setPrettyPrinting().create().toJson(document)+"\n";
    }

    @Override public String phase() { return PHASE; }
    @Override public String scenarioName() { return name; }
    @Override public Objective objective() { return objective; }
    @Override public Integer searchPopulation() { return optimizer==null?null:optimizer.population(); }
    @Override public Integer searchIterations() { return optimizer==null?null:optimizer.iterations(); }
    @Override public PlacementPlan given() { return placement==null?null:placement.plan(); }
    @Override public boolean recordsNoPlacement() { return true; }
    /** Definition and evaluation budget of every configured competitor, in canonical order. */
    public Map<String,Object> algorithmDefinitions() {
        var definitions=new LinkedHashMap<String,Object>();
        for(String algorithm:algorithms) {
            var entry=Algorithms.named(algorithm); var record=new LinkedHashMap<String,Object>();
            record.put("method",entry.method()); record.put("start",entry.start()); record.put("repair",entry.repair());
            record.put("evaluations_per_case",entry.searches()?evaluationBudget():1);
            definitions.put(algorithm,record);
        }
        return definitions;
    }
    public Integer population() { return searchPopulation(); }
    public Integer iterations() { return searchIterations(); }
    /** Null without overcommit and with full CPU use. */
    public CpuSharing cpu() { return generationSpec.cpu(); }
    public int schemaVersion() { return cpu()==null?SCHEMA_VERSION:SHARED_CPU_SCHEMA_VERSION; }
    public String modelLimits() { return cpu()==null?MODEL_LIMITS:SHARED_MODEL_LIMITS; }
    public int vmCount() { return generationSpec.vmCount(); }
    public int hostClassCount() { return generationSpec.hostClasses().size(); }
    public int hostCount() {
        int total=0; for(var hostClass:generationSpec.hostClasses()) total=Math.addExact(total,hostClass.count());
        return total;
    }
    public int evaluationBudget() {
        return optimizer==null?0:Math.addExact(optimizer.population(),Math.multiplyExact(3,Math.multiplyExact(optimizer.population(),optimizer.iterations())));
    }
    public int expectedCases() { return Math.multiplyExact(replications,algorithms.size()); }
    public int expectedEvaluations() {
        int search=0, baseline=0;
        for(String algorithm:algorithms) if(this.search(algorithm)) search++; else baseline++;
        return Math.addExact(Math.multiplyExact(replications,Math.multiplyExact(search,evaluationBudget())),Math.multiplyExact(replications,baseline));
    }
    // Records cannot hold mutable state; memoize into a static map keyed by the immutable record value.
    private static final Map<ScenarioConfig,List<Feasibility.Result>> CLASSIFICATIONS=new WeakHashMap<>();
    /** Per-replication classification; deterministic RNG-only generation, no simulation, computed once per config. */
    public List<Feasibility.Result> feasibility() {
        var computed=CLASSIFICATIONS.get(this);
        if(computed==null) {
            computed=new ArrayList<Feasibility.Result>();
            for(int replication=0;replication<replications;replication++)
                computed.add(Feasibility.classify(ScenarioGenerator.configuredInputs(masterSeed,PHASE,name,replication,generationSpec),replication));
            CLASSIFICATIONS.put(this,computed);
        }
        return computed;
    }
    @Override public ScenarioSpec specFor(Profile.CaseKey key) {
        var feasibility=feasibility().get(key.replication());
        if(feasibility.kind().equals("INFEASIBLE_PROVED")) throw new ScenarioInfeasible(feasibility.reason());
        var spec=ScenarioGenerator.generateConfigured(masterSeed,PHASE,name,key.replication(),generationSpec);
        return new ScenarioSpec(spec.inputs(),spec.referenceSeconds(),objective.unusedHostsIdle());
    }
    @Override public SortedMap<String,String> effective() {
        var map=new TreeMap<String,String>();
        map.put("profile","scenario"); map.put("experiment.kind","static_scenario"); map.put("scenario.schema.version",Integer.toString(schemaVersion()));
        map.put("experiment.phase",PHASE); map.put("config.name",name); map.put("config.sha256",configSha256);
        map.put("master.seed",Long.toString(masterSeed)); map.put("replication.count",Integer.toString(replications));
        map.put("algorithms",String.join(",",algorithms)); map.put("objective.kind",objective.kindName());
        map.put("objective.version",Integer.toString(OBJECTIVE_VERSION));
        map.put("objective.weights.power",Double.toString(objective.powerWeight()));
        map.put("objective.weights.utilization",Double.toString(objective.utilizationWeight()));
        map.put("objective.normalization.power",Objective.POWER_NORMALIZATION);
        map.put("objective.normalization.power_max_w_sum",Long.toString(powerMaxWSum));
        map.put("objective.normalization.utilization",Objective.UTILIZATION_NORMALIZATION);
        map.put("objective.sla.model",Objective.SLA_MODEL); map.put("power.unused_hosts",objective.unusedHostsIdle()?"idle":"off");
        map.put("vm.count",Integer.toString(vmCount()));
        map.put("host.count",Integer.toString(hostCount())); map.put("host.classes",Integer.toString(hostClassCount()));
        map.put("expected.cases",Integer.toString(expectedCases())); map.put("expected.evaluations",Integer.toString(expectedEvaluations()));
        map.put("utilization.model",cpu()==null?"constant_full":"constant");
        map.put("utilization.value",cpu()==null?"1.0":Double.toString(cpu().utilization()));
        if(cpu()!=null) map.put("overcommit.cpu",Double.toString(cpu().overcommit()));
        map.put("workload.length.seconds",generationSpec.shortestSeconds()+","+generationSpec.longestSeconds());
        if(optimizer!=null) {
            map.put("evaluation.budget",Integer.toString(evaluationBudget()));
            map.put("optimizer.population",Integer.toString(optimizer.population()));
            map.put("optimizer.iterations",Integer.toString(optimizer.iterations()));
        }
        return Collections.unmodifiableSortedMap(map);
    }

    private static List<String> concat(List<String> first,List<String> second) {
        var all=new ArrayList<>(first); all.addAll(second); return all;
    }
}
