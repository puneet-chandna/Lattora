"""How VMs share the CPU of a host in a scenario: `overcommit.cpu` and `workload.utilization`.

Overcommit: the host has promised more cores than it has. That works because every VM uses only a part of its CPU, here always
the same part. Overload: the VMs really use more CPU than the host has. Lattora never simulates that.

Both numbers are whole percent and every limit is a whole number, so both languages always get the same one. The engine has its own code
for the same rules (CpuSharing and ScenarioSpec.Inputs). `cpu` is the entry in the inputs of a run, or None without overcommit
and with full CPU use.
"""
from decimal import Decimal
from fractions import Fraction
import math

MAX_OVERCOMMIT = 16
# How many times its CPU the VMs of the user's own placement may need from one host, if the user allows an overload at all.
MAX_OVERLOAD = 4
# Only multiples of this speed keep the simulated times exact, because the simulator advances in 0.125 s steps.
SPEED_STEP = 8
# Above this ratio, real VMs often wait for a core.
USUAL_OVERCOMMIT = 4


def percent(value, low, high):
    """A number of a configuration with at most two decimals as whole percent, or None if it is anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)) or isinstance(value, float) and not math.isfinite(value):
        return None
    exact = Decimal(str(value))
    if not Decimal(low).scaleb(-2) <= exact <= Decimal(high).scaleb(-2):      # First, because a tiny number can have a huge exponent.
        return None
    found = Fraction(exact) * 100
    return int(found) if found.denominator == 1 else None


def of(overcommit, utilization):
    """The entry in the inputs. The values 1 and 1.0 give the same scenario as no values."""
    return None if overcommit == utilization == 100 else {'overcommitPercent': overcommit, 'utilizationPercent': utilization}


def text(percent):
    """150 percent as 1.5 and 200 as 2, the way people write it."""
    whole, part = divmod(percent, 100)
    return f'{whole}.{part:02}'.rstrip('0').rstrip('.')


def largest(low, high, possible):
    """The largest number up to `high` that is possible, if every smaller one is too. `low` itself is not tried."""
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if possible(middle) else (low, middle - 1)
    return low


def allowed_cores(host, cpu):
    """The cores that a host may give to its VMs together."""
    return host['pes'] * cpu['overcommitPercent'] // 100 if cpu else host['pes']


def needed_speed(mips, cpu):
    """What one core of a VM uses all the time, of the speed that it was promised: rounded up to a step, so it is never too low. The promised speed
    is a multiple of the step, so it is never above that."""
    return -(-mips * cpu['utilizationPercent'] // (100 * SPEED_STEP)) * SPEED_STEP if cpu else mips


def demand(vm, cpu):
    """What a VM takes from its host: cores, MIPS, memory, network and disk."""
    return vm['pes'], vm['pes'] * needed_speed(vm['mipsPerPe'], cpu), vm['ramMiB'], vm['bwMbps'], vm['storageMiB']


def capacity(host, cpu):
    """What a host can give. Only the number of cores can be more than there is."""
    return allowed_cores(host, cpu), host['pes'] * host['mipsPerPe'], host['ramMiB'], host['bwMbps'], host['storageMiB']


def suits(vm, host):
    """Is the host large and fast enough for this VM alone? No VM has more cores than its host, whatever the ratio is."""
    return vm['mipsPerPe'] <= host['mipsPerPe'] and vm['pes'] <= host['pes']


# What people read about it

def ratio(cpu):
    return text(cpu['overcommitPercent'])


def facts(cpu):
    """For answers in JSON. Empty without overcommit and with full CPU use, so that nothing new is there."""
    return {'overcommit_cpu': cpu['overcommitPercent'] / 100, 'utilization_percent': cpu['utilizationPercent']} if cpu else {}


def answer(cpu):
    """The same for an answer that has no other place to say what its numbers assume."""
    return {**facts(cpu), 'cpu_note': sentence(cpu)} if cpu else {}


def load(cpu):
    return f'at the given {cpu["utilizationPercent"]} % CPU load' if cpu else 'at full CPU load'


def sentence(cpu):
    """What the numbers of a run assume. It stands beside them, because it decides if they mean anything for real servers."""
    return ((f'CPU overcommit {ratio(cpu)}:1, so a host may give its VMs up to {ratio(cpu)} times as many cores as it has. ' if cpu['overcommitPercent'] > 100 else '')
            + (f'Every VM uses the given {cpu["utilizationPercent"]} % of its CPU all the time, rounded up to a multiple of {SPEED_STEP} MIPS for each core. '
               if cpu['utilizationPercent'] < 100 else 'Every VM uses 100 % of its CPU all the time. ') + 'Short peaks'
            + (', waiting for a core and the cost of switching are not simulated: real VMs may be slower.' if cpu['overcommitPercent'] > 100 else ' are not simulated.'))


def label(cpu):
    """What was assumed, for a line that has no room for a sentence."""
    return f'{cpu["utilizationPercent"]} % CPU' + (f', overcommit {ratio(cpu)}:1' if cpu['overcommitPercent'] > 100 else ' load')


def brief(cpu):
    """The sentence for a small window. It leaves out what the ratio means, never that real VMs may be slower."""
    if cpu['overcommitPercent'] == 100:
        return f'VMs at {cpu["utilizationPercent"]} % CPU load. Short peaks are not simulated.'
    return f'Overcommit {ratio(cpu)}:1 at {cpu["utilizationPercent"]} % load. Real VMs may be slower: peaks, core waits and switching are not simulated.'


def brief_warnings(cpu):
    """The same warnings as `warnings`, for a small window."""
    short = f'Above {USUAL_OVERCOMMIT}:1, real VMs often wait for a core.', 'At 100 % load, overcommit helps only slower VM cores.'
    return [text for text, found in zip(short, (cpu and cpu['overcommitPercent'] > 100 * USUAL_OVERCOMMIT, cpu and cpu['utilizationPercent'] == 100 < cpu['overcommitPercent'])) if found]


def warnings(cpu):
    if not cpu or cpu['overcommitPercent'] == 100:
        return []
    found = []
    if cpu['overcommitPercent'] > 100 * USUAL_OVERCOMMIT:
        found.append(f'overcommit.cpu is {ratio(cpu)}. Above {USUAL_OVERCOMMIT}, real VMs often wait for a core, and Lattora does not simulate that. Use such a ratio only if you measured it on your servers.')
    if cpu['utilizationPercent'] == 100:
        found.append('workload.utilization is 1, so every VM uses all of its CPU. Then overcommit.cpu helps only VMs whose cores are slower than those of the host. '
                     'Set workload.utilization to the part of the CPU that your VMs really use.')
    return found
