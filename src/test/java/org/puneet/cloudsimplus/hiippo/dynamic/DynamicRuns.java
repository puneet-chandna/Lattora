package org.puneet.cloudsimplus.hiippo.dynamic;

import org.apache.commons.csv.CSVFormat;
import java.nio.file.*;
import java.util.*;

/** Writes small configurations and traces, runs them and reads the result files back. */
final class DynamicRuns {
    static final String TRACE_HEADER="vm_id,arrival_ms,run_ms,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib\n";
    private DynamicRuns() {}

    /** The host of the hand cases: 4 cores of 1000 MIPS, 8192 MiB, 100 to 200 W and a 128 MiB/s link. */
    static String host(int count,int pes,int idleW,int maxW,Integer bootMs) {
        return "{\"count\":"+count+",\"pes\":"+pes+",\"mips_per_pe\":1000,\"ram_mib\":8192,\"bw_mbps\":10000,\"storage_mib\":1000000,\"idle_w\":"+idleW
            +",\"max_w\":"+maxW+",\"migration_mib_per_s\":128"+(bootMs==null?"":",\"boot_ms\":"+bootMs+",\"boot_w\":150")+"}";
    }
    static String host(int count,Integer bootMs) { return host(count,4,100,200,bootMs); }
    static String planning(int everyMs,int maxMoves,long price) {
        return ",\"replanners\":[\"None\",\"Drain\"],\"replan_every_ms\":"+everyMs+",\"max_moves_per_round\":"+maxMoves+",\"move_price_j_per_gib\":"+price;
    }
    /** All re-planners. */
    static String searching(int everyMs,int maxMoves,long price,int population,int iterations) {
        return planning(everyMs,maxMoves,price).replace("\"Drain\"","\"Drain\",\"HO\",\"GA\",\"RandomSearch\",\"RuleStartHO\"")
            +",\"optimizer\":{\"population\":"+population+",\"iterations\":"+iterations+"}";
    }
    static final String NONE=",\"replanners\":[\"None\"]";
    static String config(long horizonMs,String unused,long maxWaitMs,String planning,String hosts) {
        return "{\"config_version\":1,\"name\":\"case\",\"master_seed\":7,\"replications\":1,\"horizon_ms\":"+horizonMs+",\"unused_hosts\":\""+unused
            +"\",\"arrival_rule\":\"FirstFit\",\"max_wait_ms\":"+maxWaitMs+planning+",\"hosts\":["+hosts+"],\"trace\":{\"file\":\"vms.csv\"}}";
    }
    /** One row per {@code {arrival s, run s, cores, RAM MiB}}, with room for every VM in bandwidth and storage. */
    static String trace(double[]... vms) {
        var text=new StringBuilder(TRACE_HEADER);
        for(int id=0;id<vms.length;id++) text.append(id).append(',').append(Math.round(vms[id][0]*1000)).append(',').append(Math.round(vms[id][1]*1000))
            .append(',').append((int)vms[id][2]).append(",1000,").append((int)vms[id][3]).append(",100,1000\n");
        return text.toString();
    }
    static double[] vm(double arrivalS,double runS,int cores,int ramMiB) { return new double[]{arrivalS,runS,cores,ramMiB}; }

    static Path run(Path folder,String config,String trace) throws Exception {
        Files.createDirectories(folder);
        Files.writeString(folder.resolve("config.json"),config);
        if(trace!=null) Files.writeString(folder.resolve("vms.csv"),trace);
        return DynamicRunner.execute(DynamicConfig.load(folder.resolve("config.json")),folder.resolve("out"));
    }
    static List<Map<String,String>> rows(Path run,String file,String replanner) throws Exception {
        try(var reader=Files.newBufferedReader(run.resolve(file));
            var parser=CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).build().parse(reader)) {
            return parser.stream().map(record->record.toMap()).filter(row->row.get("replanner").equals(replanner)).toList();
        }
    }
    static Map<String,String> summary(Path run,String replanner) throws Exception {
        var rows=rows(run,"raw/cases.csv",replanner);
        if(rows.size()!=1) throw new AssertionError("expected one case, found "+rows.size());
        return rows.getFirst();
    }
    /** The named columns of every row, joined by spaces; an empty cell is shown as "-". */
    static List<String> columns(List<Map<String,String>> rows,String... names) {
        return rows.stream().map(row->String.join(" ",Arrays.stream(names).map(name->row.get(name).isEmpty()?"-":row.get(name)).toList())).toList();
    }
}
