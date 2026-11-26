"""Isolated checks of setup-any-ubuntu-microvm.sh's procfs scanner; all signalling is mocked."""
import contextlib
import io
import os
import pathlib
import re
import signal
import sys
import tempfile
import unittest
from unittest import mock

SOURCE = (pathlib.Path(__file__).resolve().parents[1] / 'setup-any-ubuntu-microvm.sh').read_text(encoding='utf-8')
HELPER = re.search(r"runtime_pids\(\) \{.*?<<'PY'\n(.*?)\nPY", SOURCE, re.S)[1]
# Compile every literal Python heredoc too, without executing any installer code.
for index, block in enumerate(re.findall(r"<<'PY'[^\n]*\n(.*?)\nPY", SOURCE, re.S)):
    compile(block, f'setup-any-ubuntu-microvm.sh-python-{index}', 'exec')


class RuntimeStopChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.real_path = pathlib.Path
        self.directory = self.real_path(self.temp.name)
        self.proc = self.directory / 'proc'
        self.proc.mkdir()
        self.root = str((self.directory / 'coldfusion').resolve())
        self.executables = {}

    def process(self, pid, *, state='S', executable=None, args=None, started='123'):
        folder = self.proc / str(pid)
        folder.mkdir(exist_ok=True)
        fields = [state] + ['0'] * 18 + [started]
        (folder / 'stat').write_text(f'{pid} (java worker) ' + ' '.join(fields))
        (folder / 'cmdline').write_bytes((args or self.root + '/cfusion/runtime').encode() + b'\0')
        self.executables[str(pid)] = executable or self.root + '/jre/bin/java'
        return folder

    def run_helper(self, mode, *, opened=None):
        def path(value):
            return self.proc if value == '/proc' else self.real_path(value)

        def open_fd(pid):
            if opened:
                opened(pid)
            return pid + 1000000

        output = io.StringIO()
        with mock.patch.object(pathlib, 'Path', side_effect=path), \
             mock.patch.object(os, 'readlink', side_effect=lambda p: self.executables[p.parent.name]), \
             mock.patch.object(os, 'pidfd_open', side_effect=open_fd, create=True), \
             mock.patch.object(os, 'close'), \
             mock.patch.object(signal, 'pidfd_send_signal', create=True) as send, \
             mock.patch.object(sys, 'argv', ['runtime_pids', self.root, mode]), \
             contextlib.redirect_stdout(output):
            exec(compile(HELPER, 'runtime_pids', 'exec'), {})
        return output.getvalue(), send.call_args_list

    def test_lists_only_matching_live_installation(self):
        self.process(900001)
        self.process(900002, executable=self.root + '-other/jre/bin/java')
        self.process(900003, args='/different/cfusion/runtime')
        self.process(900004, state='Z')
        output, calls = self.run_helper('list')
        self.assertEqual(output.strip(), '900001')
        self.assertEqual(calls, [])

    def test_term_is_scoped_and_uses_sigterm(self):
        self.process(900001)
        self.process(900002, executable='/other/java')
        output, calls = self.run_helper('term')
        self.assertIn('900001', output)
        self.assertEqual(calls, [mock.call(1900001, signal.SIGTERM)])

    def test_pid_reuse_is_not_signalled(self):
        self.process(900001)
        def replaced(pid):
            self.process(pid, started='999')
        _, calls = self.run_helper('term', opened=replaced)
        self.assertEqual(calls, [])

    def test_changed_executable_is_not_signalled(self):
        self.process(900001)
        def replaced(pid):
            self.executables[str(pid)] = '/unrelated/java'
        _, calls = self.run_helper('term', opened=replaced)
        self.assertEqual(calls, [])

    def test_zombie_is_not_signalled(self):
        self.process(900001, state='Z')
        output, calls = self.run_helper('term')
        self.assertEqual(output, '')
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
