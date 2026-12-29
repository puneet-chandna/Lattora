package org.puneet.cloudsimplus.hiippo.dynamic;

import java.util.*;

/** Tries to empty hosts completely, the least used first, and keeps each step only if the score improves. */
final class Drain implements Replanner {
    private final DynamicConfig config;

    Drain(DynamicConfig config) { this.config=config; }

    @Override public Plan plan(int round,List<HostState> hosts) { return new Round(hosts).plan(); }

    private final class Round {
        private final List<HostState> hosts;
        private final Draft draft;
        /** Indexed by host ID. */
        private final boolean[] emptied, received;

        Round(List<HostState> hosts) {
            this.hosts=hosts; draft=new Draft(config,hosts); emptied=new boolean[hosts.size()]; received=new boolean[hosts.size()];
        }
        Plan plan() {
            var stay=draft.score(); var best=stay; int evaluations=1;
            // Utilization is compared as cross products, which stay far below 64 bits.
            var leastUsed=new ArrayList<>(hosts);
            leastUsed.sort((a,b)->Long.compare(a.reservedMips()*b.type.mips(),b.reservedMips()*a.type.mips()));
            var cheapest=new ArrayList<>(hosts);
            cheapest.sort((a,b)->Long.compare(watts(a)*b.type.mips(),watts(b)*a.type.mips()));
            for(var host:leastUsed) {
                if(host.power()!=HostState.Power.ON || host.receiving() || received[host.id]) continue;
                var leaving=host.vms.stream().filter(vm->vm.move==null).toList();
                if(leaving.isEmpty() || draft.size()+leaving.size()>config.maxMovesPerRound()) continue;
                int before=draft.size();
                for(var vm:leaving) {
                    var target=target(vm,cheapest);
                    if(target==null) break;
                    draft.add(vm,target);
                }
                boolean keep=false;
                if(draft.size()==before+leaving.size()) {
                    var score=draft.score(); evaluations++;
                    if(score.compareTo(best)<0) { best=score; keep=true; }
                }
                if(keep) {
                    emptied[host.id]=true;
                    for(var step:draft.steps().subList(before,draft.size())) received[step.target().id]=true;
                } else draft.undoTo(before);
            }
            return new Plan(draft.steps(),evaluations,stay,best);
        }
        private HostState target(VmState vm,List<HostState> cheapest) {
            for(var host:cheapest)
                if(host.power()==HostState.Power.ON && host!=vm.host && !emptied[host.id] && draft.fits(vm,host)) return host;
            return null;
        }
        private static long watts(HostState host) { return host.type.maxW()-host.type.idleW(); }
    }
}
