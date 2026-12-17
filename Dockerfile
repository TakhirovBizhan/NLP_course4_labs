# ДЗ №2: микросервис-прокси к LLM (код в lab2/app).
# Dockerfile лежит в корне репозитория, чтобы образ собирался командой `docker build -t <image-name> .`
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

WORKDIR /app

# зависимости отдельным слоем: при правке кода они не переустанавливаются
COPY lab2/app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY lab2/app/ .

# не запускаем сервис от root
RUN useradd --create-home appuser
USER appuser

EXPOSE 5555
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:5555/health', timeout=3)" || exit 1
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "5555"]
