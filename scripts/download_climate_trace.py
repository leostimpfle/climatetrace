import io
import json
import shutil
import zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final
from urllib.request import urlopen

from climatetrace.climatetrace import Version

_VERSION: Final[Version] = Version.v4_1_0
_SECTORS: Final[tuple[str, ...]] = ("power", "manufacturing")
_GASES: Final[tuple[str, ...]] = ("co2", "nox")
_OUTPUT: Final[Path] = Path(__file__).parents[1] / "input" / "climatetrace"


def zenodo_link(version: Version) -> str:
    return f"https://zenodo.org/api/records/{version}"


def zenodo_download_link(version: Version, archive_name: str) -> str:
    return f"{zenodo_link(version=version)}/files/{archive_name}/content"


def extract_data(
    archive_zip: zipfile.ZipFile, destination: Path, gas: str | None = None
) -> None:
    for name in archive_zip.namelist():
        parts = name.split("/")
        if "DATA" not in parts:
            continue
        data_index = parts.index("DATA")
        if data_index + 1 == len(parts):
            continue
        file_gas = parts[data_index - 1] if data_index > 0 else gas
        file_name = f"{file_gas}__{parts[-1]}" if file_gas else parts[-1]
        output = destination / file_name
        with archive_zip.open(name) as source, output.open("wb") as target:
            shutil.copyfileobj(source, target)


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
    sector = Path(zip).stem.partition("_")[0]
    path_to_sector = _OUTPUT / sector
    path_to_sector.mkdir(parents=True, exist_ok=True)

    source = zenodo_download_link(_VERSION, zip)
    with NamedTemporaryFile(
        dir=_OUTPUT, suffix=f"_{_VERSION.name}_{zip}"
    ) as archive_file:
        with urlopen(source) as response:
            shutil.copyfileobj(response, archive_file)
        archive_file.flush()

        with zipfile.ZipFile(archive_file.name) as archive_zip:
            if any(
                "/DATA/" in name or name.startswith("DATA/")
                for name in archive_zip.namelist()
            ):
                extract_data(archive_zip, path_to_sector)
            else:
                # Sector archives pre Version.v5_10_0 contain a separate ZIP for each gas.
                for gas in _GASES:
                    with archive_zip.open(f"{gas}/{sector}.zip") as gas_archive:
                        with zipfile.ZipFile(io.BytesIO(gas_archive.read())) as gas_zip:
                            extract_data(gas_zip, path_to_sector, gas=gas)
