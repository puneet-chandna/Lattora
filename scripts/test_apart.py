"""Keeps the tests apart from what the developer has: the runs and the settings of an installation, those of the checkout, and runs in the folder where the tests were started."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from lattora_context import ExecutionContext

OWN = {name: getattr(ExecutionContext, name).fget for name in ('results', 'config')}


def apart(root, cleanup, **more):
    """From now on a checkout has its runs and settings in `root`, which is also the current folder."""
    cleanup(os.chdir, os.getcwd())
    os.chdir(root)
    for change in (patch.dict(os.environ, {**dict.fromkeys(('XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'), ''), **more}),
                   *(patch.object(ExecutionContext, name, property(lambda ctx, name=name: OWN[name](ctx) if ctx.bundled else root/'checkout'/name)) for name in OWN)):
        change.start()
        cleanup(change.stop)


def setUpModule():
    """For the modules that import it."""
    folder = TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    apart(Path(folder.name).resolve(), unittest.addModuleCleanup)


class ApartTest(unittest.TestCase):
    def test_a_checkout_shows_no_run_of_the_developer(self):
        import lattora_runs as runs
        self.assertEqual([path.is_relative_to(Path.cwd()) for path in runs.folders()], [True])
        self.assertNotIn(Path(__file__).resolve().parents[1], [ExecutionContext().results.parent, Path.cwd()])
