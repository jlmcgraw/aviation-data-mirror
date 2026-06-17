import zipfile
from datetime import date

from aviation_data_mirror.config import MirrorConfig
from aviation_data_mirror.db import MirrorDB
from aviation_data_mirror.models import DiscoveredArtifact
from aviation_data_mirror.sync import MirrorService


def test_postprocess_recursively_extracts_zip_artifacts(tmp_path):
    inner = tmp_path / "inner.zip"
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("inside.csv", "id,name")
    blob = tmp_path / "blob.zip"
    with zipfile.ZipFile(blob, "w") as zf:
        zf.writestr("readme.txt", "hello")
        zf.write(inner, "nested/inner.zip")
    human = tmp_path / "data" / "products" / "cifp" / "2026-05-14" / "CIFP" / "zip" / "CIFP.zip"
    artifact = DiscoveredArtifact(
        product="cifp",
        name="CIFP",
        url="https://example.test/CIFP.zip",
        source_page_url="https://example.test/cifp",
        faa_filename="CIFP.zip",
        file_format="zip",
    )
    service = MirrorService(root=tmp_path, config=MirrorConfig(products={}))

    service.postprocess_artifact(artifact, blob, human)

    extracted = human.parent / "extracted"
    assert (extracted / "readme.txt").read_text() == "hello"
    assert (extracted / "nested" / "inner.zip").is_file()
    assert (extracted / "nested" / "inner" / "inside.csv").read_text() == "id,name"


def test_postprocess_recursively_extracts_zip_container_without_zip_extension(tmp_path):
    blob = tmp_path / "chart.kmz"
    with zipfile.ZipFile(blob, "w") as zf:
        zf.writestr("doc.kml", "<kml />")
    human = tmp_path / "data" / "products" / "charts" / "latest" / "Chart" / "kmz" / "chart.kmz"
    artifact = DiscoveredArtifact(
        product="charts",
        name="Chart",
        url="https://example.test/chart.kmz",
        source_page_url="https://example.test/charts",
        faa_filename="chart.kmz",
        file_format="kmz",
    )
    service = MirrorService(root=tmp_path, config=MirrorConfig(products={}))

    service.postprocess_artifact(artifact, blob, human)

    assert (human.parent / "extracted" / "doc.kml").read_text() == "<kml />"


def test_extract_downloads_processes_existing_downloaded_zip(tmp_path):
    root = tmp_path / "mirror"
    db = MirrorDB(root / "db" / "mirror.sqlite")
    blob = root / "data" / "blobs" / "sha256" / "cc" / "cc" / ("c" * 64)
    blob.parent.mkdir(parents=True)
    with zipfile.ZipFile(blob, "w") as zf:
        zf.writestr("table.csv", "id,name")
    artifact = DiscoveredArtifact(
        product="dof",
        name="DOF",
        url="https://example.test/dof.zip",
        source_page_url="https://example.test/dof",
        faa_filename="dof.zip",
        file_format="csv_zip",
        cycle="2026-05-14",
        effective_start=date(2026, 5, 14),
    )
    artifact_id = db.record_discovery(artifact)
    db.mark_downloaded(
        artifact_id,
        blob_path=blob,
        sha256="c" * 64,
        size_bytes=blob.stat().st_size,
        etag=None,
        last_modified=None,
        status_code=200,
    )
    service = MirrorService(root=root, config=MirrorConfig(products={}))

    output_dir = root / "data" / "products" / "dof" / "2026-05-14" / "DOF" / "csv_zip" / "extracted"
    output_dir.mkdir(parents=True)
    (output_dir / "stale.txt").write_text("old")

    stats = service.extract_downloads("dof", refresh=True)

    assert stats[0].extracted == 1
    extracted = root / "data" / "products" / "dof" / "2026-05-14" / "DOF" / "csv_zip" / "dof.zip"
    assert (extracted.parent / "extracted" / "table.csv").read_text() == "id,name"
    assert not (extracted.parent / "extracted" / "stale.txt").exists()
