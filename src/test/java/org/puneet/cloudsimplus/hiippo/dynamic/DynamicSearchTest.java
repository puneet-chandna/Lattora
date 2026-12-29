package org.puneet.cloudsimplus.hiippo.dynamic;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.puneet.cloudsimplus.hiippo.placement.Search;
import org.puneet.cloudsimplus.hiippo.scenario.Seeds;
import java.math.BigInteger;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.CancellationException;
import static org.junit.jupiter.api.Assertions.*;
import static org.puneet.cloudsimplus.hiippo.dynamic.DynamicRuns.*;

/** HO, GA, RandomSearch and RuleStartHO as re-planners: budgets, tiny rounds compared with every allowed plan, and repeatable files. */
class DynamicSearchTest {
    @TempDir Path temp;
    private static final List<String> SEARCHES=List.of("HO","GA","RandomSearch","RuleStartHO");
    private static final int N=10, T=60, BUDGET=N+3*N*T;

    private DynamicConfig settings(boolean idle,int maxMoves,long price) throws Exception {
        Files.writeString(temp.resolve("vms.csv"),trace(vm(0,1,1,1)));
        return DynamicConfig.load(Files.writeString(temp.resolve("round.json"),
            config(100000,idle?"idle":"off",0,searching(60000,maxMoves,price,N,T),host(1,idle?null:0))));
    }
    private static Replanner planner(DynamicConfig config,String name) { return new SearchReplanner(config,Search.Algorithm.valueOf(name),0); }

    @Test void everySearchSpendsItsWholeBudgetAndRoundsWithoutAChoiceSearchNothing() throws Exception {
        // Two hosts are on at 60 s. Either can be emptied with one move for the same score. The best plan empties one, so from 120 s there is only one host, and at 240 s no VM is left.
        var off=run(temp.resolve("off"),config(250000,"off",0,searching(60000,10,0,4,5),host(2,0)),trace(vm(0,40,3,1024),vm(0,200,1,2048),vm(0,200,2,4096)));
        for(String name:SEARCHES) {
            assertEquals(List.of("1 65 16500000 10500000 1","2 1 10500000 10500000 0","3 1 10500000 10500000 0","4 1 0 0 0"),
                columns(rows(off,"raw/rounds.csv",name),"round","evaluations","score_stay_mj","score_plan_mj","moves_planned"),name);
            assertEquals(List.of("4 68 1"),columns(rows(off,"raw/cases.csv",name),"rounds","evaluations","moves_planned"),name);
            assertEquals(4,rows(off,"timing/decisions.csv",name).size());
        }
        // Hosts that stay on give a choice as long as a VM runs, even when no move can improve the score.
        var idle=run(temp.resolve("idle"),config(130000,"idle",0,searching(60000,10,0,4,5),host(2,null)),trace(vm(0,100,1,1024)));
        for(String name:SEARCHES) assertEquals(List.of("65 0","1 0"),columns(rows(idle,"raw/rounds.csv",name),"evaluations","moves_planned"),name);
    }

    /** One plan: a target for each VM, or null to stay. */
    private record Choice(List<Replanner.Step> steps,BigInteger score) {}
    /** Every allowed plan. A set of moves fits or not whatever its order, because planned moves only take space. */
    private static List<Choice> everyPlan(DynamicConfig config,List<HostState> hosts,List<VmState> genes) {
        var plans=new ArrayList<Choice>(); extend(config,hosts,genes,0,new ArrayList<>(),plans); return plans;
    }
    private static void extend(DynamicConfig config,List<HostState> hosts,List<VmState> genes,int next,List<Replanner.Step> steps,List<Choice> plans) {
        if(next==genes.size()) { plans.add(new Choice(List.copyOf(steps),score(config,hosts,steps))); return; }
        extend(config,hosts,genes,next+1,steps,plans);
        for(var target:hosts) {
            steps.add(new Replanner.Step(genes.get(next),target));
            if(allowed(config,steps)) extend(config,hosts,genes,next+1,steps,plans);
            steps.removeLast();
        }
    }
    private static boolean allowed(DynamicConfig config,List<Replanner.Step> steps) {
        var free=new HashMap<HostState,Room>();
        for(var step:steps) {
            var room=free.computeIfAbsent(step.target(),host->new Room(host.free));
            if(step.target().power()!=HostState.Power.ON || step.target()==step.vm().host || !room.fits(step.vm().vm)) return false;
            room.take(step.vm().vm);
        }
        return steps.size()<=config.maxMovesPerRound();
    }
    /** The score from section 6 of docs/dynamic-format.md, added up from nothing. */
    private static BigInteger score(DynamicConfig config,List<HostState> hosts,List<Replanner.Step> steps) {
        var total=BigInteger.ZERO; long moved=0; var period=BigInteger.valueOf(config.replanEveryMs());
        for(var step:steps) moved+=step.vm().vm.ramMiB();
        for(var host:hosts) {
            long mips=0;
            for(var source:hosts) for(var vm:source.vms) {
                var end=vm.move!=null?vm.move.target:source;
                for(var step:steps) if(step.vm()==vm) end=step.target();
                if(end==host) mips+=vm.vm.mips();
            }
            if(mips==0 && !config.unusedHostsIdle()) continue;
            total=total.add(period.multiply(BigInteger.valueOf(host.type.idleW())))
                .add(period.multiply(BigInteger.valueOf((host.type.maxW()-host.type.idleW())*mips)).divide(BigInteger.valueOf(host.type.mips())));
        }
        return total.add(BigInteger.valueOf(1000*config.movePriceJPerGiB()).multiply(BigInteger.valueOf(moved)).divide(BigInteger.valueOf(1024)));
    }
    private static VmState place(int id,HostState host,int pes,int ramMiB) {
        var vm=new VmState(new Vm(id,0,1000,pes,1000,ramMiB,1,1)); vm.status=VmState.Status.RUNNING; vm.host=host;
        host.free.take(vm.vm); host.vms.add(vm); return vm;
    }
    private static void startMove(VmState vm,HostState target) {
        var move=new Move(1,1,vm,target,0); move.startMs=0; vm.move=move; vm.host.move=move; target.move=move; target.free.take(vm.vm);
    }
    /** Three or four hosts, sometimes one that boots, up to four VMs that may move and often one that is moving already. */
    private static List<HostState> state(Random random,boolean idle,boolean large) {
        var hosts=new ArrayList<HostState>(); int count=3+random.nextInt(2), id=0;
        for(int host=0;host<count;host++) {
            int idleW=10+random.nextInt(150);
            var power=!idle && host==3?HostState.Power.BOOTING:HostState.Power.ON;
            hosts.add(new HostState(host,new HostClass(1,3+random.nextInt(4),1000,large?Integer.MAX_VALUE:4096,100,100,idleW,idleW+random.nextInt(150),100,0,0),power));
        }
        var order=new ArrayList<>(hosts); int vms=3+random.nextInt(3);
        while(id<vms) {
            Collections.shuffle(order,random); int pes=1+random.nextInt(2), ram=(1+random.nextInt(4))*(large?500000000:512);
            var probe=new Vm(id,0,1000,pes,1000,ram,1,1);
            for(var host:order) if(host.free.fits(probe)) { place(id,host,pes,ram); break; }
            id++;
        }
        var moving=hosts.stream().filter(host->host.power()==HostState.Power.ON).flatMap(host->host.vms.stream()).findFirst();
        if(random.nextBoolean() && moving.isPresent())
            for(var target:hosts) if(target!=moving.get().host && target.power()==HostState.Power.ON && target.free.fits(moving.get().vm)) { startMove(moving.get(),target); break; }
        return hosts;
    }
    @Test void tinyRoundsNeverBeatTheBestAllowedPlanAndUsuallyReachIt() throws Exception {
        var random=new Random(5); int improved=0, movingRounds=0, limited=0, rounds=0; var reached=new TreeMap<String,Integer>();
        for(int run=0;run<150;run++) {
            boolean idle=random.nextInt(4)==0, large=random.nextInt(5)==0;
            var config=settings(idle,1+random.nextInt(4),new long[]{0,20,3000,1000000000}[random.nextInt(4)]); var hosts=state(random,idle,large);
            var genes=hosts.stream().filter(host->host.power()==HostState.Power.ON).flatMap(host->host.vms.stream()).filter(vm->vm.move==null)
                .sorted(Comparator.comparingInt(vm->vm.vm.id())).toList();
            if(genes.isEmpty()) continue;
            var plans=everyPlan(config,hosts,genes); var optimum=plans.stream().map(Choice::score).min(Comparator.naturalOrder()).orElseThrow();
            var stay=score(config,hosts,List.of()); rounds++;
            if(optimum.compareTo(stay)<0) improved++;
            if(hosts.stream().anyMatch(host->host.move!=null)) movingRounds++;
            for(String name:SEARCHES) {
                String message=name+" in round "+run; var plan=planner(config,name).plan(run,hosts);
                assertEquals(1+BUDGET,plan.evaluations(),message); assertEquals(stay,plan.scoreStay(),message);
                // Only an allowed plan is in the list, so this also checks space, the limit on moves and VMs that are moving.
                assertTrue(plans.contains(new Choice(List.copyOf(plan.steps()),plan.scorePlan())),message);
                assertTrue(plan.steps().isEmpty()?plan.scorePlan().equals(stay):plan.scorePlan().compareTo(stay)<0,message);
                assertTrue(plan.scorePlan().compareTo(optimum)>=0,message);
                if(plan.scorePlan().equals(optimum)) reached.merge(name,1,Integer::sum);
                if(plan.steps().size()==config.maxMovesPerRound()) limited++;
            }
            assertEquals(randomSearch(config,run,hosts,genes),planner(config,"RandomSearch").plan(run,hosts).steps(),"round "+run);
        }
        // The rounds must cover what they claim to check. The budget is far larger than the number of plans.
        assertTrue(rounds>=140 && improved>=50 && movingRounds>=50 && limited>=50,rounds+" "+improved+" "+movingRounds+" "+limited);
        for(String name:SEARCHES) assertTrue(reached.get(name)>=rounds*9/10,reached.toString());
    }
    /** RandomSearch written again from section 6: independent uniform genes, and the first of equally good candidates wins. */
    private static List<Replanner.Step> randomSearch(DynamicConfig config,int round,List<HostState> hosts,List<VmState> genes) {
        var random=new Random(Seeds.derive(7,"dynamic","case",0,"optimizer","RandomSearch:"+round));
        var on=hosts.stream().filter(host->host.power()==HostState.Power.ON).toList();
        List<Replanner.Step> best=List.of(); double least=Double.POSITIVE_INFINITY;
        for(int evaluation=0;evaluation<BUDGET;evaluation++) {
            var steps=new ArrayList<Replanner.Step>();
            for(var vm:genes) {
                double gene=random.nextDouble();
                if(gene<0.5) continue;
                steps.add(new Replanner.Step(vm,on.get((int)Math.min(on.size()-1,Math.floor((gene-0.5)*2*on.size())))));
                if(!allowed(config,steps)) steps.removeLast();
            }
            double score=score(config,hosts,steps).doubleValue();
            if(score<least) { least=score; best=steps; }
        }
        return score(config,hosts,best).compareTo(score(config,hosts,List.of()))<0?best:List.of();
    }

    @Test void ruleStartHoIsNeverWorseThanDrainEvenWithTheSmallestSearch() throws Exception {
        Files.writeString(temp.resolve("vms.csv"),trace(vm(0,1,1,1))); var random=new Random(9); int drained=0, better=0, onlyWithTheStart=0;
        for(int run=0;run<300;run++) {
            boolean idle=random.nextInt(4)==0;
            var config=DynamicConfig.load(Files.writeString(temp.resolve("smallest.json"),
                config(100000,idle?"idle":"off",0,searching(60000,1+random.nextInt(6),random.nextInt(2)*20,2,1),host(1,idle?null:0))));
            // More hosts and VMs than two random members can sort out.
            var hosts=new ArrayList<HostState>(); int count=2+random.nextInt(12);
            for(int host=0;host<count;host++) {
                int idleW=50+random.nextInt(100);
                hosts.add(new HostState(host,new HostClass(1,8,1000,16384,100,100,idleW,idleW+random.nextInt(150),100,0,0),
                    !idle && host>1 && random.nextInt(5)==0?HostState.Power.BOOTING:HostState.Power.ON));
            }
            var on=hosts.stream().filter(host->host.power()==HostState.Power.ON).toList();
            for(int id=0;id<count;id++) place(id,on.get(random.nextInt(on.size())),1,1024);
            var movable=hosts.stream().flatMap(host->host.vms.stream()).findFirst().orElseThrow();
            if(random.nextBoolean()) for(var target:on) if(target!=movable.host) { startMove(movable,target); break; }
            var drain=new Drain(config).plan(run,hosts); var plan=planner(config,"RuleStartHO").plan(run,hosts); String message="round "+run;
            assertTrue(plan.scorePlan().compareTo(drain.scorePlan())<=0,message); assertEquals(score(config,hosts,plan.steps()),plan.scorePlan(),message);
            assertTrue(allowed(config,new ArrayList<>(plan.steps())),message);
            if(plan.evaluations()>1) assertEquals(1+2+3*2,plan.evaluations(),message);
            if(drain.steps().isEmpty()) continue;
            drained++;
            if(plan.scorePlan().compareTo(drain.scorePlan())<0) better++;
            if(planner(config,"HO").plan(run,hosts).scorePlan().compareTo(drain.scorePlan())>0) onlyWithTheStart++;
        }
        assertTrue(drained>=100 && better>=5 && onlyWithTheStart>=50,drained+" "+better+" "+onlyWithTheStart);
    }

    @Test void twoFullHostsCannotSwapAndTheLimitStopsEmptyingAHost() throws Exception {
        // Each VM would be cheaper on the other host, but both hosts are full while the VMs still hold their space.
        var small=new HostClass(1,2,1000,8192,100,100,10,1000,100,0,0); var big=new HostClass(1,4,1000,8192,100,100,10,20,100,0,0);
        var first=new HostState(0,small,HostState.Power.ON); var second=new HostState(1,big,HostState.Power.ON);
        place(0,first,2,1024); place(1,second,1,1024); place(2,second,1,1024); place(3,second,2,1024);
        for(String name:SEARCHES) assertEquals(List.of(),planner(settings(false,10,0),name).plan(1,List.of(first,second)).steps(),name);
        // Emptying host 0 takes two moves. One move alone still helps, because host 1 uses less power for the same VM.
        first=new HostState(0,small,HostState.Power.ON); second=new HostState(1,big,HostState.Power.ON); place(0,first,1,1024); place(1,first,1,1024);
        for(String name:SEARCHES) for(int limit=1;limit<=2;limit++)
            assertEquals(limit,planner(settings(false,limit,0),name).plan(1,List.of(first,second)).steps().size(),name);
    }
    @Test void anInterruptStopsTheSearch() throws Exception {
        var type=new HostClass(1,4,1000,8192,100,100,10,20,100,0,0); var hosts=List.of(new HostState(0,type,HostState.Power.ON),new HostState(1,type,HostState.Power.ON));
        place(0,hosts.getFirst(),1,1024); var config=settings(false,10,0);
        for(String name:SEARCHES) {
            Thread.currentThread().interrupt();
            try { assertThrows(CancellationException.class,()->planner(config,name).plan(1,hosts),name); } finally { Thread.interrupted(); }
        }
    }

    private static final String GENERATED="""
        {"config_version":1,"name":"searches","master_seed":3,"replications":2,"horizon_ms":300000,"unused_hosts":"off","arrival_rule":"FirstFit",
         "max_wait_ms":30000,"replanners":["RuleStartHO","RandomSearch","HO","None","GA"],"replan_every_ms":20000,"max_moves_per_round":3,"move_price_j_per_gib":10,
         "optimizer":{"population":6,"iterations":4},
         "hosts":[{"count":4,"pes":8,"mips_per_pe":2000,"ram_mib":16384,"bw_mbps":10000,"storage_mib":1000000,"idle_w":100,"max_w":250,"migration_mib_per_s":100,"boot_ms":5000,"boot_w":120}],
         "generate":{"vms":30,"gap_ms":{"min":0,"max":12000},"run_ms":[90000,30000,60000],"pes":[4,1,2],"mips_per_pe":[1500,2000],"ram_mib":[1024,4096],"bw_mbps":[100],"storage_mib":[1000]}}
        """;
    @Test void theSameSeedGivesTheSameFilesInCanonicalOrder() throws Exception {
        var first=run(temp.resolve("first"),GENERATED,null); var second=run(temp.resolve("second"),GENERATED,null);
        for(String file:List.of("config/resolved.json","raw/cases.csv","raw/hosts.csv","raw/vms.csv","raw/rounds.csv","raw/moves.csv"))
            assertEquals(-1,Files.mismatch(first.resolve(file),second.resolve(file)),file);
        assertEquals(List.of("None","HO","GA","RandomSearch","RuleStartHO","None","HO","GA","RandomSearch","RuleStartHO"),
            Files.readAllLines(first.resolve("raw/cases.csv")).stream().skip(1).map(line->line.split(",")[1]).toList());
        // The searches must really differ, or equal files prove nothing about their seeds.
        assertEquals(4,SEARCHES.stream().map(name->{
            try { return columns(rows(first,"raw/moves.csv",name),"replication","round","vm_id","target"); } catch(Exception error) { throw new AssertionError(error); }
        }).distinct().count());
    }
}
