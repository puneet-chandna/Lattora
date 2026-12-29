package org.puneet.cloudsimplus.hiippo.dynamic;

/** One planned move. It is active from its start until its result is decided. */
final class Move {
    enum Result { DONE, REJECTED, ABORTED, DROPPED, CUT }

    final int round, order;
    final VmState vm;
    final HostState source, target;
    final long plannedMs;
    long startMs=VmState.NEVER, dueMs;

    Move(int round,int order,VmState vm,HostState target,long plannedMs) {
        this.round=round; this.order=order; this.vm=vm; source=vm.host; this.target=target; this.plannedMs=plannedMs;
    }
    boolean active() { return startMs!=VmState.NEVER; }
    long durationMs() {
        return Math.ceilDiv(1000L*vm.vm.ramMiB(),(long)Math.min(source.type.migrationMiBPerS(),target.type.migrationMiBPerS()));
    }
}
