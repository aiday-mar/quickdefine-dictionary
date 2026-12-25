#!/usr/bin/env python3
"""Checks that a built dictionary is complete and readable, and describes it as JSON.

Usage: python3 check_dictionary.py es es.qdict es.json

Fails when the source has changed so much that the dictionary would be of no use.
"""
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

HEADER = struct.Struct(">8s5i")


def check(language, path):
    data = Path(path).read_bytes()
    magic, block_count, packed_index, index_size, packed_common, common_size = HEADER.unpack_from(data)
    assert magic == b"QDICT002", f"unknown format {magic}"
    offset = HEADER.size

    def unpack(packed_size, size):
        nonlocal offset
        text = zlib.decompress(data[offset:offset + packed_size], -15)
        assert len(text) == size, f"{len(text)} bytes instead of {size}"
        offset += packed_size
        return text.decode()

    index = [line.split("\t") for line in unpack(packed_index, index_size).splitlines()]
    assert len(index) == block_count, f"{len(index)} blocks in the index instead of {block_count}"
    common = unpack(packed_common, common_size).split("\n")

    texts = {}
    for _, packed_size, size in index:
        for record in ("\n" + unpack(int(packed_size), int(size))).split("\n=")[1:]:
            word, _, text = record.partition("\n")
            assert word not in texts, f"{word} is there twice"
            texts[word] = text
    assert offset == len(data), "there is something after the last block"

    minimum = language["minimumWords"]
    assert len(texts) >= minimum, f"only {len(texts):,} words, expected at least {minimum:,}"
    assert len(common) >= 50_000, f"only {len(common):,} common words"
    assert all(word in texts for word in common), "a common word is not in the dictionary"
    for word in language["expected"]:
        assert re.search(r"^0", texts.get(word, ""), re.MULTILINE), f"{word} has no meaning"
        assert word in common, f"{word} is not a common word"
    for what, pattern in {"pronunciations": r"^#[^\n]*\t[^\n]", "examples": r"^>"}.items():
        having = sum(1 for word in common if re.search(pattern, texts[word], re.MULTILINE))
        # Few in Spanish, where most examples are quotations, which are left out.
        assert having >= len(common) / 100, f"only {having:,} common words have {what}"

    return {
        "code": language["code"],
        "name": language["name"],
        "file": Path(path).name,
        "words": len(texts),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "source": language["source"],
    }


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    languages = json.loads(Path(__file__).with_name("languages.json").read_text())
    description = check(next(it for it in languages if it["code"] == sys.argv[1]), sys.argv[2])
    Path(sys.argv[3]).write_text(json.dumps(description, indent=2) + "\n")
    print(json.dumps(description, indent=2))
