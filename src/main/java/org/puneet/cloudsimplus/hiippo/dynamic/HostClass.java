package org.puneet.cloudsimplus.hiippo.dynamic;

/** {@code count} equal hosts. The boot values are 0 when unused hosts stay on, because such hosts never boot. */
record HostClass(int count,int pes,int mipsPerPe,int ramMiB,int bwMbps,int storageMiB,int idleW,int maxW,
                 int migrationMiBPerS,long bootMs,int bootW) {
    long mips() { return (long)pes*mipsPerPe; }
}
