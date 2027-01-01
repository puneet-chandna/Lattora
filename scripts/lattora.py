#!/usr/bin/env python3
"""Lattora: reproducible VM placement experiments, in your terminal."""
import argparse
from contextlib import nullcontext, redirect_stdout
import importlib.metadata
import io
import os
from pathlib import Path
import shlex
import subprocess
import sys

import cloudsim
import lattora_agent as agent
import lattora_commands as commands
import lattora_context as context
import lattora_install as install
import lattora_json
from lattora_json import asked
import lattora_screen as screen
import lattora_terminal as terminal
import placement_comparison
import research_runner as shared
import run_report

COMMANDS = 'run start wait logs cancel results status explain presets config validate placement compare report inventory agent doctor update rollback uninstall completion'
WITHOUT_SKILL = ('--version','-v','version','completion','update','rollback','uninstall','_install','_health','_skill','_start')
PROFILES = 'smoke explore research stress scenario dynamic tuning'


def completion(shell):
    words = COMMANDS+' '+PROFILES+' --help --version --profile --plain --json --output-dir --heap-mib --workers --config --dry-run --preset --vms --hosts --population --populations --iterations --replications --seed --time-limit --check --yes --state-limit --output --name --replay --baseline --overwrite --timeout --lines --part --set --host --vm --trace --placement --replace --algorithm --replication schema new'
    if shell == 'bash':
        return '_lattora() { COMPREPLY=( $(compgen -W "'+words+'" -- "${COMP_WORDS[COMP_CWORD]}") ); }\ncomplete -F _lattora lattora'
    if shell == 'zsh':
        return '#compdef lattora\n_lattora() { local -a choices; choices=('+words+'); compadd -- $choices; }\ncompdef _lattora lattora'
    return '\n'.join('complete -c lattora -f -a '+word for word in words.split())


@context.error_code('INSTALL_DAMAGED')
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
        'start':'Start an experiment that goes on after this command and its terminal have ended. The answer comes as soon as the run works. '
                'It takes the options of "lattora run"; see lattora run --help. Then use lattora wait, status, logs and cancel.',
        'validate':'Check a finished run again with the independent validators. The run is never changed.',
        'doctor':'Check the installation, Java 21 and the free memory. No experiment is run.',
        'rollback':'Activate the previously installed version. Results and settings are kept.'}[command])
    if command == 'validate':
        parser.add_argument('directory',help='finished experiment: '+commands.NAMES+'; or a run directory in it')
        parser.add_argument('--replay',action='store_true',help='repeat every search of a scenario, dynamic or tuning run, whatever its size')
    if command == 'start':
        parser.add_argument('--profile',required=True,choices=PROFILES.split())
        parser.add_argument('--yes',action='store_true',help='start a big run (research, 10,000 or more VMs, much disk, or long tuning) that the user agreed to')
    if command == 'doctor': parser.add_argument('--heap-mib',help='Java heap that must fit in the free memory (default: 1024, minimum: 512)')
    if command != 'rollback': parser.add_argument('--output-dir',help='parent for the new folder with the logs')
    if command != 'rollback': parser.add_argument('--json',action='store_true',help=commands.JSON_HELP)
    if command == 'validate': parser.add_argument('--plain',action='store_true',help='plain progress; automatic for nonterminal output')
    parser.print_help()


def active(ctx):
    return ctx.bundled and (install.install_root()/'current').resolve() == ctx.root


def asks_help(arguments):
    return bool({'--help','-h'} & set(arguments[:arguments.index('--') if '--' in arguments else None]))


def refresh_skill(ctx, arguments):
    """An older version installs an update without knowing about the skill, so the first command of the active version writes it."""
    own = arguments[:1] == ['agent'] and {'install','remove'} & set(arguments)
    if active(ctx) and not own and not (arguments and arguments[0] in WITHOUT_SKILL):
        for line in agent.refresh(ctx,lambda: active(ctx)): print(cloudsim.shared.sanitize(line),file=sys.stderr)


def _main(arguments, as_json):
    ctx = context.get_context()
    wants_help = asks_help(arguments)
    if as_json and not wants_help:
        if arguments[0].startswith('-'): arguments = ['run',*arguments]
        if arguments[0] not in commands.WITH_JSON:
            known = arguments[0] in COMMANDS.split()
            raise lattora_json.Failure('NOT_SUPPORTED' if known else 'USAGE',
                                       f'"lattora {arguments[0]}" has no JSON output.' if known else 'Unknown command: '+arguments[0],
                                       fix='Run it without --json.' if known else 'Run "lattora agent" for all commands.')
    if arguments and arguments[0] in ('--version','-v','version'):
        if len(arguments) != 1: raise ValueError('Version accepts no additional arguments')
        print('Lattora '+ctx.version); return 0
    if arguments and arguments[0] in ('--help','-h'):
        print(__doc__+'\n\nAI agents: run "lattora agent" first.\n\nUsage: lattora [COMMAND]\n\n'+
              '\n'.join(f'  {name:<31} {does}' for name,does,_ in commands.COMMANDS)+'\n\n'+
              'Use lattora run --help for experiment options. Updates are manual.\n'+
              'Commands about runs accept --json for one JSON object (beta: fields may still change).\n'+
              'Engine: CloudSim Plus 8.5.7. Simulated experiments; no real datacenter saving is claimed.')
        return 0
    if arguments and arguments[0] in ('start','validate','doctor','rollback') and {'--help','-h'} & set(arguments[1:]):
        show_help(arguments[0]); return 0
    if arguments and arguments[0] == 'completion':
        parser = argparse.ArgumentParser(prog='lattora completion',allow_abbrev=False)
        parser.add_argument('shell',choices=('bash','zsh','fish'))
        options = asked(parser.parse_args,arguments[1:]); print(completion(options.shell)); return 0
    if arguments and arguments[0] == 'update':
        parser = argparse.ArgumentParser(prog='lattora update',allow_abbrev=False)
        parser.add_argument('version',nargs='?'); parser.add_argument('--check',action='store_true')
        options = asked(parser.parse_args,arguments[1:])
        again = shlex.join(['lattora','update',*([options.version] if options.version else [])])
        with screen.show('check' if options.check else 'update',install.active_version,retry=again+(' --check' if options.check else '')) as steps, working(ctx,not options.check):
            install.update(options.version,check=options.check,steps=steps)
            if options.check: steps.then('Update with:',again)
            else:
                install.follow_version(say=steps.note); install.remove_old_versions(say=steps.note)
                steps.then('Go back with:','lattora rollback')
        return steps.code
    if arguments and arguments[0] == 'rollback':
        if len(arguments) != 1: raise ValueError('Rollback accepts no additional arguments')
        with screen.show('rollback',install.active_version,retry='lattora rollback') as steps, working(ctx,True):
            steps.say('Activated Lattora '+install.rollback(steps=steps)); install.follow_version(say=steps.note)
            steps.then('Go back with:','lattora rollback')
        return steps.code
    if arguments and arguments[0] == 'uninstall':
        parser = argparse.ArgumentParser(prog='lattora uninstall',allow_abbrev=False)
        parser.add_argument('--yes',action='store_true'); options = asked(parser.parse_args,arguments[1:])
        if not options.yes:
            if not sys.stdin.isatty(): raise ValueError('Use --yes for noninteractive uninstall; experiments and settings are retained.')
            if input('Remove Lattora? Results and settings will be retained. [y/N] ').strip().lower() not in ('y','yes'): return 0
        install.uninstall(); return 0
    if arguments and arguments[0] == '_install':
        if not ctx.bundled: raise ValueError('Internal installation requires a standalone bundle')
        parser = argparse.ArgumentParser(allow_abbrev=False)
        parser.add_argument('--no-modify-path',action='store_true'); options = asked(parser.parse_args,arguments[1:])
        folder = str(install.command_path().parent); path = 'export PATH="'+folder+':$PATH"'
        with screen.show('install',install.active_version,retry='the same installer',new=ctx.version) as steps:
            destination, config = install.install_staged(ctx.root,modify_path=not options.no_modify_path,steps=steps)
            steps.say('Installed Lattora '+destination.name+' at '+str(destination))
            steps.say(('Open a new terminal, or activate now: ' if config else 'Activate now: ')+path)
            install.follow_version(say=steps.note); install.remove_old_versions(say=steps.note)
            if folder not in os.environ.get('PATH','').split(os.pathsep):
                steps.then('First open a new terminal, or run:' if config else 'First run:',path)
            steps.then('Start with:','lattora')
        return steps.code
    if arguments and arguments[0] == '_health':
        if len(arguments) != 1 or not ctx.bundled: raise ValueError('Internal health check requires a standalone bundle')
        health(ctx); return 0
    if arguments == ['_skill']:
        for line in agent.after_install(ctx,lambda: active(ctx)) if ctx.bundled else (): print(cloudsim.shared.sanitize(line))
        return 0
    # Help reads nothing that an update could take away.
    with nullcontext() if wants_help else working(ctx):
        if arguments and arguments[0] == 'doctor':
            checks = ['--check','--plain',*arguments[1:]]; checked = None if as_json else asked(cloudsim.parse_args,checks)       # Before it says anything.
            with redirect_stdout(sys.stderr) if as_json else nullcontext():
                ctx.verify()
                print('Lattora '+ctx.version+' ('+('installed' if ctx.bundled else 'source')+')')
                for name, path in (('Application',ctx.root),('Settings',ctx.config),('Results',ctx.results),('Cache',ctx.cache)): print(name+': '+cloudsim.shared.sanitize(path))
                if ctx.bundled: health(ctx)
        if arguments and arguments[0] == '_start': return commands.background(*arguments[1:])
        if arguments and (arguments[0] in commands.READERS or as_json and not wants_help):
            return commands.main(arguments[0],arguments[1:],as_json)
        if arguments and arguments[0] == 'doctor':
            return cloudsim.main(checks,checked)
        if arguments and arguments[0] == 'run':
            if not any(arg == '--profile' or arg.startswith('--profile=') for arg in arguments[1:]) and not {'--help','-h'} & set(arguments[1:]):
                if wrong := next((word for word in (arg.partition('=')[0] for arg in arguments[1:]) if word[0:1] == '-' and lattora_json.did_you_mean(word,['--profile'])[0]),None):
                    raise lattora_json.Failure('USAGE',f'"lattora run" has no option {wrong}.',fix='Did you mean --profile? Run "lattora run --help" for all options.',exit=1)
                raise ValueError('Select --profile smoke|explore|research|stress|scenario|dynamic|tuning; use lattora run --help.')
            return engine(arguments[1:])
        if arguments and arguments[0] == 'compare':
            options = asked(placement_comparison.parse_args,arguments[1:])
            if planners := commands.planners(options,arguments[1:]): return lattora_json.show(planners,False)
            return placement_comparison.main(options=options,default_output=ctx.results if ctx.bundled else None)
        if arguments and arguments[0] == 'report':
            options = asked(run_report.parse_args,arguments[1:]); options.directory = commands.named(options.directory)
            return run_report.main(options=options)
        if arguments and arguments[0] == 'validate':
            if not arguments[1:]: raise lattora_json.Failure('USAGE','"lattora validate" needs the run that shall be checked again.',fix='For example: lattora validate latest')
            given = ['--validate',*arguments[1:]]; options = asked(cloudsim.parse_args,given)
            run = commands.named(context.given_run(given[1]),*commands.where(options)[1:])
            if run.is_dir() and run.resolve() != options.validate.resolve(): given[1] = str(run)
            return engine(given)
        if arguments and not arguments[0].startswith('-'):
            raise lattora_json.Failure('USAGE','Unknown command: '+arguments[0],fix=(lattora_json.did_you_mean(arguments[0],COMMANDS.split())[1]+' Run "lattora --help" for all commands.').strip(),exit=1)
        return engine(arguments)


def engine(arguments):
    """The commands whose options `cloudsim` reads."""
    return cloudsim.main(arguments,asked(cloudsim.parse_args,arguments))


def working(ctx, changing=False):
    """While this lasts, no other command removes the version that this one runs from."""
    return install.session_lock(ctx.root,changing=changing) if ctx.bundled else nullcontext()


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    options = arguments[:arguments.index('--') if '--' in arguments else None]
    as_json = any(argument.split('=')[0] == '--json' for argument in options)
    if arguments and arguments[0] not in ('update','rollback','_install'): terminal.keep()       # These have their own way, and the app does it later.
    shared.last_run = stop = None
    try: code = ended(arguments,options,as_json)
    except SystemExit as end: code, stop = end.code, end            # --help, or a wrong option.
    finally: error = terminal.settle()
    if error: code = unread(error,code)
    if stop:
        stop.code = code
        raise stop
    return code


def unread(error, code):
    """The exit code of a command whose answer did not arrive: see lattora_terminal for the rule."""
    run = shared.last_run
    if run or not isinstance(error,BrokenPipeError):        # "lattora results | head" is no reason for words.
        print(f'Lattora: the answer could not be written ({shared.sanitize(error)}).'+(f' The run is in {shared.sanitize(run)}' if run else ''),file=sys.stderr)
    return code if run else code or 1


def ended(arguments, options, as_json):
    if not as_json: return answer(arguments,options,False)
    with lattora_json.one_answer():
        try: return answer(arguments,options,True)
        except KeyboardInterrupt as error: return lattora_json.show_failure(error,arguments,True)  # Also while an error is described.


def json_help(arguments):
    text = io.StringIO()
    with redirect_stdout(text):
        try: lattora_json.parsed(lambda given: _main(given,True),arguments)
        except SystemExit: pass
    return lattora_json.show(lattora_json.Answer('help',{'text':text.getvalue()}),True)


def answer(arguments, options, as_json):
    try:
        if as_json and '--json' not in options: raise lattora_json.Failure('USAGE','--json has no value.',fix='Write only --json.')
        refresh_skill(context.get_context(),arguments)
        return json_help(arguments) if as_json and asks_help(arguments) else _main(arguments,as_json)
    except Exception as error:
        error = commands.blamed(error,arguments)
        if as_json or isinstance(error,lattora_json.Failure):
            return lattora_json.show_failure(error,arguments,as_json)
        if not isinstance(error,screen.EXPECTED): raise
        print('Lattora: '+cloudsim.shared.sanitize(error),file=sys.stderr)
        if isinstance(error,context.ReadOnlyFolder):
            better = error.command(arguments)
            print('Use: '+better if better else error.advice(),file=sys.stderr)
        elif isinstance(error,OSError) and error.errno in context.DISK_FULL:
            unchecked = ', so the result is not checked' if arguments and arguments[0]=='validate' else ''
            print(f'DISK_LOW: the disk is full{unchecked}. Free some space, or use --output-dir on another disk.',file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        if as_json: raise
        print('Lattora: interrupted; the active installation and retained results are preserved.',file=sys.stderr); return 130


if __name__ == '__main__': sys.exit(main())
