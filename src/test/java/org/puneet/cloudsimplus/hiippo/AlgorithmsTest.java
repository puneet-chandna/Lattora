package org.puneet.cloudsimplus.hiippo;

import org.junit.jupiter.api.Test;
import org.puneet.cloudsimplus.hiippo.placement.*;
import org.puneet.cloudsimplus.hiippo.placement.PlacementAlgorithm.*;
import org.puneet.cloudsimplus.hiippo.runtime.*;
import java.io.IOException;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class AlgorithmsTest {
    private static final Objective WEIGHTED=Objective.weighted(0.4,0.6);
    private static final PlacementPlan GOOD=new PlacementPlan(List.of(1,1,1,1));

    private static Task task(Effort effort,Long seed) { return new Task(SearchTest.tiny(),WEIGHTED,effort,seed,evaluation->{}); }
    private static void refused(String code,String message,boolean searches,PlacementAlgorithm algorithm,Task task) {
        var failure=assertThrows(AlgorithmFailure.class,()->Algorithms.run(new Algorithms.Entry("Mine",searches,"","","",algorithm),task));
        assertEquals(code,failure.code()); assertEquals(message,failure.getMessage());
    }
    private static PlacementAlgorithm reporting(int evaluations,int[] sent) {
        return task->{
            for(int i=1;i<=evaluations;i++) { sent[0]=i; task.progress().accept(new Search.Evaluation(i,0,"MINE",0,false,null,false,null,null)); }
            return Optional.of(GOOD);
        };
    }

    @Test void everySearchGivesWhatACallWithoutTheBoundaryGives() throws Exception {
        for(var algorithm:Search.Algorithm.values()) {
            var direct=new ArrayList<Search.Evaluation>(); var events=new ArrayList<Search.Evaluation>();
            var expected=Search.runStreaming(SearchTest.tiny(),algorithm,4,3,42,WEIGHTED,direct::add).best().orElseThrow();
            var entry=Algorithms.named(algorithm.name());
            assertTrue(entry.searches());
            assertEquals(new Algorithms.Result(expected.plan(),expected.score(),40),
                Algorithms.run(entry,new Task(SearchTest.tiny(),WEIGHTED,new Effort(4,3),42L,events::add)));
            assertEquals(direct,events);
        }
    }
    @Test void everyRuleGivesItsOwnPlanAndCountsAsOneEvaluation() throws Exception {
        // The four plans differ here. They come from scripts/placement_reference.py, which shares no code with the rules.
        var inputs=PlacementTest.input(List.of(PlacementTest.host(0,6,3000,60,60,60),PlacementTest.host(1,4,3000,20,20,20),PlacementTest.host(2,6,3000,40,40,40)),
            List.of(PlacementTest.vm(0,2,3000,10,10,10),PlacementTest.vm(1,2,3000,20,20,20),PlacementTest.vm(2,2,3000,20,20,20)));
        var plans=Map.of("FirstFit",List.of(0,0,0),"BestFit",List.of(1,2,2),"Greedy",List.of(0,2,0),"GreedyDecreasing",List.of(0,0,2));
        int rules=0;
        for(var entry:Algorithms.ALL) if(!entry.searches() && entry!=Algorithms.GIVEN) {
            var plan=new PlacementPlan(plans.get(entry.name())); rules++;
            assertEquals(new Algorithms.Result(plan,PlacementObjective.score(inputs,plan,WEIGHTED),1),
                Algorithms.run(entry,new Task(inputs,WEIGHTED,null,null,evaluation->fail("a rule reports nothing"))));
        }
        assertEquals(4,rules);
    }
    @Test void anAlgorithmThatFindsNothingStillCountsItsEvaluations() throws Exception {
        var full=PlacementTest.input(List.of(PlacementTest.host(0,1,3000,10,10,10)),SearchTest.tiny().vms());
        for(var entry:Algorithms.ALL) if(entry!=Algorithms.GIVEN) assertEquals(new Algorithms.Result(null,null,entry.searches()?8:1),
            Algorithms.run(entry,new Task(full,WEIGHTED,entry.searches()?new Effort(2,1):null,entry.searches()?1L:null,evaluation->{})));
    }
    @Test void aWrongPlanIsRefused() {
        for(var wrong:Map.of(List.of(1,1,1),"Missing or extra VM assignments",List.of(1,1,1,9),"Unknown VM or host",
                List.of(0,0,0,1),"Infeasible or duplicate VM 2 on host 0").entrySet())
            refused("ALGORITHM_INVALID_PLACEMENT","Mine gave an invalid plan: "+wrong.getValue(),false,task->Optional.of(new PlacementPlan(wrong.getKey())),task(null,null));
    }
    @Test void aSearchReportsExactlyItsBudgetAndIsStoppedAboveIt() {
        int[] sent={0};
        refused("ALGORITHM_BUDGET_MISMATCH","Mine must report 8 evaluations, not 9",true,reporting(1000,sent),task(new Effort(2,1),1L));
        assertEquals(9,sent[0]);
        refused("ALGORITHM_BUDGET_MISMATCH","Mine must report 8 evaluations, not 7",true,reporting(7,sent),task(new Effort(2,1),1L));
        refused("ALGORITHM_BUDGET_MISMATCH","Mine must report 0 evaluations, not 1",false,reporting(1,sent),task(null,null));
    }
    @Test void evaluationsAreNumberedOneAfterTheOther() {
        for(int number:List.of(1,3)) refused("ALGORITHM_BUDGET_MISMATCH","Mine must report evaluation 2 next, not "+number,true,task->{
            for(int i:new int[]{1,number}) task.progress().accept(new Search.Evaluation(i,0,"MINE",0,false,null,false,null,null));
            return Optional.of(GOOD);
        },task(new Effort(2,1),1L));
    }
    @Test void anAlgorithmCannotHideThatItsEvaluationsWereNotWritten() {
        PlacementAlgorithm quiet=task->{
            for(int i=1;i<=8;i++) try { task.progress().accept(new Search.Evaluation(i,0,"MINE",0,false,null,false,null,null)); } catch(Exception ignored) {}
            return Optional.of(GOOD);
        };
        PlacementAlgorithm wrapping=task->{
            try { return reporting(8,new int[1]).place(task); } catch(Exception e) { throw new IllegalStateException("something else",e); }
        };
        for(var algorithm:List.of(quiet,wrapping)) for(var failure:List.of(new IOException("disk full"),new IllegalStateException("closed"))) {
            int[] calls={0};
            assertSame(failure,assertThrows(Exception.class,()->Algorithms.run(new Algorithms.Entry("Mine",true,"","","",algorithm),
                new Task(SearchTest.tiny(),WEIGHTED,new Effort(2,1),1L,evaluation->{
                    if(++calls[0]==3) { if(failure instanceof IOException io) throw io; throw (RuntimeException)failure; }
                }))));
            assertEquals(3,calls[0]);
        }
    }
    @Test void anErrorOfTheAlgorithmComesFirstAndAnErrorOfTheWriterIsNotHidden() {
        var own=new AssertionError("a bug"); var full=new OutOfMemoryError("writer");
        PlacementAlgorithm crashing=task->{
            try { return reporting(8,new int[1]).place(task); } catch(IOException e) { throw own; }
        };
        PlacementAlgorithm quiet=task->{
            try { return reporting(8,new int[1]).place(task); } catch(OutOfMemoryError ignored) { return Optional.of(GOOD); }
        };
        assertSame(own,assertThrows(Throwable.class,()->Algorithms.run(new Algorithms.Entry("Mine",true,"","","",crashing),
            new Task(SearchTest.tiny(),WEIGHTED,new Effort(2,1),1L,evaluation->{ throw new IOException("disk full"); }))));
        assertSame(full,assertThrows(Throwable.class,()->Algorithms.run(new Algorithms.Entry("Mine",true,"","","",quiet),
            new Task(SearchTest.tiny(),WEIGHTED,new Effort(2,1),1L,evaluation->{ if(evaluation.evaluation()==8) throw full; }))));
    }
    @Test void onlyGivenGetsThePlacementOfTheUser() throws Exception {
        var given=new Task(SearchTest.tiny(),WEIGHTED,null,null,evaluation->fail("it reports nothing"),GOOD);
        assertEquals(new Algorithms.Result(GOOD,PlacementObjective.score(SearchTest.tiny(),GOOD,WEIGHTED),1),Algorithms.run(Algorithms.GIVEN,given));
        assertEquals("Given needs a placement of the user",assertThrows(AlgorithmFailure.class,()->Algorithms.run(Algorithms.GIVEN,task(null,null))).getMessage());
        refused("ALGORITHM_SETTINGS","Mine cannot use a placement of the user",false,task->fail("it must not start"),given);
        // The reader of the file refuses this first, with a better message.
        assertThrows(AlgorithmFailure.class,()->Algorithms.run(Algorithms.GIVEN,new Task(SearchTest.tiny(),WEIGHTED,null,null,evaluation->{},new PlacementPlan(List.of(0,0,0,1)))));
    }
    @Test void onlyASearchHasAnEffortAndASeed() {
        PlacementAlgorithm never=task->fail("it must not start");
        for(var task:List.of(task(null,null),task(new Effort(2,1),null),task(null,1L)))
            refused("ALGORITHM_SETTINGS","Mine needs an effort and a seed",true,never,task);
        for(var task:List.of(task(new Effort(2,1),1L),task(new Effort(2,1),null),task(null,1L)))
            refused("ALGORITHM_SETTINGS","Mine cannot use an effort and a seed",false,never,task);
    }
}
