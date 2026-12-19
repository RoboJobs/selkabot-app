"""Pick the unit tests a commit can affect, from the files staged for it.

Prints one line per test file to run, "ALL" for the whole suite, or nothing
when no staged file can change a test result.

- A staged test file runs itself.
- A staged Python module runs every test that imports it, directly or through
  other modules (the import graph is read from the source with `ast`; a module
  named in a string, as in monkeypatch.setattr("sw.x.y", ...), counts too).
- The project setup (RUN_ALL_FILES, any conftest.py, the tests' __init__.py)
  and the data files that tests read (TEST_DATA_FILES, TEST_DATA_DIRS) run the
  whole suite.
- A staged Python file under INSTALLED_DIRS (code installed as a dependency,
  such as the Fairino SDK) runs the whole suite. Other Python outside the
  package (main.py, these hooks) runs nothing, unless a module imports it by
  name, which runs the whole suite.
- Every other file (docs, hardware, images, CI workflows) runs
  nothing: no test reads it.

Checked 2026-12-17 against real runs: TEST_DATA_FILES is every non-Python repo
file the suite opened (a sys.addaudithook "open" hook around pytest), and every
sw module each test file loaded, run alone, is in its import closure here. A
test that starts reading another repo file must add it to TEST_DATA_FILES or
TEST_DATA_DIRS (added later, for the ROS backend).

Usage: python .githooks/select_tests.py   (run from the repo root)
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

TEST_DIR = Path("sw/tests")
PACKAGES = (Path("sw"),)
INSTALLED_DIRS = (Path("third_party"),)
RUN_ALL_FILES = {"pyproject.toml", "uv.lock", ".python-version"}
TEST_DATA_FILES = {
    "sw/livestream_config.json",
    "videos/shotcut/test-melt/shots.mlt",
}
TEST_DATA_DIRS = (
    Path("sw/robot/models"),  # arm models, studio and camera
    Path("sw/robot/motions"),  # the published motions are checked and planned
    Path("sw/tests/data"),
)


def staged_paths() -> set[str]:
    """Every path the commit adds, changes, deletes or renames (both names)."""
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-status", "-z", "--no-renames"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    fields = [f for f in out.split("\0") if f]
    return set(fields[1::2])


def module_name(path: Path) -> str:
    parts = list(path.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def source_modules() -> dict[str, Path]:
    return {
        module_name(p): p
        for package in PACKAGES
        for p in package.rglob("*.py")
        if "__pycache__" not in p.parts
    }


def imports_of(
    path: Path, name: str, known: set[str], strings: bool = True
) -> set[str]:
    """The known modules `path` (module `name`) imports, with their packages.

    With `strings`, a string naming a dotted module (monkeypatch targets) counts
    as an import too."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    except (SyntaxError, UnicodeDecodeError):
        return set(known)  # unreadable: assume it may use anything
    is_package = path.name == "__init__.py"
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                anchor = name.split(".")
                anchor = anchor[: len(anchor) - node.level + (1 if is_package else 0)]
                base = ".".join(anchor + ([base] if base else []))
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
        elif strings and isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
    deps: set[str] = set()
    for imported in found:
        parts = imported.split(".")
        for i in range(1, len(parts) + 1):  # a.b.c imports a and a.b too
            if ".".join(parts[:i]) in known:
                deps.add(".".join(parts[:i]))
    return deps


def select(staged: set[str]) -> list[str] | None:
    """Test files to run; None means all of them."""
    if staged & (RUN_ALL_FILES | TEST_DATA_FILES):
        return None
    if any(Path(p).is_relative_to(d) for p in staged for d in TEST_DATA_DIRS):
        return None
    # pytest itself loads these, so no import names them.
    if any(Path(p).name == "conftest.py" for p in staged):
        return None
    if str(TEST_DIR / "__init__.py") in staged:
        return None
    modules = source_modules()
    known = set(modules)
    changed: set[str] = set()
    outside: set[str] = set()
    for p in staged:
        path = Path(p)
        if path.suffix != ".py":
            continue
        if any(path.is_relative_to(d) for d in INSTALLED_DIRS):
            return None
        if not any(path.is_relative_to(pkg) for pkg in PACKAGES):
            outside.add(path.stem)  # a script; matters only if imported
            continue
        changed.add(module_name(path))  # a deleted module still has importers
    if outside and any(
        imports_of(path, name, outside, strings=False) for name, path in modules.items()
    ):
        return None
    if not changed:
        return []
    importers: dict[str, set[str]] = {m: set() for m in known | changed}
    for name, path in modules.items():
        for dep in imports_of(path, name, known | changed):
            importers.setdefault(dep, set()).add(name)
    affected, todo = set(), list(changed)
    while todo:
        m = todo.pop()
        if m in affected:
            continue
        affected.add(m)
        todo.extend(importers.get(m, ()))
    return sorted(
        str(modules[m])
        for m in affected
        if m in modules
        and modules[m].parent == TEST_DIR
        and modules[m].name.startswith("test_")
    )


def main() -> int:
    tests = select(staged_paths())
    if tests is None:
        print("ALL")
    else:
        print("\n".join(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())
