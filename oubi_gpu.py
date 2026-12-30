"""Install and verify an optional GPU Python environment in the data volume."""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from oubi_files import atomic_text

PYPI_INDEX = "https://pypi.org/simple"
REQUIREMENTS = str(Path(__file__).with_name("requirements.txt"))
DEPENDENCIES = Path(__file__).with_name("dependencies")
GPU_WHEELS = json.loads((DEPENDENCIES / "gpu.json").read_text(encoding="utf-8"))
SHARED_CONSTRAINTS = str(DEPENDENCIES / "shared.txt")
PIP_PROGRESS = re.compile(r"Progress (\d+) of (\d+)")
PIP_FILE = re.compile(r"Downloading ([\w.+-]+\.(?:whl(?:\.metadata)?|tar\.gz))\b")
GPU_BUSY_STATES = {"installing", "checking", "removing"}
GPU_UUID = re.compile(r"GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
VERSION = r"[0-9]+(?:\.[0-9]+){1,3}(?:[a-z]+[0-9]+)?"
# Releases before 0.10 used the interpreter tag in place of the package fingerprint.
BUNDLE = re.compile(
    rf"(?:(?P<cuda>cu[0-9]{{3}})|rocm(?P<rocm>{VERSION})(?:-(?P<sha>[a-f0-9]{{16}}))?)-torch(?P<torch>{VERSION})"
    r"(?:-(?P<legacy>cpython-[0-9]+))?(?:-(?P<arch>gfx[0-9a-f]+))?"
    rf"(?:-vision{VERSION}(?:-(?P<pins>[a-f0-9]{{16}}))?(?:-(?P<python>cpython-[0-9]+))?)?"
)


@dataclass(frozen=True)
class Bundle:
    marker: Path
    name: str
    stamp: int
    label: str
    compatible: bool

    @property
    def path(self):
        return self.marker.parent

    @property
    def id(self):
        return hashlib.sha256(self.path.name.encode()).hexdigest()[:16]


class GpuError(Exception):
    def __init__(self, message_id):
        self.message_id = message_id
        super().__init__(message_id)


def gpu_smoke_test(torch, index, error):
    from transformers import pipeline

    if not callable(pipeline):
        raise GpuError(error)
    matrix = torch.ones((32, 32), device=f"cuda:{index}", dtype=torch.float16)
    if (matrix @ matrix)[0, 0].item() != 32:
        raise GpuError(error)
    return torch.cuda.get_device_name(index)


class GpuRuntime:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.Lock()
        self.install = {"state": "idle"}
        self.notify = None
        self.users = {}
        versions = hashlib.sha256()
        for path in (Path(REQUIREMENTS), Path(SHARED_CONSTRAINTS), DEPENDENCIES / "pip.txt"):
            versions.update(path.read_bytes() + b"\0")
        self.package_version = versions.hexdigest()[:16]

    def _marker(self, target, gpu):
        name = f"gpu-name-{gpu}" if gpu else "gpu-name"
        return self.environment(target) / name

    def wheel_environment(self, name, vision):
        return self.root / f"{name}-vision{vision.split('+')[0]}-{self.package_version}-{sys.implementation.cache_tag}"

    def installed(self, target, gpu=None):
        return self._card_name(self._marker(target, gpu))

    @staticmethod
    def _card_name(marker, *, compatible=True):
        try:
            path = marker.parent
            if path.is_symlink() or (path / "bin").is_symlink() or marker.is_symlink() or not marker.is_file():
                return ""
            python = path / "bin/python"
            if not python.is_file() and (compatible or not python.is_symlink()):
                return ""
            return marker.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            return ""

    def _directories(self):
        if self.root.is_symlink() or not self.root.is_dir():
            return
        for path in self.root.iterdir():
            match = BUNDLE.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_dir():
                continue
            if (path / "packages-ready").is_symlink() or (path / "pyvenv.cfg").is_symlink():
                continue
            arch, cuda = match["arch"], match["cuda"]
            if (arch or cuda) not in self.download_bytes or bool(arch) != bool(match["rocm"]):
                continue
            if match["legacy"]:
                if match["sha"] or match["pins"] or match["python"] not in (None, match["legacy"]):
                    continue
            elif not (match["pins"] and match["python"] and (cuda or match["sha"])):
                continue
            if not ((path / "packages-ready").is_file() or path == self.environment(arch or cuda)
                    or (match["legacy"] and (path / "pyvenv.cfg").is_file())):
                continue
            yield path, match

    def _inventory(self):
        groups = {}
        for path, match in self._directories():
            arch, cuda = match["arch"], match["cuda"]
            compatible = (match["python"] or match["legacy"]) == sys.implementation.cache_tag
            package = f"CUDA {cuda[2:4]}.{cuda[4]}" if cuda else f"ROCm {match['rocm']}"
            markers = path.glob("gpu-name-GPU-*") if cuda else [path / "gpu-name"]
            for marker in markers:
                key = arch or marker.name.removeprefix("gpu-name-")
                if cuda and not GPU_UUID.fullmatch(key):
                    continue
                if not (name := self._card_name(marker, compatible=compatible)):
                    continue
                try:
                    stamp = marker.stat().st_mtime_ns
                except FileNotFoundError:
                    continue
                date = time.strftime("%Y-%m-%d %H:%M", time.gmtime(stamp // 10**9))
                label = f"{package} · Torch {match['torch']} · {date}"
                groups.setdefault(key, []).append(Bundle(marker, name, stamp, label, compatible))
        return groups

    def _selection(self, key):
        return self.root / f"selected-{key}"

    def _choices(self, key, target, bundles):
        if not bundles:
            return [], None
        current = self.environment(target) if target in self.download_bytes else None
        selected = self._selection(key)
        try:
            saved = selected.read_text(encoding="utf-8") if selected.is_file() and not selected.is_symlink() else ""
        except (FileNotFoundError, UnicodeError):
            saved = ""
        build, _, version = saved.partition("/")
        ordered = sorted(bundles, key=lambda b: (b.compatible, b.stamp, b.id), reverse=True)
        preferred = next((b for b in ordered if b.path == current), None)
        active = preferred
        if build == target or current is None:
            active = next((b for b in ordered if b.id == version and b.compatible), preferred)
        keep = {b for b in (preferred, active) if b}
        for bundle in ordered:
            if len(keep) == 2:
                break
            keep.add(bundle)
        return [b for b in ordered if b in keep], active

    def version_status(self, devices):
        installed, versions = {}, {}
        devices = list(devices)
        if not devices:
            return installed, versions
        try:
            inventory = self._inventory()
            for target, gpu in devices:
                key = gpu or target
                choices, active = self._choices(key, target, inventory.get(key))
                if active:
                    installed[key] = active.name
                current = self.environment(target)
                versions[key] = [
                    {"id": b.id, "label": b.label, "active": b == active, "current": b.path == current}
                    for b in choices if b.compatible
                ]
        except OSError:
            pass
        return installed, versions

    def versions(self, target, gpu=None):
        return self.version_status([(target, gpu)])[1].get(gpu or target, [])

    def python_for(self, target, gpu=None):
        key = gpu or target
        _, active = self._choices(key, target, self._inventory().get(key))
        if not active:
            raise GpuError(self.missing_runtime)
        return str(active.path / "bin/python")

    def acquire(self, target, gpu=None):
        with self.lock:
            if self.install["state"] in GPU_BUSY_STATES:
                raise GpuError(120)
            try:
                lock = self._volume_lock(shared=True)
                try:
                    python = self.python_for(target, gpu)
                except Exception:
                    lock.close()
                    raise
            except OSError as error:
                raise GpuError(self.missing_runtime) from error
            self.users.setdefault(target, []).append(lock)
            return python

    def release(self, target):
        with self.lock:
            self.users[target].pop().close()
            if not self.users[target]:
                del self.users[target]

    def check_removable(self, target, gpu):
        if self.users:
            raise GpuError(233)
        if not self.versions(target, gpu):
            raise GpuError(237)

    @staticmethod
    def check_platform():
        if platform.system() != "Linux" or platform.machine() != "x86_64":
            raise GpuError(119)

    def packages_ready(self, target):
        runtime = self.environment(target)
        return (runtime / "packages-ready").is_file() and (runtime / "bin/python").is_file()

    def download_size(self, target):
        return 0 if self.packages_ready(target) else self.download_bytes[target]

    def launch_install(self, target, gpu=None, *, notify=None):
        self.check_platform()
        with self.lock:
            if self.install["state"] in GPU_BUSY_STATES:
                raise GpuError(120)
            if self.users:
                raise GpuError(233)
            if self.installed(target, gpu):
                return
            self.notify = notify
            self.install = {"state": "installing", "arch": target, "gpu": gpu,
                            "expected": self.download_size(target), "downloaded": 0, "stage": 146}
        try:
            threading.Thread(target=self._install, args=(target, gpu), daemon=True).start()
        except RuntimeError as error:
            self._update(state="error", error=self.install_error)
            raise GpuError(self.install_error) from error

    def _candidate(self, target, gpu, version):
        key = gpu or target
        choices, _ = self._choices(key, target, self._inventory().get(key))
        for bundle in choices:
            if bundle.compatible and bundle.id == version:
                return bundle.path
        raise GpuError(500)

    def launch_select(self, target, gpu, version, *, notify):
        self.check_platform()
        with self.lock:
            if self.install["state"] in GPU_BUSY_STATES:
                raise GpuError(120)
            if self.users:
                raise GpuError(233)
            try:
                self._candidate(target, gpu, version)
            except OSError as error:
                raise GpuError(500) from error
            self.notify = notify
            self.install = {"state": "checking", "stage": 111, "arch": target, "gpu": gpu}
        try:
            threading.Thread(target=self._install, args=(target, gpu, version), daemon=True).start()
        except RuntimeError as error:
            self._update(state="error", error=501)
            raise GpuError(501) from error

    def launch_uninstall(self, target, gpu, *, notify):
        with self.lock:
            if self.install["state"] in GPU_BUSY_STATES:
                raise GpuError(120)
            self.check_removable(target, gpu)
            self.install = {"state": "removing", "arch": target, "gpu": gpu}
        try:
            threading.Thread(target=self._uninstall, args=(target, gpu, notify), daemon=True).start()
        except RuntimeError as error:
            self._update(state="error", error=236)
            raise GpuError(236) from error

    def installation_status(self):
        with self.lock:
            return dict(self.install)

    def _update(self, **values):
        with self.lock:
            self.install.update(values)

    def _event(self, message_id, **values):
        if self.notify:
            self.notify(message_id, **values)

    def _stage(self, message_id, **values):
        self._update(stage=message_id, transfer=None, **values)
        self._event(message_id)

    def _pip(self, python, *args):
        command = [
            python, "-u", "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-input",
            "--no-color", "install", "--only-binary=:all:", "--no-cache-dir", "--progress-bar", "raw", *args,
        ]
        downloaded = self.installation_status().get("downloaded", 0)
        filename = ""
        amount = 0
        started = last_report = time.monotonic()
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
            for line in proc.stdout:
                line = line.strip()
                if match := PIP_PROGRESS.fullmatch(line):
                    current, total = map(int, match.groups())
                    now = time.monotonic()
                    amount = current
                    if filename and total:
                        speed = current / max(now - started, 0.1)
                        transfer = {"file": filename, "received": current, "total": total, "speed": speed}
                        self._update(downloaded=downloaded + current, transfer=transfer)
                        if now - last_report >= 2:
                            self._event(149, transfer=transfer, downloaded=downloaded + current)
                            last_report = now
                    continue
                print(line, file=sys.__stdout__, flush=True)
                if match := PIP_FILE.match(line):
                    downloaded += amount
                    amount = 0
                    filename = match[1]
                    started = time.monotonic()
                    self._update(downloaded=downloaded, transfer=None, stage=148)
                    if not filename.endswith(".metadata"):
                        self._event(147, file=filename)
                elif line.startswith("Installing collected packages:"):
                    downloaded += amount
                    amount = 0
                    filename = ""
                    self._stage(150, downloaded=downloaded)
            if proc.wait():
                raise GpuError(self.install_error)
        self._update(downloaded=downloaded + amount, transfer=None)

    def _volume_lock(self, *, shared=False):
        import fcntl

        if self.root.is_symlink() or (self.root / "install.lock").is_symlink():
            raise OSError("Invalid GPU storage path")
        self.root.mkdir(parents=True, exist_ok=True)
        lock = (self.root / "install.lock").open("ab")
        try:
            mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except OSError as error:
            lock.close()
            if isinstance(error, BlockingIOError):
                raise GpuError(120) from error
            raise
        return lock

    @staticmethod
    def _claimed(path, *, exclude=None):
        return any(p.name.startswith("gpu-name") and p != exclude for p in path.iterdir())

    def _remove(self, bundle):
        path, marker = bundle.path, bundle.marker
        if path.is_symlink() or marker.is_symlink():
            raise GpuError(236)
        if self._claimed(path, exclude=marker):
            marker.unlink()
            return True
        shutil.rmtree(path)
        return False

    def _prune(self, key, target, bundles):
        keep, _ = self._choices(key, target, bundles)
        for bundle in bundles:
            if bundle not in keep:
                self._remove(bundle)

    def cleanup_targets(self):
        return {}

    def cleanup(self):
        if not self.root.is_dir():
            return
        try:
            with self._volume_lock():
                groups = {key: items for key, items in self._inventory().items() if len(items) > 2}
                builds = self.cleanup_targets() if groups else {}
                for key, bundles in groups.items():
                    self._prune(key, builds.get(key, key), bundles)
                # Discard unclaimed downloads left by failed probes in older releases.
                for path, _ in self._directories():
                    if ((path / "pyvenv.cfg").is_file() and (path / "packages-ready").is_file()
                            and not self._claimed(path)):
                        shutil.rmtree(path)
        except (OSError, GpuError) as error:
            raise GpuError(502) from error

    def _install(self, target, gpu=None, version=None):
        try:
            with self._volume_lock():
                key = gpu or target
                if version is not None:
                    runtime = self._candidate(target, gpu, version)
                    self._probe(runtime, target, gpu)
                    with atomic_text(self._selection(key)) as stream:
                        stream.write(f"{target}/{version}")
                else:
                    self._event(146)
                    self._prepare(target, gpu)
                    try:
                        self._prune(key, target, self._inventory().get(key, ()))
                    except (OSError, GpuError):
                        self._event(502)
                    self._selection(key).unlink(missing_ok=True)
        except (OSError, ValueError, subprocess.SubprocessError, GpuError) as error:
            print(f"GPU setup: {error}", file=sys.__stdout__, flush=True)
            reason = error.message_id if isinstance(error, GpuError) else (501 if version is not None else self.install_error)
            self._event(reason)
            self._update(state="error", error=reason)
        else:
            self._event(151)
            self._update(state="ready")

    def _uninstall(self, target, gpu, notify):
        try:
            notify(234)
            with self._volume_lock():
                key = gpu or target
                bundles = self._inventory().get(key)
                if not bundles:
                    raise GpuError(237)
                shared = False
                for bundle in bundles:
                    shared |= self._remove(bundle)
                self._selection(key).unlink(missing_ok=True)
        except (OSError, GpuError) as error:
            reason = error.message_id if isinstance(error, GpuError) else 236
            notify(reason)
            self._update(state="error", error=reason)
        else:
            notify(238 if shared else 235)
            self._update(state="idle")

    def _prepare(self, target, gpu=None):
        if self.installed(target, gpu):
            return
        runtime = self.environment(target)
        if runtime.is_symlink() or (runtime / "bin").is_symlink() or (runtime / "packages-ready").is_symlink():
            raise GpuError(self.install_error)
        packages_ready = runtime / "packages-ready"
        python = str(runtime / "bin/python")
        if not self.packages_ready(target):
            if runtime.exists():
                if self._claimed(runtime):
                    raise GpuError(self.install_error)
                shutil.rmtree(runtime)
            try:
                subprocess.run([sys.executable, "-m", "venv", str(runtime)], check=True)
                self._pip(python, "--index-url", PYPI_INDEX, "-r", str(DEPENDENCIES / "pip.txt"))
                self._pip(python, "-c", SHARED_CONSTRAINTS, *self.requirements(target))
                packages_ready.touch()
            finally:
                if not packages_ready.is_file():
                    shutil.rmtree(runtime, ignore_errors=True)

        try:
            name = self._probe(runtime, target, gpu)
            with atomic_text(self._marker(target, gpu)) as stream:
                stream.write(name)
        except (OSError, ValueError, GpuError):
            if not self._claimed(runtime):
                shutil.rmtree(runtime)
            raise

    def _probe(self, runtime, target, gpu):
        self._stage(111, state="checking")
        env = dict(os.environ, PYTHONNOUSERSITE="1")
        env.pop("HSA_OVERRIDE_GFX_VERSION", None)
        if gpu:
            env["CUDA_VISIBLE_DEVICES"] = gpu
        try:
            result = subprocess.run(
                [str(runtime / "bin/python"), self.probe_script, target], env=env, check=True,
                stdout=subprocess.PIPE, text=True, timeout=90,
            )
            name = json.loads(result.stdout.strip().splitlines()[-1])
            if not isinstance(name, str) or not name.strip():
                raise ValueError("GPU name missing from probe")
        except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
            raise GpuError(self.probe_error) from error
        return name
