"""Architecture checker regression tests: real violations fail, prose and strings do not."""
import tempfile
import unittest
from pathlib import Path
import check_architecture as arch

def messages(found):
    return [message for _, message in found]

class CorePythonTest(unittest.TestCase):
    def test_forbidden_import_fails(self):
        self.assertIn('forbidden import requests', messages(arch.core_violations('.py', 'import requests\n')))
        self.assertIn('forbidden import http.client', messages(arch.core_violations('.py', 'from http.client import X\n')))

    def test_forbidden_call_fails(self):
        self.assertEqual(arch.core_violations('.py', 'data = open("x")\n'), [(1, 'forbidden call open()')])

    def test_comments_and_strings_pass(self):
        text = '# uses http. and window. in prose\nNOTE = "requests.get socket fetch("\n"""import os"""\n'
        self.assertEqual(arch.core_violations('.py', text), [])

    def test_similar_names_pass(self):
        self.assertEqual(arch.core_violations('.py', 'import osmosis\nfrom .os import x\nsocket_count = 1\n'), [])

    def test_syntax_error_fails_closed(self):
        self.assertTrue(arch.core_violations('.py', 'def broken(:\n'))

class CoreScriptTest(unittest.TestCase):
    def test_js_imports_fail(self):
        text = "import axios from 'axios';\nconst fs = require('node:fs');\nimport('child_process');\n"
        self.assertEqual(messages(arch.core_violations('.ts', text)),
                         ['forbidden import axios', 'forbidden import node:fs', 'forbidden import child_process'])

    def test_js_globals_fail(self):
        found = arch.core_violations('.js', 'const w = window.innerWidth;\nfetch(url);\n')
        self.assertEqual(found, [(1, 'forbidden global window'), (2, 'forbidden global fetch')])

    def test_js_comments_strings_properties_pass(self):
        text = ("// call fetch( and window. here\n/* import x from 'axios' */\n"
                "const s = 'window.fetch http.get';\nconst t = `document`;\nstate.window = 1;\n")
        self.assertEqual(arch.core_violations('.ts', text), [])

    def test_go_imports(self):
        bad = 'package core\nimport (\n  "strings"\n  "net/http"\n)\n'
        self.assertEqual(messages(arch.core_violations('.go', bad)), ['forbidden import net/http'])
        self.assertEqual(arch.core_violations('.go', 'package core\n// import "os"\nimport "strings"\n'), [])

    def test_rust_and_gdscript(self):
        self.assertTrue(arch.core_violations('.rs', 'use std::fs::read;\n'))
        self.assertEqual(arch.core_violations('.rs', '// std::fs is banned\nlet s = "std::net";\n'), [])
        self.assertTrue(arch.core_violations('.gd', 'var f = FileAccess.open(p, 1)\n'))
        self.assertEqual(arch.core_violations('.gd', '# FileAccess is banned\nvar s = "OS"\n'), [])

class UiTest(unittest.TestCase):
    def test_absolute_position_fails(self):
        self.assertTrue(arch.ui_violations('.tsx', "const s = { position: 'absolute', left: 120 };\n"))
        self.assertTrue(arch.ui_violations('.css', '.a { position: absolute; top: 12px; }\n'))
        self.assertTrue(arch.ui_violations('.css', '.a { position: absolute; inset: 0 var(--gap, 4px) 12px 0; }\n'))
        self.assertTrue(arch.ui_violations('.css', '.a { position: absolute; inset:\n  0\n  12px; }\n'))
        self.assertTrue(arch.ui_violations('.css', '.a { inset: 0 0 0 1.5px; position: absolute; }\n'))
        self.assertTrue(arch.ui_violations('.gd', 'offset_left = 10\n'))

    def test_responsive_overlay_is_only_a_review_signal(self):
        for suffix, text in (('.css', '.a { position: absolute; inset: 0; }\n.b { top: 12px; }\n'),
                             ('.css', '.a { position: absolute; left: 50%; top: var(--gap-12); }\n'),
                             ('.css', '.a { position: absolute; left: calc(100% / 2); top: 1rem; }\n'),
                             ('.tsx', "const s = { position: 'absolute', top: height / 2 };\n"),
                             ('.tsx', "const s = { position: 'absolute', left: 0, right: 0, zIndex: 5 };\n")):
            with self.subTest(text=text):
                self.assertEqual(arch.ui_violations(suffix, text), [])
                self.assertEqual(len(arch.ui_signals(suffix, text)), 1)

    def test_comments_pass(self):
        self.assertEqual(arch.ui_violations('.css', '/* never position: absolute */\n.a { display: flex; }\n'), [])
        self.assertEqual(arch.ui_violations('.gd', '# offset_left = 10\n'), [])

class LayerTest(unittest.TestCase):
    LAYERS = {'core', 'data', 'ui', 'storage', 'events', 'types'}

    def check(self, path, text):
        return [message for _, message in arch.layer_violations(path, text, self.LAYERS)]

    def test_imports_of_outer_layers_fail(self):
        for path, text in (
                ('core/a.py', 'from src.ui.layout import View\n'), ('core/a.py', 'import src.ui\n'),
                ('core/a.py', 'from src import ui\n'), ('core/a.py', 'from ui.layout import View\n'),
                ('core/a.py', 'from ..ui import layout\n'), ('core/deep/a.py', 'from ... import ui\n'),
                ('core/a.ts', "import { View } from '../ui/layout';\n"), ('core/a.ts', "import '@/ui/theme';\n"),
                ('core/a.ts', "const v = require('src/ui/layout');\n"), ('core/a.ts', "import '/src/ui/x';\n"),
                ('core/a.ts', "import '../../src/ui/x';\n"), ('core/a.ts', "import '@/src/ui/x';\n"),
                ('core/a.gd', 'const V = preload("res://src/ui/view.gd")\n'),
                ('core/a.rs', 'use crate::ui::View;\n'), ('core/mod.rs', 'use super::ui::View;\n'),
                ('core/a.rs', 'use super::super::ui::View;\n'),
                ('core/a.rs', 'use crate::{core::{b, c}, ui::View};\n'), ('core/a.go', 'import (\n  "example.com/app/src/ui"\n)\n')):
            with self.subTest(text=text):
                self.assertEqual(self.check(path, text), ['core must not import layer ui'])

    def test_allowed_imports_pass(self):
        for path, text in (
                ('core/a.py', 'from src.data import schema\nfrom src.core.b import x\nfrom . import ui\nimport json\n'),
                ('core/deep/a.py', 'from ..b import ui\n'), ('core/a.ts', "import x from './ui';\nimport y from 'react';\n"),
                ('core/a.ts', "// import '../ui/x'\nconst s = \"from '../ui/x'\";\n"),
                ('core/a.ts', "import e from 'events';\nimport t from 'types/x';\n"), ('core/a.py', 'import types\n'),
                ('core/a.rs', 'use super::ui::X;\nuse crate::{core::ui, data::x};\n'),
                ('core/a.rs', '// crate::ui\nuse crate::core::b;\n')):
            with self.subTest(text=text):
                self.assertEqual(self.check(path, text), [])

class ScanTest(unittest.TestCase):
    def test_coverage_gaps_are_stated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'src/core').mkdir(parents=True)
            (root / 'src/core/.gitkeep').write_text('', encoding='utf-8')
            self.assertEqual(arch.inspect(root)[2], [
                'src/core: no supported source files; nothing was checked',
                'src/ui: no supported source files; nothing was checked'])
            (root / 'src/core/a.py').write_text('x = 1\n', encoding='utf-8')
            (root / 'src/core/b.lua').write_text('x = 1\n', encoding='utf-8')
            self.assertEqual(arch.inspect(root)[2][0], 'src/core: 1 files scanned (1 .py); not scanned: 1 .lua')

    def test_scan_reports_a_layer_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ('src/core', 'src/ui'):
                (root / folder).mkdir(parents=True)
            (root / 'src/core/a.py').write_text('from src.ui.layout import View\n', encoding='utf-8')
            self.assertEqual(arch.scan(root), ['src/core/a.py:1: core must not import layer ui'])

    def test_scan_reports_path_and_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'src/core').mkdir(parents=True)
            (root / 'src/core/a.py').write_text('x = 1\nimport socket\n', encoding='utf-8')
            self.assertEqual(arch.scan(root), ['src/core/a.py:2: forbidden import socket'])

if __name__ == '__main__':
    unittest.main()
