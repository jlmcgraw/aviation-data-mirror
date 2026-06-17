from datetime import date, datetime, timezone

from aviation_data_mirror.db import MirrorDB
from aviation_data_mirror.models import DiscoveredArtifact
from aviation_data_mirror.storage import link_cycle_alias


def test_record_discovery_is_idempotent_for_same_pending_artifact(tmp_path):
    db = MirrorDB(tmp_path / "db" / "mirror.sqlite")
    discovered_at = datetime(2026, 5, 16, tzinfo=timezone.utc)
    artifact = DiscoveredArtifact(
        product="vfr",
        name="Albuquerque",
        url="https://aeronav.faa.gov/visual/Albuquerque.zip",
        source_page_url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/",
        discovered_at=discovered_at,
    )

    first_id = db.record_discovery(artifact)
    second_id = db.record_discovery(artifact)

    assert second_id == first_id
    assert len(db.latest_discoveries(product="vfr")) == 1


def test_current_and_next_cycles_only_use_downloaded_artifacts(tmp_path):
    db = MirrorDB(tmp_path / "db" / "mirror.sqlite")
    current = DiscoveredArtifact(
        product="cifp",
        name="CIFP 260514",
        url="https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_260514.zip",
        source_page_url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/",
        cycle="2026-05-14",
        effective_start=date(2026, 5, 14),
        effective_end=date(2026, 6, 11),
    )
    next_artifact = DiscoveredArtifact(
        product="cifp",
        name="CIFP 260611",
        url="https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_260611.zip",
        source_page_url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/",
        cycle="2026-06-11",
        effective_start=date(2026, 6, 11),
        effective_end=date(2026, 7, 9),
    )

    current_id = db.record_discovery(current)
    next_id = db.record_discovery(next_artifact)
    db.mark_downloaded(
        current_id,
        blob_path=tmp_path / "blob-current",
        sha256="a" * 64,
        size_bytes=1,
        etag=None,
        last_modified=None,
        status_code=200,
    )

    current_row = db.current_cycle("cifp", date(2026, 5, 16))
    assert current_row is not None
    assert current_row["cycle"] == "2026-05-14"
    assert db.next_cycle("cifp", date(2026, 5, 16)) is None

    db.mark_downloaded(
        next_id,
        blob_path=tmp_path / "blob-next",
        sha256="b" * 64,
        size_bytes=1,
        etag=None,
        last_modified=None,
        status_code=200,
    )

    next_row = db.next_cycle("cifp", date(2026, 5, 16))
    assert next_row is not None
    assert next_row["cycle"] == "2026-06-11"


def test_link_cycle_alias_points_to_cycle_directory(tmp_path):
    cycle_dir = tmp_path / "data" / "products" / "cifp" / "2026-05-14"
    cycle_dir.mkdir(parents=True)

    link_cycle_alias(tmp_path, "cifp", "current", "2026-05-14")

    alias = tmp_path / "data" / "products" / "cifp" / "current"
    assert alias.is_symlink()
    assert alias.resolve() == cycle_dir.resolve()

    link_cycle_alias(tmp_path, "cifp", "current", None)

    assert not alias.exists()


def test_expired_downloads_and_active_blob_refs(tmp_path):
    db = MirrorDB(tmp_path / "db" / "mirror.sqlite")
    expired = DiscoveredArtifact(
        product="vfr",
        name="Expired",
        url="https://aeronav.faa.gov/visual/expired.zip",
        source_page_url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/",
        cycle="2026-01-01",
        effective_start=date(2026, 1, 1),
        effective_end=date(2026, 2, 1),
    )
    active = DiscoveredArtifact(
        product="vfr",
        name="Active",
        url="https://aeronav.faa.gov/visual/active.zip",
        source_page_url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/",
        cycle="2026-02-01",
        effective_start=date(2026, 2, 1),
        effective_end=date(2026, 3, 1),
    )
    blob = tmp_path / "shared-blob"
    expired_id = db.record_discovery(expired)
    active_id = db.record_discovery(active)
    for artifact_id in [expired_id, active_id]:
        db.mark_downloaded(
            artifact_id,
            blob_path=blob,
            sha256="c" * 64,
            size_bytes=1,
            etag=None,
            last_modified=None,
            status_code=200,
        )

    rows = db.expired_downloads("vfr", date(2026, 2, 15))

    assert [row["id"] for row in rows] == [expired_id]
    assert db.active_blob_ref_count(str(blob), date(2026, 2, 15)) == 1

    db.clear_downloaded_path(expired_id)

    assert db.expired_downloads("vfr", date(2026, 2, 15)) == []
