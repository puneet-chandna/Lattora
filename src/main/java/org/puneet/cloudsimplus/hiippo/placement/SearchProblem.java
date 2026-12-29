package org.puneet.cloudsimplus.hiippo.placement;

import java.util.List;
import java.util.Optional;

/**
 * What a search tries to solve: every gene is a number from 0 to 1, and a list of genes stands for one solution.
 * Lower values are better. A new problem needs the first three methods only, and the last two as well before {@code RuleStartHO} can solve it.
 */
public interface SearchProblem<S> {
    /** The number of genes. */
    int dimensions();
    /** Turns finite genes from 0 to 1 into a solution, or null if they do not lead to a feasible one. */
    S solve(double[] genes);
    double objective(S solution);
    /** Decides between equal objectives. */
    default double power(S solution) { return objective(solution); }
    /** HO compares a predator with the current member by power instead of by the objective. */
    default boolean predatorsByPower() { return false; }
    /** Solutions of simple rules that {@code RuleStartHO} starts from; it draws a random member for an empty entry. */
    default List<Optional<double[]>> ruleMembers() { throw new UnsupportedOperationException("This problem has no rules to start from"); }
    /** True if both ask for the same choices, so that {@code RuleStartHO} draws again. */
    default boolean sameRequest(double[] a,double[] b) { throw new UnsupportedOperationException("This problem cannot compare requests"); }
}
