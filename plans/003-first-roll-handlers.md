# План 003: Свести 6 обработчиков «бросок за первый ход» в две функции

> **Инструкция исполнителю**: Выполняй шаги по порядку. После каждого шага — команда проверки. При срабатывании условия из «STOP» остановись и сообщи. В конце обнови строку в `plans/README.md`.
>
> **Проверка дрейфа**: `git diff --stat 2e9e047..HEAD -- api.py`. Если `api.py` менялся, сверь выдержки ниже с живым кодом. При расхождении — STOP.

## Статус

- **Приоритет**: P1
- **Объём**: M
- **Риск**: MED (меняется порядок игры по сети; поведение обязано остаться тем же байт в байт)
- **Зависит от**: 001
- **Категория**: tech-debt
- **Составлен на**: коммите `2e9e047`, 2026-12-07

## Зачем

В `api.py` (2898 строк) для «Покера на костях», «Шашек» и «Нардов» есть по два почти одинаковых обработчика: `*_roll_first` и `*_reroll_first`. Всего 6 функций по ~35–70 строк, различаются они только тремя вещами. Ошибку в правилах первого броска сейчас нужно чинить в трёх местах и легко забыть одно. После плана логика живёт в двух общих функциях, а играм остаются маленькие настройки.

## Текущее состояние

Файл `api.py`, функции (номера строк на коммите `2e9e047`):
`_handle_pd_roll_first` 1203, `_handle_pd_reroll_first` 1240, `_handle_checkers_roll_first` 1663, `_handle_checkers_reroll_first` 1699, `_handle_bg_roll_first` 2003, `_handle_bg_reroll_first` 2036.

Общий каркас `roll_first` (пример — Нарды, строки 2003–2033):

```python
def _handle_bg_roll_first(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        r1, r2 = game.first_roll.get(1), game.first_roll.get(2)
        if r1 is not None and r2 is not None and r1 != r2:
            res = game.roll_for_first(game.player_num(uid))
            return ({"ok": True, "state": game.get_state(uid), "roll": res,
                     "roll_resolved": bool(res.get("winner"))}, [])
        return {"ok": False, "error": "not_rolling"}
    if game.solo and game.first_roll.get(2) is None:
        game.roll_for_first(2)
    res = game.apply_first_roll(game.player_num(uid))
    if res is None:
        return {"ok": False, "error": "invalid_roll"}
    _mark_active(game, uid)
    save()
    pending = []
    if res.get("winner"):
        pending = _notify_recipient(
            game, game.current_player, "🎲 Ваш ход в Нардах.", "started")
    return ({"ok": True, "state": game.get_state(uid), "roll": res,
             "roll_resolved": bool(res.get("winner"))}, pending)
```

Каркас `reroll_first` (Нарды, строки 2036–2065): проверить `phase == "roll"`, иначе `{"ok": False, "error": "not_rolling"}`; `pnum = game.player_num(uid)`; `game.reroll_first(pnum)`; `game.roll_for_first(pnum)`; если `game.solo` — добить кубик бота (`roll_for_first(2)`, если `first_roll.get(2) is None`), вызвать `apply_first_roll(pnum)`, при `None` вернуть `invalid_roll`, затем `_mark_active`, `save()`, уведомление победителю; иначе (друг) — `_mark_active`, `save()`, вернуть `{"ok": True, "state": ...}` без уведомления.

**Различия между играми — только это** (всё остальное одинаково):

| | Покер (`pd`) | Шашки (`checkers`) | Нарды (`bg`) |
|---|---|---|---|
| словарь игр | `pd_games` | `checkers_games` | `bg_games` |
| состояние | `game.get_state(game.player_num(uid))` | `game.get_state(uid)` | `game.get_state(uid)` |
| кому уведомление о ходе | `game.player1_id if game.turn == 1 else game.player2_id` | `game.current_player` | `game.current_player` |
| текст уведомления | `"🎲 Ваш ход в игре «Покер в кости»."` | `"♟ Ваш ход в Шашках."` | `"🎲 Ваш ход в Нардах."` |
| поле `needs_bot_turn` в ответе | `bool(game.solo and game.phase == "playing" and game.turn == 2)`, в ответах roll_first и solo-reroll | `_checkers_bot_to_move(game)` в ответах roll_first и solo-reroll | **нет поля** |

Особенность (сохранить!): ветка «`phase != roll` и кубики разные» в `roll_first` возвращает ответ **без** `needs_bot_turn` у всех трёх игр. Сообщение уведомлений идёт с событием `"started"`.

«Морской бой» (`_handle_roll_first` на ~786, `_handle_reroll_first` на ~824) в план **не входит**: у него своя логика (первый выстрел бота).

Образец существующих общих помощников: `_join_game(...)`, `_surrender_game(...)` в `api.py` (строки 332–392) — функции принимают словари игр и функции-настройки. Делай так же.

## Команды

| Что | Команда | Ожидание |
|---|---|---|
| Все тесты | `./run_tests.sh` | exit 0 |
| Юнит | `.venv39/bin/python -m unittest discover -p 'test_*.py'` | OK |

## Границы

**В работе**: `api.py`; новый тестовый файл `test_first_roll_handlers.py`.
**Нельзя**: менять `base_game.py`, `checkers.py`, `backgammon.py`, `poker_dice.py`, `static/*`; менять `_HANDLERS` (имена обработчиков остаются теми же); трогать Морской бой и Дурак.

## Шаги

### Шаг 1. Тесты-«отпечатки» ДО рефакторинга

Создай `test_first_roll_handlers.py` (образец структуры — `test_durak_api.py`: как создают игру через `api` и вызывают `_handle_*`; перед тестом очищай словари игр и патчи `api.save`). Для каждой из трёх игр и для каждого сценария зафиксируй **точные** ответы, подставляя детерминированные броски (подмени `game.roll_for_first`/`random` так, как это делают `test_durak.py` и `test_audit_fixes.py` — найди `patch(` с `random`):
1. solo, первый вызов `roll_first` → ответ содержит `ok`, `roll`, `roll_resolved`; для pd и checkers — `needs_bot_turn`; для bg — **нет** этого ключа.
2. Ничья → `reroll_first` в solo → ответ как выше.
3. multi (друг), `reroll_first` → ответ `{"ok": True, "state": ...}` без `roll`.
4. `roll_first` при `phase != "roll"` → `{"ok": False, "error": "not_rolling"}`; то же для `reroll_first`.
5. При победителе возвращается непустой список уведомлений с текстом из таблицы; без победителя — пустой.

**Проверка**: `.venv39/bin/python -m unittest test_first_roll_handlers -v` → все новые тесты проходят **на старом коде**.

### Шаг 2. Общие функции

Добавь в `api.py` рядом с `_join_game`:

```python
def _roll_first_game(games_dict, code, uid, *, state_fn, first_uid_fn, notify_text, needs_bot_turn_fn=None):
    ...
def _reroll_first_game(games_dict, code, uid, *, state_fn, first_uid_fn, notify_text, needs_bot_turn_fn=None):
    ...
```

Тело — каркас из «Текущего состояния». Если `needs_bot_turn_fn` is None — ключ `needs_bot_turn` в ответ не добавляется. В ветке «разные кубики при `phase != roll`» ключа нет никогда.

**Проверка**: `.venv39/bin/python -c "import api"` → без ошибок.

### Шаг 3. Перевести игры по одной

Для каждой игры замени тела двух функций на вызов общей (имена функций и `_HANDLERS` не меняй). После **каждой** игры запускай тесты.
Образец для Нардов:

```python
def _handle_bg_roll_first(data, uid, code):
    return _roll_first_game(
        bg_games, code, uid,
        state_fn=lambda g, u: g.get_state(u),
        first_uid_fn=lambda g: g.current_player,
        notify_text="🎲 Ваш ход в Нардах.",
    )
```

**Проверка** (после каждой игры): `./run_tests.sh` → exit 0.

### Шаг 4. Убрать мёртвые комментарии-дубли

Три копии одинаковых комментариев («In solo the bot can't click the roll button…») оставь в общей функции один раз.

**Проверка**: `grep -c "can't click the roll button" api.py` → `1`.

## План тестов

Файл `test_first_roll_handlers.py` (шаг 1). Образец — `test_durak_api.py`. Все тесты должны пройти и до, и после рефакторинга.

## Критерии готовности

- [ ] `./run_tests.sh` → exit 0
- [ ] `grep -c "def _handle_.*roll_first" api.py` — функции на месте (не меньше 8, включая Морской бой)
- [ ] `api.py` стал короче не менее чем на 150 строк (`wc -l api.py`)
- [ ] `git diff --stat` не показывает файлов вне списка «В работе»
- [ ] Строка плана в `plans/README.md` обновлена

## STOP

- Тест-отпечаток из шага 1 не проходит на старом коде (значит, ты неверно поняла поведение — не «чини» код).
- Поведение трёх игр оказалось отличающимся ещё чем-то, чего нет в таблице.
- Для общей функции нужно менять файлы вне списка.

## Заметки по сопровождению

Если добавится четвёртая игра с броском на первый ход, она подключается тем же вызовом. Ревьюер должен смотреть: нет ли у `bg` лишнего ключа `needs_bot_turn` и не изменился ли текст уведомлений (его видят игроки в Telegram).
