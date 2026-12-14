"""Refresh People Atlas from Census and UN releases, then publish a single data bundle."""
import csv
from datetime import date
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

import openpyxl
from importlib import import_module

pums = import_module("prepare-kyrgyzstan")
ROOT = Path(__file__).resolve().parents[1]
SITE = "https://people-atlas-gold.ghkfehd0502.chatgpt.site/"
CENSUS = "https://www2.census.gov"
UN = "https://www.un.org/development/desa/pd/content/international-migrant-stock"
SCRIPT = ROOT / "scripts"


def open_url(url):
    return urlopen(Request(url, headers={"User-Agent": "People Atlas population data updater"}), timeout=75)


def download(url, path):
    with open_url(url) as response, path.open("wb") as output:
        shutil.copyfileobj(response, output)


def json_url(url):
    with open_url(url) as response:
        return json.load(response)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")


def run(path, *args):
    subprocess.run([sys.executable, str(path), *map(str, args)], check=True)


def available(url):
    try:
        with open_url(url):
            return True
    except HTTPError as error:
        if error.code == 404:
            return False
        raise


def cbsa_archive(year):
    return f"{CENSUS}/geo/docs/maps-data/data/gazetteer/{year}_Gazetteer/{year}_Gaz_cbsa_national.zip"


def summary_file(year, table):
    return f"{CENSUS}/programs-surveys/acs/summary_file/{year}/table-based-SF/data/5YRData/acsdt5y{year}-{table}.dat"


def pums_state(year, state):
    return f"{CENSUS}/programs-surveys/acs/data/pums/{year}/5-Year/csv_p{state}.zip"


def update_us(snapshot, work):
    US = snapshot["us"]
    year = int(US["year"][-4:])
    target = next((n for n in range(date.today().year - 1, year, -1)
                   if available(summary_file(n, "b05006")) and available(pums_state(n, "il"))), None)
    if target is None:
        return None
    baseline = json.loads((ROOT / "acs-2024-variables.json").read_text())
    variables = json_url(f"https://api.census.gov/data/{target}/acs/acs5/groups/B05006.json")["variables"]
    for field, label in baseline.items():
        assert variables.get(field, {}).get("label") == label, f"Birthplace table changed: {field}"
    ethnicity = json_url(f"https://api.census.gov/data/{target}/acs/acs5/groups/B02018.json")["variables"]
    assert ethnicity["B02018_006E"]["label"].endswith("!!Mongolian")
    source = work / "source-data"
    dist = work / "dist"
    source.mkdir()
    dist.mkdir()
    scripts = work / "scripts"
    shutil.copytree(SCRIPT, scripts)
    write_json(source / "vars.json", {"variables": variables})
    transfer = [(pums_state(target, state), work / f"csv_p{state}.zip") for state in pums.STATES]
    transfer.extend([
        (cbsa_archive(target), source / "geo.zip"),
        (f"{CENSUS}/geo/docs/maps-data/data/rel2020/2020_Census_Tract_to_2020_PUMA.txt", work / "tract-puma.csv"),
        (f"{CENSUS}/programs-surveys/metro-micro/geographies/reference-files/2023/delineation-files/list1_2023.xlsx", work / "cbsa.xlsx"),
        (f"{CENSUS}/programs-surveys/acs/tech_docs/pums/data_dict/PUMS_Data_Dictionary_{target-4}-{target}.txt", work / "dictionary.txt"),
        *((summary_file(target, table), work / f"{table}.dat") for table in ("b05006", "b02018", "b01003")),
    ])
    with ThreadPoolExecutor(max_workers=10) as workers:
        list(workers.map(lambda item: download(*item), transfer))
    dictionary = (work / "dictionary.txt").read_text(encoding="utf-8-sig", errors="replace")
    assert re.search(r"(?mi)^\s*219\s+\.Kyrgyzstan", dictionary)
    assert re.search(r"(?mi)^NATIVITY[^\n]*\nNativity\s+1\s+\.Native\s+2\s+\.Foreign born", dictionary)
    for table in ("b05006", "b02018", "b01003"):
        with (work / f"{table}.dat").open() as full, (source / f"{table}.dat").open("w") as out:
            out.write(next(full))
            for line in full:
                if line.startswith(("0100000US|", "310")):
                    out.write(line)
    period = f"{target - 4}–{target}"
    status = {"edition": target, "period": period, "source": "U.S. Census ACS 5-year",
              "kyrgyzstan": {"source": "U.S. Census ACS 5-year PUMS", "verifiedAt": date.today().isoformat()}}
    write_json(dist / "data-status.json", {"us": status})
    write_json(dist / "data.json", {"referenceDate": f"{target-4}-01-01/{target}-12-31", "verifiedAt": date.today().isoformat()})
    run(scripts / "prepare-kyrgyzstan.py", work, "--year", target)
    run(scripts / "prepare.py")
    updated = json.loads((dist / "data.json").read_text())
    assert {c["id"] for c in updated["countries"]} == {c["id"] for c in US["countries"]}
    assert next(m for m in updated["metros"] if m["id"] == "16980")["values"]["kyrgyzstan"][0] > 0
    return updated, status


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.workbooks = []
    def handle_starttag(self, tag, attributes):
        if tag != "a":
            return
        url = urljoin(UN, dict(attributes).get("href", ""))
        path = urlsplit(url)
        match = re.search(r"(\d{4}).*ims.*stock.*destination.*origin.*\.xlsx$", path.path, re.I)
        if path.hostname in {"www.un.org", "population.un.org"} and match:
            self.workbooks.append((int(match[1]), url))


def update_world(snapshot, work):
    previous = snapshot["world"]
    with open_url(UN) as response:
        links = Links()
        links.feed(response.read().decode())
    assert links.workbooks, "UN data workbook link was not found"
    year, url = max(links.workbooks)
    if year <= previous["year"]:
        return None
    path = work / "world.xlsx"
    download(url, path)
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = iter(workbook["Table 1"].values)
    header = next(row for row in rows if row[0] == "Index" and year in row)
    assert header[4:7:2] == ("Location code of destination", "Location code of origin")
    column = header.index(year)
    countries = {int(c["id"]): dict(c) for c in previous["countries"]}
    raw = {}
    for row in rows:
        dest, origin, value = row[4], row[6], row[column]
        if isinstance(dest, int) and isinstance(origin, int) and value is not None:
            assert (origin, dest) not in raw
            assert isinstance(value, int) and value >= 0
            raw[origin, dest] = value
    workbook.close()
    pairs = {}
    for code, c in countries.items():
        c["emigrants"] = raw.get((code, 900))
        c["immigrants"] = raw[(900, code)]
        if c["emigrants"] is not None:
            outgoing = {str(dest): raw[code, dest] for dest in countries if dest != code and (code, dest) in raw}
            assert sum(outgoing.values()) <= c["emigrants"] + 249
            pairs[str(code)] = outgoing
    assert sum(map(len, pairs.values())) > 7000
    reference = f"{year}-07-01"
    source = f"United Nations DESA, International Migrant Stock {year}, Table 1"
    return (dict(previous, year=year, countries=list(countries.values()), pairs=pairs,
                 referenceDate=reference, verifiedAt=date.today().isoformat(), source=source),
            {"edition": year, "referenceDate": reference, "source": source})


def refresh():
    target = ROOT / "latest.json"
    if target.exists():
        snapshot = json.loads(target.read_text())
    else:
        snapshot = {"us": json_url(SITE + "data.json"), "world": json_url(SITE + "world-data.json"),
                    "status": json_url(SITE + "data-status.json")}
    failed = []
    with TemporaryDirectory() as temporary:
        for name, update in (("us", update_us), ("world", update_world)):
            try:
                result = update(snapshot, Path(temporary))
            except Exception as error:
                print(f"{name} source check failed: {error}", file=sys.stderr)
                failed.append(name)
                continue
            if result:
                snapshot[name], snapshot["status"][name] = result
                snapshot["status"]["checkedAt"] = date.today().isoformat()
            snapshot["status"].setdefault("sourceChecks", {})[name] = date.today().isoformat()
    snapshot["status"]["independentScheduler"] = True
    path = target.with_suffix(".tmp")
    write_json(path, snapshot)
    os.replace(path, target)
    if failed:
        print("::warning::Population source check failed: " + ", ".join(failed))
        sys.exit(2)


if __name__ == "__main__":
    refresh()
