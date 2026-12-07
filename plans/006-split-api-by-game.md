# План 006: Разделить `api.py` по играм на отдельные модули

> **Инструкция исполнителю**: Это самый объёмный серверный план. Работай по одному модулю за шаг и после **каждого** шага запускай `./run_tests.sh`. Делай отдельный коммит на каждый шаг. При условии из «STOP» остановись. В конце обнови строку в `plans/README.md`.
>
> **Проверка дрейфа**: `git diff --stat 2e9e047..HEAD -- api.py`. Планы 003–005 уже изменили `api.py` — это ожидаемо. Сверь структуру с описанием ниже по именам функций, а не по номерам строк.

## Статус

- **Приоритет**: P2
- **Объём**: L
- **Риск**: MED
- **Зависит от**: 001, 003, 004, 005
- **Категория**: tech-debt / architecture
- **Составлен на**: коммите `2e9e047`, 2026-12-07

## Зачем

`api.py` — 2898 строк. Внутри: общие помощники, вход в API, авторизация, сессии, лимиты, статистика, ставки на фото, приглашения и обработчики шести игр. `api.py` изменялся в 18 коммитах за два месяца, чаще всего вместе с играми. Разделение по играм сделает файлы по 200–500 строк и уменьшит конфликты при правках.

## Текущее состояние

Структура `api.py` по смыслу (имена функций):

```
Общее:        _run_locked, flush, _active_game_type, _index_active_game, _unindex_active_game,
              _rebuild_active_games_index, _sweep_finished_games, generate_unique_code,
              _record_match_stats, _get_game, _register_new_game, _join_game, _state_game,
              _surrender_game, _evict_game, _mark_active/_notify_* (импорт из notifications), _with_uid
Вход:         handle_api (+ функции из плана 005), _authenticate, _HANDLERS, лимиты (_rate_limit_*)
Морской бой:  _handle_new_solo … _handle_rematch, _handle_upload_stake (≈ строки 513–960)
Покер:        _handle_pd_*
Шашки:        _handle_checkers_*
Нарды:        _handle_bg_*
Дурак:        _get_durak_game … _handle_durak_*
Филлер:       _handle_filler_*
Общие экраны: _handle_active_games, _handle_stats, _handle_message_opponent, _handle_voice_opponent,
              _handle_prepare_invite, _handle_resolve_code, стейк-доставка (_stake_delivery_worker)
```

Состояние игр уже вынесено: `registry.py` (`GameRegistry`, `REGISTRIES`, `STATE_LOCK`), а в `api.py` есть алиасы (`games = sb.games`, `pd_games`, `checkers_games`, …). Это одни и те же объекты — алиасы можно оставить в `api.py`.

**Как тесты используют `api`** (`grep -ho -E '\bapi\.[A-Za-z_]+' test_*.py smoke_test.py | sort | uniq -c`): `api.handle_api` (23), `api.games`/`api.player_games`/`api.pd_games`/… (≈ 100), **`api.save` (11)**, `api.flush` (5), много прямых вызовов `api._handle_<имя>`, `api._HANDLERS`, `api._authenticate`, `api._rate_limit_*`, `api._maybe_sweep_finished_games` и часы `api._game_sweep_clock`. Значит:
- `api.py` остаётся **фасадом**: он импортирует и заново экспортирует все `_handle_*` и алиасы словарей;
- переменные лимитов, часов и `handle_api` остаются в `api.py`;
- `save`/`flush` после переноса будут браться из общего модуля `api_common.py`. Тесты, которые патчат `api.save`/`api.flush` (`grep -n "api, 'save'\|api.save" test_*.py`), нужно перенаправить на `api_common`.

## Целевая структура

```
api.py             — handle_api и вспомогательные (план 005), _HANDLERS, лимиты, алиасы и реэкспорт
api_common.py      — общие помощники из списка «Общее» (БЕЗ импорта api.py и api_<игра>.py)
api_seabattle.py   — Морской бой
api_pd.py          — Покер
api_checkers.py    — Шашки
api_bg.py          — Нарды
api_durak.py       — Дурак
api_filler.py      — Филлер
api_social.py      — активные игры, статистика, сообщения, голос, приглашения, ставки/доставка
```

Правило зависимостей (чтобы не было круговых импортов): `api_<игра>.py` импортирует только `api_common`, `registry`, `notifications`, `stats`, игровые модули. `api.py` импортирует все `api_*`. Никто, кроме `api.py`, не импортирует `api.py`.

## Команды

| Что | Команда | Ожидание |
|---|---|---|
| Все тесты | `./run_tests.sh` | exit 0 |
| Круговые импорты | `.venv39/bin/python -c "import api, api_common, api_pd, api_checkers, api_bg, api_durak, api_filler, api_seabattle, api_social"` | exit 0 |

## Границы

**В работе**: `api.py`, новые `api_*.py`, правка строк `patch(...)`/`api.save` в `test_*.py` и `smoke_test.py` — **только** замена цели патча.
**Нельзя**: менять логику любой функции при переносе (только `cut/paste` и правка импортов); менять имена функций и ключи `_HANDLERS`; менять `main.py`, `persist.py`, `notifications.py`, `registry.py`.

## Шаги

### Шаг 1. Создать `api_common.py`

Перенеси функции из группы «Общее». Если помощник использует имя, оставшееся в `api.py` (лимиты, часы), выясни, нужно ли оно общему модулю; если да — перенеси и его и оставь в `api.py` реэкспорт `from api_common import <имя>`.
**Проблема с состоянием часов**: тесты подменяют `api._game_sweep_clock`, `api._last_game_sweep`, `api._game_sweep_interval_clock` и читают `api._last_game_sweep_interval`. Эти переменные читаются и **присваиваются** внутри `_maybe_sweep_finished_games`. Если функция переедет, присваивание `global` изменит переменную другого модуля, и тесты сломаются. Поэтому `_maybe_sweep_finished_games`, `_sweep_finished_games` и их переменные **оставь в `api.py`**.

**Проверка**: `./run_tests.sh` → exit 0 (после правки патчей `api.save` → `api_common.save`).

### Шаг 2–7. Переносить игры по одной

Порядок (от простого к сложному): Филлер → Дурак → Нарды → Шашки → Покер → Морской бой → `api_social`. Для каждой:
1. Создай модуль, перенеси функции `_handle_<игра>_*` и приватные помощники только этой игры.
2. В `api.py` добавь `from api_<игра> import *`‑подобный **явный** список имён (`from api_pd import _handle_pd_new_solo, ...`) — без `*`, чтобы `_HANDLERS` и тесты видели те же имена.
3. Запусти `./run_tests.sh`, затем сделай коммит `api: move <игра> handlers to api_<игра>.py`.

**Проверка после каждой игры**: `./run_tests.sh` → exit 0; `wc -l api.py` уменьшилось.

### Шаг 8. Итог

Убери из `api.py` неиспользуемые импорты (проверь `python -m pyflakes api.py`, если установлен; иначе осторожно вручную).

**Проверка**: `wc -l api.py api_*.py` → в `api.py` не больше 800 строк; ни один `api_*.py` не больше 700.

## План тестов

Новых тестов нет — это перенос. Единственный контроль — полный набор. Дополнительно добавь `test_api_modules.py` с одним тестом: `import api` затем `assert set(api._HANDLERS) == <набор ключей из старого api>` (запиши набор литералом **до** переноса; ключи — строки вида `/api/new_solo`).

## Критерии готовности

- [ ] `./run_tests.sh` → exit 0
- [ ] `wc -l api.py` ≤ 800
- [ ] `git diff` в `test_*.py` содержит только замену целей патча
- [ ] `grep -rn "^import api\b\|^from api import" api_*.py` ничего не находит (нет круговых импортов)
- [ ] Строка плана в `plans/README.md` обновлена

## STOP

- Тест падает после переноса, и причина не в цели патча.
- Круговой импорт, который нельзя убрать, не переместив ещё один помощник в `api_common.py`.
- Обнаружен код, зависящий от того, что `api.py` — один модуль (например, `inspect`, `globals()`).

## Заметки по сопровождению

Новая игра = новый `api_<игра>.py` + строки в `_HANDLERS`. Ревьюер должен проверить, что переменные уровня модуля, которые **присваиваются** (а не только читаются), остались в одном месте.
