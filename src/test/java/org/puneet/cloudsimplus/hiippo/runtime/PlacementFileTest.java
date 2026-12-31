package org.puneet.cloudsimplus.hiippo.runtime;

import com.google.gson.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

/** scripts/test_placement_file.py gives the same files to the Python reader. */
class PlacementFileTest {
    private static final JsonObject CASES=cases();
    @TempDir Path temp;

    private static JsonObject cases() {
        try { return JsonParser.parseString(Files.readString(Path.of("src/test/resources/placement-files.json"))).getAsJsonObject(); }
        catch(IOException error) { throw new UncheckedIOException(error); }
    }
    private ScenarioConfig load(JsonObject test) throws IOException {
        var config=CASES.getAsJsonObject("config").deepCopy();
        if(test.has("config")) test.getAsJsonObject("config").entrySet().forEach(change->config.add(change.getKey(),change.getValue()));
        for(int host=0;host<2;host++) if(test.has("host_"+host)) for(var change:test.getAsJsonObject("host_"+host).entrySet())
            config.getAsJsonArray("hosts").get(host).getAsJsonObject().add(change.getKey(),change.getValue());
        if(test.has("csv")) Files.writeString(temp.resolve("now.csv"),test.get("csv").getAsString());
        return ScenarioConfig.load(Files.writeString(temp.resolve("scenario.json"),config.toString().replace("\ud800","\\ud800")));
    }
    @Test void goodFiles() throws Exception {
        for(var test:CASES.getAsJsonArray("good")) {
            var expected=new ArrayList<Integer>(); test.getAsJsonObject().getAsJsonArray("place").forEach(host->expected.add(host.getAsInt()));
            var config=load(test.getAsJsonObject());
            assertEquals(expected,config.given().hostIds(),test.getAsJsonObject().get("name").getAsString());
            assertEquals(RunOutput.sha256(temp.resolve("now.csv")),config.placement().sha256());
            var overloads=config.placement().overloads().stream().map(host->"["+host.host()+","+host.neededMips()+","+host.capacityMips()+","+host.exactNeed()+"]").toList();
            assertEquals(test.getAsJsonObject().has("overloads")?test.getAsJsonObject().get("overloads").toString():"[]",overloads.toString().replace(" ",""),test.getAsJsonObject().get("name").getAsString());
            assertEquals(!overloads.isEmpty(),config.givenOverloads()); assertEquals(config.cpuOverload()>100,config.canonicalJson().contains("cpu_overload"));
        }
    }
    @Test void wrongFilesAndConfigurations() {
        int checked=0;
        for(String group:List.of("wrong","wrong_config")) for(var test:CASES.getAsJsonArray(group)) {
            String name=test.getAsJsonObject().get("name").getAsString(); checked++;
            assertEquals(test.getAsJsonObject().get("error").getAsString(),
                assertThrows(IllegalArgumentException.class,()->load(test.getAsJsonObject()),name).getMessage(),name);
        }
        assertTrue(checked>50);
    }
    @Test void textAndSize() throws Exception {
        for(byte[] bytes:List.of(new byte[]{'v','m',(byte)0xff},new byte[]{(byte)0xff,(byte)0xfe,'v',0,'m',0})) {
            Files.write(temp.resolve("now.csv"),bytes);
            assertEquals("placement must be UTF-8 text; in Excel, save it as CSV UTF-8",assertThrows(IllegalArgumentException.class,()->load(new JsonObject())).getMessage());
        }
        try(var file=new RandomAccessFile(temp.resolve("now.csv").toFile(),"rw")) { file.setLength(32*1024*1024+1); }
        assertEquals("placement must be at most 32 MiB",assertThrows(IllegalArgumentException.class,()->load(new JsonObject())).getMessage());
    }
    @Test void theLauncherCanSayWhereTheCheckedFileLies() throws Exception {
        load(CASES.getAsJsonArray("good").get(0).getAsJsonObject());        // Writes the configuration and now.csv.
        var config=temp.resolve("scenario.json"); var checked=Files.writeString(temp.resolve("checked.csv"),"vm_id,host_id\n0,0\n1,2\n2,2\n3,0\n4,0\n5,1\n");
        for(boolean there:new boolean[]{true,false}) {
            var found=ScenarioConfig.load(config,checked);
            assertEquals(List.of(0,2,2,0,0,1),found.given().hostIds()); assertEquals(RunOutput.sha256(checked),found.placement().sha256());
            assertEquals("now.csv",found.placementFile()); assertEquals(RunOutput.sha256(config),found.configSha256());
            if(there) Files.delete(temp.resolve("now.csv"));
        }
        var plain=Files.writeString(temp.resolve("plain.json"),Files.readString(config).replace("\"Given\",","").replace("\"placement\":{\"file\":\"now.csv\"},",""));
        assertNull(ScenarioConfig.load(plain).given());
        assertEquals("--placement is unused: algorithms has no Given",assertThrows(IllegalArgumentException.class,()->ScenarioConfig.load(plain,checked)).getMessage());
    }
    @Test void onlyARegularFileIsRead() throws Exception {
        String unreadable="placement.file is missing or unreadable: now.csv";
        assertEquals(unreadable,assertThrows(IOException.class,()->load(new JsonObject())).getMessage());
        for(var test:CASES.getAsJsonArray("unreadable")) assertEquals(test.getAsJsonObject().get("error").getAsString(),
            assertThrows(IOException.class,()->load(test.getAsJsonObject())).getMessage(),test.getAsJsonObject().get("name").getAsString());
        Files.createDirectory(temp.resolve("now.csv"));
        assertEquals(unreadable,assertThrows(IOException.class,()->load(new JsonObject())).getMessage());
        Files.delete(temp.resolve("now.csv"));
        assertEquals(0,new ProcessBuilder("mkfifo",temp.resolve("now.csv").toString()).start().waitFor());
        assertTimeoutPreemptively(java.time.Duration.ofSeconds(5),()->assertEquals(unreadable,assertThrows(IOException.class,()->load(new JsonObject())).getMessage()));
    }
}
