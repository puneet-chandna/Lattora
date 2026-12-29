package org.puneet.cloudsimplus.hiippo.dynamic;

/** One VM during a case. Work is brought up to date only when the VM's speed changes. */
final class VmState {
    /** {@code PLACED} means the host is not on yet. */
    enum Status { WAITING, PLACED, RUNNING, FINISHED, REJECTED }
    static final long NEVER=-1;

    final Vm vm;
    Status status=Status.WAITING;
    HostState firstHost, host;
    long placedMs=NEVER, startMs=NEVER, endMs=NEVER;
    /** The planned or active move of this VM, or null. */
    Move move;
    int movesDone;
    /** The first whole millisecond at which nothing remains, if the speed does not change again. */
    long finishMs;
    private long remaining, sinceMs;
    private int percent;

    VmState(Vm vm) { this.vm=vm; remaining=100*vm.runMs(); }

    /** Work left, in percent-milliseconds of full speed. */
    long remaining() { return remaining; }
    void speed(int next,long now) {
        addUp(now); percent=next;
        if(next>0) finishMs=now+Math.ceilDiv(remaining,(long)next);
    }
    void addUp(long now) { remaining=Math.max(0,remaining-percent*(now-sinceMs)); sinceMs=now; }

    /** Counts an unfinished VM's time up to the horizon, which is only a lower limit. */
    String sla(long horizonMs) {
        if(status==Status.REJECTED) return "VIOLATION";
        boolean finished=status==Status.FINISHED;
        if(100*((finished?endMs:horizonMs)-vm.arrivalMs())>110*vm.runMs()) return "VIOLATION";
        return finished?"OK":"UNDECIDED";
    }
}
