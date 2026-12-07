# План 007: Одна общая функция «Сдаться» в клиенте

> **Инструкция исполнителю**: Выполняй шаги по порядку. После каждого шага — проверка. При условии из «STOP» остановись. В конце обнови строку в `plans/README.md`.
>
> **Проверка дрейфа**: `git diff --stat 2e9e047..HEAD -- static/checkers.js static/backgammon.js static/poker_dice.js static/durak.js static/filler.js static/common.js`

## Статус

- **Приоритет**: P3
- **Объём**: S
- **Риск**: LOW
- **Зависит от**: 001
- **Категория**: tech-debt
- **Составлен на**: коммите `2e9e047`, 2026-12-07

## Зачем

В клиенте пять игр. В каждой есть почти одинаковая функция «Сдаться». Исправление текста диалога или порядка действий нужно делать пять раз. Для броска «кто первый» такая общая функция уже есть (`doFirstRoll`/`doRerollFirst` в `static/common.js:1875`) — делаем так же.

## Текущее состояние

`static/checkers.js:524`:

```js
function ckSurrender(){
 const msg = {ru:'Сдаться? Игра будет завершена.',uk:'Здатися? Гра буде завершена.',en:'Surrender? The game will end.'}[lang];
 confirmDialog(t('surrender')||'Surrender?', msg, () => {
 stopGamePoll('checkers');
 const code = ckCode;
 ckCode = null; ckState = null;
 $('ckArea').style.display='none';
 localStorage.removeItem('ck_game');
 api('/api/checkers_surrender',{uid:getUid(),code}).then(()=>showMainMenu());
 });
}
```

`static/backgammon.js:821` (`bgSurrender`) — то же, но: `stopGamePoll('backgammon')`, `bgCode`/`bgState`, `$('bgArea')`, `localStorage 'bg_game'`, `/api/bg_surrender`.
Остальные игры: `pdSurrender` (`static/poker_dice.js:853`), `dkSurrender` (`static/durak.js:388`), `fillerSurrender` (`static/filler.js:126`) — **прочитай их сам**: они могут отличаться (например, у Дурака есть проверка ревизии и отмена ожидания). Если функция отличается больше, чем префиксами, оставь её как есть и запиши причину в сообщении коммита.

Порядок загрузки скриптов в `static/index.html`: `poker_dice.js`, `checkers.js`, `backgammon.js`, `durak.js`, `filler.js`, затем `common.js` (все с `defer`). Функции вызываются позже, при клике, поэтому общая функция в `common.js` будет видна из файлов игр. Глобальные переменные (`ckCode` и т.д.) объявлены через `let` на верхнем уровне скриптов — они **не** являются свойствами `window`, поэтому в общую функцию их нужно передавать геттерами/сеттерами или колбэками, а не по имени.

## Команды

| Что | Команда | Ожидание |
|---|---|---|
| Все тесты | `./run_tests.sh` | exit 0 |
| Синтаксис JS | `for f in static/*.js; do node --check $f || echo BAD $f; done` | нет строк `BAD` |

## Границы

**В работе**: `static/common.js` (добавить функцию), `static/checkers.js`, `static/backgammon.js`, `static/poker_dice.js`, `static/durak.js`, `static/filler.js`.
**Нельзя**: менять тексты диалога (ru/uk/en), менять серверные адреса, менять оформление (`AGENTS.md`: оформление трогать нельзя без поручения владельца), менять правило обновления экрана (экран перерисовывается один раз и только при смене состояния).

## Шаги

### Шаг 1. Общая функция

В `static/common.js` рядом с `doFirstRoll` добавь:

```js
function confirmSurrender({pollKey, endpoint, areaId, storageKey, getCode, clearState}){
 const msg = {ru:'Сдаться? Игра будет завершена.',uk:'Здатися? Гра буде завершена.',en:'Surrender? The game will end.'}[lang];
 confirmDialog(t('surrender')||'Surrender?', msg, () => {
 stopGamePoll(pollKey);
 const code = getCode();
 clearState();
 $(areaId).style.display='none';
 localStorage.removeItem(storageKey);
 api(endpoint,{uid:getUid(),code}).then(()=>showMainMenu());
 });
}
```

**Проверка**: `node --check static/common.js` → exit 0.

### Шаг 2. Перевести Шашки и Нарды

Пример:

```js
function ckSurrender(){
 confirmSurrender({pollKey:'checkers', endpoint:'/api/checkers_surrender', areaId:'ckArea',
  storageKey:'ck_game', getCode:()=>ckCode, clearState:()=>{ckCode=null;ckState=null;}});
}
```

**Проверка**: `./run_tests.sh` → exit 0. Затем открой приложение (`SKIP_TELEGRAM_AUTH=1 ALLOW_BROWSER_AUTH=1 BOT_TOKEN=123:test .venv39/bin/python main.py`, порт возьми из `config.py`), начни партию против бота в Шашках и нажми «Сдаться» — должно вернуть в меню. Если запустить нельзя — отметь это в отчёте.

### Шаг 3. Остальные игры

Для Покера, Дурака и Филлера — только если функция совпадает по форме. Иначе пропусти и объясни.

**Проверка**: `./run_tests.sh` → exit 0; `for f in static/*.js; do node --check $f || echo BAD $f; done` — без `BAD`.

## План тестов

Добавь в `smoke_test.py` по образцу соседних проверок (`check(условие, "описание")`): `'function confirmSurrender' in common_js` и что каждая переведённая игра вызывает `confirmSurrender(`.

## Критерии готовности

- [ ] `./run_tests.sh` → exit 0
- [ ] `grep -c "Сдаться? Игра будет завершена" static/*.js` → в сумме не больше 2 (общая функция + возможно Дурак)
- [ ] Строка плана в `plans/README.md` обновлена

## STOP

- Функция сдачи в игре делает что-то дополнительное, что не укладывается в параметры.
- `smoke_test.py` проверяет текст старых функций строкой, и обновление проверки меняет её смысл.

## Заметки по сопровождению

Ревьюер: проверь вручную сдачу в каждой переведённой игре — автотестов на JS-кнопки нет.
