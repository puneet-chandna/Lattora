package org.puneet.cloudsimplus.hiippo.scenario;

import java.util.*;

/** Independent constructive feasibility check; never a planner or repair input. */
public final class Witness {
    private Witness() {}
    /** First rejected dimension of the round-robin witness, in host then dimension order; null when it constructs. */
    public record Failure(int host,String dimension,long demand,long capacity) {}
    public static void validate(ScenarioSpec.Inputs inputs) {
        var failure=failure(inputs);
        if(failure==null) return;
        if(failure.dimension().equals("per_pe_mips")) throw new IllegalArgumentException("Witness per-PE MIPS exceeded");
        throw new IllegalArgumentException("Witness capacity exceeded on host "+failure.host());
    }
    /** Non-throwing form of {@link #validate}; never a planner or repair input. */
    public static boolean constructs(ScenarioSpec.Inputs inputs) { return failure(inputs)==null; }
    public static Failure failure(ScenarioSpec.Inputs inputs) {
        for(var host:inputs.hosts()) {
            long pes=0,mips=0,ram=0,bw=0,storage=0; int widest=0;
            for(var vm:inputs.vms()) if(vm.id()%inputs.hosts().size()==host.id()) {
                if(vm.mipsPerPe()>host.mipsPerPe()) return new Failure(host.id(),"per_pe_mips",vm.mipsPerPe(),host.mipsPerPe());
                pes=Math.addExact(pes,vm.pes()); mips=Math.addExact(mips,inputs.neededMips(vm)); ram=Math.addExact(ram,vm.ramMiB());
                bw=Math.addExact(bw,vm.bwMbps()); storage=Math.addExact(storage,vm.storageMiB());
                widest=Math.max(widest,vm.pes());
            }
            if(pes>inputs.allowedPes(host)) return new Failure(host.id(),"pes",pes,inputs.allowedPes(host));
            if(mips>host.totalMips()) return new Failure(host.id(),"mips",mips,host.totalMips());
            if(ram>host.ramMiB()) return new Failure(host.id(),"ram_mib",ram,host.ramMiB());
            if(bw>host.bwMbps()) return new Failure(host.id(),"bw_mbps",bw,host.bwMbps());
            if(storage>host.storageMiB()) return new Failure(host.id(),"storage_mib",storage,host.storageMiB());
            if(widest>host.pes()) return new Failure(host.id(),"vm_pes",widest,host.pes());       // Only with overcommit.
        }
        return null;
    }
    /** The rules of {@link #find}, in the order they are tried; the Python model uses the same names. */
    public static final List<String> RULES=List.of("round_robin","first_fit","first_fit_decreasing_pes","first_fit_decreasing_mips",
        "first_fit_decreasing_ram_mib","first_fit_decreasing_bw_mbps","first_fit_decreasing_storage_mib");
    /** A complete placement and the rule that built it; {@code hostIds} is indexed by VM id. */
    public record Placement(String rule,List<Integer> hostIds) {}
    /**
     * First rule that places every VM, or null when none does; null is not a proof of infeasibility.
     * The decreasing rules take the largest VM first in one dimension and fill the slowest hosts first,
     * so hosts fast enough for a demanding VM are not used up by the others.
     */
    public static Placement find(ScenarioSpec.Inputs inputs) {
        if(constructs(inputs)) return new Placement(RULES.get(0),roundRobin(inputs));
        var hostIds=firstFit(inputs,inputs.vms(),inputs.hosts());
        if(hostIds!=null) return new Placement(RULES.get(1),hostIds);
        var hosts=new ArrayList<>(inputs.hosts()); hosts.sort(Comparator.comparingLong(ScenarioSpec.HostSpec::mipsPerPe));
        for(int d=0;d<5;d++) {
            int dimension=d; var vms=new ArrayList<>(inputs.vms());
            vms.sort(Comparator.comparingLong(vm->-demand(inputs,vm)[dimension]));
            hostIds=firstFit(inputs,vms,hosts);
            if(hostIds!=null) return new Placement(RULES.get(2+d),hostIds);
        }
        return null;
    }
    private static List<Integer> roundRobin(ScenarioSpec.Inputs inputs) {
        return inputs.vms().stream().map(vm->vm.id()%inputs.hosts().size()).toList();
    }
    private static long[] demand(ScenarioSpec.Inputs inputs,ScenarioSpec.VmSpec vm) {
        return new long[]{vm.pes(),inputs.neededMips(vm),vm.ramMiB(),vm.bwMbps(),vm.storageMiB()};
    }
    private static List<Integer> firstFit(ScenarioSpec.Inputs inputs,List<ScenarioSpec.VmSpec> vms,List<ScenarioSpec.HostSpec> hosts) {
        var free=new long[hosts.size()][]; var hostIds=new Integer[vms.size()];
        for(int h=0;h<free.length;h++) {
            var host=hosts.get(h); free[h]=new long[]{inputs.allowedPes(host),host.totalMips(),host.ramMiB(),host.bwMbps(),host.storageMiB()};
        }
        for(var vm:vms) {
            var demand=demand(inputs,vm); int h=0;
            while(h<free.length && (!inputs.hostSuits(vm,hosts.get(h)) || !fits(demand,free[h]))) h++;
            if(h==free.length) return null;
            for(int d=0;d<5;d++) free[h][d]-=demand[d];
            hostIds[vm.id()]=hosts.get(h).id();
        }
        return List.of(hostIds);
    }
    private static boolean fits(long[] demand,long[] free) {
        for(int d=0;d<5;d++) if(demand[d]>free[d]) return false;
        return true;
    }
    public static void validateNative(ScenarioSpec.Inputs inputs) { validateNative(inputs,roundRobin(inputs)); }
    /** The simulator's own admission must accept the witness that the integer check accepted. */
    static void validateNative(ScenarioSpec.Inputs inputs,List<Integer> hostIds) {
        var objects=ScenarioObjects.create(inputs);
        // Native allocations are cumulative and confined to disposable fresh objects.
        for(var vm:objects.vms()) {
            var host=objects.hosts().get(hostIds.get((int)vm.getId()));
            if(!host.createVm(vm).fully()) throw new IllegalArgumentException("Native witness rejected VM "+vm.getId());
        }
    }
}
