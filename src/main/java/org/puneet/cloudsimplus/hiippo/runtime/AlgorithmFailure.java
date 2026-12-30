package org.puneet.cloudsimplus.hiippo.runtime;

/** An algorithm broke the rules of {@link Algorithms#run}. That is a bug in it, and never a result. */
public final class AlgorithmFailure extends IllegalStateException implements CampaignFailure {
    private final String code;
    AlgorithmFailure(String code,String message,Throwable cause) { super(message,cause); this.code=code; }
    @Override public String code() { return code; }
}
