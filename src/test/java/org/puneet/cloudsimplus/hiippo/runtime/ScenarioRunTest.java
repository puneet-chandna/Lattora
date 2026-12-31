package org.puneet.cloudsimplus.hiippo.runtime;

import com.google.gson.*;
import org.apache.commons.csv.*;
import org.puneet.cloudsimplus.hiippo.scenario.ScenarioGenerator;
import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;
import org.puneet.cloudsimplus.hiippo.scenario.Seeds;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class ScenarioRunTest {
    @TempDir Path temp;
    private static final String ID="scenario_schema_version,run_id,phase,scenario,replication,algorithm,population,iterations";
    private static final String CASE=ID+",scenario_seed,workload_seed,optimizer_seed,scenario_sha256,status,error_code,error_message,vm_count,host_count,evaluations,objective_kind,objective_version,objective_score,predicted_power_w,predicted_reserved_peak_utilization,normalized_power,normalized_utilization,observed_utilization,observed_energy_j,observed_energy_kwh,observed_sla_violations,observed_sla_rate,observed_completed_cloudlets,observed_failed_cloudlets,observed_censored_cloudlets,observed_horizon_s,release_s,simulations,search_simulations,allocation_wall_ns";
    private static final String PLACE=ID+",vm_id,host_id";
    private static final String TRACE=ID+",evaluation,iteration,stage,candidate_index,feasible,objective_score,predicted_power_w,predicted_reserved_peak_utilization,normalized_power,normalized_utilization,accepted,best_objective_score,best_power_w";
    private static final String SUMMARY="scenario_schema_version,run_id,phase,scenario,algorithm,n,no_placement,objective_kind,objective_version,objective_mean,predicted_power_mean_w,predicted_reserved_peak_utilization_mean,normalized_power_mean,normalized_utilization_mean,observed_utilization_mean,observed_energy_mean_j,observed_sla_mean,allocation_mean_ns";
    static final String FEASIBLE="""
        { "config_version": 1, "name": "known-answer-feasible", "master_seed": 123456, "replications": 1,
          "algorithms": ["HO","GA","FirstFit","BestFit"],
          "optimizer": {"population": 10, "iterations": 4},
          "hosts": [{"count":2,"pes":8,"mips_per_pe":3000,"ram_mib":16384,"bw_mbps":4000,"storage_mib":40000,"idle_w":100,"max_w":200}],
          "vms": {"count":2,"pes":[1],"mips_per_pe":[3000],"ram_mib":[2048],"bw_mbps":[1000],"storage_mib":[10000]},
          "workload": {"length_seconds":{"min":30,"max":30},"utilization":1.0,"release_seconds":0.0} }
        """;
    static final String TIGHT="""
        { "config_version": 1, "name": "known-answer-tight", "master_seed": 123456, "replications": 1,
          "algorithms": ["HO","GA","FirstFit","BestFit"],
          "optimizer": {"population": 10, "iterations": 4},
          "hosts": [{"count":2,"pes":2,"mips_per_pe":3000,"ram_mib":8192,"bw_mbps":2000,"storage_mib":20000,"idle_w":100,"max_w":200}],
          "vms": {"count":2,"pes":[2],"mips_per_pe":[3000],"ram_mib":[8192],"bw_mbps":[2000],"storage_mib":[20000]},
          "workload": {"length_seconds":{"min":60,"max":60},"utilization":1.0,"release_seconds":0.0} }
        """;
    static final String INFEASIBLE="""
        { "config_version": 1, "name": "known-answer-infeasible", "master_seed": 123456, "replications": 1,
          "algorithms": ["HO","GA","FirstFit","BestFit"],
          "optimizer": {"population": 10, "iterations": 4},
          "hosts": [{"count":1,"pes":4,"mips_per_pe":3000,"ram_mib":4096,"bw_mbps":1000,"storage_mib":10000,"idle_w":100,"max_w":200}],
          "vms": {"count":2,"pes":[1],"mips_per_pe":[3000],"ram_mib":[4096],"bw_mbps":[1000],"storage_mib":[10000]},
          "workload": {"length_seconds":{"min":60,"max":60},"utilization":1.0,"release_seconds":0.0} }
        """;
    static final String REPLICATED="""
        { "config_version": 1, "name": "two-replications", "master_seed": 123456, "replications": 2,
          "algorithms": ["HO","GA","FirstFit"],
          "optimizer": {"population": 10, "iterations": 4},
          "hosts": [{"count":1,"pes":32,"mips_per_pe":3000,"ram_mib":65536,"bw_mbps":20000,"storage_mib":2000000,"idle_w":220,"max_w":380},
                    {"count":2,"pes":16,"mips_per_pe":3000,"ram_mib":32768,"bw_mbps":10000,"storage_mib":1000000,"idle_w":175,"max_w":250}],
          "vms": {"count":4,"pes":[1,2],"mips_per_pe":[1000,2000,3000],"ram_mib":[1024,2048],"bw_mbps":[1000],"storage_mib":[10000]},
          "workload": {"length_seconds":[30,60],"utilization":1.0,"release_seconds":0.0} }
        """;
    static final String BASELINES="""
        { "config_version": 1, "name": "baselines-only", "master_seed": 123456, "replications": 1,
          "algorithms": ["FirstFit","BestFit"],
          "hosts": [{"count":2,"pes":8,"mips_per_pe":3000,"ram_mib":16384,"bw_mbps":4000,"storage_mib":40000,"idle_w":100,"max_w":200}],
          "vms": {"count":2,"pes":[1],"mips_per_pe":[3000],"ram_mib":[2048],"bw_mbps":[1000],"storage_mib":[10000]},
          "workload": {"length_seconds":{"min":30,"max":30},"utilization":1.0,"release_seconds":0.0} }
        """;

    private Path config(String name,String json) throws Exception {
        var file=temp.resolve(name+".json"); Files.writeString(file,json); return file;
    }
    private static Path run(Path config,Path output) throws Exception {
        var scenario=ScenarioConfig.load(config);
        try(var evidence=ScenarioOutput.create(scenario,output)) { return StaticCampaignRunner.execute(scenario,evidence); }
    }
    private static JsonObject json(Path path) throws Exception { return JsonParser.parseString(Files.readString(path)).getAsJsonObject(); }
    private static List<Map<String,String>> rows(Path directory,String file,String header) throws Exception {
        try(var reader=Files.newBufferedReader(directory.resolve(file));
            var parser=CSVFormat.DEFAULT.builder().setHeader().setSkipHeaderRecord(true).build().parse(reader)) {
            assertEquals(List.of(header.split(",")),parser.getHeaderNames());
            return parser.getRecords().stream().map(CSVRecord::toMap).toList();
        }
    }
    /** Scientific projection: identity and wall-clock timing are recorded but never compared. */
    private static List<Map<String,String>> scientific(Path directory,String file,String header,String... ignored) throws Exception {
        var result=new ArrayList<Map<String,String>>();
        for(var row:rows(directory,file,header)) {
            var values=new TreeMap<>(row);
            for(String key:ignored) values.remove(key);
            result.add(values);
        }
        return result;
    }
    private static Path singleRun(Path output) throws Exception {
        try(var files=Files.list(output)) { return files.findFirst().orElseThrow(); }
    }
    @Test void idleUnusedHostsAddExactlyTheirIdlePowerAndEnergy() throws Exception {
        // Both VMs fit the 10-20 W host at full load; the 100-200 W host stays unused for the 30 s run.
        String tradeoff="""
            { "config_version": 1, "name": "idle-hosts", "master_seed": 123456, "replications": 1, "unused_hosts": "%s",
              "algorithms": ["HO","GA","FirstFit","BestFit","Greedy","GreedyDecreasing"], "optimizer": {"population": 10, "iterations": 4},
              "hosts": [{"count":1,"pes":2,"mips_per_pe":3000,"ram_mib":8192,"bw_mbps":2000,"storage_mib":20000,"idle_w":10,"max_w":20},
                        {"count":1,"pes":6,"mips_per_pe":3000,"ram_mib":8192,"bw_mbps":2000,"storage_mib":20000,"idle_w":100,"max_w":200}],
              "vms": {"count":2,"pes":[1],"mips_per_pe":[3000],"ram_mib":[2048],"bw_mbps":[1000],"storage_mib":[10000]},
              "workload": {"length_seconds":[30],"utilization":1.0,"release_seconds":0.0} }
            """;
        var fingerprints=new HashSet<String>();
        for(var expectation:List.of(Map.entry("off",List.of(20.0,600.0)),Map.entry("idle",List.of(120.0,3600.0)))) {
            var dir=run(config("idle-"+expectation.getKey(),tradeoff.formatted(expectation.getKey())),temp.resolve("out-idle-"+expectation.getKey()));
            for(var row:rows(dir,"raw/cases.csv",CASE)) {
                assertEquals(expectation.getValue().get(0),Double.parseDouble(row.get("predicted_power_w")),row.get("algorithm"));
                assertEquals(expectation.getValue().get(0)/220,Double.parseDouble(row.get("objective_score")));
                assertEquals(expectation.getValue().get(1),Double.parseDouble(row.get("observed_energy_j")));
                assertEquals("0.25",row.get("observed_utilization")); fingerprints.add(row.get("scenario_sha256"));
            }
            for(var row:rows(dir,"raw/placements.csv",PLACE)) assertEquals("0",row.get("host_id"),row.get("algorithm"));
            assertEquals(expectation.getKey(),json(dir.resolve("run.json")).getAsJsonObject("resolved_config").get("unused_hosts").getAsString());
        }
        assertEquals(2,fingerprints.size(),"the power policy is part of the scenario fingerprint");
    }
    /** The example in SCENARIOS.md, worked out by hand: 57600 of 40000 MIPS per host add 288 W to the 150 W of every host in use, for 600 s. */
    static final String GIVEN="""
        { "config_version": 1, "name": "my-servers", "master_seed": 123456, "replications": 2, "algorithms": ["Given","FirstFit"], "placement": {"file": "data/now.csv"},
          "hosts": [{"count":4,"pes":16,"mips_per_pe":2500,"ram_mib":65536,"bw_mbps":10000,"storage_mib":2000000,"idle_w":150,"max_w":350}],
          "vms": [{"label":"db","pes":8,"mips_per_pe":2400,"ram_mib":32768,"bw_mbps":1000,"storage_mib":500000,"length_seconds":600},
                  {"label":"web","count":4,"pes":2,"mips_per_pe":2400,"ram_mib":4096,"bw_mbps":500,"storage_mib":50000,"length_seconds":600},
                  {"label":"batch","count":2,"pes":4,"mips_per_pe":2400,"ram_mib":8192,"bw_mbps":200,"storage_mib":100000,"length_seconds":600}],
          "workload": {"utilization":1.0,"release_seconds":0.0} }
        """;
    @Test void thePlacementOfTheUserIsScoredSimulatedAndKept() throws Exception {
        byte[] file="vm,host_id\r\ndb,0\r\nweb-1,1\r\nweb-2,1\r\nweb-3,2\r\nweb-4,2\r\nbatch-1,3\r\nbatch-2,3\r\n".getBytes(java.nio.charset.StandardCharsets.UTF_8);
        Files.createDirectory(temp.resolve("data")); Files.write(temp.resolve("data/now.csv"),file);
        var dir=run(config("my-servers",GIVEN),temp.resolve("out"));
        var cases=rows(dir,"raw/cases.csv",CASE);
        assertEquals(List.of("FirstFit","Given","FirstFit","Given"),cases.stream().map(row->row.get("algorithm")).toList());
        for(var row:cases) {
            boolean given=row.get("algorithm").equals("Given");
            assertEquals(given?888:588,Double.parseDouble(row.get("predicted_power_w")),1e-9); assertEquals(given?532800:352800,Double.parseDouble(row.get("observed_energy_j")),1e-6);
            assertEquals("1",row.get("evaluations")); assertEquals("",row.get("population")); assertEquals("",row.get("optimizer_seed"));
        }
        assertEquals(List.of("0","1","1","2","2","3","3"),rows(dir,"raw/placements.csv",PLACE).stream()
            .filter(row->row.get("algorithm").equals("Given") && row.get("replication").equals("1")).map(row->row.get("host_id")).toList());
        assertArrayEquals(file,Files.readAllBytes(dir.resolve("config/placement.csv")));
        assertEquals(RunOutput.sha256(temp.resolve("data/now.csv")),json(dir.resolve("run.json")).getAsJsonObject("files").get("config/placement.csv").getAsString());
        assertEquals(new JsonPrimitive("data/now.csv"),json(dir.resolve("config/resolved.json")).getAsJsonObject("placement").get("file"));
        // The same with names of the hosts: only the configuration and the file have them.
        Files.write(temp.resolve("data/now.csv"),"vm,host\ndb,esx01\nweb-1,b\nweb-2,b\nweb-3,12\nweb-4,12\nbatch-1,d\nbatch-2,d\n".getBytes(java.nio.charset.StandardCharsets.UTF_8));
        var named=run(config("my-servers",GIVEN.replace("{\"count\":4,","{\"names\":[\"esx01\",\"b\",\"12\",\"d\"],\"count\":4,")),temp.resolve("out-names"));
        assertEquals(rows(dir,"raw/placements.csv",PLACE).stream().map(row->row.get("host_id")).toList(),rows(named,"raw/placements.csv",PLACE).stream().map(row->row.get("host_id")).toList());
        assertArrayEquals(Files.readAllBytes(dir.resolve("scenarios/replication-1.json")),Files.readAllBytes(named.resolve("scenarios/replication-1.json")));
        assertEquals("[\"esx01\",\"b\",\"12\",\"d\"]",json(named.resolve("config/resolved.json")).getAsJsonArray("hosts").get(0).getAsJsonObject().get("names").toString());
        assertFalse(json(dir.resolve("config/resolved.json")).getAsJsonArray("hosts").get(0).getAsJsonObject().has("names"));
        // Without it nothing new is stored.
        var plain=run(config("plain",GIVEN.replace("\"Given\",","").replace("\"placement\": {\"file\": \"data/now.csv\"},","")),temp.resolve("out-plain"));
        assertFalse(Files.exists(plain.resolve("config/placement.csv")));
        assertFalse(json(plain.resolve("run.json")).getAsJsonObject("files").has("config/placement.csv")); assertFalse(json(plain.resolve("config/resolved.json")).has("placement"));
    }
    /** 24 cores at 2400 MIPS on a host with 40000 MIPS: a result with a placement and the numbers of the host, and nothing that looks like a saving. */
    @Test void anOverloadedPlacementIsRecordedAndNeverSimulated() throws Exception {
        Files.createDirectory(temp.resolve("data")); var rows=new StringBuilder("vm_id,host_id\n"); for(int vm=0;vm<7;vm++) rows.append(vm).append(",2\n");
        Files.writeString(temp.resolve("data/now.csv"),rows);
        String json=GIVEN.replace("\"file\": \"data/now.csv\"","\"file\": \"data/now.csv\", \"cpu_overload\": 1.44").replace("\"workload\"","\"overcommit\": {\"cpu\": 1.5}, \"workload\"").replace("\"ram_mib\":32768","\"ram_mib\":1024");
        for(String workers:List.of("1","3")) {
            Path dir; System.setProperty("cloudsim.workers",workers);
            try { dir=run(config("crowded"+workers,json),temp.resolve("crowded"+workers)); } finally { System.clearProperty("cloudsim.workers"); }
            var manifest=json(dir.resolve("run.json"));
            assertEquals("COMPLETE",manifest.get("state").getAsString());
            for(var count:Map.of("scenario_schema_version",5,"attempted_cases",4,"successful_cases",2,"no_placement_cases",0,"overloaded_cases",2,"failed_cases",0,"completed_simulations",2).entrySet())
                assertEquals(count.getValue(),manifest.get(count.getKey()).getAsInt(),count.getKey());
            assertTrue(manifest.get("model_limits").getAsString().endsWith("it has no simulation, watts, energy or objective."));
            assertEquals(2,json(dir.resolve("progress.json")).get("overloaded_cases").getAsInt());
            var given=rows(dir,"raw/cases.csv",CASE).stream().filter(row->row.get("algorithm").equals("Given")).toList(); assertEquals(2,given.size());
            for(var row:given) {
                assertEquals("OVERLOADED",row.get("status")); assertEquals("0",row.get("simulations"));
                for(String field:List.of("error_code","error_message","objective_score","predicted_power_w","observed_energy_j","observed_sla_rate","observed_horizon_s")) assertEquals("",row.get(field),field);
            }
            assertEquals(14,rows(dir,"raw/placements.csv",PLACE).stream().filter(row->row.get("algorithm").equals("Given") && row.get("host_id").equals("2")).count());
            var hosts=rows(dir,"analysis/overloaded_hosts.csv","scenario_schema_version,run_id,host_id,needed_mips,capacity_mips,exact_need_hundredths"); assertEquals(1,hosts.size());
            assertEquals(List.of("2","57600","40000","5760000"),List.of(hosts.get(0).get("host_id"),hosts.get(0).get("needed_mips"),hosts.get(0).get("capacity_mips"),hosts.get(0).get("exact_need_hundredths")));
            assertEquals(RunOutput.sha256(dir.resolve("analysis/overloaded_hosts.csv")),manifest.getAsJsonObject("files").get("analysis/overloaded_hosts.csv").getAsString());
            var summary=rows(dir,"analysis/summary.csv",SUMMARY).stream().filter(row->row.get("algorithm").equals("Given")).findFirst().orElseThrow();
            assertEquals(List.of("0","0",""),List.of(summary.get("n"),summary.get("no_placement"),summary.get("observed_energy_mean_j")));
        }
        assertThrows(IllegalArgumentException.class,()->ScenarioConfig.load(config("less",json.replace("1.44","1.43"))));
    }
    @Test void knownAnswerFeasibleAndTightRunsReproduceTheirOptima() throws Exception {
        for(var expectation:List.of(Map.entry(FEASIBLE,125.0),Map.entry(TIGHT,400.0))) {
            String json=expectation.getKey(); boolean tight=json.equals(TIGHT);
            String name=tight?"known-answer-tight":"known-answer-feasible";
            double objective=expectation.getValue(), energy=tight?24000.0:3750.0, horizon=tight?60.0:30.0;
            var config=config(name,json);
            var dir=run(config,temp.resolve("out-"+name));
            var manifest=json(dir.resolve("run.json"));
            assertEquals("COMPLETE",manifest.get("state").getAsString());
            assertEquals("static_scenario",manifest.get("experiment_kind").getAsString());
            assertEquals(3,manifest.get("scenario_schema_version").getAsInt());
            assertEquals("static_scenario_v3",manifest.get("protocol").getAsString());
            assertEquals("scenario",manifest.get("profile").getAsString());
            assertEquals(name,manifest.get("config_name").getAsString());
            assertEquals(ScenarioConfig.load(config).configSha256(),manifest.get("config_sha256").getAsString());
            assertEquals("CONSTRUCTIBLE",manifest.getAsJsonArray("feasibility").get(0).getAsJsonObject().get("kind").getAsString());
            assertEquals(4,manifest.get("expected_cases").getAsInt()); assertEquals(4,manifest.get("successful_cases").getAsInt());
            assertEquals(262,manifest.get("expected_evaluations").getAsInt()); assertEquals(262,manifest.get("completed_evaluations").getAsInt());
            assertEquals(4,manifest.get("expected_simulations").getAsInt()); assertEquals(4,manifest.get("completed_simulations").getAsInt());
            assertEquals(0,manifest.get("search_simulations").getAsInt());
            assertEquals(0,manifest.get("unattempted_cases").getAsInt()); assertEquals(0,manifest.get("failed_cases").getAsInt());
            var declaredObjective=manifest.getAsJsonObject("objective");
            assertEquals("power",declaredObjective.get("kind").getAsString()); assertEquals(1,declaredObjective.get("version").getAsInt());
            assertEquals(1.0,declaredObjective.getAsJsonObject("weights").get("power").getAsDouble());
            assertEquals(0.0,declaredObjective.getAsJsonObject("weights").get("utilization").getAsDouble());
            assertEquals(400,declaredObjective.getAsJsonObject("normalization").get("power_max_w_sum").getAsInt());
            assertTrue(manifest.get("model_limits").getAsString().contains("no migrations"));
            assertTrue(manifest.get("evidence_limit").getAsString().contains("discarded candidates"));
            assertEquals(json(dir.resolve("config/resolved.json")),manifest.getAsJsonObject("resolved_config"));
            assertArrayEquals(Files.readAllBytes(config),Files.readAllBytes(dir.resolve("config/requested.json")));
            var cases=rows(dir,"raw/cases.csv",CASE);
            assertEquals(List.of("HO","GA","FirstFit","BestFit"),cases.stream().map(r->r.get("algorithm")).toList());
            for(var row:cases) {
                assertEquals("RUN_OK",row.get("status"));
                assertEquals("",row.get("error_code")); assertEquals("",row.get("error_message"));
                assertEquals("power",row.get("objective_kind")); assertEquals("1",row.get("objective_version"));
                assertEquals(objective,Double.parseDouble(row.get("predicted_power_w")));
                assertEquals(objective/400,Double.parseDouble(row.get("objective_score")));
                assertEquals(objective/400,Double.parseDouble(row.get("normalized_power")));
                assertEquals(tight?1.0:0.25,Double.parseDouble(row.get("predicted_reserved_peak_utilization")));
                assertEquals(tight?1.0:0.25,Double.parseDouble(row.get("normalized_utilization")));
                assertEquals(tight?1.0:0.125,Double.parseDouble(row.get("observed_utilization")));
                assertEquals(energy,Double.parseDouble(row.get("observed_energy_j")));
                assertEquals(energy/3_600_000,Double.parseDouble(row.get("observed_energy_kwh")));
                assertEquals(horizon,Double.parseDouble(row.get("observed_horizon_s")));
                assertEquals(0.125,Double.parseDouble(row.get("release_s")));
                assertEquals(0.0,Double.parseDouble(row.get("observed_sla_rate")));
                assertEquals("1",row.get("simulations")); assertEquals("0",row.get("search_simulations"));
                assertEquals("2",row.get("vm_count")); assertEquals("2",row.get("host_count"));
                assertEquals("2",row.get("observed_completed_cloudlets")); assertEquals("0",row.get("observed_censored_cloudlets"));
            }
            assertEquals(1,cases.stream().map(r->List.of(r.get("scenario_seed"),r.get("workload_seed"),r.get("scenario_sha256"))).distinct().count());
            assertEquals(2,cases.stream().map(r->r.get("optimizer_seed")).filter(value->!value.isEmpty()).distinct().count());
            assertEquals("",cases.get(2).get("optimizer_seed")); assertEquals("",cases.get(3).get("optimizer_seed"));
            for(var row:cases) if(!row.get("optimizer_seed").isEmpty())
                assertEquals(Long.toString(Seeds.derive(123456,"scenario",name,0,"optimizer",row.get("algorithm"))),row.get("optimizer_seed"));
            assertEquals(8,rows(dir,"raw/placements.csv",PLACE).size());
            assertEquals(4,rows(dir,"analysis/summary.csv",SUMMARY).size());
            for(var file:manifest.getAsJsonObject("files").entrySet())
                assertEquals(file.getValue().getAsString(),RunOutput.sha256(dir.resolve(file.getKey())));
            assertEquals(new TreeSet<>(Set.of("config/requested.json","config/resolved.json","effective.properties","raw/cases.csv",
                "raw/evaluations.csv","raw/placements.csv","analysis/summary.csv","scenarios/replication-0.json")),
                new TreeSet<>(manifest.getAsJsonObject("files").keySet()));
            assertTrue(json(dir.resolve("progress.json")).get("current_case").isJsonNull());
            assertEquals(4,json(dir.resolve("progress.json")).get("successful_cases").getAsInt());
            assertEquals(2,json(dir.resolve("scenarios/replication-0.json")).getAsJsonObject("inputs").getAsJsonArray("vms").size());
            assertEquals(ScenarioGenerator.generateConfigured(123456,"scenario",name,0,ScenarioConfig.load(config).generationSpec()).fingerprint(),
                json(dir.resolve("scenarios/replication-0.json")).get("scenario_sha256").getAsString());
            assertFalse(Files.exists(dir.resolve("case-spools")));
        }
    }
    @Test void objectiveSelectionChangesPlacementAndWeightedScoresReconstruct() throws Exception {
        record Variant(String name,Map<String,Object> objective,double powerWeight,List<Integer> hosts,double power,double peak,double energy) {}
        var variants=List.of(
            new Variant("tradeoff-power",Map.of("kind","power"),1.0,List.of(0,0),20.0,1.0,600.0),
            new Variant("tradeoff-utilization",Map.of("kind","utilization"),0.0,List.of(1,1),
                100.0+100.0*(2.0/6.0),1.0/3.0,4000.0),
            new Variant("tradeoff-weighted-40-60",Map.of("kind","weighted","weights",Map.of("power",0.4,"utilization",0.6)),
                0.4,List.of(1,1),100.0+100.0*(2.0/6.0),1.0/3.0,4000.0),
            new Variant("tradeoff-weighted-70-30",Map.of("kind","weighted","weights",Map.of("power",0.7,"utilization",0.3)),
                0.7,List.of(0,0),20.0,1.0,600.0));
        for(var variant:variants) {
            var document=ScenarioConfigTest.tight();
            document.put("name",variant.name()); document.put("algorithms",List.of("HO","GA"));
            var hosts=new ArrayList<Map<String,Object>>();
            for(int[] values:List.of(new int[]{2,3000,10,20},new int[]{6,3000,100,200})) {
                var host=new LinkedHashMap<String,Object>();
                host.put("count",1); host.put("pes",values[0]); host.put("mips_per_pe",values[1]); host.put("ram_mib",8192);
                host.put("bw_mbps",2000); host.put("storage_mib",20000); host.put("idle_w",values[2]); host.put("max_w",values[3]);
                hosts.add(host);
            }
            document.put("hosts",hosts);
            var vms=new LinkedHashMap<String,Object>();
            vms.put("count",2); vms.put("pes",new ArrayList<>(List.of(1))); vms.put("mips_per_pe",new ArrayList<>(List.of(3000)));
            vms.put("ram_mib",new ArrayList<>(List.of(2048))); vms.put("bw_mbps",new ArrayList<>(List.of(1000)));
            vms.put("storage_mib",new ArrayList<>(List.of(10000)));
            document.put("vms",vms);
            document.put("workload",new LinkedHashMap<String,Object>(Map.of("length_seconds",new LinkedHashMap<String,Object>(Map.of("min",30,"max",30)),
                "utilization",1.0,"release_seconds",0.0)));
            document.put("objective",new LinkedHashMap<String,Object>(variant.objective()));
            var config=config(variant.name(),new GsonBuilder().setPrettyPrinting().create().toJson(document)+"\n");
            var dir=run(config,temp.resolve("out-"+variant.name()));
            var cases=rows(dir,"raw/cases.csv",CASE);
            assertEquals(2,cases.size());
            var plans=new TreeMap<String,List<Integer>>();
            for(var placement:rows(dir,"raw/placements.csv",PLACE)) {
                assertEquals("0",placement.get("replication")); assertEquals("3",placement.get("scenario_schema_version"));
                plans.computeIfAbsent(placement.get("algorithm"),key->new ArrayList<>()).add(Integer.parseInt(placement.get("host_id")));
            }
            assertEquals(new TreeSet<>(Set.of("HO","GA")),plans.keySet());
            for(var entry:plans.entrySet()) assertEquals(variant.hosts(),entry.getValue(),entry.getKey());
            for(var row:cases) {
                assertEquals("RUN_OK",row.get("status")); assertEquals(variant.name(),row.get("scenario"));
                assertEquals("3",row.get("scenario_schema_version")); assertEquals("1",row.get("objective_version"));
                assertEquals(variant.power(),Double.parseDouble(row.get("predicted_power_w")),1e-9);
                assertEquals(variant.peak(),Double.parseDouble(row.get("predicted_reserved_peak_utilization")),1e-12);
                double normalized=variant.power()/220.0;
                assertEquals(normalized,Double.parseDouble(row.get("normalized_power")),1e-12);
                assertEquals(variant.peak(),Double.parseDouble(row.get("normalized_utilization")),1e-12);
                double expected=variant.powerWeight()*normalized+(1.0-variant.powerWeight())*variant.peak();
                assertEquals(expected,Double.parseDouble(row.get("objective_score")),1e-12);
                assertEquals(variant.energy(),Double.parseDouble(row.get("observed_energy_j")),1e-6);
                assertEquals(0.25,Double.parseDouble(row.get("observed_utilization")),1e-12);
                assertEquals("1",row.get("simulations")); assertEquals("0",row.get("search_simulations"));
            }
            var manifest=json(dir.resolve("run.json"));
            assertEquals("COMPLETE",manifest.get("state").getAsString());
            assertEquals(2,manifest.get("completed_simulations").getAsInt()); assertEquals(0,manifest.get("search_simulations").getAsInt());
            assertEquals(variant.objective().get("kind"),manifest.getAsJsonObject("objective").get("kind").getAsString());
        }
    }
    @Test void rerunsProduceIdenticalScientificRowsAndScenarioHashes() throws Exception {
        var config=config("rep",TIGHT);
        var first=run(config,temp.resolve("rep-a"));
        var second=run(config,temp.resolve("rep-b"));
        assertEquals(scientific(first,"raw/cases.csv",CASE,"run_id","allocation_wall_ns"),
            scientific(second,"raw/cases.csv",CASE,"run_id","allocation_wall_ns"));
        assertEquals(scientific(first,"analysis/summary.csv",SUMMARY,"run_id","allocation_mean_ns"),
            scientific(second,"analysis/summary.csv",SUMMARY,"run_id","allocation_mean_ns"));
        assertEquals(rows(first,"raw/placements.csv",PLACE).stream().map(r->{var copy=new TreeMap<>(r);copy.remove("run_id");return copy;}).toList(),
            rows(second,"raw/placements.csv",PLACE).stream().map(r->{var copy=new TreeMap<>(r);copy.remove("run_id");return copy;}).toList());
        for(String file:List.of("scenarios/replication-0.json","config/resolved.json","effective.properties","config/requested.json"))
            assertEquals(Files.readString(first.resolve(file)),Files.readString(second.resolve(file)),file);
        assertEquals(new TreeSet<>(json(first.resolve("run.json")).getAsJsonObject("files").keySet()),
            new TreeSet<>(json(second.resolve("run.json")).getAsJsonObject("files").keySet()));
    }
    @Test void replicationsShareNoSeedsAndBaselineOnlyCampaignsComplete() throws Exception {
        var replicated=config("replicated",REPLICATED);
        var dir=run(replicated,temp.resolve("out-replicated"));
        var manifest=json(dir.resolve("run.json"));
        assertEquals("COMPLETE",manifest.get("state").getAsString());
        assertEquals(6,manifest.get("expected_cases").getAsInt()); assertEquals(6,manifest.get("successful_cases").getAsInt());
        assertEquals(522,manifest.get("expected_evaluations").getAsInt()); assertEquals(522,manifest.get("completed_evaluations").getAsInt());
        assertEquals(List.of(0,1),manifest.getAsJsonArray("feasibility").asList().stream()
            .map(element->element.getAsJsonObject().get("replication").getAsInt()).toList());
        assertTrue(manifest.getAsJsonArray("feasibility").asList().stream()
            .allMatch(element->element.getAsJsonObject().get("kind").getAsString().equals("CONSTRUCTIBLE")));
        var cases=rows(dir,"raw/cases.csv",CASE);
        assertEquals(List.of("0","0","0","1","1","1"),cases.stream().map(r->r.get("replication")).toList());
        assertEquals(2,cases.stream().map(r->r.get("scenario_sha256")).distinct().count());
        assertEquals(2,cases.stream().map(r->r.get("scenario_seed")).distinct().count());
        assertNotEquals(cases.get(0).get("scenario_sha256"),cases.get(3).get("scenario_sha256"));
        assertEquals(2,Files.list(dir.resolve("scenarios")).count());
        assertEquals(3,rows(dir,"analysis/summary.csv",SUMMARY).size());
        for(int replication=0;replication<2;replication++) for(int index=0;index<3;index++) {
            var row=cases.get(3*replication+index);
            assertEquals(Long.toString(Seeds.derive(123456,"scenario","two-replications",replication,"scenario")),row.get("scenario_seed"));
            assertEquals(Long.toString(Seeds.derive(123456,"scenario","two-replications",replication,"workload")),row.get("workload_seed"));
        }

        var baselines=config("baselines",BASELINES);
        var plain=run(baselines,temp.resolve("out-baselines"));
        var plainManifest=json(plain.resolve("run.json"));
        assertEquals("COMPLETE",plainManifest.get("state").getAsString());
        assertEquals(2,plainManifest.get("successful_cases").getAsInt());
        assertEquals(2,plainManifest.get("expected_evaluations").getAsInt()); assertEquals(2,plainManifest.get("completed_evaluations").getAsInt());
        assertFalse(plainManifest.getAsJsonObject("effective_config").has("evaluation.budget"));
        assertFalse(plainManifest.getAsJsonObject("resolved_config").has("optimizer"));
        assertFalse(json(plain.resolve("config/resolved.json")).has("optimizer"));
        assertEquals(2,rows(plain,"raw/cases.csv",CASE).stream().filter(r->r.get("optimizer_seed").isEmpty()).count());
        assertEquals(0,rows(plain,"raw/evaluations.csv",TRACE).size());
    }
    @Test void provedInfeasibleConfigurationsFailBeforeAnySimulation() throws Exception {
        var config=config("infeasible",INFEASIBLE);
        var output=temp.resolve("out-infeasible");
        assertThrows(ScenarioInfeasible.class,()->run(config,output));
        var dir=singleRun(output);
        var manifest=json(dir.resolve("run.json"));
        assertEquals("FAILED",manifest.get("state").getAsString());
        assertEquals("SCENARIO_INFEASIBLE",manifest.getAsJsonObject("error").get("code").getAsString());
        var message=manifest.getAsJsonObject("error").get("message").getAsString();
        assertTrue(message.contains("ram_mib") && message.contains("8192") && message.contains("4096"),message);
        assertEquals(1,manifest.get("attempted_cases").getAsInt());
        assertEquals(0,manifest.get("successful_cases").getAsInt());
        assertEquals(1,manifest.get("failed_cases").getAsInt());
        assertEquals(3,manifest.get("unattempted_cases").getAsInt());
        assertEquals(0,manifest.get("completed_evaluations").getAsInt());
        assertEquals("INFEASIBLE_PROVED",manifest.getAsJsonArray("feasibility").get(0).getAsJsonObject().get("kind").getAsString());
        assertFalse(Files.exists(dir.resolve("analysis")));
        assertEquals("SCENARIO_INFEASIBLE",json(dir.resolve("progress.json")).getAsJsonObject("error").get("code").getAsString());
        var cases=rows(dir,"raw/cases.csv",CASE);
        assertEquals(1,cases.size()); assertEquals("SCENARIO_INFEASIBLE",cases.getFirst().get("error_code"));
        assertEquals("HO",cases.getFirst().get("algorithm"));
        assertFalse(Files.exists(dir.resolve("config/requested.json.tmp")));
        assertFalse(Files.exists(dir.resolve("run.json.tmp")));
    }
    @Test void algorithmsWithoutAPlacementAreReportedAndTheCampaignCompletes() throws Exception {
        // Two 10 GiB hosts and VMs of 4, 4, 6 and 6 GiB: only the order separates a placement from none.
        var config=config("order-sensitive","""
            { "config_version": 1, "name": "order-sensitive", "master_seed": 31, "replications": 1,
              "algorithms": ["HO","GA","FirstFit","BestFit","Greedy","GreedyDecreasing","RandomSearch","RandomRepair","RuleStartHO"],
              "optimizer": {"population": 10, "iterations": 4},
              "hosts": [{"count": 2, "pes": 8, "mips_per_pe": 3000, "ram_mib": 10240, "bw_mbps": 4000, "storage_mib": 40000, "idle_w": 100, "max_w": 200}],
              "vms": {"count": 4, "pes": [1], "mips_per_pe": [2000], "ram_mib": [4096, 6144], "bw_mbps": [1000], "storage_mib": [10000]},
              "workload": {"length_seconds": {"min": 30, "max": 30}, "utilization": 1.0, "release_seconds": 0.0} }
            """);
        var dir=run(config,temp.resolve("out-order"));
        var manifest=json(dir.resolve("run.json"));
        assertEquals("COMPLETE",manifest.get("state").getAsString()); assertTrue(manifest.get("error").isJsonNull());
        var counters=new LinkedHashMap<String,Integer>();
        for(String name:List.of("expected_cases","attempted_cases","successful_cases","no_placement_cases","failed_cases","unattempted_cases",
            "completed_evaluations","completed_simulations")) counters.put(name,manifest.get(name).getAsInt());
        assertEquals(Map.of("expected_cases",9,"attempted_cases",9,"successful_cases",6,"no_placement_cases",3,"failed_cases",0,"unattempted_cases",0,
            "completed_evaluations",5*130+4,"completed_simulations",6),counters);
        assertEquals(9,manifest.getAsJsonObject("algorithm_definitions").size());
        var cases=rows(dir,"raw/cases.csv",CASE);
        assertEquals(List.of("FirstFit","BestFit","Greedy"),cases.stream().filter(r->r.get("status").equals("NO_PLACEMENT")).map(r->r.get("algorithm")).toList());
        for(var row:cases) {
            boolean placed=row.get("status").equals("RUN_OK");
            assertEquals(placed?"":"ALGORITHM_NO_FEASIBLE_PLACEMENT",row.get("error_code"));
            assertEquals(placed?"1":"0",row.get("simulations")); assertEquals(!placed,row.get("objective_score").isEmpty());
            assertEquals(!placed,row.get("observed_energy_j").isEmpty());
        }
        assertEquals(6*4,rows(dir,"raw/placements.csv",PLACE).size());
        // Largest first: both 6 GiB VMs are placed before the 4 GiB ones, on separate hosts.
        assertEquals(List.of("0","1","0","1"),rows(dir,"raw/placements.csv",PLACE).stream().filter(r->r.get("algorithm").equals("GreedyDecreasing"))
            .map(r->r.get("host_id")).toList());
        for(String control:List.of("RandomSearch","RandomRepair")) {
            var trace=rows(dir,"raw/evaluations.csv",TRACE).stream().filter(r->r.get("algorithm").equals(control)).toList();
            assertEquals(130,trace.size()); assertTrue(trace.stream().allMatch(r->r.get("stage").equals("RANDOM")));
        }
        for(var row:rows(dir,"analysis/summary.csv",SUMMARY)) {
            boolean placed=!Set.of("FirstFit","BestFit","Greedy").contains(row.get("algorithm"));
            assertEquals(placed?"1":"0",row.get("n")); assertEquals(placed?"0":"1",row.get("no_placement"));
            assertEquals(!placed,row.get("objective_mean").isEmpty());
        }
    }
    /** Six VMs of 4, 4, 2, 3, 2 and 3 GiB on two 9 GiB hosts: 4+2+3 on each host is the only way to split them. */
    static final String GAP="""
        { "config_version": 1, "name": "gap", "master_seed": 56, "replications": 1,
          "algorithms": ["FirstFit","GreedyDecreasing","RandomSearch"], "optimizer": {"population": 10, "iterations": 4},
          "hosts": [{"count":2,"pes":8,"mips_per_pe":3000,"ram_mib":9216,"bw_mbps":4000,"storage_mib":40000,"idle_w":100,"max_w":200}],
          "vms": {"count":6,"pes":[1],"mips_per_pe":[2000],"ram_mib":[2048,3072,4096],"bw_mbps":[500],"storage_mib":[5000]},
          "workload": {"length_seconds":[30],"utilization":1.0,"release_seconds":0.0} }
        """;
    private static List<String> statuses(Path directory) throws Exception {
        return rows(directory,"raw/cases.csv",CASE).stream().map(row->row.get("status")).toList();
    }
    @Test void onlyAProofStopsAReplicationAndTheWorkingWitnessIsRecorded() throws Exception {
        // One fast and one slow host: round robin sends a fast VM to the slow host, largest-first rules do not.
        var fast=TIGHT.replace("known-answer-tight","one-fast-host").replace("\"count\":2,\"pes\":2,\"mips_per_pe\":3000,\"ram_mib\":8192",
            "\"count\":1,\"pes\":2,\"mips_per_pe\":1000,\"ram_mib\":8192,\"bw_mbps\":2000,\"storage_mib\":20000,\"idle_w\":100,\"max_w\":200},"
            +"{\"count\":1,\"pes\":4,\"mips_per_pe\":3000,\"ram_mib\":16384");
        fast=fast.replace("\"pes\":[2]","\"pes\":[1]").replace("\"bw_mbps\":[2000],\"storage_mib\":[20000]","\"bw_mbps\":[1000],\"storage_mib\":[10000]");
        var solved=run(config("one-fast-host",fast),temp.resolve("out-fast"));
        assertEquals("{\"replication\":0,\"kind\":\"CONSTRUCTIBLE\",\"reason\":null,\"witness\":\"first_fit\"}",
            json(solved.resolve("run.json")).getAsJsonArray("feasibility").get(0).toString());
        assertEquals(List.of("RUN_OK","RUN_OK","RUN_OK","RUN_OK"),statuses(solved));

        // No witness rule solves this one, but a search does.
        var gap=run(config("gap",GAP),temp.resolve("out-gap"));
        assertEquals("UNPROVED",json(gap.resolve("run.json")).getAsJsonArray("feasibility").get(0).getAsJsonObject().get("kind").getAsString());
        assertEquals(List.of("NO_PLACEMENT","NO_PLACEMENT","RUN_OK"),statuses(gap));

        // 4, 4 and 4 GiB on two 7 GiB hosts has no placement, although the total fits. The run completes and says so.
        var none=GAP.replace("\"gap\"","\"none\"").replace("9216","7168").replace("\"count\":6","\"count\":3").replace("[2048,3072,4096]","[4096]");
        for(String workers:List.of("1","3")) {
            var previous=System.getProperty("cloudsim.workers");
            try {
                System.setProperty("cloudsim.workers",workers);
                var unsolved=run(config("none",none),temp.resolve("out-none-"+workers));
                var manifest=json(unsolved.resolve("run.json"));
                assertEquals("COMPLETE",manifest.get("state").getAsString());
                assertEquals("replication 0 none of the 7 witness rules placed every VM; round_robin: host 0 ram_mib demand 8192 exceeds capacity 7168",
                    manifest.getAsJsonArray("feasibility").get(0).getAsJsonObject().get("reason").getAsString());
                assertEquals(0,manifest.get("successful_cases").getAsInt()); assertEquals(3,manifest.get("no_placement_cases").getAsInt());
                assertEquals(0,manifest.get("completed_simulations").getAsInt());
                assertEquals(List.of("NO_PLACEMENT","NO_PLACEMENT","NO_PLACEMENT"),statuses(unsolved));
                assertEquals(0,rows(unsolved,"raw/placements.csv",PLACE).size());
            } finally {
                if(previous==null) System.clearProperty("cloudsim.workers"); else System.setProperty("cloudsim.workers",previous);
            }
        }
    }
    @Test void parallelWorkersPublishTheSameScientificRowsAsSerialExecution() throws Exception {
        var previous=System.getProperty("cloudsim.workers");
        try {
            System.setProperty("cloudsim.workers","1");
            var serial=run(config("parallel",REPLICATED),temp.resolve("parallel-1"));
            System.setProperty("cloudsim.workers","3");
            var parallel=run(config("parallel",REPLICATED),temp.resolve("parallel-3"));
            assertEquals(scientific(serial,"raw/cases.csv",CASE,"run_id","allocation_wall_ns"),
                scientific(parallel,"raw/cases.csv",CASE,"run_id","allocation_wall_ns"));
            assertEquals(scientific(serial,"raw/placements.csv",PLACE,"run_id"),
                scientific(parallel,"raw/placements.csv",PLACE,"run_id"));
            assertEquals(scientific(serial,"raw/evaluations.csv",TRACE,"run_id"),
                scientific(parallel,"raw/evaluations.csv",TRACE,"run_id"));
            for(int replication=0;replication<2;replication++) assertEquals(
                Files.readString(serial.resolve("scenarios/replication-"+replication+".json")),
                Files.readString(parallel.resolve("scenarios/replication-"+replication+".json")));
            assertEquals(3,json(parallel.resolve("run.json")).get("execution_workers").getAsInt());
            assertEquals("COMPLETE",json(parallel.resolve("run.json")).get("state").getAsString());
            try(var files=Files.walk(parallel)) { assertFalse(files.anyMatch(path->path.getFileName().toString().endsWith(".spool"))); }
        } finally {
            if(previous==null) System.clearProperty("cloudsim.workers"); else System.setProperty("cloudsim.workers",previous);
        }
    }
    @Test void searchFreeCampaignsStillGenerateTheirDeclaredReplications() throws Exception {
        var config=ScenarioConfig.load(config("baselines-only",BASELINES));
        assertEquals(List.of("FirstFit","BestFit"),config.algorithms());
        assertNull(config.searchPopulation()); assertNull(config.searchIterations());
        assertEquals(0,config.evaluationBudget());
        var key=new Profile.CaseKey("scenario","baselines-only",0,"BestFit",null,null);
        ScenarioSpec spec=config.specFor(key);
        assertEquals(30.0,spec.referenceSeconds().getFirst());
        assertTrue(config.effective().containsKey("expected.evaluations"));
        assertEquals("2",config.effective().get("expected.evaluations"));
    }
}
