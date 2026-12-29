package org.puneet.cloudsimplus.hiippo.placement;

import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;
import java.util.*;

/** One complete placement: each gene names the host its VM asks for, and a repair step finds another when that one is full. */
final class StaticPlacement implements SearchProblem<StaticPlacement.Placed> {
    record Placed(PlacementPlan plan,PlacementObjective.Score score) {}
    private final ScenarioSpec.Inputs inputs;
    private final Objective objective;
    private final Random hostChoice;

    /** A non-null {@code hostChoice} replaces the cheapest-host fallback by a uniform draw among the feasible hosts. */
    StaticPlacement(ScenarioSpec.Inputs inputs,Objective objective,Random hostChoice) {
        this.inputs=inputs; this.objective=Objects.requireNonNull(objective); this.hostChoice=hostChoice;
        if(PlacementObjective.normalizerWatts(inputs)<=0) throw new IllegalArgumentException("Predicted power normalization must be positive");
    }
    @Override public int dimensions() { return inputs.vms().size(); }
    @Override public Placed solve(double[] genes) {
        return repair(inputs,genes,objective,hostChoice).map(plan->new Placed(plan,PlacementObjective.score(inputs,plan,objective))).orElse(null);
    }
    @Override public double objective(Placed placed) { return placed.score.objective(); }
    @Override public double power(Placed placed) { return placed.score.powerW(); }
    @Override public boolean predatorsByPower() { return objective.kind()==Objective.Kind.POWER; }

    static Optional<PlacementPlan> repair(ScenarioSpec.Inputs inputs,double[] genes,Objective objective,Random hostChoice) {
        if(genes.length!=inputs.vms().size()) throw new IllegalArgumentException("Gene count mismatch");
        for(double g:genes) if(!Double.isFinite(g)) return Optional.empty();
        var ledger=new PlacementLedger(inputs); var ids=new ArrayList<Integer>(); int hosts=inputs.hosts().size();
        for(int vm=0;vm<genes.length;vm++) {
            if(Thread.currentThread().isInterrupted()) throw new java.util.concurrent.CancellationException("Case search cancelled");
            int host=wantedHost(genes[vm],hosts);
            if(!ledger.canPlace(vm,host)) {
                host=-1; double least=Double.POSITIVE_INFINITY;
                if(hostChoice!=null) host=randomHost(ledger,vm,hosts,hostChoice);
                else for(int h=0;h<hosts;h++) if(ledger.canPlace(vm,h)) {
                    double cost=PlacementObjective.repairCost(inputs,ledger,vm,h,objective);
                    if(cost<least) { host=h; least=cost; }
                }
            }
            if(host<0) return Optional.empty();
            ledger.place(vm,host); ids.add(host);
        }
        return Optional.of(new PlacementPlan(ids));
    }
    private static int wantedHost(double gene,int hosts) {
        return Math.min(hosts-1,(int)Math.floor(Math.clamp(gene,0,1)*hosts));
    }
    private static int randomHost(PlacementLedger ledger,int vm,int hosts,Random random) {
        int[] feasible=new int[hosts]; int count=0;
        for(int h=0;h<hosts;h++) if(ledger.canPlace(vm,h)) feasible[count++]=h;
        return count==0?-1:feasible[random.nextInt(count)];
    }
    /** One slot per rule, as genes that decode to exactly its placement; empty when it places nothing or repeats an earlier rule. */
    @Override public List<Optional<double[]>> ruleMembers() {
        var plans=new HashSet<PlacementPlan>(); var genes=new ArrayList<Optional<double[]>>(); double hosts=inputs.hosts().size();
        for(var rule:List.of(BaselinePlanner.firstFit(inputs),BaselinePlanner.bestFit(inputs),
                BaselinePlanner.greedy(inputs,objective,false),BaselinePlanner.greedy(inputs,objective,true)))
            genes.add(rule.map(BaselinePlanner.Result::plan).filter(plans::add)
                .map(plan->plan.hostIds().stream().mapToDouble(host->(host+0.5)/hosts).toArray()));
        return genes;
    }
    @Override public boolean sameRequest(double[] a,double[] b) {
        int hosts=inputs.hosts().size();
        for(int vm=0;vm<a.length;vm++) if(wantedHost(a[vm],hosts)!=wantedHost(b[vm],hosts)) return false;
        return true;
    }
}
