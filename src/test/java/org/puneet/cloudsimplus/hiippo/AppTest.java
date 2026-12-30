package org.puneet.cloudsimplus.hiippo;

import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.apache.commons.csv.*;
import org.puneet.cloudsimplus.hiippo.runtime.*;
import java.nio.file.*;
import java.util.*;

/**
 * Unit test for simple App.
 */
public class AppTest 
{
    @TempDir Path temp;
    /**
     * Rigorous Test :-)
     */
    @Test
    void sanityCheck() {
        assertTrue(true, "Sanity check should always pass");
    }
    @Test void invalidJvmWorkerSettingIsAConfigurationErrorWithoutArtifacts() throws Exception {
        String previous=System.getProperty("cloudsim.workers");
        try {
            System.setProperty("cloudsim.workers","auto");
            assertEquals(2,App.run(new String[]{"--profile","smoke","--output-dir",temp.toString()}));
            assertEquals(2,App.run(new String[]{"--profile","stress","--vms","10","--hosts","3","--population","4","--iterations","2",
                "--replications","1","--seed","123456","--experiment-phase","stress","--output-dir",temp.toString()}));
            try(var files=Files.list(temp)) { assertEquals(0,files.count()); }
        } finally { if(previous==null) System.clearProperty("cloudsim.workers"); else System.setProperty("cloudsim.workers",previous); }
    }
    @Test void aCallerWithoutTheCommandLineGetsTheSameRowsForEveryAlgorithm() throws Exception {
        var file=Files.writeString(temp.resolve("nine.json"),"""
            { "config_version": 1, "name": "nine", "master_seed": 7, "replications": 2,
              "algorithms": ["HO","GA","FirstFit","BestFit","Greedy","GreedyDecreasing","RandomSearch","RandomRepair","RuleStartHO"],
              "optimizer": {"population": 4, "iterations": 2}, "objective": {"kind": "weighted", "weights": {"power": 0.5, "utilization": 0.5}},
              "hosts": [{"count":2,"pes":8,"mips_per_pe":3000,"ram_mib":16384,"bw_mbps":4000,"storage_mib":40000,"idle_w":100,"max_w":200},
                        {"count":1,"pes":4,"mips_per_pe":2000,"ram_mib":8192,"bw_mbps":4000,"storage_mib":40000,"idle_w":40,"max_w":90}],
              "vms": {"count":5,"pes":[1,2],"mips_per_pe":[1000,2000],"ram_mib":[1024,4096],"bw_mbps":[500],"storage_mib":[5000]},
              "workload": {"length_seconds":[30,60],"utilization":1.0,"release_seconds":0.0} }
            """);
        assertEquals(0,App.run(new String[]{"--profile","scenario","--config",file.toString(),"--output-dir",temp.resolve("cli").toString()}));
        var config=ScenarioConfig.load(file); Path called, commanded;
        try(var output=ScenarioOutput.create(config,temp.resolve("api"))) { called=StaticCampaignRunner.execute(config,output); }
        try(var files=Files.walk(temp.resolve("cli"))) { commanded=files.filter(path->path.endsWith("run.json")).findFirst().orElseThrow().getParent(); }
        assertEquals(18,rows(called.resolve("raw/cases.csv")).size());
        for(String name:List.of("raw/cases.csv","raw/placements.csv","raw/evaluations.csv","analysis/summary.csv"))
            assertEquals(rows(commanded.resolve(name)),rows(called.resolve(name)),name);
    }
    private static List<Map<String,String>> rows(Path file) throws Exception {
        try(var parser=CSVParser.parse(file,java.nio.charset.StandardCharsets.UTF_8,CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).build())) {
            var rows=new ArrayList<Map<String,String>>();
            for(var record:parser) { var row=record.toMap(); row.keySet().removeAll(Set.of("run_id","allocation_wall_ns","allocation_mean_ns")); rows.add(row); }
            return rows;
        }
    }
}
