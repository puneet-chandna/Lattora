package org.puneet.cloudsimplus.hiippo.dynamic;

/** One row of a trace: when a VM arrives, how long it runs at full speed and what it reserves. */
record Vm(int id,long arrivalMs,long runMs,int pes,int mipsPerPe,int ramMiB,int bwMbps,int storageMiB) {
    long mips() { return (long)pes*mipsPerPe; }
}
