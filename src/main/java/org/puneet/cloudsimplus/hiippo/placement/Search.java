package org.puneet.cloudsimplus.hiippo.placement;

import org.puneet.cloudsimplus.hiippo.scenario.ScenarioSpec;
import java.io.IOException;
import java.util.*;

/**
 * Protocol v2 pure bounded search. Draw order is checked by scripts/optimizer_oracle.py. The algorithms see a problem
 * only through {@link SearchProblem}; the methods that take scenario inputs search a static placement.
 */
public final class Search<S> {
    /**
     * RandomSearch and RandomRepair are search controls: independent uniform candidates with no learning between them.
     * RuleStartHO is HO whose first members are the placements of the four simple rules, and whose later proposals never
     * repeat the wanted hosts of a current member.
     */
    public enum Algorithm { HO, GA, RandomSearch, RandomRepair, RuleStartHO }
    /** True when the algorithm spends the declared search budget instead of building one placement. */
    public static boolean searches(String algorithm) {
        for(var candidate:Algorithm.values()) if(candidate.name().equals(algorithm)) return true;
        return false;
    }
    public record Solution(List<Double> genes,PlacementPlan plan,PlacementObjective.Score score,long creation) {
        public Solution { genes=List.copyOf(genes); }
        /** Predicted steady power in watts; kept for protocol-v2 evidence and the independent oracle. */
        public double watts() { return score.powerW(); }
    }
    /** Empty values mean an invalid candidate; no NaN/Infinity is exposed for serialization. */
    public record Trace(int evaluation,int iteration,String phase,int member,long dominant,
                        Optional<List<Double>> genes,Optional<PlacementPlan> plan,Optional<PlacementObjective.Score> score,boolean accepted) {
        public Trace { genes=genes.map(List::copyOf); }
        public Optional<Double> watts() { return score.map(PlacementObjective.Score::powerW); }
    }
    public record Result(Optional<Solution> best,List<Trace> trace) {
        public Result { trace=List.copyOf(trace); }
    }
    /** Scalar evidence only; null scores denote infeasible candidates or no eligible feasible best yet. */
    public record Evaluation(int evaluation,int iteration,String phase,int member,boolean feasible,
                             PlacementObjective.Score score,boolean accepted,Double bestWatts,Double bestObjectiveScore) {
        public Double watts() { return score==null?null:score.powerW(); }
        public Double reservedPeakUtilization() { return score==null?null:score.reservedPeakUtilization(); }
        public Double normalizedPower() { return score==null?null:score.normalizedPower(); }
        public Double normalizedUtilization() { return score==null?null:score.normalizedUtilization(); }
        public Double objectiveScore() { return score==null?null:score.objective(); }
    }
    @FunctionalInterface public interface EvaluationSink { void accept(Evaluation evaluation) throws IOException; }
    public record StreamResult(Optional<Solution> best,int evaluations) {}
    public static StreamResult runStreaming(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,long seed,
                                           EvaluationSink sink) throws IOException {
        return runStreaming(inputs,algorithm,n,t,seed,Objective.power(),sink);
    }
    public static StreamResult runStreaming(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,long seed,
                                           Objective objective,EvaluationSink sink) throws IOException {
        return runStreaming(inputs,algorithm,n,t,new Random(seed),objective,sink);
    }
    static StreamResult runStreaming(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,Random random,
                                    EvaluationSink sink) throws IOException {
        return runStreaming(inputs,algorithm,n,t,random,Objective.power(),sink);
    }
    static StreamResult runStreaming(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,Random random,
                                     Objective objective,EvaluationSink sink) throws IOException {
        int budget=budget(n,t); Objects.requireNonNull(sink);
        // Only population-eligible accepted candidates contribute to the best values; HO predators are probes.
        var best=new Double[2];
        var solution=searchPlacement(inputs,algorithm,n,t,random,objective,(evaluation,iteration,phase,member,dominant,candidate,accepted)-> {
            var score=candidate.solution==null?null:candidate.solution.score();
            if(accepted && score!=null) {
                if(best[0]==null || score.powerW()<best[0]) best[0]=score.powerW();
                if(best[1]==null || score.objective()<best[1]) best[1]=score.objective();
            }
            sink.accept(new Evaluation(evaluation,iteration,phase,member,score!=null,score,accepted,best[0],best[1]));
        });
        return new StreamResult(solution,budget);
    }
    /** Genes with their solution; without a feasible one it is null and both values are infinite. {@code creation} counts from 0. */
    public record Candidate<S>(double[] genes,S solution,double objective,double power,long creation) {}
    private static final Comparator<Candidate<?>> ORDER=(a,b)-> {
        int c=Double.compare(a.objective,b.objective);
        if(c==0) c=Double.compare(a.power,b.power);
        for(int j=0;c==0 && j<a.genes.length;j++) c=Double.compare(a.genes[j],b.genes[j]);
        return c!=0?c:Long.compare(a.creation,b.creation);
    };
    /** Sees every evaluation right after it happened. */
    private interface Observer<S> {
        void evaluated(int evaluation,int iteration,String phase,int member,long dominant,Candidate<S> candidate,boolean accepted) throws IOException;
    }
    // Eq14, beta=1.5: Gamma(2.5)=3*sqrt(pi)/4, Gamma(1.25) below.
    private static final double SIGMA=Math.pow((3*Math.sqrt(Math.PI)/4)*Math.sin(3*Math.PI/4)
        /(0.9064024770554771*1.5*Math.pow(2,0.25)),2.0/3);
    private final SearchProblem<S> problem;
    private final Random random;
    private final int dimensions,budget;
    private final Observer<S> observer;
    private static final int REPEAT_REDRAWS=3;
    /** Current members whose requests must not be repeated; null unless the algorithm avoids repeats. */
    private List<Candidate<S>> members;
    private int evaluations;
    private Search(SearchProblem<S> problem,Random random,int budget,Observer<S> observer) {
        this.problem=problem; this.random=Objects.requireNonNull(random); this.budget=budget; dimensions=problem.dimensions();
        this.observer=observer;
    }
    /**
     * Spends the whole budget and returns the best candidate, without keeping single evaluations.
     * RandomRepair differs from RandomSearch only in the repair of a static placement.
     */
    public static <S> Candidate<S> best(SearchProblem<S> problem,Algorithm algorithm,int n,int t,long seed) {
        try { return new Search<>(problem,new Random(seed),budget(n,t),null).execute(algorithm,n,t); }
        catch(IOException impossible) { throw new AssertionError("A search without observer has no I/O",impossible); }
    }
    private static Optional<Solution> searchPlacement(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,Random random,
                                                      Objective objective,Observer<StaticPlacement.Placed> observer) throws IOException {
        int budget=budget(n,t);
        var problem=new StaticPlacement(inputs,objective,algorithm==Algorithm.RandomRepair?random:null);
        var best=new Search<>(problem,random,budget,observer).execute(algorithm,n,t);
        return Optional.ofNullable(best.solution).map(placed->new Solution(box(best.genes),placed.plan(),placed.score(),best.creation));
    }
    public static int budget(int n,int t) {
        if(n<2 || n%2!=0 || t<1) throw new IllegalArgumentException("Even N>=2 and T>=1 required");
        return Math.addExact(n,Math.multiplyExact(3,Math.multiplyExact(n,t)));
    }
    public static Result run(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,long seed) {
        return run(inputs,algorithm,n,t,seed,Objective.power());
    }
    public static Result run(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,long seed,Objective objective) {
        return run(inputs,algorithm,n,t,new Random(seed),objective);
    }
    /** Explicit component RNG; overload also admits fixed supplied draw fixtures. */
    public static Result run(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,Random random) {
        return run(inputs,algorithm,n,t,random,Objective.power());
    }
    public static Result run(ScenarioSpec.Inputs inputs,Algorithm algorithm,int n,int t,Random random,Objective objective) {
        var trace=new ArrayList<Trace>();
        try {
            var best=searchPlacement(inputs,algorithm,n,t,random,objective,(evaluation,iteration,phase,member,dominant,candidate,accepted)-> {
                var placed=Optional.ofNullable(candidate.solution); boolean finite=Arrays.stream(candidate.genes).allMatch(Double::isFinite);
                trace.add(new Trace(evaluation,iteration,phase,member,dominant,finite?Optional.of(box(candidate.genes)):Optional.empty(),
                    placed.map(StaticPlacement.Placed::plan),placed.map(StaticPlacement.Placed::score),accepted));
            });
            return new Result(best,trace);
        } catch(IOException impossible) { throw new AssertionError("Detailed search has no I/O sink",impossible); }
    }
    private Candidate<S> execute(Algorithm algorithm,int n,int t) throws IOException {
        Objects.requireNonNull(algorithm);
        if(algorithm==Algorithm.RandomSearch || algorithm==Algorithm.RandomRepair) return independent();
        var population=new ArrayList<Candidate<S>>();
        List<Optional<double[]>> start=algorithm==Algorithm.RuleStartHO?problem.ruleMembers():List.of();
        for(int i=0;i<n;i++) population.add(evaluate(i<start.size() && start.get(i).isPresent()?start.get(i).get():uniform(),0,"INITIAL",i,-1,null,true));
        if(algorithm==Algorithm.RuleStartHO) members=population;
        if(algorithm==Algorithm.GA) ga(population); else ho(population,t);
        if(evaluations!=budget) throw new IllegalStateException("Evaluation budget mismatch");
        return Collections.min(population,ORDER);
    }
    public static Optional<PlacementPlan> repair(ScenarioSpec.Inputs inputs,double[] genes) {
        return repair(inputs,genes,Objective.power());
    }
    public static Optional<PlacementPlan> repair(ScenarioSpec.Inputs inputs,double[] genes,Objective objective) {
        return StaticPlacement.repair(inputs,genes,objective,null);
    }
    private static List<Double> box(double[] genes) { return Arrays.stream(genes).boxed().toList(); }
    private double[] uniform() {
        double[] x=new double[dimensions]; for(int j=0;j<dimensions;j++) x[j]=random.nextDouble(); return x;
    }
    /** Redraws one VM's wanted host at a time, before repair, so an evaluation still costs one repair and one score. */
    private void avoidRepeat(double[] x) {
        for(int redraw=0;redraw<REPEAT_REDRAWS && requested(x);redraw++) {
            int vm=random.nextInt(dimensions); x[vm]=random.nextDouble();
        }
    }
    private boolean requested(double[] x) {
        for(var member:members) if(problem.sameRequest(member.genes,x)) return true;
        return false;
    }
    private Candidate<S> evaluate(double[] proposal,int iteration,String phase,int member,long dominant,Candidate<S> incumbent,boolean eligible) throws IOException {
        if(Thread.currentThread().isInterrupted()) throw new java.util.concurrent.CancellationException("Case search cancelled");
        if(evaluations>=budget) throw new IllegalStateException("Budget exhausted");
        double[] x=proposal.clone(); boolean finite=true;
        for(int j=0;j<x.length;j++) { if(!Double.isFinite(x[j])) finite=false; else x[j]=Math.clamp(x[j],0,1); }
        if(finite && members!=null) avoidRepeat(x);
        S solution=finite?problem.solve(x):null;
        var candidate=new Candidate<>(x,solution,solution==null?Double.POSITIVE_INFINITY:problem.objective(solution),
            solution==null?Double.POSITIVE_INFINITY:problem.power(solution),evaluations++);
        boolean accepted=eligible && (incumbent==null || candidate.objective<incumbent.objective);
        if(observer!=null) observer.evaluated(evaluations,iteration,phase,member,dominant,candidate,accepted);
        return candidate;
    }
    private Candidate<S> update(double[] x,int t,String phase,int i,long dominant,Candidate<S> old) throws IOException {
        var proposal=evaluate(x,t,phase,i,dominant,old,true);
        return proposal.objective<old.objective?proposal:old;
    }
    /** Keeps only the incumbent, so memory does not grow with the budget; the earliest candidate wins a tie. */
    private Candidate<S> independent() throws IOException {
        var incumbent=new Candidate<S>(new double[0],null,Double.POSITIVE_INFINITY,Double.POSITIVE_INFINITY,-1);
        while(evaluations<budget) incumbent=update(uniform(),0,"RANDOM",evaluations,-1,incumbent);
        return incumbent;
    }
    private Candidate<S> tournament(List<Candidate<S>> p) {
        var best=p.get(random.nextInt(p.size()));
        for(int k=1;k<3;k++) { var c=p.get(random.nextInt(p.size())); if(ORDER.compare(c,best)<0) best=c; }
        return best;
    }
    private void ga(List<Candidate<S>> p) throws IOException {
        int generation=0,n=p.size();
        while(evaluations<budget) {
            generation++; var next=new ArrayList<Candidate<S>>(); next.add(Collections.min(p,ORDER));
            while(next.size()<n && evaluations<budget) {
                double[] a=tournament(p).genes.clone(),b=tournament(p).genes.clone();
                boolean cross=random.nextDouble()<0.8;
                if(cross && dimensions>1) {
                    int cut=1+random.nextInt(dimensions-1);
                    for(int j=cut;j<dimensions;j++) { double swap=a[j]; a[j]=b[j]; b[j]=swap; }
                }
                for(double[] child:new double[][]{a,b}) {
                    if(next.size()==n || evaluations==budget) break;
                    for(int j=0;j<dimensions;j++) if(random.nextDouble()<1.0/dimensions) child[j]=random.nextDouble();
                    next.add(evaluate(child,generation,"CHILD",next.size(),-1,null,true));
                }
            }
            p.clear(); p.addAll(next);
        }
    }
    private void ho(List<Candidate<S>> p,int iterations) throws IOException {
        int n=p.size();
        for(int t=1;t<=iterations;t++) {
            var dominant=Collections.min(p,ORDER); double[] best=dominant.genes;
            for(int i=0;i<n/2;i++) {
                var old=p.get(i); double[] x=old.genes;
                int i1=1+random.nextInt(2),i2=1+random.nextInt(2),rho1=random.nextInt(2),rho2=random.nextInt(2);
                int count=1+random.nextInt(n); int[] indices=new int[n]; for(int k=0;k<n;k++) indices[k]=k;
                double[] mean=new double[dimensions];
                for(int k=0;k<count;k++) {
                    int chosen=k+random.nextInt(n-k),swap=indices[k]; indices[k]=indices[chosen]; indices[chosen]=swap;
                    for(int j=0;j<dimensions;j++) mean[j]+=p.get(indices[k]).genes[j];
                }
                for(int j=0;j<dimensions;j++) mean[j]/=count;
                double[][] h={uniform(),uniform(),uniform(),uniform(),new double[dimensions]};
                double r5=random.nextDouble();
                for(int j=0;j<dimensions;j++) { h[0][j]=i2*h[0][j]+1-rho1; h[1][j]=2*h[1][j]-1; h[3][j]=i1*h[3][j]+1-rho2; h[4][j]=r5; }
                double[] h1=h[random.nextInt(5)],h2=h[random.nextInt(5)]; double y1=random.nextDouble();
                double[] male=new double[dimensions],female=new double[dimensions];
                for(int j=0;j<dimensions;j++) male[j]=x[j]+y1*(best[j]-i1*x[j]);
                if(Math.exp(-(double)t/iterations)>0.6) {
                    for(int j=0;j<dimensions;j++) female[j]=x[j]+h1[j]*(best[j]-i2*mean[j]);
                } else if(random.nextDouble()>0.5) {
                    for(int j=0;j<dimensions;j++) female[j]=x[j]+h2[j]*(mean[j]-best[j]);
                } else Arrays.fill(female,random.nextDouble());
                var after=update(male,t,"RIVER_MALE",i,dominant.creation,old);
                p.set(i,update(female,t,"RIVER_FEMALE",i,dominant.creation,after));
            }
            for(int i=n/2;i<n;i++) {
                var old=p.get(i);
                var predator=evaluate(uniform(),t,"PREDATOR",i,dominant.creation,null,false);
                double f=2+2*random.nextDouble(),c=1+0.5*random.nextDouble(),d=2+random.nextDouble(),g=2*random.nextDouble()-1;
                double[] levy=new double[dimensions];
                for(int j=0;j<dimensions;j++) {
                    double z1=random.nextGaussian(),z2; do { z2=random.nextGaussian(); } while(z2==0);
                    levy[j]=0.05*SIGMA*z1/Math.pow(Math.abs(z2),2.0/3);
                }
                boolean close=problem.predatorsByPower()?predator.power<old.power:predator.objective<old.objective;
                double[] r9=close?null:uniform(),defense=new double[dimensions];
                for(int j=0;j<dimensions;j++) {
                    double distance=Math.abs(predator.genes[j]-old.genes[j]);
                    double denominator=close?distance:2*distance+r9[j];
                    if(denominator==0) denominator=Double.MIN_NORMAL;
                    defense[j]=levy[j]*predator.genes[j]+(f/(c-d*Math.cos(2*Math.PI*g)))*(1/denominator);
                }
                p.set(i,update(defense,t,"DEFENSE",i,dominant.creation,old));
            }
            for(int i=0;i<n;i++) {
                double[] vector=uniform(); for(int j=0;j<dimensions;j++) vector[j]=2*vector[j]-1;
                double gaussian=random.nextGaussian(),scalar=random.nextDouble(); int choice=random.nextInt(3); double r10=random.nextDouble();
                double[] escape=new double[dimensions];
                for(int j=0;j<dimensions;j++) escape[j]=p.get(i).genes[j]+r10*(choice==0?vector[j]:choice==1?gaussian:scalar)/t;
                p.set(i,update(escape,t,"ESCAPE",i,dominant.creation,p.get(i)));
            }
        }
    }
}
