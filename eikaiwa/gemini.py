"""Gemini（GoogleのAI）との通信だけをまとめたファイル。

仕様: https://ai.google.dev/gemini-api/docs/interactions-overview
"""
import base64
import json
import os
import urllib.error
import urllib.request

API_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
CHAT_MODEL = "gemini-helium"
VOICE_MODEL = "gemini-3.8-flash-tts"
VOICE_NAME = "Kore"


class GeminiError(Exception):
    """利用者に見せてよい日本語の説明を持つエラー。"""


def _call(payload, timeout=90):
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise GeminiError("AIの鍵（GEMINI_API_KEY）が設定されていません。")
    # store=False: 会話や声をGoogle側の履歴に残さない設定
    req = urllib.request.Request(
        API_URL,
        data=json.dumps({**payload, "store": False}).encode(),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": key,
            "Api-Revision": "2026-05-20",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = json.load(res)
    except urllib.error.HTTPError as e:
        print("[gemini]", payload["model"], e.code, e.read()[:500])
        if e.code == 429:
            raise GeminiError("AIが混み合っています。少し待ってからもう一度お試しください。")
        raise GeminiError("AIとの通信でエラーが起きました。もう一度お試しください。")
    except (OSError, ValueError) as e:
        print("[gemini]", payload["model"], repr(e))
        raise GeminiError("AIから返事がありませんでした。もう一度お試しください。")
    return [
        c
        for step in data.get("steps", [])
        if step.get("type") == "model_output"
        for c in step.get("content", [])
    ]


def ask_json(system, content, schema, thinking):
    """AIに質問し、決めた形（schema）のデータで返事をもらう。"""
    parts = _call({
        "model": CHAT_MODEL,
        "system_instruction": system,
        "input": content,
        "generation_config": {"thinking_level": thinking},
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        },
    })
    text = "".join(c.get("text", "") for c in parts if c.get("type") == "text")
    try:
        result = json.loads(text)
        if all(k in result for k in schema["required"]):
            return result
    except (ValueError, TypeError):
        pass
    print("[gemini] 想定外の返事", text[:300])
    raise GeminiError("AIの返事を読み取れませんでした。もう一度お試しください。")


def speak(text):
    """英文をAIの声（WAV音声）にする。"""
    parts = _call({
        "model": VOICE_MODEL,
        "input": [{
            "type": "user_input",
            "content": [{
                "type": "text",
                "text": text,
                "annotations": [{
                    "type": "speech_metadata",
                    "style": "warm, clear and natural, like a friendly examiner "
                             "speaking to an upper-intermediate English learner",
                }],
            }],
        }],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": VOICE_NAME}]},
    })
    audio = [c["data"] for c in parts if c.get("type") == "audio" and c.get("data")]
    if not audio:
        raise GeminiError("音声を作れませんでした。")
    return base64.b64decode(audio[-1])


def audio_part(wav):
    return {
        "type": "audio",
        "data": base64.b64encode(wav).decode(),
        "mime_type": "audio/wav",
    }
