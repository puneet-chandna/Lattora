package org.puneet.cloudsimplus.hiippo.dynamic;

import java.math.BigInteger;
import java.util.*;

/**
 * The moves planned so far in one round, and what each host would hold after them. Adding or undoing a move touches
 * only its two hosts, so the score is always up to date. Arrays are indexed by host ID.
 */
final class Draft {
    private final DynamicConfig config;
    private final Room[] free;
    /** MIPS reserved once all active and planned moves are done. */
    private final long[] settled;
    private final List<Replanner.Step> steps=new ArrayList<>();
    private long power, movedMiB;

    Draft(DynamicConfig config,List<HostState> hosts) {
        this.config=config; free=new Room[hosts.size()]; settled=new long[hosts.size()];
        for(var host:hosts) {
            free[host.id]=new Room(host.free);
            boolean sending=host.move!=null && host.move.source==host;
            settled[host.id]=host.reservedMips()-(sending?host.move.vm.vm.mips():0);
            power+=energy(host,settled[host.id]);
        }
    }
    int size() { return steps.size(); }
    List<Replanner.Step> steps() { return steps; }
    /** On top of everything reserved now and every move planned so far. Planned moves free nothing on their source. */
    boolean fits(VmState vm,HostState target) { return free[target.id].fits(vm.vm); }
    void add(VmState vm,HostState target) {
        steps.add(new Replanner.Step(vm,target)); free[target.id].take(vm.vm);
        settle(vm.host,target,vm.vm.mips()); movedMiB+=vm.vm.ramMiB();
    }
    /** Takes back the last moves until {@code count} are left. */
    void undoTo(int count) {
        while(steps.size()>count) {
            var step=steps.removeLast(); free[step.target().id].give(step.vm().vm);
            settle(step.target(),step.vm().host,step.vm().vm.mips()); movedMiB-=step.vm().vm.ramMiB();
        }
    }
    private void settle(HostState from,HostState to,long mips) { change(from,-mips); change(to,mips); }
    private void change(HostState host,long mips) {
        power-=energy(host,settled[host.id]); settled[host.id]+=mips; power+=energy(host,settled[host.id]);
    }
    /** Predicted energy until the next round plus the price of the moves. Only the price can pass 64 bits. */
    BigInteger score() {
        return BigInteger.valueOf(1000*config.movePriceJPerGiB()).multiply(BigInteger.valueOf(movedMiB)).shiftRight(10)
            .add(BigInteger.valueOf(power));
    }
    private long energy(HostState host,long mips) {
        long period=config.replanEveryMs(), idle=host.type.idleW()*period;
        if(mips==0) return config.unusedHostsIdle()?idle:0;
        return idle+(host.type.maxW()-host.type.idleW())*period*mips/host.type.mips();
    }
}
