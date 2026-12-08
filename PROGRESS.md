# PROGRESS

## 概要
株の資産・監視銘柄を一覧する個人用Webアプリ「戦略司令室 V7.5」（Flask＋yfinance、Vercel公開）。
同じアプリ内に日本株の10倍株候補を採点する「テンバガー候補」ページ(/tenbagger)と、
名著の一節＋日記の「今日の一節」ページ(/ichisetsu/、コードは ichisetsu/ フォルダ)がある。

## 現在の状態
- 戦略司令室(/)とテンバガー候補(/tenbagger)が稼働中。ホーム画面用アイコンあり
- テンバガー候補：採点（PEG・押し目・現金比率など）、上位10社の事業内容、表のコピー機能
- 周辺：ニュース配信(TakeNewsNavi_v3.gs)、Gemini検索スクリプト、写真サイト(Jun-KanaPhoto)

## 次にやること
- 今日の一節：Vercelに環境変数 ICHI_SECRET / ICHI_PASSWORD / VAPID_PRIVATE_KEY を登録→mainへ反映→iPhoneで通知オン
- 旧GeminiのAPIキーを無効化し新しいキーを作る（ユーザー作業）。使う時は環境変数 GEMINI_API_KEY に設定
- 投資記録(docs/investment-log.md)の結果を見て採点式を見直す

## 既知の問題
- 旧APIキーはコードからは削除済みだが、GitHubの過去の履歴には残っている（要キー無効化）
- 旧版ファイル(app.py等)や空ファイル(Claude)が残っており、どれが現役か分かりにくい

## 最近の変更
- 2026-12-08 「今日の一節」追加（100節・日記・毎晩21時通知。保存はSupabase KabutoApps の ichisetsu_ テーブル、21時の合図は pg_cron）
- 2026-11-29 Gemini APIキーの直書きをやめ環境変数から読むよう変更／Context7は不採用で設定から削除
- 2026-11-29 CLAUDE.md・PROGRESS.md・.claude/settings.json・.gitignore を追加
- 2026-11-06 テンバガー候補に現金・ネットキャッシュ・現金比率を追加／投資記録を追記
- 2026-10-15 押し目の加点を上昇トレンド株に限定、PEG採点修正、事業内容表示
- 2026-10-15 テンバガー候補ページ(/tenbagger)と表コピー機能を追加
