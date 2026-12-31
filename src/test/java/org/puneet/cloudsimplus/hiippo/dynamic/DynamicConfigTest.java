package org.puneet.cloudsimplus.hiippo.dynamic;

import com.google.gson.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.function.Consumer;
import static org.junit.jupiter.api.Assertions.*;

class DynamicConfigTest {
    @TempDir Path temp;
    private static final String HEADER=DynamicRuns.TRACE_HEADER;
    private static final String GENERATE="""
        {"config_version":1,"name":"valid","master_seed":1,"replications":2,"horizon_ms":100000,"unused_hosts":"off","arrival_rule":"Greedy","max_wait_ms":0,
         "replanners":["None","Drain"],"replan_every_ms":10000,"max_moves_per_round":4,"move_price_j_per_gib":0,"migration_slowdown_percent":0,
         "hosts":[{"count":2,"pes":4,"mips_per_pe":1000,"ram_mib":4096,"bw_mbps":1000,"storage_mib":10000,"idle_w":100,"max_w":100,"migration_mib_per_s":100,"boot_ms":0,"boot_w":0}],
         "generate":{"vms":3,"gap_ms":[0],"run_ms":{"min":1,"max":1},"pes":[2,1],"mips_per_pe":[1000],"ram_mib":[512],"bw_mbps":[10],"storage_mib":[10]}}
        """;
    private static JsonObject generated() { return JsonParser.parseString(GENERATE).getAsJsonObject(); }
    private static JsonObject supplied() {
        var document=generated(); document.remove("generate"); document.addProperty("replications",1);
        document.add("trace",JsonParser.parseString("{\"file\":\"vms.csv\"}")); return document;
    }
    private static JsonObject none(JsonObject document) {
        for(String key:List.of("replan_every_ms","max_moves_per_round","move_price_j_per_gib","migration_slowdown_percent")) document.remove(key);
        document.add("replanners",JsonParser.parseString("[\"None\"]")); return document;
    }
    private static JsonObject host(JsonObject document) { return document.getAsJsonArray("hosts").get(0).getAsJsonObject(); }
    private DynamicConfig load(String text) throws IOException {
        return DynamicConfig.load(Files.writeString(temp.resolve("config.json"),text));
    }
    private void rejects(String field,String text) {
        String message=assertThrows(IllegalArgumentException.class,()->load(text),field).getMessage();
        assertTrue(message.contains(field),message);
    }
    private void rejects(String field,Consumer<JsonObject> change) {
        var document=generated(); change.accept(document); rejects(field,document.toString());
    }
    private void sets(String field,String... values) { for(String value:values) rejects(field,d->d.add(field,JsonParser.parseString(value))); }
    private void setsHost(String field,String... values) { for(String value:values) rejects("hosts[0]."+field,d->host(d).add(field,JsonParser.parseString(value))); }
    private void setsGenerate(String field,String... values) {
        for(String value:values) rejects("generate."+field,d->d.getAsJsonObject("generate").add(field,JsonParser.parseString(value)));
    }

    @Test void readsLikeAScenarioDocument() throws Exception {
        assertEquals(2,load(GENERATE).replications());
        rejects("duplicate field: name",GENERATE.replace("\"name\":\"valid\"","\"name\":\"valid\",\"name\":\"valid\""));
        rejects("overcommit is only possible in a scenario: in a dynamic experiment every VM uses all of its CPU",d->d.add("overcommit",new Gson().toJsonTree(Map.of("cpu",2))));
        rejects("placement.cpu_overload is only possible in a scenario: in a dynamic experiment Lattora chooses every host and never overloads one",d->d.add("placement",new Gson().toJsonTree(Map.of("cpu_overload",2))));
        rejects("unknown field: placement",d->d.add("placement",new Gson().toJsonTree(Map.of("file","x"))));
        rejects("unknown field: bogus",d->d.addProperty("bogus",1));
        rejects("unknown field: hosts[0].bogus",d->host(d).addProperty("bogus",1));
        rejects("unknown field: generate.bogus",d->d.getAsJsonObject("generate").addProperty("bogus",1));
        rejects("invalid JSON",GENERATE+"{}"); rejects("invalid JSON","[]"); rejects("invalid JSON","");
        Files.write(temp.resolve("bytes.json"),new byte[]{(byte)0xff});
        assertThrows(IllegalArgumentException.class,()->DynamicConfig.load(temp.resolve("bytes.json")));
        assertThrows(IOException.class,()->DynamicConfig.load(temp.resolve("missing.json")));
        // As in a scenario document, 100000.0 and 1e5 are whole numbers.
        assertEquals(100000,load(GENERATE.replace("\"horizon_ms\":100000","\"horizon_ms\":1e5")).horizonMs());
    }
    @Test void namesEveryBadTopLevelField() {
        sets("config_version","0","2","\"1\"","null","1.5"); sets("name","\"\"","\"Upper\"","1","null"); sets("master_seed","9223372036854775808","1.5","null","true");
        sets("replications","0","1001","null"); sets("horizon_ms","0","2678400001","null"); sets("unused_hosts","null","\"on\"","true");
        sets("arrival_rule","null","\"HO\""); sets("max_wait_ms","-1","2678400001","null");
        sets("replanners","null","[]","[\"Drain\"]","[\"None\",\"None\"]","[\"None\",\"RandomRepair\"]","[\"None\",null]","\"None\"","[\"None\",1]");
        sets("replan_every_ms","null","999","86400001"); sets("max_moves_per_round","null","0","1001"); sets("move_price_j_per_gib","null","-1","1000000001");
        sets("migration_slowdown_percent","-1","91","\"10\""); sets("hosts","null","[]","{}","[1]");
        // 10000 rounds are allowed, 10001 are not.
        rejects("replan_every_ms",d->{ d.addProperty("replan_every_ms",1000); d.addProperty("horizon_ms",10001001); });
        assertDoesNotThrow(()->load(GENERATE.replace("\"replan_every_ms\":10000","\"replan_every_ms\":1000").replace("\"horizon_ms\":100000","\"horizon_ms\":10001000")));
        rejects("trace",d->d.remove("generate")); rejects("trace",d->d.add("trace",JsonParser.parseString("{\"file\":\"vms.csv\"}")));
    }
    @Test void searchesNeedAnOptimizerWithinTheEvaluationLimit() throws Exception {
        String searches=GENERATE.replace("[\"None\",\"Drain\"]","[\"RuleStartHO\",\"RandomSearch\",\"None\",\"HO\"]");
        String good=searches.replace("\"hosts\"","\"optimizer\":{\"population\":4,\"iterations\":2},\"hosts\"");
        var config=load(good); assertEquals(4,config.population()); assertEquals(2,config.iterations());
        var resolved=JsonParser.parseString(config.resolvedJson()).getAsJsonObject();
        assertEquals("[\"None\",\"HO\",\"RandomSearch\",\"RuleStartHO\"]",resolved.get("replanners").toString()); assertEquals("{\"population\":4,\"iterations\":2}",resolved.get("optimizer").toString());
        rejects("optimizer",searches); rejects("optimizer",searches.replace("\"hosts\"","\"optimizer\":null,\"hosts\""));
        rejects("optimizer is unused",d->d.add("optimizer",JsonParser.parseString("{\"population\":4,\"iterations\":2}")));
        var none=none(generated()); none.add("optimizer",JsonParser.parseString("{\"population\":4,\"iterations\":2}")); rejects("optimizer is unused",none.toString());
        for(String value:List.of("0","3","null","\"4\"","2.5","2147483648")) rejects("optimizer.population",good.replace("\"population\":4","\"population\":"+value));
        for(String value:List.of("0","null","1.5","2147483648")) rejects("optimizer.iterations",good.replace("\"iterations\":2","\"iterations\":"+value));
        rejects("unknown field: optimizer.seed",good.replace("\"iterations\":2","\"iterations\":2,\"seed\":1"));
        // 2 replications, 3 searches and 9 rounds: 39768212 evaluations per round are allowed, 39768218 are not.
        assertDoesNotThrow(()->load(good.replace("\"population\":4","\"population\":2").replace("\"iterations\":2","\"iterations\":6628035")));
        rejects("optimizer",good.replace("\"population\":4","\"population\":2").replace("\"iterations\":2","\"iterations\":6628036"));
        rejects("optimizer",good.replace("\"population\":4","\"population\":2147483646").replace("\"iterations\":2","\"iterations\":2147483647"));
        // One search must fit even if no round fits in the run.
        String noRound=good.replace("\"replan_every_ms\":10000","\"replan_every_ms\":86400000"); assertNotEquals(good,noRound);
        rejects("in one search",noRound.replace("\"population\":4","\"population\":2147483646"));
    }
    @Test void planningKeysNeedAReplannerAndNullCountsAsMissing() throws Exception {
        for(String key:List.of("replan_every_ms","max_moves_per_round","move_price_j_per_gib","migration_slowdown_percent")) {
            var document=none(generated()); document.add(key,generated().get(key)); rejects(key,document.toString());
            document.add(key,JsonNull.INSTANCE); assertEquals(List.of("None"),load(document.toString()).replanners());
        }
        var config=load(GENERATE.replace("\"migration_slowdown_percent\":0","\"migration_slowdown_percent\":null,\"trace\":null"));
        assertEquals(10,config.slowdownPercent());
        assertEquals(10,JsonParser.parseString(config.resolvedJson()).getAsJsonObject().get("migration_slowdown_percent").getAsInt());
        assertFalse(JsonParser.parseString(config.resolvedJson()).getAsJsonObject().has("trace"));
    }
    @Test void namesEveryBadHostField() {
        setsHost("count","0","1001","null"); setsHost("pes","0","2147483648","null"); setsHost("mips_per_pe","0","null"); setsHost("ram_mib","0","null");
        setsHost("bw_mbps","0","null"); setsHost("storage_mib","0","null"); setsHost("idle_w","0","10001","null"); setsHost("max_w","99","10001","null");
        setsHost("migration_mib_per_s","0","1000001","null"); setsHost("boot_ms","-1","86400001","null"); setsHost("boot_w","-1","10001","null");
        rejects("hosts[0].pes multiplied by mips_per_pe",d->host(d).addProperty("mips_per_pe",250001));
        rejects("hosts",d->{ var hosts=new JsonArray(); for(int i=0;i<17;i++) hosts.add(host(d)); d.add("hosts",hosts); });
        rejects("hosts",d->{ host(d).addProperty("count",501); d.getAsJsonArray("hosts").add(host(d)); });
        // Hosts that stay on never boot.
        rejects("hosts[0].boot_ms",d->d.addProperty("unused_hosts","idle"));
        rejects("hosts[0].boot_w",d->{ d.addProperty("unused_hosts","idle"); host(d).remove("boot_ms"); });
        assertDoesNotThrow(()->load(GENERATE.replace("\"unused_hosts\":\"off\"","\"unused_hosts\":\"idle\"").replace(",\"boot_ms\":0,\"boot_w\":0","")));
    }
    @Test void namesEveryBadGeneratorField() {
        setsGenerate("vms","0","100001","null"); setsGenerate("gap_ms","null","[]","[-1]","[2678400001]","5","{\"min\":0}","{\"min\":2,\"max\":1}","{\"min\":0,\"max\":1,\"step\":1}");
        setsGenerate("run_ms","[0]","[1.5]","[null]","{\"min\":1,\"max\":2147483648}"); 
        for(String key:List.of("pes","mips_per_pe","ram_mib","bw_mbps","storage_mib")) setsGenerate(key,"null","[0]","[2147483648]","{\"min\":0,\"max\":1}");
        rejects("generate.pes",d->{ var values=new JsonArray(); for(int i=0;i<4097;i++) values.add(1); d.getAsJsonObject("generate").add("pes",values); });
        // The widest range that one draw can cover.
        assertDoesNotThrow(()->new Trace.Choice(null,1,2147483647L).draw(new Random(1)));
    }
    @Test void aGeneratedTraceMustPassTheTraceChecks() {
        rejects("trace row 2: pes",d->d.getAsJsonObject("generate").add("pes",JsonParser.parseString("[5]")));
        rejects("trace row 3: arrival_ms",d->d.getAsJsonObject("generate").add("gap_ms",JsonParser.parseString("[60000]")));
        rejects("generated replication 0",d->d.getAsJsonObject("generate").add("ram_mib",JsonParser.parseString("[4097]")));
    }
    @Test void aSuppliedTraceNamesTheBadRowAndField() throws Exception {
        String good="0,0,10,1,1000,512,10,10\n";
        for(var bad:List.of(
            List.of("row 1: the header",""), List.of("row 1: the header",HEADER.trim()), List.of("row 1: the header",HEADER.replace("\n","\r\n")+good),
            List.of("row 1: the header","\ufeff"+HEADER+good), List.of("row 2: vm_id",HEADER), List.of("row 2: vm_id",HEADER+"1,0,10,1,1000,512,10,10\n"),
            List.of("row 3: vm_id",HEADER+good+good), List.of("row 2: storage_mib",HEADER+good.trim()), List.of("row 2: storage_mib",HEADER+good.replace("\n","\r\n")),
            List.of("row 2: storage_mib",HEADER+"0,0,10,1,1000,512,10\n"), List.of("row 2: storage_mib",HEADER+"0,0,10,1,1000,512,10,10,1\n"),
            List.of("row 3: arrival_ms",HEADER+good+"\n"), List.of("row 2: arrival_ms",HEADER+"0,100000,10,1,1000,512,10,10\n"),
            List.of("row 2: arrival_ms",HEADER+"0,00,10,1,1000,512,10,10\n"), List.of("row 2: arrival_ms",HEADER+"0, 0,10,1,1000,512,10,10\n"),
            List.of("row 3: arrival_ms",HEADER+"0,5,10,1,1000,512,10,10\n1,4,10,1,1000,512,10,10\n"), List.of("row 2: run_ms",HEADER+"0,0,0,1,1000,512,10,10\n"),
            List.of("row 2: run_ms",HEADER+"0,0,2678400001,1,1000,512,10,10\n"), List.of("row 2: run_ms",HEADER+"0,0,99999999999999999999,1,1000,512,10,10\n"),
            List.of("row 2: pes",HEADER+"0,0,10,-1,1000,512,10,10\n"), List.of("row 2: pes",HEADER+"0,0,10,\u0661,1000,512,10,10\n"), List.of("row 2: pes",HEADER+"0,0,10,\"1\",1000,512,10,10\n"),
            List.of("row 2: pes",HEADER+"0,0,10,5,1,512,10,10\n"), List.of("row 2: mips_per_pe",HEADER+"0,0,10,1,1001,512,10,10\n"),
            List.of("row 2: ram_mib",HEADER+"0,0,10,1,1000,4097,10,10\n"), List.of("row 2: bw_mbps",HEADER+"0,0,10,1,1000,512,1001,10\n"), List.of("row 2: storage_mib",HEADER+"0,0,10,1,1000,512,10,10001\n"))) {
            Files.writeString(temp.resolve("vms.csv"),bad.get(1),StandardCharsets.UTF_8); rejects("trace "+bad.get(0),supplied().toString());
        }
        Files.writeString(temp.resolve("vms.csv"),HEADER+good);
        assertEquals(List.of(new Vm(0,0,10,1,1000,512,10,10)),load(supplied().toString()).trace(0).vms());
        // Each value fits one of the hosts, but no host fits them all.
        var mixed=supplied(); var big=host(mixed).deepCopy(); big.addProperty("ram_mib",8192); big.addProperty("pes",1); mixed.getAsJsonArray("hosts").add(big);
        Files.writeString(temp.resolve("vms.csv"),HEADER+"0,0,10,2,1000,8192,10,10\n"); rejects("trace row 2: pes, mips_per_pe, ram_mib",mixed.toString());
        var many=new StringBuilder(HEADER); for(int id=0;id<=100000;id++) many.append(id).append(",0,10,1,1000,512,10,10\n");
        Files.writeString(temp.resolve("vms.csv"),many); rejects("trace row 100002: vm_id",supplied().toString());
    }
    @Test void aSuppliedTraceNeedsOneReplicationAndAReadableFile() {
        var twice=supplied(); twice.addProperty("replications",2); rejects("replications",twice.toString());
        for(String trace:List.of("{}","{\"file\":\"\"}","{\"file\":1}","{\"file\":\"a\",\"b\":1}","\"vms.csv\"")) {
            var document=supplied(); document.add("trace",JsonParser.parseString(trace)); rejects("trace",document.toString());
        }
        assertTrue(assertThrows(IOException.class,()->load(supplied().toString())).getMessage().contains("trace.file"));
    }
}
