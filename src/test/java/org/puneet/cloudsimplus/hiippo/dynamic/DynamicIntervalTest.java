package org.puneet.cloudsimplus.hiippo.dynamic;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.math.BigInteger;
import java.nio.file.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.puneet.cloudsimplus.hiippo.dynamic.DynamicRuns.rows;

/** Rebuilds every result of many small random runs from the recorded VM and move intervals alone. */
class DynamicIntervalTest {
    @TempDir Path temp;
    /** Space held on a host from {@code start} up to, but not including, {@code end}. */
    private record Held(int host,Vm vm,long start,long end,boolean movingIn) {}

    @Test void energyWorkAndSpaceFollowFromTheIntervals() throws Exception {
        var random=new Random(13); var results=new TreeMap<String,Integer>(); var statuses=new TreeMap<String,Integer>();
        for(int run=0;run<200;run++) {
            String text=config(random,run); var folder=Files.createDirectories(temp.resolve("run-"+run));
            Files.writeString(folder.resolve("config.json"),text); var config=DynamicConfig.load(folder.resolve("config.json"));
            var directory=DynamicRunner.execute(config,folder.resolve("out"));
            for(String replanner:DynamicConfig.REPLANNERS) {
                check(config,directory,replanner,text);
                for(var move:rows(directory,"raw/moves.csv",replanner)) results.merge(move.get("result"),1,Integer::sum);
                for(var vm:rows(directory,"raw/vms.csv",replanner)) statuses.merge(vm.get("status"),1,Integer::sum);
            }
        }
        // The runs must reach every outcome, or the checks above prove less than they seem to.
        for(var result:Move.Result.values()) assertTrue(results.getOrDefault(result.name(),0)>=10,results.toString());
        assertEquals(Set.of("FINISHED","REJECTED","UNFINISHED"),statuses.keySet());
        for(int count:statuses.values()) assertTrue(count>=50,statuses.toString());
    }
    private static String config(Random random,int run) {
        boolean idle=random.nextInt(4)==0; var hosts=new ArrayList<String>();
        for(int type=0;type<1+random.nextInt(3);type++) {
            int idleW=1+random.nextInt(150);
            hosts.add("{\"count\":"+(1+random.nextInt(3))+",\"pes\":"+(4+random.nextInt(5))+",\"mips_per_pe\":"+(1000+random.nextInt(3)*333)
                +",\"ram_mib\":"+(4096+random.nextInt(8000))+",\"bw_mbps\":1000,\"storage_mib\":5000,\"idle_w\":"+idleW+",\"max_w\":"+(idleW+random.nextInt(150))
                +",\"migration_mib_per_s\":"+(20+random.nextInt(300))+(idle?"":",\"boot_ms\":"+random.nextInt(3)*2500+",\"boot_w\":"+random.nextInt(200))+"}");
        }
        String rule=List.of("FirstFit","BestFit","Greedy").get(random.nextInt(3));
        return "{\"config_version\":1,\"name\":\"intervals\",\"master_seed\":"+run+",\"replications\":1,\"horizon_ms\":120000,\"unused_hosts\":\""+(idle?"idle":"off")
            +"\",\"arrival_rule\":\""+rule+"\",\"max_wait_ms\":"+random.nextInt(4)*4000+",\"replanners\":[\"None\",\"Drain\",\"HO\",\"GA\",\"RandomSearch\",\"RuleStartHO\"],\"optimizer\":{\"population\":4,\"iterations\":3},\"replan_every_ms\":"
            +(1+random.nextInt(10))*2000+",\"max_moves_per_round\":"+(1+random.nextInt(8))+",\"move_price_j_per_gib\":"+random.nextInt(3)*20
            +",\"migration_slowdown_percent\":"+random.nextInt(91)+",\"hosts\":["+String.join(",",hosts)+"],\"generate\":{\"vms\":30,\"gap_ms\":[0,0,1000,2500,4000]"
            +",\"run_ms\":{\"min\":1,\"max\":150000},\"pes\":[1,1,2,3],\"mips_per_pe\":[500,777,1000],\"ram_mib\":{\"min\":100,\"max\":2500},\"bw_mbps\":[50,300],\"storage_mib\":[500,1500]}}";
    }

    private static void check(DynamicConfig config,Path run,String replanner,String message) throws Exception {
        long horizon=config.horizonMs(); int slowdown=config.slowdownPercent();
        var types=new ArrayList<HostClass>(); for(var type:config.hosts()) types.addAll(Collections.nCopies(type.count(),type));
        var trace=config.trace(0).vms(); var held=new ArrayList<Held>();
        var moves=rows(run,"raw/moves.csv",replanner).stream().filter(move->!move.get("start_ms").isEmpty()).toList();
        var busy=new long[types.size()]; var work=BigInteger.ZERO; var vms=rows(run,"raw/vms.csv",replanner);
        for(var row:vms) {
            var vm=trace.get(Integer.parseInt(row.get("vm_id"))); long remaining=100*vm.runMs();
            long end=row.get("end_ms").isEmpty()?horizon:Long.parseLong(row.get("end_ms"));
            if(!row.get("placed_ms").isEmpty()) {
                int host=Integer.parseInt(row.get("first_host")); long since=Long.parseLong(row.get("placed_ms")), start=row.get("start_ms").isEmpty()?horizon:Long.parseLong(row.get("start_ms"));
                for(var move:moves) {
                    if(!move.get("vm_id").equals(row.get("vm_id"))) continue;
                    long from=Long.parseLong(move.get("start_ms")), to=Long.parseLong(move.get("end_ms")); int target=Integer.parseInt(move.get("target"));
                    assertEquals(host,Integer.parseInt(move.get("source")),message);
                    busy[target]+=slowdown*vm.mips()*(to-from); remaining+=slowdown*(to-from);
                    boolean done=move.get("result").equals("DONE");
                    held.add(new Held(target,vm,from,done?to:Math.min(to,end),true));
                    if(done) { held.add(new Held(host,vm,since,to,false)); busy[host]+=100*vm.mips()*(to-Math.max(since,start)); host=target; since=to; }
                }
                held.add(new Held(host,vm,since,end,false)); busy[host]+=100*vm.mips()*(end-Math.max(since,start)); remaining-=100*(end-start);
                assertEquals(host,Integer.parseInt(row.get("last_host")),message);
            }
            // The last millisecond may need only part of the work it offers.
            if(row.get("status").equals("FINISHED")) { assertTrue(remaining<=0 && remaining>-100,message); remaining=0; }
            assertEquals(remaining,Long.parseLong(row.get("remaining_percent_ms")),message);
            work=work.add(BigInteger.valueOf(vm.mips()).multiply(BigInteger.valueOf(100*vm.runMs()-remaining)));
        }
        var summary=DynamicRuns.summary(run,replanner); long energy=0, boots=0; var hosts=rows(run,"raw/hosts.csv",replanner);
        for(int host=0;host<types.size();host++) {
            var type=types.get(host); var row=hosts.get(host); long on=horizon, booting=0; int bootCount=0;
            if(!config.unusedHostsIdle()) {
                // A host is on or booting exactly while something is reserved on it.
                int id=host; long until=-1; on=0;
                for(var item:held.stream().filter(item->item.host()==id).sorted(Comparator.comparingLong(Held::start)).toList()) {
                    if(item.start()>until) { bootCount++; booting+=Math.min(type.bootMs(),horizon-item.start()); on-=Math.min(type.bootMs(),horizon-item.start()); until=item.start(); }
                    if(item.end()>until) { on+=item.end()-until; until=item.end(); }
                }
            }
            long cpu=BigInteger.valueOf(type.maxW()-type.idleW()).multiply(BigInteger.valueOf(busy[host])).divide(BigInteger.valueOf(100*type.mips())).longValueExact();
            assertEquals(List.of(on,booting,busy[host],(long)bootCount,type.idleW()*on,cpu,type.bootW()*booting),
                List.of("on_ms","booting_ms","busy_percent_mips_ms","boots","energy_idle_mj","energy_cpu_mj","energy_boot_mj").stream().map(key->Long.parseLong(row.get(key))).toList(),message);
            energy+=type.idleW()*on+cpu+type.bootW()*booting; boots+=bootCount;
        }
        assertEquals(energy,Long.parseLong(summary.get("energy_mj")),message); assertEquals(boots,Long.parseLong(summary.get("boots")),message);
        assertEquals(work.divide(BigInteger.valueOf(100)).toString(),summary.get("work_done_mips_ms"),message);
        for(var instant:held.stream().map(Held::start).distinct().toList())
            for(int host=0;host<types.size();host++) space(types.get(host),host,held,instant,Integer.MAX_VALUE,message);
        oneMovePerHost(moves,message);
        waitingVmsFitNowhere(config,types,trace,vms,held,message);
        assertEquals(Long.parseLong(summary.get("moves_planned")),List.of("done","rejected","aborted","dropped","cut").stream().mapToLong(key->Long.parseLong(summary.get("moves_"+key))).sum(),message);
        assertEquals(rows(run,"raw/moves.csv",replanner).size(),Integer.parseInt(summary.get("moves_planned")),message);
    }
    /** What was free when VM {@code before} had its turn at an instant. Later VMs and moves take their space after it. */
    private static Room space(HostClass type,int host,List<Held> held,long instant,int before,String message) {
        long pes=type.pes(), mips=type.mips(), ram=type.ramMiB(), bw=type.bwMbps(), storage=type.storageMiB(); var room=new Room(type);
        for(var item:held) {
            if(item.host()!=host || item.start()>instant || item.end()<=instant) continue;
            if(before!=Integer.MAX_VALUE && item.start()==instant && (item.vm().id()>before || item.movingIn())) continue;
            room.take(item.vm()); pes-=item.vm().pes(); mips-=item.vm().mips(); ram-=item.vm().ramMiB(); bw-=item.vm().bwMbps(); storage-=item.vm().storageMiB();
        }
        assertTrue(pes>=0 && mips>=0 && ram>=0 && bw>=0 && storage>=0,message);
        return room;
    }
    private static void oneMovePerHost(List<Map<String,String>> moves,String message) {
        for(var a:moves) for(var b:moves) {
            if(a==b || Long.parseLong(a.get("start_ms"))>=Long.parseLong(b.get("end_ms")) || Long.parseLong(b.get("start_ms"))>=Long.parseLong(a.get("end_ms"))) continue;
            assertTrue(Collections.disjoint(List.of(a.get("source"),a.get("target")),List.of(b.get("source"),b.get("target"))),message);
        }
    }
    private static void waitingVmsFitNowhere(DynamicConfig config,List<HostClass> types,List<Vm> trace,List<Map<String,String>> rows,List<Held> held,String message) {
        var instants=new TreeSet<Long>(); for(var item:held) { instants.add(item.start()); instants.add(item.end()); }
        for(var vm:trace) {
            var row=rows.get(vm.id()); boolean placed=!row.get("placed_ms").isEmpty();
            // A rejected VM had its last try at the instant it gave up; a placed one waited until just before its start.
            long last=placed?Long.parseLong(row.get("placed_ms"))-1:row.get("end_ms").isEmpty()?config.horizonMs()-1:Long.parseLong(row.get("end_ms"));
            instants.add(vm.arrivalMs());
            for(long instant:vm.arrivalMs()<=last?instants.subSet(vm.arrivalMs(),true,last,true):List.<Long>of())
                for(int host=0;host<types.size();host++)
                    assertFalse(space(types.get(host),host,held,instant,vm.id(),message).fits(vm),"VM "+vm.id()+" fits host "+host+" at "+instant+": "+message);
            if(row.get("status").equals("REJECTED")) assertEquals(vm.arrivalMs()+config.maxWaitMs(),last,message);
        }
    }
}
