"""Exercise both package manifests without launching a freezer or touching dist/."""
import os
from pathlib import Path
import runpy
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import zipfile

import package_macos
from package_check import TREASURE_SOURCES, VERSION, check_treasure, treasure_resources


ROOT = Path(__file__).resolve().parents[1]


class TreasurePackageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / '源码'
        self.stage = Path(temp.name) / 'staged'
        self.assets = set(treasure_resources(ROOT))
        for key in [*TREASURE_SOURCES, *self.assets, 'package_windows.py']:
            out = self.source / key
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / key, out)
        for key in ('treasure/templates/screenshot.png', 'treasure/my-round.json',
                    'treasure/session.log', 'treasure/notes.md', 'treasure/feedback/board.png'):
            out = self.source / key
            out.parent.mkdir(parents=True, exist_ok=True)
            out.touch()
        # Other activities do not need real assets in this fixture.
        for path in [*ROOT.glob('*.py'), *ROOT.joinpath('mac').glob('*.*')]:
            out = self.source / path.relative_to(ROOT)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.touch(exist_ok=True)
        for key in ('LICENSE', 'LICENSE.txt', 'NOTICE.md', 'requirements.txt',
                    'assets/mainline/reference_boards.txt', 'assets/hunt/wx/NOTICE.md'):
            out = self.source / key
            out.parent.mkdir(parents=True, exist_ok=True)
            out.touch()

    def test_manifest_covers_every_template_and_module(self):
        self.assertEqual(set(TREASURE_SOURCES), {'treasure_tab.py', 'wechat_treasure.py'} |
                         {p.relative_to(ROOT).as_posix() for p in (ROOT / 'treasure').glob('*.py')})
        templates = {p.relative_to(ROOT) for p in (ROOT / 'treasure/templates').glob('*.png')}
        self.assertEqual(len(templates), 120)
        self.assertEqual(self.assets, templates | {Path('treasure') / name for name in
                         ('catalog.json', 'fragments.json', 'REFERENCE_NOTICE.md')})
        self.assertEqual(set(treasure_resources(self.source)), self.assets)
        (self.source / 'treasure/templates/stage-9.png').unlink()
        with self.assertRaises(FileNotFoundError):
            treasure_resources(self.source)

    def test_mac_includes_only_recognizer_files_and_rejects_incomplete_exports(self):
        with patch.object(package_macos, 'ROOT', self.source):
            package_macos.copy_app(self.stage)
        check_treasure(self.stage)
        files = {p.relative_to(self.stage) for p in (self.stage / 'treasure').rglob('*') if p.is_file()}
        self.assertEqual(files, self.assets | {Path(p) for p in TREASURE_SOURCES if p.startswith('treasure/')})
        with zipfile.ZipFile(self.stage / 'sources.zip', 'w') as z:
            z.writestr('app.py', '')
        with self.assertRaisesRegex(ValueError, 'Missing treasure sources'):
            check_treasure(self.stage)

    def test_windows_add_data_is_filtered_and_preserves_previous_exe(self):
        def inspect(args, check):
            self.assertEqual(args[args.index('--name') + 1], f'水岸塔塔游戏助手-{VERSION}')
            dirs = [args[i + 1].rsplit(os.pathsep, 1) for i, arg in enumerate(args) if arg == '--add-data']
            self.assertEqual([dest for _, dest in dirs if dest.startswith('treasure')], ['treasure'])
            src = next(src for src, dest in dirs if dest == 'treasure')
            shutil.copytree(src, self.stage / 'treasure')
            for name in ('resources.txt', 'sources.zip'):
                shutil.copyfile(self.source / 'build/package' / name, self.stage / name)

        cwd = Path.cwd()
        try:
            with patch('subprocess.run', side_effect=inspect) as freeze, \
                 patch('subprocess.check_output', return_value=b''), \
                 patch('importlib.metadata.distribution', return_value=Mock(files=[])), \
                 patch.object(sys, 'base_prefix', str(self.source)):
                runpy.run_path(str(self.source / 'package_windows.py'))
                freeze.assert_called_once()
        finally:
            os.chdir(cwd)
        check_treasure(self.stage)
        files = {p.relative_to(self.stage) for p in (self.stage / 'treasure').rglob('*') if p.is_file()}
        self.assertEqual(files, self.assets)
        (self.stage / 'resources.txt').write_text('', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'resource mismatch'):
            check_treasure(self.stage)
