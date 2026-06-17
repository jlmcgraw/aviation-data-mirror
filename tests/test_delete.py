from datetime import date

from aviation_data_mirror.config import MirrorConfig
from aviation_data_mirror.db import MirrorDB
from aviation_data_mirror.models import DiscoveredArtifact, ProductConfig
from aviation_data_mirror.storage import link_human_path
from aviation_data_mirror.sync import MirrorService


def test_delete_downloads_removes_product_path_but_retains_shared_blob(tmp_path):
    root = tmp_path / "mirror"
    db = MirrorDB(root / "db" / "mirror.sqlite")
    blob = root / "data" / "blobs" / "sha256" / "aa" / "aa" / ("a" * 64)
    blob.parent.mkdir(parents=True)
    blob.write_text("shared", encoding="utf-8")

    vfr = DiscoveredArtifact(
        product="vfr",
        name="Shared",
        url="https://example.test/vfr.zip",
        source_page_url="https://example.test/vfr",
        faa_filename="vfr.zip",
        file_format="zip",
        cycle="2026-05-14",
        effective_start=date(2026, 5, 14),
    )
    cifp = DiscoveredArtifact(
        product="cifp",
        name="Shared",
        url="https://example.test/cifp.zip",
        source_page_url="https://example.test/cifp",
        faa_filename="cifp.zip",
        file_format="zip",
        cycle="2026-05-14",
        effective_start=date(2026, 5, 14),
    )
    vfr_id = db.record_discovery(vfr)
    cifp_id = db.record_discovery(cifp)
    vfr_path = root / "data" / "products" / "vfr" / "2026-05-14" / "Shared" / "zip" / "vfr.zip"
    cifp_path = root / "data" / "products" / "cifp" / "2026-05-14" / "Shared" / "zip" / "cifp.zip"
    link_human_path(blob, vfr_path)
    link_human_path(blob, cifp_path)
    for artifact_id in [vfr_id, cifp_id]:
        db.mark_downloaded(
            artifact_id,
            blob_path=blob,
            sha256="a" * 64,
            size_bytes=6,
            etag='"cached"',
            last_modified="Thu, 14 May 2026 00:00:00 GMT",
            status_code=200,
        )
    service = MirrorService(
        root=root,
        config=MirrorConfig(
            products={
                "vfr": ProductConfig(url="https://example.test/vfr"),
                "cifp": ProductConfig(url="https://example.test/cifp"),
            }
        ),
    )

    stats = service.delete_downloads("vfr", dry_run=False)

    assert stats[0].product == "vfr"
    assert stats[0].product_paths_removed == 1
    assert stats[0].blobs_removed == 0
    assert stats[0].blobs_retained == 1
    assert not vfr_path.exists()
    assert cifp_path.exists()
    assert blob.exists()
    assert db.downloaded_artifacts("vfr") == []
    assert len(db.downloaded_artifacts("cifp")) == 1
    known = db.known_download(str(vfr.url))
    assert known is not None
    assert known["etag"] is None


def test_delete_downloads_removes_unreferenced_blob(tmp_path):
    root = tmp_path / "mirror"
    db = MirrorDB(root / "db" / "mirror.sqlite")
    blob = root / "data" / "blobs" / "sha256" / "bb" / "bb" / ("b" * 64)
    blob.parent.mkdir(parents=True)
    blob.write_text("single", encoding="utf-8")
    artifact = DiscoveredArtifact(
        product="daily_dof",
        name="Daily DOF",
        url="https://example.test/daily-dof.zip",
        source_page_url="https://example.test/daily-dof",
        faa_filename="daily-dof.zip",
        file_format="zip",
    )
    artifact_id = db.record_discovery(artifact)
    product_path = root / "data" / "products" / "daily_dof" / "uncycled" / "Daily_DOF" / "zip" / "daily-dof.zip"
    link_human_path(blob, product_path)
    db.mark_downloaded(
        artifact_id,
        blob_path=blob,
        sha256="b" * 64,
        size_bytes=6,
        etag=None,
        last_modified=None,
        status_code=200,
    )
    service = MirrorService(
        root=root,
        config=MirrorConfig(products={"daily_dof": ProductConfig(url="https://example.test/daily-dof")}),
    )

    stats = service.delete_downloads("daily_dof", dry_run=False)

    assert stats[0].blobs_removed == 1
    assert stats[0].bytes_removed == 6
    assert not product_path.exists()
    assert not blob.exists()
    assert db.downloaded_artifacts("daily_dof") == []
