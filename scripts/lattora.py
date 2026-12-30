#!/usr/bin/env python3
"""Lattora: reproducible VM placement experiments, in your terminal."""
import argparse
from contextlib import nullcontext
import importlib.metadata
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile

import cloudsim
import lattora_context as context
import lattora_install as install
import placement_comparison
import run_report
import scenario_inventory

COMMANDS = 'run validate compare report inventory doctor update rollback uninstall completion'
PROFILES = 'smoke explore research stress scenario dynamic'


def completion(shell):
    words = COMMANDS+' '+PROFILES+' --help --version --profile --plain --output-dir --heap-mib --workers --config --dry-run --preset --vms --hosts --population --iterations --replications --seed --time-limit --check --yes --state-limit --output --name --replay --baseline --overwrite'
    if shell == 'bash':
        return '_lattora() { COMPREPLY=( $(compgen -W "'+words+'" -- "${COMP_WORDS[COMP_CWORD]}") ); }\ncomplete -F _lattora lattora'
    if shell == 'zsh':
        return '#compdef lattora\n_lattora() { local -a choices; choices=('+words+'); compadd -- $choices; }\ncompdef _lattora lattora'
    return '\n'.join('complete -c lattora -f -a '+word for word in words.split())


def health(ctx):
    manifest = ctx.manifest()
    provenance = context.jar_provenance(ctx.root/'engine/app.jar')
    if (provenance.get('Implementation-Version') != manifest['version']
            or provenance.get('Git-Revision') != manifest['source_revision']
            or provenance.get('Git-Dirty') != str(manifest['source_dirty']).lower()):
        raise ValueError('Installed engine provenance mismatch')
    if sys.version_info[:3] != (3,14,8): raise ValueError('Bundled Python must be 3.14.8')
    if importlib.metadata.version('textual') != '8.2.8': raise ValueError('Bundled Textual must be 8.2.8')
    child = subprocess.run([str(ctx.java),'-version'],capture_output=True,text=True,timeout=20)
    if child.returncode or '21.0.12.1' not in child.stderr+child.stdout:
        raise ValueError('Bundled Java runtime health check failed')
    print('PASS: Lattora '+manifest['version']+'; Python, terminal UI, engine and Java runtime integrity verified.')


def show_help(command):
    """Help of the commands whose options are read elsewhere, before anything is checked or started."""
    parser = argparse.ArgumentParser(prog='lattora '+command,allow_abbrev=False,description={
        'validate':'Check a finished run again with the independent validators. The run is never changed.',
        'doctor':'Check the installation, Java 21 and the free memory. No experiment is run.',
        'rollback':'Activate the previously installed version. Results and settings are kept.'}[command])
    if command == 'validate':
        parser.add_argument('directory',help='finished experiment, or a run directory in it')
        parser.add_argument('--replay',action='store_true',help='repeat every search of a scenario or dynamic run, whatever its size')
    if command == 'doctor': parser.add_argument('--heap-mib',help='Java heap that must fit in the free memory (default: 1024, minimum: 512)')
    if command != 'rollback': parser.add_argument('--output-dir',help='parent for the new folder with the logs')
    if command == 'validate': parser.add_argument('--plain',action='store_true',help='plain progress; automatic for nonterminal output')
    parser.print_help()


def in_this_folder(arguments, error):
    """The same command, with its results in the current folder. None if they cannot be there either."""
    here = Path.cwd().resolve()
    if not context.writable(here) or error.evidence and here.is_relative_to(error.evidence): return None
    end = arguments.index('--') if '--' in arguments else len(arguments)
    kept = []; skip = False
    for argument in arguments[:end]:
        if not skip and argument != error.option and not argument.startswith(error.option+'='): kept.append(argument)
        skip = not skip and argument == error.option
    launcher = 'lattora' if context.get_context().bundled else str(context.ROOT/'lattora.sh')
    return shlex.join([launcher,*kept,error.option,error.value,*arguments[end:]])


def _main(arguments):
    ctx = context.get_context()
    if arguments and arguments[0] in ('--version','-v','version'):
        if len(arguments) != 1: raise ValueError('Version accepts no additional arguments')
        print('Lattora '+ctx.version); return 0
    if arguments and arguments[0] in ('--help','-h'):
        print(__doc__+'\n\nUsage: lattora [COMMAND]\n\n'+
              '  lattora                       Open the terminal workbench\n'+
              '  lattora run --profile PROFILE  smoke | explore | research | stress | scenario | dynamic\n'+
              '  lattora validate DIRECTORY    Independently validate retained evidence (--replay repeats every search of a large run)\n'+
              '  lattora compare DIRECTORY     Compare a scenario run with proven optimums\n'+
              '  lattora report DIRECTORY      Turn a finished scenario or dynamic run into tables, charts and a report\n'+
              '  lattora inventory             Turn your own VM and host CSV files into a scenario\n'+
              '  lattora doctor                Check runtime, memory and installation\n'+
              '  lattora update [VERSION]      Install a stable release (--check to inspect)\n'+
              '  lattora rollback              Activate the previously installed version\n'+
              '  lattora uninstall [--yes]     Remove app; retain results and settings\n'+
              '  lattora completion SHELL      bash | zsh | fish\n'+
              '  lattora --version             Print version\n\n'+
              'Use lattora run --help for experiment options. Updates are manual.\n'+
              'Engine: CloudSim Plus 8.5.7. Simulated experiments; no real datacenter saving is claimed.')
        return 0
    if arguments and arguments[0] in ('validate','doctor','rollback') and {'--help','-h'} & set(arguments[1:]):
        show_help(arguments[0]); return 0
    if arguments and arguments[0] == 'completion':
        parser = argparse.ArgumentParser(prog='lattora completion',allow_abbrev=False)
        parser.add_argument('shell',choices=('bash','zsh','fish'))
        options = parser.parse_args(arguments[1:]); print(completion(options.shell)); return 0
    if arguments and arguments[0] == 'update':
        parser = argparse.ArgumentParser(prog='lattora update',allow_abbrev=False)
        parser.add_argument('version',nargs='?'); parser.add_argument('--check',action='store_true')
        options = parser.parse_args(arguments[1:]); install.update(options.version,check=options.check); return 0
    if arguments and arguments[0] == 'rollback':
        if len(arguments) != 1: raise ValueError('Rollback accepts no additional arguments')
        print('Activated Lattora '+install.rollback()); return 0
    if arguments and arguments[0] == 'uninstall':
        parser = argparse.ArgumentParser(prog='lattora uninstall',allow_abbrev=False)
        parser.add_argument('--yes',action='store_true'); options = parser.parse_args(arguments[1:])
        if not options.yes:
            if not sys.stdin.isatty(): raise ValueError('Use --yes for noninteractive uninstall; experiments and settings are retained.')
            if input('Remove Lattora? Results and settings will be retained. [y/N] ').strip().lower() not in ('y','yes'): return 0
        install.uninstall(); return 0
    if arguments and arguments[0] == '_install':
        if not ctx.bundled: raise ValueError('Internal installation requires a standalone bundle')
        parser = argparse.ArgumentParser(allow_abbrev=False)
        parser.add_argument('--no-modify-path',action='store_true'); options = parser.parse_args(arguments[1:])
        destination = install.install_staged(ctx.root,modify_path=not options.no_modify_path)
        print('Installed Lattora '+destination.name+' at '+str(destination))
        print('Open a new terminal, or activate now: export PATH="'+str(install.command_path().parent)+':$PATH"')
        return 0
    if arguments and arguments[0] == '_health':
        if len(arguments) != 1 or not ctx.bundled: raise ValueError('Internal health check requires a standalone bundle')
        health(ctx); return 0
    # Help reads nothing that an update could take away.
    with install.session_lock(ctx.root) if ctx.bundled and not {'--help','-h'} & set(arguments) else nullcontext():
        if arguments and arguments[0] == 'doctor':
            ctx.verify()
            print('Lattora '+ctx.version+' ('+('installed' if ctx.bundled else 'source')+')')
            print('Application: '+str(ctx.root)+'\nSettings: '+str(ctx.config)+'\nResults: '+str(ctx.results)+'\nCache: '+str(ctx.cache))
            if ctx.bundled: health(ctx)
            return cloudsim.main(['--check','--plain',*arguments[1:]])
        if arguments and arguments[0] == 'run':
            if not any(arg == '--profile' or arg.startswith('--profile=') for arg in arguments[1:]) and not {'--help','-h'} & set(arguments[1:]):
                raise ValueError('Select --profile smoke|explore|research|stress|scenario|dynamic; use lattora run --help.')
            return cloudsim.main(arguments[1:])
        if arguments and arguments[0] == 'compare':
            return placement_comparison.main(arguments[1:],default_output=ctx.results if ctx.bundled else None)
        if arguments and arguments[0] == 'report': return run_report.main(arguments[1:])
        if arguments and arguments[0] == 'inventory': return scenario_inventory.main(arguments[1:])
        if arguments and arguments[0] == 'validate': return cloudsim.main(['--validate',*arguments[1:]])
        if arguments and not arguments[0].startswith('-'): raise ValueError('Unknown command: '+arguments[0])
        return cloudsim.main(arguments)


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    try: return _main(arguments)
    except context.ReadOnlyFolder as error:
        print('Lattora: '+cloudsim.shared.sanitize(error),file=sys.stderr)
        command = in_this_folder(arguments,error)
        print('Use: '+command if command else 'Run the command in a folder that can be written'
              +(' and is outside the experiment.' if error.evidence else '.'),file=sys.stderr)
        return 1
    except (OSError,ValueError,KeyError,tarfile.TarError,subprocess.SubprocessError) as error:
        print('Lattora: '+cloudsim.shared.sanitize(error),file=sys.stderr); return 1
    except KeyboardInterrupt:
        print('Lattora: interrupted; the active installation and retained results are preserved.',file=sys.stderr); return 130


if __name__ == '__main__': sys.exit(main())
