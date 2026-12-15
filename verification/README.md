# Проверка сервера, веб-библиотеки и клиппера HoldIt

[Исходная версия](https://github.com/sloobman/startups_third_sem/tree/066c37b35aa9f505585383ccc8e104abdcc8f873) уже поддерживала FastAPI, авторизацию, миграцию PostgreSQL и поиск. В этой ветке изменены обработка конфликтов при записи, работа клиппера с токеном и изоляция очередей между учётными записями.

## Как проверить результаты

Протоколы PostgreSQL и результаты в таблице относятся к локальному прогону 13 декабря 2026 года. Метка `066c37b+local.20261213` в протоколе обозначает базовый коммит с локальными изменениями на момент проверки. Сами испытания не являются совместной приёмкой команды.

| Что проверялось | Как воспроизвести | Что зафиксировано |
|---|---|---|
| REST API, полнотекстовый поиск, нагрузка и восстановление | [pg_checks.py](scripts/pg_checks.py) и [pgutil.py](scripts/pgutil.py) | [Полный protocol.json](results/protocol.json) содержит 1 200 измерений, планы запросов и снимки данных до и после восстановления |
| Одновременная вставка статей и выделений | [concurrent_check.py](scripts/concurrent_check.py) | В 80 запросах [до изменения](results/baseline_concurrency.json) получено 25 ответов 500. [После изменения](results/concurrency.json) получены 10 ответов 201 и 70 ответов 200 |
| Вход из расширения, недействительный сеанс, смена читателя | [check_integration.py](scripts/check_integration.py) и [integration.cjs](scripts/integration.cjs) | [integration.json](results/integration.json) и [снимки Edge](results/edge). У владельца три статьи, у второго читателя ни одной |
| Тесты проекта | `python -m unittest discover -s tests -p "test_*.py" -v` | [Журнал 19 проверок](results/unit-tests.txt) |

15 декабря в [описания маршрутов FastAPI](../api_fastapi/app/main.py) добавлены коды ответов для создания записи, ошибок доступа и конфликта при регистрации. Для проверки выполните из корня проекта команду `python verification/scripts/check_contract.py`. Сценарий использует TestClient и временную БД SQLite. Он сверяет коды ответов, модели созданных записей, повторные идентификаторы и содержимое карточки. В [протоколе](results/contract.json) сохранены результаты 30 запросов. Параметр `--export` перезаписывает протокол и схему в рабочей копии.

[Проектные решения и схемы](design/README.md) · [Требования](design/requirements.csv) · [OpenAPI](design/openapi.json)

## Дополнительная проверка клиппера

После основного прогона добавлена обработка отклонённых статей. Тест в [tests/e2e_browser.py](../tests/e2e_browser.py) открывает установленное расширение шириной 340 пикселей, выполняет вход и проверяет, что после ответа 422 корректная статья сохраняется. Затем он запускает две команды синхронизации и проверяет, что отложенная статья записана один раз.

Запуск из корня проекта после установки зависимостей FastAPI — `python tests/e2e_browser.py`. Понадобится свободный порт 8000 и браузер с поддержкой распакованных расширений. Через переменную `HOLDIT_BROWSER` можно задать путь к Edge или Chromium. В этом сценарии используются отдельный профиль браузера и временная SQLite. [Журнал проверки в Edge](results/browser-tests.txt) относится к этому сценарию. Результаты PostgreSQL сохранены отдельно в [protocol.json](results/protocol.json).

## Проверка сохранённых измерений

Запустите из корня репозитория команду `python verification/verify_results.py`. Достаточно Python 3.12. Скрипт пересчитывает медианы и p95, сопоставляет снимки таблиц и проверяет ответы из JSON. Для новых измерений требуется отдельный запуск стенда.

## Повторный запуск в Windows PowerShell

Испытания проводились с PostgreSQL 16.16, Python 3.12, Edge 159 и Node.js 24. Нужны программы initdb, postgres, pg_ctl, pg_dump, createdb и pg_restore. Скорректируйте путь к каталогу bin. На время проверки оставьте свободными порты 58432, 8000 и 8001. Сценарии создают отдельные кластеры, используют синтетические данные и слушают только 127.0.0.1.

```powershell
$env:HOLDIT_REPO = (Get-Location).Path
$env:PG_BIN = 'C:\Program Files\PostgreSQL\16\bin'
python -m venv verification/.venv
$py = (Resolve-Path verification/.venv/Scripts/python.exe).Path
& $py -m pip install -r api_fastapi/requirements.txt
npm install --prefix verification/scripts --no-save playwright@1.62.1
& $py verification/scripts/pg_checks.py
& $py verification/scripts/concurrent_check.py
& $py verification/scripts/check_integration.py
& $py verification/verify_results.py verification/scripts
```

Запускайте команды по очереди без параметра Python `-O`, поскольку он отключает проверки assert. Файлы нового прогона сохраняются в `verification/scripts`, исходные результаты остаются в `verification/results`. После остановки серверов там же, в рабочих подкаталогах, остаются тестовые базы и резервная копия. Сравнивайте хеши таблиц до и после восстановления в пределах одного прогона.

## Ручная проверка

Запустите `& $py verification/scripts/demo.py` после настройки окружения. Откройте [веб-библиотеку](http://127.0.0.1:8000/app/index.html) и зарегистрируйте тестовую учётную запись. В отдельном профиле Edge загрузите папку `extension` как распакованное расширение. Откройте страницу статьи, войдите в клиппер под тем же аккаунтом и сохраните материал. Синхронизируйте библиотеку. Войдите под другим аккаунтом и проверьте, что чужой материал не отображается. Для завершения нажмите Enter в окне PowerShell.
