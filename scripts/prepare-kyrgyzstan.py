"""Aggregate foreign-born Kyrgyzstan ACS PUMS records for the U.S. and its metros."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
import io
import json
import math
from pathlib import Path
import zipfile

import openpyxl
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
STATES = "ak al ar az ca co ct dc de fl ga hi ia id il in ks ky la ma md me mi mn mo ms mt nc nd ne nh nj nm nv ny oh ok or pa ri sc sd tn tx ut va vt wa wi wv wy".split()
WEIGHTS = ["PWGTP", *(f"PWGTP{i}" for i in range(1, 81))]
MIN_SAMPLE = 10


def read_state(archive):
    totals = defaultdict(lambda: [0] * 82)
    with zipfile.ZipFile(archive) as zipped:
        name = next(name for name in zipped.namelist() if name.endswith(".csv"))
        state = name.removeprefix("psam_p").removesuffix(".csv")
        columns = ["POBP", "NATIVITY", "PUMA", *WEIGHTS]
        with zipped.open(name) as file:
            for chunk in pd.read_csv(file, usecols=columns, chunksize=50_000):
                selected = chunk.loc[(chunk.POBP == 219) & (chunk.NATIVITY == 2), ["PUMA", *WEIGHTS]]
                for puma, *weights in selected.itertuples(index=False, name=None):
                    key = f"{state}{puma:05d}"
                    add(totals[key], [*weights, 1])
    return state, dict(totals)


def add(totals, values, share=1):
    for i, value in enumerate(values):
        totals[i] += value * share


def geography_shares(directory, metro_ids):
    workbook = openpyxl.load_workbook(directory / "cbsa.xlsx", read_only=True, data_only=True)
    counties = {
        f"{int(row[9]):02d}{int(row[10]):03d}": str(row[0])
        for row in workbook.active.values
        if str(row[0]) in metro_ids
    }
    workbook.close()
    with (directory / "b01003.dat").open(encoding="utf-8-sig") as file:
        population = {
            row["GEO_ID"].split("US", 1)[1]: int(row["B01003_E001"])
            for row in csv.DictReader(file, delimiter="|")
            if row["GEO_ID"].startswith("1400000US")
        }
    assert len(population) > 70_000, "Expected nationwide tract populations"
    # Connecticut's county codes changed, but its populated tract codes are unique.
    connecticut = defaultdict(list)
    for tract_id in population:
        if tract_id.startswith("09"):
            connecticut[tract_id[5:]].append(tract_id)
    areas_by_puma = defaultdict(set)
    missing = defaultdict(set)
    allocations = defaultdict(lambda: defaultdict(int))
    with (directory / "tract-puma.csv").open(encoding="utf-8-sig") as file:
        for tract in csv.DictReader(file):
            state = tract["STATEFP"]
            code = tract["TRACTCE"]
            if int(state) > 56:
                continue
            tract_id = state + tract["COUNTYFP"] + code
            puma = state + tract["PUMA5CE"]
            if state == "09":
                matches = connecticut[code]
                if len(matches) != 1:
                    assert matches and not any(population[match] for match in matches), ("Unmatched Connecticut tract", code)
                    continue
                tract_id = matches[0]
            metro = counties.get(tract_id[:5])
            areas_by_puma[puma].add(metro)
            if tract_id in population:
                allocations[puma][metro] += population[tract_id]
            else:
                missing[puma].add(metro)
    # A tract boundary change within a single metro cannot affect its allocation.
    for puma in missing:
        assert len(areas_by_puma[puma]) == 1, ("Unmatched tract in a split PUMA", puma)
    return allocations


def estimate(totals):
    point, *replicates, _ = totals
    moe = 1.645 * math.sqrt(4 / 80 * sum((v - point) ** 2 for v in replicates))
    return [round(point), round(moe)]


def generate(directory, year):
    with (ROOT / "source-data/geo.zip").open("rb") as file, zipfile.ZipFile(file) as zipped:
        metro_ids = {
            row["GEOID"]
            for row in csv.DictReader(io.StringIO(zipped.read(zipped.namelist()[0]).decode()), delimiter="\t")
            if row["CBSA_TYPE"] == "1" and ", PR" not in row["NAME"]
        }
    allocations = geography_shares(directory, metro_ids)
    national = [0] * 82
    metros = defaultdict(lambda: [0] * 82)
    paths = [directory / f"csv_p{state}.zip" for state in STATES]
    with ProcessPoolExecutor(max_workers=7) as pool:
        for state, groups in pool.map(read_state, paths):
            print(state, sum(group[-1] for group in groups.values()), flush=True)
            for puma, group in groups.items():
                add(national, group)
                areas = allocations[puma]
                population = sum(areas.values())
                assert population > 0, puma
                for metro, tract_population in areas.items():
                    if metro and tract_population:
                        add(metros[metro], group, tract_population / population)
    result = {
        "year": year,
        "national": estimate(national),
        "metros": {
            metro: estimate(group)
            for metro, group in sorted(metros.items())
            if group[-1] >= MIN_SAMPLE
        },
    }
    assert sum(value[0] for value in result["metros"].values()) <= result["national"][0]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--year", type=int, default=2024)
    args = parser.parse_args()
    data = generate(args.directory, args.year)
    (ROOT / "source-data/kyrgyzstan-pums.json").write_text(json.dumps(data, indent=2) + "\n")
