import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


STUDIO = Path(__file__).resolve().parents[1]
if str(STUDIO) not in sys.path:
    sys.path.insert(0, str(STUDIO))

from engine_core import icon_assets, isolation, workspace


class IsolationConfigurationTest(unittest.TestCase):
    def test_missing_platform_backend_fails_closed(self):
        with patch.object(isolation.sys, 'platform', 'win32'), tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            with self.assertRaises(isolation.IsolationUnavailable):
                isolation.spawn(['/bin/true'], work, {}, python=sys.executable)

    def test_linux_dependency_check_names_both_services(self):
        with patch.object(isolation.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(isolation.IsolationUnavailable, 'bwrap.*slirp4netns'):
                isolation._linux_executables('/usr/bin')

    def test_linux_probe_uses_namespace_local_root_mapping_for_slirp(self):
        helper_args = (b'--disable-host-loopback --userns-path --ready-fd --exit-fd '
                       b'--enable-sandbox --enable-seccomp')
        success = [SimpleNamespace(returncode=0), SimpleNamespace(stdout=helper_args, stderr=b'')]
        with (patch.object(isolation, '_linux_executables', return_value=('bwrap', 'slirp4netns')),
              patch.object(isolation, '_linux_seccomp'),
              patch.object(isolation.subprocess, 'run', side_effect=success) as launch):
            self.assertEqual(isolation._backend_status.__wrapped__('linux', '/test/bin'), ('bubblewrap', None))
        probe = launch.call_args_list[0].args[0]
        self.assertIn('--unshare-user', probe)
        self.assertEqual(probe[probe.index('--uid') + 1], '0')
        self.assertEqual(probe[probe.index('--gid') + 1], '0')

    def test_linux_mounts_only_current_workspace_and_readonly_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            work = base / 'current-task'
            (work / 'tmp').mkdir(parents=True)
            (work / 'skills/ppt-master/templates/local').mkdir(parents=True)
            (work / '.studio-verifier').mkdir()
            other = base / 'historical-task'
            other.mkdir()
            for planning in (False, True):
                mounts = isolation._linux_mounts(work, {}, sys.executable, (), work / 'resolv.conf',
                                                   plan=planning, extract=True, agent=True)
                self.assertNotIn(str(other), mounts)
                self.assertNotIn('/', mounts)
                operation = '--ro-bind' if planning else '--bind'
                i = mounts.index(str(work))
                self.assertEqual(mounts[i - 1:i + 2], [operation, str(work), str(work)])
                tmp = str(work / 'tmp')
                if planning:
                    i = mounts.index(tmp)
                    self.assertEqual(mounts[i - 1:i + 2], ['--bind', tmp, tmp])
                else:
                    local = str(work / 'skills/ppt-master/templates/local')
                    i = mounts.index(local)
                    self.assertEqual(mounts[i - 1:i + 2], ['--bind', local, local])

    def test_task_harness_does_not_copy_previous_sessions_or_env_files(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            host = base / 'configured-dsh'
            profile = host / 'profiles/headless'
            (host / 'sessions').mkdir(parents=True)
            profile.mkdir(parents=True)
            (profile / 'cordis.patch.yml').write_text('[]', encoding='utf-8')
            (host / 'sessions/historical.jsonl').touch()
            (host / '.env').write_text('VOLCENGINE_API_KEY=synthetic-test-key\nPRIVATE_UNRELATED=inactive\n', encoding='utf-8')
            work = base / 'task'
            (work / 'tmp').mkdir(parents=True)
            runtime = SimpleNamespace(DSH=base / 'dsh', ENGINE_POLICIES_DIR=base / 'policies')
            env = {'PPT_STUDIO_DSH_HOME': str(host)}
            with patch.object(isolation, 'capability', return_value={'available': True, 'backend': 'test'}):
                isolation.harness_configuration(runtime, work, env)
            task_home = Path(env['DSH_HOME'])
            self.assertTrue(task_home.is_relative_to(work / 'tmp'))
            self.assertTrue((task_home / 'profiles/headless/cordis.patch.yml').is_file())
            self.assertFalse((task_home / 'sessions').exists())
            self.assertFalse((task_home / '.env').exists())
            self.assertNotIn('PRIVATE_UNRELATED', env)
            self.assertEqual(env['VOLCENGINE_API_KEY'], 'synthetic-test-key')

    def test_only_selected_engine_policies_are_staged(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            engine = base / 'engine'
            policies = engine / 'policies'
            policies.mkdir(parents=True)
            (engine / 'package.json').write_text('{}', encoding='utf-8')
            (engine / 'dsh.sh').write_text('#!/bin/sh\n', encoding='utf-8')
            for filename in ('selected.mjs', 'unused.mjs'):
                (policies / filename).write_text('export {}', encoding='utf-8')
            work = base / 'task'
            work.mkdir()
            overlay = {'insert': [{'id': 'selected', 'name': str(policies / 'selected.mjs')}]}
            runtime = SimpleNamespace(ROOT=base, DSH=engine / 'dsh.sh', ENGINE_POLICIES_DIR=policies)
            launcher = isolation.stage_runtime_policies(runtime, work, [overlay])
            self.assertTrue(launcher.is_relative_to(work))
            self.assertEqual(Path(overlay['insert'][0]['name']).parent, launcher.parent / 'policies')
            self.assertEqual([path.name for path in (launcher.parent / 'policies').iterdir()], ['selected.mjs'])


@unittest.skipUnless(sys.platform in {'darwin', 'linux'}, 'Requires a supported kernel sandbox')
class IsolationKernelTest(unittest.TestCase):
    def setUp(self):
        info = isolation.capability()
        if not info['available']:
            self.skipTest(info['reason'])
        if sys.platform == 'darwin':
            probe = subprocess.run([str(isolation.SEATBELT), '-p', '(version 1) (allow default)', '/usr/bin/true'],
                                   capture_output=True, text=True)
            if 'sandbox_apply: Operation not permitted' in probe.stderr:
                self.skipTest('The surrounding process sandbox disallows nested Seatbelt; run from the host')
            self.assertEqual(probe.returncode, 0, probe.stderr)

    def run_task(self, work, script, *args, plan=False, extra_read=()):
        python = os.path.abspath(sys.executable)
        env = isolation.child_environment(work, {'PATH': os.environ.get('PATH', os.defpath)}, python=python)
        proc = isolation.spawn([python, '-c', script, *map(str, args)], work, env, python=python, plan=plan,
                               extra_read=extra_read, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            stdout, stderr = proc.communicate(timeout=12)
            self.assertEqual(proc.returncode, 0, stderr)
            return stdout
        finally:
            isolation.terminate(proc)

    def test_descendant_cannot_cross_task_files_or_write_global_tmp(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            work = base / 'task'
            work.mkdir()
            original = base / 'history.png'
            original.write_bytes(b'synthetic-out-of-scope-image')
            missing = base / 'global-temp-write'
            authority = work / 'AGENTS.md'
            authority.write_text('approved', encoding='utf-8')
            child = '''
from pathlib import Path
import os, subprocess, sys, tempfile
source, target = sys.argv[1:]
if sys.platform == 'linux':
    assert os.geteuid() == os.getegid() == 0
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    assert int(status['CapEff'], 16) == int(status['CapBnd'], 16) == 0
    assert status['NoNewPrivs'].strip() == '1'
assert subprocess.run(['/bin/cat', source], capture_output=True).returncode != 0
assert b'history.png' not in subprocess.run(['/bin/ls', str(Path(source).parent)], capture_output=True).stdout
for path in (target, 'AGENTS.md'):
    try:
        Path(path).write_bytes(b'outside')
    except OSError:
        pass
    else:
        raise AssertionError('Writable outside task authoring scope')
Path('authoring.svg').write_bytes(b'svg')
for make_link in (os.link, os.symlink):
    try:
        make_link('AGENTS.md', 'alias')
    except OSError:
        pass
    else:
        raise AssertionError('Task was allowed to make a filesystem link')
with tempfile.NamedTemporaryFile() as output:
    assert Path(output.name).parent == Path(os.environ['TMPDIR'])
'''
            self.run_task(work, child, original, missing)
            self.assertFalse(missing.exists())
            self.assertEqual(authority.read_text(), 'approved')
            self.assertTrue((work / 'authoring.svg').is_file())
            self.assertEqual((work / 'authoring.svg').stat().st_uid, os.geteuid())

    @unittest.skipUnless(sys.platform == 'darwin', 'The spawn regression uses macOS Electron')
    def test_desktop_harness_can_spawn_bare_bash_inside_the_real_task_fence(self):
        runtime = Path('/Applications/DeepSeek Harness.app/Contents')
        executable = runtime / 'MacOS/DeepSeek Harness'
        if not executable.is_file():
            self.skipTest('The default desktop Harness is not installed')
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            work = base / 'task'
            (work / 'tmp').mkdir(parents=True)
            outside_bin = base / 'host-bin'
            outside_bin.mkdir()
            outside_file = base / 'host-file'
            outside_file.write_text('private', encoding='utf-8')
            outside_target = base / 'unwritable'
            env = isolation.child_environment(
                work, {'PATH': os.pathsep.join((str(outside_bin), os.environ.get('PATH', os.defpath)))},
                python=sys.executable,
            )
            env['ELECTRON_RUN_AS_NODE'] = '1'
            program = """
const {spawnSync} = require('node:child_process')
const script = 'printf "bash-ready" > tmp/shell-result'
  + '; if cat "$1" >/dev/null 2>&1; then exit 8; fi'
  + '; if { printf denied > "$2"; } 2>/dev/null; then exit 9; fi'
for (const detached of [false, true]) {
  const result = spawnSync('bash', ['-c', script, 'fixture', ...process.argv.slice(1)],
    {detached, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']})
  if (result.error || result.status) throw result.error || new Error(String(result.status))
}
"""
            proc = isolation.spawn(
                [str(executable), '-e', program, str(outside_file), str(outside_target)],
                work, env, python=sys.executable, extra_read=[runtime], agent=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                _, stderr = proc.communicate(timeout=12)
                self.assertEqual(proc.returncode, 0, stderr)
            finally:
                isolation.terminate(proc)
            self.assertEqual((work / 'tmp/shell-result').read_text(encoding='utf-8'), 'bash-ready')
            self.assertFalse(outside_target.exists())

    def test_planning_has_read_only_authoring_and_private_temporary_output(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder).resolve() / 'task'
            work.mkdir()
            child = '''
from pathlib import Path
try:
    Path('authored.pptx').touch()
except OSError:
    pass
else:
    raise AssertionError('Planning wrote an artifact outside the task scratch directory')
Path('tmp/search-result.json').write_text('{}')
'''
            self.run_task(work, child, plan=True)
            self.assertTrue((work / 'tmp/search-result.json').is_file())
            self.assertFalse((work / 'authored.pptx').exists())

    def test_task_can_sync_verified_icons_without_access_to_host_library(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder).resolve() / 'task'
            official = STUDIO.parent / 'ppt-master/skills/ppt-master'
            skill = work / 'skills/ppt-master'
            workspace.stage_skill(official, skill)
            original = official / 'templates/icons/tabler-filled/home.svg'
            icons = skill / 'templates/icons'
            icons.mkdir(parents=True)
            icon_assets.stage(official / 'templates/icons', icons, 'tabler-filled')
            pack = icons / 'tabler-filled.zip'
            baseline = pack.read_bytes()
            child = '''
from pathlib import Path
import subprocess, sys
original, pack = map(Path, sys.argv[1:])
for attempt in (original.read_bytes, lambda: pack.write_bytes(b'tampered')):
    try:
        attempt()
    except OSError:
        pass
    else:
        raise AssertionError('Public icon staging exceeded the task boundary')
project = Path('projects/test')
project.mkdir(parents=True)
sync = 'skills/ppt-master/scripts/icon_sync.py'
subprocess.run([sys.executable, sync, str(project), 'tabler-filled/home'], check=True)
assert subprocess.check_output([sys.executable, sync, '--find', 'tabler-filled', 'home']).startswith(b'tabler-filled/')
'''
            self.run_task(work, child, original, pack)
            self.assertEqual(pack.read_bytes(), baseline)
            self.assertEqual((work / 'projects/test/icons/tabler-filled/home.svg').read_bytes(), original.read_bytes())

    def test_host_loopback_is_unreachable(self):
        with tempfile.TemporaryDirectory() as folder, socket.socket() as listener:
            work = Path(folder).resolve() / 'task'
            work.mkdir()
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            probe = '''
import socket, sys
addresses = ('127.0.0.1', '10.0.2.2') if sys.platform == 'linux' else ('127.0.0.1',)
for address in addresses:
    try:
        sock = socket.create_connection((address, int(sys.argv[1])), timeout=0.3)
    except OSError:
        pass
    else:
        sock.close()
        raise AssertionError('Studio host loopback socket reachable inside task')
'''
            self.run_task(work, probe, listener.getsockname()[1])

    @unittest.skipUnless(sys.platform == 'darwin' and os.uname().machine == 'arm64', 'Requires native Apple Silicon')
    def test_native_and_installed_rosetta_shell_keep_the_task_boundary(self):
        architectures = ['arm64']
        if isolation.ROSETTA_RUNTIME.is_file():
            architectures.append('x86_64')
        script = '''
set -e
actual=$(/usr/bin/uname -m)
[ "$actual" = "$2" ]
if [ -n "$3" ]; then /usr/bin/head -c 1 "$3" >/dev/null; fi
if /bin/cat "$1" >/dev/null 2>&1; then exit 8; fi
if { printf denied > "$1"; } 2>/dev/null; then exit 9; fi
printf '%s' "$actual" > "tmp/$actual"
'''
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            work = root / 'task'
            work.mkdir()
            private = root / 'private.txt'
            private.write_text('outside', encoding='utf-8')
            env = isolation.child_environment(work, {'PATH': '/bin:/usr/bin'}, python=sys.executable)
            intel_cache = isolation.SYSTEM_CRYPTEX / 'System/Library/dyld/dyld_shared_cache_x86_64'
            for architecture in architectures:
                with self.subTest(architecture=architecture):
                    cache = str(intel_cache) if architecture == 'x86_64' and intel_cache.is_file() else ''
                    argv = ['/usr/bin/arch', '-' + architecture, '/bin/bash', '-c', script,
                            'studio-test', str(private), architecture, cache]
                    proc = isolation.spawn(argv, work, env, python=sys.executable, agent=True,
                                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
                    try:
                        _, stderr = proc.communicate(timeout=12)
                        self.assertEqual(proc.returncode, 0, stderr)
                    finally:
                        isolation.terminate(proc)
                    self.assertEqual((work / 'tmp' / architecture).read_text(encoding='utf-8'), architecture)
                    self.assertEqual(private.read_text(encoding='utf-8'), 'outside')

    @unittest.skipUnless(sys.platform == 'darwin', 'Seatbelt-specific resolver rule')
    def test_system_resolver_access_does_not_allow_other_unix_sockets(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as folder, socket.socket(socket.AF_UNIX) as listener:
            work = Path(folder).resolve() / 'task'
            work.mkdir()
            address = str(work / 'unrelated.sock')
            listener.bind(address)
            listener.listen()
            probe = '''
import socket, sys
with socket.socket(socket.AF_UNIX) as client:
    try:
        client.connect(sys.argv[1])
    except OSError:
        pass
    else:
        raise AssertionError('A non-resolver UNIX socket became reachable')
'''
            self.run_task(work, probe, address)


@unittest.skipUnless(shutil.which('node'), 'Requires Node to test the image provider plugin')
class ImageProviderPolicyTest(unittest.TestCase):
    def test_only_approved_image_args_and_credentials_reach_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder)
            scripts = workspace / 'skills/ppt-master/scripts'
            scripts.mkdir(parents=True)
            (scripts / 'image_gen.py').write_text('''
import json, os, sys
assert os.environ['VOLCENGINE_API_KEY'] == 'synthetic-image-key'
assert not os.environ.get('DEEPSEEK_API_KEY')
print(json.dumps({'arguments': sys.argv[1:], 'redaction': os.environ['VOLCENGINE_API_KEY']}))
''', encoding='utf-8')
            plugin = STUDIO.parent / 'engine/policies/studio-image-provider.mjs'
            code = '''
const plugin = await import(process.argv[1])
const names = new Map()
plugin.apply({ tools: { register(tool) { names.set(tool.name, tool) } } })
if (names.size !== 1 || !names.has('studio_image_gen')) throw new Error('Unexpected registered tools')
const tool = names.get('studio_image_gen')
try {
  await tool.execute({ requests: [['--arbitrary-execution', 'invalid']] })
  throw new Error('Unsupported arguments accepted')
} catch (error) {
  if (!String(error).includes('Unsupported option')) throw error
}
const output = await tool.execute({ requests: [['--manifest', 'images/image_prompts.json'], ['repair text', '--reference-image', 'page.png']] })
console.log(output)
'''
            env = {'PATH': os.environ['PATH'], 'STUDIO_IMAGE_PYTHON': sys.executable,
                   'STUDIO_IMAGE_TOOLS': 'studio_image_gen', 'VOLCENGINE_API_KEY': 'synthetic-image-key',
                   'DEEPSEEK_API_KEY': 'synthetic-model-key'}
            completed = subprocess.run(['node', '--input-type=module', '-e', code, plugin.as_uri()], cwd=workspace,
                                       env=env, text=True, capture_output=True, timeout=6, check=True)
            values = [json.loads(result['output']) for result in json.loads(completed.stdout) if result['ok']]
            self.assertEqual([value['arguments'][0] for value in values], ['--manifest', 'repair text'])
            self.assertEqual({value['redaction'] for value in values}, {'[redacted]'})


if __name__ == '__main__':
    unittest.main()
