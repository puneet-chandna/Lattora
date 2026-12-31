package org.puneet.cloudsimplus.hiippo.runtime;

import org.puneet.cloudsimplus.hiippo.placement.*;
import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;
import java.util.*;

/** Resolved static campaign: what the protocol-neutral runner needs, with no evidence-format knowledge. */
interface StaticCampaign {
    SortedMap<String,String> effective();
    int expectedCases();
    int evaluationBudget();
    long masterSeed();
    List<String> algorithms();
    int replications();
    String phase();
    String scenarioName();
    /** Candidates per search case; null when the campaign configures no search algorithm. */
    Integer searchPopulation();
    /** Iterations per search case; null when the campaign configures no search algorithm. */
    Integer searchIterations();
    /** Placement objective used by every algorithm; frozen and stress campaigns stay on power. */
    default Objective objective() { return Objective.power(); }
    /** The placement that {@link Algorithms#GIVEN} stands for; null when the campaign does not have it. */
    default PlacementPlan given() { return null; }
    /** True if that placement needs more CPU than a host has. Then it is evidence, but nothing simulates or scores it. */
    default boolean givenOverloads() { return false; }
    ScenarioSpec specFor(Profile.CaseKey key);
    default boolean search(String algorithm) { return Algorithms.named(algorithm).searches(); }
    /** When true, an algorithm that finds no feasible placement is a recorded result instead of a campaign failure. */
    default boolean recordsNoPlacement() { return false; }
}
