package org.puneet.cloudsimplus.hiippo.runtime;

import org.puneet.cloudsimplus.hiippo.placement.PlacementObjective;
import org.puneet.cloudsimplus.hiippo.placement.PlacementPlan;
import org.puneet.cloudsimplus.hiippo.placement.Search;
import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;
import java.io.IOException;
import java.nio.file.Path;

/** Durable case evidence owned by one static campaign run; the runner never knows the concrete schema. */
public interface CampaignEvidence extends AutoCloseable {
    Path directory();
    int workers();
    void begin(Profile.CaseKey key) throws IOException;
    void specification(ScenarioSpec spec) throws IOException;
    void evaluation(Search.Evaluation value) throws IOException;
    void liveProgress(String phase,Search.Evaluation evaluation) throws IOException;
    void success(ScenarioSpec spec,PlacementPlan plan,PlacementObjective.Score score,int evaluations,NativeMetrics.Result metrics,long nanos) throws IOException;
    /** One attempted case whose algorithm found no feasible placement; only campaigns that declare it receive it. */
    default void noPlacement(ScenarioSpec spec,int evaluations,long nanos) throws IOException {
        throw new IllegalStateException("This campaign does not record unplaced cases");
    }
    /** One attempted case of the placement of the user, which overloads a host; see {@link StaticCampaign#givenOverloads}. */
    default void overloaded(ScenarioSpec spec,PlacementPlan plan,long nanos) throws IOException {
        throw new IllegalStateException("This campaign does not record overloaded hosts");
    }
    /** Records the active case only. {@link #fail} ends the run, perhaps because of another case. */
    void failed(ScenarioSpec spec,String code,String message) throws IOException;
    void fail(String code,String message) throws IOException;
    void complete() throws IOException;
    @Override void close() throws IOException;
}
