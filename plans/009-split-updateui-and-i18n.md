# План 009: Разбить `updateUI` (189 строк) и вынести переводы в `static/i18n.js`

> **Инструкция исполнителю**: Выполняй шаги по порядку, после каждого — проверки. При условии из «STOP» остановись. В конце обнови строку в `plans/README.md`.
>
> **Проверка дрейфа**: `git diff --stat 2e9e047..HEAD -- static/`. После плана 008 `updateUI` живёт в `static/seabattle.js` — ищи по имени.

## Статус

- **Приоритет**: P3
- **Объём**: M
- **Риск**: MED
- **Зависит от**: 008
- **Категория**: tech-debt
- **Составлен на**: коммите `2e9e047`, 2026-12-07

## Зачем

Две проблемы остаются после плана 008:
1. `updateUI` — функция на ~190 строк. Она рисует и фазу расстановки, и бой, и результат, и сообщения. Вносить в неё правки опасно.
2. Словарь переводов `LANG` занимает первые ~770 строк `static/common.js` (строки 4–774) и мешает читать код.

## Текущее состояние

- `updateUI()` (в коммите `2e9e047` — `static/common.js:1942`). Начало:

```js
function updateUI(){
 if(!state)return;
 const s=state;
 if(s.phase!=='finished') rematchPending=false;
 showIncomingMessages(s.messages);
 const gameOver=s.all_sunk||s.my_all_sunk;
 const isPlacing = s.phase==='placing'||s.phase==='placing1'||s.phase==='placing2';
 ...
```

  Прочитай её целиком и раздели по смыслу на блоки (ориентир: подготовка и разбор состояния → шапка/статус → поля → панель действий → результат). Образец удачной нарезки: как устроены `*RefreshState`/`*Render*` в `static/durak.js` и `static/poker_dice.js`.
- `LANG` (`static/common.js:4`) — объект `{ru:{...}, uk:{...}, en:{...}}`; рядом функции `t(key)` (≈1027) и `detectLang` (≈1015), использующие `LANG`. `const API = window.location.origin;` стоит сразу после словаря (775).
- Проверки в `smoke_test.py` читают `static/common.js` и ищут ключи словаря (пример: «resetStatsFailed defined in ru/uk/en language dicts»). После переноса путь файла в проверке нужно поменять на `static/i18n.js`.
- `test_session_client.js` вырезает код из `common.js` по маркерам `let _sbAuthFired=` … `async function fetchBotInfo` и подставляет в контекст `lang:'en'`. Переезд `LANG` на него не влияет, но проверь.
- Правила `AGENTS.md`: экран перерисовывается один раз и только при смене подписи состояния; анимации — `transform`/`opacity`. **Нельзя** добавлять новые перерисовки или менять порядок их вызова.

## Команды

| Что | Команда | Ожидание |
|---|---|---|
| Все тесты | `./run_tests.sh` | exit 0 |
| Синтаксис | `for f in static/*.js; do node --check $f \|\| echo BAD $f; done` | нет `BAD` |
| Имена | `node tools/check_globals.js` | `OK` (создан планом 008) |

## Границы

**В работе**: `static/seabattle.js` (или `static/common.js`, если `updateUI` там), `static/common.js`, `static/i18n.js` (создать), `static/index.html`, `smoke_test.py` (путь файла в проверках словаря).
**Нельзя**: менять тексты переводов, ключи, порядок ключей; менять поведение `updateUI`; менять стили.

## Шаги

### Шаг 1. Вынести `LANG` в `static/i18n.js`

1. Вырежи объявление `const LANG = {...};` (с комментариями, относящимися к нему) в `static/i18n.js`.
2. В `static/index.html` подключи `i18n.js` **первым** из локальных скриптов (до `poker_dice.js`), с тем же `?v=__ASSET_VERSION__`.
3. В `smoke_test.py` замени файл в проверках, читающих словарь.

**Проверка**: `node --check static/i18n.js static/common.js`; `./run_tests.sh` → exit 0; `node tools/check_globals.js` → `OK`.

### Шаг 2. Тесты-«отпечатки» для `updateUI`

Готовых JS-тестов на `updateUI` нет. Создай `test_updateui.js` (образец — `test_session_client.js`: чтение файла, `vm`, заглушки). Подготовь заглушки DOM (`$`, `document.getElementById` через `Proxy`, возвращающий объекты с `innerHTML`, `style`, `classList`, `textContent`) и вызови `updateUI()` для 4–5 состояний (расстановка, мой ход, ход соперника, игра окончена с победой, игра окончена с поражением). Сохрани как «отпечаток» итоговые значения `innerHTML`/`textContent` ключевых элементов (на старом коде). Если построить такие заглушки слишком трудоёмко (больше 150 строк) — STOP-условие ниже.

**Проверка**: `node test_updateui.js` → exit 0 на **старом** коде. Добавь вызов в `run_tests.sh`.

### Шаг 3. Нарезать `updateUI`

Выделяй по одному блоку в функции `_sbUi<Имя>(s, ...)`, не меняя порядка побочных эффектов. После каждого выноса: `node test_updateui.js`, `./run_tests.sh`.
Итоговая `updateUI` — не длиннее 40 строк.

**Проверка**: `node test_updateui.js` → exit 0; в `updateUI` не больше 40 строк.

### Шаг 4. Ручная проверка

Пройди партию «Морской бой» в браузере (см. план 008, шаг 4). В консоли нет ошибок.

## Критерии готовности

- [ ] `./run_tests.sh` → exit 0 (включая `test_updateui.js`)
- [ ] `wc -l static/common.js` ≤ 1900
- [ ] Самая длинная функция в `static/*.js` не больше 110 строк (проверь скриптом: считай строки от `function` до следующей `function` на нулевом отступе)
- [ ] Строка плана в `plans/README.md` обновлена

## STOP

- Заглушки DOM для `test_updateui.js` получаются слишком большими (>150 строк) или хрупкими: сообщи, предложи вместо этого ручной сценарий.
- Выделение блока требует изменить порядок вызовов `showIncomingMessages`, `renderBoard`, звуков или вибрации.

## Заметки по сопровождению

Ревьюер: ищи любые новые вызовы `renderBoard`/`updateUI` — правило «экран меняется один раз» нарушать нельзя.
