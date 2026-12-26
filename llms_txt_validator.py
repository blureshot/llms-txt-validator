#!/usr/bin/env python3
"""Validate /llms.txt and /llms-full.txt files against the llmstxt.org format.

Standard library only. Reads a local file or an http(s) URL, reports errors and
warnings with line numbers, estimates the token size, and can check that every
linked URL answers.
"""
import argparse
import concurrent.futures
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

__version__ = "1.0.0"

USER_AGENT = "llms-txt-validator/%s (+https://github.com/blureshot/llms-txt-validator)" % __version__

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
LIST_ITEM_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
FILE_LINK_RE = re.compile(r"^\[(?P<name>[^\]]+)\]\((?P<url>[^)\s]*)(?:\s+\"[^\"]*\")?\)(?P<rest>.*)$")
INLINE_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
HTML_TAG_RE = re.compile(r"<\s*(html|head|body|div|script|meta|!doctype)\b", re.I)

ERROR = "error"
WARNING = "warning"


class Issue(object):
    def __init__(self, level, code, message, line=None):
        self.level = level
        self.code = code
        self.message = message
        self.line = line

    def as_dict(self):
        return {"level": self.level, "code": self.code, "message": self.message, "line": self.line}


def estimate_tokens(text):
    """Rough token count for English text and markdown: about 4 characters per token.

    Real tokenizers differ by model; treat the result as an order of magnitude.
    """
    if not text:
        return 0
    return int(math.ceil(len(text) / 4.0))


def _check_url(url, line, issues, base_url=None):
    if not url:
        issues.append(Issue(ERROR, "empty-url", "Link has an empty URL", line))
        return None
    if " " in url:
        issues.append(Issue(ERROR, "url-whitespace", "URL contains a space: %s" % url, line))
        return None
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme in ("http", "https"):
        if not parsed.netloc:
            issues.append(Issue(ERROR, "url-no-host", "URL has no host: %s" % url, line))
            return None
        return url
    if parsed.scheme:
        issues.append(Issue(WARNING, "url-scheme", "URL scheme %r is not http or https: %s" % (parsed.scheme, url), line))
        return None
    issues.append(Issue(WARNING, "relative-url", "Relative URL, readers outside your site cannot resolve it: %s" % url, line))
    if base_url:
        return urllib.parse.urljoin(base_url, url)
    return None


def validate_text(text, full=False, max_tokens=None, base_url=None):
    """Validate the content of an llms.txt (or llms-full.txt when full=True).

    Returns a dict with issues, structure details and the token estimate.
    """
    issues = []
    lines = text.splitlines()
    h1 = None
    h1_line = None
    summary = None
    sections = []
    links = []
    current = None
    in_fence = False
    first_content_seen = False
    seen_urls = {}

    if not text.strip():
        issues.append(Issue(ERROR, "empty-file", "File is empty", None))

    if text.startswith("\ufeff"):
        issues.append(Issue(WARNING, "bom", "File starts with a UTF-8 byte order mark", 1))
        lines[0] = lines[0].lstrip("\ufeff")

    if HTML_TAG_RE.search(text[:2000]):
        issues.append(Issue(ERROR, "html-content", "File looks like an HTML page, not markdown (a server may be returning a 404 page or the site shell)", None))

    for idx, raw in enumerate(lines, 1):
        line = raw.rstrip()
        if FENCE_RE.match(line):
            in_fence = not in_fence
            first_content_seen = True
            continue
        if in_fence or not line.strip():
            continue

        m = HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            title = m.group(2).strip()
            if level == 1:
                if h1 is None:
                    h1, h1_line = title, idx
                    if first_content_seen:
                        issues.append(Issue(ERROR, "h1-not-first", "H1 title must be the first element of the file", idx))
                    if not title:
                        issues.append(Issue(ERROR, "h1-empty", "H1 title is empty", idx))
                elif not full:
                    issues.append(Issue(ERROR, "multiple-h1", "Only one H1 is allowed, found another: %s" % title, idx))
            elif level == 2:
                current = {"title": title, "line": idx, "links": 0, "plain": [], "optional": title.strip().lower() == "optional"}
                sections.append(current)
            elif not full and current is not None:
                issues.append(Issue(WARNING, "deep-heading", "H%d heading inside a file list; the format only defines H2 sections" % level, idx))
            first_content_seen = True
            continue

        first_content_seen = True

        if line.lstrip().startswith(">"):
            if summary is None and current is None and h1 is not None:
                summary = line.lstrip()[1:].strip()
                if not summary:
                    issues.append(Issue(WARNING, "summary-empty", "Summary blockquote is empty", idx))
            continue

        if current is None or full:
            if not full:
                for _name, url in INLINE_LINK_RE.findall(line):
                    _check_url(url.split(" ")[0], idx, issues, base_url)
            continue

        item = LIST_ITEM_RE.match(line)
        if not item:
            if raw.startswith((" ", "\t")) and current["links"]:
                continue
            current["plain"].append(("non-list-line", "Text inside a file list section is not a list item", idx))
            continue
        body = item.group(1).strip()
        lm = FILE_LINK_RE.match(body)
        if not lm:
            if body.startswith("["):
                issues.append(Issue(ERROR, "broken-link", "Malformed markdown link: %s" % body[:120], idx))
            else:
                current["plain"].append(("list-item-no-link", "List item in a file list does not start with [name](url)", idx))
            continue
        name, url, rest = lm.group("name").strip(), lm.group("url").strip(), lm.group("rest")
        if rest.strip() and not rest.lstrip().startswith(":"):
            issues.append(Issue(WARNING, "notes-separator", "Notes after a link should follow a colon: [name](url): notes", idx))
        resolved = _check_url(url, idx, issues, base_url)
        current["links"] += 1
        key = resolved or url
        if key in seen_urls:
            issues.append(Issue(WARNING, "duplicate-url", "URL already listed on line %d: %s" % (seen_urls[key], url), idx))
        else:
            seen_urls[key] = idx
        links.append({"name": name, "url": url, "resolved": resolved, "line": idx, "section": current["title"]})

    if in_fence:
        issues.append(Issue(ERROR, "unclosed-fence", "Code block is not closed", None))
    if h1 is None and text.strip():
        issues.append(Issue(ERROR, "missing-h1", "Missing H1 title (# Project name); it is the only required element", None))
    if not full:
        if h1 is not None and summary is None:
            issues.append(Issue(WARNING, "missing-summary", "No summary blockquote (> one or two sentences) after the H1", h1_line))
        if h1 is not None and not sections:
            issues.append(Issue(WARNING, "no-sections", "No H2 sections with file lists", None))
        for s in sections:
            if s["links"] == 0:
                issues.append(Issue(WARNING, "empty-section", "Section has no links (prose only or empty): %s" % s["title"], s["line"]))
            else:
                for code, msg, ln in s["plain"]:
                    issues.append(Issue(WARNING, code, msg, ln))
        names = [s["title"].lower() for s in sections]
        for t in set(names):
            if names.count(t) > 1:
                issues.append(Issue(WARNING, "duplicate-section", "Section title used more than once: %s" % t, None))

    tokens = estimate_tokens(text)
    if max_tokens and tokens > max_tokens:
        issues.append(Issue(WARNING, "token-budget", "Estimated %d tokens, above the limit of %d" % (tokens, max_tokens), None))

    issues.sort(key=lambda i: (i.line or 0, i.level != ERROR))
    return {
        "title": h1,
        "summary": summary,
        "sections": [{"title": s["title"], "line": s["line"], "links": s["links"], "optional": s["optional"]} for s in sections],
        "links": links,
        "bytes": len(text.encode("utf-8")),
        "lines": len(lines),
        "tokens_estimate": tokens,
        "issues": issues,
    }


def _request(url, method, timeout):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if method == "GET":
            resp.read(1024)
        return resp.status


def check_url_status(url, timeout=10.0):
    """Return (status_code or None, error message or None). HEAD first, GET when HEAD is refused."""
    try:
        return _request(url, "HEAD", timeout), None
    except urllib.error.HTTPError as e:
        if e.code not in (403, 405, 501):
            return e.code, None
    except Exception:
        pass
    try:
        return _request(url, "GET", timeout), None
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        return None, str(getattr(e, "reason", e))


def check_links(report, timeout=10.0, workers=8):
    targets = [l for l in report["links"] if l["resolved"]]
    unique = sorted(set(l["resolved"] for l in targets))
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {ex.submit(check_url_status, u, timeout): u for u in unique}
        for f in concurrent.futures.as_completed(futs):
            results[futs[f]] = f.result()
    for l in targets:
        status, err = results[l["resolved"]]
        l["status"] = status
        if status is None:
            report["issues"].append(Issue(ERROR, "link-unreachable", "Link could not be fetched (%s): %s" % (err, l["url"]), l["line"]))
        elif status >= 400:
            report["issues"].append(Issue(ERROR, "link-status", "Link returns HTTP %d: %s" % (status, l["url"]), l["line"]))
    report["issues"].sort(key=lambda i: (i.line or 0, i.level != ERROR))
    return report


def read_source(source, timeout=15.0):
    """Return (text, base_url). base_url is set for http(s) sources."""
    if source.startswith(("http://", "https://")):
        req = urllib.request.Request(source, headers={"User-Agent": USER_AGENT, "Accept": "text/plain, text/markdown, */*"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "")
        text = data.decode("utf-8")
        return text, source, ctype
    with open(source, "rb") as fh:
        data = fh.read()
    return data.decode("utf-8"), None, None


def is_full_name(source):
    name = urllib.parse.urlparse(source).path if "://" in source else source
    return os.path.basename(name).lower().startswith("llms-full")


def summarize(report):
    errors = sum(1 for i in report["issues"] if i.level == ERROR)
    warnings = sum(1 for i in report["issues"] if i.level == WARNING)
    return errors, warnings


def to_json(results):
    out = []
    for source, r in results:
        e, w = summarize(r)
        d = dict(r)
        d["source"] = source
        d["errors"] = e
        d["warnings"] = w
        d["issues"] = [i.as_dict() for i in r["issues"]]
        out.append(d)
    return json.dumps(out if len(out) != 1 else out[0], indent=2)


def to_markdown(results):
    parts = []
    for source, r in results:
        e, w = summarize(r)
        status = "pass" if e == 0 else "fail"
        parts.append("### `%s`: %s" % (source, status))
        parts.append("")
        parts.append("| Check | Value |")
        parts.append("|---|---|")
        parts.append("| Title | %s |" % (r["title"] or "missing"))
        parts.append("| Summary | %s |" % ("yes" if r["summary"] else "no"))
        parts.append("| Sections | %d |" % len(r["sections"]))
        parts.append("| Links | %d |" % len(r["links"]))
        parts.append("| Size | %d bytes, about %d tokens |" % (r["bytes"], r["tokens_estimate"]))
        parts.append("| Errors / warnings | %d / %d |" % (e, w))
        if r["issues"]:
            parts.append("")
            parts.append("| Level | Line | Code | Message |")
            parts.append("|---|---|---|---|")
            for i in r["issues"]:
                parts.append("| %s | %s | `%s` | %s |" % (i.level, i.line or "", i.code, i.message.replace("|", "\\|")))
        parts.append("")
    return "\n".join(parts)


def to_text(results):
    parts = []
    for source, r in results:
        e, w = summarize(r)
        parts.append("%s: %s (%d errors, %d warnings)" % (source, "OK" if e == 0 else "FAIL", e, w))
        parts.append("  title: %s | sections: %d | links: %d | %d bytes, ~%d tokens" % (
            r["title"] or "-", len(r["sections"]), len(r["links"]), r["bytes"], r["tokens_estimate"]))
        for i in r["issues"]:
            loc = ":%d" % i.line if i.line else ""
            parts.append("  %s%s %s [%s] %s" % (source, loc, i.level, i.code, i.message))
    return "\n".join(parts)


def github_annotations(results):
    lines = []
    for source, r in results:
        for i in r["issues"]:
            props = "title=llms.txt %s" % i.code
            if "://" not in source:
                props = "file=%s,%s" % (source, props)
                if i.line:
                    props += ",line=%d" % i.line
            msg = i.message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            lines.append("::%s %s::%s" % ("error" if i.level == ERROR else "warning", props, msg))
    return "\n".join(lines)


def build_parser():
    p = argparse.ArgumentParser(prog="llms-txt-validator", description="Validate llms.txt and llms-full.txt files (llmstxt.org format).")
    p.add_argument("sources", nargs="+", help="file paths or http(s) URLs")
    p.add_argument("--full", action="store_true", help="treat every source as llms-full.txt (auto when the file name starts with llms-full)")
    p.add_argument("--check-links", action="store_true", help="request every linked URL and fail on 4xx, 5xx or network errors")
    p.add_argument("--max-tokens", type=int, default=None, help="warn when the token estimate is above this number")
    p.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    p.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    p.add_argument("--timeout", type=float, default=10.0, help="network timeout in seconds")
    p.add_argument("--workers", type=int, default=8, help="parallel link checks")
    p.add_argument("--github", action="store_true", help="also print GitHub Actions annotations")
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    results = []
    for src in args.sources:
        try:
            text, base, ctype = read_source(src, args.timeout)
        except UnicodeDecodeError:
            print("%s: file is not valid UTF-8" % src, file=sys.stderr)
            return 2
        except (OSError, urllib.error.URLError, ValueError) as e:
            print("%s: cannot read (%s)" % (src, getattr(e, "reason", e)), file=sys.stderr)
            return 2
        report = validate_text(text, full=args.full or is_full_name(src), max_tokens=args.max_tokens, base_url=base)
        if ctype and "html" in ctype.lower():
            report["issues"].insert(0, Issue(WARNING, "content-type", "Served as %s; text/plain or text/markdown is expected" % ctype, None))
        if args.check_links:
            check_links(report, timeout=args.timeout, workers=args.workers)
        results.append((src, report))

    if args.format == "json":
        print(to_json(results))
    elif args.format == "markdown":
        print(to_markdown(results))
    else:
        print(to_text(results))
    if args.github:
        ann = github_annotations(results)
        if ann:
            print(ann)

    errors = sum(summarize(r)[0] for _, r in results)
    warnings = sum(summarize(r)[1] for _, r in results)
    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
