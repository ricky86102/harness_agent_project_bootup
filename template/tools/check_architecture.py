"""Executable architectural boundary checks.

Comments and string literals are ignored, so prose that mentions `http.` or
`window.` does not fail the build. Python is checked through its AST; other
languages through a comment/string-aware scanner. Documentation checks live in
check_docs.py and run separately (verify.py, pre-commit).

The result names what was scanned: an empty or unsupported source tree is a coverage gap, not a pass.
"""
import ast
from collections import Counter
import posixpath
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_DIR = 'src/core'
UI_DIR = 'src/ui'
# The only layers core may import; every other folder directly under src/ depends on core, never the reverse.
CORE_MAY_IMPORT = {'core', 'data', 'schema', 'models'}

# Core is pure deterministic logic: no file system, process, OS, network, persistence or UI dependencies.
PY_FORBIDDEN_MODULES = {
    'os', 'shutil', 'pathlib', 'glob', 'tempfile', 'subprocess', 'multiprocessing', 'socket', 'ssl',
    'select', 'http', 'urllib', 'requests', 'httpx', 'aiohttp', 'websockets', 'sqlite3', 'pickle',
    'shelve', 'tkinter', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'pygame', 'kivy', 'flask', 'django',
    'fastapi',
}
PY_FORBIDDEN_CALLS = {'open', 'input', '__import__'}
JS_FORBIDDEN_MODULES = {
    'fs', 'fs/promises', 'http', 'https', 'http2', 'net', 'tls', 'dgram', 'child_process', 'os',
    'worker_threads', 'axios', 'node-fetch', 'got', 'ws', 'react-dom', 'electron',
}
JS_FORBIDDEN_GLOBALS = {
    'fetch', 'XMLHttpRequest', 'WebSocket', 'EventSource', 'localStorage', 'sessionStorage',
    'indexedDB', 'document', 'window', 'navigator', 'process',
}
GO_FORBIDDEN_IMPORTS = {'os', 'net', 'syscall', 'io/ioutil', 'database/sql'}
RS_FORBIDDEN = r'\b(?:std::(?:fs|net|process|env)|tokio::(?:fs|net|process)|reqwest|hyper|ureq)\b'
GD_FORBIDDEN = (r'(?<![\w.])(?:FileAccess|DirAccess|HTTPRequest|HTTPClient|OS|Input|ResourceLoader|'
                r'ResourceSaver|JavaScriptBridge)\b|\bget_(?:tree|node)\s*\(')
UI_FORBIDDEN = r'\boffset_(?:left|right|top|bottom)\s*=|\.place\(\s*x\s*='
UI_ABSOLUTE = r'position\s*:\s*[\'"]?\s*absolute\b'
UI_OFFSET = (r'(?<![\w-])(?:top|right|bottom|left|inset(?:-\w+)*)\s*:\s*[\'"`]?'
             r'((?:\((?:[^()]|\([^()]*\))*\)|[^;,}()\'"`])*)')
# One value of a shorthand. Anything else, such as `height / 2`, is an expression that may well adapt.
UI_COMPONENT = re.compile(r'(?:[a-zA-Z-]+\((?:[^()]|\([^()]*\))*\)|auto|-?(?:\d+\.?\d*|\.\d+)(?:[a-z]+|%)?)(?=\s|$)\s*')
UI_FIXED = re.compile(  # a bare number is pixels in a JS style object
    r'-?(?=[\d.]*[1-9])[\d.]+(?:px|pt|cm|mm|in)?')

C_STYLE = {'line': ('//',), 'block': (('/*', '*/'),)}
LANGS = {
    '.py': {'line': ('#',), 'block': (), 'quotes': '\'"'},
    '.gd': {'line': ('#',), 'block': (), 'quotes': '\'"'},
    '.js': {**C_STYLE, 'quotes': '\'"`'},
    '.jsx': {**C_STYLE, 'quotes': '\'"`'},
    '.mjs': {**C_STYLE, 'quotes': '\'"`'},
    '.cjs': {**C_STYLE, 'quotes': '\'"`'},
    '.ts': {**C_STYLE, 'quotes': '\'"`'},
    '.tsx': {**C_STYLE, 'quotes': '\'"`'},
    '.vue': {'line': ('//',), 'block': (('/*', '*/'), ('<!--', '-->')), 'quotes': '\'"`'},
    '.svelte': {'line': ('//',), 'block': (('/*', '*/'), ('<!--', '-->')), 'quotes': '\'"`'},
    '.go': {**C_STYLE, 'quotes': '"`\''},
    '.rs': {**C_STYLE, 'quotes': '"'},
    '.css': {'line': (), 'block': (('/*', '*/'),), 'quotes': '\'"'},
    '.scss': {**C_STYLE, 'quotes': '\'"'},
}
JS_LIKE = {'.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.vue', '.svelte'}

def blank(segment):
    return re.sub(r'[^\n]', ' ', segment)

def strip_source(text, line=(), block=(), quotes=''):
    """Return (no_comments, code_only). Both keep offsets and newlines; code_only also blanks strings."""
    keep, code, i, n = [], [], 0, len(text)
    while i < n:
        opener = next((c for c in line if text.startswith(c, i)), None)
        if opener:
            end = text.find('\n', i)
            end = n if end < 0 else end
            keep.append(blank(text[i:end])); code.append(blank(text[i:end])); i = end
            continue
        pair = next((b for b in block if text.startswith(b[0], i)), None)
        if pair:
            end = text.find(pair[1], i + len(pair[0]))
            end = n if end < 0 else end + len(pair[1])
            keep.append(blank(text[i:end])); code.append(blank(text[i:end])); i = end
            continue
        if text[i] in quotes:
            quote, j = text[i], i + 1
            while j < n and text[j] != quote:
                j += 2 if text[j] == '\\' else 1
            end = min(j + 1, n)
            keep.append(text[i:end]); code.append(blank(text[i:end])); i = end
            continue
        keep.append(text[i]); code.append(text[i]); i += 1
    return ''.join(keep), ''.join(code)

def line_of(text, offset):
    return text.count('\n', 0, offset) + 1

def py_core_violations(text):
    try:
        tree = ast.parse(text)
    except SyntaxError as error:
        return [(error.lineno or 1, f'cannot parse Python: {error.msg}')]
    found = []
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id in PY_FORBIDDEN_CALLS):
            found.append((node.lineno, f'forbidden call {node.func.id}()'))
        for name in names:
            if name.split('.')[0] in PY_FORBIDDEN_MODULES:
                found.append((node.lineno, f'forbidden import {name}'))
    return found

def js_module_root(spec):
    spec = spec.removeprefix('node:')
    if spec in JS_FORBIDDEN_MODULES:
        return spec
    parts = spec.split('/')
    return '/'.join(parts[:2]) if spec.startswith('@') else parts[0]

def local_module(name):
    """Path of a Python module; without `src.` it can be a project layer only if the standard library lacks the name."""
    top = name.split('.')[0]
    return name.replace('.', '/') if top == 'src' else '' if top in sys.stdlib_module_names else 'src/' + name.replace('.', '/')

def rust_paths(code):
    """(offset, number of `super`, first name) per crate:: or super:: path, with the names of a {group} expanded."""
    for match in re.finditer(r'\b(crate|super(?:\s*::\s*super)*)\s*::\s*(?:(\w+)|\{)', code):
        ups = 0 if match[1] == 'crate' else match[1].count('super')
        if match[2]:
            yield match.start(), ups, match[2]
            continue
        depth, start = 1, match.end()
        for i in range(start, len(code)):
            depth += {'{': 1, '}': -1}.get(code[i], 0)
            if not depth or depth == 1 and code[i] == ',':
                name = re.match(r'\s*(\w+)', code[start:i])
                if name:
                    yield match.start(), ups, name[1]
                start = i + 1
            if not depth:
                break

def imports_of(suffix, text, path=''):
    """(line, base, target) per import; base is how many folders up a relative path starts, None when absolute."""
    if suffix == '.py':
        try:
            nodes = list(ast.walk(ast.parse(text)))
        except SyntaxError:
            return []  # reported by py_core_violations
        found = []
        for node in nodes:
            if isinstance(node, ast.Import):
                found += [(node.lineno, None, local_module(alias.name)) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = (node.module or '').replace('.', '/') if node.level else local_module(node.module)
                base = node.level - 1 if node.level else None
                found += [(node.lineno, base, posixpath.join(module, alias.name)) for alias in node.names]
        return found
    if suffix not in LANGS:
        return []
    no_comments, code = strip_source(text, **LANGS[suffix])
    if suffix in JS_LIKE:
        pattern = r'(?:\bfrom|\bimport|\brequire)\s*\(?\s*[\'"]([^\'"\n]+)[\'"]'
    elif suffix == '.gd':
        pattern = r'(?:\b(?:preload|load)\s*\(|\bextends)\s*[\'"]([^\'"\n]+)[\'"]'
    elif suffix == '.rs':
        stem = posixpath.splitext(posixpath.basename(path))[0]
        # `super` of core/a.rs is core, of core/mod.rs the crate root: one folder up less for an ordinary file.
        return [(line_of(code, offset), None, 'src/' + name) if not ups else
                (line_of(code, offset), ups - (stem != 'mod'), name) for offset, ups, name in rust_paths(code)]
    elif suffix == '.go':
        pattern = r'\bimport\s*\([^)]*\)|\bimport\s+(?:[\w.]+\s+)?"[^"\n]+"'
        return [(line_of(text, m.start() + s.start()), None, s[1])
                for m in re.finditer(pattern, no_comments) for s in re.finditer(r'"([^"\n]+)"', m[0])]
    else:
        return []
    found = []
    for match in re.finditer(pattern, no_comments):
        if code[match.start()] == ' ':
            continue  # inside a string literal
        spec = re.sub(r'^(?:[@~]/(?:src/)?|/src/)', 'src/', match[1].removeprefix('res://'))
        if spec.startswith(('.', 'src/')):  # anything else is a package or a built-in module
            found.append((line_of(text, match.start()), 0 if spec.startswith('.') else None, spec))
    return found

def layer_violations(path, text, layers):
    """Imports from core (path relative to src/) into a layer that core must not know."""
    found = []
    for line, base, target in imports_of(posixpath.splitext(path)[1].lower(), text, path):
        if base is None:
            parts = target.split('/')
            parts = parts[parts.index('src') + 1:] if 'src' in parts else []  # also example.com/app/src/ui in Go
        else:
            parts = posixpath.normpath(posixpath.join('src', posixpath.dirname(path), *['..'] * base, target)).split('/')
            parts = parts[1:] if parts[0] == 'src' else []
        if parts and parts[0] in layers - CORE_MAY_IMPORT:
            found.append((line, f'core must not import layer {parts[0]}'))
    return sorted(set(found))

def core_violations(suffix, text):
    """List (line, message) for impure dependencies in a core source file."""
    if suffix == '.py':
        return py_core_violations(text)
    if suffix not in LANGS:
        return []
    no_comments, code = strip_source(text, **LANGS[suffix])
    found = []
    if suffix in JS_LIKE:
        imports = (r'\bfrom\s*([\'"])(.+?)\1|\bimport\s*\(?\s*([\'"])(.+?)\3|\brequire\s*\(\s*([\'"])(.+?)\5')
        for match in re.finditer(imports, no_comments):
            if code[match.start()] == ' ':
                continue  # the keyword itself sits inside a string literal
            spec = match[2] or match[4] or match[6]
            if js_module_root(spec) in JS_FORBIDDEN_MODULES:
                found.append((line_of(text, match.start()), f'forbidden import {spec}'))
        globals_ = '|'.join(sorted(JS_FORBIDDEN_GLOBALS))
        for match in re.finditer(rf'(?<![\w$.])({globals_})(?![\w$])', code):
            found.append((line_of(text, match.start()), f'forbidden global {match[1]}'))
    elif suffix == '.go':
        specs = []
        for match in re.finditer(r'\bimport\s*\(([^)]*)\)', no_comments):
            specs += [(match.start(), s) for s in re.findall(r'"([^"]+)"', match[1])]
        specs += [(m.start(), m[1]) for m in re.finditer(r'\bimport\s+(?:\w+\s+)?"([^"]+)"', no_comments)]
        for offset, spec in specs:
            if any(spec == bad or spec.startswith(bad + '/') for bad in GO_FORBIDDEN_IMPORTS):
                found.append((line_of(text, offset), f'forbidden import {spec}'))
    elif suffix == '.rs':
        for match in re.finditer(RS_FORBIDDEN, code):
            found.append((line_of(text, match.start()), f'forbidden dependency {match[0]}'))
    elif suffix == '.gd':
        for match in re.finditer(GD_FORBIDDEN, code):
            found.append((line_of(text, match.start()), f'forbidden engine API {match[0].strip()}'))
    return found

def fixed_offset(block):
    for match in re.finditer(UI_OFFSET, block):
        value = match[1].replace('!important', '').strip()
        parts = [part[0].strip() for part in UI_COMPONENT.finditer(value)]
        if ''.join(parts) == re.sub(r'\s+(?![^()]*\))', '', value) and any(map(UI_FIXED.fullmatch, parts)):
            return True
    return False

def absolute_blocks(text):
    """(offset, has a fixed offset) for each absolute position, judged by its own style block."""
    for match in re.finditer(UI_ABSOLUTE, text):
        start = text.rfind('{', 0, match.start()) + 1
        end = text.find('}', match.end())
        yield match.start(), fixed_offset(text[start:end if end >= 0 else len(text)])

def ui_violations(suffix, text):
    """List (line, message) for hardcoded screen positions in a UI source file."""
    if suffix not in LANGS:
        return []
    no_comments, _ = strip_source(text, **LANGS[suffix])
    found = [(line_of(text, m.start()), f'hardcoded position {m[0].strip()!r}; use layout containers')
             for m in re.finditer(UI_FORBIDDEN, no_comments)]
    found += [(line_of(text, offset), 'absolute position with a fixed offset; use layout containers')
              for offset, fixed in absolute_blocks(no_comments) if fixed]
    return sorted(found)

def ui_signals(suffix, text):
    """Absolute positions without a visible fixed offset, such as a full overlay: worth a look, not a failure."""
    if suffix not in LANGS:
        return []
    no_comments, _ = strip_source(text, **LANGS[suffix])
    return [(line_of(text, offset), 'absolute position; confirm that it follows its container')
            for offset, fixed in absolute_blocks(no_comments) if not fixed]

def inspect(root=ROOT):
    """(errors, review signals, coverage lines) for the source folders that exist."""
    errors, signals, coverage = [], [], []
    src = root / 'src'
    layers = {p.name for p in src.iterdir() if p.is_dir()} if src.is_dir() else set()
    for folder in (CORE_DIR, UI_DIR):
        scanned, skipped = Counter(), Counter()
        base = root / folder
        for path in sorted(p for p in base.rglob('*') if p.is_file()) if base.is_dir() else ():
            if path.name.startswith('.') or '__pycache__' in path.parts:
                continue
            suffix, name = path.suffix.lower(), path.relative_to(root).as_posix()
            if suffix not in LANGS:
                skipped[suffix or path.name] += 1
                continue
            scanned[suffix] += 1
            text = path.read_text(encoding='utf-8', errors='replace')
            if folder == CORE_DIR:
                found = core_violations(suffix, text) + layer_violations(path.relative_to(src).as_posix(), text, layers)
            else:
                found = ui_violations(suffix, text)
                signals += [f'{name}:{line}: {message}' for line, message in ui_signals(suffix, text)]
            errors += [f'{name}:{line}: {message}' for line, message in sorted(found)]
        line = f'{folder}: ' + (f'{sum(scanned.values())} files scanned ({counts(scanned)})' if scanned
                                else 'no supported source files; nothing was checked')
        coverage.append(line + (f'; not scanned: {counts(skipped)}' if skipped else ''))
    return errors, signals, coverage

def counts(counter):
    return ', '.join(f'{number} {name}' for name, number in sorted(counter.items()))

def scan(root=ROOT):
    return inspect(root)[0]

def main():
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8')
            sys.stderr.reconfigure(encoding='utf-8')
        except Exception:
            pass
    errors, signals, coverage = inspect()
    print('\n'.join(f'architecture: {line}' for line in coverage))
    if signals:
        print('\n'.join(f'[REVIEW] {signal}' for signal in signals))
    if errors:
        print('\n'.join(errors), file=sys.stderr)
        print(f'architecture FAILED ({len(errors)} violations); see ARCHITECTURE.md', file=sys.stderr)
        return 1
    print('architecture OK' if any('scanned (' in line for line in coverage) else 'architecture: nothing to check yet')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
