#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INPUT_DIR=$SCRIPT_DIR/../input/climatetrace

mkdir -p $INPUT_DIR
pushd $INPUT_DIR

VERSION=v5_6_0

if [ -f "complete_${VERSION}" ]; then
    echo "Downloading data from zenodo" # downloads all GHG data, we only use a fraction
    curl -o climate_trace_complete_${VERSION}.zip https://zenodo.org/api/records/20414751/files-archive
    unzip climate_trace_complete_${VERSION}.zip -d complete_${VERSION}
fi

CATEGORY_LIST="agriculture buildings fluorinated_gases forestry_and_land_use fossil_fuel_operations manufacturing mineral_extraction power transportation waste" # FULL LIST, unzip will only unzip sectors
SECTOR_LIST='DATA/electricity-generation* DATA/aluminum* DATA/cement* DATA/glass* DATA/iron-and-steel* DATA/lime* DATA/other-metals* DATA/petrochemical-steam-cracking* DATA/pulp-and-paper*'
for sector in $CATEGORY_LIST; do
    sector_zip="complete_${VERSION}/${sector}/co2/${sector}.zip"
    echo "Unzipping $sector_zip"
    unzip -o $sector_zip $SECTOR_LIST -d csv_$VERSION
done