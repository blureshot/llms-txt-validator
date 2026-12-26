import http.server
import io
import json
import os
import sys
import threading
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import llms_txt_validator as v  # noqa: E402

FIX = os.path.join(HERE, "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def codes(report, level=None):
    return [i.code for i in report["issues"] if level is None or i.level == level]


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = v.main(list(args))
    return rc, out.getvalue(), err.getvalue()


class Handler(http.server.BaseHTTPRequestHandler):
    def _reply(self, body=True):
        if self.path.startswith("/ok"):
            code = 200
        elif self.path.startswith("/nohead"):
            code = 405 if self.command == "HEAD" else 200
        elif self.path.startswith("/llms.txt"):
            code = 200
        else:
            code = 404
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        if body and self.command == "GET":
            if self.path.startswith("/llms.txt"):
                port = self.server.server_address[1]
                self.wfile.write(("# Served\n\n> From a URL.\n\n## Docs\n\n- [Ok](http://127.0.0.1:%d/ok)\n- [Rel](/nohead)\n" % port).encode())
            else:
                self.wfile.write(b"x")

    do_GET = _reply

    def do_HEAD(self):
        self._reply(body=False)

    def log_message(self, *a):
        pass


class ValidateStructure(unittest.TestCase):
    def test_valid_file_has_no_issues(self):
        r = v.validate_text(fixture("valid.txt"))
        self.assertEqual(r["issues"], [])
        self.assertEqual(r["title"], "Example Docs")
        self.assertTrue(r["summary"].startswith("Example Docs is"))

    def test_sections_and_links_counted(self):
        r = v.validate_text(fixture("valid.txt"))
        self.assertEqual([s["title"] for s in r["sections"]], ["Docs", "Examples", "Optional"])
        self.assertEqual(len(r["links"]), 4)
        self.assertTrue(r["sections"][2]["optional"])

    def test_indented_continuation_line_is_allowed(self):
        r = v.validate_text(fixture("valid.txt"))
        self.assertNotIn("non-list-line", codes(r))

    def test_missing_h1_is_error(self):
        r = v.validate_text(fixture("no_h1.txt"))
        self.assertIn("missing-h1", codes(r, v.ERROR))

    def test_h1_must_be_first(self):
        r = v.validate_text("Intro text\n\n# Title\n")
        self.assertIn("h1-not-first", codes(r, v.ERROR))

    def test_second_h1_is_error(self):
        r = v.validate_text(fixture("two_h1.txt"))
        self.assertIn("multiple-h1", codes(r, v.ERROR))

    def test_missing_summary_is_warning(self):
        r = v.validate_text("# Title\n\n## Docs\n\n- [A](https://example.com/a)\n")
        self.assertIn("missing-summary", codes(r, v.WARNING))
        self.assertEqual(codes(r, v.ERROR), [])

    def test_no_sections_is_warning(self):
        r = v.validate_text("# Title\n\n> Summary.\n")
        self.assertIn("no-sections", codes(r, v.WARNING))

    def test_empty_section_is_warning(self):
        r = v.validate_text("# T\n\n> S\n\n## Docs\n\n## More\n\n- [A](https://example.com/a)\n")
        self.assertEqual(codes(r, v.WARNING), ["empty-section"])

    def test_empty_file(self):
        r = v.validate_text("   \n")
        self.assertEqual(codes(r, v.ERROR), ["empty-file"])

    def test_html_page_detected(self):
        r = v.validate_text(fixture("html_page.txt"))
        self.assertIn("html-content", codes(r, v.ERROR))

    def test_unclosed_code_fence(self):
        r = v.validate_text("# T\n\n> S\n\n```\ncode\n")
        self.assertIn("unclosed-fence", codes(r, v.ERROR))

    def test_heading_inside_code_fence_ignored(self):
        r = v.validate_text("# T\n\n> S\n\n```\n# not a title\n```\n\n## Docs\n\n- [A](https://example.com/a)\n")
        self.assertEqual(r["issues"], [])


class ValidateLinks(unittest.TestCase):
    def setUp(self):
        self.r = v.validate_text(fixture("broken_links.txt"))
        self.by_line = {}
        for i in self.r["issues"]:
            self.by_line.setdefault(i.line, []).append(i.code)

    def test_unclosed_link(self):
        self.assertIn("broken-link", self.by_line[7])

    def test_empty_url(self):
        self.assertIn("empty-url", self.by_line[8])

    def test_list_item_without_link(self):
        self.assertIn("list-item-no-link", self.by_line[9])
        self.assertNotIn(9, [i.line for i in self.r["issues"] if i.level == v.ERROR])

    def test_url_with_space(self):
        self.assertIn("broken-link", self.by_line[10])

    def test_notes_without_colon(self):
        self.assertIn("notes-separator", self.by_line[11])

    def test_relative_url_warning_and_resolution(self):
        r = v.validate_text("# T\n\n> S\n\n## Docs\n\n- [A](/docs/a.md)\n", base_url="https://example.com/llms.txt")
        self.assertEqual(codes(r), ["relative-url"])
        self.assertEqual(r["links"][0]["resolved"], "https://example.com/docs/a.md")

    def test_prose_section_gives_one_warning(self):
        r = v.validate_text("# T\n\n> S\n\n## Pricing\n\n- Free: $0\n- Pro: $9\n\nSome text.\n")
        self.assertEqual(codes(r), ["empty-section"])

    def test_duplicate_url(self):
        r = v.validate_text("# T\n\n> S\n\n## A\n\n- [x](https://e.com/a)\n\n## B\n\n- [y](https://e.com/a)\n")
        self.assertEqual(codes(r), ["duplicate-url"])

    def test_non_http_scheme(self):
        r = v.validate_text("# T\n\n> S\n\n## A\n\n- [x](ftp://e.com/a)\n")
        self.assertEqual(codes(r), ["url-scheme"])


class FullAndTokens(unittest.TestCase):
    def test_full_mode_allows_free_headings(self):
        r = v.validate_text(fixture("llms-full.txt"), full=True)
        self.assertEqual(r["issues"], [])

    def test_full_detected_from_name(self):
        self.assertTrue(v.is_full_name("site/llms-full.txt"))
        self.assertTrue(v.is_full_name("https://example.com/llms-full.txt"))
        self.assertFalse(v.is_full_name("llms.txt"))

    def test_token_estimate(self):
        self.assertEqual(v.estimate_tokens(""), 0)
        self.assertEqual(v.estimate_tokens("abcd"), 1)
        self.assertEqual(v.estimate_tokens("abcde"), 2)
        self.assertEqual(v.estimate_tokens("x" * 4000), 1000)

    def test_token_budget_warning(self):
        r = v.validate_text(fixture("valid.txt"), max_tokens=10)
        self.assertEqual(codes(r), ["token-budget"])


class Cli(unittest.TestCase):
    def test_exit_zero_for_valid(self):
        rc, out, _ = run(os.path.join(FIX, "valid.txt"))
        self.assertEqual(rc, 0)
        self.assertIn("OK", out)

    def test_exit_one_for_errors(self):
        rc, _, _ = run(os.path.join(FIX, "broken_links.txt"))
        self.assertEqual(rc, 1)

    def test_strict_fails_on_warning(self):
        path = os.path.join(FIX, "valid.txt")
        self.assertEqual(run(path, "--max-tokens", "10")[0], 0)
        self.assertEqual(run(path, "--max-tokens", "10", "--strict")[0], 1)

    def test_missing_file_exit_two(self):
        rc, _, err = run(os.path.join(FIX, "nope.txt"))
        self.assertEqual(rc, 2)
        self.assertIn("cannot read", err)

    def test_json_output(self):
        rc, out, _ = run(os.path.join(FIX, "two_h1.txt"), "--format", "json")
        data = json.loads(out)
        self.assertEqual(rc, 1)
        self.assertEqual(data["errors"], 1)
        self.assertEqual(data["issues"][0]["code"], "multiple-h1")

    def test_markdown_output(self):
        _, out, _ = run(os.path.join(FIX, "valid.txt"), "--format", "markdown")
        self.assertIn("| Links | 4 |", out)

    def test_github_annotations(self):
        path = os.path.join(FIX, "no_h1.txt")
        _, out, _ = run(path, "--github")
        self.assertIn("::error file=%s,title=llms.txt missing-h1::" % path, out)


class Network(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.srv.server_address[1]
        cls.t = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.t.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def url(self, p):
        return "http://127.0.0.1:%d%s" % (self.port, p)

    def test_status_head_ok(self):
        self.assertEqual(v.check_url_status(self.url("/ok")), (200, None))

    def test_status_get_fallback_when_head_refused(self):
        self.assertEqual(v.check_url_status(self.url("/nohead")), (200, None))

    def test_check_links_reports_404(self):
        text = "# T\n\n> S\n\n## Docs\n\n- [ok](%s)\n- [gone](%s)\n" % (self.url("/ok"), self.url("/gone"))
        r = v.check_links(v.validate_text(text), timeout=5)
        self.assertEqual(codes(r), ["link-status"])
        self.assertEqual(r["issues"][0].line, 8)

    def test_unreachable_host(self):
        status, err = v.check_url_status("http://127.0.0.1:1/x", timeout=2)
        self.assertIsNone(status)
        self.assertTrue(err)

    def test_validate_from_url_with_links(self):
        rc, out, _ = run(self.url("/llms.txt"), "--check-links", "--format", "json")
        data = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual(data["title"], "Served")
        self.assertEqual([l["status"] for l in data["links"]], [200, 200])
        self.assertEqual(data["warnings"], 1)


if __name__ == "__main__":
    unittest.main()
