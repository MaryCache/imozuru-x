"""x_verify.py の決定論テスト。HTTP は差し替え口（fetch）で置き換え、ネットワークを使わない。

各テストの本体に分岐・ループ・期待値の計算は置かない。多数の入力を試す所は、
モジュール末尾で 1 入力 1 テストのメソッドを生成している。
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "imozuru-x" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import x_verify  # noqa: E402

FIXED_NOW = datetime(2026, 11, 29, 3, 4, 5, tzinfo=timezone.utc)
URL_111 = "https://x.com/example_user/status/111"
OEMBED_URL_111 = (
    "https://publish.twitter.com/oembed?omit_script=true"
    "&url=https%3A%2F%2Fx.com%2Fexample_user%2Fstatus%2F111"
)


def fixed_clock() -> datetime:
    return FIXED_NOW


def no_sleep(_seconds: float) -> None:
    return None


def oembed_body(
    handle: str,
    paragraph_html: str,
    *,
    author_name: str = "Example Name",
    date: str = "November 28, 2026",
    author_url: str | None = None,
    post_id: str = "1",
) -> bytes:
    """X が返す oEmbed の JSON を再現する（実機の応答を縮めた形）。

    post_id は署名（日付リンク）が指す投稿 ID。省略時の "1" は問い合わせた ID と一致しない
    ままで、投稿者が同じなら VERIFIED になる従来の形を保つ。
    """
    markup = (
        '<blockquote class="twitter-tweet">'
        f'<p lang="ja" dir="ltr">{paragraph_html}</p>'
        f"&mdash; {author_name} (@{handle}) "
        f'<a href="https://x.com/{handle}/status/{post_id}?ref_src=twsrc%5Etfw">{date}</a>'
        "</blockquote>\n\n"
    )
    payload = {
        "url": f"https://x.com/{handle}/status/{post_id}",
        "author_name": author_name,
        "author_url": author_url or f"https://x.com/{handle}",
        "html": markup,
        "type": "rich",
        "version": "1.0",
    }
    return json.dumps(payload).encode("utf-8")


def repost_body(reposter: str, original_handle: str, original_id: str, paragraph_html: str) -> bytes:
    """リポストの ID を問い合わせた時の oEmbed（実機の応答を縮めた形）。

    author_url はリポストした人を指し、本文・署名・日付リンクは元の投稿のものになる。
    """
    markup = (
        '<blockquote class="twitter-tweet">'
        f'<p lang="en" dir="ltr">{paragraph_html}</p>'
        f"&mdash; Original Name (@{original_handle}) "
        f'<a href="https://x.com/{original_handle}/status/{original_id}?ref_src=twsrc%5Etfw">November 20, 2026</a>'
        "</blockquote>\n\n"
    )
    payload = {
        "url": f"https://x.com/{reposter}/status/111",
        "author_name": "Reposter Name",
        "author_url": f"https://x.com/{reposter}",
        "html": markup,
        "type": "rich",
        "version": "1.0",
    }
    return json.dumps(payload).encode("utf-8")


class FakeFetch:
    """oEmbed の問い合わせ URL に含まれる断片で応答を選ぶ代役。呼ばれた URL を記録する。"""

    def __init__(self, routes: dict[str, object] | None = None, default: object | None = None) -> None:
        self.routes = routes or {}
        self.default = default
        self.urls: list[str] = []

    def __call__(self, url: str) -> x_verify.FetchResponse:
        self.urls.append(url)
        chosen = next((v for k, v in self.routes.items() if k in url), self.default)
        if isinstance(chosen, Exception):
            raise chosen
        assert chosen is not None, f"応答が用意されていません: {url}"
        return chosen  # type: ignore[return-value]

    @classmethod
    def ok(cls, body: bytes) -> FakeFetch:
        return cls(default=x_verify.FetchResponse(200, body))

    @classmethod
    def status(cls, code: int) -> FakeFetch:
        return cls(default=x_verify.FetchResponse(code, b""))


def write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="\n") as handle:
        return handle.read()


def run_cli(argv: list[str], fetch: FakeFetch | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = x_verify.main(argv, fetch=fetch, clock=fixed_clock, sleep=no_sleep)
    return code, out.getvalue(), err.getvalue()


def file_names_under(root: Path) -> list[str]:
    return sorted(p.name for p in root.rglob("*") if p.is_file())


def heading_lines(markdown: str) -> list[str]:
    return [line for line in markdown.split("\n") if line.startswith("## ")]


def result_statuses(output: str) -> list[str]:
    return [r["status"] for r in json.loads(output)["results"]]


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="x_verify_test_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "research"
        self.root.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()


# --- URL の正規化 -------------------------------------------------------------

ACCEPTED_URLS = {
    "plain": "https://x.com/example_user/status/111",
    "twitter_com": "https://twitter.com/example_user/status/111",
    "www": "https://www.x.com/example_user/status/111",
    "mobile_twitter": "https://mobile.twitter.com/example_user/status/111",
    "query_dropped": "https://x.com/example_user/status/111?s=20&t=abc",
    "fragment_dropped": "https://x.com/example_user/status/111#top",
    "trailing_slash": "https://x.com/example_user/status/111/",
    "uppercase_host": "https://X.COM/example_user/status/111",
}

REJECTED_URLS = {
    "http_scheme": "http://x.com/example_user/status/111",
    "file_scheme": "file:///etc/passwd",
    "ftp_scheme": "ftp://x.com/example_user/status/111",
    "no_scheme": "x.com/example_user/status/111",
    "userinfo_before_host": "https://user@x.com/example_user/status/111",
    "userinfo_trick": "https://x.com@evil.example/example_user/status/111",
    "percent_in_host": "https://x%2ecom/example_user/status/111",
    "percent_suffix_host": "https://x.com%2eevil.example/example_user/status/111",
    "port_443": "https://x.com:443/example_user/status/111",
    "port_8080": "https://x.com:8080/example_user/status/111",
    "backslash_trick": "https://x.com\\@evil.example/example_user/status/111",
    "other_host": "https://evil.example/example_user/status/111",
    "suffix_host": "https://x.com.evil.example/example_user/status/111",
    "prefix_host": "https://evilx.com/example_user/status/111",
    "oembed_host": "https://publish.twitter.com/example_user/status/111",
    "handle_too_long": "https://x.com/abcdefghijklmnop/status/111",
    "handle_hyphen": "https://x.com/example-user/status/111",
    "handle_non_ascii": "https://x.com/例例/status/111",
    "id_too_long": "https://x.com/example_user/status/" + "1" * 26,
    "id_fullwidth_digits": "https://x.com/example_user/status/１２３",
    "id_arabic_indic_digits": "https://x.com/example_user/status/١٢٣",
    "id_not_digits": "https://x.com/example_user/status/abc",
    "extra_path": "https://x.com/example_user/status/111/photo/1",
    "web_status_form": "https://x.com/i/web/status/111",
    "no_status": "https://x.com/example_user",
    "path_traversal": "https://x.com/example_user/status/111/../../etc",
    "embedded_space": "https://x.com/example_user/status/111 evil",
    "embedded_newline": "https://x.com/example_user/status/111\nevil",
    "empty": "",
}


def _accept_case(url: str):
    def test(self: unittest.TestCase) -> None:
        self.assertEqual(x_verify.parse_post_url(url), x_verify.PostRef("example_user", "111"))

    return test


def _reject_case(url: str):
    def test(self: unittest.TestCase) -> None:
        self.assertIsNone(x_verify.parse_post_url(url))

    return test


class ParsePostUrlAcceptTests(unittest.TestCase):
    """受け入れる形は、すべて x.com の正規形へ寄る。"""


class ParsePostUrlRejectTests(unittest.TestCase):
    """SSRF や取り違えにつながる形は、すべて拒否する。"""


for _name, _url in ACCEPTED_URLS.items():
    setattr(ParsePostUrlAcceptTests, f"test_accepts_{_name}", _accept_case(_url))
for _name, _url in REJECTED_URLS.items():
    setattr(ParsePostUrlRejectTests, f"test_rejects_{_name}", _reject_case(_url))


class CanonicalUrlTests(unittest.TestCase):
    def test_canonical_url_always_uses_x_com(self) -> None:
        ref = x_verify.parse_post_url("https://mobile.twitter.com/example_user/status/111?s=1")
        self.assertEqual(ref.canonical_url, "https://x.com/example_user/status/111")

    def test_oembed_url_is_fixed_endpoint_with_quoted_target(self) -> None:
        ref = x_verify.PostRef("example_user", "111")
        self.assertEqual(x_verify.build_oembed_url(ref), OEMBED_URL_111)


# --- 本文の抽出と照合 ---------------------------------------------------------


class ExtractTweetTests(unittest.TestCase):
    def test_br_becomes_newline_and_entities_are_decoded(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>a &amp; b<br>c &lt;d&gt;</p>&mdash; N (@h) <a href="u">Jan 1, 2026</a></blockquote>'
        self.assertEqual(x_verify.extract_tweet(markup), ("a & b\nc <d>", "Jan 1, 2026"))

    def test_self_closing_br_also_becomes_newline(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>a<br/>b</p><a href="u">Jan 1, 2026</a></blockquote>'
        self.assertEqual(x_verify.extract_tweet(markup), ("a\nb", "Jan 1, 2026"))

    def test_link_text_inside_paragraph_is_kept(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>see <a href="https://t.co/x">https://t.co/x</a></p><a href="u">Jan 1, 2026</a></blockquote>'
        self.assertEqual(x_verify.extract_tweet(markup), ("see https://t.co/x", "Jan 1, 2026"))

    def test_only_first_paragraph_is_text(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>first</p><p>second</p><a href="u">Jan 1, 2026</a></blockquote>'
        self.assertEqual(x_verify.extract_tweet(markup), ("first", "Jan 1, 2026"))

    def test_blockquote_without_tweet_class_is_ignored(self) -> None:
        markup = '<blockquote class="other"><p>text</p></blockquote>'
        self.assertIsNone(x_verify.extract_tweet(markup))

    def test_markup_without_paragraph_returns_none(self) -> None:
        self.assertIsNone(x_verify.extract_tweet('<blockquote class="twitter-tweet"></blockquote>'))

    def test_signature_link_points_to_the_embedded_post(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>see <a href="https://t.co/x">x</a></p>&mdash; N (@h) <a href="https://x.com/h/status/42?ref_src=twsrc%5Etfw">Jan 1, 2026</a></blockquote>'
        self.assertEqual(x_verify.signature_post_ref(markup).canonical_url, "https://x.com/h/status/42")

    def test_signature_link_that_is_not_a_post_url_is_ignored(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>text</p><a href="u">Jan 1, 2026</a></blockquote>'
        self.assertIsNone(x_verify.signature_post_ref(markup))

    def test_signature_link_with_surrounding_spaces_is_read(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>text</p><a href=" https://x.com/h/status/42 ">Jan 1, 2026</a></blockquote>'
        self.assertEqual(x_verify.signature_post_ref(markup).canonical_url, "https://x.com/h/status/42")

    def test_anchor_without_href_does_not_replace_the_signature(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p>text</p><a href="https://x.com/h/status/42">Jan 1, 2026</a><a>extra</a></blockquote>'
        self.assertEqual(x_verify.signature_post_ref(markup).canonical_url, "https://x.com/h/status/42")


class NormalizeTextTests(unittest.TestCase):
    def test_nfc_composes_combining_marks(self) -> None:
        self.assertEqual(x_verify.normalize_text("か\N{COMBINING KATAKANA-HIRAGANA VOICED SOUND MARK}"), "が")

    def test_nfkc_is_not_applied(self) -> None:
        self.assertEqual(x_verify.normalize_text("ＡＢ"), "ＡＢ")

    def test_whitespace_runs_collapse_to_single_space(self) -> None:
        self.assertEqual(x_verify.normalize_text("  a \n\n b\t c  "), "a b c")

    def test_trailing_pic_link_is_removed(self) -> None:
        self.assertEqual(x_verify.normalize_text("hello pic.twitter.com/AbC123"), "hello")

    def test_trailing_pic_x_link_is_removed(self) -> None:
        self.assertEqual(x_verify.normalize_text("hello pic.x.com/AbC123"), "hello")

    def test_trailing_tco_links_are_all_removed(self) -> None:
        self.assertEqual(x_verify.normalize_text("hello https://t.co/aaa https://t.co/bbb"), "hello")

    def test_link_in_the_middle_is_kept(self) -> None:
        self.assertEqual(x_verify.normalize_text("a https://t.co/aaa b"), "a https://t.co/aaa b")


class CompareTextTests(unittest.TestCase):
    def test_empty_claim_means_no_claim(self) -> None:
        self.assertEqual(x_verify.compare_text("   ", "anything"), (True, None))

    def test_exact_match_after_normalization(self) -> None:
        self.assertEqual(x_verify.compare_text("a  b", "a b"), (True, 1.0))

    def test_partial_quote_of_official_matches(self) -> None:
        official = "the quick brown fox jumps over the lazy dog"
        self.assertEqual(x_verify.compare_text("brown fox jumps", official), (True, 1.0))

    def test_too_short_fragment_does_not_count_as_partial(self) -> None:
        official = "the quick brown fox jumps over the lazy dog"
        self.assertFalse(x_verify.compare_text("fox", official)[0])

    def test_claim_that_pads_the_official_text_is_rejected(self) -> None:
        self.assertFalse(x_verify.compare_text("ok, and also something fabricated here", "ok")[0])

    def test_small_edit_passes_by_ratio(self) -> None:
        matched, ratio = x_verify.compare_text(
            "the quick brown fox jumped over the lazy dog",
            "the quick brown fox jumps over the lazy dog",
        )
        self.assertTrue(matched)
        self.assertGreaterEqual(ratio, 0.85)

    def test_unrelated_text_fails(self) -> None:
        matched, ratio = x_verify.compare_text("completely different words", "the quick brown fox")
        self.assertFalse(matched)
        self.assertLess(ratio, 0.85)


# --- verify_post --------------------------------------------------------------


class VerifyPostTests(unittest.TestCase):
    def test_verified_without_claim_returns_full_record(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "first line<br>second line"))
        result = x_verify.verify_post(URL_111, None, fetch)
        self.assertEqual(
            result.to_dict(),
            {
                "url": "https://x.com/example_user/status/111",
                "post_id": "111",
                "handle": "example_user",
                "official_handle": "example_user",
                "author_name": "Example Name",
                "date": "November 28, 2026",
                "status": "VERIFIED",
                "official_text": "first line\nsecond line",
                "claimed_text": None,
                "match_ratio": None,
                "detail": "",
                "repost_of": None,
            },
        )

    def test_only_the_fixed_oembed_endpoint_is_requested(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        x_verify.verify_post("https://twitter.com/example_user/status/111?s=20", None, fetch)
        self.assertEqual(fetch.urls, [OEMBED_URL_111])

    def test_verified_with_matching_claim_records_ratio(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there world"))
        result = x_verify.verify_post(URL_111, "hello there world", fetch)
        self.assertEqual((result.status, result.match_ratio), ("VERIFIED", 1.0))

    def test_claim_without_trailing_media_link_still_matches(self) -> None:
        body = oembed_body("example_user", 'hello there world <a href="https://t.co/abc">pic.twitter.com/abc</a>')
        result = x_verify.verify_post(URL_111, "hello there world", FakeFetch.ok(body))
        self.assertEqual(result.status, "VERIFIED")

    def test_official_text_keeps_the_trailing_link_text(self) -> None:
        body = oembed_body("example_user", 'hello <a href="https://t.co/abc">pic.twitter.com/abc</a>')
        result = x_verify.verify_post(URL_111, None, FakeFetch.ok(body))
        self.assertEqual(result.official_text, "hello pic.twitter.com/abc")

    def test_decomposed_claim_matches_composed_official(self) -> None:
        body = oembed_body("example_user", "がんばるぞ")
        claim = "か\N{COMBINING KATAKANA-HIRAGANA VOICED SOUND MARK}んは\N{COMBINING KATAKANA-HIRAGANA VOICED SOUND MARK}るぞ"
        self.assertEqual(x_verify.verify_post(URL_111, claim, FakeFetch.ok(body)).status, "VERIFIED")

    def test_fullwidth_claim_does_not_match_ascii_official(self) -> None:
        body = oembed_body("example_user", "ABCDEFG")
        claim = "ＡＢＣＤＥＦＧ"
        self.assertEqual(x_verify.verify_post(URL_111, claim, FakeFetch.ok(body)).status, "TEXT_MISMATCH")

    def test_text_mismatch_when_claim_differs(self) -> None:
        body = oembed_body("example_user", "I really like cats")
        result = x_verify.verify_post(URL_111, "I really hate every single cat", FakeFetch.ok(body))
        self.assertEqual(result.status, "TEXT_MISMATCH")

    def test_handle_mismatch_when_oembed_author_differs(self) -> None:
        body = oembed_body("other_user", "hello there")
        result = x_verify.verify_post(URL_111, None, FakeFetch.ok(body))
        self.assertEqual((result.status, result.official_handle), ("HANDLE_MISMATCH", "other_user"))

    def test_repost_of_another_users_post_is_not_verified(self) -> None:
        body = repost_body("example_user", "original_user", "999", "words written by someone else")
        result = x_verify.verify_post(URL_111, None, FakeFetch.ok(body))
        self.assertEqual((result.status, result.official_handle), ("REPOST", "example_user"))
        self.assertIn("https://x.com/original_user/status/999", result.detail)

    def test_repost_with_matching_claim_is_still_not_verified(self) -> None:
        body = repost_body("example_user", "original_user", "999", "words written by someone else")
        result = x_verify.verify_post(URL_111, "words written by someone else", FakeFetch.ok(body))
        self.assertEqual(result.status, "REPOST")

    def test_post_whose_signature_matches_the_requested_id_is_verified_without_repost_of(self) -> None:
        body = oembed_body("example_user", "my own words", post_id="111")
        result = x_verify.verify_post(URL_111, None, FakeFetch.ok(body))
        self.assertEqual((result.status, result.repost_of), ("VERIFIED", None))

    def test_repost_keeps_the_original_authors_text_and_date_out_of_the_record(self) -> None:
        body = repost_body("example_user", "original_user", "999", "words written by someone else")
        result = x_verify.verify_post(URL_111, None, FakeFetch.ok(body))
        self.assertEqual(
            (result.official_text, result.date, result.repost_of, result.official_handle),
            (None, None, "https://x.com/original_user/status/999", "example_user"),
        )

    def test_signature_by_the_same_author_is_verified(self) -> None:
        body = repost_body("example_user", "example_user", "999", "my own words")
        self.assertEqual(x_verify.verify_post(URL_111, None, FakeFetch.ok(body)).status, "VERIFIED")

    def test_repost_queried_with_the_original_authors_handle_is_reported_as_repost(self) -> None:
        body = repost_body("example_user", "original_user", "999", "words written by someone else")
        result = x_verify.verify_post("https://x.com/original_user/status/111", None, FakeFetch.ok(body))
        self.assertEqual((result.status, result.official_handle), ("REPOST", "example_user"))
        self.assertIn("https://x.com/original_user/status/999", result.detail)

    def test_repost_queried_through_i_status_is_reported_as_repost(self) -> None:
        body = repost_body("example_user", "original_user", "999", "words written by someone else")
        result = x_verify.verify_post("https://x.com/i/status/111", None, FakeFetch.ok(body))
        self.assertEqual(result.status, "REPOST")
        self.assertIn("https://x.com/original_user/status/999", result.detail)

    def test_status_link_inside_the_text_is_not_taken_as_the_signature(self) -> None:
        body = oembed_body(
            "example_user",
            'look at this <a href="https://x.com/other_user/status/555">https://x.com/other_user/status/555</a>',
        )
        self.assertEqual(x_verify.verify_post(URL_111, None, FakeFetch.ok(body)).status, "VERIFIED")

    def test_missing_signature_link_is_not_verified(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p lang="ja" dir="ltr">hello there</p>&mdash; Example Name (@example_user) November 28, 2026</blockquote>'
        body = json.dumps({"author_url": "https://x.com/example_user", "html": markup}).encode()
        result = x_verify.verify_post(URL_111, None, FakeFetch.ok(body))
        self.assertEqual((result.status, result.official_text), ("UNREACHABLE", None))

    def test_signature_link_that_is_not_a_post_url_is_not_verified(self) -> None:
        markup = '<blockquote class="twitter-tweet"><p lang="ja" dir="ltr">hello there</p><a href="https://x.com/example_user">November 28, 2026</a></blockquote>'
        body = json.dumps({"author_url": "https://x.com/example_user", "html": markup}).encode()
        self.assertEqual(x_verify.verify_post(URL_111, None, FakeFetch.ok(body)).status, "UNREACHABLE")

    def test_handle_comparison_ignores_case_and_adopts_official_case(self) -> None:
        body = oembed_body("example_user", "hello there")
        result = x_verify.verify_post("https://x.com/EXAMPLE_USER/status/111", None, FakeFetch.ok(body))
        self.assertEqual((result.status, result.handle), ("VERIFIED", "example_user"))

    def test_author_url_on_another_host_is_unusable(self) -> None:
        body = oembed_body("example_user", "hello", author_url="https://evil.example/example_user")
        self.assertEqual(x_verify.verify_post(URL_111, None, FakeFetch.ok(body)).status, "UNREACHABLE")

    def test_invalid_url_never_calls_fetch(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello"))
        result = x_verify.verify_post("http://x.com/example_user/status/111", None, fetch)
        self.assertEqual((result.status, fetch.urls), ("INVALID_URL", []))

    def test_network_failure_is_unreachable(self) -> None:
        fetch = FakeFetch(default=x_verify.FetchError("timeout"))
        self.assertEqual(x_verify.verify_post(URL_111, None, fetch).status, "UNREACHABLE")

    def test_non_json_body_is_unreachable(self) -> None:
        fetch = FakeFetch(default=x_verify.FetchResponse(200, b"<html>not json</html>"))
        self.assertEqual(x_verify.verify_post(URL_111, None, fetch).status, "UNREACHABLE")

    def test_duplicate_json_keys_are_rejected(self) -> None:
        fetch = FakeFetch(default=x_verify.FetchResponse(200, b'{"html": "a", "html": "b"}'))
        self.assertEqual(x_verify.verify_post(URL_111, None, fetch).status, "UNREACHABLE")

    def test_json_array_is_unreachable(self) -> None:
        fetch = FakeFetch(default=x_verify.FetchResponse(200, b"[1, 2]"))
        self.assertEqual(x_verify.verify_post(URL_111, None, fetch).status, "UNREACHABLE")

    def test_invalid_utf8_is_unreachable(self) -> None:
        fetch = FakeFetch(default=x_verify.FetchResponse(200, b"\xff\xfe\x00"))
        self.assertEqual(x_verify.verify_post(URL_111, None, fetch).status, "UNREACHABLE")

    def test_response_without_paragraph_is_unreachable(self) -> None:
        body = json.dumps({"author_url": "https://x.com/example_user", "html": "<blockquote></blockquote>"}).encode()
        self.assertEqual(x_verify.verify_post(URL_111, None, FakeFetch.ok(body)).status, "UNREACHABLE")


def _status_case(code: int, expected: str):
    def test(self: unittest.TestCase) -> None:
        result = x_verify.verify_post(URL_111, None, FakeFetch.status(code))
        self.assertEqual(result.status, expected)

    return test


class HttpStatusMappingTests(unittest.TestCase):
    """HTTP ステータスと検証ステータスの対応。"""


for _code, _expected in {
    401: "DELETED_OR_PRIVATE",
    403: "DELETED_OR_PRIVATE",
    404: "DELETED_OR_PRIVATE",
    429: "UNREACHABLE",
    500: "UNREACHABLE",
    502: "UNREACHABLE",
    301: "UNREACHABLE",
}.items():
    setattr(HttpStatusMappingTests, f"test_http_{_code}", _status_case(_code, _expected))


# --- HTTP 層 ------------------------------------------------------------------


class FakeHttpResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self, limit: int) -> bytes:
        return self._body[:limit]

    def __enter__(self) -> FakeHttpResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FakeOpener:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float] = []

    def open(self, request: urllib.request.Request, timeout: float):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class HttpFetchTests(unittest.TestCase):
    def test_returns_status_and_body(self) -> None:
        opener = FakeOpener(FakeHttpResponse(200, b"{}"))
        self.assertEqual(x_verify.http_fetch(OEMBED_URL_111, opener=opener), (200, b"{}"))

    def test_uses_ten_second_timeout(self) -> None:
        opener = FakeOpener(FakeHttpResponse(200, b"{}"))
        x_verify.http_fetch(OEMBED_URL_111, opener=opener)
        self.assertEqual(opener.timeouts, [10])

    def test_http_error_becomes_status_without_body(self) -> None:
        error = urllib.error.HTTPError(OEMBED_URL_111, 404, "Not Found", {}, None)
        self.assertEqual(x_verify.http_fetch(OEMBED_URL_111, opener=FakeOpener(error)), (404, b""))

    def test_url_error_becomes_fetch_error(self) -> None:
        opener = FakeOpener(urllib.error.URLError("refused"))
        with self.assertRaises(x_verify.FetchError):
            x_verify.http_fetch(OEMBED_URL_111, opener=opener)

    def test_timeout_becomes_fetch_error(self) -> None:
        opener = FakeOpener(TimeoutError("timed out"))
        with self.assertRaises(x_verify.FetchError):
            x_verify.http_fetch(OEMBED_URL_111, opener=opener)

    def test_oversized_body_is_rejected(self) -> None:
        opener = FakeOpener(FakeHttpResponse(200, b"x" * 11))
        with self.assertRaises(x_verify.FetchError):
            x_verify.http_fetch(OEMBED_URL_111, opener=opener, max_bytes=10)

    def test_body_exactly_at_limit_is_accepted(self) -> None:
        opener = FakeOpener(FakeHttpResponse(200, b"x" * 10))
        self.assertEqual(x_verify.http_fetch(OEMBED_URL_111, opener=opener, max_bytes=10), (200, b"x" * 10))

    def test_non_oembed_url_is_refused_without_connecting(self) -> None:
        opener = FakeOpener(FakeHttpResponse(200, b"{}"))
        with self.assertRaises(x_verify.FetchError):
            x_verify.http_fetch("https://evil.example/oembed?omit_script=true", opener=opener)
        self.assertEqual(opener.requests, [])


REDIRECT_TARGETS_REFUSED = {
    "other_host": "https://evil.example/oembed?omit_script=true",
    "suffix_host": "https://publish.twitter.com.evil.example/oembed?omit_script=true",
    "http_scheme": "http://publish.twitter.com/oembed?omit_script=true",
    "port": "https://publish.x.com:8080/oembed?omit_script=true",
    "userinfo": "https://publish.x.com@evil.example/oembed?omit_script=true",
    "other_path": "https://publish.x.com/other?omit_script=true",
    "internal_address": "https://127.0.0.1/oembed?omit_script=true",
}


def _refused_redirect_case(target: str):
    def test(self: unittest.TestCase) -> None:
        request = urllib.request.Request(OEMBED_URL_111)
        with self.assertRaises(urllib.error.URLError):
            x_verify.StrictRedirectHandler().redirect_request(request, None, 301, "Moved", {}, target)

    return test


class RedirectHandlerTests(unittest.TestCase):
    def test_redirect_to_publish_x_com_is_followed(self) -> None:
        request = urllib.request.Request(OEMBED_URL_111)
        target = "https://publish.x.com/oembed?omit_script=true&url=u"
        followed = x_verify.StrictRedirectHandler().redirect_request(request, None, 301, "Moved", {}, target)
        self.assertEqual(followed.full_url, target)

    def test_redirect_to_publish_twitter_com_is_followed(self) -> None:
        request = urllib.request.Request(OEMBED_URL_111)
        target = "https://publish.twitter.com/oembed?omit_script=true&url=u"
        followed = x_verify.StrictRedirectHandler().redirect_request(request, None, 301, "Moved", {}, target)
        self.assertEqual(followed.full_url, target)


for _name, _target in REDIRECT_TARGETS_REFUSED.items():
    setattr(RedirectHandlerTests, f"test_refuses_{_name}", _refused_redirect_case(_target))


# --- verify サブコマンド ---------------------------------------------------------


class VerifyCommandTests(unittest.TestCase):
    def test_exit_0_and_json_for_verified(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        code, out, _ = run_cli(["verify", "--url", URL_111, "--json"], fetch)
        self.assertEqual((code, json.loads(out)["status"]), (0, "VERIFIED"))

    def test_exit_1_for_text_mismatch(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        code, out, _ = run_cli(
            ["verify", "--url", URL_111, "--claimed-text", "something else entirely", "--json"], fetch
        )
        self.assertEqual((code, json.loads(out)["status"]), (1, "TEXT_MISMATCH"))

    def test_exit_1_for_deleted(self) -> None:
        code, out, _ = run_cli(["verify", "--url", URL_111, "--json"], FakeFetch.status(404))
        self.assertEqual((code, json.loads(out)["status"]), (1, "DELETED_OR_PRIVATE"))

    def test_exit_1_and_invalid_url_status_for_foreign_host(self) -> None:
        fetch = FakeFetch.ok(b"{}")
        code, out, _ = run_cli(["verify", "--url", "https://evil.example/a/status/1", "--json"], fetch)
        self.assertEqual((code, json.loads(out)["status"], fetch.urls), (1, "INVALID_URL", []))

    def test_plain_output_starts_with_status(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        _, out, _ = run_cli(["verify", "--url", URL_111], fetch)
        self.assertTrue(out.startswith("VERIFIED  https://x.com/example_user/status/111\n"))


class CliParsingTests(unittest.TestCase):
    def test_abbreviated_option_is_rejected(self) -> None:
        code, _, _ = run_cli(["verify", "--ur", URL_111], FakeFetch.status(404))
        self.assertEqual(code, 2)

    def test_abbreviated_json_flag_is_rejected(self) -> None:
        code, _, _ = run_cli(["verify", "--url", URL_111, "--js"], FakeFetch.status(404))
        self.assertEqual(code, 2)

    def test_abbreviated_option_in_save_is_rejected(self) -> None:
        code, _, _ = run_cli(["save", "--research", "x", "--url", URL_111], FakeFetch.status(404))
        self.assertEqual(code, 2)

    def test_abbreviated_option_in_check_report_is_rejected(self) -> None:
        code, _, _ = run_cli(["check-report", "--research-dir", "x", "--rep", "y"], None)
        self.assertEqual(code, 2)

    def test_abbreviated_subcommand_is_rejected(self) -> None:
        code, _, _ = run_cli(["ver", "--url", URL_111], FakeFetch.status(404))
        self.assertEqual(code, 2)

    def test_missing_subcommand_is_usage_error(self) -> None:
        code, _, _ = run_cli([], None)
        self.assertEqual(code, 2)

    def test_save_requires_a_source(self) -> None:
        code, _, _ = run_cli(["save", "--research-dir", "x"], None)
        self.assertEqual(code, 2)

    def test_save_rejects_both_sources(self) -> None:
        code, _, _ = run_cli(["save", "--research-dir", "x", "--url", URL_111, "--from-search-json", "y"], None)
        self.assertEqual(code, 2)


# --- save ---------------------------------------------------------------------

GOLDEN_SOURCES_MD = """# 一次投稿の検証記録

X 公式の oEmbed で原文を照合した結果。`x_verify.py save` が自動で作り直すため、手で編集しない。

検証 1 件、うち VERIFIED は 1 件、未検証は 0 件。

## [VERIFIED] @example_user / 111

- URL: https://x.com/example_user/status/111
- アカウント: Example Name (@example_user)
- 日時: November 28, 2026
- 検証時刻: 2026-11-29T03:04:05Z
- 関係: supports
- 備考: memo

> first line
> second line
"""


class SaveTests(TempDirCase):
    def save_one(self, fetch: FakeFetch, *extra: str) -> tuple[int, str, str]:
        return run_cli(["save", "--research-dir", str(self.root), "--url", URL_111, *extra], fetch)

    def write_search(self, posts_json: str) -> Path:
        path = self.tmp / "search.json"
        write_text(path, posts_json)
        return path

    def test_saved_record_has_all_fields(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "first line<br>second line"))
        code, _, _ = self.save_one(fetch, "--relation", "supports", "--note", "memo", "--claimed-text", "first line")
        saved = json.loads(read_text(self.root / "sources" / "111.json"))
        self.assertEqual(
            (code, saved),
            (
                0,
                {
                    "author_name": "Example Name",
                    "claimed_text": "first line",
                    "date": "November 28, 2026",
                    "detail": "",
                    "handle": "example_user",
                    "match_ratio": 1.0,
                    "note": "memo",
                    "official_handle": "example_user",
                    "official_text": "first line\nsecond line",
                    "post_id": "111",
                    "relation": "supports",
                    "repost_of": None,
                    "status": "VERIFIED",
                    "url": "https://x.com/example_user/status/111",
                    "verified_at": "2026-11-29T03:04:05Z",
                },
            ),
        )

    def save_repost(self) -> tuple[int, str, str]:
        fetch = FakeFetch.ok(repost_body("example_user", "original_user", "999", "words written by someone else"))
        return self.save_one(fetch)

    def test_saved_repost_record_has_repost_of_and_no_text(self) -> None:
        self.save_repost()
        saved = json.loads(read_text(self.root / "sources" / "111.json"))
        self.assertEqual(
            (saved["status"], saved["repost_of"], saved["official_text"], saved["date"]),
            ("REPOST", "https://x.com/original_user/status/999", None, None),
        )

    def test_sources_md_for_repost_points_to_the_original_without_its_text(self) -> None:
        self.save_repost()
        markdown = read_text(self.root / "sources.md")
        self.assertIn("- 元投稿: https://x.com/original_user/status/999", markdown)
        self.assertNotIn("words written by someone else", markdown)
        self.assertIn("> （リポストのため元投稿の本文はここに掲載していません）", markdown)

    def test_sources_md_matches_golden(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "first line<br>second line"))
        self.save_one(fetch, "--relation", "supports", "--note", "memo")
        self.assertEqual(read_text(self.root / "sources.md"), GOLDEN_SOURCES_MD)

    def test_sources_md_is_identical_on_rerun(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "first line<br>second line"))
        self.save_one(fetch, "--relation", "supports", "--note", "memo")
        self.save_one(fetch, "--relation", "supports", "--note", "memo")
        self.assertEqual(read_text(self.root / "sources.md"), GOLDEN_SOURCES_MD)

    def test_no_temp_files_and_lf_only(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        self.save_one(fetch)
        self.assertEqual(file_names_under(self.root), ["111.json", "sources.md"])

    def test_files_contain_no_carriage_returns(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "a<br>b"))
        self.save_one(fetch)
        self.assertNotIn("\r", read_text(self.root / "sources.md") + read_text(self.root / "sources" / "111.json"))

    def test_creates_missing_research_dir(self) -> None:
        target = self.tmp / "new" / "deep"
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        code, _, _ = run_cli(["save", "--research-dir", str(target), "--url", URL_111], fetch)
        self.assertEqual((code, (target / "sources" / "111.json").is_file()), (0, True))

    def test_unverified_result_is_recorded_and_exit_1(self) -> None:
        code, out, _ = self.save_one(FakeFetch.status(404), "--json")
        recorded = json.loads(read_text(self.root / "sources" / "111.json"))["status"]
        self.assertEqual((code, recorded, json.loads(out)["summary"]), (1, "DELETED_OR_PRIVATE", {"total": 1, "verified": 0, "unverified": 1}))

    def test_sources_md_marks_unverified_entries(self) -> None:
        self.save_one(FakeFetch.status(404))
        self.assertIn("## [DELETED_OR_PRIVATE] @example_user / 111", read_text(self.root / "sources.md"))

    def test_invalid_url_is_not_saved(self) -> None:
        search = self.write_search('{"posts": [{"url": "http://x.com/a/status/1"}]}')
        code, out, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search), "--json"], FakeFetch.status(404))
        self.assertEqual((code, json.loads(out)["results"][0]["status"], list((self.root / "sources").iterdir())), (1, "INVALID_URL", []))

    def test_unreachable_does_not_overwrite_existing_record(self) -> None:
        self.save_one(FakeFetch.ok(oembed_body("example_user", "hello there")))
        code, _, _ = self.save_one(FakeFetch.status(500))
        kept = json.loads(read_text(self.root / "sources" / "111.json"))["status"]
        self.assertEqual((code, kept), (1, "VERIFIED"))

    def test_unreachable_is_recorded_when_nothing_exists(self) -> None:
        self.save_one(FakeFetch.status(500))
        recorded = json.loads(read_text(self.root / "sources" / "111.json"))["status"]
        self.assertEqual(recorded, "UNREACHABLE")

    def test_deleted_overwrites_previous_verified_record(self) -> None:
        self.save_one(FakeFetch.ok(oembed_body("example_user", "hello there")))
        self.save_one(FakeFetch.status(404))
        recorded = json.loads(read_text(self.root / "sources" / "111.json"))["status"]
        self.assertEqual(recorded, "DELETED_OR_PRIVATE")

    def test_batch_mixed_statuses_record_all_and_exit_1(self) -> None:
        search = self.write_search(
            json.dumps(
                {
                    "posts": [
                        {"url": "https://x.com/example_user/status/111"},
                        {"url": "https://x.com/example_user/status/222"},
                        {"url": "https://x.com/example_user/status/333"},
                    ]
                }
            )
        )
        fetch = FakeFetch(
            routes={
                "status%2F111": x_verify.FetchResponse(200, oembed_body("example_user", "hello there")),
                "status%2F222": x_verify.FetchResponse(404, b""),
                "status%2F333": x_verify.FetchResponse(200, oembed_body("someone_else", "hello there")),
            }
        )
        code, out, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search), "--json"], fetch)
        self.assertEqual((code, result_statuses(out)), (1, ["VERIFIED", "DELETED_OR_PRIVATE", "HANDLE_MISMATCH"]))

    def test_batch_all_verified_exits_0(self) -> None:
        search = self.write_search('{"posts": [{"url": "https://x.com/example_user/status/111"}, {"url": "https://x.com/example_user/status/222"}]}')
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        code, _, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search)], fetch)
        self.assertEqual(code, 0)

    def test_batch_deduplicates_by_post_id(self) -> None:
        search = self.write_search('{"posts": [{"url": "https://x.com/example_user/status/111"}, {"url": "https://twitter.com/example_user/status/111"}]}')
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search)], fetch)
        self.assertEqual(len(fetch.urls), 1)

    def test_batch_pauses_between_requests(self) -> None:
        search = self.write_search('{"posts": [{"url": "https://x.com/example_user/status/111"}, {"url": "https://x.com/example_user/status/222"}]}')
        pauses: list[float] = []
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        with contextlib.redirect_stdout(io.StringIO()):
            x_verify.main(
                ["save", "--research-dir", str(self.root), "--from-search-json", str(search)],
                fetch=fetch,
                clock=fixed_clock,
                sleep=pauses.append,
            )
        self.assertEqual(pauses, [0.5])

    def test_search_post_text_is_used_as_claimed_text(self) -> None:
        search = self.write_search('{"posts": [{"url": "https://x.com/example_user/status/111", "text": "a totally different sentence"}]}')
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        code, out, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search), "--json"], fetch)
        self.assertEqual((code, json.loads(out)["results"][0]["status"]), (1, "TEXT_MISMATCH"))

    def test_search_post_without_url_uses_handle_and_id(self) -> None:
        search = self.write_search('{"posts": [{"handle": "example_user", "post_id": "111"}]}')
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search)], fetch)
        self.assertEqual(fetch.urls, [OEMBED_URL_111])

    def test_search_json_with_duplicate_keys_is_usage_error(self) -> None:
        search = self.write_search('{"posts": [], "posts": []}')
        code, _, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search)], None)
        self.assertEqual(code, 2)

    def test_search_json_without_posts_is_usage_error(self) -> None:
        search = self.write_search('{"items": []}')
        code, _, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search)], None)
        self.assertEqual(code, 2)

    def test_search_post_without_any_url_is_usage_error(self) -> None:
        search = self.write_search('{"posts": [{"text": "x"}]}')
        code, _, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search)], None)
        self.assertEqual(code, 2)

    def test_missing_search_file_is_usage_error(self) -> None:
        code, _, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(self.tmp / "nope.json")], None)
        self.assertEqual(code, 2)

    def test_from_search_json_rejects_note_option(self) -> None:
        search = self.write_search('{"posts": []}')
        code, _, _ = run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search), "--note", "x"], None)
        self.assertEqual(code, 2)

    def test_relation_with_control_character_is_usage_error(self) -> None:
        code, _, _ = self.save_one(FakeFetch.status(404), "--relation", "bad\nvalue")
        self.assertEqual(code, 2)

    def test_note_may_contain_newline(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        self.save_one(fetch, "--note", "line1\nline2")
        saved = json.loads(read_text(self.root / "sources" / "111.json"))
        self.assertEqual(saved["note"], "line1\nline2")

    def test_symlinked_sources_dir_outside_root_is_refused(self) -> None:
        (self.root / "sources").symlink_to(self.outside, target_is_directory=True)
        code, _, _ = self.save_one(FakeFetch.ok(oembed_body("example_user", "hello there")))
        self.assertEqual((code, list(self.outside.iterdir())), (2, []))

    def test_symlinked_record_outside_root_is_refused(self) -> None:
        (self.root / "sources").mkdir()
        victim = self.outside / "victim.json"
        write_text(victim, "ORIGINAL")
        (self.root / "sources" / "111.json").symlink_to(victim)
        code, _, _ = self.save_one(FakeFetch.ok(oembed_body("example_user", "hello there")))
        self.assertEqual((code, read_text(victim)), (2, "ORIGINAL"))

    def test_symlinked_sources_md_outside_root_is_refused(self) -> None:
        victim = self.outside / "victim.md"
        write_text(victim, "ORIGINAL")
        (self.root / "sources.md").symlink_to(victim)
        code, _, _ = self.save_one(FakeFetch.ok(oembed_body("example_user", "hello there")))
        self.assertEqual((code, read_text(victim)), (2, "ORIGINAL"))

    def test_corrupt_existing_record_is_usage_error(self) -> None:
        (self.root / "sources").mkdir()
        write_text(self.root / "sources" / "999.json", "{not json")
        code, _, _ = self.save_one(FakeFetch.ok(oembed_body("example_user", "hello there")))
        self.assertEqual(code, 2)

    def test_non_numeric_json_files_in_sources_are_ignored(self) -> None:
        (self.root / "sources").mkdir()
        write_text(self.root / "sources" / "notes.json", "{not json")
        code, _, _ = self.save_one(FakeFetch.ok(oembed_body("example_user", "hello there")))
        self.assertEqual(code, 0)

    def test_external_text_is_neutralized_in_markdown(self) -> None:
        body = oembed_body("example_user", "&lt;script&gt;x&#x202e;y [link](http://e)")
        self.save_one(FakeFetch.ok(body))
        markdown = read_text(self.root / "sources.md")
        self.assertIn("> \\<script\\>x\\u202ey \\[link\\](http://e)", markdown)

    def test_verify_output_for_repost_hides_the_original_text(self) -> None:
        fetch = FakeFetch.ok(repost_body("example_user", "original_user", "999", "words written by someone else"))
        _, out, _ = run_cli(["verify", "--url", URL_111], fetch)
        self.assertNotIn("words written by someone else", out)
        self.assertIn("元投稿: https://x.com/original_user/status/999", out)

    def test_markdown_lists_entries_in_numeric_id_order(self) -> None:
        search = self.write_search('{"posts": [{"url": "https://x.com/example_user/status/1000"}, {"url": "https://x.com/example_user/status/99"}]}')
        fetch = FakeFetch.ok(oembed_body("example_user", "hello there"))
        run_cli(["save", "--research-dir", str(self.root), "--from-search-json", str(search)], fetch)
        headings = heading_lines(read_text(self.root / "sources.md"))
        self.assertEqual(headings, ["## [VERIFIED] @example_user / 99", "## [VERIFIED] @example_user / 1000"])


# --- check-report -------------------------------------------------------------


class CheckReportTests(TempDirCase):
    def seed(self, post_id: str, handle: str = "example_user", status: str = "VERIFIED", text: str = "hello there world") -> None:
        directory = self.root / "sources"
        directory.mkdir(exist_ok=True)
        record = {
            "post_id": post_id,
            "url": f"https://x.com/{handle}/status/{post_id}",
            "handle": handle,
            "status": status,
            "official_text": text,
        }
        write_text(directory / f"{post_id}.json", json.dumps(record))

    def check(self, report_text: str) -> tuple[int, dict]:
        report = self.root / "map.md"
        write_text(report, report_text)
        code, out, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report), "--json"])
        return code, json.loads(out)

    def types(self, result: dict) -> list[str]:
        return [v["type"] for v in result["violations"]]

    def test_verified_url_and_grounded_blockquote_pass(self) -> None:
        self.seed("111", text="the quick brown fox jumps over the lazy dog")
        code, result = self.check("https://x.com/example_user/status/111\n\n> brown fox jumps over\n")
        self.assertEqual((code, result["ok"], result["verified_count"], result["violations"]), (0, True, 1, []))

    def test_unsaved_url_is_flagged(self) -> None:
        self.seed("111")
        code, result = self.check("see https://x.com/example_user/status/111 and https://x.com/example_user/status/222\n")
        self.assertEqual((code, self.types(result), result["violations"][0]["post_id"]), (1, ["NOT_SAVED"], "222"))

    def test_deleted_url_is_flagged_with_its_status(self) -> None:
        self.seed("111", status="DELETED_OR_PRIVATE")
        code, result = self.check("https://x.com/example_user/status/111\n")
        self.assertEqual((code, self.types(result), result["violations"][0]["detail"]), (1, ["NOT_VERIFIED"], "状態が DELETED_OR_PRIVATE です"))

    def test_handle_mismatch_status_is_flagged(self) -> None:
        self.seed("111", status="HANDLE_MISMATCH")
        code, result = self.check("https://x.com/example_user/status/111\n")
        self.assertEqual((code, self.types(result)), (1, ["NOT_VERIFIED"]))

    def test_quote_is_not_grounded_by_a_record_that_is_not_verified(self) -> None:
        self.seed("222", status="REPOST", text="the quick brown fox jumps over the lazy dog")
        code, result = self.check("https://x.com/example_user/status/222\n\n> brown fox jumps over\n")
        self.assertEqual((code, self.types(result)), (1, ["NOT_VERIFIED", "UNGROUNDED_QUOTE"]))

    def test_quote_is_not_grounded_by_a_handle_mismatch_record_with_text(self) -> None:
        self.seed("111", status="HANDLE_MISMATCH", text="the quick brown fox jumps over the lazy dog")
        code, result = self.check("https://x.com/example_user/status/111\n\n> brown fox jumps over\n")
        self.assertEqual((code, self.types(result)), (1, ["NOT_VERIFIED", "UNGROUNDED_QUOTE"]))

    def test_handle_written_in_report_must_match_saved_handle(self) -> None:
        self.seed("111", handle="example_user")
        code, result = self.check("https://x.com/someone_else/status/111\n")
        self.assertEqual((code, self.types(result)), (1, ["URL_HANDLE_MISMATCH"]))

    def test_twitter_com_url_resolves_to_the_same_record(self) -> None:
        self.seed("111")
        code, result = self.check("https://twitter.com/example_user/status/111\n")
        self.assertEqual((code, result["post_ids"]), (0, ["111"]))

    def test_scheme_less_url_is_also_checked(self) -> None:
        code, result = self.check("x.com/example_user/status/999\n")
        self.assertEqual((code, self.types(result)), (1, ["NOT_SAVED"]))

    def test_lookalike_domain_is_not_treated_as_post_url(self) -> None:
        code, result = self.check("see notx.com/example_user/status/999 and sub.x.com/example_user/status/998\n")
        self.assertEqual((code, result["post_ids"]), (1, []))

    def test_report_without_urls_fails_for_lack_of_evidence(self) -> None:
        code, result = self.check("no sources here\n")
        self.assertEqual((code, result["ok"], result["verified_count"]), (1, False, 0))

    def test_ungrounded_blockquote_is_flagged(self) -> None:
        self.seed("111", text="the quick brown fox")
        code, result = self.check("https://x.com/example_user/status/111\n\n> a fabricated sentence about foxes\n")
        self.assertEqual((code, self.types(result)), (1, ["UNGROUNDED_QUOTE"]))

    def test_ungrounded_quote_reports_line_number(self) -> None:
        self.seed("111", text="the quick brown fox")
        _, result = self.check("title\n\nhttps://x.com/example_user/status/111\n\n> a fabricated sentence about foxes\n")
        self.assertEqual(result["violations"][0]["line"], 5)

    def test_blockquote_url_inside_the_block_is_used(self) -> None:
        self.seed("111", text="the quick brown fox")
        code, _ = self.check("> the quick brown fox https://x.com/example_user/status/111\n")
        self.assertEqual(code, 0)

    def test_grounded_kagi_quote_in_same_paragraph_passes(self) -> None:
        self.seed("111", text="alpha beta gamma delta epsilon zeta")
        code, _ = self.check("彼は「beta gamma delta epsilon」と述べた https://x.com/example_user/status/111\n")
        self.assertEqual(code, 0)

    def test_ungrounded_kagi_quote_is_flagged(self) -> None:
        self.seed("111", text="alpha beta gamma delta epsilon zeta")
        code, result = self.check("彼は「this was never said by anyone at all」と述べた https://x.com/example_user/status/111\n")
        self.assertEqual((code, self.types(result)), (1, ["UNGROUNDED_QUOTE"]))

    def test_short_kagi_quote_is_not_checked(self) -> None:
        self.seed("111", text="alpha beta gamma")
        code, _ = self.check("「短い引用」 https://x.com/example_user/status/111\n")
        self.assertEqual(code, 0)

    def test_kagi_quote_without_any_url_is_not_checked(self) -> None:
        self.seed("111", text="alpha beta gamma")
        code, result = self.check("https://x.com/example_user/status/111\n\nspacer paragraph\n\n本文の例として「unrelated sentence without any source」を示す\n")
        self.assertEqual((code, result["violations"]), (0, []))

    def test_kagi_quote_uses_url_in_previous_paragraph(self) -> None:
        self.seed("111", text="alpha beta gamma delta epsilon zeta")
        code, _ = self.check("https://x.com/example_user/status/111\n\n「alpha beta gamma delta」\n")
        self.assertEqual(code, 0)

    def test_blockquote_without_any_url_counts_as_unattributed_not_violation(self) -> None:
        self.seed("111")
        code, result = self.check("https://x.com/example_user/status/111\n\n\nplain note\n\n> a general note without source\n")
        self.assertEqual((code, result["unattributed_quote_blocks"], result["violations"]), (0, 1, []))

    def test_quote_may_omit_the_middle_with_ellipsis(self) -> None:
        self.seed("111", text="alpha beta gamma delta epsilon zeta")
        code, _ = self.check("https://x.com/example_user/status/111\n\n> alpha beta … epsilon zeta\n")
        self.assertEqual(code, 0)

    def test_ellipsis_does_not_excuse_a_fabricated_fragment(self) -> None:
        self.seed("111", text="alpha beta gamma delta epsilon zeta")
        code, result = self.check("https://x.com/example_user/status/111\n\n> alpha beta … invented tail\n")
        self.assertEqual((code, self.types(result)), (1, ["UNGROUNDED_QUOTE"]))

    def test_quote_is_compared_after_normalization(self) -> None:
        self.seed("111", text="alpha  beta\ngamma delta pic.twitter.com/abc")
        code, _ = self.check("https://x.com/example_user/status/111\n\n> alpha beta gamma delta\n")
        self.assertEqual(code, 0)

    def test_multiline_blockquote_is_joined(self) -> None:
        self.seed("111", text="alpha beta gamma delta")
        code, _ = self.check("https://x.com/example_user/status/111\n\n> alpha beta\n> gamma delta\n")
        self.assertEqual(code, 0)

    def test_table_row_with_url_and_quote_is_checked(self) -> None:
        self.seed("111", text="alpha beta gamma delta epsilon zeta")
        code, result = self.check("| 論点 | 投稿 |\n|---|---|\n| A | 「invented words that nobody wrote here」 https://x.com/example_user/status/111 |\n")
        self.assertEqual((code, self.types(result)), (1, ["UNGROUNDED_QUOTE"]))

    def test_quote_inside_code_fence_is_ignored(self) -> None:
        self.seed("111", text="alpha beta gamma")
        code, _ = self.check("https://x.com/example_user/status/111\n\n```\n> invented text inside a fence\n```\n")
        self.assertEqual(code, 0)

    def test_crlf_report_is_handled(self) -> None:
        self.seed("111", text="alpha beta gamma delta")
        report = self.root / "map.md"
        with open(report, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("https://x.com/example_user/status/111\r\n\r\n> alpha beta gamma\r\n")
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report)])
        self.assertEqual(code, 0)

    def test_plain_output_summarizes(self) -> None:
        self.seed("111")
        report = self.root / "map.md"
        write_text(report, "https://x.com/example_user/status/222\n")
        code, out, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report)])
        self.assertEqual((code, out.endswith("NG: 検証済み 0 件、違反 1 件\n")), (1, True))

    def test_report_outside_research_dir_is_usage_error(self) -> None:
        report = self.outside / "map.md"
        write_text(report, "https://x.com/example_user/status/111\n")
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report)])
        self.assertEqual(code, 2)

    def test_symlinked_report_escaping_root_is_usage_error(self) -> None:
        target = self.outside / "map.md"
        write_text(target, "https://x.com/example_user/status/111\n")
        (self.root / "map.md").symlink_to(target)
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(self.root / "map.md")])
        self.assertEqual(code, 2)

    def test_missing_research_dir_is_usage_error(self) -> None:
        report = self.tmp / "map.md"
        write_text(report, "x\n")
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.tmp / "absent"), "--report", str(report)])
        self.assertEqual(code, 2)

    def test_missing_report_is_usage_error(self) -> None:
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(self.root / "absent.md")])
        self.assertEqual(code, 2)

    def test_symlinked_source_escaping_root_is_usage_error(self) -> None:
        (self.root / "sources").mkdir()
        target = self.outside / "111.json"
        write_text(target, json.dumps({"status": "VERIFIED", "handle": "example_user", "official_text": "x"}))
        (self.root / "sources" / "111.json").symlink_to(target)
        report = self.root / "map.md"
        write_text(report, "https://x.com/example_user/status/111\n")
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report)])
        self.assertEqual(code, 2)

    def test_corrupt_source_is_usage_error(self) -> None:
        (self.root / "sources").mkdir()
        write_text(self.root / "sources" / "111.json", "{not json")
        report = self.root / "map.md"
        write_text(report, "https://x.com/example_user/status/111\n")
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report)])
        self.assertEqual(code, 2)

    def test_check_report_never_writes(self) -> None:
        self.seed("111")
        self.check("https://x.com/example_user/status/111\n")
        self.assertEqual(file_names_under(self.root), ["111.json", "map.md"])


class EndToEndTests(TempDirCase):
    def test_save_then_check_report_round_trip(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "alpha beta gamma delta"))
        run_cli(["save", "--research-dir", str(self.root), "--url", URL_111], fetch)
        report = self.root / "map.md"
        write_text(report, "https://x.com/example_user/status/111\n\n> alpha beta gamma\n")
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report)])
        self.assertEqual(code, 0)

    def test_report_with_fabricated_quote_fails_after_real_save(self) -> None:
        fetch = FakeFetch.ok(oembed_body("example_user", "alpha beta gamma delta"))
        run_cli(["save", "--research-dir", str(self.root), "--url", URL_111], fetch)
        report = self.root / "map.md"
        write_text(report, "https://x.com/example_user/status/111\n\n> something nobody ever posted\n")
        code, _, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report)])
        self.assertEqual(code, 1)

    def test_report_attributing_a_repost_to_the_reposter_fails(self) -> None:
        fetch = FakeFetch.ok(repost_body("example_user", "original_user", "999", "alpha beta gamma delta"))
        code_save, _, _ = run_cli(["save", "--research-dir", str(self.root), "--url", URL_111], fetch)
        report = self.root / "map.md"
        write_text(report, "https://x.com/example_user/status/111\n\n> alpha beta gamma\n")
        code, out, _ = run_cli(["check-report", "--research-dir", str(self.root), "--report", str(report), "--json"])
        self.assertEqual((code_save, code, [v["type"] for v in json.loads(out)["violations"]]), (1, 1, ["NOT_VERIFIED", "UNGROUNDED_QUOTE"]))


if __name__ == "__main__":
    unittest.main()
