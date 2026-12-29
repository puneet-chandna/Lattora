package org.puneet.cloudsimplus.hiippo.dynamic;

import java.math.BigInteger;
import java.util.*;

/** Tries to empty hosts completely, the least used first, and keeps each step only if the score improves. */
final class Drain implements Replanner {
    private final DynamicConfig config;

    Drain(DynamicConfig config) { this.config=config; }

    @Override public Plan plan(List<HostState> hosts) { return new Round(hosts).plan(); }

    /** The plan so far, and what each host would hold after it. Host lists and arrays are indexed by host ID. */
    private final class Round {
        private final List<HostState> hosts;
        private final Room[] free;
        /** MIPS reserved once all active and planned moves are done. */
        private final long[] settled;
        private final boolean[] emptied, received;
        private final List<Step> steps=new ArrayList<>();
        private long power, movedMiB;

        Round(List<HostState> hosts) {
            this.hosts=hosts; int count=hosts.size();
            free=new Room[count]; settled=new long[count]; emptied=new boolean[count]; received=new boolean[count];
            for(var host:hosts) {
                free[host.id]=new Room(host.free);
                boolean sending=host.move!=null && host.move.source==host;
                settled[host.id]=host.reservedMips()-(sending?host.move.vm.vm.mips():0);
                power+=energy(host,settled[host.id]);
            }
        }
        Plan plan() {
            var stay=score(); var best=stay; int evaluations=1;
            // Utilization is compared as cross products, which stay far below 64 bits.
            var leastUsed=new ArrayList<>(hosts);
            leastUsed.sort((a,b)->Long.compare(a.reservedMips()*b.type.mips(),b.reservedMips()*a.type.mips()));
            var cheapest=new ArrayList<>(hosts);
            cheapest.sort((a,b)->Long.compare(watts(a)*b.type.mips(),watts(b)*a.type.mips()));
            for(var host:leastUsed) {
                if(host.power()!=HostState.Power.ON || host.receiving() || received[host.id]) continue;
                var leaving=host.vms.stream().filter(vm->vm.move==null).toList();
                if(leaving.isEmpty() || steps.size()+leaving.size()>config.maxMovesPerRound()) continue;
                int before=steps.size();
                for(var vm:leaving) {
                    var target=target(vm,cheapest);
                    if(target==null) break;
                    add(new Step(vm,target));
                }
                boolean keep=false;
                if(steps.size()==before+leaving.size()) {
                    var score=score(); evaluations++;
                    if(score.compareTo(best)<0) { best=score; keep=true; }
                }
                if(keep) {
                    emptied[host.id]=true;
                    for(var step:steps.subList(before,steps.size())) received[step.target().id]=true;
                } else while(steps.size()>before) undo();
            }
            return new Plan(steps,evaluations,stay,best);
        }
        private HostState target(VmState vm,List<HostState> cheapest) {
            for(var host:cheapest)
                if(host.power()==HostState.Power.ON && host!=vm.host && !emptied[host.id] && free[host.id].fits(vm.vm)) return host;
            return null;
        }
        private void add(Step step) {
            steps.add(step); free[step.target().id].take(step.vm().vm);
            settle(step.vm().host,step.target(),step.vm().vm.mips()); movedMiB+=step.vm().vm.ramMiB();
        }
        private void undo() {
            var step=steps.removeLast(); free[step.target().id].give(step.vm().vm);
            settle(step.target(),step.vm().host,step.vm().vm.mips()); movedMiB-=step.vm().vm.ramMiB();
        }
        private void settle(HostState from,HostState to,long mips) { change(from,-mips); change(to,mips); }
        private void change(HostState host,long mips) {
            power-=energy(host,settled[host.id]); settled[host.id]+=mips; power+=energy(host,settled[host.id]);
        }
        /** Predicted energy until the next round plus the price of the moves. Only the price can pass 64 bits. */
        private BigInteger score() {
            return BigInteger.valueOf(1000*config.movePriceJPerGiB()).multiply(BigInteger.valueOf(movedMiB)).shiftRight(10)
                .add(BigInteger.valueOf(power));
        }
        private long energy(HostState host,long mips) {
            long period=config.replanEveryMs(), idle=host.type.idleW()*period;
            if(mips==0) return config.unusedHostsIdle()?idle:0;
            return idle+watts(host)*period*mips/host.type.mips();
        }
        private static long watts(HostState host) { return host.type.maxW()-host.type.idleW(); }
    }
}
