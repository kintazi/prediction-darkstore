# syntax=docker/dockerfile:1
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
# Кэш pip между сборками (BuildKit) + таймаут/повторы — устойчивость к медленной/нестабильной
# сети. При обрыве закачки хэш wheel не сходится (ошибка "DO NOT MATCH THE HASHES"); кэш
# позволяет при повторной сборке докачать только недостающее, а не всё заново.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout 120 --retries 10 -r requirements.txt

COPY ./app .

CMD ["python", "main.py"]
