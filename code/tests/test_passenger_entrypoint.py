"""Passenger must select the venv even when both executables resolve identically."""
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ENTRYPOINT = Path(__file__).resolve().parents[2] / 'passenger_wsgi.py'


class Reexecuted(Exception):
    pass


class PassengerEntrypointTests(unittest.TestCase):
    def run_entrypoint(self, home, prefix):
        self.enterContext(patch('pathlib.Path.home', return_value=home))
        self.enterContext(patch.object(sys, 'prefix', str(prefix)))
        self.enterContext(patch.object(sys, 'path', list(sys.path)))
        self.enterContext(patch.object(sys, 'argv', ['wsgi-loader.py', 'argument']))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.dict(sys.modules, {'wsgi': SimpleNamespace(application=object())}))
        return runpy.run_path(str(ENTRYPOINT))

    def test_system_python_switches_to_symlinked_venv(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            executable = home / 'poker-trainer-venv' / 'bin' / 'python'
            executable.parent.mkdir(parents=True)
            executable.symlink_to(sys.executable)
            self.assertEqual(executable.resolve(), Path(sys.executable).resolve())
            with patch('os.execl', side_effect=Reexecuted) as execute:
                with self.assertRaises(Reexecuted):
                    self.run_entrypoint(home, home / 'system-python')
            execute.assert_called_once_with(str(executable), str(executable), str(ENTRYPOINT), 'argument')

    def test_active_venv_does_not_exec_again(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            executable = home / 'poker-trainer-venv' / 'bin' / 'python'
            executable.parent.mkdir(parents=True)
            executable.symlink_to(sys.executable)
            with patch('os.execl') as execute:
                result = self.run_entrypoint(home, executable.parent.parent)
            execute.assert_not_called()
            self.assertIn('application', result)

    def test_missing_venv_uses_configured_interpreter(self):
        with tempfile.TemporaryDirectory() as directory, patch('os.execl') as execute:
            self.run_entrypoint(Path(directory), Path(sys.prefix))
            execute.assert_not_called()


if __name__ == '__main__': unittest.main()
