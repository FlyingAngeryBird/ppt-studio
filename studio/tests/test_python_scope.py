"""Catch project Python globals that were lost during module moves."""

import builtins
from pathlib import Path
import symtable
import unittest


IMPLICIT_NAMES = set(vars(builtins)) | {
    "__annotations__", "__builtins__", "__cached__", "__doc__", "__file__",
    "__loader__", "__name__", "__package__", "__spec__",
}


def scopes(table):
    yield table
    for child in table.get_children():
        yield from scopes(child)


def unbound_globals(table):
    tables = list(scopes(table))
    bound = IMPLICIT_NAMES | {
        symbol.get_name() for symbol in table.get_symbols()
        if symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace()
    }
    bound.update(
        symbol.get_name() for scope in tables for symbol in scope.get_symbols()
        if symbol.is_declared_global() and symbol.is_assigned()
    )
    for scope in tables:
        for symbol in scope.get_symbols():
            if symbol.is_global() and symbol.is_referenced() and symbol.get_name() not in bound:
                yield scope.get_lineno(), scope.get_name(), symbol.get_name()


class PythonScopeTest(unittest.TestCase):
    def test_studio_and_script_globals_have_bindings(self):
        root = Path(__file__).resolve().parents[2]
        missing = []
        for folder in (root / "studio", root / "scripts"):
            for source in sorted(folder.rglob("*.py")):
                relative = source.relative_to(root)
                if {".test-tmp", "__pycache__"}.intersection(relative.parts):
                    continue
                table = symtable.symtable(source.read_text(encoding="utf-8"), str(relative), "exec")
                missing.extend(f"{relative}:{line} ({scope}): {name}"
                               for line, scope, name in unbound_globals(table))
        if missing:
            self.fail("Unbound Python globals:\n" + "\n".join(missing))
