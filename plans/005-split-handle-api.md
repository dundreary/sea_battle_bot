# План 005: Разбить `handle_api` (170 строк) на мелкие функции

> **Инструкция исполнителю**: Выполняй шаги по порядку, после каждого — проверка. При условии из «STOP» остановись. В конце обнови строку в `plans/README.md`.
>
> **Проверка дрейфа**: `git diff --stat 2e9e047..HEAD -- api.py`. Если менялся — сверь выдержки с живым кодом.

## Статус

- **Приоритет**: P2
- **Объём**: M
- **Риск**: MED (это вход всех запросов: авторизация, лимиты, блокировки)
- **Зависит от**: 001, 004
- **Категория**: tech-debt
- **Составлен на**: коммите `2e9e047`, 2026-12-07

## Зачем

`handle_api` в `api.py` (строки 2729–2898) делает шесть разных вещей в одной функции: разбирает тело, проверяет поля, выдаёт сессии, проверяет вход, ограничивает частоту запросов и запускает обработчик одним из четырёх способов. Читать её тяжело, а менять опасно: ошибка здесь ломает авторизацию. После плана каждая задача — отдельная функция с понятным именем, поведение то же.

## Текущее состояние

Структура функции (`api.py:2729`):

```
handle_api(path, body, client_ip=None)
 1. _maybe_sweep_finished_games()
 2. разбор JSON → data (не dict → {"error":"invalid_request"})
 3. проверки полей: strip (bool), code (str), difficulty (1..5 → int)
 4. path == '/api/session' → выдача/обновление сессии (≈ 45 строк, ветки: SKIP_TELEGRAM_AUTH, session_token, init_data)
 5. handler = _HANDLERS.get(path) → иначе {"error":"unknown path"}
 6. path in _NO_AUTH_PATHS → uid = None, иначе uid = _authenticate(data) (+ лимит auth_failed, session_expired)
 7. path == '/api/resolve_code' → лимит resolve_code
 8. запуск обработчика одним из четырёх способов:
    UNLOCKED_NOTIFY_PATHS | UNLOCKED_PATHS | STAKE_PATHS | NOTIFY_PATHS | иначе (_run_locked)
```

Во всех способах запуска ошибка обработчика логируется (`logger.exception("Unhandled error in %s: %s", path, exc)`) и клиент получает `{"error": "internal"}`. Ветка `STAKE_PATHS` сложная: состояние меняется под блокировкой, а отправка фото победителю идёт после — вне блокировки (используется `games.get(code)`, `_deliver_stake_record`, `send_strip_photo_to_winner`, `flush()`). **Порядок и место блокировок менять нельзя.**

Тесты вызывают `api.handle_api(...)` 23 раза и проверяют ответы и лимиты (`grep -n "handle_api" test_*.py smoke_test.py`). Они же патчат `api._rate_limit_state`, `api._rate_limit_clock` и др. — эти имена должны остаться в `api.py`.

## Команды

| Что | Команда | Ожидание |
|---|---|---|
| Все тесты | `./run_tests.sh` | exit 0 |

## Границы

**В работе**: `api.py` (только функция `handle_api` и новые приватные функции рядом с ней).
**Нельзя**: менять `_HANDLERS`, `UNLOCKED_*`, `NOTIFY_PATHS`, `STAKE_PATHS`; менять `auth.py`; менять тексты и коды ошибок; менять порядок проверок (он влияет на то, какую ошибку увидит клиент).

## Шаги

### Шаг 1. Тесты порядка проверок (до изменений)

В новом `test_handle_api_order.py` зафиксируй (на старом коде) порядок ошибок для одного и того же запроса:
- тело не JSON → поведение как сейчас (`data = {}`), тело `[]` → `invalid_request`;
- `code` не строка → `invalid_code`; `difficulty="9"` → `invalid_difficulty`;
- неизвестный путь без сессии → `unknown path` **раньше** `auth_failed` (проверь на старом коде, как есть, и зафиксируй);
- запрос без авторизации на игровой путь → `auth_failed`; повторы выше лимита → `rate_limited`;
- `/api/resolve_code` выше лимита → `rate_limited`.

**Проверка**: `.venv39/bin/python -m unittest test_handle_api_order -v` → OK на старом коде.

### Шаг 2. Выделить функции (не меняя логики)

Выноси по одной, после каждой запускай `./run_tests.sh`:
1. `_parse_body(body)` → `data` или `None` (для `invalid_request`).
2. `_validate_common_fields(path, data)` → ответ-ошибка или `None` (strip, code, difficulty; difficulty записывает приведённое значение в `data`).
3. `_handle_session_request(data, client_ip)` → весь блок `/api/session`.
4. `_resolve_uid(path, data, client_ip)` → `(uid, error_response)`.
5. `_run_handler(path, handler, data, uid, code)` → четыре способа запуска. Внутри можно сделать четыре мелкие функции: `_run_unlocked_notify`, `_run_unlocked`, `_run_stake`, `_run_notify`.

Итоговая `handle_api` должна читаться как список шагов и занимать не больше 40 строк.

**Проверка**: `./run_tests.sh` → exit 0; `awk '/^def handle_api/,/^def [a-z_]+\(/' api.py | wc -l` → не больше 45.

## Критерии готовности

- [ ] `./run_tests.sh` → exit 0
- [ ] В `api.py` нет функции длиннее 100 строк, кроме игровых обработчиков (`python3 -c` со скриптом `ast`, как в аудите: выведи 5 самых длинных функций)
- [ ] `git diff --stat` показывает только `api.py` и новый тест
- [ ] Строка плана в `plans/README.md` обновлена

## STOP

- Тест порядка из шага 1 не проходит на старом коде.
- Для разделения нужно менять место взятия блокировки `_run_locked`.
- Ветка `STAKE_PATHS` не поддаётся выносу без изменения порядка «изменить состояние → отправить фото → `flush()`».

## Заметки по сопровождению

Ревьюер: проверь, что `_maybe_sweep_finished_games()` по-прежнему вызывается **до** любой блокировки (комментарий в начале функции объясняет, что иначе возможна взаимная блокировка).
