# План 004: Общие помощники для создания игры, проверки сложности и отмены ожидания

> **Инструкция исполнителю**: Выполняй шаги по порядку, после каждого — проверка. При условии из «STOP» остановись и сообщи. В конце обнови строку в `plans/README.md`.
>
> **Проверка дрейфа**: `git diff --stat 2e9e047..HEAD -- api.py`

## Статус

- **Приоритет**: P2
- **Объём**: M
- **Риск**: MED
- **Зависит от**: 001, 003 (чтобы не править `api.py` одновременно в двух местах)
- **Категория**: tech-debt
- **Составлен на**: коммите `2e9e047`, 2026-12-07

## Зачем

Часть общих помощников в `api.py` уже есть (`_join_game`, `_surrender_game`, `_register_new_game`, `_state_game`). Но создание партии и отмена ожидающей партии всё ещё скопированы по играм. Копии уже разошлись: у Покера проверка сложности слабее, чем у Шашек и Нардов. Расхождение — риск ошибок. План собирает эти куски в общие функции и сохраняет текущее поведение.

## Текущее состояние (`api.py`, коммит `2e9e047`)

**1. Проверка сложности.** Нарды (`_do_bg_new_solo`, 1973) и Шашки (`_do_checkers_new_solo`, 1617) делают так:

```python
difficulty = data.get("difficulty", DEFAULT_DIFFICULTY)
if type(difficulty) is not int or difficulty not in (1, 2, 3, 4):
    return {"error": "invalid_difficulty"}
```

Покер (`_do_pd_new_solo`, 962) делает `difficulty = int(data.get('difficulty', DEFAULT_DIFFICULTY))` без проверки диапазона. Перед этим `handle_api` (≈ строка 2745) уже проверяет, что сложность целое от 1 до 5 для путей `/api/new_solo`, `/api/pd_new_solo`, `/api/checkers_new_solo`, `/api/bg_new_solo`, `/api/durak_new_solo`. Значит, для Покера значение 5 допустимо (сложный бот — уровень 4 по `AGENTS.md`; уровня 5 нет, проверь `poker_dice.py`).

**2. Создание игры.** Шаблон `_do_*_new_solo/_multi` одинаков:

```python
c = generate_unique_code(<Game>.generate_code, <games>)
game = <Game>(c, uid, solo=True, difficulty=difficulty)   # для multi: <Game>(c, uid)
# solo: game.player2_id = 0 (у pd, bg), game.phase = "roll", game.reset_first_roll()
# multi: game.phase = "waiting"
return _register_new_game(<games>, <player_games>, game, game.get_state(<uid или 1>))
```

Нарды дополнительно читают `variant = data.get("variant", "short")`. Состояние: у Покера `get_state(1)`, у остальных `get_state(uid)`. Обёртка `_handle_*_new_solo` везде `_with_uid(uid, lambda: _do_*(data, uid))`.

**3. Отмена ожидания** (`cancel_waiting`). Блок встречается дважды, байт в байт (Шашки 1927, Нарды 2244):

```python
if data.get("cancel_waiting") is True:
    if game.phase != "waiting":
        return {"error": "cannot_cancel_started_game"}
    if game.solo or game.player1_id != uid or game.player2_id is not None:
        return {"error": "invalid_surrender"}
    _evict_game(code, <games>, <player_games>)
    flush()
    return {"ok": True, "cancelled": True}
```

Дурак (`_handle_durak_surrender`, 2432) делает отмену иначе (через `was_waiting`) — его **не трогаем**. У Покера (`_handle_pd_surrender`) отмены ожидания нет — не добавляем. У Шашек после блока есть дополнительная проверка `if not game.solo and game.player2_id is None: return {"error": "opponent_not_joined"}` — она остаётся в обработчике Шашек.

## Команды

| Что | Команда | Ожидание |
|---|---|---|
| Все тесты | `./run_tests.sh` | exit 0 |

## Границы

**В работе**: `api.py`; новый `test_new_game_helpers.py`.
**Нельзя**: менять поведение ответов (коды ошибок, ключи, порядок); менять Морской бой, Дурак, Филлер; менять `_HANDLERS`; менять игровые классы.

## Шаги

### Шаг 1. Тесты-«отпечатки» до изменений

Создай `test_new_game_helpers.py` (образец — `test_durak_api.py`). Зафиксируй на **старом** коде:
- для pd/checkers/bg: `new_solo` с корректной сложностью → `ok`, состояние в фазе `roll`; `new_multi` → фаза `waiting`.
- Шашки и Нарды: `new_solo` со сложностью `5` → `{"error": "invalid_difficulty"}` (вызывай `_do_*_new_solo` напрямую, в обход `handle_api`).
- Покер: `_do_pd_new_solo` со сложностью `5` — запиши фактическое поведение (не меняй его).
- Нарды: `variant="long"` сохраняется в состоянии.
- `cancel_waiting`: Шашки и Нарды — чужой uid → `invalid_surrender`; начатая игра → `cannot_cancel_started_game`; успех → `{"ok": True, "cancelled": True}` и игра исчезла из словаря.

**Проверка**: `.venv39/bin/python -m unittest test_new_game_helpers -v` → все проходят на старом коде.

### Шаг 2. Три помощника

Рядом с `_register_new_game` добавь:
- `_parse_difficulty(data, allowed=(1, 2, 3, 4))` → `(значение, None)` или `(None, {"error": "invalid_difficulty"})`.
- `_new_solo_game(cls, games, player_games, uid, difficulty, *, state_fn, bot_as_player2=False, **kwargs)` и `_new_multi_game(cls, games, player_games, uid, *, state_fn, **kwargs)`.
- `_cancel_waiting_game(data, game, code, uid, games, player_games)` → ответ или `None`, если `cancel_waiting` не задан.

Покер **не** переводи на `_parse_difficulty` (его поведение другое, см. шаг 1) — только на `_new_solo_game`.

**Проверка**: `.venv39/bin/python -c "import api"` → без ошибок.

### Шаг 3. Перевод игр

По одной игре; после каждой — `./run_tests.sh`. Имена `_handle_*` и `_do_*` оставь (тесты вызывают `_handle_checkers_new_solo` и др. напрямую, см. `grep -n "_handle_checkers_new_solo" test_*.py`).

**Проверка**: `./run_tests.sh` → exit 0 после каждой игры.

## Критерии готовности

- [ ] `./run_tests.sh` → exit 0
- [ ] `grep -c 'cancel_waiting' api.py` → не больше 4 (определение помощника + 2 вызова + текст ошибки/комментарий)
- [ ] `grep -c 'difficulty not in (1, 2, 3, 4)' api.py` → `1`
- [ ] Файлы вне списка «В работе» не изменены
- [ ] Строка плана в `plans/README.md` обновлена

## STOP

- Тест-отпечаток не проходит на старом коде.
- Выясняется, что Покер принимает сложность 5 и это нужно клиенту (`static/poker_dice.js`) — сообщи, не меняй.

## Заметки по сопровождению

Различие в проверке сложности у Покера оставлено намеренно: его исправление меняет поведение и требует решения владельца. Запиши это в сообщении коммита.
