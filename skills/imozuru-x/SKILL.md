---
name: imozuru-x
description: |
  imozuru X：X（旧Twitter）に特化した芋づる式の一次投稿リサーチを行う（7軸隔離X検索 scripts/x_search.py ＋ X公式 oEmbed 原文照合 scripts/x_verify.py）。
  使用: 「Xで芋づる式に調べて」「Xの反応や不満を掘って」「バズの元ネタをたどって」「引用RTやスレッドの議論を追って」「このXアカウントの素性や評判を横読みして」「Xで原典ほしい」「imozuru X」「/imozuru-x」、"snowball research on X", "trace origin post on Twitter/X"。
  除外: X外のWeb・論文・公式資料調査やRSS収集（→ imozuru）／単発の1件確認（直接検索）／X投稿文の執筆・推敲／Xへの投稿・返信・いいね等の書き込み（完全読み取り専用）。
---

# imozuru X

`imozuru X`（`imozuru-x`）は X（旧 Twitter）上の議論・発端・発信者の素性・第三者評価を芋づる式にたどり、隔離検索スクリプト（`scripts/x_search.py`）と X 公式 oEmbed 照合スクリプト（`scripts/x_verify.py`）で一次投稿だけを検証・保存する、X に対して完全読み取り専用のリサーチである。

## なぜこの形か（SNS 情報探索研究と実測根拠）

X 検索は同じ検索語で新着を追い続ける行動（monitoring）に偏ってクエリが広がりにくく（Teevan ら 2011）、真偽未確定の噂は支持されやすく（Zubiaga ら 2016）、投稿削除による虫食い欠損・重複・発信者本人の連投による偏り・引用投稿側への批判集中も起きるうえ、素の Grok CLI 実行は個人の `CLAUDE.md` やルールまで送信してトークンを肥大させる（実測詳細は参照文書）。
そのため `imozuru X` ではプロ調査者の横読み（発信者の素性や外部一次情報を横断確認する手法・Wineburg & McGrew）と 4 要素検証（出所・発信者・日時・場所・Verification Handbook）を手順化した 7 軸検索プリセット・隔離検索スクリプト（`scripts/x_search.py`）・認証不要の X 公式 oEmbed 機械照合の 3 要素を最初から組み込む。

## 絶対にやらないこと（BANNED）と例外

X への書き込み操作、二次まとめやいいね数・賛成リプ数だけでの真偽判断、コピー重複の独立計上、別サイトの同一ユーザー名だけでの同一人物断定、公式 oEmbed で `VERIFIED` になっていない X ステータス URL や引用の最終回答・`map.md` への掲載、`scripts/x_search.py` を通さない素の `grok` CLI 直接実行は禁止する。
一方、調査フォルダ内への `--log` 追記と `x_verify.py save` によるローカル保存、および X 外の論文・仕様調査を通常の Web 検索や別の文献調査スキルへ委ねる判断は許可範囲であり、未検証・削除済みの投稿を扱う際は `map.md` に直接 URL を貼らず投稿 ID と状態のみを「未確認（Unknown）」欄へ記録して詳細は自動生成の `sources.md` へ残す。

## 7 軸の検索プリセットと参照先

検索は目的別の 7 軸プリセットで切り替え、SNS 情報探索研究の原典・演算子・停止基準やバックエンド隔離・oEmbed 照合の詳細は 2 本の参照文書へ分ける。

| 軸 / 参照先 | 役割・読むタイミング |
|---|---|
| `seed`（`--query`） | 初回の俯瞰。コミュニティ用語・発信源アカウント・代表投稿を押さえる |
| `origin`（`--query` / `--post-id`） | `--until` を過去へずらし、最古の一次投稿（Patient Zero）まで遡る |
| `quote`（`--post-id` / `--query`） | 引用投稿の賛否をリプライと分けて集める（発信源は `--exclude-handles` で外す） |
| `thread`（`--post-id`） | 親投稿・連投・返信・引用元を展開し、切り抜き誤認を防ぐ |
| `critique`（`--query`） | `--exclude-handles` で発信源を外し、第三者の反論・欠点・反証を集める |
| `author`（`--handle`） | `--since` を指定し、当事者本人の続報・訂正・撤回を抽出する |
| `source`（`--handle`） | 発信者の過去履歴（`from:`）と他者メンション（`@handle -from:`）で素性・利害・削除投稿への言及を横読みする |
| [references/search-strategy.md](references/search-strategy.md) | 原典研究・4 検索ツール・7 軸運用・X 外横読み・件数の罠・検証の文法（`map.md` 書式） |
| [references/backends-and-verify.md](references/backends-and-verify.md) | Grok CLI 隔離実行・xAI API 切替・oEmbed 6 ステータス・安全境界の詳細 |

## 調査の進め方（5 ステップ）

調査は認証確認から報告の機械照合まで次の 5 ステップで進め、ステップ 5 が終了コード 0 を返すまでユーザーへ最終回答を出さない。

| ステップ | やること | 完了条件 |
|---|---|---|
| 1. 認証確認 | `x_search.py check-auth --json` を実行する（検索枠を消費しない） | 終了コード 0 を確認する（未認証なら停止し、`check-auth --json` の出力と `references/backends-and-verify.md` の導入手順を案内） |
| 2. 問いの固定 | 調査フォルダを用意し、問い・論点・対象期間を決める | 追うべき論点リストと保存先ディレクトリが決まっている |
| 3. 7 軸周回と横読み | `seed` で発信源を特定し、`origin`・`source`・`quote`・`thread`・`critique`・`author` を回して `x_verify.py save` で保存する。投稿内リンク（GitHub・論文・規約等）は X 外でも確認する | 批判・引用軸で発信源を `--exclude-handles` 除外し、全候補を oEmbed 照合している |
| 4. 停止と検証の文法 | 全論点に `VERIFIED` 一次投稿がそろう（飽和）か、2 周連続新規ゼロ（枯渇）で止める | `references/search-strategy.md` の `map.md` 書式に従い、調査時点・Known・Unknown・Three Cs 異常フラグを分けて記録している |
| 5. 報告検証 | `x_verify.py check-report --research-dir <dir> --report <dir>/map.md --json` を実行する | 終了コード 0（`map.md` 内の全 X ステータス URL・引用が `VERIFIED` 原文と一致） |

## スクリプト CLI と終了コード

`scripts/x_search.py` と `scripts/x_verify.py` は `--json` で構造化出力でき、終了コードは `0`（検索成功・`save` で全件 `VERIFIED`・`check-report` で `map.md` 内の全ステータス URL と引用が合格）、`1`（認証未完了・検索失敗・`save` で未検証や削除済み混在〔記録自体は保存〕・`check-report` で未検証 URL や引用不一致検出）、`2`（引数・入力・ディレクトリ外パス等の安全境界違反）で統一する。

```bash
# 1. 認証確認（検索枠を消費しない）
python3 scripts/x_search.py check-auth --json

# 2. 初回の俯瞰検索とログ記録
python3 scripts/x_search.py search --axis seed --query "調べたい話題" \
  --log research/topic/log.md --json > research/topic/seed.json

# 3. 発信者の素性・評判・削除投稿への言及を横読み
python3 scripts/x_search.py search --axis source --handle author_handle \
  --json > research/topic/source.json

# 4. 発信源を外した第三者批判の検索
python3 scripts/x_search.py search --axis critique --query "調べたい話題" \
  --exclude-handles author_handle --json > research/topic/critique.json

# 5. 検索結果を X 公式 oEmbed で一括照合・保存
python3 scripts/x_verify.py save --research-dir research/topic \
  --from-search-json research/topic/seed.json --json

# 6. 最終報告書の全 URL と引用を機械検査（0 で合格）
python3 scripts/x_verify.py check-report --research-dir research/topic \
  --report research/topic/map.md --json
```
