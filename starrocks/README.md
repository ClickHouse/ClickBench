[StarRocks](https://starrocks.com) is the next-generation data platform designed to make data-intensive real-time analytics fast and easy.

## The load of a file over 100 GiB

StarRocks is not capable of loading a file larger than 100 GiB with a stream load: the BE refuses a request whose body is over `streaming_load_max_mb` (102400 by default) with `body size ... exceed limit`. The refusal comes with the HTTP status 200 and `"Status": "Fail"` in the answer.

The original dataset (`hits.tsv`, 75 GB) is under the limit, and `load` sends it in one request. The dataset of one billion rows of the [randomized benchmark](../random/README.md) (760 GB) is not: StarRocks did not load a single row of it, and the queries ran on an empty table.

As a workaround, `load` sends a file over the limit in pieces of 25 GiB, cut at the ends of lines, one stream load after another, and it fails unless every answer reports that the data is loaded.
