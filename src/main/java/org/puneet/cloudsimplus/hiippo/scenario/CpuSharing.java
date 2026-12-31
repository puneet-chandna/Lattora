package org.puneet.cloudsimplus.hiippo.scenario;

import com.google.gson.TypeAdapter;
import com.google.gson.stream.JsonReader;
import com.google.gson.stream.JsonWriter;
import java.io.IOException;
import java.math.BigDecimal;

/**
 * How VMs share the CPU of a host: it may promise more cores than it has, because every VM uses only a part of its CPU, all the time.
 * Both numbers are whole percent, so no limit depends on rounding. A scenario without this has null: no overcommit and full use.
 */
public record CpuSharing(int overcommitPercent,int utilizationPercent) {
    /** The highest ratio. It keeps out what nobody runs. */
    public static final int MAX_OVERCOMMIT=16;
    /** Only multiples of this speed keep the simulated times exact, because the simulator advances in 0.125 s steps. */
    public static final int SPEED_STEP=8;
    public CpuSharing {
        if(overcommitPercent<100 || overcommitPercent>100*MAX_OVERCOMMIT || utilizationPercent<1 || utilizationPercent>100)
            throw new IllegalArgumentException("Invalid CPU sharing");
    }
    /** Null if nothing is shared, so that the values 1 and 1.0 give the same scenario as no values. */
    public static CpuSharing of(int overcommitPercent,int utilizationPercent) {
        return overcommitPercent==100 && utilizationPercent==100?null:new CpuSharing(overcommitPercent,utilizationPercent);
    }
    public double overcommit() { return overcommitPercent/100.0; }
    public double utilization() { return utilizationPercent/100.0; }
    /** The simulated speed: the part of the promised speed that a VM uses, never too low. The promised one is a multiple of the step, so this is never above it. */
    public static long used(long mipsPerPe,CpuSharing cpu) {
        return cpu==null?mipsPerPe:Math.ceilDiv(Math.multiplyExact(mipsPerPe,cpu.utilizationPercent),100*SPEED_STEP)*SPEED_STEP;
    }
    /** 150 percent as 1.5 and 200 as 2, the way people write it. */
    public static String text(long percent) { return BigDecimal.valueOf(percent,2).stripTrailingZeros().toPlainString(); }

    /** Leaves the name out of the JSON when there is no sharing, so the evidence of all other runs keeps its bytes. */
    static final class LeftOutIfNull extends TypeAdapter<CpuSharing> {
        @Override public void write(JsonWriter out,CpuSharing value) throws IOException {
            if(value==null) {
                boolean nulls=out.getSerializeNulls(); out.setSerializeNulls(false);
                out.nullValue(); out.setSerializeNulls(nulls);
            } else out.beginObject().name("overcommitPercent").value(value.overcommitPercent)
                .name("utilizationPercent").value(value.utilizationPercent).endObject();
        }
        @Override public CpuSharing read(JsonReader in) { throw new UnsupportedOperationException("Evidence is never read back"); }
    }
}
