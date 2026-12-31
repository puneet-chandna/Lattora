package org.puneet.cloudsimplus.hiippo.runtime;

import org.puneet.cloudsimplus.hiippo.placement.PlacementPlan;
import org.puneet.cloudsimplus.hiippo.scenario.*;
import java.io.IOException;
import java.math.*;
import java.nio.ByteBuffer;
import java.nio.charset.*;
import java.nio.file.*;
import java.util.*;

/**
 * A placement made outside Lattora: a CSV file with a row for every VM, as SCENARIOS.md describes it, and the plan in it.
 * Every error is a sentence for the person who exported the file, the same as in scripts/placement_file.py.
 */
record PlacementFile(byte[] bytes,String sha256,PlacementPlan plan,List<Overload> overloads) {
    /**
     * A host whose VMs need more CPU than it has. The checker finds the same numbers with its own code. {@code neededMips} is rounded up to 8 MIPS for each core,
     * as everywhere in a run. {@code exactNeed} is not, and is in hundredths of a MIPS: a host can be above its limit only because of the rounding.
     */
    record Overload(int host,long neededMips,long capacityMips,long exactNeed) {}
    static final int MAX_BYTES=32<<20;
    private static final List<String> COLUMNS=List.of("vm_id","vm","host_id","host","host_class","pes","mips_per_pe","ram_mib","bw_mbps","storage_mib");
    private static final int VM_ID=0, VM=1, HOST_ID=2, HOST=3, HOST_CLASS=4, SIZES=5;
    /** How other tools call the names, also with a space. With {@code vm} and {@code host}, only upper and lower case is wrong. */
    private static final Set<String> OTHER_NAMES=Set.of("name","label","vm_name","host_name","hostname","vm","host");
    /** What the VMs of a host share. {@code mips_per_pe} is a limit for each VM alone. */
    private static final List<String> SHARED=List.of("CPU cores (pes)","MIPS of CPU","MiB of memory (ram_mib)","Mb/s of network (bw_mbps)","MiB of disk (storage_mib)");

    /** Reads {@code checked}, or without it {@code name}: the path in the configuration, relative to {@code folder}. */
    static PlacementFile load(Path checked,Path folder,String name,int overload,GenerationSpec spec,ScenarioSpec.Inputs inputs) throws IOException {
        byte[] bytes;
        try {
            var file=checked!=null?checked:folder.resolve(name);
            if(!Files.isRegularFile(file)) throw new IOException("not a regular file");
            try(var stream=Files.newInputStream(file)) { bytes=stream.readNBytes(MAX_BYTES+1); }
        } catch(IOException | RuntimeException error) { throw new IOException("placement.file is missing or unreadable: "+shownPath(name),error); }
        return read(bytes,overload,spec,inputs);
    }

    /** {@code overload}: how much of its CPU a host may be asked for, in percent. */
    static PlacementFile read(byte[] bytes,int overload,GenerationSpec spec,ScenarioSpec.Inputs inputs) {
        if(bytes.length>MAX_BYTES) throw new IllegalArgumentException("placement must be at most 32 MiB");
        String text;
        try { text=StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes)).toString(); }
        catch(CharacterCodingException error) { throw new IllegalArgumentException("placement must be UTF-8 text; in Excel, save it as CSV UTF-8",error); }
        if(text.startsWith("\uFEFF")) text=text.substring(1);
        var names=names(spec); var ids=ids(names,spec);
        var classes=new ArrayList<String>();
        for(int index=0;index<spec.hostClasses().size();index++) classes.addAll(Collections.nCopies(spec.hostClasses().get(index).count(),"hosts."+index));
        boolean named=spec.hostClasses().getFirst().names()!=null;      // All hosts have a name, or none.
        var titles=new ArrayList<String>(); var hostIds=new LinkedHashMap<String,Integer>();
        for(var kind:spec.hostClasses()) for(int number=0;number<kind.count();number++) {
            if(named) hostIds.put(kind.names().get(number),titles.size());
            titles.add(named?kind.names().get(number):String.valueOf(titles.size()));
        }
        int[] hosts=new int[names.size()], rows=new int[names.size()], at=null; int width=0, row=0;
        for(int start=0,end;start<=text.length();start=end+1) {
            end=text.indexOf('\n',start); if(end<0) end=text.length(); row++;
            String line=text.substring(start,end>start && text.charAt(end-1)=='\r'?end-1:end);
            boolean blank=strip(line," \t,\"").isEmpty();
            if(at==null) {
                if(blank) throw error(1,"the names of the columns are missing");
                String[] header=header(line); width=header.length; at=positions(header,named); continue;
            }
            if(blank) continue;
            int found=1+(int)line.chars().filter(character->character==',').count();
            if(found!=width) throw error(row,found+(found==1?" cell":" cells")+", but the header has "+width);
            String[] cells=cells(line,row);
            int vm=vm(cell(cells,at,VM_ID),cell(cells,at,VM),names,ids,row);
            if(rows[vm]!=0) throw error(row,shown(vm,names)+" is already in row "+rows[vm]);
            rows[vm]=row;
            hosts[vm]=host(cell(cells,at,HOST_ID),cell(cells,at,HOST),titles,hostIds,row);
            String group=cell(cells,at,HOST_CLASS);
            if(!group.isEmpty() && !group.equals(classes.get(hosts[vm])))
                throw error(row,"host_class is "+clip(group)+", but host "+titles.get(hosts[vm])+" is "+classes.get(hosts[vm]));
            var size=inputs.vms().get(vm); long[] sizes={size.pes(),size.mipsPerPe(),size.ramMiB(),size.bwMbps(),size.storageMiB()};
            for(int field=0;field<sizes.length;field++) {
                String column=COLUMNS.get(SIZES+field), value=cell(cells,at,SIZES+field);
                if(value.isEmpty()) continue;
                if(!whole(value)) throw error(row,column+" must be a whole number");
                if(Long.parseLong(value)!=sizes[field]) throw error(row,column+" is "+Long.parseLong(value)+", but "+shown(vm,names)+" has "+sizes[field]);
            }
        }
        complete(rows,names);
        return new PlacementFile(bytes,StrictJson.sha256(bytes),new PlacementPlan(Arrays.stream(hosts).boxed().toList()),fits(hosts,names,classes,titles,inputs,overload));
    }

    private static String[] header(String line) {
        if(line.indexOf(',')<0 && (line.indexOf(';')>=0 || line.indexOf('\t')>=0)) throw error(1,"the cells must be separated by commas");
        return cells(line,1);
    }
    private static int[] positions(String[] header,boolean named) {
        int[] at=new int[COLUMNS.size()]; Arrays.fill(at,-1);
        for(int position=0;position<header.length;position++) {
            if(header[position].isEmpty()) throw error(1,"column "+(position+1)+" has no name");
            int column=COLUMNS.indexOf(header[position]);
            if(column<0 && ascii(header[position]) && OTHER_NAMES.contains(header[position].toLowerCase(Locale.ROOT).replace(' ','_')))
                throw error(1,"unknown column: "+header[position]+"; use vm for the name of a VM and host for the name of its host");
            if(column<0) throw error(1,"unknown column: "+clip(header[position])+"; rename or remove it. The columns are "+String.join(", ",COLUMNS));
            if(at[column]>=0) throw error(1,"duplicate column: "+header[position]);
            at[column]=position;
        }
        if(named && at[HOST]<0) throw error(1,"host is needed, because the hosts have names");
        if(at[HOST_ID]<0 && at[HOST]<0) throw error(1,"host_id or host is needed");
        if(at[VM_ID]<0 && at[VM]<0) throw error(1,"vm_id or vm is needed");
        if(at[HOST]>=0 && !named) throw error(1,"host needs the names of the hosts, but the configuration has none. Add the column name to hosts.csv or names to hosts in the "
            +"configuration, or use host_id");
        return at;
    }
    /** Double quotes may enclose a whole cell. No cell can hold a comma or a quote, so every comma separates two cells. */
    private static String[] cells(String line,int row) {
        String[] cells=line.split(",",COLUMNS.size()+1);
        for(int index=0;index<cells.length;index++) {
            String cell=strip(cells[index]," \t");
            if(cell.length()>1 && cell.startsWith("\"") && cell.endsWith("\"")) cell=strip(cell.substring(1,cell.length()-1)," \t");
            if(cell.indexOf('"')>=0) throw error(row,"a quote is only allowed around a whole cell");
            cells[index]=cell;
        }
        return cells;
    }
    private static String cell(String[] cells,int[] at,int column) { return at[column]<0?"":cells[at[column]]; }
    private static int vm(String id,String name,List<String> names,Map<String,List<Integer>> ids,int row) {
        if(id.isEmpty()) {
            if(name.isEmpty()) throw error(row,"vm_id or vm is needed");
            var found=ids.getOrDefault(name,List.of());
            if(found.isEmpty()) throw unknown(row,"vm",name,"VMs",ids.keySet(),names);
            if(found.size()>1) throw error(row,"vm "+name+" is the name of "+found.size()+" VMs; use vm_id");
            return found.getFirst();
        }
        if(!whole(id)) throw error(row,"vm_id must be a whole number");
        long vm=Long.parseLong(id);
        if(vm>=names.size()) throw error(row,"vm_id "+vm+" is unknown; ids go from 0 to "+(names.size()-1));
        if(!name.isEmpty() && !ids.getOrDefault(name,List.of()).contains((int)vm)) throw error(row,"vm_id "+vm+" is "+names.get((int)vm)+", not "+clip(name));
        return (int)vm;
    }
    private static int host(String id,String name,List<String> titles,Map<String,Integer> ids,int row) {
        if(!ids.isEmpty()) {
            // Lattora groups equal hosts, so the number of a named host is often not its place in hosts.csv. It only checks the name.
            if(name.isEmpty()) throw error(row,"host is needed, because the hosts have names");
            if(!ids.containsKey(name)) throw unknown(row,"host",name,"hosts",ids.keySet(),titles);
            int host=ids.get(name);
            if(!id.isEmpty() && !(whole(id) && Long.parseLong(id)==host)) throw error(row,"host_id is "+clip(id)+", but host "+name+" has "+host
                +". The numbers follow the order of the configuration, not of hosts.csv. You can leave out host_id");
            return host;
        }
        if(id.isEmpty()) throw error(row,"host_id or host is needed");
        if(!whole(id)) throw error(row,"host_id must be a whole number: hosts are numbered from 0 in the order of the configuration. A name goes into the column host");
        long host=Long.parseLong(id);
        if(host>=titles.size()) throw error(row,"host_id "+host+" is unknown; ids go from 0 to "+(titles.size()-1));
        return (int)host;
    }
    private static IllegalArgumentException unknown(int row,String column,String name,String things,Collection<String> known,List<String> names) {
        // All names are ASCII. Other letters can have an ASCII letter as their lower case.
        var same=ascii(name)?known.stream().filter(name::equalsIgnoreCase).findFirst():Optional.<String>empty();
        return error(row,column+" "+clip(name)+" is not in the list of "+things+same.map(other->", but "+other+" is. Upper and lower case must be the same")
            .orElse("; the first is "+names.getFirst()+", the last "+names.getLast()));
    }
    private static void complete(int[] rows,List<String> names) {
        int missing=0, first=-1;
        for(int vm=rows.length-1;vm>=0;vm--) if(rows[vm]==0) { missing++; first=vm; }
        if(missing>0) throw new IllegalArgumentException("placement has no host for "+(missing==1?"1 VM: ":missing+" VMs; the first is ")+shown(first,names));
    }
    /** The overloaded hosts. {@link PlacementPlan#validate} checks a plan without them again before a run simulates it, but it does not name what is missing. */
    private static List<Overload> fits(int[] hosts,List<String> names,List<String> classes,List<String> titles,ScenarioSpec.Inputs inputs,int overload) {
        long[][] used=new long[classes.size()][]; long[] exact=new long[classes.size()]; long needed=0, there=0; var wanted=BigInteger.ZERO;
        for(var host:inputs.hosts()) there=sum(there,host.totalMips());
        for(int vm=0;vm<hosts.length;vm++) {
            var size=inputs.vms().get(vm); long speed=inputs.hosts().get(hosts[vm]).mipsPerPe();
            if(size.mipsPerPe()>speed) throw new IllegalArgumentException("placement puts "+shown(vm,names)+" on host "+titles.get(hosts[vm])+" ("+classes.get(hosts[vm])
                +"), but the VM needs mips_per_pe "+size.mipsPerPe()+" and the host has "+speed);
            int cores=inputs.hosts().get(hosts[vm]).pes();
            if(size.pes()>cores) throw new IllegalArgumentException("placement puts "+shown(vm,names)+" on host "+titles.get(hosts[vm])+" ("+classes.get(hosts[vm])
                +"), but the VM has "+size.pes()+" CPU cores (pes) and the host has "+cores+". A VM cannot have more cores than its host");
            if(used[hosts[vm]]==null) used[hosts[vm]]=new long[SHARED.size()];
            long[] sizes={size.pes(),inputs.neededMips(size),size.ramMiB(),size.bwMbps(),size.storageMiB()};
            for(int field=0;field<sizes.length;field++) used[hosts[vm]][field]=sum(used[hosts[vm]][field],sizes[field]);
            exact[hosts[vm]]=sum(exact[hosts[vm]],size.totalMips()*(inputs.cpu()==null?100:inputs.cpu().utilizationPercent())); needed=sum(needed,sizes[1]);
            wanted=wanted.add(BigInteger.valueOf(size.totalMips()).multiply(BigInteger.valueOf(inputs.cpu()==null?100:inputs.cpu().utilizationPercent())));
        }
        boolean real=false;
        // What a higher ratio cannot solve is said at once, not after somebody has set the ratio.
        String first=null, busy=null, hard=null, fits=null; int full=0, kind=0; long ratio=0, load=0; var cpu=inputs.cpu(); var overloads=new ArrayList<Overload>();
        for(int host=0;host<used.length;host++) {
            if(used[host]==null) continue;
            var size=inputs.hosts().get(host); long mips=size.totalMips(); long[] sizes={inputs.allowedPes(size),mips*overload/100,size.ramMiB(),size.bwMbps(),size.storageMiB()};
            ratio=Math.max(ratio,Math.ceilDiv(100*used[host][0],size.pes()));
            load=Math.max(load,used[host][1]>mips*ScenarioConfig.MAX_CPU_OVERLOAD?Long.MAX_VALUE:Math.ceilDiv(100*used[host][1],mips));
            if(used[host][1]>mips) overloads.add(new Overload(host,used[host][1],mips,exact[host]));
            real|=exact[host]>100*mips;
            boolean room=true;
            for(int field=0;field<sizes.length;field++) if(used[host][field]>sizes[field]) {
                String lack="the VMs on host "+titles.get(host)+" ("+classes.get(host)+") need "+used[host][field]+" "+SHARED.get(field)
                    +(field==1?" at utilization "+CpuSharing.text(cpu==null?100:cpu.utilizationPercent()):"")+", but the host has "
                    +(field==0 && cpu!=null && cpu.overcommitPercent()>100?size.pes()+" and may promise "+sizes[0]+" at overcommit.cpu "+CpuSharing.text(cpu.overcommitPercent())
                        :field==1 && overload>100?mips+" and placement.cpu_overload "+CpuSharing.text(overload)+" allows "+sizes[1]:sizes[field]);
                if(first==null) { first=lack; kind=field; if(field==1 && exact[host]<=100*mips) fits=realPercent(BigInteger.valueOf(exact[host]),mips); }
                if(field==1 && busy==null) busy=lack;
                if(field>1 && hard==null) hard=lack;
                room=false;
            }
            if(!room) full++;
        }
        if(first!=null) throw new IllegalArgumentException("placement does not fit: "+first+". Hosts that are too full: "+full+". "+(kind>1?"Only CPU cores can be overcommitted"
            :hard!=null?"overcommit.cpu and workload.utilization cannot solve this: "+hard:advice(ratio,load,overload,cpu,kind==1,busy,real,fits,
                needed<=there?null:wanted.compareTo(BigInteger.valueOf(there).multiply(BigInteger.valueOf(100)))>0?"yes":realPercent(wanted,there),hosts,inputs)));
        return List.copyOf(overloads);
    }
    /** What to do if hosts have given out too many cores or MIPS. {@code ratio} is that of the fullest host and {@code load} that of the busiest, in percent.
     * {@code real}: a host needs too much also without the rounding. {@code fits}: what the VMs of the first host really need of its CPU, in percent, if only the
     * rounding makes it too much. {@code small}: "yes" if all hosts together have too little CPU, or the same percent for all of them if only the rounding does that. */
    private static String advice(long ratio,long load,int overload,CpuSharing cpu,boolean first,String busy,boolean real,String fits,String small,int[] hosts,ScenarioSpec.Inputs inputs) {
        if(ratio>100*CpuSharing.MAX_OVERCOMMIT) return "One host has given out "+CpuSharing.text(ratio)+" times its cores, and at most "+CpuSharing.MAX_OVERCOMMIT+" is possible";
        boolean full=cpu==null || cpu.utilizationPercent()==100;
        String higher="overcommit.cpu to at least "+CpuSharing.text(ratio), part="workload.utilization to the part that they use", cores=ratio>(cpu==null?100:cpu.overcommitPercent())?higher+" and ":"";
        if(busy==null) return full && overload==100?"If the VMs do not use all of their CPU, set "+higher+" and "+part:"Set "+higher;
        String only=". "+(load==Long.MAX_VALUE?"A host may need at most "+ScenarioConfig.MAX_CPU_OVERLOAD+" times its CPU"
            :"To only calculate how "+(real?"much the hosts are overloaded":"full the hosts are")+", set "+cores+"placement.cpu_overload to at least "+CpuSharing.text(load)
                +(small==null?"":small.equals("yes")?". All hosts together have too little CPU, so no placement without overload can exist: Lattora will then only name the overloaded hosts, and run nothing"
                    :". The VMs really need "+small+" % of the CPU of all hosts together, but after the rounding to 8 MIPS for each core it is too much, so Lattora finds no placement: it will then only name these hosts, and run nothing"));
        int most=full?largestUse(hosts,inputs):0;
        return (most>0?"workload.utilization is 1, so every VM uses all of its CPU. If they use at most "+CpuSharing.text(most)+" of it, set "+cores+part
            :first?fits==null?"The VMs use more CPU than the host has":"The VMs really need "+fits+" % of its CPU, and only the rounding to 8 MIPS for each core puts them above what the host has":"A higher overcommit.cpu does not solve this: "+busy)+only;
    }
    /** What VMs really need of a CPU, for a text about the rounding: with two decimals, and rounded up. {@code exact} is in hundredths of a MIPS. */
    private static String realPercent(BigInteger exact,long has) {
        return new BigDecimal(exact).divide(BigDecimal.valueOf(has),2,RoundingMode.CEILING).stripTrailingZeros().toPlainString();
    }
    /** The largest part of their CPU that all VMs can use on these hosts, in percent, or 0 if even the smallest is too much. */
    private static int largestUse(int[] hosts,ScenarioSpec.Inputs inputs) {
        int most=0;
        for(int step=64;step>0;step/=2) if(most+step<=100 && enough(hosts,inputs,most+step)) most+=step;
        return most;
    }
    /** Do the VMs of every host use at most what it has, if each of them uses this part of its CPU? */
    private static boolean enough(int[] hosts,ScenarioSpec.Inputs inputs,int percent) {
        long[] used=new long[inputs.hosts().size()]; var cpu=CpuSharing.of(100,percent);
        for(int vm=0;vm<hosts.length;vm++) used[hosts[vm]]=sum(used[hosts[vm]],inputs.vms().get(vm).pes()*CpuSharing.used(inputs.vms().get(vm).mipsPerPe(),cpu));
        for(var host:inputs.hosts()) if(used[host.id()]>host.totalMips()) return false;
        return true;
    }
    /** At most the largest number, because 100,000 VMs can need more MIPS than that. */
    private static long sum(long a,long b) { return a>Long.MAX_VALUE-b?Long.MAX_VALUE:a+b; }

    /** The names that {@code lattora placement} shows: web-1 and web-2 for a label web with count 2, vm-ID without a label. */
    private static List<String> names(GenerationSpec spec) {
        var names=new ArrayList<String>(); var often=new HashMap<String,Integer>();
        for(var vm:spec.listed()) for(int number=1;number<=vm.count();number++)
            names.add(vm.label()==null?"vm-"+names.size():vm.count()==1?vm.label():vm.label()+"-"+number);
        while(names.size()<spec.vmCount()) names.add("vm-"+names.size());
        for(String name:names) often.merge(name,1,Integer::sum);
        for(int vm=0;vm<names.size();vm++) if(often.get(names.get(vm))>1) names.set(vm,names.get(vm)+" (id "+vm+")");
        return names;
    }
    /** The VMs that a name in the file can mean: also the name without the id that makes it unique. */
    private static Map<String,List<Integer>> ids(List<String> names,GenerationSpec spec) {
        var ids=new LinkedHashMap<String,List<Integer>>();
        for(int vm=0;vm<names.size();vm++) {
            String name=names.get(vm), own=" (id "+vm+")";
            ids.computeIfAbsent(strip(name," \t"),key->new ArrayList<>()).add(vm);
            if(name.endsWith(own)) ids.computeIfAbsent(strip(name.substring(0,name.length()-own.length())," \t"),key->new ArrayList<>()).add(vm);
        }
        return ids;
    }
    private static boolean ascii(String text) { return text.chars().allMatch(character->character<128); }
    private static boolean whole(String cell) { return cell.matches("[0-9]{1,18}"); }
    private static String shown(int vm,List<String> names) { return "VM "+vm+" ("+names.get(vm)+")"; }
    private static IllegalArgumentException error(int row,String message) { return new IllegalArgumentException("placement row "+row+": "+message); }
    /** Text of the file in a message: one short line without control characters. */
    private static String clip(String text) {
        String safe=text.replaceAll("[^ -~]","?");
        return safe.length()>80?safe.substring(0,80)+"...":safe;
    }
    /** A path in a message: its last part, without control characters and marks that turn the text around. */
    private static String shownPath(String path) {
        String safe=path.replaceAll("[\\x00-\\x1f\\x7f-\\x9f\\u200b-\\u200f\\u2028-\\u202e\\u2060-\\u206f\\ufeff]","?");
        int length=safe.codePointCount(0,safe.length());
        return length>120?"..."+safe.substring(safe.offsetByCodePoints(0,length-120)):safe;
    }
    private static String strip(String text,String characters) {
        int start=0, end=text.length();
        while(start<end && characters.indexOf(text.charAt(start))>=0) start++;
        while(end>start && characters.indexOf(text.charAt(end-1))>=0) end--;
        return text.substring(start,end);
    }
}
