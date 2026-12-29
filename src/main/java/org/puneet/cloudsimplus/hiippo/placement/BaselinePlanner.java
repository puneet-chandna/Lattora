package org.puneet.cloudsimplus.hiippo.placement;

import java.util.*;
import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;

public final class BaselinePlanner {
    private BaselinePlanner() {}
    public record Result(PlacementPlan plan,double objectiveWatts) { public int evaluations() { return 1; } }
    public static Optional<Result> firstFit(ScenarioSpec.Inputs inputs) { return plan(inputs,false); }
    public static Optional<Result> bestFit(ScenarioSpec.Inputs inputs) { return plan(inputs,true); }
    /**
     * Places each VM on the host that adds the least objective cost, using the same rule as the optimizer's repair.
     * {@code decreasing} takes VMs by total MIPS, then RAM, largest first; otherwise by VM id. The lowest host id wins ties.
     */
    public static Optional<Result> greedy(ScenarioSpec.Inputs inputs,Objective objective,boolean decreasing) {
        var order=new ArrayList<>(inputs.vms());
        if(decreasing) order.sort(Comparator.comparingLong(ScenarioSpec.VmSpec::totalMips).reversed()
            .thenComparing(Comparator.comparingLong(ScenarioSpec.VmSpec::ramMiB).reversed()).thenComparingInt(ScenarioSpec.VmSpec::id));
        var ledger=new PlacementLedger(inputs); var hosts=new Integer[inputs.vms().size()];
        for(var vm:order) {
            if(Thread.currentThread().isInterrupted()) throw new java.util.concurrent.CancellationException("Case placement cancelled");
            int selected=-1; double least=Double.POSITIVE_INFINITY;
            for(var host:inputs.hosts()) if(ledger.canPlace(vm.id(),host.id())) {
                double cost=PlacementObjective.repairCost(inputs,ledger,vm.id(),host.id(),objective);
                if(cost<least) { least=cost; selected=host.id(); }
            }
            if(selected<0) return Optional.empty();
            ledger.place(vm.id(),selected); hosts[vm.id()]=selected;
        }
        var plan=new PlacementPlan(Arrays.asList(hosts));
        return Optional.of(new Result(plan,PlacementObjective.score(inputs,plan,objective).powerW()));
    }
    private static Optional<Result> plan(ScenarioSpec.Inputs inputs,boolean bestFit) {
        var ledger=new PlacementLedger(inputs); var ids=new ArrayList<Integer>();
        for(var vm:inputs.vms()) {
            if(Thread.currentThread().isInterrupted()) throw new java.util.concurrent.CancellationException("Case placement cancelled");
            int selected=-1; double best=Double.POSITIVE_INFINITY;
            for(var host:inputs.hosts()) if(ledger.canPlace(vm.id(),host.id())) {
                double score=bestFit?ledger.residualAfter(vm.id(),host.id()):0;
                if(score<best) { best=score; selected=host.id(); }
                if(!bestFit) break;
            }
            if(selected<0) return Optional.empty();
            ledger.place(vm.id(),selected); ids.add(selected);
        }
        var plan=new PlacementPlan(ids);
        return Optional.of(new Result(plan,PlacementObjective.watts(inputs,plan)));
    }
}
