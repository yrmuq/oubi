import re
import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class PackagingTests(unittest.TestCase):
    def test_cpu_lock_files_match_the_selected_wheels_and_gpu_constraints(self):
        def pins(name):
            contents = (ROOT / 'dependencies' / name).read_text(encoding='utf-8')
            return dict(re.findall(r'^([\w.-]+)==(\S+)', contents, re.MULTILINE))

        wheels = pins('cpu-wheels.txt')
        self.assertEqual(set(wheels), {'torch', 'torchvision'})
        for arch in ('amd64', 'arm64'):
            with self.subTest(arch=arch):
                locked = pins(f'cpu-{arch}.lock.txt')
                self.assertEqual({name: locked.pop(name) for name in wheels}, wheels)
                if arch == 'amd64':
                    self.assertEqual(locked, pins('shared.txt'))

    def test_image_error_codes_are_unique_and_documented(self):
        catalog = (ROOT / 'docs/errors.md').read_text(encoding='utf-8')
        pattern = r'OUBI-(?:DOCKER|SMOKE|TPM)-\d{3}'
        files = [ROOT / 'Dockerfile', *(ROOT / 'scripts').glob('*.sh'),
                 *(ROOT / 'scripts').glob('*.py'), *(ROOT / 'tpm').glob('*.go')]
        codes = [code for path in files for code in re.findall(pattern, path.read_text(encoding='utf-8'))]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertCountEqual(codes, re.findall(pattern, catalog))

    def test_invalid_cli_release_is_rejected_before_fetching_assets(self):
        cli = runpy.run_path(str(ROOT / 'scripts/cryptomator-cli.py'))
        for tag in ('0.7.0', 'v0.7.0'):
            self.assertTrue(cli['asset_url'](tag, 'amd64').endswith(f'/{tag}/cryptomator-cli-0.7.0-linux-x64.zip'))
        with self.assertRaisesRegex(ValueError, 'OUBI-DOCKER-005'):
            cli['asset_url']('v0.7.0-rc1', 'amd64')

    def test_corrupt_maven_download_keeps_the_bundled_jar(self):
        install = runpy.run_path(str(ROOT / 'scripts/cryptomator-runtime.py'))['install']
        with TemporaryDirectory() as directory:
            app = Path(directory) / 'lib/app'
            modules = app / 'mods'
            modules.mkdir(parents=True)
            (app / 'cryptomator-cli.cfg').touch()
            jar = modules / 'jackson-core-2.0.0.jar'
            jar.write_bytes(b'original')
            with patch.dict(install.__globals__, fetch=lambda url: b'corrupt'):
                with self.assertRaisesRegex(ValueError, 'OUBI-DOCKER-009'):
                    install(ROOT / 'dependencies/cryptomator-runtime.json', Path(directory))
            self.assertEqual(list(modules.iterdir()), [jar])
            self.assertEqual(jar.read_bytes(), b'original')
