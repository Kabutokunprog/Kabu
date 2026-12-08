"""今日の一節（/ichisetsu/）

名著の一節を1日1つ表示し、その日の日記（感想）を書けるページ。
毎晩21時（日本時間）にスマホへ通知する。

- 保存先: Supabase「KabutoApps」の ichisetsu_ で始まるテーブル（他アプリと分離）
- 21時の合図: Supabase の pg_cron が /ichisetsu/cron を呼ぶ
- 必要な環境変数: ICHI_SECRET（DBとの合言葉）, ICHI_PASSWORD（ログイン用）, VAPID_PRIVATE_KEY（通知の鍵）
"""
import hashlib
import hmac
import json
import os
from datetime import date, datetime, timedelta, timezone

import requests
from flask import (Blueprint, Response, abort, jsonify, redirect, render_template_string,
                   request, send_from_directory, session, url_for)

from . import webpush
from .quotes import CATEGORIES, ORDER, get_quote

bp = Blueprint("ichisetsu", __name__, url_prefix="/ichisetsu",
               static_folder="static", static_url_path="/static")

JST = timezone(timedelta(hours=9))
BASE_DAY = date(2026, 12, 1)  # この日を1番目の一節にして、毎日1つずつ進む

# 公開用のキー（ブラウザに出してもよい種類のもの）。データは合言葉付きの関数でしか読めない。
SUPABASE_URL = os.environ.get("ICHI_SUPABASE_URL", "https://cgwydtowirpjekmskxgx.supabase.co")
SUPABASE_KEY = os.environ.get("ICHI_SUPABASE_KEY", "sb_publishable_eIjCg8vrKJd5ELHRy_TuOw_TKve5DQn")
APP_URL = "https://kabu-six.vercel.app/ichisetsu/"


def _secret():
    return os.environ.get("ICHI_SECRET", "")


@bp.record_once
def _setup(state):
    app = state.app
    if not app.secret_key and _secret():
        app.secret_key = hashlib.sha256(("flask-session:" + _secret()).encode()).hexdigest()
    app.permanent_session_lifetime = timedelta(days=365)
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    if os.environ.get("VERCEL"):
        app.config["SESSION_COOKIE_SECURE"] = True


# ---------- データベース ----------
def rpc(name, **params):
    r = requests.post(f"{SUPABASE_URL}/rest/v1/rpc/{name}",
                      headers={"apikey": SUPABASE_KEY, "Content-Type": "application/json"},
                      json={"p_secret": _secret(), **params}, timeout=15)
    r.raise_for_status()
    return r.json() if r.content else None


# ---------- 一節 ----------
def today_jst():
    return datetime.now(JST).date()


def quote_for(day):
    key, _ = ORDER[(day - BASE_DAY).days % len(ORDER)]
    return get_quote(key)


def parse_day(s):
    try:
        d = date.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    return d if date(2020, 1, 1) <= d <= today_jst() else None


# ---------- ログイン ----------
def logged_in():
    return session.get("ichi_ok") is True


def configured():
    return bool(_secret() and os.environ.get("ICHI_PASSWORD"))


@bp.before_request
def _guard():
    open_paths = {"ichisetsu.login", "ichisetsu.cron", "ichisetsu.manifest", "ichisetsu.sw", "ichisetsu.static"}
    if request.endpoint in open_paths:
        return None
    if not configured():
        return Response("設定が未完了です（環境変数 ICHI_SECRET / ICHI_PASSWORD）", status=503)
    if not logged_in():
        if request.method == "GET":
            return redirect(url_for("ichisetsu.login"))
        return jsonify(error="login"), 401
    return None


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if request.method == "POST":
        pw = request.form.get("password", "")
        expected = os.environ.get("ICHI_PASSWORD", "")
        if expected and hmac.compare_digest(pw.strip().encode(), expected.encode()):
            session.permanent = True
            session["ichi_ok"] = True
            return redirect(url_for("ichisetsu.index"))
        error = "パスワードが違います"
    return render_template_string(LOGIN_HTML, error=error, head=HEAD)


@bp.route("/logout")
def logout():
    session.pop("ichi_ok", None)
    return redirect(url_for("ichisetsu.login"))


# ---------- 画面 ----------
@bp.route("/")
def index():
    day = parse_day(request.args.get("d")) or today_jst()
    entry = rpc("ichisetsu_entry_get", p_day=day.isoformat())
    q = get_quote(entry["quote_key"]) if entry else None
    q = q or quote_for(day)
    return render_template_string(
        INDEX_HTML, head=HEAD, q=q, day=day, is_today=(day == today_jst()),
        body=(entry or {}).get("body", ""), weekday="月火水木金土日"[day.weekday()],
        prev_day=(day - timedelta(days=1)).isoformat(),
        next_day=(day + timedelta(days=1)).isoformat() if day < today_jst() else None,
        vapid_public=_vapid_public())


@bp.route("/save", methods=["POST"])
def save():
    data = request.get_json(silent=True) or {}
    day = parse_day(data.get("day"))
    body = data.get("body")
    if not day or not isinstance(body, str):
        return jsonify(error="bad request"), 400
    entry = rpc("ichisetsu_entry_get", p_day=day.isoformat())
    key = entry["quote_key"] if entry else quote_for(day)["key"]
    rpc("ichisetsu_entry_save", p_day=day.isoformat(), p_quote_key=key, p_body=body)
    return jsonify(ok=True)


@bp.route("/history")
def history():
    p = request.args.get("page", "1")
    page = int(p) if p.isdigit() and int(p) > 0 else 1
    per = 20
    rows = rpc("ichisetsu_entry_list", p_limit=per + 1, p_offset=(page - 1) * per) or []
    items = []
    for r in rows[:per]:
        d = date.fromisoformat(r["day"])
        items.append({"day": r["day"], "weekday": "月火水木金土日"[d.weekday()],
                      "body": r["body"], "q": get_quote(r["quote_key"])})
    return render_template_string(HISTORY_HTML, head=HEAD, items=items, page=page,
                                  has_next=len(rows) > per)


# ---------- 通知 ----------
def _vapid_priv():
    k = os.environ.get("VAPID_PRIVATE_KEY")
    return webpush.load_private_key(k) if k else None


def _vapid_public():
    p = _vapid_priv()
    return webpush.public_key_b64u(p) if p else ""


@bp.route("/subscribe", methods=["POST"])
def subscribe():
    data = request.get_json(silent=True) or {}
    keys = data.get("keys") or {}
    endpoint = data.get("endpoint", "")
    if not endpoint.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
        return jsonify(error="bad request"), 400
    rpc("ichisetsu_sub_save", p_endpoint=endpoint, p_p256dh=keys["p256dh"], p_auth=keys["auth"])
    return jsonify(ok=True)


def _push_all(message, topic="ichisetsu"):
    priv = _vapid_priv()
    if not priv:
        return {"error": "VAPID_PRIVATE_KEY がありません"}
    result = {"sent": 0, "removed": 0, "failed": 0}
    for sub in rpc("ichisetsu_sub_list") or []:
        try:
            status = webpush.send(sub, message, priv, APP_URL, topic=topic)
        except requests.RequestException:
            result["failed"] += 1
            continue
        if status in (404, 410):  # 端末側で通知が解除された
            rpc("ichisetsu_sub_delete", p_endpoint=sub["endpoint"])
            result["removed"] += 1
        elif 200 <= status < 300:
            result["sent"] += 1
        else:
            result["failed"] += 1
    return result


def daily_message(day=None):
    q = quote_for(day or today_jst())
    text = q["t"] if len(q["t"]) <= 60 else q["t"][:58] + "…"
    return {"title": f"📖 今日の一節（{q['cat_name']}）", "body": f"{text}\n今日の日記を書きましょう。",
            "url": "/ichisetsu/"}


@bp.route("/test-push", methods=["POST"])
def test_push():
    return jsonify(_push_all(daily_message(), topic="ichisetsu-test"))


@bp.route("/cron", methods=["POST"])
def cron():
    given = request.headers.get("X-Ichi-Secret", "")
    if not _secret() or not hmac.compare_digest(given.encode(), _secret().encode()):
        abort(403)
    return jsonify(_push_all(daily_message()))


# ---------- ホーム画面アプリ用 ----------
@bp.route("/manifest.webmanifest")
def manifest():
    data = {
        "name": "今日の一節", "short_name": "今日の一節", "lang": "ja",
        "start_url": "/ichisetsu/", "scope": "/ichisetsu/", "display": "standalone",
        "background_color": "#faf7f2", "theme_color": "#3b3a6b",
        "icons": [{"src": "/ichisetsu/static/icon-180.png", "sizes": "180x180", "type": "image/png"},
                  {"src": "/ichisetsu/static/icon-512.png", "sizes": "512x512", "type": "image/png"}],
    }
    return Response(json.dumps(data, ensure_ascii=False), mimetype="application/manifest+json")


@bp.route("/sw.js")
def sw():
    resp = send_from_directory(bp.static_folder, "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/ichisetsu/"
    return resp


# ---------- HTML ----------
HEAD = """
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#3b3a6b">
<link rel="manifest" href="/ichisetsu/manifest.webmanifest">
<link rel="apple-touch-icon" href="/ichisetsu/static/icon-180.png">
<link rel="icon" type="image/png" href="/ichisetsu/static/icon-180.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="今日の一節">
<style>
  :root { --ink:#2b2a3a; --sub:#6b6a7a; --accent:#3b3a6b; --paper:#faf7f2; --card:#fff; --line:#e7e2d9; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--paper); color:var(--ink);
         font-family:-apple-system, "Hiragino Sans", "Noto Sans JP", sans-serif; line-height:1.7;
         padding: env(safe-area-inset-top) 0 env(safe-area-inset-bottom); }
  .wrap { max-width: 640px; margin: 0 auto; padding: 16px; }
  header { display:flex; align-items:center; justify-content:space-between; margin: 4px 0 12px; }
  header h1 { font-size: 17px; margin:0; color:var(--accent); letter-spacing: .05em; }
  header a { color:var(--sub); font-size: 14px; text-decoration:none; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px; margin-bottom:14px; }
  .tag { display:inline-block; font-size:12px; color:#fff; background:var(--accent); border-radius:999px; padding:1px 10px; }
  .quote { font-family: "Hiragino Mincho ProN", "Yu Mincho", "Noto Serif JP", serif; font-size: 21px; line-height:1.6; margin: 12px 0 8px; }
  .src { color:var(--sub); font-size:13px; }
  .mean { margin-top:12px; padding-top:12px; border-top:1px dashed var(--line); font-size:15px; }
  .mean b { color:var(--accent); }
  .daynav { display:flex; justify-content:space-between; align-items:center; font-size:14px; color:var(--sub); margin-bottom:10px; }
  .daynav a { color:var(--accent); text-decoration:none; padding:4px 8px; }
  textarea { width:100%; min-height: 220px; border:1px solid var(--line); border-radius:10px; padding:12px;
             font-size:16px; line-height:1.7; font-family:inherit; color:var(--ink); background:#fffdf9; resize:vertical; }
  textarea:focus { outline: 2px solid #c9c6ee; }
  .row { display:flex; gap:10px; align-items:center; margin-top:10px; }
  button { background:var(--accent); color:#fff; border:0; border-radius:10px; padding:10px 18px; font-size:15px; }
  button.ghost { background:transparent; color:var(--accent); border:1px solid var(--accent); }
  .status { font-size:13px; color:var(--sub); }
  .note { font-size:13px; color:var(--sub); }
  .hist .d { font-size:13px; color:var(--sub); }
  .hist .qt { font-size:13px; color:var(--accent); margin:4px 0; }
  .hist .b { white-space:pre-wrap; }
</style>
"""

LOGIN_HTML = """<!doctype html><html lang="ja"><head>{{ head|safe }}<title>今日の一節</title></head>
<body><div class="wrap">
<header><h1>📖 今日の一節</h1></header>
<form method="post" class="card">
  <p>パスワードを入れてください。</p>
  <input type="password" name="password" autocomplete="current-password" autofocus
         style="width:100%;font-size:16px;padding:10px;border:1px solid var(--line);border-radius:10px">
  {% if error %}<p style="color:#b91c1c">{{ error }}</p>{% endif %}
  <div class="row"><button type="submit">ひらく</button></div>
</form></div></body></html>"""

INDEX_HTML = """<!doctype html><html lang="ja"><head>{{ head|safe }}<title>今日の一節</title></head>
<body><div class="wrap">
<header><h1>📖 今日の一節</h1><a href="/ichisetsu/history">これまでの日記 ›</a></header>

<div class="daynav">
  <a href="/ichisetsu/?d={{ prev_day }}">‹ 前の日</a>
  <span>{{ day.year }}年{{ day.month }}月{{ day.day }}日（{{ weekday }}）{% if is_today %}・今日{% endif %}</span>
  {% if next_day %}<a href="/ichisetsu/?d={{ next_day }}">次の日 ›</a>{% else %}<span style="width:60px"></span>{% endif %}
</div>

<div class="card">
  <span class="tag">{{ q.cat_name }}</span>
  <div class="quote">{{ q.t }}</div>
  <div class="src">― {{ q.s }}</div>
  <div class="mean"><b>やさしい意味：</b>{{ q.m }}</div>
</div>

<div class="card">
  <textarea id="body" placeholder="今日はどんな1日でしたか？&#10;書くことが思いつかない日は、上の一節を読んだ感想や、自分の仕事・投資に当てはめて思ったことを。">{{ body }}</textarea>
  <div class="row">
    <button id="saveBtn">保存</button>
    <span class="status" id="status">{% if body %}保存済み{% endif %}</span>
  </div>
</div>

<div class="card" id="pushCard" hidden>
  <div id="pushMsg" class="note"></div>
  <div class="row">
    <button class="ghost" id="pushBtn" hidden>毎晩21時の通知をオンにする</button>
    <button class="ghost" id="testBtn" hidden>テスト通知を送る</button>
  </div>
</div>
<p class="note" style="text-align:center"><a href="/ichisetsu/logout" style="color:var(--sub)">ログアウト</a></p>
</div>

<script>
const DAY = "{{ day.isoformat() }}";
const VAPID = "{{ vapid_public }}";
const ta = document.getElementById("body"), st = document.getElementById("status");
let timer = null, last = ta.value;

async function save() {
  if (ta.value === last) return;
  const text = ta.value;
  st.textContent = "保存中…";
  try {
    const r = await fetch("/ichisetsu/save", {method: "POST", headers: {"Content-Type": "application/json"},
                                              body: JSON.stringify({day: DAY, body: text})});
    if (r.status === 401) { location.href = "/ichisetsu/login"; return; }
    if (!r.ok) throw new Error(r.status);
    last = text; st.textContent = "保存済み";
  } catch (e) { st.textContent = "保存できませんでした（電波を確認して、もう一度「保存」を）"; }
}
ta.addEventListener("input", () => { st.textContent = "未保存"; clearTimeout(timer); timer = setTimeout(save, 1500); });
document.getElementById("saveBtn").addEventListener("click", save);
window.addEventListener("pagehide", save);
document.addEventListener("visibilitychange", () => { if (document.hidden) save(); });

// ---- 通知 ----
const card = document.getElementById("pushCard"), msg = document.getElementById("pushMsg");
const pushBtn = document.getElementById("pushBtn"), testBtn = document.getElementById("testBtn");
function b64ToBytes(s) { s = s.replace(/-/g, "+").replace(/_/g, "/"); s += "=".repeat((4 - s.length % 4) % 4);
  return Uint8Array.from(atob(s), c => c.charCodeAt(0)); }

async function initPush() {
  const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    card.hidden = false;
    msg.textContent = standalone ? "この端末では通知を使えません。" :
      "通知を受け取るには、共有ボタン →「ホーム画面に追加」をして、ホーム画面のアイコンから開いてください。";
    return;
  }
  const reg = await navigator.serviceWorker.register("/ichisetsu/sw.js", {scope: "/ichisetsu/"});
  const sub = await reg.pushManager.getSubscription();
  card.hidden = false;
  if (sub && Notification.permission === "granted") {
    msg.textContent = "🔔 毎晩21時に通知が届きます。";
    testBtn.hidden = false;
    fetch("/ichisetsu/subscribe", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(sub)});
  } else if (Notification.permission === "denied") {
    msg.textContent = "通知がブロックされています。設定アプリ →「通知」から「今日の一節」を許可してください。";
  } else {
    msg.textContent = "毎晩21時に「今日の一節」と日記のお知らせが届くようにできます。";
    pushBtn.hidden = false;
  }
}
pushBtn.addEventListener("click", async () => {
  try {
    const perm = await Notification.requestPermission();
    if (perm !== "granted") { msg.textContent = "通知が許可されませんでした。"; return; }
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: b64ToBytes(VAPID)});
    const r = await fetch("/ichisetsu/subscribe", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(sub)});
    if (!r.ok) throw new Error(r.status);
    pushBtn.hidden = true; testBtn.hidden = false;
    msg.textContent = "🔔 オンになりました。毎晩21時に通知が届きます。";
  } catch (e) { msg.textContent = "通知をオンにできませんでした：" + e; }
});
testBtn.addEventListener("click", async () => {
  msg.textContent = "送信中…";
  const r = await fetch("/ichisetsu/test-push", {method: "POST"});
  const j = await r.json().catch(() => ({}));
  msg.textContent = j.sent ? "テスト通知を送りました。数秒で届きます。" : "送れませんでした：" + JSON.stringify(j);
});
if (VAPID) initPush();
</script>
</body></html>"""

HISTORY_HTML = """<!doctype html><html lang="ja"><head>{{ head|safe }}<title>これまでの日記</title></head>
<body><div class="wrap">
<header><h1>📚 これまでの日記</h1><a href="/ichisetsu/">‹ 今日へ</a></header>
{% for it in items %}
  <a href="/ichisetsu/?d={{ it.day }}" style="text-decoration:none;color:inherit">
  <div class="card hist">
    <div class="d">{{ it.day.replace('-', '/') }}（{{ it.weekday }}）{% if it.q %}・{{ it.q.cat_name }}{% endif %}</div>
    {% if it.q %}<div class="qt">📖 {{ it.q.t }}</div>{% endif %}
    <div class="b">{{ it.body }}</div>
  </div></a>
{% else %}
  <div class="card note">まだ日記がありません。今日の一節を読んで、最初の1日を書いてみましょう。</div>
{% endfor %}
<div class="row" style="justify-content:space-between">
  {% if page > 1 %}<a href="/ichisetsu/history?page={{ page - 1 }}">‹ 新しい日記</a>{% else %}<span></span>{% endif %}
  {% if has_next %}<a href="/ichisetsu/history?page={{ page + 1 }}">古い日記 ›</a>{% endif %}
</div>
</div></body></html>"""
