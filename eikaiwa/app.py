"""英会話の壁打ちアプリ（英検準1級向け）。Kabuの株アプリとは独立して動く。"""
import hmac
import json
import os
import time
from urllib.parse import unquote

from flask import Flask, Response, jsonify, render_template, request

import gemini
import prompts

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4_400_000  # Vercelの上限(4.5MB)の手前

MAX_TURNS = 80


class BadRequest(Exception):
    pass


@app.before_request
def check_passcode():
    if not request.path.startswith("/api/"):
        return None
    expected = os.environ.get("EIKAIWA_PASSCODE", "")
    if not expected:
        return jsonify(error="合言葉（EIKAIWA_PASSCODE）が設定されていません。"), 503
    given = unquote(request.headers.get("X-Passcode", ""))
    if not hmac.compare_digest(given.encode(), expected.encode()):
        time.sleep(1)  # 総当たりを遅らせる
        return jsonify(error="合言葉が違います。"), 401
    return None


@app.after_request
def headers(res):
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["X-Frame-Options"] = "DENY"
    res.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/api/"):
        res.headers["Cache-Control"] = "no-store"
    return res


@app.errorhandler(gemini.GeminiError)
def on_gemini_error(e):
    return jsonify(error=str(e)), 502


@app.errorhandler(BadRequest)
def on_bad_request(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(413)
def on_too_large(_):
    return jsonify(error="録音が長すぎます。2分以内で話してください。"), 413


def read_topic(value):
    if not isinstance(value, str) or value not in prompts.TOPICS:
        raise BadRequest("話題の指定が正しくありません。")
    return value


def read_history(value):
    ok = isinstance(value, list) and 0 < len(value) <= MAX_TURNS and all(
        isinstance(m, dict)
        and m.get("role") in ("ai", "user")
        and isinstance(m.get("text"), str)
        and len(m["text"]) <= 4000
        and isinstance(m.get("pronunciation", ""), str)
        and len(m.get("pronunciation", "")) <= 500
        for m in value
    )
    if not ok:
        raise BadRequest("会話の記録が正しくないか、長くなりすぎました。会話を終えて振り返りへ進んでください。")
    return value


def as_text(history):
    names = {"ai": "Partner", "user": "Learner"}
    return "\n".join(f"{names[m['role']]}: {m['text']}" for m in history)


def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("送信内容が正しくありません。")
    return data


@app.get("/")
def index():
    topics = [(key, label) for key, (label, _) in prompts.TOPICS.items()]
    return render_template("index.html", topics=topics)


@app.post("/api/start")
def start():
    topic = read_topic(json_body().get("topic"))
    return jsonify(gemini.ask_json(
        prompts.opening(topic),
        [{"type": "text", "text": "Please begin."}],
        prompts.OPENING_SCHEMA,
        "minimal",
    ))


@app.post("/api/turn")
def turn():
    topic = read_topic(request.form.get("topic"))
    try:
        history = read_history(json.loads(request.form.get("history", "")))
    except ValueError:
        raise BadRequest("会話の記録が正しくありません。")
    audio = request.files.get("audio")
    wav = audio.read() if audio else b""
    if wav[:4] != b"RIFF":
        raise BadRequest("録音を読み取れませんでした。")
    return jsonify(gemini.ask_json(
        prompts.turn(topic),
        [
            {"type": "text", "text": "Conversation so far:\n" + as_text(history)
                + "\n\nThe learner's latest answer is in the audio."},
            gemini.audio_part(wav),
        ],
        prompts.TURN_SCHEMA,
        "minimal",
    ))


@app.post("/api/speak")
def speak():
    text = json_body().get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 600:
        raise BadRequest("読み上げる文が正しくありません。")
    return Response(gemini.speak(text), mimetype="audio/wav")


@app.post("/api/feedback")
def feedback():
    history = read_history(json_body().get("history"))
    if not any(m["role"] == "user" for m in history):
        raise BadRequest("まだ発言がありません。")
    notes = [m["pronunciation"] for m in history if m.get("pronunciation")]
    result = gemini.ask_json(
        prompts.FEEDBACK,
        [{"type": "text", "text": "会話の記録:\n" + as_text(history)
            + "\n\n発音メモ:\n" + ("\n".join(notes) or "なし")}],
        prompts.FEEDBACK_SCHEMA,
        "medium",
    )
    result["fixes"] = result["fixes"][:3]
    return jsonify(result)


if __name__ == "__main__":
    app.run(port=5055)
