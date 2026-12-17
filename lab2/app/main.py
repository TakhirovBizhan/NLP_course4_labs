"""Микросервис-прокси к LLM по OpenAI API.

POST /ask {"query": "..."} -> 200 {"answer": "..."}
Параметры подключения берутся из переменных окружения (файл .env передаётся
при запуске контейнера через --env-file):
    API_KEY   — ключ доступа к API (для локальных серверов вроде vLLM/Ollama — любая строка)
    BASE_URL  — адрес OpenAI-совместимого API, например http://host:8000/v1
    MODEL     — имя модели на этом сервере
Необязательные: SYSTEM_PROMPT, TEMPERATURE, MAX_TOKENS, REQUEST_TIMEOUT, MAX_RETRIES.
"""
import logging
import os
import re

from fastapi import FastAPI, HTTPException
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, OpenAIError
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("llm-proxy")


def env(name: str, default: str = "") -> str:
    # docker --env-file не убирает кавычки, поэтому API_KEY="sk-..." пришёл бы вместе с ними
    return os.getenv(name, default).strip().strip("'\"")


def required_env(name: str) -> str:
    value = env(name)
    if not value:
        # падаем при старте, а не на первом запросе: так ошибка в .env видна сразу в docker logs
        raise SystemExit(f"Не задана переменная окружения {name} (см. .env.example)")
    return value


def number_env(name: str, cast, default=None):
    raw = env(name)
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError:
        raise SystemExit(f"Переменная окружения {name}={raw!r} должна быть числом") from None


API_KEY = required_env("API_KEY")
BASE_URL = required_env("BASE_URL")
MODEL = required_env("MODEL")
SYSTEM_PROMPT = env("SYSTEM_PROMPT")
# температура и лимит токенов передаются модели, только если заданы:
# часть моделей OpenAI (o-серия) отклоняет запросы с нестандартной температурой
TEMPERATURE = number_env("TEMPERATURE", float)
MAX_TOKENS = number_env("MAX_TOKENS", int)
REQUEST_TIMEOUT = number_env("REQUEST_TIMEOUT", float, 120.0)
# по умолчанию клиент OpenAI повторяет запрос дважды, и медленная LLM генерировала бы ответ трижды
MAX_RETRIES = number_env("MAX_RETRIES", int, 0)

client = AsyncOpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=REQUEST_TIMEOUT, max_retries=MAX_RETRIES)


class LegacyEncodingFallback:
    """Перекодирует тело запроса из cp1251 в UTF-8, если оно не является корректным UTF-8.

    curl в Windows (Git Bash, cmd) отправляет кириллицу из аргумента -d в кодировке системы,
    и без этого запрос из условия задания получал бы 400 вместо ответа.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)

        chunks, more = [], True
        while more:
            message = await receive()
            chunks.append(message.get("body", b""))
            more = message.get("more_body", False)
        body = b"".join(chunks)
        try:
            body.decode("utf-8")
        except UnicodeDecodeError:
            body = body.decode("cp1251", errors="replace").encode("utf-8")
            log.info("Тело запроса перекодировано из cp1251 в UTF-8")

        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()  # дальше — только событие отключения клиента

        headers = [(k, v) for k, v in scope["headers"] if k != b"content-length"]
        headers.append((b"content-length", str(len(body)).encode()))
        await self.app(dict(scope, headers=headers), replay, send)


app = FastAPI(title="LLM proxy", version="1.0.0")
app.add_middleware(LegacyEncodingFallback)

# рассуждающие модели (Qwen3, DeepSeek-R1) могут возвращать ход мыслей в тегах <think>;
# незакрытый тег — это рассуждение, оборванное лимитом токенов, его тоже убираем
THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL)


class AskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=20000, description="текст запроса")

    model_config = {"str_strip_whitespace": True}


class AskResponse(BaseModel):
    answer: str


@app.post("/ask", response_model=AskResponse)
async def ask(req: AskRequest) -> AskResponse:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] if SYSTEM_PROMPT else []
    messages.append({"role": "user", "content": req.query})
    params = {"model": MODEL, "messages": messages}
    if TEMPERATURE is not None:
        params["temperature"] = TEMPERATURE
    if MAX_TOKENS is not None:
        params["max_tokens"] = MAX_TOKENS

    try:
        resp = await client.chat.completions.create(**params)
    except APITimeoutError as e:
        log.error("LLM timeout: %s", e)
        raise HTTPException(status_code=504, detail="LLM не ответила вовремя") from e
    except APIConnectionError as e:
        log.error("LLM unreachable: %s", e)
        raise HTTPException(status_code=502, detail="LLM недоступна") from e
    except APIStatusError as e:
        # подробности ответа LLM — в лог, клиенту — только код
        log.error("LLM returned %s: %s", e.status_code, e)
        status = 503 if e.status_code == 429 else 502
        raise HTTPException(status_code=status, detail=f"LLM вернула ошибку {e.status_code}") from e
    except OpenAIError as e:
        log.error("LLM error: %s", e)
        raise HTTPException(status_code=502, detail="Ошибка при обращении к LLM") from e

    if not resp.choices:
        log.error("LLM returned no choices: %s", resp)
        raise HTTPException(status_code=502, detail="LLM вернула пустой ответ")
    choice = resp.choices[0]
    answer = THINK_RE.sub("", choice.message.content or "").strip()
    if not answer:
        # так бывает, когда рассуждающая модель потратила весь лимит токенов на рассуждение
        log.error("Empty answer, finish_reason=%s", choice.finish_reason)
        raise HTTPException(status_code=502, detail=f"LLM вернула пустой ответ (finish_reason={choice.finish_reason})")
    return AskResponse(answer=answer)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "model": MODEL}
