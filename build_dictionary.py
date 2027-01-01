#!/usr/bin/env python3
"""Builds a dictionary that the app can download from Wiktionary data.

Usage:
    curl -LO https://kaikki.org/dictionary/downloads/es/es-extract.jsonl.gz
    python3 build_dictionary.py es es-extract.jsonl.gz es.qdict

The sources of all languages are in languages.json.

Keeps what the app shows: every meaning, its first example, the first pronunciation, and the gender
of nouns, which the app needs for their articles. Also the synonyms of
each meaning, which the app accepts when the user practices a word.

File format, read by DictionaryReader.kt (integers are big-endian, 32 bits):
    "QDICT002", block count, compressed index size, index size, compressed common words size,
    common words size, index, common words, blocks
The index, the common words and each block are UTF-8 text, compressed separately (raw deflate). The
common words are for suggestions and corrections, one per line, best first. The index has a line
"<key of the first word>\t<compressed size>\t<size>" per block. Words are sorted by their key (see
sort_key), and words with the same key are always in the same block. The lines of a block:
    =word
    #part of speech\tpronunciation
    %gender of the German or French noun above it: some of "m", "f" and "n", in German the usual one
        first, and "p" if it has no singular. Nothing if it is unknown. Releases before 2027 don't have these lines.
    0meaning, or ~meaning if it only says which word this is a form of
    1meaning nested in the one above it, and so on for deeper levels
    >example of the meaning above it
    +synonym\tanother synonym of the meaning above it, which releases before 2027 don't have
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
MAX_SYNONYMS = 12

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


def sense_numbers(index):
    """The numbers in "1, 3\u20135" or "2a", as the Wiktionaries write which meanings a synonym is for."""
    numbers = set()
    for part in str(index).split(","):
        bounds = [int(n) for n in re.findall(r"\d+", part)]
        if bounds:
            numbers.update(range(bounds[0], min(bounds[-1], bounds[0] + 50) + 1))
    return numbers


def synonyms_by_sense(entry):
    """The synonyms of each sense of an entry, in the same order as the senses."""
    senses = entry.get("senses", ())
    found = [[s.get("word") for s in sense.get("synonyms", ())] for sense in senses]
    for synonym in entry.get("synonyms", ()):
        numbers = sense_numbers(synonym.get("sense_index", ""))
        for position, sense in enumerate(senses):
            own_numbers = sense_numbers(sense.get("sense_index") or position + 1)
            # Without a number, it is only clear which meaning is meant if there is no other, or if it is repeated.
            if numbers & own_numbers if numbers else (
                    len(senses) == 1 or synonym.get("sense") in sense.get("glosses", ()) and synonym.get("sense")):
                found[position].append(synonym.get("word"))
    return [usable_synonyms(words, entry["word"]) for words in found]


def usable_synonyms(words, word):
    # Some are notes, or lead to a page such as "Thesaurus:large".
    cleaned = [clean(w) for w in words if w and not re.search(r"[:()\[\]{}\u2026]", w)]
    return [w for w in dict.fromkeys(cleaned) if w and w != word][:MAX_SYNONYMS]


class Meaning:
    def __init__(self, text):
        self.text, self.example, self.is_form, self.synonyms, self.nested = text, None, False, [], {}


def meanings(entry):
    """The meanings of an entry as a tree: a sense lists the glosses of the meanings it is nested in."""
    root = {}
    for sense, synonyms in zip(entry.get("senses", ()), synonyms_by_sense(entry)):
        glosses = [clean(g) for g in sense.get("raw_glosses") or sense.get("glosses") or ()]
        glosses = [g for g in glosses if g]
        siblings, meaning = root, None
        for gloss in glosses:
            meaning = siblings.setdefault(gloss, Meaning(gloss))
            siblings = meaning.nested
        if meaning:
            meaning.example = meaning.example or first_example(sense)
            meaning.is_form = "form-of" in sense.get("tags", ())
            meaning.synonyms = list(dict.fromkeys(meaning.synonyms + synonyms))[:MAX_SYNONYMS]
    return root


def write_meanings(siblings, level, lines):
    for meaning in siblings.values():
        lines.append(("~" if level == 0 and meaning.is_form else str(min(level, 9))) + meaning.text)
        if meaning.example:
            lines.append(">" + meaning.example)
        if meaning.synonyms:
            lines.append("+" + "\t".join(meaning.synonyms))
        write_meanings(meaning.nested, level + 1, lines)


def gender(entry, language):
    """The gender of a noun as in the file, or None if the app doesn't need it."""
    # The Spanish Wiktionary names it in the part of speech, and English has none. Names have no article.
    if language not in ("de", "fr") or entry["pos"] != "noun":
        return None
    tags = entry.get("tags", ())
    genders = "".join(tag[0] for tag in ("masculine", "feminine", "neuter") if tag in tags)
    if all("form-of" in sense.get("tags", ()) for sense in entry.get("senses", ())):
        return ""
    if language == "fr":
        return genders + "p" if genders and "plural" in tags and not {"singular", "invariable"} & set(tags) else genders
    singular = [form for form in entry.get("forms", ())
                if form["form"] == entry["word"] and {"nominative", "singular"} <= set(form.get("tags", ()))]
    # "Beamter" is only right without an article, as it is "der Beamte".
    if singular and not any(form.get("article") for form in singular) and any(
            "ohne Artikel" in tag for form in singular for tag in form.get("raw_tags", ())):
        return ""
    # The usual article comes first: "die/der/das Butter".
    articles = [form.get("article") for form in singular]
    usual = [{"der": "m", "die": "f", "das": "n"}.get(article) for article in articles]
    genders = "".join(sorted(genders, key=lambda letter: usual.index(letter) if letter in usual else len(usual)))
    is_plural = not singular and any(
        form["form"] == entry["word"] and form.get("article") == "die" and {"nominative", "plural"} <= set(form.get("tags", ()))
        for form in entry.get("forms", ()))
    return genders or ("p" if is_plural else "")


def part_of_speech_name(entry):
    # Only the Wiktionaries in other languages have titles, which are in that language.
    return clean(entry.get("pos_title") or PARTS_OF_SPEECH.get(entry["pos"], entry["pos"].replace("_", " ")))


def entry_lines(entry, language):
    tree = meanings(entry)
    if not tree:
        return None
    pronunciation = next((clean(s["ipa"]) for s in entry.get("sounds", ()) if s.get("ipa")), "")
    lines = [f"#{part_of_speech_name(entry)}\t{pronunciation}"]
    noun_gender = gender(entry, language)
    if noun_gender is not None:
        lines.append("%" + noun_gender)
    write_meanings(tree, 0, lines)
    return "\n".join(lines) + "\n"


def common_words(words):
    """The words to suggest, best first. What is common shows in how many other entries mention it."""
    pairs = {word for word in words if word.count(" ") == 1}
    mentions = Counter()
    for word, text in words.items():
        mentioned = Counter()
        for line in text.split("\n"):
            if not line or line[0] in "#%~+":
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
            text = entry_lines(entry, language)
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
