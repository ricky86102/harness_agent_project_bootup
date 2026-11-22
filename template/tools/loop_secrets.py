"""Inspect added lines in the exact staged diff. Findings omit matched values."""
import re

from check_docs import git


PATTERNS = {
    'private key': rb'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----',
    'API key': rb'\b(?:sk-(?:[\w-]{16,})|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[\w]{20,}|'
               rb'AKIA[A-Z0-9]{16}|AIza[\w-]{35}|xox[baprs]-[\w-]{12,})',
    'password assignment': rb'''(?i)\b(?:password|passwd|pwd|api[_-]?key|secret[_-]?key)["']?\s*[:=]\s*'''
                           rb'''(?:"[^"\r\n]{12,}"|'[^'\r\n]{12,}'|[^\s"',;]{12,})''',
}


def staged_findings(phase):
    diff = git(phase, 'diff', '--cached', '--no-color', '--no-ext-diff', '--no-textconv',
               '--no-renames', '--text', '--unified=0', '--dst-prefix=b/', '--')
    findings = []
    path, line = '', None
    for row in diff.split(b'\n'):
        if row.startswith(b'diff --git '):
            line = None
        elif line is None and row.startswith(b'+++ '):
            path = row[4:].decode('utf-8', errors='replace').removeprefix('b/').rstrip('\t')
        elif row.startswith(b'@@ '):
            line = int(re.match(rb'@@ -\d+(?:,\d+)? \+(\d+)', row)[1])
        elif line is not None and row.startswith(b'+'):
            for label, pattern in PATTERNS.items():
                if re.search(pattern, row[1:]):
                    findings.append({'path': path, 'line': line, 'pattern': label})
            line += 1
        elif line is not None and row.startswith(b' '):
            line += 1
    return findings
