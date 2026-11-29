# imozuru X

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/brand/logo/imozuru-x-lockup-dark.svg">
  <img alt="imozuru X" src="assets/brand/logo/imozuru-x-lockup-light.svg" width="460">
</picture>

日本語 | [English](README.en.md)

`imozuru X`（`imozuru-x`）は、Claude Code・Codex・Antigravity などのスキル対応 AI コーディングエージェント向けに、SNS 情報探索・検証研究を 7 軸の検索手順へ落とし込み、個人設定を読み込まない隔離実行の検索と X 公式 oEmbed 照合で X（旧 Twitter）の一次投稿だけを検証・保存する、完全読み取り専用の Agent Skill です。

## なぜこの仕組みか

X の検索では同じ語句で新着を追う監視行動に偏ってクエリが広がりにくく（Teevan ら 2011）、真偽未確定の噂ほど支持されやすい傾向があるうえ（Zubiaga ら 2016）、投稿削除による欠損やコピー重複（Olteanu ら 2019）、発信源本人の連投による偏り、素の Grok CLI 実行による個人設定や導入済みスキルの意図しない送信も課題となります。
そこで `imozuru X` は横読み（発信者の素性や外部一次情報の横断確認・Wineburg & McGrew）と 4 要素検証（Verification Handbook）を組み込んだ 7 軸検索、一時ディレクトリを `HOME` に差し替えて `~/.grok` だけをつなぐ隔離実行（190 スキル導入環境での実測例で入力トークンを 52,916 から 13,666 へと約 74% 削減）、認証不要の X 公式 oEmbed 照合（Cookie スクレイピング不使用）の 3 つを備えています。

## 導入方法

[skills](https://github.com/vercel-labs/skills) CLI（Claude Code・Codex・Antigravity 等に対応）または Claude Code プラグインから導入できます（手動で導入する場合は `skills/imozuru-x/` を各エージェントのスキルフォルダへコピーしてください）。

```bash
# Claude Code・Codex・Antigravity 等へ skills CLI で導入
npx skills add MaryCache/imozuru-x

# Claude Code プラグインとして導入
/plugin marketplace add MaryCache/imozuru-x
/plugin install imozuru-x@imozuru-x
```

実行には Python 3.10 以上と、Grok Build CLI でのログイン（`grok login --device-auth`）または環境変数 `XAI_API_KEY` の設定が必要です。

## 使用方法

導入後、Claude Code・Codex・Antigravity などの AI コーディングエージェントへ次のように依頼します。

```
Xで芋づる式に調べて: このツールの発端投稿と第三者の評判・不満を掘って

このXアカウントの素性や過去の言及を横読みして
```

リポジトリ直下からスクリプトを直接実行する場合は、次の手順で認証確認・検索・oEmbed 保存・`map.md` の作成・機械検証を実行します。

```bash
# 1. 認証確認（検索枠を消費しない）
python3 skills/imozuru-x/scripts/x_search.py check-auth --json

# 2. 初回の俯瞰検索とログ記録
python3 skills/imozuru-x/scripts/x_search.py search \
  --axis seed --query "調べたい話題" \
  --log research/topic/log.md --json > research/topic/seed.json

# 3. 発信者の素性・評判・削除投稿への言及を横読み
python3 skills/imozuru-x/scripts/x_search.py search \
  --axis source --handle author_handle \
  --json > research/topic/source.json

# 4. 発信源を外した第三者批判の検索
python3 skills/imozuru-x/scripts/x_search.py search \
  --axis critique --query "調べたい話題" \
  --exclude-handles author_handle --json > research/topic/critique.json

# 5. 検索結果を X 公式 oEmbed で一括照合・保存
python3 skills/imozuru-x/scripts/x_verify.py save \
  --research-dir research/topic \
  --from-search-json research/topic/seed.json --json

# （ここでエージェントまたはユーザーが sources.md を基に Known/Unknown 分離の research/topic/map.md を作成します）

# 6. 最終報告書の全 URL と引用を機械検査（0 で合格）
python3 skills/imozuru-x/scripts/x_verify.py check-report \
  --research-dir research/topic \
  --report research/topic/map.md --json
```

## 7 軸プリセット・安全境界・構成

`scripts/x_search.py` と `scripts/x_verify.py` は Python 3.10 以上の標準ライブラリのみで動作し、X への書き込み操作を一切実装せず、接続先 URL・リダイレクト先・環境変数・ファイル保存先を最小権限の許可リストで制限しています。

| 区分 | 名前 / パス | 役割 |
|---|---|---|
| 検索軸（7 軸） | `seed` / `origin` / `quote` / `thread` / `critique` / `author` / `source` | 初回俯瞰・発端遡上・引用賛否・スレッド展開・第三者批判（発信源除外）・当事者続報・発信者横読み |
| スキル本体 | `skills/imozuru-x/SKILL.md` | 禁止事項・7 軸ルーティング・5 ステップ手順・終了コード契約 |
| 参照文書 | `skills/imozuru-x/references/search-strategy.md` | SNS 情報探索・検証研究の原典・4 検索ツール・7 軸運用・検証の文法（Known/Unknown） |
| 参照文書 | `skills/imozuru-x/references/backends-and-verify.md` | Grok CLI 隔離実行・xAI API 切替・oEmbed 6 ステータス・安全境界 |
| 実行 CLI | `skills/imozuru-x/scripts/x_search.py` / `x_verify.py` | 隔離検索・公式 oEmbed 照合・`sources.md` 生成・`check-report` 検査 |
| テスト | `tests/` | 単体テストおよび文書と CLI・スキル構造の整合テスト（`python3 -m unittest discover -s tests`） |

## ライセンス

本リポジトリは [MIT License](LICENSE) のもとで公開しています。
