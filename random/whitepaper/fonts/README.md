# The fonts of the whitepaper

`PaperSans-*.woff2` and `PaperMono-*.woff2` are Latin subsets of
[Source Sans 3](https://github.com/adobe-fonts/source-sans) (release 3.052R) and
[Source Code Pro](https://github.com/adobe-fonts/source-code-pro) (release
2.042R) by Adobe, under the SIL Open Font License 1.1 (`OFL-source-sans.txt`,
`OFL-source-code-pro.txt`).

A subset is a modified version of a font, and the license reserves the name
"Source" for the unmodified ones, so the files carry other names: "Paper Sans"
and "Paper Mono". They are embedded into every document (about 90 KB), which
makes a document one file that needs no network.

`subset.py <dir with the TTF files of the releases> <output dir>` makes them
again (it needs `fonttools` and `brotli`).
