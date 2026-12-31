package org.puneet.cloudsimplus.hiippo.runtime;

import com.google.gson.GsonBuilder;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class ScenarioConfigTest {
    @TempDir Path temp;
    private static final String NAME="[a-z][a-z0-9._-]{0,63}";

    static Map<String,Object> tight() {
        var document=new LinkedHashMap<String,Object>();
        document.put("config_version",1); document.put("name","known-answer-tight"); document.put("master_seed",123456);
        document.put("replications",1); document.put("algorithms",List.of("HO","GA","FirstFit","BestFit"));
        document.put("optimizer",new LinkedHashMap<String,Object>(Map.of("population",10,"iterations",4)));
        var host=new LinkedHashMap<String,Object>();
        host.put("count",2); host.put("pes",2); host.put("mips_per_pe",3000); host.put("ram_mib",8192);
        host.put("bw_mbps",2000); host.put("storage_mib",20000); host.put("idle_w",100); host.put("max_w",200);
        document.put("hosts",new ArrayList<>(List.of(host)));
        var vms=new LinkedHashMap<String,Object>();
        vms.put("count",2); vms.put("pes",new ArrayList<>(List.of(2))); vms.put("mips_per_pe",new ArrayList<>(List.of(3000)));
        vms.put("ram_mib",new ArrayList<>(List.of(8192))); vms.put("bw_mbps",new ArrayList<>(List.of(2000)));
        vms.put("storage_mib",new ArrayList<>(List.of(20000)));
        document.put("vms",vms);
        var workload=new LinkedHashMap<String,Object>();
        workload.put("length_seconds",new LinkedHashMap<String,Object>(Map.of("min",60,"max",60))); workload.put("utilization",1.0); workload.put("release_seconds",0.0);
        document.put("workload",workload);
        return document;
    }
    private static byte[] bytes(Map<String,Object> document) {
        return (new GsonBuilder().setPrettyPrinting().create().toJson(document)+"\n").getBytes(StandardCharsets.UTF_8);
    }
    private static ScenarioConfig resolve(Map<String,Object> document) { return ScenarioConfig.resolve(bytes(document)); }
    private static String message(Map<String,Object> document) {
        return assertThrows(IllegalArgumentException.class,()->resolve(document)).getMessage();
    }
    private void rejects(String expected,java.util.function.Consumer<Map<String,Object>> mutate) {
        var document=tight(); mutate.accept(document); assertEquals(expected,message(document));
    }
    private void rejectsText(String expectedPrefix,String text) {
        var error=assertThrows(IllegalArgumentException.class,()->ScenarioConfig.resolve(text.getBytes(StandardCharsets.UTF_8)));
        assertTrue(error.getMessage().startsWith(expectedPrefix),error.getMessage());
    }
    @SuppressWarnings("unchecked") private static Map<String,Object> host(Map<String,Object> document) {
        return (Map<String,Object>)((List<?>)document.get("hosts")).get(0);
    }
    @SuppressWarnings("unchecked") private static Map<String,Object> map(Map<String,Object> document,String key) {
        return (Map<String,Object>)document.get(key);
    }
    private static void algorithms(Map<String,Object> document,String... names) {
        document.put("algorithms",new ArrayList<>(List.of(names)));
    }

    static Map<String,Object> listedVm(int pes,int mips,int ram,int bw,int storage,int seconds) {
        var vm=new LinkedHashMap<String,Object>(); vm.put("pes",pes); vm.put("mips_per_pe",mips); vm.put("ram_mib",ram);
        vm.put("bw_mbps",bw); vm.put("storage_mib",storage); vm.put("length_seconds",seconds); return vm;
    }
    /** Two hosts of 2 PE x 3000 MIPS and 8192 MiB; the second entry is the one the cases below change. */
    private static Map<String,Object> listed() {
        var document=tight(); var web=listedVm(1,2000,4096,500,5000,60); web.put("count",2); web.put("label","web");
        document.put("vms",new ArrayList<>(List.of(listedVm(2,3000,8192,1000,20000,120),web)));
        map(document,"workload").remove("length_seconds"); return document;
    }
    private static void rejectsListed(String expected,java.util.function.Consumer<Map<String,Object>> mutate) {
        var document=listed(); mutate.accept(document); assertEquals(expected,message(document));
    }
    @SuppressWarnings("unchecked") private static Map<String,Object> second(Map<String,Object> document) {
        return (Map<String,Object>)((List<?>)document.get("vms")).get(1);
    }
    /** The same sentences are pinned in test_scenario_runner.py. */
    @Test void listedVmsAreCheckedEntryByEntry() {
        rejectsListed("unknown field: vms[1].bogus",d->second(d).put("bogus",1));
        rejectsListed("vms[1].count must be an integer from 1 to 100000",d->second(d).put("count",0));
        rejectsListed("total VM count must be from 1 to 100000",d->second(d).put("count",100000));
        rejectsListed("vms[1].label must be a string matching [A-Za-z0-9][A-Za-z0-9 ._:/-]{0,63}",d->second(d).put("label","a,b"));
        rejectsListed("vms[1].pes must be an integer from 1 to 2147483647",d->second(d).put("pes",0));
        rejectsListed("vms[1].mips_per_pe value 1001 must be a multiple of 8: the 0.125 s event interval must stay exact",d->second(d).put("mips_per_pe",1001));
        rejectsListed("vms[1].ram_mib value 8193 exceeds every host class ram_mib (8192)",d->second(d).put("ram_mib",8193));
        rejectsListed("vms[1].length_seconds must be an integer from 1 to 1440",d->second(d).put("length_seconds",1441));
        for(String field:List.of("pes","mips_per_pe","ram_mib","bw_mbps","storage_mib"))
            rejectsListed("vms[1]."+field+" must be an integer from 1 to 2147483647",d->second(d).remove(field));
        rejectsListed("vms[1].length_seconds must be an integer from 1 to 1440",d->second(d).remove("length_seconds"));
        rejectsListed("vms.count must be an integer from 1 to 100000",d->d.put("vms",List.of()));
        rejectsListed("vms[0] must be an object",d->d.put("vms",List.of(5)));
        rejectsListed("workload.length_seconds is unused: every listed VM declares its own length_seconds",d->map(d,"workload").put("length_seconds",List.of(60)));
        rejectsListed("workload must be an object with utilization and release_seconds",d->d.remove("workload"));
        rejectsListed("workload.utilization must be a number from 0.01 to 1 with at most 2 decimals: the part of its CPU that every VM uses all the time",d->map(d,"workload").put("utilization",1.5));
    }
    @Test void listedVmsReachTheScenarioUnchangedAndUseNoRandomness() {
        var document=listed(); document.put("replications",2); var config=resolve(document);
        assertEquals(3,config.vmCount()); assertEquals("60,120",config.effective().get("workload.length.seconds"));
        var first=config.specFor(new Profile.CaseKey("scenario","known-answer-tight",0,"HO",10,4)); var second=config.specFor(new Profile.CaseKey("scenario","known-answer-tight",1,"HO",10,4));
        assertEquals(List.of(new org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec.VmSpec(0,2,3000,8192,1000,20000),
            new org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec.VmSpec(1,1,2000,4096,500,5000),
            new org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec.VmSpec(2,1,2000,4096,500,5000)),first.inputs().vms());
        assertEquals(List.of(360000L,120000L,120000L),first.inputs().cloudlets().stream().map(c->c.lengthMi()).toList());
        assertEquals(first.fingerprint(),second.fingerprint()); assertNotEquals(first.inputs().seeds(),second.inputs().seeds());
    }

    @Test void everyDeclarationRuleProducesItsExactMessage() {
        rejects("config_version must be the integer 1",d->d.put("config_version",2));
        rejects("config_version must be the integer 1",d->d.remove("config_version"));
        rejects("config_version must be the integer 1",d->d.put("config_version","1"));
        rejects("name must be a string matching "+NAME,d->d.put("name","Bad Name"));
        rejects("name must be a string matching "+NAME,d->d.put("name","1leading"));
        rejects("name must be a string matching "+NAME,d->d.remove("name"));
        rejects("master_seed must be a signed 64-bit integer",d->d.put("master_seed",1.5));
        rejects("master_seed must be a signed 64-bit integer",d->d.put("master_seed","123456"));
        rejects("master_seed must be a signed 64-bit integer",d->d.put("master_seed",new java.math.BigDecimal("9223372036854775808")));
        rejects("master_seed must be a signed 64-bit integer",d->d.remove("master_seed"));
        rejects("replications must be an integer from 1 to 10000",d->d.put("replications",0));
        rejects("replications must be an integer from 1 to 10000",d->d.put("replications",10001));
        rejects("algorithms must be a non-empty array without duplicates, drawn from HO,GA,FirstFit,BestFit,Greedy,GreedyDecreasing,RandomSearch,RandomRepair,RuleStartHO,Given",d->algorithms(d));
        rejects("algorithms must be a non-empty array without duplicates, drawn from HO,GA,FirstFit,BestFit,Greedy,GreedyDecreasing,RandomSearch,RandomRepair,RuleStartHO,Given",d->algorithms(d,"HO","HO"));
        rejects("algorithms must be a non-empty array without duplicates, drawn from HO,GA,FirstFit,BestFit,Greedy,GreedyDecreasing,RandomSearch,RandomRepair,RuleStartHO,Given",d->algorithms(d,"Random"));
        rejects("optimizer is required when a search algorithm is configured",d->d.remove("optimizer"));
        rejects("optimizer is required when a search algorithm is configured",d->d.put("optimizer",5));
        rejects("optimizer is unused: no search algorithm is configured",d->algorithms(d,"FirstFit","BestFit"));
        rejects("optimizer.population must be an even integer of at least 2",d->map(d,"optimizer").put("population",3));
        rejects("optimizer.population must be an even integer of at least 2",d->map(d,"optimizer").put("population",0));
        rejects("optimizer.iterations must be an integer of at least 1",d->map(d,"optimizer").put("iterations",0));
        rejects("optimizer.iterations must be an integer of at least 1",d->map(d,"optimizer").remove("iterations"));
        rejects("evaluation budget must not exceed 2147483647",d->{
            map(d,"optimizer").put("population",2147483646); map(d,"optimizer").put("iterations",2147483647); });
        rejects("hosts must be an array of at most 16 classes",d->{
            var classes=(List<Object>)d.get("hosts"); while(classes.size()<17) classes.add(new LinkedHashMap<String,Object>((Map<String,Object>)classes.get(0))); });
        rejects("hosts must be an array of at most 16 classes",d->d.put("hosts",Map.of("count",1)));
        rejects("total host count must be from 1 to 100000",d->d.put("hosts",new ArrayList<>()));
        rejects("hosts[0].count must be an integer from 1 to 100000",d->host(d).put("count",0));
        rejects("hosts[0].pes must be an integer from 1 to 2147483647",d->host(d).put("pes",0));
        rejects("hosts[0].mips_per_pe must be an integer from 1 to 2147483647",d->host(d).remove("mips_per_pe"));
        rejects("hosts[0].idle_w must be an integer from 1 to 2147483647",d->host(d).put("idle_w",0));
        rejects("hosts[0].max_w must be an integer from 100 to 2147483647",d->host(d).put("max_w",99));
        rejects("vms.count must be an integer from 1 to 100000",d->map(d,"vms").put("count",0));
        rejects("vms.count must be an integer from 1 to 100000",d->d.remove("vms"));
        rejects("vms.ram_mib must be a non-empty non-decreasing integer list or a min/max integer range",d->map(d,"vms").put("ram_mib",new ArrayList<>()));
        rejects("vms.ram_mib must be a non-empty non-decreasing integer list or a min/max integer range",d->map(d,"vms").put("ram_mib",new ArrayList<>(List.of(2048,1024))));
        rejects("vms.ram_mib must be a non-empty non-decreasing integer list or a min/max integer range",d->map(d,"vms").put("ram_mib",new LinkedHashMap<String,Object>(Map.of("min",30,"max",10))));
        rejects("vms.ram_mib must be a non-empty non-decreasing integer list or a min/max integer range",d->map(d,"vms").put("ram_mib",new LinkedHashMap<String,Object>(Map.of("min",1024))));
        rejects("vms.ram_mib must be a non-empty non-decreasing integer list or a min/max integer range",d->map(d,"vms").put("ram_mib","1024"));
        rejects("unknown field: vms.ram_mib.minimum",d->map(d,"vms").put("ram_mib",new LinkedHashMap<String,Object>(Map.of("minimum",1024,"max",2048))));
        rejects("vms.pes must not declare more than 4096 values",d->{
            var values=new ArrayList<Object>(); for(int i=0;i<4097;i++) values.add(1); map(d,"vms").put("pes",values); });
        rejects("vms.pes must not declare more than 4096 values",d->
            map(d,"vms").put("pes",new LinkedHashMap<String,Object>(Map.of("min",1,"max",2147483647))));
        rejects("vms.ram_mib must not declare more than 4096 values",d->
            map(d,"vms").put("ram_mib",new LinkedHashMap<String,Object>(Map.of("min",1,"max",100000))));
        rejects("vms.mips_per_pe value 1500 must be a multiple of 8: the 0.125 s event interval must stay exact",d->map(d,"vms").put("mips_per_pe",new ArrayList<>(List.of(1500))));
        rejects("vms.pes value 4 exceeds every host class pes (2)",d->map(d,"vms").put("pes",new ArrayList<>(List.of(4))));
        rejects("workload.length_seconds must be a non-empty non-decreasing integer list or a min/max integer range from 1 to 1440",d->map(d,"workload").put("length_seconds",new ArrayList<>()));
        rejects("workload.length_seconds must be a non-empty non-decreasing integer list or a min/max integer range from 1 to 1440",d->map(d,"workload").put("length_seconds",new ArrayList<>(List.of(0))));
        rejects("workload.length_seconds must be a non-empty non-decreasing integer list or a min/max integer range from 1 to 1440",d->map(d,"workload").put("length_seconds",new ArrayList<>(List.of(1441))));
        rejects("workload.length_seconds must be a non-empty non-decreasing integer list or a min/max integer range from 1 to 1440",d->map(d,"workload").put("length_seconds",new LinkedHashMap<String,Object>(Map.of("min",120,"max",30))));
        rejects("workload.utilization must be a number from 0.01 to 1 with at most 2 decimals: the part of its CPU that every VM uses all the time",d->map(d,"workload").put("utilization",1.5));
        rejects("workload.utilization must be a number from 0.01 to 1 with at most 2 decimals: the part of its CPU that every VM uses all the time",d->map(d,"workload").remove("utilization"));
        rejects("workload.release_seconds must be 0.0: a single simultaneous release is the only simulated model",d->map(d,"workload").put("release_seconds",1.0));
        rejects("workload.release_seconds must be 0.0: a single simultaneous release is the only simulated model",d->map(d,"workload").remove("release_seconds"));
        rejects("vms.count multiplied by total host count must not exceed 2147483647",d->{
            map(d,"vms").put("count",100000); host(d).put("count",100000); host(d).put("ram_mib",2147483647); });
        rejects("total expected evaluations must not exceed 2147483647",d->{
            d.put("replications",10000); map(d,"optimizer").put("population",2); map(d,"optimizer").put("iterations",357913940); });
        rejects("a VM's workload length in MI does not fit a signed 64-bit integer",d->{
            host(d).put("count",1); host(d).put("pes",4000000); host(d).put("mips_per_pe",2147483640); host(d).put("ram_mib",65536);
            host(d).put("bw_mbps",20000); host(d).put("storage_mib",2000000);
            map(d,"vms").put("count",1); map(d,"vms").put("pes",new ArrayList<>(List.of(4000000)));
            map(d,"workload").put("length_seconds",new ArrayList<>(List.of(1440)));
            map(d,"vms").put("mips_per_pe",new ArrayList<>(List.of(2147483640))); });
    }
    @Test void malformedDocumentsAreRejectedBeforeAnyValueRule() {
        rejects("unknown field: hosts[0].bogus",d->host(d).put("bogus",1));
        rejects("unknown field: vms.pes.bogus",d->map(d,"vms").put("pes",new LinkedHashMap<String,Object>(Map.of("min",2,"max",2,"bogus",1))));
        rejects("unknown field: vms.bogus",d->map(d,"vms").put("bogus",1));
        rejects("unknown field: optimizer.bogus",d->map(d,"optimizer").put("bogus",1));
        rejects("unknown field: workload.bogus",d->map(d,"workload").put("bogus",1));
        rejectsText("unknown field: bogus",new String(bytes(tight()),StandardCharsets.UTF_8).replace("\"name\": \"known-answer-tight\",","\"name\": \"known-answer-tight\",\n  \"bogus\": 3,"));
        rejectsText("unknown field: hosts[0].bogus",new String(bytes(tight()),StandardCharsets.UTF_8).replace("\"count\": 2,","\"count\": 2,\n    \"bogus\": 1,"));
        rejectsText("duplicate field: name",new String(bytes(tight()),StandardCharsets.UTF_8).replace("\"name\": \"known-answer-tight\",","\"name\": \"known-answer-tight\",\n  \"name\": \"again\","));
        rejectsText("invalid JSON: ","{\"config_version\": 1, \"master_seed\": NaN}");
        rejectsText("invalid JSON: ","{\"config_version\": 1}{}");
        rejectsText("invalid JSON: ","[1, 2]");
        rejectsText("invalid JSON: ","{\"config_version\": 1,}");
        rejectsText("invalid JSON: remove the byte order mark","\uFEFF"+new String(bytes(tight()),StandardCharsets.UTF_8));
        var error=assertThrows(IllegalArgumentException.class,()->ScenarioConfig.resolve("{\"name\": \"\u00f8\",}".getBytes(StandardCharsets.ISO_8859_1)));
        assertTrue(error.getMessage().startsWith("config must contain valid UTF-8"),error.getMessage());
    }
    @Test void resolutionCanonicalizesRangesAlgorithmsAndDefaults() {
        var document=tight();
        document.remove("algorithms");
        map(document,"vms").put("ram_mib",new LinkedHashMap<String,Object>(Map.of("min",1024,"max",1027)));
        map(document,"workload").put("length_seconds",new LinkedHashMap<String,Object>(Map.of("min",30,"max",32)));
        var config=resolve(document);
        assertEquals(List.of("HO","GA","FirstFit","BestFit"),config.algorithms());
        assertEquals(List.of(1024L,1025L,1026L,1027L),config.generationSpec().vms().ramMiB());
        assertEquals(List.of(30,31,32),config.generationSpec().workload().lengthSeconds());
        assertEquals(Integer.valueOf(10),config.population()); assertEquals(Integer.valueOf(4),config.iterations());
        assertTrue(config.canonicalJson().replaceAll("\\s+"," ").contains("\"length_seconds\": [ 30, 31, 32 ]"),config.canonicalJson());
        assertEquals(64,config.configSha256().length());
        assertArrayEquals(bytes(document),config.request().bytes());

        var ordered=tight(); algorithms(ordered,"BestFit","HO","FirstFit");
        assertEquals(List.of("HO","FirstFit","BestFit"),resolve(ordered).algorithms());

        var weighted=tight(); map(weighted,"workload").put("length_seconds",new ArrayList<>(List.of(30,30,60)));
        assertEquals(List.of(30,30,60),resolve(weighted).generationSpec().workload().lengthSeconds());

        var baselines=tight(); algorithms(baselines,"BestFit","FirstFit"); baselines.remove("optimizer");
        var only=resolve(baselines);
        assertNull(only.population()); assertEquals(2,only.expectedCases()); assertEquals(2,only.expectedEvaluations());
        assertEquals(0,only.evaluationBudget());
        assertFalse(only.effective().containsKey("evaluation.budget"));
        assertFalse(only.effective().containsKey("optimizer.population"));
        assertFalse(only.canonicalJson().contains("\"optimizer\""));
    }
    @Test void effectiveMapAndCanonicalKeyOrderAreComplete() {
        var config=resolve(tight());
        var expected=new TreeMap<String,String>();
        expected.put("profile","scenario"); expected.put("experiment.kind","static_scenario"); expected.put("scenario.schema.version","3");
        expected.put("experiment.phase","scenario"); expected.put("config.name","known-answer-tight"); expected.put("config.sha256",config.configSha256());
        expected.put("master.seed","123456"); expected.put("replication.count","1"); expected.put("algorithms","HO,GA,FirstFit,BestFit");
        expected.put("objective.kind","power"); expected.put("objective.version","1");
        expected.put("objective.weights.power","1.0"); expected.put("objective.weights.utilization","0.0");
        expected.put("objective.normalization.power","sum_host_max_w");
        expected.put("objective.normalization.power_max_w_sum","400");
        expected.put("objective.normalization.utilization","reserved_peak_fraction");
        expected.put("objective.sla.model","unsupported_constant_full"); expected.put("power.unused_hosts","off");
        expected.put("vm.count","2"); expected.put("host.count","2"); expected.put("host.classes","1");
        expected.put("expected.cases","4"); expected.put("expected.evaluations","262"); expected.put("evaluation.budget","130");
        expected.put("optimizer.population","10"); expected.put("optimizer.iterations","4");
        expected.put("utilization.model","constant_full"); expected.put("utilization.value","1.0");
        expected.put("workload.length.seconds","60,60");
        assertEquals(expected,config.effective());
        assertEquals(130,config.evaluationBudget());
        assertEquals(2,config.vmCount()); assertEquals(2,config.hostCount()); assertEquals(1,config.hostClassCount());
        assertEquals("CONSTRUCTIBLE",config.feasibility().getFirst().kind());
        assertNull(config.feasibility().getFirst().reason());
        assertTrue(config.canonicalJson().replaceAll("\\s+"," ").contains(
            "\"objective\": { \"kind\": \"power\", \"version\": 1, \"weights\": { \"power\": 1.0, \"utilization\": 0.0 },"),
            config.canonicalJson());
        var document=new LinkedHashMap<String,Object>(tight());
        document.put("config_version",1); document.put("name","heterogeneous-hosts");
        var canonical=resolve(document).canonicalJson();
        var order=List.of("config_version","name","master_seed","replications","algorithms","objective","kind","version","weights",
            "power","utilization","normalization","power_max_w_sum","unused_hosts","optimizer","population","iterations","hosts","count","pes",
            "mips_per_pe","ram_mib","bw_mbps","storage_mib","idle_w","max_w","vms","workload","length_seconds","utilization","release_seconds");
        int previous=-1;
        for(String key:order) {
            int index=canonical.indexOf("\""+key+"\"",previous+1);
            assertTrue(index>previous,key+" must follow its predecessor in the canonical document");
            previous=index;
        }
        assertTrue(canonical.contains("\"utilization\": 1.0"),canonical);
        assertTrue(canonical.contains("\"release_seconds\": 0.0"),canonical);
    }
    @Test void unusedHostsAreOffUnlessDeclaredIdleAndTheChoiceIsRecorded() {
        for(Object invalid:List.of("on","Idle","",true,0,List.of("idle"))) rejects("unused_hosts must be off or idle",d->d.put("unused_hosts",invalid));
        var omitted=resolve(tight()); var off=tight(); off.put("unused_hosts","off"); var idle=tight(); idle.put("unused_hosts","idle");
        var key=new Profile.CaseKey("scenario","known-answer-tight",0,"HO",10,4);
        assertEquals(omitted.canonicalJson(),resolve(off).canonicalJson());
        assertEquals(omitted.specFor(key),resolve(off).specFor(key));
        assertTrue(omitted.canonicalJson().contains("\"unused_hosts\": \"off\"")); assertTrue(resolve(idle).canonicalJson().contains("\"unused_hosts\": \"idle\""));
        assertEquals("idle",resolve(idle).effective().get("power.unused_hosts"));
        var spec=resolve(idle).specFor(key); assertEquals(omitted.specFor(key).inputs(),spec.inputs());
        assertTrue(omitted.specFor(key).canonicalText().contains("power_policy,used_on_until_horizon\n"));
        assertTrue(spec.canonicalText().contains("power_policy,all_on_until_horizon\n"));
        assertNotEquals(omitted.specFor(key).fingerprint(),spec.fingerprint());
    }
    @Test void objectivesAreVersionedValidatedAndRecorded() {
        var defaults=resolve(tight());
        assertEquals("power",defaults.objective().kindName());
        assertEquals(1.0,defaults.objective().powerWeight()); assertEquals(0.0,defaults.objective().utilizationWeight());
        assertEquals(400,defaults.powerMaxWSum());

        var utilization=tight(); utilization.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","utilization")));
        var selected=resolve(utilization);
        assertEquals("utilization",selected.objective().kindName()); assertEquals(0.0,selected.objective().powerWeight());
        assertEquals(1.0,selected.objective().utilizationWeight());
        assertTrue(selected.canonicalJson().contains("\"kind\": \"utilization\""));

        var weights=new LinkedHashMap<String,Object>(); weights.put("power",0.4); weights.put("utilization",0.6);
        var weighted=tight(); weighted.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",weights)));
        var combined=resolve(weighted);
        assertEquals("weighted",combined.objective().kindName()); assertEquals(0.4,combined.objective().powerWeight());
        assertEquals(0.6,combined.objective().utilizationWeight());
        assertEquals("0.4",combined.effective().get("objective.weights.power"));
        assertEquals("0.6",combined.effective().get("objective.weights.utilization"));

        rejects(ScenarioConfig.SLA_UNSUPPORTED,d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","sla"))));
        rejects("objective must be an object with a kind",d->d.put("objective","power"));
        rejects("unknown field: objective.bogus",d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","power","bogus",1))));
        rejects("objective.kind must be one of power,utilization,sla,weighted",d->d.put("objective",new LinkedHashMap<String,Object>(Map.of())));
        rejects("objective.kind must be one of power,utilization,sla,weighted",d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","energy"))));
        rejects("objective.weights is only valid when objective.kind is weighted",
            d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","power","weights",weights))));
        rejects("objective.weights is required when objective.kind is weighted",
            d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted"))));
        rejects("objective.weights is required when objective.kind is weighted",
            d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",1))));
        rejects("unknown field: objective.weights.bogus",d->{
            var bad=new LinkedHashMap<String,Object>(Map.of("power",0.5,"utilization",0.5,"bogus",0));
            d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",bad))); });
        rejects("objective.weights.sla is unsupported: constant full utilization cannot predict SLA differences",d->{
            var bad=new LinkedHashMap<String,Object>(Map.of("power",0.5,"utilization",0.5,"sla",0));
            d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",bad))); });
        var malformed="objective.weights must contain power and utilization numbers from 0.0 to 1.0 whose sum is exactly 1.0";
        rejects(malformed,d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",Map.of("power",0.5)))));
        rejects(malformed,d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",Map.of("power",0.4,"utilization",0.4)))));
        rejects(malformed,d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",Map.of("power",-0.1,"utilization",1.1)))));
        rejects(malformed,d->d.put("objective",new LinkedHashMap<String,Object>(Map.of("kind","weighted","weights",Map.of("power",0.6,"utilization",0.5)))));
        rejects("total host PE count must not exceed 4000000",d->{host(d).put("count",1); host(d).put("pes",4000001);});
        rejects("total host PE count must not exceed 4000000",d->{host(d).put("count",2); host(d).put("pes",2000001);});
    }
    @Test void knownAnswerPresetsClassifyAsDocumented() {
        assertEquals("CONSTRUCTIBLE",resolve(tight()).feasibility().getFirst().kind());
        var infeasible=tight(); infeasible.put("name","known-answer-infeasible");
        host(infeasible).put("count",1); host(infeasible).put("pes",4); host(infeasible).put("ram_mib",4096);
        host(infeasible).put("bw_mbps",1000); host(infeasible).put("storage_mib",10000);
        map(infeasible,"vms").put("pes",new ArrayList<>(List.of(1)));
        map(infeasible,"vms").put("ram_mib",new ArrayList<>(List.of(4096)));
        map(infeasible,"vms").put("bw_mbps",new ArrayList<>(List.of(1000)));
        map(infeasible,"vms").put("storage_mib",new ArrayList<>(List.of(10000)));
        var result=resolve(infeasible).feasibility().getFirst();
        assertEquals("INFEASIBLE_PROVED",result.kind());
        assertEquals("replication 0 total ram_mib demand 8192 exceeds total host ram_mib capacity 4096",result.reason());
        var proved=resolve(infeasible);
        var thrown=assertThrows(ScenarioInfeasible.class,()->proved.specFor(new Profile.CaseKey("scenario","known-answer-infeasible",0,"HO",10,4)));
        assertEquals("SCENARIO_INFEASIBLE",thrown.code()); assertEquals(result.reason(),thrown.getMessage());
    }
    @Test void unreadableAndMissingFilesAreReportedAsIo() {
        var missing=temp.resolve("absent.json");
        var error=assertThrows(IOException.class,()->ScenarioConfig.load(missing));
        assertEquals("config file is missing or unreadable: "+missing,error.getMessage());
        var directory=assertThrows(IOException.class,()->ScenarioConfig.load(temp));
        assertEquals("config file is missing or unreadable: "+temp,directory.getMessage());
        var file=temp.resolve("config.json");
        assertDoesNotThrow(()->Files.write(file,bytes(tight())));
        assertDoesNotThrow(()->ScenarioConfig.load(file).specFor(new Profile.CaseKey("scenario","known-answer-tight",0,"BestFit",null,null)));
        var truncated=temp.resolve("short.json");
        assertDoesNotThrow(()->Files.writeString(truncated,"{\"config_version\": 1"));
        assertTrue(assertThrows(IllegalArgumentException.class,()->ScenarioConfig.load(truncated)).getMessage().startsWith("invalid JSON: "));
    }

    @Test void extremeExponentsAreDecidedHereAndNotByBigDecimal() {
        for(String zero:List.of("0e2147483648","0e2147483649","-0.0E-2147483648","0e"+"9".repeat(1021)))
            assertEquals(0,StrictJson.number(StrictJson.parse(("{\"a\":"+zero+"}").getBytes(StandardCharsets.UTF_8)).get("a")).signum(),zero);
        for(String huge:List.of("1e1000000000","-2.5E-2147483648","1e"+"9".repeat(1021)))
            rejectsText("invalid JSON: number out of range","{\"a\":"+huge+"}");
        rejectsText("unknown field: a","{\"a\":1e999999999}");
        // The Python checker relies on where Gson stops reading a number.
        rejectsText("unknown field: a","{\"a\":"+"9".repeat(1023)+"}");
        rejectsText("invalid JSON: ","{\"a\":"+"9".repeat(1024)+"}");
    }
}
