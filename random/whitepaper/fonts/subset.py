#!/usr/bin/env python3
"""Makes the fonts of the whitepaper: Latin and Cyrillic subsets of Source
Sans 3 and Source Code Pro (Adobe, SIL Open Font License 1.1), as WOFF2.

Usage: subset.py <dir with SourceSans3-*.ttf and SourceCodePro-*.ttf> <output dir>

The sources are the TTF files of the releases of
https://github.com/adobe-fonts/source-sans (3.052R) and
https://github.com/adobe-fonts/source-code-pro (2.042R). A subset is a
modified version, which the license does not let carry the reserved name
"Source", so the files are renamed to "Paper Sans" and "Paper Mono".

Needs fonttools and brotli.
"""

import os
import sys

from fontTools import subset
from fontTools.ttLib import TTFont

# Cyrillic: the dataset is of a Russian service, so its values come up in the
# queries and in the rows of the failures.
CYRILLIC = "U+0400-045F,U+0490-0491"
TEXT = ("U+0020-007E,U+00A0-017F,U+2010-2015,U+2018-201E,U+2020-2022,U+2026,U+2030,U+2032-2033,"
        "U+2039-203A,U+20AC,U+2190-2193,U+2212,U+2248,U+2260,U+2264-2265,U+221E,U+25A0,U+25CF," + CYRILLIC)
CODE = "U+0020-007E,U+00A0-00FF,U+2010-2015,U+2018-201E,U+2022,U+2026,U+2190-2193,U+2212,U+2264-2265," + CYRILLIC
FONTS = [
    ("SourceSans3-Regular.ttf", "PaperSans-Regular.woff2", "Paper Sans", "Regular", TEXT),
    ("SourceSans3-Semibold.ttf", "PaperSans-Semibold.woff2", "Paper Sans", "Semibold", TEXT),
    ("SourceSans3-Bold.ttf", "PaperSans-Bold.woff2", "Paper Sans", "Bold", TEXT),
    ("SourceCodePro-Regular.ttf", "PaperMono-Regular.woff2", "Paper Mono", "Regular", CODE),
    ("SourceCodePro-Semibold.ttf", "PaperMono-Semibold.woff2", "Paper Mono", "Semibold", CODE),
]


def main(source, output):
    os.makedirs(output, exist_ok=True)
    for ttf, woff2, family, style, unicodes in FONTS:
        path = os.path.join(output, woff2)
        subset.main([os.path.join(source, ttf), f"--unicodes={unicodes}",
                     "--layout-features=kern,liga,tnum,lnum,pnum,zero,case,ccmp,locl,mark,mkmk",
                     "--flavor=woff2", "--no-hinting", "--desubroutinize", "--name-IDs=1,2,3,4,6",
                     f"--output-file={path}"])
        font = TTFont(path)
        postscript = family.replace(" ", "") + "-" + style
        for record in font["name"].names:
            record.string = {1: family, 2: style, 3: postscript, 4: f"{family} {style}", 6: postscript}[record.nameID]
        font.flavor = "woff2"
        font.save(path)
        print(woff2, os.path.getsize(path))


if __name__ == "__main__":
    main(*sys.argv[1:])
