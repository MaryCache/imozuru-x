# 検索バックエンド・隔離実行・oEmbed 照合ガイド

本書は検索バックエンド（Grok Build CLI・xAI Responses API）の隔離実行・X 公式 oEmbed 照合・安全境界を扱う参照文書であり、7 軸の検索戦略は [search-strategy.md](search-strategy.md) に分ける。

## 1. 検索バックエンドと隔離実行

`scripts/x_search.py` は `--backend auto` で Grok Build CLI（サブスク枠・既定）を優先し、未導入時は環境変数 `XAI_API_KEY` で xAI Responses API（`https://api.x.ai/v1/responses`）へ自動で切り替える。

| 項目 | `grok`（Grok Build CLI・既定） | `api`（xAI Responses API） |
|---|---|---|
| 前提 | `grok` 導入済みかつ `grok login --device-auth` 済み | 環境変数 `XAI_API_KEY` を設定済み |
| 課金枠 | grok.com のサブスクリプション枠 | xAI API の従量課金 |
| 既定モデル | `grok-4.7-build-fast` | `grok-4-fast` |
| 隔離・実行方法 | 一時ディレクトリを `HOME` にして `~/.grok` だけを結ぶ | 固定エンドポイント `https://api.x.ai/v1/responses` へ HTTPS POST |
| 除外ハンドル上限 | 最大 20 件（クエリと出力側で除外） | API 制約により最大 10 件（超過は出力側で除外） |

素の `grok` CLI を直接呼ぶと個人の `CLAUDE.md` やスキル一覧まで読み込まれるため、`scripts/x_search.py` は一時ディレクトリを `HOME` にして `~/.grok` だけをつなぎ（190 スキル導入環境での実測例で入力トークンを 52,916→13,666 と約 74% 削減）、`--json-schema` 実行時に出力される連結 JSON からも末尾の非空オブジェクトを復元する。

## 2. 公式 oEmbed 照合の 7 ステータスと引用検査

`scripts/x_verify.py` は認証不要の公式エンドポイント（`https://publish.twitter.com/oembed?omit_script=true`、リダイレクト先は `https://publish.x.com/oembed` のみ許可）で実在・投稿者ハンドル・本文一致を検証し、`save` で `sources.json` と `sources.md` を生成したうえで、`check-report` により報告書内の全ステータス URL と引用を機械検査する。

| ステータス | 意味 | 報告での扱い |
|---|---|---|
| `VERIFIED` | oEmbed で実在・ハンドル一致・本文一致（指定時）を確認済み | 本文へ引用・根拠 URL として掲載できる |
| `HANDLE_MISMATCH` | 投稿 ID は存在するが URL のハンドルが公式と一致しない | なりすまし・誤記として本文掲載せず、公式ハンドルへ直すか除外する |
| `REPOST` | 投稿 ID はリポストで、oEmbed の投稿者はリポストした人だが、本文と署名（日付リンク）は元の投稿者のもの。URL のハンドルの確認より先に判定するため、元の投稿者のハンドルや `/i/status/` の URL で渡しても `REPOST` になる | 本文をリポストした人の発言として掲載せず、`detail` と `repost_of` に示す元の投稿の URL で照合し直す。元投稿者の本文と日付は `official_text`・`date` へ入れない（`repost_of` に元投稿の URL だけを記録する）。自己リポストは投稿者が一致するため `VERIFIED` 扱い |
| `TEXT_MISMATCH` | 実在するが主張本文が公式原文と一致しない（類似度 0.85 未満・部分一致不可。X Premium 長文で oEmbed が `…` 省略した後半の未検証主張も含む） | 要約の誤認や未検証部分の混入として本文引用せず、公式原文の範囲で確認・修正する |
| `DELETED_OR_PRIVATE` | 投稿が削除済み・非公開・凍結（HTTP 401/403/404） | 根拠として使わず、必要なら未確認欄（Unknown）に削除・非公開と記録する |
| `UNREACHABLE` | レート制限・タイムアウト・通信失敗で照合未完了。応答から本文・投稿者・署名（日付リンクの投稿）を読み取れない場合も含む（oEmbed の HTML の形が変わった時に黙って `VERIFIED` にしない） | 確定扱いせず再試行または未確認欄へ分ける |
| `INVALID_URL` | X のステータス URL 形式を満たさない | URL 捏造・破損として棄却する |

## 3. セキュリティ境界と読み取り専用原則

`scripts/x_search.py` と `scripts/x_verify.py` は Python 3.10 以上の標準ライブラリだけで動作し、ネットワーク接続先・環境変数・ファイル書き込み先を最小権限の許可リストで閉じている。

| 境界 | 実装上の制約 |
|---|---|
| 送信先 URL 許可リスト | `x_search.py` は `https://api.x.ai/v1/responses` のみ、`x_verify.py` は `https://publish.twitter.com/oembed` のみへ接続する |
| リダイレクト制限 | oEmbed のリダイレクト先は `https://publish.x.com/oembed` の完全一致だけを許可し、外部ホストへの転送は拒否する |
| 環境変数許可リスト | 隔離 `grok` 実行では `PATH`・ロケール・プロキシ等の最小変数だけを引き継ぎ、実 `HOME`・`XDG_*`・`XAI_API_KEY` を渡さない |
| 認証情報の非露出 | `XAI_API_KEY` や Bearer トークン形式の文字列は、標準出力・標準エラー・ログのどこにも出さない |
| 原子的書き込みと境界検査 | 書き込みは `--log` と `--research-dir` 内の `sources.json`・`sources.md` のみに限定し、一時ファイル作成後の `os.replace` とディレクトリ外脱出（シンボリックリンク含む）拒否を行う |
| 完全読み取り専用 | X への投稿・返信・いいね・リポスト・フォロー等の書き込み API は一切実装しない |
