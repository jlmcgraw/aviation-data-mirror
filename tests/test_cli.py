from aviation_data_mirror.cli import app
from typer.testing import CliRunner

runner = CliRunner()


def test_cli_help():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "aviation" in result.output.lower()


def test_cli_products_lists_configured_products():
    result = runner.invoke(app, ["products"])
    assert result.exit_code == 0
    assert "vfr" in result.output
    assert "nasr" in result.output
    assert "cifp" in result.output


def test_cli_init_creates_directories(tmp_path):
    result = runner.invoke(app, ["init", "--root", str(tmp_path / "mirror")])
    assert result.exit_code == 0
    assert (tmp_path / "mirror" / "data" / "blobs").is_dir()
    assert (tmp_path / "mirror" / "data" / "products").is_dir()
    assert (tmp_path / "mirror" / "db").is_dir()


def test_cli_list_shows_empty_table(tmp_path):
    root = tmp_path / "mirror"
    runner.invoke(app, ["init", "--root", str(root)])
    result = runner.invoke(app, ["list", "--root", str(root)])
    assert result.exit_code == 0


def test_cli_valid_at_shows_empty_table(tmp_path):
    root = tmp_path / "mirror"
    runner.invoke(app, ["init", "--root", str(root)])
    result = runner.invoke(app, ["valid-at", "--root", str(root), "vfr", "2026-05-14"])
    assert result.exit_code == 0


def test_cli_manifest_outputs_json(tmp_path):
    root = tmp_path / "mirror"
    runner.invoke(app, ["init", "--root", str(root)])
    result = runner.invoke(app, ["manifest", "--root", str(root)])
    assert result.exit_code == 0
    assert "schema_version" in result.output


def test_cli_manifest_writes_file(tmp_path):
    root = tmp_path / "mirror"
    out = tmp_path / "manifest.json"
    runner.invoke(app, ["init", "--root", str(root)])
    result = runner.invoke(app, ["manifest", "--root", str(root), "--out", str(out)])
    assert result.exit_code == 0
    assert out.exists()


def test_cli_prune_expired_dry_run(tmp_path):
    root = tmp_path / "mirror"
    runner.invoke(app, ["init", "--root", str(root)])
    result = runner.invoke(app, ["prune-expired", "--root", str(root), "--as-of", "2026-05-14"])
    assert result.exit_code == 0
    assert "dry run" in result.output.lower()


def test_cli_delete_dry_run(tmp_path):
    root = tmp_path / "mirror"
    runner.invoke(app, ["init", "--root", str(root)])
    result = runner.invoke(app, ["delete", "--root", str(root), "vfr"])
    assert result.exit_code == 0
    assert "dry run" in result.output.lower()


def test_cli_extract_shows_empty_table(tmp_path):
    root = tmp_path / "mirror"
    runner.invoke(app, ["init", "--root", str(root)])
    result = runner.invoke(app, ["extract", "--root", str(root), "vfr"])
    assert result.exit_code == 0


def test_cli_discover_rejects_unknown_product(tmp_path):
    root = tmp_path / "mirror"
    result = runner.invoke(app, ["discover", "--root", str(root), "nonexistent_product"])
    assert result.exit_code != 0


def test_cli_sync_rejects_unknown_product(tmp_path):
    root = tmp_path / "mirror"
    result = runner.invoke(app, ["sync", "--root", str(root), "nonexistent_product"])
    assert result.exit_code != 0
