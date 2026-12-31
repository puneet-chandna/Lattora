package org.puneet.cloudsimplus.hiippo.runtime;

import com.google.gson.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.puneet.cloudsimplus.hiippo.placement.*;
import org.puneet.cloudsimplus.hiippo.scenario.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

/** scripts/test_cpu_sharing.py gives the same cases to the Python model. */
class CpuSharingTest {
    private static final JsonObject CASES=cases();
    @TempDir Path temp;

    private static JsonObject cases() {
        try { return JsonParser.parseString(Files.readString(Path.of("src/test/resources/overcommit.json"))).getAsJsonObject(); }
        catch(java.io.IOException error) { throw new java.io.UncheckedIOException(error); }
    }
    private static List<JsonObject> group(String name) { return CASES.getAsJsonArray(name).asList().stream().map(JsonElement::getAsJsonObject).toList(); }
    /** The numbers go in as text, so that every way to write them is tested. */
    private static ScenarioConfig resolve(JsonObject test) {
        var config=CASES.getAsJsonObject("config").deepCopy();
        for(String key:List.of("hosts","vms")) if(test.has(key)) config.add(key,test.get(key).deepCopy());
        if(test.has("mips_per_pe")) config.getAsJsonArray("vms").get(0).getAsJsonObject().add("mips_per_pe",test.get("mips_per_pe"));
        if(test.has("length_seconds")) config.getAsJsonObject("workload").add("length_seconds",test.get("length_seconds"));       // The VMs are drawn.
        config.getAsJsonObject("workload").addProperty("utilization","UTILIZATION"); config.addProperty("overcommit","OVERCOMMIT");
        String text=config.toString().replace("\"UTILIZATION\"",test.get("utilization").getAsString()).replace("\"OVERCOMMIT\"",test.get("overcommit").getAsString());
        return ScenarioConfig.resolve(text.getBytes(StandardCharsets.UTF_8));
    }
    @Test void goodValuesAndTheirRecord() {
        String plain=ScenarioConfig.resolve(CASES.get("config").toString().getBytes(StandardCharsets.UTF_8)).canonicalJson();
        for(var test:group("good")) {
            var found=resolve(test); String name=test.toString();
            if(test.get("cpu").isJsonNull()) { assertNull(found.cpu(),name); assertEquals(plain,found.canonicalJson(),name); assertEquals(ScenarioConfig.MODEL_LIMITS,found.modelLimits()); continue; }
            int ratio=test.getAsJsonArray("cpu").get(0).getAsInt(), use=test.getAsJsonArray("cpu").get(1).getAsInt();
            assertEquals(new CpuSharing(ratio,use),found.cpu(),name); assertEquals(ScenarioConfig.SHARED_MODEL_LIMITS,found.modelLimits());
            assertEquals(ratio>100,JsonParser.parseString(found.canonicalJson()).getAsJsonObject().has("overcommit"),name);
            assertEquals(use/100.0,JsonParser.parseString(found.canonicalJson()).getAsJsonObject().getAsJsonObject("workload").get("utilization").getAsDouble(),name);
        }
    }
    @Test void wrongValues() {
        for(var test:group("wrong")) assertEquals(test.get("error").getAsString(),
            assertThrows(IllegalArgumentException.class,()->resolve(test),test.toString()).getMessage());
    }
    /** Every use works with every speed, and what a VM uses is never too low and never above what it was promised. */
    @Test void theUsedSpeedIsRoundedUp() {
        for(var entry:CASES.getAsJsonArray("speeds")) {
            var numbers=entry.getAsJsonArray(); assertEquals(numbers.get(2).getAsLong(),CpuSharing.used(numbers.get(0).getAsLong(),CpuSharing.of(100,numbers.get(1).getAsInt())),numbers.toString());
        }
        for(long speed=8;speed<=4000;speed+=8) for(int use=1;use<=100;use++) {
            long used=CpuSharing.used(speed,CpuSharing.of(100,use));
            assertTrue(used%8==0 && used<=speed && 100*used>=speed*use && 100*used<speed*use+800,speed+" at "+use);
        }
    }
    @Test void theLargestNumbers() {
        for(var test:group("largest")) {
            var config=resolve(test); var inputs=ScenarioGenerator.configuredInputs(1,"scenario","x",0,config.generationSpec());
            assertEquals(test.get("needed_mips").getAsLong(),inputs.neededMips(inputs.vms().get(0))); assertEquals(test.get("allowed_pes").getAsLong(),inputs.allowedPes(inputs.hosts().get(0)));
            assertEquals(test.get("length_mi").getAsLong(),inputs.cloudlets().get(0).lengthMi()); assertEquals("CONSTRUCTIBLE",config.feasibility().get(0).kind());
            assertEquals(test.get("power_w").getAsDouble(),PlacementObjective.watts(inputs,BaselinePlanner.bestFit(inputs).orElseThrow().plan()));
        }
    }
    @Test void greedyCountsTheCpuThatTheVmsUse() {
        for(var test:group("greedy")) for(boolean decreasing:new boolean[]{false,true}) {
            var config=resolve(test); var inputs=ScenarioGenerator.configuredInputs(1,"scenario","x",0,config.generationSpec());
            var plan=BaselinePlanner.greedy(inputs,config.objective(),decreasing).orElseThrow().plan();
            assertEquals(test.get("place").toString(),plan.hostIds().toString().replace(" ","")); assertEquals(test.get("power_w").getAsDouble(),PlacementObjective.watts(inputs,plan));
        }
    }
    @Test void aPartOfACoreIsNeverPromised() {
        for(var entry:CASES.getAsJsonArray("allowed")) {
            var numbers=entry.getAsJsonArray(); int cores=numbers.get(0).getAsInt();
            var host=new ScenarioSpec.HostSpec(0,cores,1000,1,1,1,1,1); var one=new ScenarioSpec.VmSpec(0,1,1000,1,1,1);
            var inputs=new ScenarioSpec.Inputs(new ScenarioSpec.SeedMetadata(1,"scenario","x",0,1,1),List.of(host),List.of(one),
                List.of(new ScenarioSpec.CloudletSpec(0,0,1,1)),CpuSharing.of(numbers.get(1).getAsInt(),50));
            assertEquals(numbers.get(2).getAsLong(),inputs.allowedPes(host),numbers.toString());
        }
    }
    @Test void whatIsProvenBeforeARun() {
        for(var test:group("feasibility")) {
            var text=(java.util.function.Function<String,String>)key->test.get(key).isJsonNull()?null:test.get(key).getAsString();
            assertEquals(List.of(new Feasibility.Result(text.apply("kind"),text.apply("reason"),text.apply("witness"))),resolve(test).feasibility());
        }
    }
    /** Three rules, with the simulated energy. No VM is late, also if a host has given out five times its cores. */
    @Test void knownAnswers() throws Exception {
        for(var test:group("known")) {
            var config=resolve(test); var spec=ScenarioGenerator.generateConfigured(config.masterSeed(),"scenario",config.name(),0,config.generationSpec());
            for(var rule:List.of(BaselinePlanner.firstFit(spec.inputs()),BaselinePlanner.bestFit(spec.inputs()),BaselinePlanner.greedy(spec.inputs(),config.objective(),true))) {
                var plan=rule.orElseThrow().plan(); var metrics=NativeMetrics.run(spec,plan);
                assertEquals(test.get("power_w").getAsDouble(),PlacementObjective.watts(spec.inputs(),plan),1e-9,test.toString());
                assertEquals(test.get("energy_j").getAsDouble(),metrics.energyJ(),1e-6,test.toString());
                assertEquals(60,metrics.horizonSeconds()); assertEquals(0,metrics.slaViolations()); assertEquals(10,metrics.completed());
                assertEquals(test.get("hosts_in_use").getAsInt(),new HashSet<>(plan.hostIds()).size(),test.toString());
            }
        }
    }
    @Test void theEvidenceNamesTheSharingOnlyIfThereIsSome() throws Exception {
        var shared=group("known").get(1); var plain=group("known").get(2); var found=new ArrayList<JsonObject>(); var texts=new ArrayList<String>();
        for(var test:List.of(shared,plain)) {
            var config=resolve(test); Path run;
            try(var evidence=ScenarioOutput.create(config,temp.resolve("out"+found.size()))) { run=StaticCampaignRunner.execute(config,evidence); }
            var record=JsonParser.parseString(Files.readString(run.resolve("scenarios/replication-0.json"))).getAsJsonObject();
            found.add(record.getAsJsonObject("inputs")); texts.add(record.get("canonical_text").getAsString());
            assertEquals(test==shared?4:3,JsonParser.parseString(Files.readString(run.resolve("run.json"))).getAsJsonObject().get("scenario_schema_version").getAsInt());
            for(String table:List.of("raw/cases.csv","raw/placements.csv","raw/evaluations.csv","analysis/summary.csv"))
                assertTrue(Files.readAllLines(run.resolve(table)).get(1).startsWith(test==shared?"4,":"3,"),table);
            assertEquals(config.modelLimits(),JsonParser.parseString(Files.readString(run.resolve("run.json"))).getAsJsonObject().get("model_limits").getAsString());
            String effective=Files.readString(run.resolve("effective.properties"));
            assertEquals(test==shared,effective.contains("overcommit.cpu=2.0\n") && effective.contains("utilization.model=constant\nutilization.value=0.5\n"));
            for(String line:Files.readAllLines(run.resolve("raw/cases.csv")).subList(1,10)) assertTrue(line.contains(test==shared?",550.0,":",1000.0,"),line);
        }
        assertEquals("{\"overcommitPercent\":200,\"utilizationPercent\":50}",found.get(0).get("cpu").toString());
        assertEquals(List.of("seeds","hosts","vms","cloudlets"),List.copyOf(found.get(1).keySet()));
        assertTrue(texts.get(0).contains("host_scheduler,VmSchedulerTimeShared\n") && texts.get(0).contains("overcommit_cpu,2.0\n") && texts.get(0).contains("utilization,0.5\n"));
        assertTrue(texts.get(1).contains("host_scheduler,VmSchedulerSpaceShared\n") && !texts.get(1).contains("overcommit"));
    }
    /** Three rules that only matter with overcommit: no VM wider than its host, no use above the host, and the speed of a core. */
    @Test void aHostIsNeverOverloaded() {
        var hosts=List.of(new ScenarioSpec.HostSpec(0,8,2000,100,100,100,1,1),new ScenarioSpec.HostSpec(1,16,1600,100,100,100,1,1));
        var vms=List.of(new ScenarioSpec.VmSpec(0,12,800,1,1,1),new ScenarioSpec.VmSpec(1,8,2000,1,1,1),new ScenarioSpec.VmSpec(2,1,800,1,1,1));
        var work=vms.stream().map(vm->new ScenarioSpec.CloudletSpec(vm.id(),vm.id(),vm.pes(),800)).toList();
        var ledger=new PlacementLedger(new ScenarioSpec.Inputs(new ScenarioSpec.SeedMetadata(1,"scenario","x",0,1,1),hosts,vms,work,new CpuSharing(400,100)));
        assertFalse(ledger.canPlace(0,0),"12 cores never fit on 8, although 32 may be given out"); assertTrue(ledger.canPlace(0,1));
        assertFalse(ledger.canPlace(1,1),"too slow"); ledger.place(1,0);
        assertFalse(ledger.canPlace(2,0),"9 of 32 cores, but the CPU is in full use");
        assertTrue(ledger.canPlace(2,1));
    }
}
