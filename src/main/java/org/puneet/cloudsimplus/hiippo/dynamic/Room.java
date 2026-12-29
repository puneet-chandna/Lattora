package org.puneet.cloudsimplus.hiippo.dynamic;

/** The five free resources of one host. */
final class Room {
    private final int mipsPerPe;
    private long pes, mips, ramMiB, bwMbps, storageMiB;

    Room(HostClass type) {
        mipsPerPe=type.mipsPerPe(); pes=type.pes(); mips=type.mips(); ramMiB=type.ramMiB(); bwMbps=type.bwMbps(); storageMiB=type.storageMiB();
    }
    Room(Room other) {
        mipsPerPe=other.mipsPerPe; pes=other.pes; mips=other.mips; ramMiB=other.ramMiB; bwMbps=other.bwMbps; storageMiB=other.storageMiB;
    }
    long mips() { return mips; }
    boolean full() { return pes==0; }
    boolean fits(Vm vm) {
        return vm.pes()<=pes && vm.mipsPerPe()<=mipsPerPe && vm.mips()<=mips && vm.ramMiB()<=ramMiB
            && vm.bwMbps()<=bwMbps && vm.storageMiB()<=storageMiB;
    }
    void take(Vm vm) { change(vm,-1); }
    void give(Vm vm) { change(vm,1); }
    private void change(Vm vm,int sign) {
        pes+=sign*vm.pes(); mips+=sign*vm.mips(); ramMiB+=sign*(long)vm.ramMiB(); bwMbps+=sign*(long)vm.bwMbps();
        storageMiB+=sign*(long)vm.storageMiB();
    }
}
