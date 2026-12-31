package org.puneet.cloudsimplus.hiippo.dynamic;

import com.google.gson.GsonBuilder;
import org.puneet.cloudsimplus.hiippo.placement.Search;
import org.puneet.cloudsimplus.hiippo.runtime.ScenarioConfig;
import org.puneet.cloudsimplus.hiippo.runtime.StrictJson;
import java.io.IOException;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.nio.file.*;
import java.util.*;
import static org.puneet.cloudsimplus.hiippo.runtime.StrictJson.*;

/**
 * A checked dynamic configuration, as docs/dynamic-format.md defines it. {@code suppliedTrace} is null when traces are
 * generated, and {@code generator} is null when one is supplied. Without a re-planner the four planning values
 * are 0, and without a search {@code population} and {@code iterations} are 0.
 */
public record DynamicConfig(String name,long masterSeed,int replications,long horizonMs,boolean unusedHostsIdle,
                            ArrivalRule arrivalRule,long maxWaitMs,List<String> replanners,long replanEveryMs,
                            int maxMovesPerRound,long movePriceJPerGiB,int slowdownPercent,int population,int iterations,List<HostClass> hosts,
                            Trace suppliedTrace,Trace.Generator generator,byte[] request,String sha256,String resolvedJson) {
    static final int MAX_HOSTS=1000, MAX_HOST_MIPS=1000000, MAX_ROUNDS=10000;
    static final List<String> REPLANNERS=List.of("None","Drain","HO","GA","RandomSearch","RuleStartHO");
    private static final List<String> PLANNING=List.of("replan_every_ms","max_moves_per_round","move_price_j_per_gib","migration_slowdown_percent");
    private static final List<String> TOP=List.of("config_version","name","master_seed","replications","horizon_ms","unused_hosts","arrival_rule",
        "max_wait_ms","replanners","replan_every_ms","max_moves_per_round","move_price_j_per_gib","migration_slowdown_percent","optimizer","hosts","trace","generate");
    private static final List<String> BOOT=List.of("boot_ms","boot_w");
    private static final List<String> HOST=List.of("count","pes","mips_per_pe","ram_mib","bw_mbps","storage_mib","idle_w","max_w","migration_mib_per_s","boot_ms","boot_w");
    private static final List<String> SIZES=List.of("pes","mips_per_pe","ram_mib","bw_mbps","storage_mib");
    private static final List<String> GENERATE=List.of("vms","gap_ms","run_ms","pes","mips_per_pe","ram_mib","bw_mbps","storage_mib");

    /** Reads and checks the configuration and every trace, so that a bad trace row stops the run before it starts. */
    public static DynamicConfig load(Path file) throws IOException {
        byte[] bytes;
        try { bytes=Files.readAllBytes(file); }
        catch(IOException error) { throw new IOException("config file is missing or unreadable: "+file,error); }
        var config=resolve(bytes,file.toAbsolutePath().getParent());
        if(config.generator!=null) for(int replication=0;replication<config.replications;replication++) config.trace(replication);
        return config;
    }
    int hostCount() { return hosts.stream().mapToInt(HostClass::count).sum(); }
    int expectedCases() { return replications*replanners.size(); }
    /** Generated traces are made again when needed, so that memory does not grow with the replications. */
    Trace trace(int replication) {
        return suppliedTrace!=null?suppliedTrace:Trace.generate(generator,masterSeed,name,replication,horizonMs,hosts);
    }

    private static DynamicConfig resolve(byte[] bytes,Path folder) throws IOException {
        var given=parse(bytes);
        if(given.containsKey("overcommit")) throw new IllegalArgumentException("overcommit is only possible in a scenario: in a dynamic experiment every VM uses all of its CPU");
        if(given.get("placement") instanceof Map<?,?> placement && placement.containsKey("cpu_overload"))
            throw new IllegalArgumentException("placement.cpu_overload is only possible in a scenario: in a dynamic experiment Lattora chooses every host and never overloads one");
        var document=unknown(given,TOP,"");
        document.values().removeIf(Objects::isNull);
        var resolved=new LinkedHashMap<String,Object>();
        resolved.put("config_version",whole(document,"","config_version",1,1));
        String name=string(document.get("name"));
        if(name==null || !name.matches(ScenarioConfig.CONFIG_NAME)) throw new IllegalArgumentException("name must be a string matching "+ScenarioConfig.CONFIG_NAME);
        resolved.put("name",name);
        long seed=whole(document,"","master_seed",Long.MIN_VALUE,Long.MAX_VALUE); resolved.put("master_seed",seed);
        boolean supplied=document.containsKey("trace");
        if(supplied==document.containsKey("generate")) throw new IllegalArgumentException("exactly one of trace and generate is required");
        int replications=(int)whole(document,"","replications",1,1000); resolved.put("replications",replications);
        if(supplied && replications!=1) throw new IllegalArgumentException("replications must be 1 with trace");
        long horizon=whole(document,"","horizon_ms",1,Trace.MAX_MS); resolved.put("horizon_ms",horizon);
        String unused=choice(document,"unused_hosts",List.of("off","idle")); resolved.put("unused_hosts",unused);
        String rule=choice(document,"arrival_rule",Arrays.stream(ArrivalRule.values()).map(Enum::name).toList()); resolved.put("arrival_rule",rule);
        long maxWait=whole(document,"","max_wait_ms",0,Trace.MAX_MS); resolved.put("max_wait_ms",maxWait);
        var replanners=replanners(document.get("replanners")); resolved.put("replanners",replanners);
        long every=0, price=0; int maxMoves=0, slowdown=0;
        if(replanners.size()==1) {
            for(String key:PLANNING) if(document.containsKey(key)) throw new IllegalArgumentException(key+" is unused: replanners has only None");
        } else {
            every=whole(document,"","replan_every_ms",1000,86400000); resolved.put("replan_every_ms",every);
            if((horizon-1)/every>MAX_ROUNDS) throw new IllegalArgumentException("replan_every_ms must give at most "+MAX_ROUNDS+" rounds before horizon_ms");
            maxMoves=(int)whole(document,"","max_moves_per_round",1,1000); resolved.put("max_moves_per_round",maxMoves);
            price=whole(document,"","move_price_j_per_gib",0,1000000000); resolved.put("move_price_j_per_gib",price);
            document.putIfAbsent("migration_slowdown_percent",BigDecimal.TEN);
            slowdown=(int)whole(document,"","migration_slowdown_percent",0,90); resolved.put("migration_slowdown_percent",slowdown);
        }
        int population=0, iterations=0; long searches=replanners.stream().filter(Search::searches).count();
        if(searches==0) {
            if(document.containsKey("optimizer")) throw new IllegalArgumentException("optimizer is unused: replanners has no HO, GA, RandomSearch or RuleStartHO");
        } else {
            var optimizer=object(document.get("optimizer"),List.of("population","iterations"),"optimizer");
            population=(int)whole(optimizer,"optimizer","population",2,Integer.MAX_VALUE);
            if(population%2!=0) throw new IllegalArgumentException("optimizer.population must be an even integer of at least 2");
            iterations=(int)whole(optimizer,"optimizer","iterations",1,Integer.MAX_VALUE);
            // The product can pass 64 bits. One search must fit even if the run has no round.
            var perRound=BigInteger.valueOf(3L*population).multiply(BigInteger.valueOf(iterations)).add(BigInteger.valueOf(population));
            if(perRound.multiply(BigInteger.valueOf(Math.max(1,replications*searches*((horizon-1)/every)))).compareTo(BigInteger.valueOf(Integer.MAX_VALUE))>0)
                throw new IllegalArgumentException("optimizer must give at most "+Integer.MAX_VALUE+" evaluations in one search and over all replications, search planners and rounds");
            var record=new LinkedHashMap<String,Object>(); record.put("population",(long)population); record.put("iterations",(long)iterations); resolved.put("optimizer",record);
        }
        var hosts=hosts(document.get("hosts"),unused.equals("idle"),resolved);
        Trace trace=null; Trace.Generator generator=null;
        if(supplied) trace=supplied(document.get("trace"),folder,horizon,hosts,resolved); else generator=generator(document.get("generate"),resolved);
        return new DynamicConfig(name,seed,replications,horizon,unused.equals("idle"),ArrivalRule.valueOf(rule),maxWait,replanners,every,maxMoves,
            price,slowdown,population,iterations,hosts,trace,generator,bytes,StrictJson.sha256(bytes),new GsonBuilder().setPrettyPrinting().create().toJson(resolved)+"\n");
    }
    private static List<String> replanners(Object value) {
        var error=new IllegalArgumentException("replanners must be a non-empty list without duplicates from "+String.join(",",REPLANNERS)+" and must contain None");
        if(!(value instanceof List<?> names) || new HashSet<>(names).size()!=names.size() 
            || !names.stream().allMatch(name->name instanceof String text && REPLANNERS.contains(text)) || !names.contains("None")) throw error;
        return REPLANNERS.stream().filter(names::contains).toList();
    }
    private static List<HostClass> hosts(Object value,boolean idle,Map<String,Object> resolved) {
        if(!(value instanceof List<?> classes) || classes.isEmpty() || classes.size()>ScenarioConfig.MAX_HOST_CLASSES)
            throw new IllegalArgumentException("hosts must be a list of 1 to "+ScenarioConfig.MAX_HOST_CLASSES+" classes");
        var result=new ArrayList<HostClass>(); var records=new ArrayList<Map<String,Object>>(); int total=0;
        for(int index=0;index<classes.size();index++) {
            String path="hosts["+index+"]";
            var declared=object(classes.get(index),HOST,path); var record=new LinkedHashMap<String,Object>();
            for(String key:HOST) {
                if(idle && BOOT.contains(key)) {
                    if(declared.containsKey(key)) throw new IllegalArgumentException(path+"."+key+" is unused: unused_hosts is idle");
                    continue;
                }
                long minimum=switch(key) { case "max_w" -> (long)record.get("idle_w"); case "boot_ms","boot_w" -> 0; default -> 1; };
                long maximum=switch(key) {
                    case "count" -> MAX_HOSTS; case "idle_w","max_w","boot_w" -> 10000; case "migration_mib_per_s" -> 1000000;
                    case "boot_ms" -> 86400000; default -> Integer.MAX_VALUE;
                };
                record.put(key,whole(declared,path,key,minimum,maximum));
            }
            var values=record.values().stream().mapToLong(number->(long)number).toArray();
            var type=new HostClass((int)values[0],(int)values[1],(int)values[2],(int)values[3],(int)values[4],(int)values[5],(int)values[6],
                (int)values[7],(int)values[8],idle?0:values[9],idle?0:(int)values[10]);
            if(type.mips()>MAX_HOST_MIPS) throw new IllegalArgumentException(path+".pes multiplied by mips_per_pe must be at most "+MAX_HOST_MIPS);
            total+=type.count(); result.add(type); records.add(record);
        }
        if(total>MAX_HOSTS) throw new IllegalArgumentException("hosts must have at most "+MAX_HOSTS+" hosts in total");
        resolved.put("hosts",records);
        return List.copyOf(result);
    }
    private static Trace supplied(Object value,Path folder,long horizon,List<HostClass> hosts,Map<String,Object> resolved) throws IOException {
        String file=string(object(value,List.of("file"),"trace").get("file"));
        if(file==null || file.isEmpty()) throw new IllegalArgumentException("trace.file must be the name of a file");
        resolved.put("trace",Map.of("file",file));
        byte[] bytes;
        try(var input=Files.newInputStream(folder.resolve(file))) { bytes=input.readNBytes(Trace.MAX_BYTES+1); }
        catch(IOException error) { throw new IOException("trace.file is missing or unreadable: "+file,error); }
        return Trace.read(bytes,horizon,hosts);
    }
    private static Trace.Generator generator(Object value,Map<String,Object> resolved) {
        var declared=object(value,GENERATE,"generate"); var record=new LinkedHashMap<String,Object>();
        int vms=(int)whole(declared,"generate","vms",1,Trace.MAX_VMS); record.put("vms",(long)vms);
        var gap=drawn(declared,"gap_ms",0,Trace.MAX_MS,record); var run=drawn(declared,"run_ms",1,Trace.MAX_MS,record);
        var sizes=new ArrayList<Trace.Choice>();
        for(String key:SIZES) sizes.add(drawn(declared,key,1,Integer.MAX_VALUE,record));
        resolved.put("generate",record);
        return new Trace.Generator(vms,gap,run,List.copyOf(sizes));
    }
    private static Trace.Choice drawn(Map<String,Object> declared,String key,long minimum,long maximum,Map<String,Object> record) {
        String path="generate."+key;
        if(declared.get(key) instanceof List<?> list) {
            if(list.isEmpty() || list.size()>ScenarioConfig.MAX_DECLARED_VALUES)
                throw new IllegalArgumentException(path+" must have 1 to "+ScenarioConfig.MAX_DECLARED_VALUES+" values");
            var values=new ArrayList<Long>();
            for(var entry:list) values.add(whole(entry,path+"["+values.size()+"]",minimum,maximum));
            record.put(key,values);
            return new Trace.Choice(List.copyOf(values),0,0);
        }
        if(!(declared.get(key) instanceof Map<?,?>)) throw new IllegalArgumentException(path+" must be a list of values or an object with min and max");
        var range=object(declared.get(key),List.of("min","max"),path);
        long min=whole(range,path,"min",minimum,maximum), max=whole(range,path,"max",min,maximum);
        if(max-min+1>Integer.MAX_VALUE) throw new IllegalArgumentException(path+" must not span more than "+Integer.MAX_VALUE+" values");
        var bounds=new LinkedHashMap<String,Object>(); bounds.put("min",min); bounds.put("max",max); record.put(key,bounds);
        return new Trace.Choice(null,min,max);
    }
    /** An object with only allowed keys. A key set to null counts as missing. */
    private static Map<String,Object> object(Object value,List<String> allowed,String path) {
        if(!(value instanceof Map<?,?> declared)) throw new IllegalArgumentException(path+" must be an object");
        var object=unknown(declared,allowed,path); object.values().removeIf(Objects::isNull); return object;
    }
    private static String choice(Map<String,Object> document,String key,List<String> allowed) {
        if(!(document.get(key) instanceof String text) || !allowed.contains(text)) throw new IllegalArgumentException(key+" must be one of "+String.join(",",allowed));
        return text;
    }
    private static long whole(Map<String,Object> declared,String path,String key,long minimum,long maximum) {
        return whole(declared.get(key),path.isEmpty()?key:path+"."+key,minimum,maximum);
    }
    private static long whole(Object value,String path,long minimum,long maximum) {
        if(!integer(value,minimum,maximum)) throw new IllegalArgumentException(path+" must be an integer from "+minimum+" to "+maximum);
        return number(value).longValueExact();
    }
}
