package org.puneet.cloudsimplus.hiippo.dynamic;

import java.io.IOException;
import java.util.*;
import static org.puneet.cloudsimplus.hiippo.dynamic.HostState.Power.*;
import static org.puneet.cloudsimplus.hiippo.dynamic.VmState.Status.*;

/**
 * One case: a trace, one re-planner and the clock from 0 to the horizon. The clock jumps from one instant to the
 * next, and everything due at an instant runs in the order of docs/dynamic-format.md, section 4.
 */
final class DynamicEngine {
    private static final Comparator<VmState> BY_ID=Comparator.comparingInt(state->state.vm.id());

    private final DynamicConfig config;
    private final DynamicOutput output;
    private final Replanner replanner;
    private final List<HostState> hosts=new ArrayList<>();
    private final List<VmState> vms=new ArrayList<>();
    private final BitSet everyHost=new BitSet();
    /** Hosts that gave up space at this instant. A VM that already waited can only fit on one of these. */
    private final BitSet freed=new BitSet();
    private final TreeSet<VmState> running=new TreeSet<>(Comparator.comparingLong((VmState state)->state.finishMs).thenComparing(BY_ID));
    private final TreeSet<Move> active=new TreeSet<>(Comparator.comparingLong((Move move)->move.dueMs).thenComparing(move->move.vm,BY_ID));
    private final TreeSet<HostState> booting=new TreeSet<>(Comparator.comparingLong((HostState host)->host.bootEndMs).thenComparingInt(host->host.id));
    private final LinkedHashSet<VmState> waiting=new LinkedHashSet<>();
    private final List<Move> planned=new ArrayList<>();
    private final long[] moves=new long[Move.Result.values().length];
    private long now, movesPlanned, evaluations, ramMovedMiB;
    private int arrived, rounds;

    /** Without a re-planner there are no planning rounds. */
    DynamicEngine(DynamicConfig config,List<Vm> trace,Replanner replanner,DynamicOutput output) {
        this.config=config; this.output=output; this.replanner=replanner;
        for(var type:config.hosts()) for(int i=0;i<type.count();i++)
            hosts.add(new HostState(hosts.size(),type,config.unusedHostsIdle()?ON:OFF));
        everyHost.set(0,hosts.size());
        for(var vm:trace) vms.add(new VmState(vm));
    }

    void run() throws IOException {
        while(true) {
            now=nextInstant(); freed.clear(); output.progress(now);
            finish();
            endMoves();
            if(now==config.horizonMs()) break;
            endBoots();
            place();
            giveUp();
            if(now==nextRound()) replan();
            startMoves();
            switchOff();
        }
        stop();
    }
    private long nextInstant() {
        long next=Math.min(config.horizonMs(),nextRound());
        if(!running.isEmpty()) next=Math.min(next,running.first().finishMs);
        if(!active.isEmpty()) next=Math.min(next,active.first().dueMs);
        if(!booting.isEmpty()) next=Math.min(next,booting.first().bootEndMs);
        if(arrived<vms.size()) next=Math.min(next,vms.get(arrived).vm.arrivalMs());
        // All VMs may wait equally long, so the first in line gives up first.
        if(!waiting.isEmpty()) next=Math.min(next,giveUpMs(waiting.getFirst()));
        return next;
    }
    private long nextRound() { return replanner==null?Long.MAX_VALUE:(rounds+1)*config.replanEveryMs(); }
    private long giveUpMs(VmState vm) { return vm.vm.arrivalMs()+config.maxWaitMs(); }

    private void finish() throws IOException {
        while(!running.isEmpty() && running.first().finishMs==now) {
            var vm=running.pollFirst(); var move=vm.move;
            vm.speed(0,now); vm.status=FINISHED; vm.endMs=now;
            if(move!=null && move.active()) {
                release(move.target,vm); move.target.load(-slowdown(vm),now); decide(move,Move.Result.ABORTED);
            } else if(move!=null) { planned.remove(move); decide(move,Move.Result.DROPPED); }
            leave(vm);
        }
    }
    private void endMoves() throws IOException {
        while(!active.isEmpty() && active.first().dueMs==now) {
            var move=active.first(); var vm=move.vm;
            decide(move,Move.Result.DONE); leave(vm);
            vm.host=move.target; vm.host.vms.add(vm); vm.host.load(100*vm.vm.mips()-slowdown(vm),now);
            vm.movesDone++; ramMovedMiB+=vm.vm.ramMiB(); run(vm,100);
        }
    }
    private void endBoots() {
        while(!booting.isEmpty() && booting.first().bootEndMs==now) {
            var host=booting.pollFirst(); host.switchTo(ON,now);
            for(var vm:host.vms) start(vm);
        }
    }
    /** Steps 4 and 5. VMs that already waited have lower IDs than new ones, so they go first. */
    private void place() {
        for(var iterator=waiting.iterator();iterator.hasNext() && !freed.isEmpty();) {
            var vm=iterator.next();
            if(!place(vm,freed)) continue;
            iterator.remove();
            if(vm.host.free.full()) freed.clear(vm.host.id);
        }
        for(;arrived<vms.size() && vms.get(arrived).vm.arrivalMs()==now;arrived++)
            if(!place(vms.get(arrived),everyHost)) waiting.add(vms.get(arrived));
    }
    private boolean place(VmState vm,BitSet candidates) {
        var host=config.arrivalRule().choose(hosts,candidates,vm.vm);
        if(host==null) return false;
        host.free.take(vm.vm); host.vms.add(vm); vm.firstHost=vm.host=host; vm.placedMs=now;
        if(host.power()==OFF) {
            host.countBoot();
            if(host.type.bootMs()==0) host.switchTo(ON,now);
            else { host.switchTo(BOOTING,now); booting.add(host); }
        }
        if(host.power()==ON) start(vm); else vm.status=PLACED;
        return true;
    }
    private void giveUp() {
        while(!waiting.isEmpty() && now>=giveUpMs(waiting.getFirst())) {
            var vm=waiting.removeFirst(); vm.status=REJECTED; vm.endMs=now;
        }
    }
    private void replan() throws IOException {
        rounds++; dropPlanned();
        long started=System.nanoTime();
        var plan=replanner.plan(rounds,Collections.unmodifiableList(hosts));
        long nanos=System.nanoTime()-started;
        for(var step:plan.steps()) {
            var move=new Move(rounds,planned.size()+1,step.vm(),step.target(),now);
            step.vm().move=move; planned.add(move);
        }
        movesPlanned+=planned.size(); evaluations+=plan.evaluations();
        output.round(rounds,now,plan,nanos);
    }
    private void startMoves() throws IOException {
        for(var iterator=planned.iterator();iterator.hasNext();) {
            var move=iterator.next(); var vm=move.vm;
            if(move.source.move!=null || move.target.move!=null) continue;
            iterator.remove();
            if(move.target.power()!=ON || !move.target.free.fits(vm.vm)) { decide(move,Move.Result.REJECTED); continue; }
            move.startMs=now; move.dueMs=now+move.durationMs(); active.add(move);
            move.source.move=move; move.target.move=move;
            move.target.free.take(vm.vm); move.target.load(slowdown(vm),now);
            run(vm,100-config.slowdownPercent());
        }
    }
    /** After each instant no empty host is left on, so only hosts that just gave up space can be empty. */
    private void switchOff() {
        if(config.unusedHostsIdle()) return;
        for(int id=freed.nextSetBit(0);id>=0;id=freed.nextSetBit(id+1))
            if(hosts.get(id).power()==ON && hosts.get(id).empty()) hosts.get(id).switchTo(OFF,now);
    }
    private void stop() throws IOException {
        var cut=new ArrayList<>(active);
        cut.sort(Comparator.comparingInt((Move move)->move.round).thenComparingInt(move->move.order));
        for(var move:cut) decide(move,Move.Result.CUT);
        dropPlanned();
        for(var host:hosts) host.addUp(now);
        for(var vm:running) vm.addUp(now);
    }

    private void start(VmState vm) {
        vm.status=RUNNING; vm.startMs=now; vm.host.load(100*vm.vm.mips(),now); run(vm,100);
    }
    /** Set the speed. {@code running} is sorted by the finish time, so take the VM out while that changes. */
    private void run(VmState vm,int percent) { running.remove(vm); vm.speed(percent,now); running.add(vm); }
    /** Take a running VM off its host. */
    private void leave(VmState vm) { vm.host.vms.remove(vm); vm.host.load(-100*vm.vm.mips(),now); release(vm.host,vm); }
    private void release(HostState host,VmState vm) { host.free.give(vm.vm); freed.set(host.id); }
    private long slowdown(VmState vm) { return config.slowdownPercent()*vm.vm.mips(); }
    private void dropPlanned() throws IOException {
        for(var move:planned) decide(move,Move.Result.DROPPED);
        planned.clear();
    }
    private void decide(Move move,Move.Result result) throws IOException {
        if(move.active()) { active.remove(move); move.source.move=null; move.target.move=null; }
        move.vm.move=null; moves[result.ordinal()]++; output.move(move,now,result);
    }

    List<HostState> hosts() { return hosts; }
    List<VmState> vms() { return vms; }
    int rounds() { return rounds; }
    long evaluations() { return evaluations; }
    long movesPlanned() { return movesPlanned; }
    long moves(Move.Result result) { return moves[result.ordinal()]; }
    long ramMovedMiB() { return ramMovedMiB; }
}
