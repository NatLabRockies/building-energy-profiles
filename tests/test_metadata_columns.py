"""Unit tests for loading a subset of metadata columns with process_metadata(columns=...).

The published partitions are replaced by local Parquet files, read through a local PyArrow filesystem.
"""

from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import pytest
from pytest_mock import MockerFixture

from building_energy_profiles import _base
from building_energy_profiles._base import MetadataPartition, columns_label
from building_energy_profiles.comstock import ComStockProcessor

PARTITIONS = [MetadataPartition(state="DE", county="G1000010"), MetadataPartition(state="DE", county="G1000030")]


def partition_frame(county: str, offset: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "bldg_id": [offset + 1, offset + 2],
            "in.county_name": [county, county],
            "in.comstock_building_type": ["SmallOffice", "Warehouse"],
            "in.sqft..ft2": [5000.0, 50000.0],
            "in.ashrae_iecc_climate_zone_2006": ["4A", "4A"],
            "out.site_energy.total.energy_consumption_intensity..kwh_per_ft2": [15.0, 5.0],
            "out.unused": [0.0, 0.0],
        }
    )


@pytest.fixture
def published(tmp_path: Path, mocker: MockerFixture) -> Path:
    """Write fake published partitions and point the processor's S3 reads at them."""
    source_dir = tmp_path / "s3"
    source_dir.mkdir()
    for index, (partition, county) in enumerate(zip(PARTITIONS, ["DE, Kent County", "DE, Sussex County"])):
        partition_frame(county, index * 10).to_parquet(source_dir / f"{partition.county}.parquet", index=False)

    mocker.patch.object(ComStockProcessor, "_metadata_partitions", return_value=PARTITIONS)
    mocker.patch.object(
        ComStockProcessor,
        "_metadata_partition_url",
        side_effect=lambda partition, _upgrade: f"https://{ComStockProcessor.BUCKET}.s3.amazonaws.com/{partition.county}.parquet",
    )
    mocker.patch.object(ComStockProcessor, "_s3_path_from_url", side_effect=lambda url: str(source_dir / url.rsplit("/", 1)[-1]))
    mocker.patch.object(_base, "_s3_filesystem", return_value=pafs.LocalFileSystem())
    return tmp_path / "out"


def make_processor(save_dir: Path, **kwargs: Any) -> ComStockProcessor:
    save_dir.mkdir(parents=True, exist_ok=True)
    options = {"state": "DE", "county_name": "All", "building_type": "All", "upgrade": "0"} | kwargs
    return ComStockProcessor(base_dir=save_dir, **options)


EUI = "out.site_energy.total.energy_consumption_intensity..kwh_per_ft2"


@pytest.mark.unit
def test_columns_returns_only_requested_columns(published: Path) -> None:
    processor = make_processor(published)
    meta_df = processor.process_metadata(save_dir=published, columns=["bldg_id", EUI])

    assert list(meta_df.columns) == ["bldg_id", EUI]
    assert sorted(meta_df["bldg_id"]) == [1, 2, 11, 12]


@pytest.mark.unit
def test_columns_downloads_only_needed_columns_to_a_separate_cache(published: Path) -> None:
    processor = make_processor(published, building_type="SmallOffice", min_sqft=1000)
    meta_df = processor.process_metadata(save_dir=published, columns=["bldg_id", EUI])

    # building type and square footage filters still apply, though their columns were not requested
    assert sorted(meta_df["bldg_id"]) == [1, 11]

    raw_dir = published / "raw_metadata" / "release_3"
    assert not list(raw_dir.glob("*.parquet")), "the full-column cache must not hold partial partitions"
    partial_dir = raw_dir / columns_label(["bldg_id", EUI, "in.county_name", "in.comstock_building_type", "in.sqft..ft2"])
    cached = sorted(partial_dir.glob("*.parquet"))
    assert len(cached) == 2
    cached_columns = set(pd.read_parquet(cached[0]).columns)
    assert cached_columns == {"bldg_id", EUI, "in.county_name", "in.comstock_building_type", "in.sqft..ft2"}


@pytest.mark.unit
def test_columns_reuses_full_partition_cache(published: Path, mocker: MockerFixture) -> None:
    processor = make_processor(published)
    full_df = processor.process_metadata(save_dir=published)
    assert "out.unused" in full_df.columns

    read_table = mocker.spy(pq, "read_table")
    meta_df = processor.process_metadata(save_dir=published, columns=[EUI])
    assert read_table.call_count == 0
    assert list(meta_df.columns) == [EUI]
    assert len(meta_df) == 4


@pytest.mark.unit
def test_columns_get_their_own_selected_metadata_csv(published: Path) -> None:
    processor = make_processor(published)
    processor.process_metadata(save_dir=published, columns=["bldg_id"])
    processor.process_metadata(save_dir=published, columns=["bldg_id", EUI])
    processor.process_metadata(save_dir=published)

    csvs = sorted(path.name for path in published.glob("*-selected_metadata.csv"))
    assert len(csvs) == 3
    assert "release_3-DE-All-All-All-0-selected_metadata.csv" in csvs

    # the cached csv is returned on the next call
    again = processor.process_metadata(save_dir=published, columns=["bldg_id", EUI])
    assert list(again.columns) == ["bldg_id", EUI]


@pytest.mark.unit
def test_columns_with_characteristics_reads_every_column_then_selects(published: Path) -> None:
    processor = make_processor(published, characteristics={"has_district_heating": False})
    assert processor._columns_to_read(["bldg_id"]) is None


@pytest.mark.unit
def test_columns_label_ignores_order_and_duplicates() -> None:
    assert columns_label(["a", "b"]) == columns_label(["b", "a", "a"])
    assert columns_label(["a"]) != columns_label(["a", "b"])
