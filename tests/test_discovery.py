from datetime import date

from aviation_data_mirror.discovery import (
    classify_format,
    discover,
    discover_apra,
    discover_edai,
    discover_nasr_edition_pages,
    discover_nasr_subscription,
)
from aviation_data_mirror.models import ProductConfig, PublicationStatus


def test_classify_format():
    assert classify_format("https://aeronav.faa.gov/visual/foo.zip", "GEO-TIFF") == "geotiff_zip"
    assert classify_format("https://aeronav.faa.gov/foo.pdf", "PDF") == "pdf"
    assert classify_format("https://aeronav.faa.gov/foo.zip", "DDOF CSV File") == "csv_zip"


def test_discover_faa_style_links():
    html = """
    <html><body>
      <h2>Sectional Aeronautical Raster Charts GEO-TIFF Files</h2>
      <table>
      <tr><th>Chart Name</th><th>Current Edition Date</th><th>Next Edition Date</th></tr>
      <tr>
        <td>Albuquerque</td><td>May 14 2026 <a href="https://aeronav.faa.gov/visual/05-14-2026/sectional-files/Albuquerque.zip">GEO-TIFF</a></td>
        <td>Jul 09 2026 <a href="https://aeronav.faa.gov/visual/07-09-2026/sectional-files/Albuquerque.zip">GEO-TIFF</a></td>
      </tr>
      </table>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/",
        adapter="faa_table",
        cycle_days=56,
    )
    artifacts = discover("vfr", config, html, str(config.url))
    assert len(artifacts) == 2
    assert artifacts[0].name == "Albuquerque"
    assert artifacts[0].effective_start == date(2026, 5, 14)
    assert artifacts[0].next_effective_start == date(2026, 7, 9)
    assert artifacts[0].publication_status == PublicationStatus.CURRENT


def test_discover_excludes_configured_formats():
    html = """
    <html><body>
      <table>
      <tr><th>Chart Name</th><th>Current Edition Date</th></tr>
      <tr>
        <td>Albuquerque</td>
        <td>
          May 14 2026
          <a href="https://aeronav.faa.gov/visual/05-14-2026/sectional-files/Albuquerque.zip">GEO-TIFF</a>
          <a href="https://aeronav.faa.gov/visual/05-14-2026/pdf-files/Albuquerque.pdf">PDF</a>
        </td>
      </tr>
      </table>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/",
        adapter="faa_table",
        cycle_days=56,
        exclude_formats={"pdf"},
    )

    artifacts = discover("vfr", config, html, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].file_format == "geotiff_zip"


def test_discover_excludes_configured_name_patterns():
    html = """
    <html><body>
      <table>
      <tr><th>Product</th><th>Current Edition</th></tr>
      <tr>
        <td>Sectional Set</td>
        <td>May 14 2026 <a href="https://aeronav.faa.gov/visual/05-14-2026/sectional.zip">Sectional Set</a></td>
      </tr>
      <tr>
        <td>Terminal Area Set</td>
        <td>May 14 2026 <a href="https://aeronav.faa.gov/visual/05-14-2026/terminal.zip">Terminal Area Set</a></td>
      </tr>
      </table>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/",
        adapter="faa_table",
        cycle_days=56,
        exclude_name_patterns=["Terminal Area Set", "terminal.zip"],
    )

    artifacts = discover("vfr", config, html, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].name == "Sectional Set"


def test_discover_excludes_dtpp_pdf_set_archives():
    html = """
    <html><body>
      <table>
      <tr><th>File Name</th><th>File Size</th></tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/Upload_313-d/terminal/DDTPPA_260514.zip">DDTPPA_260514</a></td>
        <td>1 GB</td>
      </tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/Upload_313-d/terminal/DDTPPE_260514.zip">DDTPPE_260514</a></td>
        <td>130 MB</td>
      </tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/d-tpp/2605/LAX_IAP.pdf">LAX IAP</a></td>
        <td>May 14 2026</td>
      </tr>
      </table>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/dtpp/",
        adapter="faa_table",
        cycle_days=28,
        exclude_name_patterns=["DDTPP[A-E]_*.zip"],
    )

    artifacts = discover("dtpp", config, html, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].faa_filename == "LAX_IAP.pdf"


def test_discover_excludes_dtpp_volume_pdf_sets():
    html = """
    <html><body>
      <table>
      <tr><th>Volume ID</th><th>Current Edition</th></tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/d-tpp/2605/AK.pdf">AK</a></td>
        <td>May 14 2026</td>
      </tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/d-tpp/2605/EC1.pdf">EC1 (PDF)</a></td>
        <td>May 14 2026</td>
      </tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/Upload_313-d/terminal/DDTPPE_260514.zip">DDTPPE_260514</a></td>
        <td>130 MB</td>
      </tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/d-tpp/2605/LAX_IAP.pdf">LAX IAP</a></td>
        <td>May 14 2026</td>
      </tr>
      </table>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/dtpp/",
        adapter="faa_table",
        cycle_days=28,
        exclude_name_patterns=["DDTPP[A-E]_*.zip", "AK*", "EC1*"],
    )

    artifacts = discover("dtpp", config, html, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].faa_filename == "LAX_IAP.pdf"


def test_discover_uses_preceding_dtpp_date_range_for_cycle():
    html = """
    <html><body>
      <p>May 14 2026-Jul 09 2026 Volume ID</p>
      <p><a href="https://aeronav.faa.gov/d-tpp/2605/LAX_IAP.pdf">LAX IAP</a></p>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/dtpp/",
        adapter="faa_table",
        cycle_days=28,
    )

    artifacts = discover("dtpp", config, html, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].cycle == "2026-05-14"
    assert artifacts[0].effective_start == date(2026, 5, 14)
    assert artifacts[0].effective_end == date(2026, 7, 9)


def test_discover_uses_yymmdd_filename_for_cycle():
    html = """
    <html><body>
      <p><a href="https://aeronav.faa.gov/Upload_313-d/terminal/DDTPPE_260514.zip">DDTPPE_260514</a></p>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/dtpp/",
        adapter="faa_table",
        cycle_days=28,
    )

    artifacts = discover("dtpp", config, html, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].cycle == "2026-05-14"
    assert artifacts[0].effective_start == date(2026, 5, 14)
    assert artifacts[0].effective_end == date(2026, 6, 11)


def test_discover_cifp_download_zip_from_download_page():
    html = """
    <html><body>
      <table>
      <tr><th>Product</th><th>Effective</th><th>Ending</th></tr>
      <tr>
        <td><a href="https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_260514.zip">CIFP 260514</a> (Zip)</td>
        <td>May 14, 2026</td>
        <td>Jun 11, 2026</td>
      </tr>
      <tr>
        <td>CIFP 260611</td>
        <td>Jun 11, 2026</td>
        <td>Jul 09, 2026</td>
      </tr>
      </table>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/download/",
        adapter="faa_table",
        cycle_days=28,
    )

    artifacts = discover("cifp", config, html, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].name == "CIFP 260514"
    assert artifacts[0].file_format == "zip"
    assert artifacts[0].cycle == "2026-05-14"
    assert artifacts[0].effective_start == date(2026, 5, 14)
    assert artifacts[0].effective_end == date(2026, 6, 11)


def test_discover_nasr_edition_pages_selects_configured_editions():
    # Use dates well in the past (current) and far in the future (preview) so the
    # test is independent of when it runs.
    html = """
    <html><body>
      <ul>
        <li>Preview: <a href="2099-06-11">Jun 11, 2099</a></li>
        <li>Current: <a href="2020-05-14">May 14, 2020</a></li>
      </ul>
    </body></html>
    """

    pages = discover_nasr_edition_pages(
        html,
        "https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/",
        {"current"},
    )

    assert len(pages) == 1
    assert pages[0][0].endswith("/NASR_Subscription/2020-05-14")
    assert pages[0][1] == PublicationStatus.CURRENT


def test_discover_nasr_subscription_selects_full_zip_only():
    html = """
    <html><body>
      <h1>NASR Subscription - Effective May 14, 2026</h1>
      <table>
        <tr>
          <td>Download the full subscription file</td>
          <td><a href="https://nfdc.faa.gov/webContent/28DaySub/28DaySubscription_Effective_2026-05-14.zip">Download</a></td>
        </tr>
        <tr>
          <td>Download individual CSV file</td>
          <td><a href="https://nfdc.faa.gov/webContent/28DaySub/2026-05-14/CSV/APT_BASE.csv">Download</a></td>
        </tr>
      </table>
    </body></html>
    """
    config = ProductConfig(
        url="https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/",
        adapter="nasr",
        cycle_days=28,
    )

    artifacts = discover_nasr_subscription(
        "nasr",
        config,
        html,
        "https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/2026-05-14",
        PublicationStatus.CURRENT,
    )

    assert len(artifacts) == 1
    assert artifacts[0].product == "nasr"
    assert artifacts[0].name == "28 Day NASR Subscription"
    assert artifacts[0].faa_filename == "28DaySubscription_Effective_2026-05-14.zip"
    assert artifacts[0].cycle == "2026-05-14"
    assert artifacts[0].effective_end == date(2026, 6, 11)


def test_discover_apra_cifp_payload():
    payload = {
        "status": {"code": 200, "message": "OK"},
        "edition": [
            {
                "editionName": "CURRENT",
                "format": "ZIP",
                "editionDate": "05/14/2026",
                "editionNumber": 5,
                "product": {
                    "productName": "CIFP",
                    "url": "https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_260514.zip",
                },
            }
        ],
    }
    config = ProductConfig(
        url="https://external-api.faa.gov/apra/cifp/chart",
        adapter="apra",
        cycle_days=28,
        apra_path="cifp/chart",
    )

    artifacts = discover_apra("cifp", config, payload, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].name == "CIFP_260514"
    assert artifacts[0].file_format == "zip"
    assert artifacts[0].cycle == "2026-05-14"
    assert artifacts[0].effective_end == date(2026, 6, 11)
    assert artifacts[0].publication_status == PublicationStatus.CURRENT


def test_discover_apra_dtpp_payload_respects_filters():
    payload = {
        "edition": [
            {
                "editionName": "CURRENT",
                "format": "ZIP",
                "editionDate": "05/14/2026",
                "product": {
                    "productName": "TPP",
                    "url": "https://aeronav.faa.gov/upload_313-d/terminal/DDTPPA_260514.zip",
                },
            },
            {
                "editionName": "CURRENT",
                "format": "PDF",
                "editionDate": "05/14/2026",
                "product": {
                    "productName": "TPP",
                    "url": "https://aeronav.faa.gov/upload_313-d/terminal/2026-05-14/AK.pdf",
                },
            },
        ]
    }
    config = ProductConfig(
        url="https://external-api.faa.gov/apra/dtpp/chart",
        adapter="apra",
        cycle_days=28,
        apra_path="dtpp/chart",
        exclude_name_patterns=["AK*"],
    )

    artifacts = discover_apra("dtpp", config, payload, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].faa_filename == "DDTPPA_260514.zip"


def test_discover_edai_catalog_shapefile_datasets():
    payload = {
        "dataset": [
            {
                "title": "Airports",
                "identifier": "https://www.arcgis.com/home/item.html?id=abc123&sublayer=2",
                "distribution": [{"format": "ZIP"}],
            },
            {
                "title": "VFR Sectional Raster",
                "identifier": "https://www.arcgis.com/home/item.html?id=raster123",
                "distribution": [{"format": "HTML"}],
            },
            {
                "title": "Pending Airports",
                "identifier": "https://www.arcgis.com/home/item.html?id=pending123&sublayer=1",
                "distribution": [{"format": "ZIP"}],
            },
        ]
    }
    config = ProductConfig(
        url="https://adds-faa.opendata.arcgis.com/api/feed/dcat-us/1.1.json",
        adapter="edai",
        mutable_urls=True,
    )

    artifacts = discover_edai("edai", config, payload, str(config.url))

    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact.name == "Airports"
    assert artifact.file_format == "shapefile_zip"
    assert artifact.faa_filename == "Airports.zip"
    assert artifact.cycle == "latest"
    assert artifact.publication_status == PublicationStatus.LATEST
    assert (
        str(artifact.url)
        == "https://hub.arcgis.com/api/v3/datasets/abc123_2/downloads/data?format=shp&spatialRefId=4326"
    )


def test_discover_edai_catalog_can_include_pending_datasets():
    payload = {
        "dataset": [
            {
                "title": "Pending Frequency",
                "identifier": "https://www.arcgis.com/home/item.html?id=abc123&sublayer=1",
                "distribution": [{"format": "ZIP"}],
            },
        ]
    }
    config = ProductConfig(
        url="https://adds-faa.opendata.arcgis.com/api/feed/dcat-us/1.1.json",
        adapter="edai",
        edai_include_pending=True,
    )

    artifacts = discover_edai("edai", config, payload, str(config.url))

    assert len(artifacts) == 1
    assert artifacts[0].metadata["edai"]["is_pending"] is True
