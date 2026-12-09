# Рецепты `gdocs` для оформления по стандарту РТУ МИРЭА

Все примеры ниже рассчитаны на `gdocs` CLI и соответствуют параметрам из `Правила оформления письменных работ обучающихся`.

> **Важно про единицы измерения в Google Docs API:**
> - `1.25 см` = `35.43 pt`
> - `25 мм` = `70.87 pt`, `10 мм` = `28.35 pt`, `20 мм` = `56.69 pt`
> - `A4` = `595.28 × 841.89 pt`
> - Междустрочный интервал: `1.5` → `"line_spacing": 150`; одинарный → `"line_spacing": 100`.
> - Полезная ширина текста при полях 25 мм и 10 мм: `210 - 25 - 10 = 175 мм` ≈ `496 pt` (учитывайте при задании `table_col_widths`).

---

## 1. Создание постраничного документа

Курсовая работа всегда оформляется на листах А4 (не pageless):

```bash
gdocs mutate create --title "РПЗ КП Holdit" --pageless=false
```

---

## 2. Настройка полей страницы, формата А4 и базовых стилей (`raw` + `batch`)

Операция `raw` в `gdocs mutate batch` передаёт нативный запрос `updateDocumentStyle` Google Docs API (применяет формат А4 и поля 25/10/20/20 мм, а также включает раздельные колонтитулы первой страницы, чтобы скрыть номер на титульном листе; для скрытия номера ещё и на 2-й странице — листе задания — вставьте разрыв раздела на 2-й странице в Google Docs):

```json
[
  {
    "op": "raw",
    "raw_request": {
      "updateDocumentStyle": {
        "documentStyle": {
          "pageSize": {
            "width": {"magnitude": 595.28, "unit": "PT"},
            "height": {"magnitude": 841.89, "unit": "PT"}
          },
          "marginTop": {"magnitude": 56.69, "unit": "PT"},
          "marginBottom": {"magnitude": 56.69, "unit": "PT"},
          "marginLeft": {"magnitude": 70.87, "unit": "PT"},
          "marginRight": {"magnitude": 28.35, "unit": "PT"},
          "useFirstPageHeaderFooter": true
        },
        "fields": "pageSize,marginTop,marginBottom,marginLeft,marginRight,useFirstPageHeaderFooter"
      }
    }
  },
  {
    "op": "set-default-style",
    "font_family": "Times New Roman",
    "font_size": 14,
    "text_color": "#000000",
    "alignment": "JUSTIFIED",
    "line_spacing": 150,
    "space_above": 0,
    "space_below": 0
  }
]
```

> В `set-default-style` не задаётся `indent_first_line`, поэтому в каждом основном абзаце (`append` / `rich-text`) указывайте `"indent_first_line": 35.43`.

---

## 3. Настройка именованных стилей документа (если документ уже создан)

```bash
gdocs mutate format-named-styles DOC_ID --style-type NORMAL_TEXT --font-family "Times New Roman" --font-size 14 --text-color "#000000" --weight 400
gdocs mutate format-named-styles DOC_ID --style-type HEADING_1 --font-family "Times New Roman" --font-size 18 --text-color "#000000" --weight 700
gdocs mutate format-named-styles DOC_ID --style-type HEADING_2 --font-family "Times New Roman" --font-size 16 --text-color "#000000" --weight 700
gdocs mutate format-named-styles DOC_ID --style-type HEADING_3 --font-family "Times New Roman" --font-size 14 --text-color "#000000" --weight 700
```

После `format-named-styles` проверьте, что у заголовков выставлены выравнивание, абзацный отступ `1.25 см` и интервалы (`0/12 pt` для H1 и `24/12 pt` для H2/H3) — при вставке через `batch` их проще задавать явно на каждой операции `heading`.

---

## 4. Шаблон элементов раздела в `batch.json`

### Заголовок раздела (H1, с новой страницы)

> **Важно для Google Docs:** для многострочных нумерованных заголовков ставьте `"alignment": "START"` (а не `"JUSTIFIED"`), иначе Google Docs растягивает первую строку большими пробелами. Для служебных заголовков (`СОДЕРЖАНИЕ`, `ВВЕДЕНИЕ`, `ЗАКЛЮЧЕНИЕ`, `СПИСОК ИСПОЛЬЗОВАННЫХ ИСТОЧНИКОВ`, `ПРИЛОЖЕНИЕ ...`) используйте `"alignment": "CENTER"` и **без** `indent_first_line` (`0 см`). При желании исключить `СОДЕРЖАНИЕ` из автооглавления оформляйте его стилем `NORMAL_TEXT` (18 pt, полужирный, по центру).

```json
{"op": "page-break"},
{
  "op": "heading",
  "text": "1 АНАЛИЗ ПРЕДМЕТНОЙ ОБЛАСТИ И ОБОСНОВАНИЕ СТАРТАП-ПРОЕКТА",
  "level": "1",
  "font_family": "Times New Roman",
  "font_size": 18,
  "bold": true,
  "text_color": "#000000",
  "alignment": "START",
  "indent_first_line": 35.43,
  "space_above": 0,
  "space_below": 12
}
```

### Подраздел (H2) и пункт (H3)

```json
{
  "op": "heading",
  "text": "1.1 Анализ предметной области и постановка задачи",
  "level": "2",
  "font_family": "Times New Roman",
  "font_size": 16,
  "bold": true,
  "text_color": "#000000",
  "alignment": "START",
  "indent_first_line": 35.43,
  "space_above": 24,
  "space_below": 12
}
```

Для H3 используйте `"level": "3"`, `"font_size": 14`, `"alignment": "START"`, `"indent_first_line": 35.43`, `"space_above": 24`, `"space_below": 12`.

> **Пост-обработка через API (`raw`):**
> 1. Google Docs API запрещает удалять пустой абзац `\n` непосредственно перед таблицей, поэтому после `batch` уменьшайте такие `\n` перед каждой таблицей до `fontSize: 1 PT`, `lineSpacing: 100`, `spaceAbove/spaceBelow: 0`, `keepWithNext: true`, чтобы убрать визуальный разрыв между подписью и таблицей.
> 2. Для заголовков и подписей таблиц/листингов выставляйте `keepWithNext: true`, а для строк таблиц — `updateTableRowStyle` с `preventOverflow: true`.
> 3. На машинах под Linux без пакета Microsoft Core Fonts панель Google Docs может отображать `"Times New Roman"` как `Serif`, но в API и при экспорте в `.docx` сохраняется `"Times New Roman"`.

### Основной абзац

```json
{
  "op": "append",
  "text": "Текст абзаца объёмом три–пять предложений с отступом первой строки 1,25 см.",
  "font_family": "Times New Roman",
  "font_size": 14,
  "text_color": "#000000",
  "alignment": "JUSTIFIED",
  "indent_first_line": 35.43
}
```

### Перечисление по п. 2.7 (без лишних маркеров и без сброса нумерации)

Используйте `append` / `rich-text` с явным тире/буквой, красной строкой `1.25 см` и точкой с запятой:

```json
{
  "op": "append",
  "text": "– первый элемент перечисления без точки в конце;",
  "indent_first_line": 35.43
},
{
  "op": "append",
  "text": "– второй элемент перечисления со строчной буквы.",
  "indent_first_line": 35.43
}
```

### Таблица с подписью (строгий чёрно-белый стиль МИРЭА)

Суммарная ширина столбцов не должна превышать `496 pt` (ширина печатного поля А4 при полях 25 мм и 10 мм).

```json
{
  "op": "append",
  "text": "Таблица 1.1 – Сравнение существующих решений",
  "font_family": "Times New Roman",
  "font_size": 12,
  "italic": true,
  "bold": false,
  "text_color": "#000000",
  "alignment": "JUSTIFIED",
  "space_above": 6,
  "space_below": 0,
  "line_spacing": 100
},
{
  "op": "insert-table",
  "table_data": [
    ["Критерий", "Аналог А", "Аналог Б", "Предлагаемое решение"],
    ["Офлайн-доступ", "Платно", "Нет", "Локальное кэширование"]
  ],
  "table_header_bold": true,
  "table_header_bg_color": "#ffffff",
  "table_header_text_color": "#000000",
  "table_font_family": "Times New Roman",
  "table_font_size": 12,
  "table_cell_alignments": [
    ["CENTER", "CENTER", "CENTER", "CENTER"],
    ["START", "START", "START", "START"]
  ],
  "table_col_widths": [120, 125, 125, 126],
  "table_border_color": "#000000",
  "table_border_width": 0.5
},
{
  "op": "append",
  "text": "Анализ данных таблицы 1.1 показывает, что...",
  "font_family": "Times New Roman",
  "font_size": 14,
  "italic": false,
  "text_color": "#000000",
  "alignment": "JUSTIFIED",
  "indent_first_line": 35.43,
  "space_above": 6,
  "line_spacing": 150
}
```

### Рисунок с подписью

```json
{
  "op": "insert-image",
  "url": "https://...",
  "image_width": 440,
  "image_height": 260
},
{
  "op": "append",
  "text": "Рисунок 2.1 – Архитектура серверной части системы",
  "font_family": "Times New Roman",
  "font_size": 12,
  "bold": true,
  "italic": false,
  "text_color": "#000000",
  "alignment": "CENTER",
  "space_above": 0,
  "space_below": 6,
  "line_spacing": 100
}
```

(При загрузке локального файла используйте `gdocs mutate insert-image-from-file DOC_ID ./diagram.png --after "..."`, затем оформите подпись).

### Листинг кода (в рамке через таблицу 1×1)

```json
{
  "op": "append",
  "text": "Листинг 3.1 – Обработка сохранения страницы",
  "font_family": "Times New Roman",
  "font_size": 12,
  "italic": true,
  "bold": false,
  "text_color": "#000000",
  "alignment": "START",
  "space_above": 6,
  "space_below": 0,
  "line_spacing": 100
},
{
  "op": "insert-table",
  "table_data": [
    ["10  const saveBtn = document.querySelector('#save');\n20  saveBtn.addEventListener('click', handleSave);"]
  ],
  "table_header_bold": false,
  "table_header_bg_color": "#ffffff",
  "table_header_text_color": "#000000",
  "table_font_family": "Courier New",
  "table_font_size": 10,
  "table_cell_alignments": [["START"]],
  "table_col_widths": [496],
  "table_border_color": "#000000",
  "table_border_width": 0.5
}
```
