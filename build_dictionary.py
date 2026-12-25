#!/usr/bin/env python3
"""Builds a dictionary that the app can download from Wiktionary data.

Usage:
    curl -LO https://kaikki.org/dictionary/downloads/es/es-extract.jsonl.gz
    python3 build_dictionary.py es es-extract.jsonl.gz es.qdict

The sources of all languages are in languages.json.

Keeps what the app shows: every meaning, its first example, and the first pronunciation.

File format, read by DictionaryReader.kt (integers are big-endian, 32 bits):
    "QDICT002", block count, compressed index size, index size, compressed common words size,
    common words size, index, common words, blocks
The index, the common words and each block are UTF-8 text, compressed separately (raw deflate). The
common words are for suggestions and corrections, one per line, best first. The index has a line
"<key of the first word>\t<compressed size>\t<size>" per block. Words are sorted by their key (see
sort_key), and words with the same key are always in the same block. The lines of a block:
    =word
    #part of speech\tpronunciation
    0meaning, or ~meaning if it only says which word this is a form of
    1meaning nested in the one above it, and so on for deeper levels
    >example of the meaning above it
"""
import gzip
import hashlib
import json
import re
import struct
import sys
import zlib
from collections import Counter, defaultdict

BLOCK_SIZE = 64 * 1024
MAGIC = b"QDICT002"
COMMON_WORDS = 100_000

TOKEN = re.compile(r"[^\W\d_]+(?:['\u2019-][^\W\d_]+)*")

PARTS_OF_SPEECH = {
    "adj": "adjective", "adv": "adverb", "conj": "conjunction", "det": "determiner", "intj": "interjection",
    "num": "numeral", "postp": "postposition", "prep": "preposition",
    "prep_phrase": "prepositional phrase", "pron": "pronoun", "punct": "punctuation mark", "adv_phrase": "adverb",
}


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


def sort_key(word):
    """Must match dictionaryKey() in DictionaryReader.kt."""
    return word.lower().replace("\u2019", "'")


def first_example(sense):
    for example in sense.get("examples", ()):
        # Quotations come with a reference, and are often long or in old spelling.
        if example.get("type") != "quotation" and "ref" not in example and example.get("text"):
            return clean(example["text"])
    return None


class Meaning:
    def __init__(self, text):
        self.text, self.example, self.is_form, self.nested = text, None, False, {}


def meanings(entry):
    """The meanings of an entry as a tree: a sense lists the glosses of the meanings it is nested in."""
    root = {}
    for sense in entry.get("senses", ()):
        glosses = [clean(g) for g in sense.get("raw_glosses") or sense.get("glosses") or ()]
        glosses = [g for g in glosses if g]
        siblings, meaning = root, None
        for gloss in glosses:
            meaning = siblings.setdefault(gloss, Meaning(gloss))
            siblings = meaning.nested
        if meaning:
            meaning.example = meaning.example or first_example(sense)
            meaning.is_form = "form-of" in sense.get("tags", ())
    return root


def write_meanings(siblings, level, lines):
    for meaning in siblings.values():
        lines.append(("~" if level == 0 and meaning.is_form else str(min(level, 9))) + meaning.text)
        if meaning.example:
            lines.append(">" + meaning.example)
        write_meanings(meaning.nested, level + 1, lines)


def part_of_speech_name(entry):
    # Only the Wiktionaries in other languages have titles, which are in that language.
    return clean(entry.get("pos_title") or PARTS_OF_SPEECH.get(entry["pos"], entry["pos"].replace("_", " ")))


def entry_lines(entry):
    tree = meanings(entry)
    if not tree:
        return None
    pronunciation = next((clean(s["ipa"]) for s in entry.get("sounds", ()) if s.get("ipa")), "")
    lines = [f"#{part_of_speech_name(entry)}\t{pronunciation}"]
    write_meanings(tree, 0, lines)
    return "\n".join(lines) + "\n"


def common_words(words):
    """The words to suggest, best first. What is common shows in how many other entries mention it."""
    pairs = {word for word in words if word.count(" ") == 1}
    mentions = Counter()
    for word, text in words.items():
        mentioned = Counter()
        for line in text.split("\n"):
            if not line or line[0] in "#~":
                continue
            weight = 3 if line[0] == ">" else 1  # Examples are closer to everyday language.
            tokens = TOKEN.findall(line[1:])
            found = tokens + [f"{a} {b}" for a, b in zip(tokens, tokens[1:]) if f"{a} {b}" in pairs]
            for token in found:
                mentioned[token] = max(mentioned[token], weight)
        mentioned.pop(word, None)
        mentions.update(mentioned)

    best = {}
    for word, text in words.items():
        count = len(re.findall(r"^\d", text, re.MULTILINE))
        if not mentions[word] and count < 2:
            continue
        score = (mentions[word] + 2 * min(count, 20)) / len(word) ** 0.5
        if not count:
            score *= 0.3  # "houses" after "house".
        if " " in word:
            score *= 0.3  # Many are words that just often follow each other, like "run by".
        # Of "house" and the surname "House", only one is of use.
        key = word.lower()
        if key not in best or (score, word) > best[key]:
            best[key] = (score, word)
    ranked = sorted(best.values(), key=lambda item: (-item[0], item[1]))
    return [word for _, word in ranked[:COMMON_WORDS]]


def compress(data):
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15, 9)
    return compressor.compress(data) + compressor.flush()


def read_words(language, source):
    """The text about each word, without the word itself."""
    words = defaultdict(list)
    with gzip.open(source, "rt", encoding="utf-8") as lines:
        for line in lines:
            entry = json.loads(line)
            if entry.get("lang_code") != language:
                continue  # A Wiktionary also has words of other languages, and redirects.
            text = entry_lines(entry)
            if text:
                words[clean(entry["word"])].append(text)
    return {word: "".join(texts) for word, texts in words.items()}


def write_dictionary(words, target):
    by_key = defaultdict(list)
    for word in words:
        by_key[sort_key(word)].append(word)

    index, blocks, block, first_key = [], [], bytearray(), None

    def finish_block():
        blocks.append(compress(bytes(block)))
        index.append(f"{first_key}\t{len(blocks[-1])}\t{len(block)}\n")
        block.clear()

    # Kotlin compares strings by UTF-16 code unit.
    for key in sorted(by_key, key=lambda k: k.encode("utf-16-be")):
        text = "".join(f"={word}\n" + words[word] for word in sorted(by_key[key])).encode()
        if block and len(block) + len(text) > BLOCK_SIZE:
            finish_block()
        if not block:
            first_key = key
        block += text
    finish_block()

    raw_index = "".join(index).encode()
    packed_index = compress(raw_index)
    raw_common = "\n".join(common_words(words)).encode()
    packed_common = compress(raw_common)
    with open(target, "wb") as out:
        out.write(MAGIC + struct.pack(
            ">iiiii", len(blocks), len(packed_index), len(raw_index), len(packed_common), len(raw_common)))
        out.write(packed_index)
        out.write(packed_common)
        out.writelines(blocks)
    with open(target, "rb") as built:
        data = built.read()
    print(f"{len(words):,} words in {len(blocks):,} blocks")
    print(f"bytes: {len(data)}\nsha256: {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    write_dictionary(read_words(sys.argv[1], sys.argv[2]), sys.argv[3])
