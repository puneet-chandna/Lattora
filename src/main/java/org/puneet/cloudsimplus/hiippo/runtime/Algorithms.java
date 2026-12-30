package org.puneet.cloudsimplus.hiippo.runtime;

import org.puneet.cloudsimplus.hiippo.placement.*;
import java.io.IOException;
import java.util.*;

/**
 * Every algorithm that places all VMs at once, and the checked way to run one. Only the searches of frozen runs call {@link Search}
 * themselves, because those runs record its full trace. A new algorithm needs an entry here, and an entry and an independent check in
 * Python: see scripts/algorithm_table.py.
 */
public final class Algorithms {
    private Algorithms() {}
    /** {@code searches}: it spends the declared budget instead of building one plan. The texts are recorded in every run that uses it. */
    public record Entry(String name,boolean searches,String method,String start,String repair,PlacementAlgorithm code) {}
    /** {@code plan} and {@code score} are null together if the algorithm found no feasible plan. */
    public record Result(PlacementPlan plan,PlacementObjective.Score score,int evaluations) {}

    private static final String UNIFORM="uniform random genes in VM id order", CHEAPEST="least added objective cost, lowest host id on ties";
    /** The placement of the user, from a file. It is scored and simulated like every other plan. */
    public static final Entry GIVEN=new Entry("Given",false,"made outside Lattora and read from a file; its effort and time are unknown","none","none",
        task->Optional.of(task.given()));
    /** In canonical order: runs list their algorithms like this. */
    public static final List<Entry> ALL=List.of(
        search(Search.Algorithm.HO,"population search (Hippopotamus Optimization)",UNIFORM,CHEAPEST),
        search(Search.Algorithm.GA,"population search (genetic algorithm)",UNIFORM,CHEAPEST),
        rule("FirstFit","constructive rule: first feasible host","VM id order",task->BaselinePlanner.firstFit(task.inputs())),
        rule("BestFit","constructive rule: least mean residual capacity","VM id order",task->BaselinePlanner.bestFit(task.inputs())),
        rule("Greedy","constructive rule: least added objective cost","VM id order",task->BaselinePlanner.greedy(task.inputs(),task.objective(),false)),
        rule("GreedyDecreasing","constructive rule: least added objective cost","total MIPS then RAM, largest first, VM id on ties",
            task->BaselinePlanner.greedy(task.inputs(),task.objective(),true)),
        search(Search.Algorithm.RandomSearch,"independent random candidates, best kept",UNIFORM,CHEAPEST),
        search(Search.Algorithm.RandomRepair,"independent random candidates, best kept",UNIFORM,"uniform random feasible host"),
        search(Search.Algorithm.RuleStartHO,"population search (Hippopotamus Optimization), no repeated placement requests",
            "FirstFit, BestFit, Greedy and GreedyDecreasing placements, then uniform random genes",CHEAPEST),
        GIVEN);
    public static final List<String> NAMES=ALL.stream().map(Entry::name).toList();

    private static Entry search(Search.Algorithm algorithm,String method,String start,String repair) {
        return new Entry(algorithm.name(),true,method,start,repair,task->Search.runStreaming(task.inputs(),algorithm,
            task.effort().population(),task.effort().iterations(),task.seed(),task.objective(),task.progress()).best().map(Search.Solution::plan));
    }
    private interface Rule { Optional<BaselinePlanner.Result> plan(PlacementAlgorithm.Task task); }
    private static Entry rule(String name,String method,String start,Rule rule) {
        return new Entry(name,false,method,start,"none",task->rule.plan(task).map(BaselinePlanner.Result::plan));
    }
    public static Entry named(String name) {
        int index=NAMES.indexOf(name);
        if(index<0) throw new IllegalArgumentException("Unknown algorithm "+name);
        return ALL.get(index);
    }

    /** Passes the evaluations on while they are numbered 1, 2, 3, ... up to the budget. After the first failure nothing more gets through. */
    private static final class Reports implements Search.EvaluationSink {
        final Entry algorithm; final int budget; final Search.EvaluationSink next; int count; Throwable failure;
        Reports(Entry algorithm,int budget,Search.EvaluationSink next) { this.algorithm=algorithm; this.budget=budget; this.next=next; }
        @Override public void accept(Search.Evaluation evaluation) throws IOException {
            check();
            try {
                if(++count>budget) throw mismatch(budget+" evaluations, not "+count);
                if(evaluation.evaluation()!=count) throw mismatch("evaluation "+count+" next, not "+evaluation.evaluation());
                next.accept(evaluation);
            } catch(Throwable error) { failure=error; throw error; }
        }
        void check() throws IOException {
            if(failure instanceof IOException error) throw error;
            if(failure instanceof Error error) throw error;
            if(failure!=null) throw (RuntimeException)failure;
        }
        AlgorithmFailure mismatch(String expected) {
            return new AlgorithmFailure("ALGORITHM_BUDGET_MISMATCH",algorithm.name()+" must report "+expected,null);
        }
    }

    /**
     * Runs one algorithm. Checked here: a search gets an effort and a seed and reports exactly its budget, numbered in order; any other
     * algorithm gets neither, reports nothing and counts as one evaluation; only {@link #GIVEN} gets the placement of the user; the plan places every VM within the limits of its host, and the
     * score is computed from it. A failure of the sink ends the run even if the algorithm hides it; only an Error of the algorithm itself comes first.
     * Not checked here: what the evaluations say. The writers of scenario and stress runs refuse a best value that does not follow from the
     * reported evaluations or differs from the score of the final plan. The Python checker does the same from the files, and also checks
     * the order of the stages. For scenario runs it builds the plans of the rules itself and, if the run is not too large, repeats every search.
     */
    public static Result run(Entry algorithm,PlacementAlgorithm.Task task) throws IOException {
        if((task.effort()!=null)!=algorithm.searches() || (task.seed()!=null)!=algorithm.searches())
            throw new AlgorithmFailure("ALGORITHM_SETTINGS",algorithm.name()+(algorithm.searches()?" needs":" cannot use")+" an effort and a seed",null);
        if((task.given()!=null)!=(algorithm==GIVEN))
            throw new AlgorithmFailure("ALGORITHM_SETTINGS",algorithm.name()+(algorithm==GIVEN?" needs":" cannot use")+" a placement of the user",null);
        int budget=algorithm.searches()?Search.budget(task.effort().population(),task.effort().iterations()):0;
        var reports=new Reports(algorithm,budget,task.progress()); PlacementPlan plan;
        try { plan=algorithm.code().place(new PlacementAlgorithm.Task(task.inputs(),task.objective(),task.effort(),task.seed(),reports,task.given())).orElse(null); }
        catch(IOException | RuntimeException error) { reports.check(); throw error; }
        reports.check();
        if(reports.count!=budget) throw reports.mismatch(budget+" evaluations, not "+reports.count);
        int evaluations=algorithm.searches()?budget:1;
        if(plan==null) return new Result(null,null,evaluations);
        // The score validates the plan first.
        try { return new Result(plan,PlacementObjective.score(task.inputs(),plan,task.objective()),evaluations); }
        catch(IllegalArgumentException error) {
            throw new AlgorithmFailure("ALGORITHM_INVALID_PLACEMENT",algorithm.name()+" gave an invalid plan: "+error.getMessage(),error);
        }
    }
}
