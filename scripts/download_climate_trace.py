import json
import shutil
import zipfile
from pathlib import Path
from typing import Final
from urllib.request import urlopen

from climatetrace.climatetrace import Version

_VERSION: Final[Version] = Version.v5_10_0
_SECTORS: Final[tuple[str, ...]] = ("power", "manufacturing")
_GASES: Final[tuple[str, ...]] = ("co2", "nox")
_OUTPUT: Final[Path] = Path(__file__).parents[1] / "input" / "climatetrace"


def zenodo_link(version: Version) -> str:
    return f"https://zenodo.org/api/records/{version}"


def zenodo_download_link(version: Version, archive_name: str) -> str:
    return f"https://zenodo.org/records/{version}/files/{archive_name}?download=1"


# Get available files
with urlopen(zenodo_link(version=_VERSION)) as response:
    files = {item["key"] for item in json.load(response)["files"]}

# Select relevant zip archives
zips = sorted(
    name
    for name in files
    if name.endswith(".zip") and any(name.startswith(sector) for sector in _SECTORS)
)

# Download and extract zip archives
for zip in zips:
    # Since Version.v5_10_0 subsectors have separate archives
    sector, _, subsector = Path(zip).stem.partition("_")
    path_to_sector = _OUTPUT / sector
    path_to_sector.mkdir(parents=True, exist_ok=True)

    path_to_archive = _OUTPUT / zip
    source = zenodo_download_link(_VERSION, zip)
    with urlopen(source) as response, path_to_archive.open("wb") as archive_file:
        shutil.copyfileobj(response, archive_file)

    if subsector:
        # Subsector archives already contain gas/DATA paths.
        with zipfile.ZipFile(path_to_archive) as archive_zip:
            archive_zip.extractall(path_to_sector)
    else:
        # Sector archives pre Version.v5_10_0 contain a separate ZIP for each gas.
        for gas in _GASES:
            with zipfile.ZipFile(path_to_archive) as archive_zip:
                archive_zip.extract(f"{gas}/{sector}.zip", path_to_sector)
            path_to_gas_archive = path_to_sector / gas / f"{sector}.zip"
            with zipfile.ZipFile(path_to_gas_archive) as gas_zip:
                gas_zip.extractall(path_to_sector / gas)
            path_to_gas_archive.unlink()

    path_to_archive.unlink()
