package org.puneet.cloudsimplus.hiippo.dynamic;

import java.math.BigInteger;
import java.util.*;

/** One host during a case. Time and busy CPU are added up only when its power state or load changes. */
final class HostState {
    enum Power { OFF, BOOTING, ON }

    final int id;
    final HostClass type;
    final Room free;
    /** VMs that run or will start here, by ID. A VM that is moving in is still listed on its source. */
    final TreeSet<VmState> vms=new TreeSet<>(Comparator.comparingInt((VmState state)->state.vm.id()));
    /** The active move this host takes part in, or null. */
    Move move;
    long bootEndMs;
    private Power power;
    private long load, sinceMs, onMs, bootingMs, busyPercentMipsMs, boots;

    HostState(int id,HostClass type,Power power) { this.id=id; this.type=type; this.power=power; free=new Room(type); }

    Power power() { return power; }
    long reservedMips() { return type.mips()-free.mips(); }
    boolean empty() { return free.mips()==type.mips(); }
    boolean receiving() { return move!=null && move.target==this; }

    void switchTo(Power next,long now) {
        addUp(now); power=next;
        if(next==Power.BOOTING) bootEndMs=now+type.bootMs();
    }
    void countBoot() { boots++; }
    /** Change the busy CPU, in percent-MIPS. */
    void load(long change,long now) { addUp(now); load+=change; }
    void addUp(long now) {
        long ms=now-sinceMs; sinceMs=now;
        if(power==Power.BOOTING) bootingMs+=ms;
        if(power==Power.ON) { onMs+=ms; busyPercentMipsMs+=load*ms; }
    }

    long onMs() { return onMs; }
    long bootingMs() { return bootingMs; }
    long busyPercentMipsMs() { return busyPercentMipsMs; }
    long boots() { return boots; }
    long idleEnergyMj() { return type.idleW()*onMs; }
    long bootEnergyMj() { return type.bootW()*bootingMs; }
    /** The product can pass 64 bits; the quotient is at most the maximum power for the whole run. */
    long cpuEnergyMj() {
        return BigInteger.valueOf(type.maxW()-type.idleW()).multiply(BigInteger.valueOf(busyPercentMipsMs))
            .divide(BigInteger.valueOf(100*type.mips())).longValueExact();
    }
}
