"""Generate short audio clips through the configured MiMo account."""
import asyncio
import base64
import json
import os

import httpx

from app.web.security import WebError

MIMO_ENDPOINT = "https://api.xiaomimimo.com/v1/chat/completions"
MIMO_MODEL = "mimo-v2.5-tts"
MAX_SPEECH_TEXT = 1200
MAX_MIMO_RESPONSE = 8 * 1024 * 1024


async def synthesize_mimo(text: str) -> bytes:
    key = os.getenv("DENGCONG_MIMO_TTS_API_KEY", "").strip()
    if not key:
        raise WebError(503, "tts_not_configured", "MiMo TTS 朗读尚未配置，请检查服务端 API Key。")
    voice = os.getenv("DENGCONG_MIMO_TTS_VOICE", "").strip() or "mimo_default"
    payload = {
        "model": MIMO_MODEL,
        "messages": [{"role": "assistant", "content": text}],
        "audio": {"format": "mp3", "voice": voice},
        "stream": False,
    }
    try:
        async with asyncio.timeout(45):
            async with httpx.AsyncClient(timeout=httpx.Timeout(40, connect=5),
                                         follow_redirects=False, trust_env=False) as client:
                async with client.stream("POST", MIMO_ENDPOINT, headers={"api-key": key}, json=payload) as response:
                    response.raise_for_status()
                    raw = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        if len(raw) + len(chunk) > MAX_MIMO_RESPONSE:
                            raise ValueError("MiMo response exceeds the audio limit")
                        raw.extend(chunk)
        choice = json.loads(raw)["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError("MiMo did not complete the audio")
        audio = base64.b64decode(choice["message"]["audio"]["data"], validate=True)
        if not audio or not (audio.startswith(b"ID3") or (len(audio) >= 2 and
                                                        audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0)):
            raise ValueError("MiMo did not return MP3 audio")
        return audio
    except httpx.HTTPStatusError as error:
        upstream_status = error.response.status_code
        if upstream_status in {401, 403}:
            raise WebError(503, "tts_access_denied", "MiMo 鉴权失败，请检查服务端 API Key 和模型权限。") from None
        if upstream_status == 402:
            raise WebError(503, "tts_balance", "MiMo 账户余额不足。") from None
        if upstream_status == 429:
            raise WebError(429, "tts_rate_limited", "MiMo 朗读请求过多，请稍后重试。", retryable=True) from None
        raise WebError(502, "tts_provider_error", "MiMo 暂时无法生成音频。") from None
    except (httpx.TimeoutException, TimeoutError):
        raise WebError(504, "tts_timeout", "MiMo 生成音频超时，请缩短选区后重试。", retryable=True) from None
    except httpx.HTTPError:
        raise WebError(502, "tts_connection_failed", "暂时无法连接 MiMo 语音服务。", retryable=True) from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise WebError(502, "tts_invalid_audio", "MiMo 未返回完整音频，请缩短选区后重试。") from None
