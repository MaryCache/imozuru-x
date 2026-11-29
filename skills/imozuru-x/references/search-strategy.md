# imozuru X 検索戦略・7 軸プリセット・理論根拠と検証の文法

本書は `imozuru X` の設計根拠となった SNS 情報探索・検証研究、4 つの X 検索ツール、7 軸プリセット、X 外横読み、停止基準と検証の文法（`map.md` 書式）を扱う参照文書であり、検索バックエンドの隔離実行と公式 oEmbed 照合は [backends-and-verify.md](backends-and-verify.md) に分ける。

## 1. 4 つの X 検索ツールと主要演算子

xAI の X 検索は内部で `x_semantic_search`（意味検索）・`x_keyword_search`（演算子検索、`Top` と `Latest`）・`x_user_search`（アカウント解決）・`x_thread_fetch`（親投稿・返信・引用元の展開）の 4 ツールを使い分ける。

| ツール / 演算子 | 役割 | 使いどころ | 注意点 |
|---|---|---|---|
| `x_semantic_search` | 意味が近い投稿を広く抽出する | 初回（`seed`）の俯瞰、言い換え表現の回収 | 発信源本人の長文告知が上位を占めやすい |
| `x_keyword_search` (`Latest`) | 演算子付きの時系列検索 | 発端遡上、最新反応、当事者の続報 | 期間指定や `min_faves:` でノイズを抑える |
| `x_keyword_search` (`Top`) | 反応が大きい代表投稿を抽出する | 初回（`seed`）での主要ポスト把握 | まとめアカウントや宣伝が混ざりやすい |
| `x_user_search` | 表示名からアカウントを特定する | 発信源・当事者のハンドル解決 | 同名・なりすましを公式 oEmbed で確認する |
| `x_thread_fetch` | 親投稿・返信・引用元を展開する | 連投の全文回収、発端への遡上 | 削除済み親投稿は展開されない |
| `x_keyword_search` 演算子（`-from:@author` / `filter:quote` / `conversation_id:` / `since:` `until:` / `min_faves:`） | キーワード検索の対象を絞る | 発信源の投稿除外、引用賛否、会話スレッドの追跡（`conversation_id:`）、期間絞り込み、反応数下限（`min_faves:`） | `-from` だけでは抜ける場合があるため `scripts/x_search.py` の `--exclude-handles`（取得結果側のフィルタ）でも除外する |

## 2. 7 軸プリセットの運用・横読み・自己エコー除外

初回の `seed` 検索で発信源（話題の起点アカウント）や当事者・公式のハンドルを特定したら、`critique` 軸と `quote` 軸では必ず `scripts/x_search.py` の `--exclude-handles` で発信源を外して本人の投稿ばかりがヒットする偏り（自己エコー）を断ち、並行して `source` 軸で発信源の過去履歴と第三者メンションを横読みし、投稿内リンク（GitHub・論文・規約等）は X 外でも確認する。

| 軸 | 必須引数 | 既定モード | 目的 | 運用上の要点 |
|---|---|---|---|---|
| `seed` | `--query` | `Top` | 初回の俯瞰、用語・発信源・主要アカウントの抽出 | まずここで発信源ハンドルと論点を押さえる |
| `origin` | `--query` または `--post-id` | `Latest` | 最古の一次投稿（Patient Zero）への遡上 | `--until` を過去へずらし、RT・まとめを外して発端を探す（van Ess） |
| `quote` | `--post-id` または `--query` | `Latest` | 引用投稿の賛否・文脈をリプライと分けて収集 | `--exclude-handles` に発信源を指定する |
| `thread` | `--post-id` | `Latest` | 対象投稿の連投・親投稿・返信・引用元を展開 | 1 投稿目の切り抜きだけで判断せず全文を回収する |
| `critique` | `--query` | `Top` | 第三者の評価・反論・欠点・反証の収集 | `--exclude-handles` で発信源や当事者・公式を必ず外す |
| `author` | `--handle` | `Latest` | 発信源や当事者・公式による続報・訂正・撤回の確認 | `--since` にバズ発生日を入れて後追い更新を抽出する |
| `source` | `--handle` | `Latest` | 発信源の素性・専門性・利害・削除投稿への言及の横読み | `--handle` を渡すと `scripts/x_search.py` が `from:@handle` と `@handle -from:@handle` の双方を自動展開して検索する。別サイト同一ユーザー名だけで同一人物と断定しない（Zadrozny / Verification Handbook 3 Ch.10） |

## 3. 停止基準・賛成数や重複の罠・検証の文法と原典

探索の終了は全論点に公式 oEmbed で検証済みの `VERIFIED` 一次投稿（RT・転載・まとめではない元投稿、ステータス定義は [backends-and-verify.md](backends-and-verify.md)）がそろった「飽和」または 2 周連続で新規一次投稿がゼロになった「枯渇」で判定し、未確定の噂ほど支持されやすい傾向（Zubiaga ら 2016）や削除欠損・コピー重複（Olteanu ら 2019）を踏まえて、最終報告では確認済みの事実（Known）・未確認の点（Unknown）・Three Cs の異常フラグ（投稿者の新規やなりすまし疑い、内容の加工や重複コピー、文脈の日時や出典の食い違い）を分けて提示する（Wardle 2014 / Schifferes ら 2014）。

| 区分 / ファイル | 役割・対応する原典研究 | 必須の記載・運用ルール |
|---|---|---|
| `sources.json` / `sources.md` | `x_verify.py save` が自動生成 | 投稿 ID ごとの公式 oEmbed 照合結果・ステータス・公式原文・検証日時・`VERIFIED` 件数 |
| `map.md` | 検証の文法（Wardle 2014）・Three Cs（Schifferes ら 2014） | 調査時点（日付）・Known（`VERIFIED` 一次投稿とその原文抜粋）・Unknown（未検証・削除・長文省略は URL を直接貼らず投稿 ID と状態のみ記録）・Three Cs 異常フラグ |
| `log.md` | `x_search.py --log` が自動追記 | 周回ごとの実行軸・検索語・取得件数・次の手掛かり（再現性の記録） |
| クエリ進化・監視偏重 | Teevan, Ramage & Morris（WSDM 2011） | 同じ短語を繰り返す監視から抜け、7 軸で意図的にクエリを進化させる |
| 横読み・批判的無視 | Wineburg & McGrew（2017/2019）・Kozyreva ら（2023）・Brodsky ら（2021）・Guess ら（2020 PNAS） | 縦読み（投稿本文内だけで判断）を避け、横読み（`source` 軸や X 外リンクで発信者・根拠を照合）と批判的無視（低信頼・煽り・重複アカウントを深追いせず除外）を行う |
| 噂支持バイアス・欠損/重複 | Zubiaga ら（PLOS ONE 2016）・Olteanu ら（Frontiers 2019）・Verification Handbook 1 & 3（Wardle / Silverman / van Ess / Zadrozny） | 賛成数や重複コピーを真実の根拠にせず、削除欠損（Swiss Cheese decay）を前提に時系列を遡る |
