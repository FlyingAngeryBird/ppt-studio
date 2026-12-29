"""Apply one filesystem boundary to Harness, its descendants and Studio job tools."""

import ctypes
import errno
import fcntl
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import config
from engine_core import task_proxy


SEATBELT = Path("/usr/bin/sandbox-exec")
ROSETTA_RUNTIME = Path("/Library/Apple/usr/libexec/oah/libRosettaRuntime")
SYSTEM_CRYPTEX = Path("/System/Cryptexes/OS")
SYSTEM_DIRS = (
    "/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/lib", "/usr/share", "/System/Library",
    "/Library/Apple/System/Library", "/Library/Fonts", "/private/etc/ssl",
)
SYSTEM_FILES = (
    "/dev/null", "/dev/random", "/dev/urandom", "/dev/zero", "/private/etc/hosts",
    "/private/etc/resolv.conf", "/private/etc/services", "/private/etc/protocols",
    "/private/etc/passwd", "/private/etc/group", "/private/etc/localtime",
    "/private/var/select/sh",
)
SHELL_TOOLS = ("node", "rg", "ffmpeg", "pandoc", "soffice", "libreoffice", "magick", "tesseract")
IMMUTABLE_JOB_PATHS = ("AGENTS.md", "docs", "skills", ".studio-runtime.json", ".studio-inputs", ".studio-verifier")
LINUX_DIRS = ("/bin", "/sbin", "/lib", "/lib64", "/usr/bin", "/usr/sbin", "/usr/lib", "/usr/lib64",
              "/usr/share", "/usr/local/bin", "/usr/local/lib", "/usr/local/share",
              "/etc/ssl", "/etc/fonts", "/etc/pki", "/etc/libreoffice", "/etc/alternatives")
LINUX_FILES = ("/etc/hosts", "/etc/services", "/etc/protocols", "/etc/passwd", "/etc/group", "/etc/localtime",
               "/etc/nsswitch.conf", "/etc/ld.so.cache")
# slirp4netns's mount sandbox requires ID 0 *inside* the mapped user namespace.
# Bubblewrap maps these IDs to the calling user and drops workload capabilities.
LINUX_NAMESPACE_FLAGS = ("--unshare-all", "--unshare-user", "--disable-userns", "--uid", "0", "--gid", "0")
BOOT_TIMEOUT = 20
NS_GET_USERNS = 0xB701  # linux/nsfs.h: owning user namespace for a network namespace


class IsolationUnavailable(OSError):
    """The job cannot be started without the system policy."""


def _path_rule(kind, path):
    return f"({kind} {json.dumps(str(path), ensure_ascii=False)})"


def _append_resource(paths, path, *, directory=False):
    path = Path(path)
    if not path.is_absolute() or not (path.is_dir() if directory else path.is_file()):
        return
    resolved = path.resolve()
    paths.add(("subpath" if directory else "literal", resolved))
    # Seatbelt evaluates every existing native link along the exec path, not
    # only the final inode (for example a venv using uv's version selector).
    while path != resolved:
        link = next((part for part in (*reversed(path.parents), path) if part.is_symlink()), None)
        if link is None:
            break
        paths.add(("literal", link))
        target = link.parent / link.readlink()
        path = Path(os.path.normpath(target / path.relative_to(link)))


def _python_resources(paths, python):
    python = Path(python)
    _append_resource(paths, python)
    for root in {python.parent.parent, python.resolve().parent.parent}:
        if root in {Path("/usr"), Path("/usr/local")}:
            for library in (root / "lib").glob("python3.*"):
                _append_resource(paths, library, directory=True)
            for library in (root / "lib").glob("libpython3*.so*"):
                _append_resource(paths, library)
            continue
        if (root / "pyvenv.cfg").is_file() or (root / "lib").is_dir():
            _append_resource(paths, root / "pyvenv.cfg")
            for name in ("bin", "lib", "lib64"):
                _append_resource(paths, root / name, directory=True)
            config_file = root / "pyvenv.cfg"
            if config_file.is_file():
                for line in config_file.read_text(encoding="utf-8").splitlines():
                    name, _, value = line.partition("=")
                    if name.strip() == "home":
                        library = Path(value.strip()).parent / "lib"
                        _append_resource(paths, library, directory=True)
    framework = next((parent for parent in python.resolve().parents if parent.name == "Python.framework"), None)
    if framework:
        _append_resource(paths, framework, directory=True)


def _append_homebrew_libs(paths, executable):
    resolved = Path(executable).resolve()
    for prefix in (Path("/opt/homebrew"), Path("/usr/local")):
        if resolved.is_relative_to(prefix):
            for subdir in ("lib", "opt", "Cellar"):
                candidate = prefix / subdir
                if candidate.is_dir():
                    _append_resource(paths, candidate, directory=True)
            break


def _runtime_resources(env, python, extra, *, linux=False):
    dirs, files = (LINUX_DIRS, LINUX_FILES) if linux else (SYSTEM_DIRS, SYSTEM_FILES)
    paths = {(kind, Path(item)) for kind, group in (("subpath", dirs), ("literal", files))
             for item in group if Path(item).exists()}
    paths.update((kind, item.resolve()) for kind, item in tuple(paths))
    _python_resources(paths, python)
    if not linux:
        _append_homebrew_libs(paths, python)
    for resource in extra:
        _append_resource(paths, resource, directory=Path(resource).is_dir())
    for binary in SHELL_TOOLS:
        if executable := shutil.which(binary, path=env.get("PATH", os.defpath)):
            executable = Path(executable)
            _append_resource(paths, executable)
            if not linux:
                _append_homebrew_libs(paths, executable)
            contents = next((part for part in executable.resolve().parents if part.name == "Contents"), None)
            if contents and contents.parent.suffix == ".app":
                _append_resource(paths, contents, directory=True)
    return paths


def isolated_command(argv, work, env, *, python, extra_read=(), plan=False, extract=False, agent=False,
                     proxy_ports=()):
    """Wrap with a deny-by-default macOS Seatbelt profile inherited through exec."""
    if sys.platform != "darwin" or not SEATBELT.is_file():
        raise IsolationUnavailable("本机缺少 Studio 任务要求的 macOS Seatbelt 隔离，未启动子进程。")
    work = Path(work).resolve(strict=True)
    temp = work / "tmp"
    if not temp.is_dir() or temp.is_symlink():
        raise IsolationUnavailable("任务专属临时目录无效，未启动子进程。")
    runtime = _runtime_resources(env, python, extra_read)
    read = runtime | {("subpath", work)}
    ancestors = {("literal", parent) for _, path in read for parent in path.parents} - read
    allowed_reads = " ".join(_path_rule(*item) for item in sorted(read))
    allowed_metadata = " ".join(_path_rule(*item) for item in sorted(ancestors))
    cryptex_graft = SYSTEM_CRYPTEX.resolve()
    rosetta_cache = cryptex_graft / "System/Library/dyld"
    writable = _path_rule("subpath", temp if plan else work)
    write = [f"(allow file-write* {writable})"]
    if not plan:
        write.extend(f"(deny file-write* {_path_rule('subpath', work / relative)})"
                     for relative in IMMUTABLE_JOB_PATHS)
        if extract:
            write.append(f"(allow file-write* {_path_rule('subpath', work / 'skills/ppt-master/templates/local')})")
    profile = "\n".join((
        "(version 1)",
        "(deny default)",
        f"(allow file-read* file-map-executable process-exec {allowed_reads})",
        f"(allow file-read-metadata {allowed_metadata})",
        '(allow file-read-data (literal "/"))',
        # Rosetta opens and maps its translator when the task starts an x86_64 process.
        f"(allow file-read* file-map-executable {_path_rule('literal', ROSETTA_RUNTIME)})",
        # A cold dyld launch opens the OS graft and the cache directory before
        # mapping the signed Intel shared-cache files. Leave their other contents outside the grant.
        f"(allow file-read-metadata {_path_rule('literal', SYSTEM_CRYPTEX)} "
        f"{_path_rule('literal', cryptex_graft)} {_path_rule('literal', rosetta_cache)})",
        f"(allow file-read-data {_path_rule('literal', cryptex_graft)} {_path_rule('literal', rosetta_cache)})",
        f"(allow file-read* file-test-existence file-map-executable "
        f"{_path_rule('prefix', rosetta_cache / 'dyld_shared_cache_x86_64')})",
        "(allow process-fork sysctl-read)",
        "(allow signal process-info* mach-task-name (target same-sandbox))",
        '(allow file-read-metadata (literal "/etc" "/var" "/tmp"))',
        '(allow ipc-posix-shm-read-data (ipc-posix-name "apple.shm.notification_center"))',
        '(allow mach-lookup (global-name "com.apple.system.logger" "com.apple.mDNSResponder" '
        '"com.apple.system.opendirectoryd.libinfo" "com.apple.trustd.agent" "com.apple.logd" '
        '"com.apple.SystemConfiguration.configd" "com.apple.SystemConfiguration.DNSConfiguration" '
        '"com.apple.system.notification_center"))',
        *(f'(allow network-outbound (remote ip "localhost:{port}"))' for port in proxy_ports),
        # getaddrinfo uses the system resolver socket, not an application port.
        '(allow network-outbound (literal "/private/var/run/mDNSResponder"))',
        '(allow file-write-data (literal "/dev/null"))',
        *write,
        '(deny file-write-create (vnode-type SYMLINK))',
        *([f"(deny file-read* {_path_rule('subpath', work / '.studio-verifier')})"] if agent else []),
    ))
    return [str(SEATBELT), "-p", profile, *argv]


def _linux_mounts(work, env, python, extra_read, resolv, *, plan, extract, agent):
    mounts = []
    resources = _runtime_resources(env, python, extra_read, linux=True)
    directories = {path for kind, path in resources if kind == "subpath"}
    for _, path in sorted(resources, key=lambda item: (len(item[1].parts), item[1])):
        if not any(parent in directories for parent in path.parents):
            mounts.extend(("--ro-bind", str(path), str(path)))
    mounts.extend(("--ro-bind", str(resolv), "/etc/resolv.conf"))
    mounts.extend(("--ro-bind" if plan else "--bind", str(work), str(work)))
    if plan:
        mounts.extend(("--bind", str(work / "tmp"), str(work / "tmp")))
    else:
        for relative in IMMUTABLE_JOB_PATHS:
            path = work / relative
            if path.exists():
                mounts.extend(("--ro-bind", str(path), str(path)))
        local = work / "skills/ppt-master/templates/local"
        if extract and local.is_dir():
            mounts.extend(("--bind", str(local), str(local)))
    mounts.extend(("--bind", str(work / "tmp"), "/tmp"))
    mounts.extend(("--tmpfs", "/dev/shm"))
    verifier = work / ".studio-verifier"
    if agent and verifier.is_dir():
        mounts.extend(("--tmpfs", str(verifier), "--remount-ro", str(verifier)))
    return mounts


def _wait_fd(fd, deadline):
    if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
        raise IsolationUnavailable("Linux 任务隔离启动超时。")
    data = os.read(fd, 4096)
    if not data:
        raise IsolationUnavailable("Linux 任务隔离依赖未能建立命名空间。")
    return data


def _release_child(gate, proc, deadline):
    while True:
        try:
            descriptor = os.open(gate, os.O_WRONLY | os.O_NONBLOCK)
            with os.fdopen(descriptor, "wb") as pipe:
                pipe.write(b"1\n")
            return
        except OSError as exc:
            if exc.errno != errno.ENXIO or proc.poll() is not None or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def _linux_executables(path):
    found = {name: shutil.which(name, path=path) for name in ("bwrap", "slirp4netns")}
    missing = [name for name, item in found.items() if not item]
    if missing:
        raise IsolationUnavailable(f"Linux 任务隔离缺少依赖 {'、'.join(missing)}。")
    return found["bwrap"], found["slirp4netns"]


def _linux_seccomp():
    try:
        library = ctypes.CDLL("libseccomp.so.2")
    except OSError as exc:
        raise IsolationUnavailable("Linux 任务隔离缺少 libseccomp.so.2。") from exc
    library.seccomp_init.argtypes = (ctypes.c_uint32,)
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_release.argtypes = (ctypes.c_void_p,)
    library.seccomp_release.restype = None
    library.seccomp_rule_add.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint)
    library.seccomp_syscall_resolve_name.argtypes = (ctypes.c_char_p,)
    library.seccomp_export_bpf.argtypes = (ctypes.c_void_p, ctypes.c_int)
    return library


@contextmanager
def _link_filter(folder):
    library = _linux_seccomp()
    policy = library.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not policy:
        raise IsolationUnavailable("未能初始化 Linux 任务的链接限制。")
    try:
        for name in (b"symlink", b"symlinkat", b"link", b"linkat", b"ptrace", b"process_vm_readv", b"process_vm_writev"):
            syscall = library.seccomp_syscall_resolve_name(name)
            if syscall >= 0 and library.seccomp_rule_add(policy, 0x00050000 | errno.EPERM, syscall, 0):
                raise IsolationUnavailable("未能编译 Linux 任务的链接限制。")
        with tempfile.TemporaryFile(dir=folder) as rules:
            if library.seccomp_export_bpf(policy, rules.fileno()):
                raise IsolationUnavailable("未能导出 Linux 任务的链接限制。")
            rules.seek(0)
            yield rules.fileno()
    finally:
        library.seccomp_release(policy)


_BACKEND_CACHE = {}
_BACKEND_NEGATIVE_TTL = 15.0


def _probe_backend_status(platform, path):
    try:
        if platform == "darwin":
            if not SEATBELT.is_file():
                return None, "系统缺少 macOS Seatbelt 启动器。"
            return "seatbelt", None
        if platform == "linux":
            bwrap, slirp = _linux_executables(path)
            _linux_seccomp()
            command = [bwrap, *LINUX_NAMESPACE_FLAGS, "--ro-bind", "/bin", "/bin"]
            for library in ("/lib", "/lib64", "/usr/lib"):
                if Path(library).is_dir():
                    command.extend(("--ro-bind", library, library))
            checked = subprocess.run([*command, "--", "/bin/true"], capture_output=True, timeout=5)
            helper = subprocess.run([slirp, "--help"], capture_output=True, timeout=5)
            if checked.returncode:
                return None, "Bubblewrap 无法创建隔离命名空间，请检查本机内核与发行版的用户命名空间配置。"
            arguments = helper.stdout + helper.stderr
            if any(flag not in arguments for flag in (b"--disable-host-loopback", b"--userns-path", b"--ready-fd",
                                                       b"--exit-fd", b"--enable-sandbox", b"--enable-seccomp")):
                return None, "slirp4netns 版本不支持 Studio 需要的网络隔离选项。"
            return "bubblewrap", None
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    return None, "本机平台缺少 Studio 任务需要的文件系统隔离后端。"


def _backend_status(platform, path):
    key = (platform, path)
    now = time.monotonic()
    cached = _BACKEND_CACHE.get(key)
    if cached is not None:
        expires, result = cached
        if expires is None or now < expires:
            return result
    result = _probe_backend_status(platform, path)
    if len(_BACKEND_CACHE) >= 16:
        _BACKEND_CACHE.clear()
    _BACKEND_CACHE[key] = (None if result[0] is not None else now + _BACKEND_NEGATIVE_TTL, result)
    return result


_backend_status.cache_clear = _BACKEND_CACHE.clear
_backend_status.__wrapped__ = _probe_backend_status


def capability():
    backend, error = _backend_status(sys.platform, os.environ.get("PATH", os.defpath))
    return {"available": backend is not None, "backend": backend, "reason": error}


def _linux_spawn(argv, work, env, *, python, extra_read, plan, extract, agent, **kwargs):
    bwrap, slirp4netns = _linux_executables(env.get("PATH", os.defpath))
    deadline = time.monotonic() + BOOT_TIMEOUT
    proc = slirp = None
    with (tempfile.TemporaryDirectory(prefix=".namespace-", dir=work / "tmp") as control,
          tempfile.TemporaryFile(dir=control) as network_log):
        folder = Path(control)
        ready, gate, resolv = (folder / name for name in ("ready", "gate", "resolv.conf"))
        resolv.write_text("nameserver 10.0.2.3\n", encoding="ascii")
        os.mkfifo(gate, 0o600)
        mounts = _linux_mounts(work, env, python, extra_read, resolv, plan=plan, extract=extract, agent=agent)
        info_read, info_write = os.pipe()
        net_read, net_write = os.pipe()
        stop_read, stop_write = os.pipe()
        try:
            with _link_filter(folder) as filter_fd:
                command = [bwrap, *LINUX_NAMESPACE_FLAGS, "--die-with-parent", "--new-session",
                           "--cap-drop", "ALL", "--seccomp", str(filter_fd), "--info-fd", str(info_write),
                           "--proc", "/proc", "--dev", "/dev", *mounts,
                           "--remount-ro", "/proc", "--remount-ro", "/dev", "--remount-ro", "/",
                           "--chdir", str(work), "--", "/bin/sh", "-c",
                           'printf 1 > "$1" && read -r ready < "$2" && shift 2 && exec "$@"',
                           "studio-task", str(ready), str(gate), *argv]
                proc = subprocess.Popen(command, cwd=work, env=env, pass_fds=(info_write, filter_fd),
                                        start_new_session=True, **kwargs)
            os.close(info_write)
            info_write = None
            info = bytearray()
            while not info.rstrip().endswith(b"}"):
                info.extend(_wait_fd(info_read, deadline))
            child = json.loads(info)["child-pid"]
            while not ready.is_file():
                if proc.poll() is not None or time.monotonic() >= deadline:
                    raise IsolationUnavailable("Bubblewrap 未能建立任务工作区。")
                time.sleep(0.01)
            with open(f"/proc/{child}/ns/net", "rb") as network_ns:
                owner_ns = fcntl.ioctl(network_ns.fileno(), NS_GET_USERNS)
                try:
                    slirp = subprocess.Popen([slirp4netns, "--configure", "--disable-host-loopback", "--mtu=65520",
                                              "--enable-sandbox", "--enable-seccomp", "--userns-path",
                                              f"/proc/self/fd/{owner_ns}", "--ready-fd", str(net_write),
                                              "--exit-fd", str(stop_read), str(child), "tap0"],
                                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=network_log, cwd=work, env=env,
                                             pass_fds=(net_write, stop_read, owner_ns))
                finally:
                    os.close(owner_ns)
            os.close(net_write)
            net_write = None
            try:
                _wait_fd(net_read, deadline)
            except IsolationUnavailable as exc:
                log_fd = network_log.fileno()
                offset = max(0, os.fstat(log_fd).st_size - 1024)
                detail = os.pread(log_fd, 1024, offset).decode("utf-8", errors="replace").strip()
                raise IsolationUnavailable(f"slirp4netns 未能启动任务网络。{detail}") from exc
            _release_child(gate, proc, deadline)
            proc.studio_namespace_helper = (slirp, stop_write)
            stop_write = None
            return proc
        except BaseException as exc:
            if slirp is not None:
                slirp.kill()
                slirp.wait()
            if proc is not None:
                proc.kill()
                proc.wait()
            if isinstance(exc, (KeyError, ValueError, OSError)):
                raise IsolationUnavailable(str(exc)) from exc
            raise
        finally:
            for descriptor in (info_read, info_write, net_read, net_write, stop_read, stop_write):
                if descriptor is not None:
                    os.close(descriptor)


def spawn(argv, work, env, *, python, extra_read=(), plan=False, extract=False, agent=False, network=True, **kwargs):
    work = Path(work).resolve(strict=True)
    if sys.platform == "linux":
        return _linux_spawn(argv, work, env, python=python, extra_read=extra_read,
                            plan=plan, extract=extract, agent=agent, **kwargs)
    if sys.platform != "darwin" or not SEATBELT.is_file():
        raise IsolationUnavailable("本机缺少 Studio 任务要求的 macOS Seatbelt 隔离，未启动子进程。")
    if agent:
        # Desktop Electron asks for its parent's Mach task name during Node
        # startup. Keep that parent in the same sandbox rather than granting
        # access to the Studio host's process or other users' processes.
        argv = ["/bin/bash", "-c", 'exec 3<&0; "$@" <&3 & wait "$!"', "studio-task", *argv]
    bridge = None
    if network:
        settings = config.load_environment()
        proxies = {key: env.get(key, settings.get(key)) for key in task_proxy.PROXY_ENV if key in env or key in settings}
        bridge = task_proxy.TaskProxy(task_proxy.Route.from_environment(proxies))
    try:
        child_env = bridge.child_environment(env) if bridge is not None else dict(env)
        argv = isolated_command(argv, work, child_env, python=python, extra_read=extra_read,
                                plan=plan, extract=extract, agent=agent,
                                proxy_ports=bridge.ports if bridge is not None else ())
        process = subprocess.Popen(argv, cwd=work, env=child_env, start_new_session=True, **kwargs)
    except BaseException:
        if bridge is not None:
            bridge.stop()
        raise
    if bridge is not None:
        process.studio_task_proxy = bridge
    return process


def terminate(proc):
    try:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    finally:
        try:
            if proxy := getattr(proc, "studio_task_proxy", None):
                proc.studio_task_proxy = None
                proxy.stop()
        finally:
            network = getattr(proc, "studio_namespace_helper", None)
            if network is not None:
                helper, stop = network
                proc.studio_namespace_helper = None
                try:
                    os.close(stop)
                except OSError:
                    pass
                try:
                    helper.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    helper.kill()
                    helper.wait()


def child_environment(work, environ, *, python):
    """Keep all HOME, cache and temporary writes within this job."""
    temp = Path(work).resolve(strict=True) / "tmp"
    if temp.is_symlink():
        raise IsolationUnavailable("任务专属临时目录不能是软链接。")
    home = temp / ".home"
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if home.is_symlink():
        raise IsolationUnavailable("任务用户主目录不能是软链接。")
    env = dict(environ)
    directories = [str(Path(python).parent)]
    if sys.platform == "darwin":
        # posix_spawnp stops at some denied PATH lookups. Resolve the system
        # shell and tools before optional host bins without granting them access.
        directories = ["/bin", *directories, "/usr/bin"]
    directories.extend(env.get("PATH", os.defpath).split(os.pathsep))
    env.update(
        HOME=str(home), TMPDIR=str(temp), TMP=str(temp), TEMP=str(temp),
        XDG_CACHE_HOME=str(home / ".cache"), XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local/share"), PYTHONDONTWRITEBYTECODE="1",
        PATH=os.pathsep.join(dict.fromkeys(directories)),
    )
    return env


def stage_runtime_policies(runtime, work, overlays, *, supporting=()):
    """Load the selected Studio policy modules from the immutable task copy."""
    source = runtime.ENGINE_POLICIES_DIR
    stage = Path(work) / ".studio-inputs" / "engine"
    policies = stage / "policies"
    policies.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source.parent / "package.json", stage / "package.json")
    for path in supporting:
        shutil.copyfile(path, policies / path.name)
    for overlay in overlays:
        for entry in overlay.get("insert", ()):
            path = Path(entry["name"])
            if path.parent == source:
                destination = policies / path.name
                shutil.copyfile(path, destination)
                entry["name"] = str(destination)
    launcher = Path(runtime.DSH)
    if launcher == runtime.ROOT / "engine/dsh.sh":
        staged_launcher = stage / "dsh.sh"
        shutil.copy2(launcher, staged_launcher)
        return staged_launcher
    return launcher


def harness_configuration(runtime, work, env):
    """Stage the selected launch configuration; sessions and logs stay task-local."""
    launcher = Path(runtime.DSH)
    raw_home = env.get("PPT_STUDIO_DSH_HOME") or env.get("DSH_HOME")
    host_home = Path(os.path.expanduser(raw_home)) if raw_home else launcher.parent / ".dsh-home"
    # The launcher must be able to initialize the shipped profile and persist the
    # current session for repairs. Do not copy any previous session storage.
    session_home = Path(work).resolve(strict=True) / "tmp" / ".dsh-home"
    session_home.mkdir(mode=0o700, exist_ok=True)
    for name in ("cordis.patch.yml", "profiles/headless/cordis.patch.yml", "profiles/headless/cordis.yml",
                 "profiles/headless/package.json"):
        item = host_home / name
        if item.is_file() and not item.is_symlink() and item.resolve().is_relative_to(host_home.resolve()):
            target = session_home / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
    env_file = host_home / ".env"
    if env_file.is_file() and not env_file.is_symlink():
        config.load_env(env_file, env, allow=config.TASK_ENV - {
            "HOME", "PATH", "TMPDIR", "PPT_STUDIO_DSH_HOME", "DSH_HOME", "PPT_STUDIO_DSH_MODULES",
            "DSH_NODE_EXECUTABLE", "PPT_STUDIO_DSH_NODE", "PLAYWRIGHT_BROWSERS_PATH",
        })
    sandbox = capability()
    if not sandbox["available"]:
        raise IsolationUnavailable(sandbox["reason"])
    env.update(PPT_STUDIO_DSH_HOME=str(session_home), DSH_HOME=str(session_home),
               STUDIO_TASK_ISOLATION=sandbox["backend"], DSH_TELEMETRY_DISABLED="1")
    raw_modules = env.get("PPT_STUDIO_DSH_MODULES")
    modules = Path(os.path.expanduser(raw_modules)).absolute() if raw_modules else (launcher.parent / "node_modules").absolute()
    env["PPT_STUDIO_DSH_MODULES"] = str(modules)
    read = [modules]
    node = env.get("PPT_STUDIO_DSH_NODE") or env.get("DSH_NODE_EXECUTABLE")
    desktop = "DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"
    desktop_choices = [Path("/Applications") / desktop, Path(env.get("HOME") or Path.home()) / "Applications" / desktop]
    executable = None
    if node:
        expanded = os.path.expanduser(node)
        candidate = Path(expanded).absolute() if os.path.sep in expanded else Path(shutil.which(expanded) or "")
        if str(candidate) and candidate.is_file() and os.access(candidate, os.X_OK):
            executable = candidate
        else:
            env.pop("PPT_STUDIO_DSH_NODE", None)
    if executable is None:
        executable = next((item for item in desktop_choices if os.access(item, os.X_OK)), None)
    if executable:
        env["PPT_STUDIO_DSH_NODE"] = str(executable)
        read.append(executable)
        if executable.parent.name == "MacOS" and executable.parent.parent.name == "Contents":
            read.append(executable.parent.parent)
    return read
