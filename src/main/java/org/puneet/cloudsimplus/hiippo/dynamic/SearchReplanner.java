package org.puneet.cloudsimplus.hiippo.dynamic;

import org.puneet.cloudsimplus.hiippo.placement.Search;
import org.puneet.cloudsimplus.hiippo.placement.SearchProblem;
import org.puneet.cloudsimplus.hiippo.scenario.Seeds;
import java.math.BigInteger;
import java.util.*;

/** Searches for the best set of moves with HO, GA, RandomSearch or RuleStartHO. Every round is a new search with its own seed. */
final class SearchReplanner implements Replanner {
    private final DynamicConfig config;
    private final Search.Algorithm algorithm;
    private final int replication;

    SearchReplanner(DynamicConfig config,Search.Algorithm algorithm,int replication) {
        this.config=config; this.algorithm=algorithm; this.replication=replication;
    }

    @Override public Plan plan(int round,List<HostState> hosts) {
        var moves=new Moves(config,round,hosts); var stay=moves.draft.score();
        if(moves.vms.length==0 || moves.targets.length<2) return new Plan(List.of(),1,stay,stay);
        long seed=Seeds.derive(config.masterSeed(),"dynamic",config.name(),replication,"optimizer",algorithm+":"+round);
        var best=Search.best(moves,algorithm,config.population(),config.iterations(),seed);
        int evaluations=1+Search.budget(config.population(),config.iterations());
        if(best.solution().compareTo(stay)>=0) return new Plan(List.of(),evaluations,stay,stay);
        moves.decode(best.genes());
        return new Plan(moves.draft.steps(),evaluations,stay,best.solution());
    }

    /** One gene for each VM that may move. A solution is only the exact score, because the genes give the moves again. */
    private static final class Moves implements SearchProblem<BigInteger> {
        private final DynamicConfig config;
        private final int round;
        private final List<HostState> hosts;
        private final Draft draft;
        private final int maxMoves;
        private final HostState[] targets;
        private final VmState[] vms;

        Moves(DynamicConfig config,int round,List<HostState> hosts) {
            this.config=config; this.round=round; this.hosts=hosts; draft=new Draft(config,hosts); maxMoves=config.maxMovesPerRound();
            targets=hosts.stream().filter(host->host.power()==HostState.Power.ON).toArray(HostState[]::new);
            vms=Arrays.stream(targets).flatMap(host->host.vms.stream()).filter(vm->vm.move==null)
                .sorted(Comparator.comparingInt(vm->vm.vm.id())).toArray(VmState[]::new);
        }
        @Override public int dimensions() { return vms.length; }
        @Override public BigInteger solve(double[] genes) {
            decode(genes); var score=draft.score(); draft.undoTo(0); return score;
        }
        /** The search compares scores rounded to the nearest double. */
        @Override public double objective(BigInteger score) { return score.doubleValue(); }

        /** Below 0.5 a VM stays, which is -1. The upper half chooses among the hosts. */
        private int choice(double gene) {
            int count=targets.length;
            return gene<0.5?-1:Math.min(count-1,(int)Math.floor((gene-0.5)*2*count));
        }
        @Override public boolean sameRequest(double[] a,double[] b) {
            for(int i=0;i<a.length;i++) if(choice(a[i])!=choice(b[i])) return false;
            return true;
        }
        /** Drain's plan, if it has moves, with each gene in the middle of its choice. The moves fit in any order, because planned moves free nothing. */
        @Override public List<Optional<double[]>> ruleMembers() {
            var steps=new Drain(config).plan(round,hosts).steps();
            if(steps.isEmpty()) return List.of();
            var genes=new double[vms.length]; Arrays.fill(genes,0.25); var hostsOn=Arrays.asList(targets);
            for(var step:steps) {
                int vm=Arrays.binarySearch(vms,step.vm(),Comparator.comparingInt(state->state.vm.id()));
                genes[vm]=0.5+(hostsOn.indexOf(step.target())+0.5)/(2*targets.length);
            }
            return List.of(Optional.of(genes));
        }
        /** A move that is not possible becomes "stay". */
        void decode(double[] genes) {
            for(int i=0;i<vms.length && draft.size()<maxMoves;i++) {
                int choice=choice(genes[i]);
                if(choice<0) continue;
                var target=targets[choice];
                if(target!=vms[i].host && draft.fits(vms[i],target)) draft.add(vms[i],target);
            }
        }
    }
}
