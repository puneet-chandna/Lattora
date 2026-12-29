package org.puneet.cloudsimplus.hiippo.dynamic;

import java.util.*;

/** Chooses the host for one waiting VM: the lowest cost wins, then the lower host ID. */
enum ArrivalRule {
    FirstFit { long cost(HostState host,Vm vm) { return 0; } },
    BestFit { long cost(HostState host,Vm vm) { return host.free.mips()-vm.mips(); } },
    Greedy {
        long cost(HostState host,Vm vm) {
            long boot=host.power()==HostState.Power.OFF?host.type.idleW()*host.type.mips():0;
            return (host.type.maxW()-host.type.idleW())*vm.mips()+boot;
        }
    };
    /** The cost multiplied by the host's total MIPS, so that fractions are compared exactly. */
    abstract long cost(HostState host,Vm vm);

    /** Returns null when the VM fits on none of the candidate host IDs. */
    HostState choose(List<HostState> hosts,BitSet candidates,Vm vm) {
        HostState best=null; long bestCost=0;
        for(int id=candidates.nextSetBit(0);id>=0;id=candidates.nextSetBit(id+1)) {
            var host=hosts.get(id);
            if(!host.free.fits(vm)) continue;
            if(this==FirstFit) return host;
            long cost=cost(host,vm);
            // Costs stay below 2^35 and MIPS below 2^20.
            if(best==null || cost*best.type.mips()<bestCost*host.type.mips()) { best=host; bestCost=cost; }
        }
        return best;
    }
}
