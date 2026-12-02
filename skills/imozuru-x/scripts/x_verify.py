#!/usr/bin/env python3
"""X の投稿 URL を X 公式の oEmbed で照合し、捏造・誤帰属の引用を機械で止める道具。

調べものの報告に載った「この人がこう言った」を、本人の投稿そのもの（oEmbed が返す
原文）と突き合わせる。検索の要約や伝聞は証拠にならないため、報告に載る投稿 URL と
引用はすべて、ここで VERIFIED になった原文に戻れることを条件にする。

サブコマンド（終了コードはどれも 0=全件 VERIFIED / 1=未検証・不一致・削除・捏造あり / 2=引数・境界エラー）:
  verify        単一 URL を検証する（読み取り専用）
  save          検証結果を <research-dir>/sources/<post_id>.json に保存し sources.md を作り直す
  check-report  報告 Markdown の URL と引用を、保存済みの検証結果と照らす（読み取り専用）

通信先は固定の oEmbed だけで、X への投稿・更新は一切しない。標準ライブラリのみで動く。
"""
from __future__ import annotations

import argparse
import difflib
import html.parser
import http.client
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, NamedTuple

# --- 定数 -----------------------------------------------------------------

OEMBED_ENDPOINT = "https://publish.twitter.com/oembed"
# publish.twitter.com は 2026 年時点で publish.x.com へ 301 を返す。ドメイン移行の
# 同一事業者の別名だけをリダイレクト先として許し、それ以外のホストは拒否する。
ALLOWED_REDIRECT_HOSTS = frozenset({"publish.twitter.com", "publish.x.com"})
OEMBED_PATH = "/oembed"
MAX_RESPONSE_BYTES = 1024 * 1024
REQUEST_TIMEOUT_SECONDS = 10
# 連続して X に問い合わせるときの間隔。外のサイトに負荷をかけないための値。
REQUEST_INTERVAL_SECONDS = 0.5
MAX_BATCH_POSTS = 200
MAX_REPORT_BYTES = 4 * 1024 * 1024
MAX_SOURCE_JSON_BYTES = 1024 * 1024
MAX_SEARCH_JSON_BYTES = 8 * 1024 * 1024
# claimed が official の一部として通る最短の長さ。これより短い断片は、どんな投稿にも
# 含まれてしまい照合の意味が無いため、部分一致では通さない。
MIN_PARTIAL_CLAIM_CHARS = 6
FUZZY_MATCH_THRESHOLD = 0.85
# SequenceMatcher は二乗に近い計算量になるため、この長さを超える原文は粗い上界で比べる。
FUZZY_MAX_CHARS = 8000

VERIFIED = "VERIFIED"
HANDLE_MISMATCH = "HANDLE_MISMATCH"
REPOST = "REPOST"
TEXT_MISMATCH = "TEXT_MISMATCH"
DELETED_OR_PRIVATE = "DELETED_OR_PRIVATE"
UNREACHABLE = "UNREACHABLE"
INVALID_URL = "INVALID_URL"

EXIT_OK = 0
EXIT_UNVERIFIED = 1
EXIT_USAGE = 2

_POST_HOSTS = frozenset(
    f"{prefix}{domain}"
    for prefix in ("", "www.", "mobile.")
    for domain in ("x.com", "twitter.com")
)
_PATH_RE = re.compile(r"/([A-Za-z0-9_]{1,15})/status/([0-9]{1,25})/?")
_HANDLE_PATH_RE = re.compile(r"/([A-Za-z0-9_]{1,15})/?")
_POST_ID_RE = re.compile(r"[0-9]{1,25}")
_CONTROL_OR_SPACE_RE = re.compile(r"[\x00-\x20\x7f-\x9f]")
_WS_RE = re.compile(r"\s+")
# oEmbed の本文末尾に付く短縮メディア URL。画像の有無で文字列が変わるため、照合では落とす。
_TRAILING_LINKS_RE = re.compile(
    r"(?:(?:^|\s+)(?:https?://t\.co/\S+|pic\.(?:twitter|x)\.com/\S+))+$"
)
# 書き手が引用の途中を省くときに使う記号。省略の前後を別々の断片として照合する。
_ELLIPSIS_RE = re.compile(r"\[\s*(?:…|\.\.\.)\s*\]|（中略）|（略）|…+|\.{3,}")
# ソース内に生の制御文字を置かないため、範囲をコードポイントで持ち、実行時に正規表現へ組み立てる。
_INVISIBLE_RANGES = ((0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2069), (0xFEFF, 0xFEFF))
_INVISIBLE_RE = re.compile("[" + "".join(f"{chr(lo)}-{chr(hi)}" for lo, hi in _INVISIBLE_RANGES) + "]")
_SOURCE_FILE_RE = re.compile(r"[0-9]{1,25}\.json")
# 報告内の投稿 URL。スキーム省略の記法も検出し、他ドメインの一部（notx.com など）は検出しない。
POST_URL_IN_TEXT_RE = re.compile(
    r"(?<![A-Za-z0-9_.@-])(?:https?://)?(?:(?:www|mobile)\.)?(?:x|twitter)\.com"
    r"/([A-Za-z0-9_]{1,15})/status/([0-9]{1,25})(?![0-9])"
)
_QUOTE_LINE_RE = re.compile(r"^\s{0,3}(?:>\s?)+")
_KAGI_QUOTE_RE = re.compile(r"「([^「」]+)」")
KAGI_QUOTE_MIN_CHARS = 15


class ToolError(Exception):
    """引数・境界・入力ファイルの不備。終了コード 2 で利用者に知らせる。"""


class FetchError(Exception):
    """通信の失敗（タイムアウト・接続断・サイズ超過・許可外のリダイレクトなど）。"""


class FetchResponse(NamedTuple):
    """oEmbed への 1 回の問い合わせの結果。"""

    status: int
    body: bytes


Fetcher = Callable[[str], FetchResponse]
Clock = Callable[[], datetime]


# --- URL の正規化 -----------------------------------------------------------


@dataclass(frozen=True)
class PostRef:
    """検証済みの形に直した投稿の指し示し。"""

    handle: str
    post_id: str

    @property
    def canonical_url(self) -> str:
        return f"https://x.com/{self.handle}/status/{self.post_id}"


def parse_post_url(url: str) -> PostRef | None:
    """投稿 URL を厳密に解釈し、不正なら None を返す。

    SSRF と URL の取り違えを避けるため、スキームは https のみ、ホストは x.com と
    twitter.com（www.・mobile. 付きを含む）の完全一致のみとし、ユーザー情報・ポート・
    `%` を含むホストは通さない。クエリとフラグメントは捨て、返す値から URL を作り直す。
    """
    if _CONTROL_OR_SPACE_RE.search(url):
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return None
    # netloc をそのまま比べる。hostname や port を経由すると、`@`・`%`・`\` を使った
    # 取り違えの余地が残るため、許可リストとの完全一致だけで判定する。
    if parts.netloc.lower() not in _POST_HOSTS:
        return None
    match = _PATH_RE.fullmatch(parts.path)
    if match is None:
        return None
    return PostRef(handle=match.group(1), post_id=match.group(2))


def build_oembed_url(ref: PostRef) -> str:
    """検証済みの投稿から、固定エンドポイントへの oEmbed 問い合わせ URL を作る。"""
    quoted = urllib.parse.quote(ref.canonical_url, safe="")
    return f"{OEMBED_ENDPOINT}?omit_script=true&url={quoted}"


# --- HTTP ---------------------------------------------------------------------


class StrictRedirectHandler(urllib.request.HTTPRedirectHandler):
    """リダイレクト先も oEmbed の公式ホストに限る。

    既定のハンドラは任意のホストへ追従するため、応答を差し替えられると別の宛先へ
    通信が流れる。許可外はここで失敗にして、通信自体を起こさない。
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        parts = urllib.parse.urlsplit(newurl)
        allowed = (
            parts.scheme == "https"
            and parts.netloc in ALLOWED_REDIRECT_HOSTS
            and parts.path == OEMBED_PATH
        )
        if not allowed:
            raise urllib.error.URLError(f"許可されていないリダイレクト先: {parts.netloc}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_fetch(
    url: str,
    *,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> FetchResponse:
    """固定の oEmbed エンドポイントへ GET する。それ以外の URL は通信せず拒否する。"""
    if not url.startswith(OEMBED_ENDPOINT + "?"):
        raise FetchError("oEmbed 以外の URL には通信しません")
    active = opener or urllib.request.build_opener(StrictRedirectHandler)
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "imozuru-x/1.0"}
    )
    try:
        with active.open(request, timeout=timeout) as response:
            body = response.read(max_bytes + 1)
            status = response.status
    except urllib.error.HTTPError as err:
        # 404 などはここへ来る。本文は判定に不要なため読まない。
        err.close()
        return FetchResponse(status=err.code, body=b"")
    except (urllib.error.URLError, OSError, http.client.HTTPException) as err:
        raise FetchError(f"通信に失敗: {type(err).__name__}") from err
    if len(body) > max_bytes:
        raise FetchError("応答が上限サイズを超えました")
    return FetchResponse(status=status, body=body)


# --- oEmbed の解釈 ------------------------------------------------------------


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """重複キーを持つ JSON を拒否する。後勝ちで値が静かに入れ替わるのを防ぐ。"""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重複キー: {key}")
        result[key] = value
    return result


def loads_strict(text: str) -> Any:
    """重複キーを許さない JSON の読み込み。"""
    return json.loads(text, object_pairs_hook=_reject_duplicate_keys)


class _TweetParser(html.parser.HTMLParser):
    """oEmbed の blockquote から、最初の <p> の本文と末尾リンクの日付（とそのリンク先）を抽出する。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_quote = False
        self._quote_seen = False
        self._paragraph_state = 0  # 0=前, 1=本文の中, 2=本文のあと
        self._in_date = False
        self._text_parts: list[str] = []
        self._date_parts: list[str] = []
        self.date = ""
        self.date_href: str | None = None

    @property
    def text(self) -> str | None:
        if self._paragraph_state != 2:
            return None
        return "".join(self._text_parts).strip()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "blockquote" and not self._quote_seen:
            classes = (dict(attrs).get("class") or "").split()
            if "twitter-tweet" in classes:
                self._in_quote = True
                self._quote_seen = True
            return
        if not self._in_quote:
            return
        if tag == "p" and self._paragraph_state == 0:
            self._paragraph_state = 1
        elif tag == "br" and self._paragraph_state == 1:
            self._text_parts.append("\n")
        elif tag == "a" and self._paragraph_state == 2:
            href = (dict(attrs).get("href") or "").strip()
            if not href:
                # href の無い <a> は署名の日付リンクではない。先に読んだ署名を上書きしない。
                return
            self._in_date = True
            self._date_parts = []
            self.date_href = href

    def handle_endtag(self, tag: str) -> None:
        if not self._in_quote:
            return
        if tag == "p" and self._paragraph_state == 1:
            self._paragraph_state = 2
        elif tag == "a" and self._in_date:
            self._in_date = False
            self.date = "".join(self._date_parts).strip()
        elif tag == "blockquote":
            self._in_quote = False

    def handle_data(self, data: str) -> None:
        if self._paragraph_state == 1 and self._in_quote:
            self._text_parts.append(data)
        elif self._in_date:
            self._date_parts.append(data)


def _parse_tweet(oembed_html: str) -> _TweetParser:
    parser = _TweetParser()
    parser.feed(oembed_html)
    parser.close()
    return parser


def extract_tweet(oembed_html: str) -> tuple[str, str] | None:
    """oEmbed の HTML から (本文, 日付表記) を返す。本文が見つからなければ None。"""
    parser = _parse_tweet(oembed_html)
    text = parser.text
    if text is None:
        return None
    return text, parser.date


def signature_post_ref(oembed_html: str) -> PostRef | None:
    """oEmbed の HTML の署名（日付リンク）が指す投稿。読めなければ None。

    リポストの ID を問い合わせると、author_url はリポストした人を指すが、本文と署名は
    元の投稿のものになる。この関数の結果と author_url を比べるとリポストを見分けられる。
    """
    href = _parse_tweet(oembed_html).date_href
    return parse_post_url(href) if href is not None else None


def handle_from_author_url(author_url: str) -> str | None:
    """oEmbed の author_url から公式ハンドルを抽出する。"""
    parts = urllib.parse.urlsplit(author_url)
    if parts.scheme != "https" or parts.netloc.lower() not in _POST_HOSTS:
        return None
    match = _HANDLE_PATH_RE.fullmatch(parts.path)
    return match.group(1) if match else None


# --- 本文の照合 ---------------------------------------------------------------


def normalize_text(text: str) -> str:
    """照合用の正規化。NFC・空白の単一化・末尾の短縮メディア URL の除去。

    NFKC は全角英数や丸数字を別の文字に変えて意味を動かすため使わない。
    """
    composed = unicodedata.normalize("NFC", text)
    collapsed = _WS_RE.sub(" ", composed).strip()
    return _TRAILING_LINKS_RE.sub("", collapsed).strip()


def compare_text(claimed: str, official: str) -> tuple[bool, float | None]:
    """主張本文と公式原文を照合し、(一致したか, 比率) を返す。主張が空なら (True, None)。

    一致は「主張が原文の一部」か「文字列の類似度が閾値以上」のとき。原文が主張の一部に
    すぎない場合（主張が長く膨らんでいる場合）は、捏造の追記を許さないため通さない。
    """
    norm_claimed = normalize_text(claimed)
    norm_official = normalize_text(official)
    if not norm_claimed:
        return True, None
    if norm_claimed == norm_official:
        return True, 1.0
    if len(norm_claimed) >= MIN_PARTIAL_CLAIM_CHARS and norm_claimed in norm_official:
        return True, 1.0
    matcher = difflib.SequenceMatcher(None, norm_claimed, norm_official, autojunk=False)
    if len(norm_claimed) > FUZZY_MAX_CHARS or len(norm_official) > FUZZY_MAX_CHARS:
        ratio = matcher.quick_ratio()
    else:
        ratio = matcher.ratio()
    return ratio >= FUZZY_MATCH_THRESHOLD, round(ratio, 4)


# --- 検証 ---------------------------------------------------------------------


@dataclass
class VerifyResult:
    """1 件の投稿の検証結果。"""

    url: str
    status: str
    post_id: str | None = None
    handle: str | None = None
    official_handle: str | None = None
    author_name: str | None = None
    date: str | None = None
    official_text: str | None = None
    claimed_text: str | None = None
    match_ratio: float | None = None
    detail: str = ""
    # REPOST のときだけ、本文の持ち主である元投稿の URL。本文そのものは official_text へ入れない
    # （リポストした人の記録に他人の本文が混ざり、引用の根拠として通ってしまうため）。
    repost_of: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "post_id": self.post_id,
            "handle": self.handle,
            "official_handle": self.official_handle,
            "author_name": self.author_name,
            "date": self.date,
            "status": self.status,
            "official_text": self.official_text,
            "claimed_text": self.claimed_text,
            "match_ratio": self.match_ratio,
            "detail": self.detail,
            "repost_of": self.repost_of,
        }


def _parse_oembed_payload(body: bytes) -> dict[str, Any] | None:
    try:
        payload = loads_strict(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def verify_post(url: str, claimed_text: str | None, fetch: Fetcher) -> VerifyResult:
    """投稿 URL を oEmbed で実在確認し、ハンドルと（あれば）主張本文を照合する。"""
    ref = parse_post_url(url)
    if ref is None:
        return VerifyResult(url=url, status=INVALID_URL, detail="投稿 URL の形式が不正です")
    claimed = claimed_text if claimed_text and claimed_text.strip() else None
    base = VerifyResult(
        url=ref.canonical_url,
        status=UNREACHABLE,
        post_id=ref.post_id,
        handle=ref.handle,
        claimed_text=claimed,
    )
    try:
        response = fetch(build_oembed_url(ref))
    except FetchError as err:
        base.detail = str(err)
        return base
    if response.status in (401, 403, 404):
        base.status = DELETED_OR_PRIVATE
        base.detail = f"oEmbed が HTTP {response.status} を返しました"
        return base
    if response.status != 200:
        base.detail = f"oEmbed が HTTP {response.status} を返しました"
        return base
    payload = _parse_oembed_payload(response.body)
    if payload is None:
        base.detail = "oEmbed の応答を JSON として読めません"
        return base
    oembed_html = payload.get("html")
    author_url = payload.get("author_url")
    # 本文・日付・署名は同じ HTML から取るため、パースは 1 回で済ませる。
    tweet = _parse_tweet(oembed_html) if isinstance(oembed_html, str) else None
    extracted = (tweet.text, tweet.date) if tweet is not None and tweet.text is not None else None
    signature = parse_post_url(tweet.date_href) if tweet is not None and tweet.date_href is not None else None
    official_handle = handle_from_author_url(author_url) if isinstance(author_url, str) else None
    if extracted is None or official_handle is None:
        base.detail = "oEmbed の応答から本文または投稿者を取り出せません"
        return base
    if signature is None:
        # 署名が読めないと、本文の書き手が author_url の人かを確かめられない（リポストを見分けられない）。
        # oEmbed の HTML の形が変わった時に黙って VERIFIED にしないよう、未検証で止める。
        base.detail = "oEmbed の応答の署名（日付リンク）から投稿を特定できません"
        return base
    official_text, date = extracted
    author_name = payload.get("author_name")
    base.official_handle = official_handle
    base.author_name = author_name if isinstance(author_name, str) else None
    # リポストの判定は URL のハンドルの確認より先に行う。元の投稿者のハンドルや /i/status/ の
    # URL でリポストの ID を渡された時も、最初の照合で元の投稿の URL を示せる。
    if signature.post_id != ref.post_id and signature.handle.casefold() != official_handle.casefold():
        # リポスト: 本文と日付は @official_handle ではなく元の投稿者のもの。リポストした人の
        # 記録へ混ぜず、元の投稿の URL だけを残し、照合は元の投稿で行う形にする。
        base.status = REPOST
        base.repost_of = signature.canonical_url
        base.detail = (
            f"@{official_handle} によるリポストです。本文は @{signature.handle} の投稿のもので、"
            f"元の投稿 {signature.canonical_url} を照合してください"
        )
        return base
    if official_handle.casefold() != ref.handle.casefold():
        base.official_text = official_text
        base.date = date
        base.status = HANDLE_MISMATCH
        base.detail = f"URL のハンドル @{ref.handle} と公式の投稿者 @{official_handle} が違います"
        return base
    # 以降は公式の大小文字に揃える。
    base.official_text = official_text
    base.date = date
    base.handle = official_handle
    matched, ratio = compare_text(claimed or "", official_text)
    base.match_ratio = ratio
    if not matched:
        base.status = TEXT_MISMATCH
        base.detail = "主張本文が公式原文と食い違います"
        return base
    base.status = VERIFIED
    return base


# --- ファイル入出力（境界と原子的書き込み） ---------------------------------------


def resolve_dir(path_arg: str, *, create: bool) -> Path:
    """調査フォルダを入口で 1 回だけ realpath に直し、以降は解決済みの値だけを使う。"""
    root = Path(os.path.realpath(path_arg))
    if root.exists() and not root.is_dir():
        raise ToolError(f"フォルダではありません: {path_arg}")
    if not root.exists():
        if not create:
            raise ToolError(f"フォルダがありません: {path_arg}")
        root.mkdir(parents=True, exist_ok=True)
    return root


def ensure_inside(root: Path, path: Path) -> Path:
    """path を解決し、root の外を指す symlink なら拒否する。解決済みの値を返す。"""
    resolved = Path(os.path.realpath(path))
    if not resolved.is_relative_to(root):
        raise ToolError(f"調査フォルダの外を指しています: {path.name}")
    return resolved


def read_text_limited(path: Path, limit: int) -> str:
    """UTF-8 のテキストを上限つきで読む。"""
    try:
        with open(path, "r", encoding="utf-8", newline="\n") as handle:
            text = handle.read(limit + 1)
    except UnicodeDecodeError as err:
        raise ToolError(f"UTF-8 として読めません: {path.name}") from err
    except OSError as err:
        raise ToolError(f"読み込めません: {path.name} ({type(err).__name__})") from err
    if len(text) > limit:
        raise ToolError(f"ファイルが上限サイズを超えています: {path.name}")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def atomic_write_text(target: Path, text: str) -> None:
    """同じフォルダに一時ファイルを作ってから置き換える。途中で落ちても半端なファイルを残さない。"""
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def sources_dir_of(root: Path, *, create: bool) -> Path:
    """<root>/sources を返す。symlink で root の外へ逃がされていれば拒否する。"""
    path = root / "sources"
    ensure_inside(root, path)
    if create:
        path.mkdir(exist_ok=True)
    return path


def load_source(root: Path, path: Path) -> dict[str, Any]:
    """保存済みの 1 件を読む。境界外・壊れた JSON は ToolError にする。"""
    resolved = ensure_inside(root, path)
    text = read_text_limited(resolved, MAX_SOURCE_JSON_BYTES)
    try:
        data = loads_strict(text)
    except ValueError as err:
        raise ToolError(f"保存済みの検証結果が壊れています: {path.name}") from err
    if not isinstance(data, dict) or not isinstance(data.get("status"), str):
        raise ToolError(f"保存済みの検証結果の形が不正です: {path.name}")
    return data


def iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# --- sources.md の生成 ----------------------------------------------------------


def _invisible_to_escape(match: re.Match[str]) -> str:
    return f"\\u{ord(match.group()):04x}"


def _md_text(text: str) -> str:
    """Markdown と生の HTML として解釈されないよう、外部由来の文字列を無害にする。"""
    escaped = text
    for char in ("\\", "`", "[", "]", "<", ">"):
        escaped = escaped.replace(char, "\\" + char)
    # 見えない制御文字の置き換えは、バックスラッシュの退避より後に行う（先だと二重に退避される）。
    return _INVISIBLE_RE.sub(_invisible_to_escape, escaped)


def _one_line(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def render_sources_md(entries: list[dict[str, Any]]) -> str:
    """保存済みの検証結果から sources.md の本文を決定論的に作る。"""
    ordered = sorted(entries, key=lambda e: (int(str(e.get("post_id", "0"))), str(e.get("url", ""))))
    verified = sum(1 for e in ordered if e.get("status") == VERIFIED)
    lines = [
        "# 一次投稿の検証記録",
        "",
        "X 公式の oEmbed で原文を照合した結果。`x_verify.py save` が自動で作り直すため、手で編集しない。",
        "",
        f"検証 {len(ordered)} 件、うち VERIFIED は {verified} 件、未検証は {len(ordered) - verified} 件。",
    ]
    for entry in ordered:
        status = str(entry.get("status", ""))
        handle = str(entry.get("handle") or "?")
        lines += ["", f"## [{status}] @{_md_text(handle)} / {entry.get('post_id')}", ""]
        lines.append(f"- URL: {_md_text(str(entry.get('url', '')))}")
        author = entry.get("author_name")
        account = f"{_md_text(_one_line(author))} (@{_md_text(handle)})" if author else f"@{_md_text(handle)}"
        lines.append(f"- アカウント: {account}")
        lines.append(f"- 日時: {_md_text(_one_line(str(entry.get('date') or '不明')))}")
        lines.append(f"- 検証時刻: {_md_text(str(entry.get('verified_at') or '不明'))}")
        if entry.get("repost_of"):
            lines.append(f"- 元投稿: {_md_text(_one_line(str(entry['repost_of'])))}")
        if entry.get("relation"):
            lines.append(f"- 関係: {_md_text(_one_line(str(entry['relation'])))}")
        if entry.get("note"):
            lines.append(f"- 備考: {_md_text(_one_line(str(entry['note'])))}")
        if status != VERIFIED and entry.get("detail"):
            lines.append(f"- 未検証の理由: {_md_text(_one_line(str(entry['detail'])))}")
        official = entry.get("official_text")
        lines.append("")
        if official:
            for line in str(official).split("\n"):
                lines.append(f"> {_md_text(line)}".rstrip())
        elif status == REPOST:
            lines.append("> （リポストのため元投稿の本文はここに掲載していません）")
        else:
            lines.append("> （公式原文は取得できていません）")
    return "\n".join(lines) + "\n"


def regenerate_sources_md(root: Path) -> list[dict[str, Any]]:
    """sources/ の全 JSON から sources.md を作り直し、読み込んだ全件を返す。"""
    directory = sources_dir_of(root, create=True)
    entries = [
        load_source(root, path)
        for path in sorted(directory.iterdir())
        if _SOURCE_FILE_RE.fullmatch(path.name)
    ]
    target = root / "sources.md"
    ensure_inside(root, target)
    atomic_write_text(target, render_sources_md(entries))
    return entries


# --- save ---------------------------------------------------------------------


@dataclass
class SaveItem:
    """save に渡す 1 件分の入力。"""

    url: str
    claimed_text: str | None = None
    relation: str | None = None
    note: str | None = None


def _check_label(name: str, value: str | None, *, max_len: int, allow_newline: bool) -> str | None:
    """利用者が付けるラベル・備考を検査する。制御文字は改変せず拒否する。"""
    if value is None:
        return None
    allowed = "\n\t" if allow_newline else ""
    if len(value) > max_len or any(
        (ord(ch) < 0x20 or ord(ch) == 0x7F) and ch not in allowed for ch in value
    ):
        raise ToolError(f"{name} が長すぎるか、制御文字を含みます")
    return value


def items_from_search_json(path_arg: str) -> list[SaveItem]:
    """`x_search.py search --json` の出力（posts 配列）を SaveItem の列に直す。"""
    path = Path(os.path.realpath(path_arg))
    if not path.is_file():
        raise ToolError(f"ファイルがありません: {path_arg}")
    try:
        document = loads_strict(read_text_limited(path, MAX_SEARCH_JSON_BYTES))
    except ValueError as err:
        raise ToolError("検索結果 JSON を読めません（形式不正か重複キー）") from err
    posts = document.get("posts") if isinstance(document, dict) else None
    if not isinstance(posts, list):
        raise ToolError("検索結果 JSON に posts 配列がありません")
    if len(posts) > MAX_BATCH_POSTS:
        raise ToolError(f"一度に検証できるのは {MAX_BATCH_POSTS} 件までです")
    items: list[SaveItem] = []
    for index, post in enumerate(posts):
        if not isinstance(post, dict):
            raise ToolError(f"posts[{index}] がオブジェクトではありません")
        url = post.get("url")
        if not isinstance(url, str):
            handle, post_id = post.get("handle"), post.get("post_id", post.get("id"))
            if not isinstance(handle, str) or not isinstance(post_id, (str, int)):
                raise ToolError(f"posts[{index}] に url がありません")
            url = f"https://x.com/{handle}/status/{post_id}"
        claimed = post.get("text", post.get("claimed_text"))
        relation = post.get("relation")
        note = post.get("note")
        items.append(
            SaveItem(
                url=url,
                claimed_text=claimed if isinstance(claimed, str) else None,
                relation=_check_label("relation", relation if isinstance(relation, str) else None, max_len=64, allow_newline=False),
                note=_check_label("note", note if isinstance(note, str) else None, max_len=1000, allow_newline=True),
            )
        )
    return items


@dataclass
class SaveOutcome:
    results: list[tuple[VerifyResult, str | None]] = field(default_factory=list)
    entries: list[dict[str, Any]] = field(default_factory=list)


def run_save(
    root: Path,
    items: list[SaveItem],
    fetch: Fetcher,
    clock: Clock,
    sleep: Callable[[float], None],
) -> SaveOutcome:
    """各件を検証して保存し、sources.md を作り直す。

    一時的な通信失敗（UNREACHABLE）では、すでにある検証結果を上書きしない。
    成功済みの記録が、ネットワークの調子ひとつで消えるのを避けるため。
    """
    directory = sources_dir_of(root, create=True)
    outcome = SaveOutcome()
    seen: set[str] = set()
    first = True
    for item in items:
        ref = parse_post_url(item.url)
        if ref is not None and ref.post_id in seen:
            continue
        if ref is not None:
            seen.add(ref.post_id)
        if not first and ref is not None:
            sleep(REQUEST_INTERVAL_SECONDS)
        first = False
        result = verify_post(item.url, item.claimed_text, fetch)
        saved_name: str | None = None
        if result.post_id is not None:
            target = directory / f"{result.post_id}.json"
            ensure_inside(root, target)
            keep_existing = result.status == UNREACHABLE and os.path.lexists(target)
            if not keep_existing:
                record = result.to_dict()
                record["relation"] = item.relation
                record["note"] = item.note
                record["verified_at"] = iso_utc(clock())
                atomic_write_text(
                    target,
                    json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                )
                saved_name = f"sources/{target.name}"
        outcome.results.append((result, saved_name))
    outcome.entries = regenerate_sources_md(root)
    return outcome


# --- check-report -------------------------------------------------------------


@dataclass(frozen=True)
class _Unit:
    """報告を、引用ブロックか通常の段落（表の 1 行を含む）に区切った 1 単位。"""

    kind: str  # "quote" | "text"
    line: int
    text: str


def _split_units(report: str) -> list[_Unit]:
    units: list[_Unit] = []
    buffer: list[str] = []
    kind = "text"
    start = 1
    in_fence = False

    def flush() -> None:
        if buffer:
            units.append(_Unit(kind=kind, line=start, text=" ".join(buffer)))
            buffer.clear()

    for number, raw in enumerate(report.split("\n"), start=1):
        stripped = raw.strip()
        if stripped.startswith(("```", "~~~")):
            flush()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not stripped:
            flush()
            continue
        is_quote = _QUOTE_LINE_RE.match(raw) is not None
        is_row = stripped.startswith("|")
        new_kind = "quote" if is_quote else "text"
        if buffer and (new_kind != kind or is_row):
            flush()
        if not buffer:
            kind, start = new_kind, number
        buffer.append(_QUOTE_LINE_RE.sub("", raw).strip() if is_quote else stripped)
        if is_row:
            flush()
    flush()
    return units


def _post_ids_in(text: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in POST_URL_IN_TEXT_RE.finditer(text)]


def _quote_is_grounded(quote: str, official: str) -> bool:
    """引用が原文に含まれるか。省略記号で区切られた各断片が、原文に順不同で含まれればよい。"""
    official_norm = normalize_text(official)
    fragments = [normalize_text(piece) for piece in _ELLIPSIS_RE.split(quote)]
    return all(piece in official_norm for piece in fragments if piece)


@dataclass
class ReportCheck:
    violations: list[dict[str, Any]] = field(default_factory=list)
    post_ids: list[str] = field(default_factory=list)
    verified_count: int = 0
    unattributed_quote_blocks: int = 0

    @property
    def ok(self) -> bool:
        return not self.violations and self.verified_count >= 1


def check_report(root: Path, report_text: str) -> ReportCheck:
    """報告の投稿 URL と引用を、保存済みの検証結果に照らして違反を集める。"""
    check = ReportCheck()
    directory = sources_dir_of(root, create=False)
    sources: dict[str, dict[str, Any] | None] = {}

    def source_of(post_id: str) -> dict[str, Any] | None:
        if post_id not in sources:
            path = directory / f"{post_id}.json"
            sources[post_id] = load_source(root, path) if os.path.lexists(path) else None
        return sources[post_id]

    def add(kind: str, post_id: str | None, line: int, detail: str) -> None:
        check.violations.append({"type": kind, "post_id": post_id, "line": line, "detail": detail})

    report_lines = report_text.split("\n")
    first_line_of: dict[str, int] = {}
    handle_in_report: dict[str, str] = {}
    for number, line in enumerate(report_lines, start=1):
        for handle, post_id in _post_ids_in(line):
            first_line_of.setdefault(post_id, number)
            handle_in_report.setdefault(post_id, handle)
    check.post_ids = list(first_line_of)

    for post_id, line in first_line_of.items():
        entry = source_of(post_id)
        if entry is None:
            add("NOT_SAVED", post_id, line, "検証結果が保存されていません（save が要ります）")
            continue
        if entry["status"] != VERIFIED:
            add("NOT_VERIFIED", post_id, line, f"状態が {entry['status']} です")
            continue
        check.verified_count += 1
        saved_handle = str(entry.get("handle") or "")
        if saved_handle.casefold() != handle_in_report[post_id].casefold():
            add(
                "URL_HANDLE_MISMATCH",
                post_id,
                line,
                f"報告の @{handle_in_report[post_id]} と検証済みの @{saved_handle} が違います",
            )

    units = _split_units(report_text)
    for index, unit in enumerate(units):
        own_ids = [post_id for _, post_id in _post_ids_in(unit.text)]
        previous_ids = [pid for _, pid in _post_ids_in(units[index - 1].text)] if index else []
        candidates = own_ids or previous_ids
        if unit.kind == "quote":
            quotes = [unit.text] if normalize_text(unit.text) else []
        else:
            quotes = [
                q for q in _KAGI_QUOTE_RE.findall(unit.text)
                if len(normalize_text(q)) >= KAGI_QUOTE_MIN_CHARS
            ]
        for quote in (POST_URL_IN_TEXT_RE.sub("", q) for q in quotes):
            if not candidates:
                if unit.kind == "quote":
                    check.unattributed_quote_blocks += 1
                continue
            # 状態が VERIFIED の記録だけを根拠にする。リポストや不一致の古い記録に本文が
            # 残っていても、他人の本文や別人の投稿を引用の裏づけにしないため。
            grounded = any(
                (entry := source_of(pid)) is not None
                and entry.get("status") == VERIFIED
                and isinstance(entry.get("official_text"), str)
                and _quote_is_grounded(quote, entry["official_text"])
                for pid in candidates
            )
            if not grounded:
                add(
                    "UNGROUNDED_QUOTE",
                    candidates[0],
                    unit.line,
                    f"引用が公式原文に見つかりません: {_one_line(quote)[:60]}",
                )
    return check


# --- CLI ----------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="x_verify.py",
        description="X の投稿を公式 oEmbed で照合する（読み取り専用）",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    verify = sub.add_parser("verify", help="単一 URL を検証する", allow_abbrev=False)
    verify.add_argument("--url", required=True)
    verify.add_argument("--claimed-text")
    verify.add_argument("--json", action="store_true", dest="as_json")

    save = sub.add_parser("save", help="検証結果を保存し sources.md を作り直す", allow_abbrev=False)
    save.add_argument("--research-dir", required=True)
    source = save.add_mutually_exclusive_group(required=True)
    source.add_argument("--url")
    source.add_argument("--from-search-json")
    save.add_argument("--claimed-text")
    save.add_argument("--relation")
    save.add_argument("--note")
    save.add_argument("--json", action="store_true", dest="as_json")

    check = sub.add_parser("check-report", help="報告の URL と引用を検査する", allow_abbrev=False)
    check.add_argument("--research-dir", required=True)
    check.add_argument("--report", required=True)
    check.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _describe(result: VerifyResult) -> str:
    lines = [f"{result.status}  {result.url}"]
    if result.official_handle:
        who = f"{result.author_name} (@{result.official_handle})" if result.author_name else f"@{result.official_handle}"
        lines.append(f"  アカウント: {who}  日時: {result.date or '不明'}")
    if result.repost_of:
        lines.append(f"  元投稿: {result.repost_of}")
    if result.official_text:
        lines.append(f"  原文: {_one_line(result.official_text)}")
    if result.status != VERIFIED and result.detail:
        lines.append(f"  理由: {result.detail}")
    return "\n".join(lines)


def _cmd_verify(args: argparse.Namespace, fetch: Fetcher) -> int:
    result = verify_post(args.url, args.claimed_text, fetch)
    if args.as_json:
        _emit_json(result.to_dict())
    else:
        sys.stdout.write(_describe(result) + "\n")
    return EXIT_OK if result.status == VERIFIED else EXIT_UNVERIFIED


def _cmd_save(
    args: argparse.Namespace, fetch: Fetcher, clock: Clock, sleep: Callable[[float], None]
) -> int:
    if args.from_search_json:
        if args.claimed_text or args.relation or args.note:
            raise ToolError("--from-search-json と --claimed-text/--relation/--note は併用できません")
        items = items_from_search_json(args.from_search_json)
    else:
        items = [
            SaveItem(
                url=args.url,
                claimed_text=args.claimed_text,
                relation=_check_label("relation", args.relation, max_len=64, allow_newline=False),
                note=_check_label("note", args.note, max_len=1000, allow_newline=True),
            )
        ]
    root = resolve_dir(args.research_dir, create=True)
    outcome = run_save(root, items, fetch, clock, sleep)
    total = len(outcome.results)
    verified = sum(1 for result, _ in outcome.results if result.status == VERIFIED)
    if args.as_json:
        _emit_json(
            {
                "results": [
                    {**result.to_dict(), "saved_as": saved} for result, saved in outcome.results
                ],
                "summary": {"total": total, "verified": verified, "unverified": total - verified},
                "sources_md": "sources.md",
            }
        )
    else:
        for result, saved in outcome.results:
            sys.stdout.write(_describe(result) + (f"\n  保存: {saved}" if saved else "\n  保存: なし") + "\n")
        sys.stdout.write(f"検証 {total} 件、VERIFIED {verified} 件、未検証 {total - verified} 件。sources.md を更新しました。\n")
    return EXIT_OK if verified == total else EXIT_UNVERIFIED


def _cmd_check_report(args: argparse.Namespace) -> int:
    root = resolve_dir(args.research_dir, create=False)
    report_path = ensure_inside(root, Path(os.path.realpath(args.report)))
    if not report_path.is_file():
        raise ToolError(f"報告ファイルがありません: {args.report}")
    check = check_report(root, read_text_limited(report_path, MAX_REPORT_BYTES))
    if args.as_json:
        _emit_json(
            {
                "ok": check.ok,
                "post_ids": check.post_ids,
                "verified_count": check.verified_count,
                "violations": check.violations,
                "unattributed_quote_blocks": check.unattributed_quote_blocks,
            }
        )
    else:
        for violation in check.violations:
            sys.stdout.write(
                f"{violation['type']}  行 {violation['line']}  {violation['post_id']}  {violation['detail']}\n"
            )
        if check.verified_count == 0 and not check.violations:
            sys.stdout.write("検証済みの投稿 URL が 1 件もありません\n")
        sys.stdout.write(
            f"{'OK' if check.ok else 'NG'}: 検証済み {check.verified_count} 件、違反 {len(check.violations)} 件\n"
        )
    return EXIT_OK if check.ok else EXIT_UNVERIFIED


def main(
    argv: list[str] | None = None,
    *,
    fetch: Fetcher | None = None,
    clock: Clock | None = None,
    sleep: Callable[[float], None] | None = None,
) -> int:
    """CLI の入口。fetch・clock・sleep は試験で差し替えるための口。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as err:
        return int(err.code) if isinstance(err.code, int) else EXIT_USAGE
    try:
        if args.command == "verify":
            return _cmd_verify(args, fetch or http_fetch)
        if args.command == "save":
            return _cmd_save(args, fetch or http_fetch, clock or _utc_now, sleep or time.sleep)
        return _cmd_check_report(args)
    except ToolError as err:
        if args.as_json:
            _emit_json({"error": str(err)})
        sys.stderr.write(f"x_verify.py: {err}\n")
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
