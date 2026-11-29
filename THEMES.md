# Темы оформления

Приложение поддерживает три темы: `ocean`, `forest` и `classic`. Их токены заданы селекторами `:root.palette-ocean`, `:root.palette-forest` и `:root.palette-classic` в `static/style.css`; переключение и сохранение выбора `sb_theme` выполняются в `static/common.js`.

| Тема | Фон страницы (`--bg-dark`) | Фон доски (`--bg-board`) | Акцент (`--accent-primary`) |
|---|---|---|---|
| Ocean | `#0f1f30` | `#162e48` | `#4a7fa0` |
| Forest | `#0d1117` | `#1a3028` | `#6daa6d` |
| Classic | `#1a1208` | `#2a1f10` | `#b58863` |

Игрок меняет тему в настройках Mini App. При добавлении темы обновите список `validThemes` в `setTheme()` и добавьте соответствующий `:root.palette-*` блок в `static/style.css`. Палитры, наборы токенов и селекторы в этой таблице сверены с текущим кодом.
