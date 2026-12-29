package org.puneet.cloudsimplus.hiippo.dynamic;

import com.google.gson.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.puneet.cloudsimplus.hiippo.runtime.RunOutput;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.puneet.cloudsimplus.hiippo.dynamic.DynamicRuns.*;

/** The four hand cases of docs/dynamic-model.md, section 10, and the order of events at one instant. */
class DynamicRunTest {
    @TempDir Path temp;
    private int runs;

    private Path execute(String config,double[]... vms) throws Exception { return run(temp.resolve("run-"+runs++),config,trace(vms)); }
    private static void energy(long joules,Path run,String replanner) throws Exception {
        assertEquals(Long.toString(joules*1000),summary(run,replanner).get("energy_mj"));
    }
    private static List<String> vms(Path run,String replanner) throws Exception {
        return columns(rows(run,"raw/vms.csv",replanner),"vm_id","status","first_host","last_host","placed_ms","start_ms","end_ms","moves_done","remaining_percent_ms","sla");
    }
    private static List<String> moves(Path run) throws Exception {
        return columns(rows(run,"raw/moves.csv","Drain"),"round","plan_order","vm_id","source","target","planned_ms","start_ms","end_ms","result");
    }
    private static List<String> hosts(Path run,String replanner) throws Exception {
        return columns(rows(run,"raw/hosts.csv",replanner),"on_ms","booting_ms","boots","energy_idle_mj","energy_cpu_mj","energy_boot_mj");
    }

    @Test void caseOneBootsOnArrivalOrStaysOn() throws Exception {
        var off=execute(config(100000,"off",60000,NONE,host(1,10000)),vm(5,60,2,1024));
        energy(10500,off,"None");
        assertEquals(List.of("0 FINISHED 0 0 5000 15000 75000 0 0 VIOLATION"),vms(off,"None"));
        assertEquals(List.of("60000 10000 1 6000000 3000000 1500000"),hosts(off,"None"));
        var idle=execute(config(100000,"idle",60000,NONE,host(1,null)),vm(5,60,2,1024));
        energy(13000,idle,"None");
        assertEquals(List.of("0 FINISHED 0 0 5000 5000 65000 0 0 OK"),vms(idle,"None"));
        assertEquals(List.of("100000 0 0 10000000 3000000 0"),hosts(idle,"None"));
    }
    @Test void caseTwoWaitsRejectsAndLeavesWorkUnfinished() throws Exception {
        var run=execute(config(120000,"idle",60000,NONE,host(1,null)),vm(0,60,4,1024),vm(20,30,4,1024),vm(30,60,4,1024),vm(35,30,4,1024));
        energy(24000,run,"None");
        assertEquals(List.of("0 FINISHED 0 0 0 0 60000 0 0 OK","1 FINISHED 0 0 60000 60000 90000 0 0 VIOLATION",
            "2 UNFINISHED 0 0 90000 90000 - 0 3000000 VIOLATION","3 REJECTED - - - - 95000 0 3000000 VIOLATION"),vms(run,"None"));
        assertEquals(List.of("2 1 1 3 0 480000000 720000000"),columns(List.of(summary(run,"None")),
            "finished","rejected","unfinished","violations","undecided","work_done_mips_ms","work_total_mips_ms"));
    }
    private static final double[][] CASE_THREE={vm(0,40,3,1024),vm(0,200,1,2048),vm(0,200,2,4096)};
    @Test void caseThreeSavesEnergyByMoving() throws Exception {
        var run=execute(config(220000,"off",60000,planning(60000,10,0),host(2,0)),CASE_THREE);
        energy(58000,run,"None"); energy(45840,run,"Drain");
        assertEquals(List.of("12500000","33340000"),rows(run,"raw/hosts.csv","Drain").stream()
            .map(row->Long.toString(Long.parseLong(row.get("energy_idle_mj"))+Long.parseLong(row.get("energy_cpu_mj")))).toList());
        assertEquals(List.of("1 1 1 0 1 60000 60000 76000 DONE"),moves(run));
        assertEquals(List.of("0 FINISHED 0 0 0 0 40000 0 0 OK","1 FINISHED 0 1 0 0 201600 1 0 OK","2 FINISHED 1 1 0 0 200000 0 0 OK"),vms(run,"Drain"));
        // 275 W against 175 W for 60 s. Afterwards only one host is on, so there is nothing to move to.
        assertEquals(List.of("1 60000 2 16500000 10500000 1","2 120000 1 10500000 10500000 0","3 180000 1 10500000 10500000 0"),
            columns(rows(run,"raw/rounds.csv","Drain"),"round","time_ms","evaluations","score_stay_mj","score_plan_mj","moves_planned"));
        assertEquals(List.of("0 0 0","3 4 1"),List.of(
            columns(List.of(summary(run,"None")),"rounds","evaluations","moves_planned").getFirst(),
            columns(List.of(summary(run,"Drain")),"rounds","evaluations","moves_planned").getFirst()));
        assertEquals("2048",summary(run,"Drain").get("ram_moved_mib"));
    }
    @Test void aPriceThatEqualsTheGainStopsTheMove() throws Exception {
        var stopped=execute(config(220000,"off",60000,planning(60000,10,3000),host(2,0)),CASE_THREE);
        energy(58000,stopped,"Drain"); assertEquals(List.of(),moves(stopped));
        // Neither host is emptied, so each round scores "move nothing" and one step per host.
        assertEquals(List.of("3 16500000 16500000 0","3 16500000 16500000 0","3 16500000 16500000 0"),
            columns(rows(stopped,"raw/rounds.csv","Drain"),"evaluations","score_stay_mj","score_plan_mj","moves_planned"));
        var moved=execute(config(220000,"off",60000,planning(60000,10,2999),host(2,0)),CASE_THREE);
        energy(45840,moved,"Drain"); assertEquals("16498000",rows(moved,"raw/rounds.csv","Drain").getFirst().get("score_plan_mj"));
    }
    private static final double[][] CASE_FOUR={vm(0,100,1,2048),vm(0,100,1,4096),vm(0,40,2,1024),vm(0,100,2,1024),vm(70,20,1,3072)};
    @Test void caseFourWastesEnergyOnARejectedMove() throws Exception {
        var run=execute(config(120000,"off",60000,planning(60000,10,0),host(2,0)),CASE_FOUR);
        energy(32500,run,"None"); energy(32740,run,"Drain");
        assertEquals(List.of("16400000","16340000"),rows(run,"raw/hosts.csv","Drain").stream()
            .map(row->Long.toString(Long.parseLong(row.get("energy_idle_mj"))+Long.parseLong(row.get("energy_cpu_mj")))).toList());
        assertEquals(List.of("1 1 0 0 1 60000 60000 76000 DONE","1 2 1 0 1 60000 - 76000 REJECTED"),moves(run));
        assertEquals("101600",rows(run,"raw/vms.csv","Drain").getFirst().get("end_ms"));
        assertEquals("1",rows(run,"raw/vms.csv","Drain").get(4).get("first_host"));
    }
    @Test void aStepIsForgottenWhenItNeedsMoreMovesThanAllowed() throws Exception {
        // Host 0 needs two moves. Host 1 can be emptied with one, into host 0.
        var one=execute(config(120000,"off",60000,planning(60000,1,0),host(2,0)),CASE_FOUR);
        assertEquals(List.of("1 1 3 1 0 60000 60000 68000 DONE"),moves(one));
        assertEquals("2",rows(one,"raw/rounds.csv","Drain").getFirst().get("evaluations"));
        var two=execute(config(120000,"off",60000,planning(60000,2,0),host(2,0)),CASE_FOUR);
        assertEquals(2,moves(two).size());
    }

    @Test void aVmThatFinishesWhenItsMoveEndsAbortsTheMove() throws Exception {
        // At 60 VM 1 has 14.4 s of work left, which takes exactly the 16 s of the copy.
        var run=execute(config(220000,"off",60000,planning(60000,10,0),host(2,0)),vm(0,40,3,1024),vm(0,74.4,1,2048),vm(0,200,2,4096));
        assertEquals(List.of("1 1 1 0 1 60000 60000 76000 ABORTED"),moves(run));
        assertEquals("1 FINISHED 0 0 0 0 76000 0 0 OK",vms(run,"Drain").get(1));
        assertEquals(List.of("76000 0 1","200000 0 1"),columns(rows(run,"raw/hosts.csv","Drain"),"on_ms","booting_ms","boots"));
        assertEquals("0",summary(run,"Drain").get("ram_moved_mib"));
    }
    @Test void anEarlierFinishAbortsTheActiveMoveAndDropsThePlannedOne() throws Exception {
        // VM 0 has 9 s left when its 16 s move starts and leaves at 70. VM 1 leaves at 65, before its turn.
        var run=execute(config(120000,"off",60000,planning(60000,10,0),host(2,0)),vm(0,69,1,2048),vm(0,65,1,4096),vm(0,40,2,1024),vm(0,100,2,1024));
        assertEquals(List.of("1 2 1 0 1 60000 - 65000 DROPPED","1 1 0 0 1 60000 60000 70000 ABORTED"),moves(run));
        assertEquals(List.of("70000 0 1","100000 0 1"),columns(rows(run,"raw/hosts.csv","Drain"),"on_ms","booting_ms","boots"));
    }
    @Test void aNewPlanReplacesMovesThatHaveNotStarted() throws Exception {
        // Rounds every 10 s, copies of 16 s and 32 s. VM 0 is still moving at 60, so VM 1 is planned again.
        var run=execute(config(110000,"off",60000,planning(10000,10,0),host(2,0)),vm(0,100,1,2048),vm(0,100,1,4096),vm(0,45,2,1024),vm(0,100,2,1024));
        assertEquals(List.of("5 2 1 0 1 50000 - 60000 DROPPED","5 1 0 0 1 50000 50000 66000 DONE","6 1 1 0 1 60000 66000 98000 DONE"),moves(run));
        assertEquals("3 2 0 0 1 0",String.join(" ",columns(List.of(summary(run,"Drain")),"moves_planned","moves_done","moves_rejected","moves_aborted","moves_dropped","moves_cut")));
    }
    @Test void theHorizonCutsActiveMovesAndDropsPlannedOnes() throws Exception {
        var run=execute(config(70000,"off",60000,planning(60000,10,0),host(2,0)),vm(0,100,1,2048),vm(0,100,1,4096),vm(0,40,2,1024),vm(0,100,2,1024));
        assertEquals(List.of("1 1 0 0 1 60000 60000 70000 CUT","1 2 1 0 1 60000 - 70000 DROPPED"),moves(run));
        // 60 s at full speed and 10 s at 90% leave 31 s.
        assertEquals(List.of("0 UNFINISHED 0 0 0 0 - 0 3100000 UNDECIDED","1 UNFINISHED 0 0 0 0 - 0 3000000 UNDECIDED",
            "2 FINISHED 0 0 0 0 40000 0 0 OK","3 UNFINISHED 1 1 0 0 - 0 3000000 UNDECIDED"),vms(run,"Drain"));
        assertEquals("3",summary(run,"Drain").get("undecided"));
    }
    @Test void aMoveAndAFinishExactlyAtTheHorizonStillCount() throws Exception {
        // At 76 the move ends and VM 2 finishes; the clock stops there.
        var run=execute(config(76000,"off",60000,planning(60000,10,0),host(2,0)),vm(0,40,3,1024),vm(0,200,1,2048),vm(0,76,2,4096));
        assertEquals(List.of("1 1 1 0 1 60000 60000 76000 DONE"),moves(run));
        assertEquals(List.of("0 FINISHED 0 0 0 0 40000 0 0 OK","1 UNFINISHED 0 1 0 0 - 1 12560000 UNDECIDED","2 FINISHED 1 1 0 0 76000 0 0 OK"),vms(run,"Drain"));
        // A round at the horizon does not happen.
        assertEquals("0",summary(execute(config(60000,"off",0,planning(60000,10,0),host(2,0)),CASE_THREE),"Drain").get("rounds"));
    }
    @Test void bootsAndGivingUpAtTheHorizonDoNotHappen() throws Exception {
        var run=execute(config(20000,"off",15000,NONE,host(1,15000)),vm(5,60,4,1024),vm(5,60,1,1024));
        assertEquals(List.of("0 UNFINISHED 0 0 5000 - - 0 6000000 UNDECIDED","1 UNFINISHED - - - - - 0 6000000 UNDECIDED"),vms(run,"None"));
        assertEquals(List.of("0 15000 1 0 0 2250000"),hosts(run,"None"));
    }
    @Test void aMoveCanEndWhenAnotherHostFinishesBooting() throws Exception {
        // VM 3 fits nowhere else at 66, so host 2 boots until 76, when VM 1 arrives on host 1. Its VM starts at once.
        var run=execute(config(220000,"off",60000,planning(60000,10,0),host(3,10000)),vm(0,30,3,1024),vm(0,200,1,2048),vm(0,200,2,4096),vm(66,20,4,1024),vm(76,10,4,1024));
        assertEquals(List.of("1 1 1 0 1 60000 60000 76000 DONE"),moves(run));
        assertEquals("3 FINISHED 2 2 66000 76000 96000 0 0 VIOLATION",vms(run,"Drain").get(3));
        // Host 0 is empty at 76 but still on when VM 4 arrives, so it does not boot again.
        assertEquals("4 FINISHED 0 0 76000 76000 86000 0 0 OK",vms(run,"Drain").get(4));
        assertEquals(List.of("76000 10000 1"),columns(rows(run,"raw/hosts.csv","Drain").subList(0,1),"on_ms","booting_ms","boots"));
    }
    @Test void aVmArrivingWhenTheBootEndsStartsAtOnce() throws Exception {
        var run=execute(config(100000,"off",60000,NONE,host(1,10000)),vm(5,20,1,1024),vm(10,20,1,1024),vm(15,20,1,1024));
        assertEquals(List.of("0 0 5000 15000 35000","1 0 10000 15000 35000","2 0 15000 15000 35000"),
            columns(rows(run,"raw/vms.csv","None"),"vm_id","first_host","placed_ms","start_ms","end_ms"));
        assertEquals(List.of("20000 10000 1"),columns(rows(run,"raw/hosts.csv","None"),"on_ms","booting_ms","boots"));
    }
    @Test void aLeavingVmMakesRoomAtTheSameInstantAndWaitingVmsGoInOrder() throws Exception {
        // At 10 VM 1 is too big for the free core, VM 2 passes it, and VM 3 arrives too late for the space.
        var run=execute(config(100000,"off",50000,NONE,host(1,0)),vm(0,10,2,1024),vm(0,30,2,1024),vm(1,10,3,1024),vm(2,10,2,1024),vm(10,10,2,1024));
        assertEquals(List.of("0 0 10000","1 0 30000","2 30000 40000","3 10000 20000","4 20000 30000"),columns(rows(run,"raw/vms.csv","None"),"vm_id","start_ms","end_ms"));
        assertEquals("1",summary(run,"None").get("boots"));
    }
    @Test void waitingVmsGiveUpAfterTheirLastTryAndBeforeThePlanning() throws Exception {
        var none=execute(config(100000,"idle",0,NONE,host(1,null)),vm(0,10,4,1024),vm(5,10,4,1024),vm(10,10,4,1024));
        assertEquals(List.of("0 FINISHED 10000","1 REJECTED 5000","2 FINISHED 20000"),columns(rows(none,"raw/vms.csv","None"),"vm_id","status","end_ms"));
        // VM 3 gives up at 60, the time of a round, and the move still starts at 60.
        var round=execute(config(220000,"off",20000,planning(60000,10,0),host(2,0)),vm(0,40,3,1024),vm(0,200,1,2048),vm(0,200,2,4096),vm(40,10,4,1024));
        assertEquals("3 REJECTED - - - - 60000 0 1000000 VIOLATION",vms(round,"Drain").get(3));
        assertEquals(List.of("1 1 1 0 1 60000 60000 76000 DONE"),moves(round));
    }
    @Test void newVmsTakeSpaceBeforeMovesDo() throws Exception {
        // At 60 VM 3 takes the last two cores of host 0, so the least used host 1 has no target and the round plans nothing.
        var run=execute(config(100000,"off",20000,planning(60000,10,0),host(2,0)),vm(0,100,2,1024),vm(0,60,2,1024),vm(0,100,1,1024),vm(60,40,2,1024));
        assertEquals("0",rows(run,"raw/vms.csv","Drain").get(3).get("first_host"));
        assertEquals(List.of(),moves(run));
        assertEquals("1",summary(run,"Drain").get("evaluations"));
    }
    @Test void aMoveKeepsAHostOnThatJustBecameEmpty() throws Exception {
        // Host 1 is cheaper and loses its only VM at 60. The move to it starts before empty hosts switch off.
        var run=execute(config(100000,"off",20000,planning(60000,10,0),host(1,4,100,200,1000)+","+host(1,4,10,20,1000)),vm(0,200,3,2048),vm(0,59,2,1024));
        assertEquals(List.of("1 1 0 0 1 60000 60000 76000 DONE"),moves(run));
        assertEquals(List.of("75000 1000 1","99000 1000 1"),columns(rows(run,"raw/hosts.csv","Drain"),"on_ms","booting_ms","boots"));
    }
    @Test void aTargetThatSwitchedOffRejectsTheMove() throws Exception {
        // Host 0 sends VM 0 to host 1 until 76, then VM 1 to host 2. Host 2 lost its only VM at 65 and is off.
        String hosts=host(1,8,100,200,0)+","+host(1,4,10,20,0)+","+host(1,4,50,100,0);
        var run=execute(config(100000,"off",0,planning(60000,10,0),hosts),vm(0,300,1,2048),vm(0,300,2,1024),vm(0,40,5,1024),
            vm(0,300,3,1024),vm(0,40,1,1024),vm(0,65,2,1024));
        assertEquals(List.of("1 1 0 0 1 60000 60000 76000 DONE","1 2 1 0 2 60000 - 76000 REJECTED"),moves(run));
        assertEquals(List.of("100000","100000","65000"),columns(rows(run,"raw/hosts.csv","Drain"),"on_ms"));
    }
    @Test void aLaterMoveMayOvertakeOneThatWaits() throws Exception {
        // Host 0 empties into the cheap host 2 with two moves; host 1 empties into host 3, which is free at once.
        String hosts=host(1,8,100,200,0)+","+host(1,4,100,200,0)+","+host(1,4,10,20,0)+","+host(1,8,50,200,0);
        var run=execute(config(200000,"off",0,planning(60000,10,0),hosts),vm(0,300,1,1024),vm(0,300,1,1024),vm(0,40,6,1024),vm(0,300,2,1024),
            vm(0,40,2,1024),vm(0,300,1,1024),vm(0,40,3,1024),vm(0,300,3,1024));
        assertEquals(List.of("1 1 0 0 2 60000 60000 68000 DONE","1 3 3 1 3 60000 60000 68000 DONE","1 2 1 0 2 60000 68000 76000 DONE"),moves(run));
    }
    @Test void aHostThatReceivesAVmIsNotEmptiedInTheSamePlan() throws Exception {
        // VM 0 fits only host 1. VM 2 could then move from host 1 to the cheaper host 2, but host 1 must stay as it is.
        String hosts=host(1,16,100,200,0)+","+host(1,4,50,150,0)+","+host(1,4,50,60,0);
        var run=execute(config(100000,"off",0,planning(60000,10,0),hosts),vm(0,300,3,1024),vm(0,40,13,1024),vm(0,300,1,1024),vm(0,40,3,1024),vm(0,300,3,1024));
        assertEquals(List.of("1 1 0 0 1 60000 60000 68000 DONE"),moves(run));
        assertEquals("2",summary(run,"Drain").get("evaluations"));
    }
    @Test void arrivalRulesCompareExactlyAndPreferTheLowerId() throws Exception {
        String hosts=host(1,8,100,200,0)+","+host(1,4,10,60,0)+","+host(1,4,10,60,0);
        for(var expected:Map.of("FirstFit",List.of("0","0","0"),"BestFit",List.of("1","1","1"),"Greedy",List.of("1","1","1")).entrySet()) {
            var run=execute(config(100000,"off",0,NONE,hosts).replace("FirstFit",expected.getKey()),vm(0,50,2,1024),vm(0,50,1,1024),vm(0,50,1,1024));
            assertEquals(expected.getValue(),rows(run,"raw/vms.csv","None").stream().map(row->row.get("first_host")).toList(),expected.getKey());
        }
        // Greedy: 12.5 W on host 0, which is on, against 10 W to switch on host 1 plus 12.5 W.
        var on=execute(config(100000,"off",0,NONE,host(1,8,1,101,0)+","+host(1,4,10,60,0)).replace("FirstFit","Greedy"),vm(0,50,1,1024),vm(1,50,1,1024));
        assertEquals(List.of("0","0"),rows(on,"raw/vms.csv","None").stream().map(row->row.get("first_host")).toList());
    }
    @Test void sharedEndTimesFollowTheLowerVmId() throws Exception {
        // Two pairs of hosts finish equal copies at 68. The results are written by VM ID, not by plan order.
        String hosts=host(1,8,100,200,0)+","+host(1,4,100,200,0)+","+host(1,4,10,20,0)+","+host(1,8,50,200,0);
        var run=execute(config(200000,"off",0,planning(60000,10,0),hosts),vm(0,300,3,1024),vm(0,40,5,1024),vm(0,300,1,1024),
            vm(0,40,3,1024),vm(0,300,3,1024),vm(0,300,3,1024));
        assertEquals(List.of("1 2 0 0 3 60000 60000 68000 DONE","1 1 2 1 2 60000 60000 68000 DONE"),moves(run));
    }

    private static final String GENERATED="""
        {"config_version":1,"name":"generated","master_seed":-42,"replications":2,"horizon_ms":600000,"unused_hosts":"off","arrival_rule":"BestFit",
         "max_wait_ms":30000,"replanners":["Drain","None"],"replan_every_ms":20000,"max_moves_per_round":5,"move_price_j_per_gib":10,
         "hosts":[{"count":4,"pes":8,"mips_per_pe":2000,"ram_mib":16384,"bw_mbps":10000,"storage_mib":1000000,"idle_w":100,"max_w":250,"migration_mib_per_s":500,"boot_ms":5000,"boot_w":120}],
         "generate":{"vms":40,"gap_ms":{"min":0,"max":20000},"run_ms":[90000,30000,60000],"pes":[4,1,2],"mips_per_pe":{"min":1500,"max":2000},"ram_mib":[1024,4096],"bw_mbps":[100],"storage_mib":[1000]}}
        """;
    @Test void theSameSeedGivesTheSameTraceBytesAndResults() throws Exception {
        var first=run(temp.resolve("first"),GENERATED,null); var second=run(temp.resolve("second"),GENERATED,null);
        for(String file:List.of("traces/replication-0.csv","traces/replication-1.csv","raw/cases.csv","raw/hosts.csv","raw/vms.csv","raw/rounds.csv","raw/moves.csv"))
            assertArrayEquals(Files.readAllBytes(first.resolve(file)),Files.readAllBytes(second.resolve(file)),file);
        assertNotEquals(-1,Files.mismatch(first.resolve("traces/replication-0.csv"),first.resolve("traces/replication-1.csv")));
        var other=run(temp.resolve("other"),GENERATED.replace("-42","-43"),null);
        assertNotEquals(-1,Files.mismatch(first.resolve("traces/replication-0.csv"),other.resolve("traces/replication-0.csv")));
        assertEquals(List.of("0","1"),rows(first,"raw/cases.csv","Drain").stream().map(row->row.get("replication")).toList());
    }
    @Test void generatedValuesComeFromTheTwoStreamsInOrder() throws Exception {
        var run=run(temp.resolve("streams"),GENERATED,null);
        var timing=new Random(org.puneet.cloudsimplus.hiippo.scenario.Seeds.derive(-42,"dynamic","generated",1,"timing"));
        var sizes=new Random(org.puneet.cloudsimplus.hiippo.scenario.Seeds.derive(-42,"dynamic","generated",1,"sizes"));
        var expected=new StringBuilder(TRACE_HEADER); long arrival=0;
        for(int id=0;id<40;id++) {
            arrival+=timing.nextInt(20001); int runMs=new int[]{90000,30000,60000}[timing.nextInt(3)];
            int pes=new int[]{4,1,2}[sizes.nextInt(3)], mips=1500+sizes.nextInt(501), ram=new int[]{1024,4096}[sizes.nextInt(2)];
            sizes.nextInt(1); sizes.nextInt(1);
            expected.append(id+","+arrival+","+runMs+","+pes+","+mips+","+ram+",100,1000\n");
        }
        assertEquals(expected.toString(),Files.readString(run.resolve("traces/replication-1.csv")));
    }
    @Test void aCompleteRunRecordsItsInputsAndHashesEveryFile() throws Exception {
        var run=run(temp.resolve("manifest"),GENERATED,null); var manifest=json(run,"run.json"); var progress=json(run,"progress.json");
        assertEquals("COMPLETE",manifest.get("state").getAsString()); assertEquals("COMPLETE",progress.get("state").getAsString());
        assertEquals("dynamic",manifest.get("experiment_kind").getAsString()); assertEquals("dynamic_v1",manifest.get("protocol").getAsString());
        assertEquals(4,manifest.get("expected_cases").getAsInt()); assertEquals(4,manifest.get("completed_cases").getAsInt());
        assertTrue(manifest.get("error").isJsonNull()); assertTrue(progress.get("current_case").isJsonNull());
        for(String key:List.of("source_version","artifact_sha256","git_revision","git_dirty","java_version","cloudsim_version","os","arch","max_heap_bytes","execution_workers"))
            assertTrue(manifest.has(key),key);
        assertEquals(GENERATED,Files.readString(run.resolve("config/requested.json")));
        assertEquals(RunOutput.sha256(run.resolve("config/requested.json")),manifest.get("config_sha256").getAsString());
        var resolved=json(run,"config/resolved.json"); assertEquals(resolved,manifest.get("resolved_config"));
        assertEquals("[\"None\",\"Drain\"]",resolved.get("replanners").toString()); assertEquals(10,resolved.get("migration_slowdown_percent").getAsInt());
        var expected=JsonParser.parseString(GENERATED).getAsJsonObject(); expected.add("replanners",resolved.get("replanners")); expected.addProperty("migration_slowdown_percent",10L);
        assertEquals(expected.toString().length(),resolved.toString().length()); assertEquals(expected.get("generate"),resolved.get("generate")); assertEquals(expected.get("hosts"),resolved.get("hosts"));
        var files=manifest.getAsJsonObject("files"); var actual=new TreeSet<String>();
        try(var paths=Files.walk(run)) { for(var path:paths.filter(Files::isRegularFile).toList()) actual.add(run.relativize(path).toString()); }
        actual.removeAll(List.of("run.json","progress.json")); assertEquals(actual,files.keySet());
        for(String file:actual) assertEquals(RunOutput.sha256(run.resolve(file)),files.get(file).getAsString(),file);
        for(var row:rows(run,"raw/cases.csv","Drain"))
            assertEquals(files.get("traces/replication-"+row.get("replication")+".csv").getAsString(),row.get("trace_sha256"));
        assertEquals(rows(run,"raw/rounds.csv","Drain").size(),rows(run,"timing/decisions.csv","Drain").size());
        assertEquals("replication,replanner,round,wall_ns",Files.readAllLines(run.resolve("timing/decisions.csv")).getFirst());
    }
    @Test void aFailedRunIsNeverComplete() throws Exception {
        Files.writeString(temp.resolve("config.json"),GENERATED); var config=DynamicConfig.load(temp.resolve("config.json"));
        Path directory;
        try(var output=DynamicOutput.create(config,temp.resolve("out"))) {
            directory=output.directory(); assertEquals("RUNNING",json(directory,"run.json").get("state").getAsString());
            output.trace(0,config.trace(0)); output.begin("None");
            assertThrows(IllegalStateException.class,output::complete);
            assertEquals("RUNNING",json(directory,"run.json").get("state").getAsString());
            output.fail(new IllegalStateException("stopped here"));
        }
        var manifest=json(directory,"run.json");
        assertEquals("FAILED",manifest.get("state").getAsString()); assertEquals(0,manifest.get("completed_cases").getAsInt());
        assertEquals("RUN_ERROR",manifest.getAsJsonObject("error").get("code").getAsString());
        assertTrue(manifest.getAsJsonObject("error").get("message").getAsString().contains("stopped here"));
        assertTrue(manifest.getAsJsonObject("files").has("raw/vms.csv"));
    }
    private static JsonObject json(Path run,String file) throws Exception { return JsonParser.parseString(Files.readString(run.resolve(file))).getAsJsonObject(); }
}
