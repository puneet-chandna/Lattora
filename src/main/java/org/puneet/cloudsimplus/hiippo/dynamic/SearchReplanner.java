package org.puneet.cloudsimplus.hiippo.dynamic;

import org.puneet.cloudsimplus.hiippo.placement.Search;
import org.puneet.cloudsimplus.hiippo.placement.SearchProblem;
import org.puneet.cloudsimplus.hiippo.scenario.Seeds;
import java.math.BigInteger;
import java.util.*;

/** Searches for the best set of moves with HO, GA or RandomSearch. Every round is a new search with its own seed. */
final class SearchReplanner implements Replanner {
    private final DynamicConfig config;
    private final Search.Algorithm algorithm;
    private final int replication;

    SearchReplanner(DynamicConfig config,Search.Algorithm algorithm,int replication) {
        this.config=config; this.algorithm=algorithm; this.replication=replication;
    }

    @Override public Plan plan(int round,List<HostState> hosts) {
        var moves=new Moves(config,hosts); var stay=moves.draft.score();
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
        private final Draft draft;
        private final int maxMoves;
        private final HostState[] targets;
        private final VmState[] vms;

        Moves(DynamicConfig config,List<HostState> hosts) {
            draft=new Draft(config,hosts); maxMoves=config.maxMovesPerRound();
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

        /** Below 0.5 a VM stays. The upper half chooses among the hosts, and a move that is not possible becomes "stay". */
        void decode(double[] genes) {
            int count=targets.length;
            for(int i=0;i<vms.length && draft.size()<maxMoves;i++) {
                if(genes[i]<0.5) continue;
                var target=targets[Math.min(count-1,(int)Math.floor((genes[i]-0.5)*2*count))];
                if(target!=vms[i].host && draft.fits(vms[i],target)) draft.add(vms[i],target);
            }
        }
    }
}
