# NLP: домашние задания

Курс «Обработка естественного языка» (Московский Политех), задания из [mpu_nlp_autumn_2026](https://github.com/evgenydarkhanov/mpu_nlp_autumn_2026).

| № | Тема | Решение |
|---|---|---|
| 1 | Attention. Transformer — обучение BERT на IMDB через Hugging Face `Trainer` | [`lab1/ДЗ_01_Тахиров.ipynb`](lab1/ДЗ_01_Тахиров.ipynb) (accuracy на тесте 93,50 %) |
| 2 | Large Language Models — микросервис-прокси к LLM по OpenAI API в Docker | [`lab2/`](lab2/README.md), `Dockerfile` в корне |
| 3 | Retrieval-Augmented Generation — семинарский RAG-пайплайн на LangChain | [`lab3/ДЗ_03_Тахиров.ipynb`](lab3/ДЗ_03_Тахиров.ipynb) |

## ДЗ №2 — быстрый запуск

```bash
cp .env.example .env        # заполнить API_KEY, BASE_URL, MODEL
docker build -t llm-proxy .
docker run --rm --name llm-proxy -p 5555:5555 --env-file .env llm-proxy
curl -X POST http://localhost:5555/ask -H 'Content-Type: application/json' -d '{"query": "почему трава зелёная"}'
```

Подробнее — в [lab2/README.md](lab2/README.md).
