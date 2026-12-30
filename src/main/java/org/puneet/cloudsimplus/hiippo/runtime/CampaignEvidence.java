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
    /** Records the case with its own code and message, and ends the run with those of {@code reason}: another case, if this one was only cancelled. */
    void failed(ScenarioSpec spec,String code,String message,String reasonCode,String reason) throws IOException;
    void fail(String code,String message) throws IOException;
    void complete() throws IOException;
    @Override void close() throws IOException;
}
