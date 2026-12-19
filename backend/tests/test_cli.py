from pathlib import Path

from typer.testing import CliRunner

from ploverai.cli import app


def test_help():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "bench" in result.output


def test_bench_validate():
    directory = Path(__file__).parent / "data" / "questions"
    result = CliRunner().invoke(app, ["bench", "validate", "--dir", str(directory)])
    assert result.exit_code == 0
    assert result.stdout == '{"questions": 4, "test": 4, "dev": 0, "answer": 3, "refuse": 1}\n'


def test_bench_validate_bad_dir(tmp_path):
    (tmp_path / "q001.yaml").write_text("id: q001\n")
    result = CliRunner().invoke(app, ["bench", "validate", "--dir", str(tmp_path)])
    assert result.exit_code == 1
    assert result.stderr.startswith("q001.yaml: ")
