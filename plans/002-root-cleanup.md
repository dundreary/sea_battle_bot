# План 002: Убрать лишнее из корня проекта

> **Инструкция исполнителю**: Выполняй шаги по порядку, проверяй каждую команду. При срабатывании условия из «STOP» остановись и сообщи. Ничего не удаляй без явного указания в шаге. В конце обнови строку в `plans/README.md`.
>
> **Проверка дрейфа**: `git diff --stat 2e9e047..HEAD -- sim_bot.py IMPLEMENTATION_SUMMARY.md THEMES.md .gitignore`

## Статус

- **Приоритет**: P3
- **Объём**: S
- **Риск**: LOW
- **Зависит от**: 001 (нужна команда `./run_tests.sh`)
- **Категория**: tech-debt
- **Составлен на**: коммите `2e9e047`, 2026-12-07

## Зачем

В корне проекта лежат около 25 файлов `.py`, а между ними разные посторонние вещи: не подключённый скрипт, дублирующая заметка, дизайн-наброски. Это мешает ориентироваться и агенту, и человеку. План наводит порядок без изменения поведения.

## Текущее состояние

- `sim_bot.py` (в git) — ручной скрипт симуляции бота «Покер на костях». Его никто не импортирует (проверено `grep -E "(import|from) sim_bot"` по `*.py` и `tools/`). Он сам импортирует `from poker_dice import PokerDiceGame, _expert_best_keep_mc, _expert_best_category_v2, _remaining_categories, score_for_category`. Это может быть полезный инструмент владельца, поэтому его **переносим**, а не удаляем.
- `IMPLEMENTATION_SUMMARY.md` (в git, 7 строк) — заметки о темах оформления. Начинается с «Theme implementation notes». Рядом есть `THEMES.md` на ту же тему, и на него ссылается `README.md`.
- Файлы в корне **вне git** (`git status` показывает `??`): `durak-01-deck-options.html`, `durak-01-duel.html`, `durak-01-evolution.html`, `durak-02-layout.html`, `durak-03-duel-in-game.html`, `durak-redesign-preview.html` — дизайн-наброски владельца; каталоги `generated_images/`, `.agent_artifacts/`, `data/`, `.venv39/`; файл `AGENTS.md`.
- `tools/build_pd_table.py` — образец того, как в проекте оформляется вспомогательный скрипт (`import gzip` и т.д.). Посмотри, как он находит модули проекта, и повтори.
- `.gitignore` уже содержит `data/persist.json`, `.env`, `__pycache__/`.

## Команды

| Что | Команда | Ожидание |
|---|---|---|
| Все тесты | `./run_tests.sh` | exit 0 |

## Границы

**В работе**: `sim_bot.py` (перенос), `IMPLEMENTATION_SUMMARY.md` (возможное удаление), `.gitignore`, перенос шести `durak-*.html` в каталог `design-previews/`.

**Нельзя**: удалять любые `durak-*.html`, `generated_images/`, `.agent_artifacts/`, `data/`, `AGENTS.md`; менять код игр; добавлять эти файлы в git (`git add` не запускать).

## Шаги

### Шаг 1. Перенести `sim_bot.py`

1. `git mv sim_bot.py tools/sim_pd_bot.py`.
2. Добавь в начало файла вставку пути к корню проекта так же, как это сделано в `tools/build_pd_table.py` (если там вставки нет — используй `sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))`).

**Проверка**: `.venv39/bin/python -c "import ast,sys; ast.parse(open('tools/sim_pd_bot.py').read())"` → exit 0. Сам скрипт не запускай: он долго играет партии.

### Шаг 2. Решить судьбу `IMPLEMENTATION_SUMMARY.md`

Прочитай оба файла: `IMPLEMENTATION_SUMMARY.md` и `THEMES.md`. Если всё содержимое первого уже есть во втором, выполни `git rm IMPLEMENTATION_SUMMARY.md`. Если там есть факты, которых нет в `THEMES.md`, перенеси их в `THEMES.md` и потом удали файл.

**Проверка**: `grep -rn "IMPLEMENTATION_SUMMARY" --include='*.py' --include='*.md' --include='*.html' .` не находит ссылок (кроме `plans/`).

### Шаг 3. Убрать наброски из корня

`mkdir design-previews && mv durak-*.html design-previews/` (это файлы вне git, `git mv` не нужен). Сами файлы остаются у владельца. Проверь, что ни один код не ссылается на них: `grep -rn "durak-0\|durak-redesign" --include='*.py' --include='*.js' --include='*.html' static *.py` не находит ничего.

**Проверка**: `ls durak-*.html 2>&1` → `No such file`; `ls design-previews | wc -l` → `6`.

### Шаг 4. `.gitignore`

Добавь `design-previews/`, `generated_images/`, `.agent_artifacts/`, чтобы они больше не светились в `git status` как неотслеживаемые. (Строку `.venv39/` добавляет план 001.)

**Проверка**: `git status --short` не содержит `design-previews`, `generated_images`, `.agent_artifacts`.

### Шаг 5. Все тесты

**Проверка**: `./run_tests.sh; echo exit=$?` → `exit=0`.

## Критерии готовности

- [ ] В корне нет `sim_bot.py`, `IMPLEMENTATION_SUMMARY.md`, `durak-*.html`
- [ ] `tools/sim_pd_bot.py` существует и разбирается как Python
- [ ] `./run_tests.sh` → exit 0
- [ ] Строка плана в `plans/README.md` обновлена

## STOP

- В `IMPLEMENTATION_SUMMARY.md` есть уникальные решения, которые непонятно, куда переносить.
- Какой-либо код или тест ссылается на переносимый файл.

## Заметки по сопровождению

Если владелец хочет держать наброски дизайна в git, `design-previews/` можно убрать из `.gitignore` — это его решение.
