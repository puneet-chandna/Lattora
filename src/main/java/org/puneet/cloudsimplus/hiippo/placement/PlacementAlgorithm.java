package org.puneet.cloudsimplus.hiippo.placement;

import java.io.IOException;
import java.util.Optional;
import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;

/** Proposes a host for every VM at once. Whoever calls it decides the seed and the budget, and checks and scores the plan. */
@FunctionalInterface
public interface PlacementAlgorithm {
    /** How much a search may try: {@code Search.budget} turns it into a number of evaluations. */
    record Effort(int population,int iterations) {}
    /**
     * {@code effort} and {@code seed} are null for an algorithm that does not search. A search reports every evaluation to {@code progress}.
     * {@code given} is the placement that the user made, and null for every algorithm that makes its own.
     */
    record Task(ScenarioSpec.Inputs inputs,Objective objective,Effort effort,Long seed,Search.EvaluationSink progress,PlacementPlan given) {
        public Task(ScenarioSpec.Inputs inputs,Objective objective,Effort effort,Long seed,Search.EvaluationSink progress) { this(inputs,objective,effort,seed,progress,null); }
    }

    /** The plan, or empty if the algorithm found no place for some VM. */
    Optional<PlacementPlan> place(Task task) throws IOException;
}
