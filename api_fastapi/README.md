# HoldIt Product API (FastAPI + PostgreSQL)

Продуктовый сервер команды № 7: аккаунты, изоляция библиотек по пользователю, пагинация,
полнотекстовый поиск, идемпотентные выделения. Закрывает пробелы `GAP-01` (нет сервера и
авторизации) и `QA-DEF-05` (перебор строк в Python, отсутствие пагинации) из реестра QA.

## Быстрый старт

```bash
docker compose -f api_fastapi/docker-compose.yml up --build
# API:      http://127.0.0.1:8000/api/health
# OpenAPI:  http://127.0.0.1:8000/docs
```

Без Docker:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r api_fastapi/requirements.txt
export HOLDIT_DATABASE_URL="postgresql+psycopg2://holdit:holdit@127.0.0.1:5432/holdit"
uvicorn api_fastapi.app.main:app --host 0.0.0.0 --port 8000
```

Схема создаётся автоматически при первом запуске (`migrations/001_init.sql`), для локальных
прогонов и тестов дополнительно вызывается `Base.metadata.create_all`.

## Эндпоинты

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/api/health` | состояние сервиса и СУБД |
| POST | `/api/auth/register` | регистрация, возвращает JWT |
| POST | `/api/auth/login` | вход, возвращает JWT |
| GET | `/api/auth/me` | профиль по токену |
| GET | `/api/articles?q=&tag=&type=&limit=&offset=&with_text=` | страница библиотеки пользователя |
| POST | `/api/articles` | сохранить материал (идемпотентно по `client_id`) |
| GET/PATCH/DELETE | `/api/articles/{id}` | карточка, правка, удаление |
| POST | `/api/articles/{id}/highlights` | выделение (идемпотентно по `client_id`) |

`limit` ограничен 200 записями, `offset` — смещение. `with_text=1` добавляет `cleaned_text`
и выделения: этот режим использует веб-клиент, чтобы держать локальную копию для офлайна.

## Решения

- **JWT (HS256)** выпускается без внешних криптобиблиотек: `hmac` + `hashlib` из стандартной
  библиотеки, пароли — `scrypt`. Секрет задаётся `HOLDIT_JWT_SECRET`.
- **Поиск**: PostgreSQL `to_tsvector('russian', …)` + GIN-индекс; в тестах на SQLite
  используется `LIKE`, чтобы набор тестов не требовал контейнера.
- **Изоляция**: каждый запрос к статьям и выделениям фильтруется по `user_id` из токена;
  чужой объект отдаёт `404`, а не `403`, чтобы не раскрывать существование записи.
- **Идемпотентность**: `UNIQUE (user_id, client_id)` для статей и
  `UNIQUE (article_id, client_id)` для выделений; повтор возвращает `200` с той же записью.

## Тесты

```bash
python -m unittest tests.test_fastapi -v
```

Тесты поднимают приложение на SQLite в памяти и проверяют регистрацию и вход, изоляцию
двух пользователей, идемпотентность выделений, пагинацию и поиск.
