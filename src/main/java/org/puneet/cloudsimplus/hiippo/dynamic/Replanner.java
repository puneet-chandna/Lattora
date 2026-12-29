package org.puneet.cloudsimplus.hiippo.dynamic;

import java.math.BigInteger;
import java.util.List;

/**
 * Decides which running VMs move, and to which host that is on. An implementation may read the hosts, what is
 * reserved on them and where VMs are now. It must not change them, and must not use the remaining work of a VM.
 */
interface Replanner {
    record Step(VmState vm,HostState target) {}
    /** Moves in the order they should start. Scores are in mJ; both are equal when nothing moves. */
    record Plan(List<Step> steps,int evaluations,BigInteger scoreStay,BigInteger scorePlan) {}

    /** Rounds count from 1. */
    Plan plan(int round,List<HostState> hosts);
}
