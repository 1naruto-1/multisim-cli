"""包内分层契约：依赖只能向下，函数内的延迟 import 也算依赖。"""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "skills" / "multisim-cli" / "scripts" / "multisim_cli"


def _deps(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            if node.module:
                out.add(node.module.split(".", 1)[0])
            else:
                out.update(alias.name for alias in node.names if alias.name != "*")
        elif isinstance(node, ast.Import):
            out.update(alias.name.split(".")[1] for alias in node.names
                       if alias.name.startswith("multisim_cli."))
    return {name for name in out if (PACKAGE / f"{name}.py").is_file() and name != path.stem}


def _graph() -> dict[str, set[str]]:
    return {path.stem: _deps(path) for path in PACKAGE.glob("*.py")}


def test_forbidden_layer_edges():
    graph = _graph()
    for module, forbidden in {
        "parts": {"builder", "catalog"},
        "schematic": {"parts", "builder", "sim", "check", "capture"},
        "capture": {"builder"},
        "instruments": {"netlist"},
    }.items():
        assert not (graph[module] & forbidden), f"{module} 反向依赖 {graph[module] & forbidden}"


def test_package_dependencies_are_acyclic():
    graph = _graph()
    visiting, done, cycles = set(), set(), []

    def visit(name, stack):
        if name in done:
            return
        if name in visiting:
            cycles.append(stack[stack.index(name):] + [name])
            return
        visiting.add(name)
        for dep in graph.get(name, ()):
            visit(dep, stack + [dep])
        visiting.remove(name)
        done.add(name)

    for name in graph:
        visit(name, [name])
    assert cycles == []
