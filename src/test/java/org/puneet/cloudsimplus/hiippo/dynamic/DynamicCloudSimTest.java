package org.puneet.cloudsimplus.hiippo.dynamic;

import org.cloudsimplus.allocationpolicies.VmAllocationPolicySimple;
import org.cloudsimplus.brokers.DatacenterBrokerSimple;
import org.cloudsimplus.cloudlets.Cloudlet;
import org.cloudsimplus.datacenters.DatacenterSimple;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.puneet.cloudsimplus.hiippo.scenario.*;
import java.nio.file.Path;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.puneet.cloudsimplus.hiippo.dynamic.DynamicRuns.*;

/** CloudSim Plus as an outside check of arrivals, departures and energy, for runs without waiting, boots or moves. */
class DynamicCloudSimTest {
    /** CloudSim Plus cuts work to whole MI and keeps a minimum gap between events, so its times are not exact. */
    private static final double TOLERANCE_S=1;
    private static final int HOSTS=8, VMS=40, HORIZON_S=600;
    @TempDir Path temp;

    @Test void cloudSimPlusPlacesAndFinishesTheSameVmsAtTheSameTimes() throws Exception {
        for(int seed=1;seed<=5;seed++) {
            // Arrivals are at multiples of 4 s and departures 2 s off them, so the tolerance cannot change their order.
            var random=new Random(seed); var vms=new double[VMS][]; int arrival=0;
            for(int id=0;id<VMS;id++) {
                vms[id]=vm(arrival,4*(2+random.nextInt(20))+2,1+random.nextInt(4),1024*(1+random.nextInt(3)));
                arrival+=4*random.nextInt(4);
            }
            var run=run(temp.resolve("seed-"+seed),config(HORIZON_S*1000L,"idle",0,NONE,host(HOSTS,8,100,200,null)),trace(vms));
            var rows=rows(run,"raw/vms.csv","None");
            assertEquals(String.valueOf(VMS),summary(run,"None").get("finished"),"seed "+seed+" must not refuse a VM");
            assertTrue(rows.stream().anyMatch(row->!row.get("first_host").equals("0")),"seed "+seed+" uses one host only");

            var watts=new double[3];     // energy so far in J, time of the last event, watts since then
            var simulated=simulate(vms,watts);
            for(int id=0;id<VMS;id++) {
                var cloudlet=simulated.get(id); var row=rows.get(id); String message="seed "+seed+" VM "+id;
                assertEquals(Cloudlet.Status.SUCCESS,cloudlet.getStatus(),message);
                assertEquals(Long.parseLong(row.get("first_host")),cloudlet.getVm().getHost().getId(),message);
                assertEquals(Long.parseLong(row.get("start_ms"))/1000.0,cloudlet.getStartTime(),TOLERANCE_S,message);
                assertEquals(Long.parseLong(row.get("end_ms"))/1000.0,cloudlet.getFinishTime(),TOLERANCE_S,message);
            }
            // Without the constant idle power, which would hide a difference.
            double joules=watts[0]-watts[1]*HOSTS*100;
            assertEquals(Long.parseLong(summary(run,"None").get("energy_cpu_mj"))/1000.0,joules,joules*0.03,"seed "+seed);
        }
    }

    private static List<Cloudlet> simulate(double[][] requests,double[] watts) {
        var hosts=new ArrayList<ScenarioSpec.HostSpec>(); var vms=new ArrayList<ScenarioSpec.VmSpec>(); var work=new ArrayList<ScenarioSpec.CloudletSpec>();
        for(int id=0;id<HOSTS;id++) hosts.add(new ScenarioSpec.HostSpec(id,8,1000,8192,10000,1000000,100,200));
        for(int id=0;id<requests.length;id++) {
            int cores=(int)requests[id][2];
            vms.add(new ScenarioSpec.VmSpec(id,cores,1000,(int)requests[id][3],100,1000));
            work.add(new ScenarioSpec.CloudletSpec(id,id,cores,(long)requests[id][1]*1000));
        }
        var objects=ScenarioObjects.create(new ScenarioSpec.Inputs(new ScenarioSpec.SeedMetadata(1,"scenario","cross-check",0,1,1),hosts,vms,work)); var simulation=objects.simulation();
        new DatacenterSimple(simulation,objects.hosts(),new VmAllocationPolicySimple((policy,vm)->
            objects.hosts().stream().filter(host->host.isSuitableForVm(vm)).findFirst()))
            // Rounding can leave 1 MI of a finished VM, which is only noticed at the next event.
            .setSchedulingInterval(0.5);
        var broker=new DatacenterBrokerSimple(simulation); broker.setVmDestructionDelay(0.25);
        for(int id=0;id<requests.length;id++) objects.vms().get(id).setSubmissionDelay(requests[id][0]);
        broker.submitVmList(objects.vms()); broker.submitCloudletList(objects.cloudlets());
        simulation.addOnClockTickListener(tick->{
            watts[0]+=watts[2]*(tick.getTime()-watts[1]); watts[1]=tick.getTime();
            watts[2]=objects.hosts().stream().mapToDouble(host->100+100*host.getCpuPercentUtilization()).sum();
        });
        simulation.start();
        return objects.cloudlets();
    }
}
