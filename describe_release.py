#!/usr/bin/env python3
"""Writes dictionaries.json and the release notes from what check_dictionary.py found.

Usage: python3 describe_release.py <folder with the .json files> <notes file>
"""
import json
import sys
from pathlib import Path

folder, notes = Path(sys.argv[1]), Path(sys.argv[2])
codes = [language["code"] for language in json.loads(Path(__file__).with_name("languages.json").read_text())]
dictionaries = [json.loads((folder / f"{code}.json").read_text()) for code in codes]
(folder / "dictionaries.json").write_text(json.dumps(dictionaries, indent=2) + "\n")

lines = ["| Language | File | Words | Bytes | SHA-256 |", "|---|---|---|---|---|"]
lines += [
    f"| {it['name']} | {it['file']} | {it['words']:,} | {it['bytes']:_} | `{it['sha256']}` |" for it in dictionaries
]
lines += [
    "",
    "Made from [Wiktionary](https://www.wiktionary.org/), as extracted by [kaikki.org](https://kaikki.org/). "
    "The text is available under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).",
]
notes.write_text("\n".join(lines) + "\n")
