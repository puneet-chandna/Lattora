package org.puneet.cloudsimplus.hiippo.dynamic;

import java.nio.file.Path;

/** Runs every re-planner on every trace, one case after another, and returns the finished run directory. */
public final class DynamicRunner {
    private DynamicRunner() {}

    public static Path execute(DynamicConfig config,Path outputRoot) throws Exception {
        try(var output=DynamicOutput.create(config,outputRoot)) {
            try {
                for(int replication=0;replication<config.replications();replication++) {
                    var trace=config.trace(replication); output.trace(replication,trace);
                    for(String name:config.replanners()) {
                        output.begin(name);
                        var engine=new DynamicEngine(config,trace.vms(),name.equals("Drain")?new Drain(config):null,output);
                        engine.run(); output.finish(engine);
                    }
                }
                output.complete(); return output.directory();
            } catch(Exception error) {
                try { output.fail(error); } catch(Exception diagnostic) { error.addSuppressed(diagnostic); }
                throw error;
            }
        }
    }
}
