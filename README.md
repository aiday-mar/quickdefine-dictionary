# QuickDefine dictionaries

The dictionaries that the QuickDefine app downloads, so that it can look up words without a connection. There is one file
per language, with definitions in that same language. They are attached to the
[releases](https://github.com/aiday-mar/quickdefine-dictionary/releases).

## Making a new version

1. Open [Build dictionaries](https://github.com/aiday-mar/quickdefine-dictionary/actions/workflows/build.yml) and choose
   **Run workflow**. The version is today's date unless you enter another one.
   From a terminal: `mise run release`, or `mise run release <version>`.
2. GitHub downloads the latest data, builds and checks every language, and publishes a release. If one language fails,
   nothing is released.
3. To use it in the app, put the version, sizes and checksums from the release notes in `availableDictionaries` in the
   app's `DictionaryStore.kt`.

Don't replace the files of a release: apps that were installed earlier still download them and compare the checksums.

## Adding a language

Add it to [languages.json](./languages.json). The data has to come from the Wiktionary written in that language, see
[the list](https://kaikki.org/dictionary/rawdata.html). `minimumWords` and `expected`, a few everyday words, are what
[check_dictionary.py](./check_dictionary.py) uses to notice a broken file.

## Building on your own computer

With [mise](https://mise.jdx.dev/), which installs the same tools that GitHub uses:

```
mise trust && mise install
mise run build es
```

This downloads the source to `sources`, and builds and checks `out/es.qdict`. The file format is described in
[build_dictionary.py](./build_dictionary.py).

## Source and license

The dictionaries are made from [Wiktionary](https://www.wiktionary.org/), as extracted by
[kaikki.org](https://kaikki.org/) with [wiktextract](https://github.com/tatuylonen/wiktextract). They are shortened:
only the meanings, one example and the synonyms for each, the part of speech, the gender of nouns and one pronunciation are kept. The text is by the
contributors of Wiktionary and available under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), and so are the dictionaries.
