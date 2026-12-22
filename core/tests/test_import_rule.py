import ast
from pathlib import Path

REPO = Path(__file__).parents[2]


# Returns the first part of every module name that the .py files under a folder import, anywhere in the
# file, such as "petrel_bench" for "from petrel_bench.questions.golds import gold_to_query".
# A relative import such as "from . import x" stays inside the same package, so it is skipped.
def imported_packages(folder: Path) -> set[str]:
    paths = sorted(folder.rglob("*.py"))
    # Without this, a renamed folder would make the tests below pass without checking anything
    assert paths, f"no .py files in {folder}"
    names: set[str] = set()
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
    return names


# Core is the shared engine that the benchmark, the service and the MCP server build on, so it must
# work without any of them.
def test_core_imports_no_other_petrel_package() -> None:
    imported = imported_packages(REPO / "core" / "petrel_core")
    assert imported & {"petrel_bench", "petrel_service", "petrel_mcp"} == set()


# The service and the MCP server are installed without the benchmark code, so they must not need it.
def test_service_and_mcp_import_no_benchmark() -> None:
    for folder in (REPO / "service" / "petrel_service", REPO / "mcp" / "petrel_mcp"):
        assert "petrel_bench" not in imported_packages(folder), folder
