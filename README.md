This repository contains tools to download, convert and upload scenarios from the annual Delta Green Shotgun Scenario Contest.
The scenarios are archived on the [Fairfield Project](https://fairfieldproject.wikidot.com/shotgun-scenarios) wiki.

You need Python and the dependencies in the `requirements.txt` file.

Everything is done with the `shotgun.py` script, in three steps.
All files of a contest year are stored in `scenarios/<year>/`.

## 1. Download
```
python shotgun.py download --year <year> --contest-doc <contest-doc-url>
```
All scenarios are downloaded in HTML format to `scenarios/<year>/html/`.
Additionally, the file `scenarios/<year>/scenarios.tsv` is created, containing metadata for each scenario (name, title, URL, author, teaser).
Sometimes the contest document is incorrectly parsed, due to inconsistent formatting.
This can lead to mistakes in the metadata. It is recommended to inspect the metadata file and fix such issues manually.
Use `--force` to overwrite an existing metadata file.

## 2. Convert
```
python shotgun.py convert --year <year>
```
Converts the scenarios to Wikidot markup in `scenarios/<year>/markdown/`.
Embedded images are extracted, resized and saved next to the scenarios.

You can also convert a single scenario with `python convert_scenario.py <html-file> <markdown-file>`.

## 3. Upload
```
python shotgun.py upload --year <year> --dry-run
python shotgun.py upload --year <year>
```
Creates a wiki page for each scenario, uploads images and adds the tag `shotgun_scenario`.
The page names are derived from the titles. If a page already exists, the year is appended to the name.
Use `--dry-run` to only show the page names, without changing the wiki.

You need to provide your credentials (username and password) for the wiki in the `config.json` file.
You will also need Firefox and the GeckoDriver. These are used by Selenium for the automated upload.

Uploaded pages are recorded in `scenarios/<year>/pages.tsv`, so an interrupted upload can be continued by running the command again.
Pages whose upload was interrupted are reported and have to be checked manually.

After the upload, two files are written:
- `scenarios/<year>/index.wd`: the section for the [scenario index](https://fairfieldproject.wikidot.com/shotgun-scenarios), to paste manually
- `scenarios/<year>/database.tsv`: the bulk upload file for the [DG Scenario Database](https://dg-scenario-database.com/), the tags column is empty
