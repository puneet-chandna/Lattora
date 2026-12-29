package org.puneet.cloudsimplus.hiippo.dynamic;

import org.puneet.cloudsimplus.hiippo.runtime.StrictJson;
import org.puneet.cloudsimplus.hiippo.scenario.Seeds;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** The exact bytes of a trace file and the VMs in it. A supplied and a generated trace are read by the same code. */
record Trace(byte[] bytes,String sha256,List<Vm> vms) {
    static final String HEADER="vm_id,arrival_ms,run_ms,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib";
    static final int MAX_VMS=100000;
    static final long MAX_MS=2678400000L;
    /** No valid file is longer, so a reader may stop after one more byte. */
    static final int MAX_BYTES=HEADER.length()+1+MAX_VMS*("99999".length()+7*"2678400000".length()+8);
    private static final List<String> FIELDS=List.of(HEADER.split(","));

    /** What to draw for one field: one of the values, or the range when there is no list. */
    record Choice(List<Long> values,long min,long max) {
        long draw(Random random) {
            return values!=null?values.get(random.nextInt(values.size())):min+random.nextInt(Math.toIntExact(max-min+1));
        }
    }
    /** {@code sizes} holds the five resources in file order. */
    record Generator(int vms,Choice gapMs,Choice runMs,List<Choice> sizes) {}

    static Trace generate(Generator generator,long masterSeed,String name,int replication,long horizonMs,List<HostClass> hosts) {
        var timing=new Random(Seeds.derive(masterSeed,"dynamic",name,replication,"timing"));
        var sizes=new Random(Seeds.derive(masterSeed,"dynamic",name,replication,"sizes"));
        var text=new StringBuilder(HEADER).append('\n'); long arrival=0;
        for(int id=0;id<generator.vms();id++) {
            arrival+=generator.gapMs().draw(timing);
            text.append(id).append(',').append(arrival).append(',').append(generator.runMs().draw(timing));
            for(var size:generator.sizes()) text.append(',').append(size.draw(sizes));
            text.append('\n');
        }
        try { return read(text.toString().getBytes(StandardCharsets.UTF_8),horizonMs,hosts); }
        catch(IllegalArgumentException error) { throw new IllegalArgumentException("generated replication "+replication+": "+error.getMessage(),error); }
    }

    static Trace read(byte[] bytes,long horizonMs,List<HostClass> hosts) {
        // A valid file is pure ASCII. Any other byte becomes a character that no rule accepts.
        String text=new String(bytes,StandardCharsets.ISO_8859_1);
        int end=text.indexOf('\n');
        if(end<0 || !text.substring(0,end).equals(HEADER)) throw new IllegalArgumentException("trace row 1: the header must be exactly "+HEADER);
        var rooms=hosts.stream().map(Room::new).toList(); var vms=new ArrayList<Vm>(); long previous=0;
        for(int start=end+1;start<text.length();start=end+1) {
            int row=vms.size()+2;
            if(vms.size()==MAX_VMS) throw error(row,"vm_id","there must be at most "+MAX_VMS+" VMs");
            end=text.indexOf('\n',start);
            if(end<0) throw error(row,FIELDS.getLast(),"the last row must end with LF");
            String[] cells=text.substring(start,end).split(",",-1);
            if(cells.length<FIELDS.size()) throw error(row,FIELDS.get(cells.length),"is missing");
            if(cells.length>FIELDS.size()) throw error(row,FIELDS.getLast(),"must be the last value");
            var vm=new Vm((int)value(cells,0,row,vms.size(),vms.size()),value(cells,1,row,0,horizonMs-1),value(cells,2,row,1,MAX_MS),
                size(cells,3,row),size(cells,4,row),size(cells,5,row),size(cells,6,row),size(cells,7,row));
            if(vm.arrivalMs()<previous) throw error(row,"arrival_ms","must not be lower than in the row before");
            if(rooms.stream().noneMatch(room->room.fits(vm))) throw tooBig(vm,row,hosts);
            previous=vm.arrivalMs(); vms.add(vm);
        }
        if(vms.isEmpty()) throw error(2,"vm_id","there must be at least one VM");
        return new Trace(bytes,StrictJson.sha256(bytes),List.copyOf(vms));
    }
    private static int size(String[] cells,int field,int row) { return (int)value(cells,field,row,1,Integer.MAX_VALUE); }
    private static long value(String[] cells,int field,int row,long minimum,long maximum) {
        String cell=cells[field];
        // Ten digits hold every allowed value and always fit a long.
        if(!cell.matches("0|[1-9][0-9]{0,9}") || Long.parseLong(cell)<minimum || Long.parseLong(cell)>maximum)
            throw error(row,FIELDS.get(field),minimum==maximum?"must be "+minimum:"must be a whole number from "+minimum+" to "+maximum);
        return Long.parseLong(cell);
    }
    private static IllegalArgumentException error(int row,String field,String message) {
        return new IllegalArgumentException("trace row "+row+": "+field+" "+message);
    }
    /** Name the field that no host can hold. If each one fits somewhere, only the combination is too big. */
    private static IllegalArgumentException tooBig(Vm vm,int row,List<HostClass> hosts) {
        String field=hosts.stream().allMatch(host->vm.pes()>host.pes())?"pes"
            :hosts.stream().allMatch(host->vm.mipsPerPe()>host.mipsPerPe())?"mips_per_pe"
            :hosts.stream().allMatch(host->vm.ramMiB()>host.ramMiB())?"ram_mib"
            :hosts.stream().allMatch(host->vm.bwMbps()>host.bwMbps())?"bw_mbps"
            :hosts.stream().allMatch(host->vm.storageMiB()>host.storageMiB())?"storage_mib"
            :"pes, mips_per_pe, ram_mib, bw_mbps and storage_mib together";
        return error(row,field,"must fit an empty host");
    }
}
