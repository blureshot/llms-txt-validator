# llms-txt-validator

Checks `/llms.txt` and `/llms-full.txt` files against the format described at [llmstxt.org](https://llmstxt.org/), estimates how many tokens they take in a model's context window, and can request every linked URL to find pages that went missing. Runs as a command line tool or as a GitHub Action, so a broken file fails CI before it ships.

One Python file, standard library only, Python 3.8 or newer. It reads and reports. It does not write or rewrite your file.

## Run it locally

```bash
curl -O https://raw.githubusercontent.com/blureshot/llms-txt-validator/v1.0.0/llms_txt_validator.py

python3 llms_txt_validator.py public/llms.txt
python3 llms_txt_validator.py https://example.com/llms.txt --check-links
python3 llms_txt_validator.py llms.txt llms-full.txt --max-tokens 100000 --format json
```

Or install it from the tag: `pip install git+https://github.com/blureshot/llms-txt-validator@v1.0.0`, then run `llms-txt-validator`.

Output for [tests/fixtures/broken_links.txt](tests/fixtures/broken_links.txt):

```
llms.txt: FAIL (3 errors, 2 warnings)
  title: Broken | sections: 1 | links: 2 | 244 bytes, ~61 tokens
  llms.txt:7 error [broken-link] Malformed markdown link: [Missing paren](https://example.com/a.md
  llms.txt:8 error [empty-url] Link has an empty URL
  llms.txt:9 warning [list-item-no-link] List item in a file list does not start with [name](url)
  llms.txt:10 error [broken-link] Malformed markdown link: [Space url](https://example.com/a b.md)
  llms.txt:11 warning [notes-separator] Notes after a link should follow a colon: [name](url): notes
```

Exit codes: `0` no errors, `1` errors found (or warnings with `--strict`), `2` a file or URL could not be read.

## Docker

A small image (python:3.12-slim, no extra packages) is published to GitHub Container Registry:

```sh
docker run --rm ghcr.io/blureshot/llms-txt-validator https://example.com/llms.txt
docker run --rm -v "$PWD:/work" ghcr.io/blureshot/llms-txt-validator llms.txt llms-full.txt
```

## Use it in a workflow

```yaml
name: llms-txt-check
on:
  push:
    paths: ["public/llms.txt", "public/llms-full.txt"]
  schedule:
    - cron: "17 6 * * 1"
  workflow_dispatch:
jobs:
  llms-txt:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - id: llms
        uses: blureshot/llms-txt-validator@v1
        with:
          files: |
            public/llms.txt
            public/llms-full.txt
          check-links: true
          max-tokens: 100000
```

A full example is in [examples/llms-txt-check.yml](examples/llms-txt-check.yml). The report table goes to the job summary, and every issue shows up as an annotation on the right line of the file. `files` also accepts URLs, so you can check the deployed file after a release.

| Input | Default | Meaning |
|---|---|---|
| `files` | `llms.txt` | Paths or URLs, separated by spaces, commas or new lines |
| `check-links` | `false` | Request every link, fail on 4xx, 5xx and network errors |
| `strict` | `false` | Fail on warnings too |
| `max-tokens` | | Warn when the estimate is above this number |
| `timeout` | `10` | Network timeout in seconds |

Outputs: `errors`, `warnings`, `tokens`.

## What is checked

The format: one H1 with the project name (the only required part), then an optional `>` blockquote summary, optional free text, and H2 sections whose content is a list of links in the form `- [name](url): optional notes`. A section called `Optional` holds links a reader can skip when context is short.

| Code | Level | Meaning |
|---|---|---|
| `missing-h1`, `h1-not-first`, `multiple-h1`, `h1-empty` | error | Title is missing, not first, repeated or empty |
| `broken-link` | error | A list item starts with `[` but is not a valid markdown link (unclosed bracket, space in the URL) |
| `empty-url`, `url-no-host`, `url-whitespace` | error | Link target is empty or not a usable URL |
| `html-content` | error | The file is an HTML page, usually a 404 page or the app shell served at that path |
| `unclosed-fence`, `empty-file` | error | Code block never closed, file has no content |
| `link-status`, `link-unreachable` | error | With `--check-links`: link answers 4xx or 5xx, or cannot be reached |
| `missing-summary`, `no-sections` | warning | Recommended parts are missing |
| `empty-section` | warning | An H2 section without any links (prose only or empty) |
| `list-item-no-link`, `non-list-line` | warning | Plain text mixed into a section that lists links |
| `notes-separator` | warning | Notes after a link without the `: ` separator |
| `relative-url`, `url-scheme` | warning | Relative link or a scheme other than http and https |
| `duplicate-url`, `duplicate-section`, `deep-heading` | warning | Repeated links or titles, H3 and deeper inside link lists |
| `token-budget`, `content-type`, `bom` | warning | Above `--max-tokens`, served as HTML, byte order mark at the start |

Files named `llms-full.txt` (or any file with `--full`) hold the full text of the docs, so only the title, HTML and code fence checks apply there.

Relative links are resolved against the file URL when you check a URL, so `--check-links` still requests them.

## Token estimate

The estimate is the character count divided by 4, rounded up. That is close for English prose and markdown with most current tokenizers, but every model counts differently. Use it to see whether a file fits in a context window at all, not for billing.

Link checks send a `HEAD` request first and fall back to `GET` when a server refuses `HEAD`. Requests run 8 at a time by default (`--workers`).

## Writing the file itself

This tool only checks a file you already have. If you also want the pages that file links to, written and kept up to date for search and AI answers, [Abygen](https://abygen.com/?utm_source=github&utm_campaign=llms-txt-validator) writes fact-checked articles and AI-ready data pages for B2B sites. Its notes on how AI search picks sources are at [abygen.com/geo-ai-search-content/](https://abygen.com/geo-ai-search-content/?utm_source=github&utm_campaign=llms-txt-validator).

## Tests

```bash
python -m unittest discover -s tests -v
```

The network tests start a local HTTP server, so they run offline.

## License

MIT
