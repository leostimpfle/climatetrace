import shutil
import zipfile
from pathlib import Path
from typing import Final
from urllib.request import urlopen

# https://zenodo.org/records/20414751
_ZENODO_RECORD: Final[int] = 20414751  # 5_6_0
_SECTORS: Final[tuple[str, ...]] = ("power", "manufacturing")
_GASES: Final[tuple[str, ...]] = ("co2", "nox")
_OUTPUT: Final[Path] = Path(__file__).parents[1] / "input" / "climatetrace"


def zenodo_download_link(record: int, sector: str) -> str:
    return f"https://zenodo.org/records/{record}/files/{sector}.zip?download=1"


for sector in _SECTORS:
    path_to_sector_zip = _OUTPUT / f"{sector}.zip"
    source = zenodo_download_link(_ZENODO_RECORD, sector)
    # Download sector zip
    with urlopen(source) as resp, path_to_sector_zip.open("wb") as f:
        shutil.copyfileobj(resp, f)
    path_to_sector = _OUTPUT / sector
    path_to_sector.mkdir(parents=True, exist_ok=True)
    for gas in _GASES:
        # Pull the nested gas zip out of the sector archive
        with zipfile.ZipFile(path_to_sector_zip) as nested_zip:
            nested_zip.extract(f"{gas}/{sector}.zip", path_to_sector)
        # Reopen it by path to get the CSVs
        path_to_csv_zip = path_to_sector / gas / f"{sector}.zip"
        with zipfile.ZipFile(path_to_csv_zip) as csv_zip:
            csv_zip.extractall(path_to_sector / gas)
        path_to_csv_zip.unlink()

    path_to_sector_zip.unlink()
