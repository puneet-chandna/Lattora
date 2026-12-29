package org.puneet.cloudsimplus.hiippo.dynamic;

import com.google.gson.*;
import org.puneet.cloudsimplus.hiippo.runtime.RunOutput;
import java.io.*;
import java.math.BigInteger;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;

/** One create-new run directory. Rows are written while the run proceeds, and only a finished run becomes COMPLETE. */
final class DynamicOutput implements AutoCloseable {
    private static final Gson JSON=new GsonBuilder().serializeNulls().setPrettyPrinting().create();
    static final String CASES="replication,replanner,trace_sha256,rounds,evaluations,moves_planned,moves_done,moves_rejected,moves_aborted,moves_dropped,moves_cut,ram_moved_mib,boots,finished,rejected,unfinished,violations,undecided,energy_idle_mj,energy_cpu_mj,energy_boot_mj,energy_mj,work_done_mips_ms,work_total_mips_ms";
    static final String HOSTS="replication,replanner,host_id,on_ms,booting_ms,busy_percent_mips_ms,boots,energy_idle_mj,energy_cpu_mj,energy_boot_mj";
    static final String VMS="replication,replanner,vm_id,status,first_host,last_host,placed_ms,start_ms,end_ms,moves_done,remaining_percent_ms,sla";
    static final String ROUNDS="replication,replanner,round,time_ms,evaluations,score_stay_mj,score_plan_mj,moves_planned";
    static final String MOVES="replication,replanner,round,plan_order,vm_id,source,target,planned_ms,start_ms,end_ms,result";
    static final String DECISIONS="replication,replanner,round,wall_ns";
    private static final String MODEL_LIMITS="VMs use all of their reserved CPU while they run. No CPU overcommit, no demand that changes over time, "
        +"no network topology, no shared storage limits and no failures are simulated. Re-planners know neither future arrivals nor how long a VM will still run. Memory is copied once per move, and a planning decision takes no simulated time.";
    private static final String EVIDENCE_LIMIT="Results are descriptive and hold for these traces, hosts and settings only. "
        +"Power is a straight line from idle to maximum and is not calibrated against measured hardware. "
        +"HO, GA, RandomSearch and RuleStartHO depend on their seed and need not find the best plan.";

    private final DynamicConfig config;
    private final Path directory;
    private final Map<String,Object> manifest=new LinkedHashMap<>();
    private final Map<String,String> hashes=new TreeMap<>();
    /** By path below the run directory. */
    private final Map<String,Writer> writers=new LinkedHashMap<>();
    private Writer cases, hosts, vms, rounds, moves, decisions;
    private Trace trace;
    private int replication, completed;
    private String replanner;
    private long nowMs, lastProgress;

    private DynamicOutput(DynamicConfig config,Path directory) { this.config=config; this.directory=directory; }

    static DynamicOutput create(DynamicConfig config,Path outputRoot) throws Exception {
        Files.createDirectories(outputRoot);
        var output=new DynamicOutput(config,Files.createDirectory(outputRoot.resolve("dynamic-"+UUID.randomUUID())));
        try { output.open(); return output; }
        catch(Exception error) {
            try { output.fail(error); } catch(Exception diagnostic) { error.addSuppressed(diagnostic); }
            try { output.close(); } catch(Exception diagnostic) { error.addSuppressed(diagnostic); }
            throw error;
        }
    }
    private void open() throws Exception {
        var m=manifest;
        m.put("experiment_kind","dynamic"); m.put("dynamic_schema_version",1); m.put("protocol","dynamic_v1");
        m.put("run_id",directory.getFileName().toString()); m.put("config_name",config.name()); m.put("config_sha256",config.sha256());
        m.put("master_seed",config.masterSeed()); m.put("resolved_config",JsonParser.parseString(config.resolvedJson()));
        m.put("state","RUNNING"); m.put("error",null); m.put("started_at",Instant.now().toString()); m.put("finished_at",null);
        m.put("expected_cases",config.expectedCases()); m.put("completed_cases",0);
        m.put("model_limits",MODEL_LIMITS); m.put("evidence_limit",EVIDENCE_LIMIT);
        // Cases run one after another.
        m.putAll(RunOutput.provenance(1)); m.put("files",hashes);
        for(String folder:List.of("config","traces","raw","timing")) Files.createDirectory(directory.resolve(folder));
        file("config/requested.json",config.request()); file("config/resolved.json",config.resolvedJson().getBytes(java.nio.charset.StandardCharsets.UTF_8));
        cases=writer("raw/cases.csv",CASES); hosts=writer("raw/hosts.csv",HOSTS); vms=writer("raw/vms.csv",VMS);
        rounds=writer("raw/rounds.csv",ROUNDS); moves=writer("raw/moves.csv",MOVES); decisions=writer("timing/decisions.csv",DECISIONS);
        publish();
    }
    Path directory() { return directory; }
    private void file(String path,byte[] bytes) throws IOException {
        Files.write(directory.resolve(path),bytes,StandardOpenOption.CREATE_NEW); hash(path);
    }
    private Writer writer(String path,String header) throws IOException {
        var writer=Files.newBufferedWriter(directory.resolve(path),StandardOpenOption.CREATE_NEW);
        writers.put(path,writer); writer.write(header+"\n"); return writer;
    }
    private void hash(String path) throws IOException { hashes.put(path,RunOutput.sha256(directory.resolve(path))); }

    void trace(int replication,Trace trace) throws IOException {
        this.replication=replication; this.trace=trace; file("traces/replication-"+replication+".csv",trace.bytes());
    }
    void begin(String replanner) throws IOException { this.replanner=replanner; nowMs=0; publish(); }
    /** Called at every instant; writes at most once per second. */
    void progress(long now) throws IOException {
        nowMs=now;
        if(System.nanoTime()-lastProgress>=1_000_000_000L) publishProgress();
    }
    void round(int round,long now,Replanner.Plan plan,long nanos) throws IOException {
        row(rounds,round,now,plan.evaluations(),plan.scoreStay(),plan.scorePlan(),plan.steps().size());
        row(decisions,round,nanos);
    }
    void move(Move move,long now,Move.Result result) throws IOException {
        row(moves,move.round,move.order,move.vm.vm.id(),move.source.id,move.target.id,move.plannedMs,time(move.startMs),now,result);
    }
    void finish(DynamicEngine engine) throws IOException {
        long idle=0, cpu=0, boot=0, boots=0;
        for(var host:engine.hosts()) {
            row(hosts,host.id,host.onMs(),host.bootingMs(),host.busyPercentMipsMs(),host.boots(),host.idleEnergyMj(),host.cpuEnergyMj(),host.bootEnergyMj());
            idle+=host.idleEnergyMj(); cpu+=host.cpuEnergyMj(); boot+=host.bootEnergyMj(); boots+=host.boots();
        }
        int finished=0, rejected=0, violations=0, undecided=0; var done=BigInteger.ZERO; var total=BigInteger.ZERO;
        for(var state:engine.vms()) {
            boolean isFinished=state.status==VmState.Status.FINISHED, isRejected=state.status==VmState.Status.REJECTED;
            String sla=state.sla(config.horizonMs());
            row(vms,state.vm.id(),isFinished||isRejected?state.status:"UNFINISHED",state.firstHost==null?null:state.firstHost.id,state.host==null?null:state.host.id,
                time(state.placedMs),time(state.startMs),time(state.endMs),state.movesDone,state.remaining(),sla);
            if(isFinished) finished++;
            if(isRejected) rejected++;
            if(sla.equals("VIOLATION")) violations++;
            if(sla.equals("UNDECIDED")) undecided++;
            var mips=BigInteger.valueOf(state.vm.mips());
            done=done.add(mips.multiply(BigInteger.valueOf(100*state.vm.runMs()-state.remaining())));
            total=total.add(mips.multiply(BigInteger.valueOf(state.vm.runMs())));
        }
        row(cases,trace.sha256(),engine.rounds(),engine.evaluations(),engine.movesPlanned(),engine.moves(Move.Result.DONE),engine.moves(Move.Result.REJECTED),
            engine.moves(Move.Result.ABORTED),engine.moves(Move.Result.DROPPED),engine.moves(Move.Result.CUT),engine.ramMovedMiB(),boots,
            finished,rejected,engine.vms().size()-finished-rejected,violations,undecided,idle,cpu,boot,idle+cpu+boot,done.divide(BigInteger.valueOf(100)),total);
        flush(); completed++; replanner=null; publish();
    }
    /** Every row starts with the case it belongs to. Null is an empty cell; no value needs quotes. */
    private void row(Writer writer,Object... values) throws IOException {
        var line=new StringBuilder().append(replication).append(',').append(replanner);
        for(var value:values) { line.append(','); if(value!=null) line.append(value); }
        writer.append(line.append('\n'));
    }
    private static Long time(long ms) { return ms==VmState.NEVER?null:ms; }

    void complete() throws IOException {
        if(completed!=config.expectedCases()) throw new IllegalStateException("Only "+completed+" of "+config.expectedCases()+" cases are finished");
        end("COMPLETE",null);
    }
    void fail(Exception error) throws IOException {
        end("FAILED",Map.of("code",error instanceof IOException?"OUTPUT_ERROR":"RUN_ERROR","message",error.toString()));
    }
    private void end(String state,Map<String,String> error) throws IOException {
        if(!"RUNNING".equals(manifest.get("state"))) return;
        try {
            flush();
            for(String path:writers.keySet()) hash(path);
            manifest.put("state",state); manifest.put("error",error);
        } catch(IOException failure) {
            manifest.put("state","FAILED"); manifest.put("error",error!=null?error:Map.of("code","OUTPUT_ERROR","message",failure.toString()));
            throw failure;
        } finally { manifest.put("finished_at",Instant.now().toString()); publish(); }
    }
    private void flush() throws IOException { for(var writer:writers.values()) writer.flush(); }
    private void publish() throws IOException { manifest.put("completed_cases",completed); atomic("run.json",manifest); publishProgress(); }
    private void publishProgress() throws IOException {
        var progress=new LinkedHashMap<String,Object>();
        for(String key:List.of("experiment_kind","dynamic_schema_version","run_id","state","expected_cases","completed_cases","error")) progress.put(key,manifest.get(key));
        Map<String,Object> current=null;
        if(replanner!=null) {
            current=new LinkedHashMap<>(); current.put("replication",replication); current.put("replanner",replanner);
            current.put("time_ms",nowMs); current.put("horizon_ms",config.horizonMs());
        }
        progress.put("current_case",current); atomic("progress.json",progress); lastProgress=System.nanoTime();
    }
    private void atomic(String file,Object value) throws IOException {
        var temporary=directory.resolve(file+".tmp"); Files.writeString(temporary,JSON.toJson(value)+"\n");
        Files.move(temporary,directory.resolve(file),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
    }
    @Override public void close() throws IOException {
        IOException failure=null;
        for(var writer:writers.values()) try { writer.close(); }
        catch(IOException error) { if(failure==null) failure=error; else failure.addSuppressed(error); }
        if(failure!=null) throw failure;
    }
}
