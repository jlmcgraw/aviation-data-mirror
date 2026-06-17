import zipfile

import pytest
from aviation_data_mirror.storage import (
    extract_nasr_subscription,
    extract_zip_recursive,
    extract_zip_to_dir,
)


def test_extract_zip_to_dir_extracts_members(tmp_path):
    archive = tmp_path / "dataset.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Airport/Airport.shp", "shape")
        zf.writestr("Airport/metadata.xml", "<metadata />")

    extract_zip_to_dir(archive, tmp_path / "products" / "edai" / "latest" / "Airport" / "extracted")

    assert (
        tmp_path / "products" / "edai" / "latest" / "Airport" / "extracted" / "Airport" / "Airport.shp"
    ).read_text() == "shape"


def test_extract_zip_to_dir_rejects_path_traversal(tmp_path):
    archive = tmp_path / "dataset.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../outside.txt", "nope")

    with pytest.raises(ValueError):
        extract_zip_to_dir(archive, tmp_path / "extract")


def test_extract_zip_recursive_extracts_nested_zips(tmp_path):
    inner = tmp_path / "inner.zip"
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("data.csv", "id,name")

    outer = tmp_path / "outer.zip"
    with zipfile.ZipFile(outer, "w") as zf:
        zf.writestr("readme.txt", "hello")
        zf.write(inner, "package/inner.zip")

    extract_zip_recursive(outer, tmp_path / "extracted")

    assert (tmp_path / "extracted" / "readme.txt").read_text() == "hello"
    assert (tmp_path / "extracted" / "package" / "inner.zip").is_file()
    assert (tmp_path / "extracted" / "package" / "inner" / "data.csv").read_text() == "id,name"


def test_extract_zip_recursive_is_idempotent(tmp_path):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("file.txt", "original")

    dest = tmp_path / "extracted"
    extract_zip_recursive(archive, dest)
    (dest / "file.txt").write_text("modified")
    extract_zip_recursive(archive, dest)

    assert (dest / "file.txt").read_text() == "modified"


def test_extract_nasr_subscription_recursively_extracts_all_inputs(tmp_path):
    archive = tmp_path / "nasr.zip"
    csv_archive = tmp_path / "csv.zip"
    with zipfile.ZipFile(csv_archive, "w") as zf:
        zf.writestr("APT_BASE.csv", "airport")
        zf.writestr("NAV_BASE.csv", "navaid")
    nested_saa = tmp_path / "Saa_Sub_File.zip"
    with zipfile.ZipFile(nested_saa, "w") as zf:
        zf.writestr("ALPHA.xml", "<Airspace />")
    saa_archive = tmp_path / "saa.zip"
    with zipfile.ZipFile(saa_archive, "w") as zf:
        zf.write(nested_saa, "Saa_Sub_File.zip")
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(csv_archive, "CSV_Data/14_May_2026_CSV.zip")
        zf.writestr("Additional_Data/Shape_Files/Class_Airspace.shp", "shape")
        zf.writestr("Additional_Data/Shape_Files/Class_Airspace.dbf", "dbf")
        zf.write(saa_archive, "Additional_Data/AIXM/SAA-AIXM_5_Schema/SaaSubscriberFile.zip")
        zf.writestr("AWOS.txt", "large legacy txt")

    extract_nasr_subscription(archive, tmp_path / "extracted")

    assert (tmp_path / "extracted" / "CSV_Data" / "14_May_2026_CSV.zip").is_file()
    assert (tmp_path / "extracted" / "CSV_Data" / "extracted" / "APT_BASE.csv").read_text() == "airport"
    assert (tmp_path / "extracted" / "Additional_Data" / "Shape_Files" / "Class_Airspace.shp").is_file()
    assert (
        tmp_path / "extracted" / "Additional_Data" / "AIXM" / "SAA-AIXM_5_Schema" / "SaaSubscriberFile.zip"
    ).is_file()
    assert (
        tmp_path
        / "extracted"
        / "Additional_Data"
        / "AIXM"
        / "SAA-AIXM_5_Schema"
        / "SaaSubscriberFile"
        / "Saa_Sub_File.zip"
    ).is_file()
    assert (
        tmp_path
        / "extracted"
        / "Additional_Data"
        / "AIXM"
        / "SAA-AIXM_5_Schema"
        / "SaaSubscriberFile"
        / "Saa_Sub_File"
        / "ALPHA.xml"
    ).read_text() == "<Airspace />"
    assert (tmp_path / "extracted" / "AWOS.txt").read_text() == "large legacy txt"
