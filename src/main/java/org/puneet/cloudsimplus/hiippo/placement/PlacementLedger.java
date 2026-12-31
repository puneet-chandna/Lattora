package org.puneet.cloudsimplus.hiippo.placement;

import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;

/** Integer reservations; subtraction avoids overflow when checking a new request. */
public final class PlacementLedger {
    private final ScenarioSpec.Inputs inputs;
    private final long[][] used;
    private final boolean[] assigned;
    public PlacementLedger(ScenarioSpec.Inputs inputs) {
        this.inputs=inputs; used=new long[inputs.hosts().size()][5]; assigned=new boolean[inputs.vms().size()];
    }
    private long[] capacity(int host) {
        var h=inputs.hosts().get(host);
        return new long[]{inputs.allowedPes(h),h.totalMips(),h.ramMiB(),h.bwMbps(),h.storageMiB()};
    }
    private long[] demand(int vm) {
        var v=inputs.vms().get(vm);
        return new long[]{v.pes(),inputs.neededMips(v),v.ramMiB(),v.bwMbps(),v.storageMiB()};
    }
    public boolean canPlace(int vm,int host) {
        if(vm<0 || vm>=assigned.length || host<0 || host>=used.length) throw new IllegalArgumentException("Unknown VM or host");
        if(assigned[vm] || !inputs.hostSuits(inputs.vms().get(vm),inputs.hosts().get(host))) return false;
        var cap=capacity(host); var request=demand(vm);
        for(int d=0;d<5;d++) if(request[d]>cap[d]-used[host][d]) return false;
        return true;
    }
    public void place(int vm,int host) {
        if(!canPlace(vm,host)) throw new IllegalArgumentException("Infeasible or duplicate VM "+vm+" on host "+host);
        var request=demand(vm); for(int d=0;d<5;d++) used[host][d]+=request[d];
        assigned[vm]=true;
    }
    public double residualAfter(int vm,int host) {
        if(!canPlace(vm,host)) throw new IllegalArgumentException("Infeasible placement");
        var cap=capacity(host); var request=demand(vm); double sum=0;
        for(int d=0;d<5;d++) sum+=(double)(cap[d]-used[host][d]-request[d])/cap[d];
        return sum/5;
    }
    public double incrementalWatts(int vm,int host) { return incrementalWatts(vm,host,false); }
    /** Opening an unused host adds its idle watts, unless unused hosts already idle. */
    public double incrementalWatts(int vm,int host,boolean unusedHostsIdle) {
        if(!canPlace(vm,host)) throw new IllegalArgumentException("Infeasible placement");
        var h=inputs.hosts().get(host);
        return (used[host][1]==0 && !unusedHostsIdle?h.idleW():0)+(h.maxW()-h.idleW())*(inputs.neededMips(inputs.vms().get(vm))/(double)h.totalMips());
    }
    /** Reserved MIPS fraction after admitting the VM; a placement-time quantity, never observed utilization. */
    public double reservedFractionAfter(int vm,int host) {
        if(!canPlace(vm,host)) throw new IllegalArgumentException("Infeasible placement");
        return (used[host][1]+inputs.neededMips(inputs.vms().get(vm)))/(double)inputs.hosts().get(host).totalMips();
    }
}
