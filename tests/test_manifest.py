from datetime import date, datetime, timedelta, timezone

from aviation_data_mirror.config import MirrorConfig
from aviation_data_mirror.db import MirrorDB
from aviation_data_mirror.manifest import build_manifest
from aviation_data_mirror.models import DiscoveredArtifact, ProductConfig
from aviation_data_mirror.storage import link_human_path


def test_build_manifest_exports_downloaded_artifact_paths_and_source(tmp_path):
    root = tmp_path / "mirror"
    db = MirrorDB(root / "db" / "mirror.sqlite")
    artifact = DiscoveredArtifact(
        product="cifp",
        name="CIFP 260514",
        url="https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_260514.zip",
        source_page_url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/",
        faa_filename="CIFP_260514.zip",
        file_format="zip",
        cycle="2026-05-14",
        effective_start=date(2026, 5, 14),
        effective_end=date(2026, 6, 11),
    )
    artifact_id = db.record_discovery(artifact)
    blob = root / "data" / "blobs" / "sha256" / "aa" / "aa" / ("a" * 64)
    blob.parent.mkdir(parents=True)
    blob.write_text("zip bytes", encoding="utf-8")
    product_path = root / "data" / "products" / "cifp" / "2026-05-14" / "CIFP_260514" / "zip" / "CIFP_260514.zip"
    link_human_path(blob, product_path)
    db.mark_downloaded(
        artifact_id,
        blob_path=blob,
        sha256="a" * 64,
        size_bytes=9,
        etag='"abc"',
        last_modified="Thu, 14 May 2026 00:00:00 GMT",
        status_code=200,
    )
    config = MirrorConfig(
        products={
            "cifp": ProductConfig(
                url="https://external-api.faa.gov/apra/cifp/chart",
                adapter="apra",
                cycle_days=28,
            )
        }
    )

    manifest = build_manifest(root, config)

    assert manifest["schema_version"] == 1
    assert manifest["products"]["cifp"]["config"]["adapter"] == "apra"
    assert len(manifest["artifacts"]) == 1
    item = manifest["artifacts"][0]
    assert item["source"]["url"] == str(artifact.url)
    assert item["download"]["sha256"] == "a" * 64
    assert item["validity"]["effective_start"] == "2026-05-14"
    assert item["paths"]["blob"]["exists"] is True
    assert item["paths"]["product"]["relative_path"] == (
        "data/products/cifp/2026-05-14/CIFP_260514/zip/CIFP_260514.zip"
    )


def test_build_manifest_excludes_pending_by_default(tmp_path):
    root = tmp_path / "mirror"
    db = MirrorDB(root / "db" / "mirror.sqlite")
    db.record_discovery(
        DiscoveredArtifact(
            product="vfr",
            name="Albuquerque",
            url="https://aeronav.faa.gov/visual/Albuquerque.zip",
            source_page_url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/",
        )
    )

    assert build_manifest(root)["artifacts"] == []
    assert len(build_manifest(root, include_pending=True)["artifacts"]) == 1


def test_build_manifest_collapses_repeated_observations(tmp_path):
    root = tmp_path / "mirror"
    db = MirrorDB(root / "db" / "mirror.sqlite")
    first = DiscoveredArtifact(
        product="daily_dof",
        name="Daily DOF",
        url="https://aeronav.faa.gov/Obst_Data/DAILY_DOF_CSV.ZIP",
        source_page_url="https://external-api.faa.gov/apra/ddof/chart",
        faa_filename="DAILY_DOF_CSV.ZIP",
        file_format="csv_zip",
        discovered_at=datetime(2026, 5, 18, tzinfo=timezone.utc),
    )
    second = first.model_copy(update={"discovered_at": first.discovered_at + timedelta(days=1)})
    first_id = db.record_discovery(first)
    second_id = db.record_discovery(second)
    assert second_id != first_id
    for artifact_id in [first_id, second_id]:
        db.mark_downloaded(
            artifact_id,
            blob_path=root / "data" / "blobs" / "sha256" / "bb" / "bb" / ("b" * 64),
            sha256="b" * 64,
            size_bytes=1,
            etag=None,
            last_modified=None,
            status_code=200,
        )

    manifest = build_manifest(root)

    assert len(manifest["artifacts"]) == 1
    assert manifest["artifacts"][0]["id"] == second_id
