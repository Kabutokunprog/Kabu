# kintai データベース（Supabase / KabutoApps プロジェクト）

- テーブル: kintai_records（勤務記録・削除はゴミ箱扱い）, kintai_record_log（変更履歴）, kintai_wages（時給履歴）, kintai_settings, kintai_pending（出勤中）, kintai_notes（月メモ）, kintai_keys（URLの合言葉のハッシュ）
- 画面からは kintai_* の関数（RPC）経由でのみ読み書きします。合言葉はハッシュで照合し、本体はリポジトリに置きません。
- 退勤は「押した時刻 − 退勤補正(分)」で記録します（初期値 1分）。
