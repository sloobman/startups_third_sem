# HoldIt — сервис отложенного чтения и персональной библиотеки

Рабочий прототип платформы HoldIt: веб-витрина, одностраничное веб-приложение с офлайн-хранилищем `IndexedDB`, расширение-клиппер для Chrome (Manifest V3) и локальный REST API-стенд на Python + SQLite.

## Состав проекта

- `index.html`, `styles.css`, `script.js` — адаптивная веб-витрина (320–1440 пикс.) с переключением сценариев использования, поддержкой `prefers-reduced-motion` и клавиатурным фокусом `:focus-visible` (`#ff6b4a`).
- `app/` (`index.html`, `app.css`, `app.js`, `cleaner.js`, `db.js`) — веб-библиотека: очистка HTML от рекламы, скриптов, навигации и форм, режим чистого чтения (шрифт `13–22` пикс.), локальный поиск, выделения, экспорт в Markdown (`.md`) и офлайн-очередь синхронизации в `IndexedDB`.
- `extension/` (`manifest.json`, `content.js`, `popup.html`, `popup.css`, `popup.js`, `background.js`) — расширение-клиппер для Chrome (Manifest V3) с интерфейсом `340` пикс., извлечением контента активной вкладки и фоновой очередью доставки (`chrome.alarms`, `onInstalled`, `onStartup`, `FLUSH_QUEUE`).
- `api/` (`server.py`, `schema.sql`) — локальный HTTP-сервер на стандартной библиотеке Python + SQLite (`ThreadingHTTPServer`), предоставляющий REST API (`/api/health`, `/api/articles`, `/api/articles/{id}`, `/api/articles/{id}/highlights`), спецификацию OpenAPI 3.0 (`/openapi.json`) и интерактивную страницу `/docs`.
- `finance/` (`generate_model.py`, `holdit_financial_model.xlsx`, `finance/model_summary.json`) — расчётная финансовая модель проекта в формате OpenXML.
- `tests/` (`test_api.py`, `test_finance.py`, `e2e_browser.py`) — контрактные тесты API, проверка структуры и формул финансовой модели, а также браузерные сквозные тесты (Chrome DevTools Protocol).

## Установка зависимостей и запуск

Требуется Python 3.11+ и браузер Chromium / Google Chrome (для E2E-тестов).

```bash
python3 -m pip install -r requirements.txt
```

### 1. Запуск локального API-стенда и веб-интерфейсов

```bash
python3 api/server.py
```

По умолчанию сервер запускается на `http://127.0.0.1:8000` (настраивается переменными `HOLDIT_HOST`, `HOLDIT_PORT`, `HOLDIT_DB`, `HOLDIT_QUIET_SERVER=1`):

- Веб-витрина: `http://127.0.0.1:8000/index.html`
- Веб-библиотека: `http://127.0.0.1:8000/app/index.html`
- Страница клиппера в браузере: `http://127.0.0.1:8000/extension/popup.html`
- Документация API и схема OpenAPI: `http://127.0.0.1:8000/docs` и `http://127.0.0.1:8000/openapi.json`

### 2. Подключение расширения-клиппера (Chrome Manifest V3)

1. Запустите локальный сервер `python3 api/server.py`.
2. Откройте в Google Chrome или Chromium страницу `chrome://extensions`.
3. Включите «Режим разработчика» (Developer mode) и нажмите «Загрузить распакованное расширение» (Load unpacked).
4. Выберите каталог `extension/` из корня репозитория.

## Запуск тестов

Модульные, контрактные и финансовые тесты:

```bash
python3 -m unittest discover -s tests -p "test_*.py" -v
```

Сквозные браузерные тесты в headless Chrome (включая проверку распакованного MV3-воркера):

```bash
python3 tests/e2e_browser.py
```

Перегенерация финансовой модели (при необходимости):

```bash
python3 finance/generate_model.py
```

## Доступность и плавность интерфейса

Веб-витрина, веб-библиотека и клиппер используют общую цветовую палитру, адаптивную сетку без горизонтальной прокрутки (320–1440 пикс.), видимые контуры фокуса `:focus-visible` (`#ff6b4a`), ARIA-разметку вкладок (`role="tablist"`, `aria-selected`, `aria-controls`, `aria-labelledby`) и отключение анимаций/трансформаций при системной настройке `prefers-reduced-motion`.
