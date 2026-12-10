#!/usr/bin/env python3
"""Build a MIREA-formatted gdocs mutate batch JSON from docs/coursework/coursework_master.md."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path("/home/astralinux.ru/amikhleev/projects/startups_third_sem")
MASTER_MD = ROOT / "docs" / "coursework" / "coursework_master.md"
OUT_JSON = Path(
    "/home/astralinux.ru/amikhleev/.gemini/antigravity/brain/616af24f-abb9-48b0-8127-7303bd5acfb0/scratch/gdocs_batch.json"
)

CENTER_H1 = {
    "СОДЕРЖАНИЕ",
    "ВВЕДЕНИЕ",
    "ЗАКЛЮЧЕНИЕ",
    "СПИСОК ИСПОЛЬЗОВАННЫХ ИСТОЧНИКОВ",
}


def clean_inline_md(text: str) -> str:
    """Strip markdown formatting and convert LaTeX math to clean plain/Unicode notation."""
    replacements = [
        (r"$R_t = P \cdot N_{p,t}$", "R_t = P · N_p,t"),
        (
            r"$E_t = F_{\text{и}} + F_{\text{с}} + M_t + R_t \cdot (k_{\text{э}} + k_{\text{н}}) + V_f \cdot N_{f,t} + V_p \cdot N_{p,t}$",
            "E_t = F_и + F_с + M_t + R_t · (k_э + k_н) + V_f · N_f,t + V_p · N_p,t",
        ),
        (r"$P_t = R_t - E_t$", "P_t = R_t − E_t"),
        (r"$m_u = P \cdot (1 - k_{\text{э}} - k_{\text{н}}) - V_p$", "m_u = P · (1 − k_э − k_н) − V_p"),
        (
            r"$N_{be} = \left\lceil \frac{F_{\text{и}} + F_{\text{с}} + \bar{M} + V_f \cdot \bar{N}_f}{m_u} \right\rceil$",
            "N_be = ⌈ (F_и + F_с + M̄ + V_f · N̄_f) / m_u ⌉",
        ),
        (r"$c_2 = 0,3\text{ \%/мес.}$", "c_2 = 0,3 %/мес."),
        (r"$\bar{M}$", "M̄"),
        (r"$\bar{N}_f$", "N̄_f"),
        (r"$F_{\text{и}}$", "F_и"),
        (r"$F_{\text{с}}$", "F_с"),
        (r"$k_{\text{э}}$", "k_э"),
        (r"$k_{\text{н}}$", "k_н"),
        (r"$N_{p,t}$", "N_p,t"),
        (r"$N_{f,t}$", "N_f,t"),
        (r"$N_{be}$", "N_be"),
    ]
    for old, new in replacements:
        text = text.replace(old, new)

    text = re.sub(
        r"\$([^$]+)\$",
        lambda m: m.group(1).replace(r"\text{", "").replace("}", "").replace("{", ""),
        text,
    )
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "")
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", text)
    text = text.replace(r"\_", "_")
    text = text.replace(r"\|", "|")
    return text.strip()


def split_md_table_row(row_str: str) -> list[str]:
    """Split a Markdown table row without breaking on escaped pipes `\\|`."""
    placeholder = "__ESCAPED_PIPE__"
    safe = row_str.strip().strip("|").replace(r"\|", placeholder)
    return [clean_inline_md(c.strip().replace(placeholder, "|")) for c in safe.split("|")]


def calc_col_widths(num_cols: int, header: list[str]) -> list[int]:
    """Return column widths summing to 496 pt tailored to known tables."""
    h0 = header[0].strip() if header else ""
    if num_cols == 3 and h0 == "":
        return [24, 430, 42]
    if num_cols == 6 and h0 == "Критерий":
        return [86, 80, 80, 84, 83, 83]
    if num_cols == 6 and h0 == "Период":
        return [90, 68, 84, 84, 84, 86]
    if num_cols == 4 and h0 == "Вопрос анкеты":
        return [110, 210, 90, 86]
    if num_cols == 4 and h0 == "Параметр":
        return [130, 84, 84, 198]
    if num_cols == 8 and h0 == "Месяц":
        return [54, 68, 60, 56, 54, 68, 68, 68]
    if num_cols == 5 and h0 == "ID" and "Роль" in (header[1] if len(header) > 1 else ""):
        return [46, 98, 108, 66, 178]
    if num_cols == 4 and h0 == "ID":
        return [52, 106, 68, 270]
    if num_cols == 5 and h0 == "Тест":
        return [56, 56, 126, 128, 130]
    if num_cols == 5 and h0 == "ID":
        return [52, 114, 122, 146, 62]
    if num_cols == 3 and h0 == "Проверяемый результат":
        return [190, 76, 230]
    if num_cols == 4 and h0 == "Набор":
        return [46, 150, 150, 150]
    base = 496 // num_cols
    widths = [base] * num_cols
    widths[-1] += 496 - sum(widths)
    return widths


def build_title_and_assignment_ops() -> list[dict]:
    """Build Title Page (page 1) and Assignment Sheet (page 2) with full advisor/date/signature fields."""
    def p(text: str, *, align="CENTER", bold=False, font_size=14, space_above=0, space_below=0, line_spacing=115, page_break_before=False) -> dict:
        op: dict = {
            "op": "append",
            "text": text,
            "font_family": "Times New Roman",
            "font_size": font_size,
            "bold": bold,
            "text_color": "#000000",
            "alignment": align,
            "indent_first_line": 0,
            "space_above": space_above,
            "space_below": space_below,
            "line_spacing": line_spacing,
        }
        if page_break_before:
            op["page_break_before"] = True
        return op

    return [
        p("МИНОБРНАУКИ РОССИИ", bold=False, space_above=0),
        p("Федеральное государственное бюджетное образовательное учреждение высшего образования", font_size=12),
        p("«МИРЭА — Российский технологический университет»", bold=True, font_size=14),
        p("РТУ МИРЭА", bold=True, font_size=14, space_below=4),
        p("Институт радиоэлектроники и индустриального программирования", font_size=12),
        p("Кафедра индустриального программирования", font_size=12, space_below=12),
        p("КУРСОВОЙ ПРОЕКТ", bold=True, font_size=16, space_above=6, space_below=4),
        p("по дисциплине «Стартап в информационных технологиях»", font_size=14, space_below=6),
        p(
            "Тема курсового проекта: Разработка цифрового сервиса HoldIt — инструмента сохранения веб-страниц для чтения",
            bold=True,
            font_size=14,
            space_below=6,
        ),
        p("Направление подготовки: 09.03.02 «Информационные системы и технологии»", font_size=14, space_below=14),
        {
            "op": "insert-table",
            "table_data": [
                ["Обучающийся", "Михлеев Александр Дмитриевич,\nЭФБО-01-23 (клиентская часть)", "______________"],
                ["", "(Ф.И.О., учебная группа)", "(подпись студента)"],
                ["Руководитель курсового проекта", "Адышкин Сергей Сергеевич,\nстарший преподаватель", "______________"],
                ["", "(Ф.И.О., должность, звание, учёная степень)", "(подпись руководителя)"],
                ["Курсовой проект представлен к защите", "«29» ноября 2026\u00a0г.", ""],
                ["Допущен к защите", "«___» ___________ 2026\u00a0г.", ""],
            ],
            "table_header_bold": False,
            "table_header_bg_color": "#ffffff",
            "table_header_text_color": "#000000",
            "table_font_family": "Times New Roman",
            "table_font_size": 12,
            "table_cell_alignments": [["START", "CENTER", "CENTER"] for _ in range(6)],
            "table_col_widths": [166, 210, 120],
            "table_border_color": "#ffffff",
            "table_border_width": 0,
        },
        {
            "op": "insert-table",
            "table_data": [
                ["Получена оценка:", ""],
                ["Подпись преподавателя:", ""],
                ["Комментарий по работе:", ""],
            ],
            "table_header_bold": False,
            "table_header_bg_color": "#ffffff",
            "table_header_text_color": "#000000",
            "table_font_family": "Times New Roman",
            "table_font_size": 12,
            "table_cell_alignments": [["START", "START"], ["START", "START"], ["START", "START"]],
            "table_col_widths": [180, 316],
            "table_border_color": "#000000",
            "table_border_width": 0.5,
        },
        p("Москва, 2026", space_above=14),
        # Page 2: Assignment Sheet (page_break_before on first paragraph instead of empty page-break)
        p("МИНОБРНАУКИ РОССИИ", font_size=12, page_break_before=True),
        p("Федеральное государственное бюджетное образовательное учреждение высшего образования", font_size=11),
        p("«МИРЭА — Российский технологический университет» (РТУ МИРЭА)", bold=True, font_size=12),
        p("Институт радиоэлектроники и индустриального программирования", font_size=11),
        p("Кафедра индустриального программирования", font_size=11, space_below=4),
        {
            "op": "insert-table",
            "table_data": [
                ["", "УТВЕРЖДАЮ", ""],
                ["", "Заведующий кафедрой индустриального программирования", ""],
                ["", "______________", "А.\u00a0В.\u00a0Юдин"],
                ["", "(подпись)", "(Ф.И.О.)"],
            ],
            "table_header_bold": False,
            "table_header_bg_color": "#ffffff",
            "table_header_text_color": "#000000",
            "table_font_family": "Times New Roman",
            "table_font_size": 11,
            "table_cell_alignments": [["CENTER", "CENTER", "CENTER"] for _ in range(4)],
            "table_col_widths": [180, 206, 110],
            "table_border_color": "#ffffff",
            "table_border_width": 0,
        },
        p("ЗАДАНИЕ НА КУРСОВОЙ ПРОЕКТ", bold=True, font_size=14, space_above=4, space_below=4),
        p(
            "1. Тема проекта (по приказу): Разработка цифрового сервиса HoldIt — инструмента сохранения веб-страниц для чтения.",
            align="JUSTIFIED",
            font_size=11.5,
            line_spacing=115,
            space_below=2,
        ),
        p(
            "2. Индивидуальное направление разработки обучающегося Михлеева Александра Дмитриевича: клиентская часть сервиса (веб-витрина, веб-библиотека с очисткой HTML, сервис-воркером офлайн-доступа, IndexedDB и авторизацией, расширение-клиппер Manifest V3 и локальный стенд REST API).",
            align="JUSTIFIED",
            font_size=11.5,
            line_spacing=115,
            space_below=2,
        ),
        p(
            "3. Согласованный состав команды №\u00a07: Д.\u00a0А.\u00a0Волков (руководитель продукта и экономика), Л.\u00a0В.\u00a0Дербенев (сервер и БД), Р.\u00a0Л.\u00a0Муртазин (AI и NLP), А.\u00a0Д.\u00a0Михлеев (клиентская часть и клиппер, группа ЭФБО-01-23). Расширенный состав из четырёх участников (при базовом ориентире до трёх обучающихся в п. 1.3 методических указаний [12]) согласовывается с руководителем.",
            align="JUSTIFIED",
            font_size=11.5,
            line_spacing=115,
            space_below=2,
        ),
        p(
            "4. Исходные данные: материалы практических занятий и аналитические отчёты команды [1]; результаты опроса 32\u00a0респондентов; открытые тарифные спецификации облачных и платёжных провайдеров РФ; требования нормоконтроля РТУ МИРЭА [12].",
            align="JUSTIFIED",
            font_size=11.5,
            line_spacing=115,
            space_below=2,
        ),
        p(
            "5. Перечень подлежащих разработке вопросов: анализ предметной области и действующих аналогов на ноябрь 2026\u00a0года; расчёт ёмкости рынка и 36-месячная финансовая модель в Excel; формирование требований; проектирование архитектуры, данных и экранов; реализация веб-витрины, веб-библиотеки (IndexedDB, сервис-воркер, авторизация), клиппера Manifest V3 и стенда API; нагрузочные, модульные и сквозные браузерные испытания.",
            align="JUSTIFIED",
            font_size=11.5,
            line_spacing=115,
            space_below=2,
        ),
        p(
            "6. Ожидаемые результаты: пояснительная записка, файл finance/holdit_financial_model.xlsx, диаграммы, исходный код клиентских модулей и стенда API, тесты в tests/, протоколы и реестр дефектов в docs/testing/.",
            align="JUSTIFIED",
            font_size=11.5,
            line_spacing=115,
            space_below=4,
        ),
        p("Срок представления к защите курсового проекта: до «29» ноября 2026\u00a0г.", align="START", font_size=11.5, space_below=4),
        {
            "op": "insert-table",
            "table_data": [
                ["Задание выдал", "______________", "Адышкин Сергей Сергеевич, ст. преп.", "«29» ноября 2026\u00a0г."],
                ["Задание получил", "______________", "Михлеев Александр Дмитриевич, ЭФБО-01-23", "«29» ноября 2026\u00a0г."],
            ],
            "table_header_bold": False,
            "table_header_bg_color": "#ffffff",
            "table_header_text_color": "#000000",
            "table_font_family": "Times New Roman",
            "table_font_size": 11,
            "table_cell_alignments": [["START", "CENTER", "CENTER", "END"], ["START", "CENTER", "CENTER", "END"]],
            "table_col_widths": [98, 86, 174, 138],
            "table_border_color": "#ffffff",
            "table_border_width": 0,
        },
    ]


def main() -> None:
    raw = MASTER_MD.read_text(encoding="utf-8")
    raw = re.sub(r"^<!--.*?-->\s*", "", raw, flags=re.DOTALL)
    lines = raw.splitlines()

    ops: list[dict] = [
        {
            "op": "raw",
            "raw_request": {
                "updateDocumentStyle": {
                    "documentStyle": {
                        "pageSize": {
                            "width": {"magnitude": 595.28, "unit": "PT"},
                            "height": {"magnitude": 841.89, "unit": "PT"},
                        },
                        "marginTop": {"magnitude": 56.69, "unit": "PT"},
                        "marginBottom": {"magnitude": 56.69, "unit": "PT"},
                        "marginLeft": {"magnitude": 70.87, "unit": "PT"},
                        "marginRight": {"magnitude": 28.35, "unit": "PT"},
                        "useFirstPageHeaderFooter": True,
                    },
                    "fields": "pageSize,marginTop,marginBottom,marginLeft,marginRight,useFirstPageHeaderFooter",
                }
            },
        },
        {
            "op": "set-default-style",
            "font_family": "Times New Roman",
            "font_size": 14,
            "text_color": "#000000",
            "alignment": "JUSTIFIED",
            "line_spacing": 150,
            "space_above": 0,
            "space_below": 0,
        },
    ]

    ops.extend(build_title_and_assignment_ops())

    # Advance to "# СОДЕРЖАНИЕ"
    i = 0
    while i < len(lines) and not lines[i].strip().startswith("# СОДЕРЖАНИЕ"):
        i += 1

    # Emit СОДЕРЖАНИЕ as NORMAL_TEXT (18 pt, bold, CENTER) so Google Docs auto-TOC excludes it!
    ops.append(
        {
            "op": "append",
            "text": "СОДЕРЖАНИЕ",
            "font_family": "Times New Roman",
            "font_size": 18,
            "bold": True,
            "text_color": "#000000",
            "alignment": "CENTER",
            "indent_first_line": 0,
            "space_above": 0,
            "space_below": 12,
            "line_spacing": 150,
        }
    )
    ops.append(
        {
            "op": "append",
            "text": "__TOC_PLACEHOLDER__",
            "font_family": "Times New Roman",
            "font_size": 14,
            "text_color": "#000000",
            "alignment": "START",
            "indent_first_line": 0,
            "space_above": 0,
            "space_below": 0,
            "line_spacing": 150,
        }
    )

    # Skip static TOC lines until "# ВВЕДЕНИЕ"
    while i < len(lines) and not lines[i].strip().startswith("# ВВЕДЕНИЕ"):
        i += 1

    just_finished_table = False

    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()

        if not stripped or stripped == "---" or stripped.startswith("!["):
            i += 1
            continue

        if stripped.startswith("```"):
            i += 1
            code_lines = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i].rstrip("\r\n"))
                i += 1
            i += 1
            ops.append(
                {
                    "op": "insert-table",
                    "table_data": [["\n".join(code_lines)]],
                    "table_header_bold": False,
                    "table_header_bg_color": "#ffffff",
                    "table_header_text_color": "#000000",
                    "table_font_family": "Courier New",
                    "table_font_size": 10,
                    "table_cell_alignments": [["START"]],
                    "table_col_widths": [496],
                    "table_border_color": "#000000",
                    "table_border_width": 0.5,
                }
            )
            just_finished_table = True
            continue

        if stripped.startswith("|") and i + 1 < len(lines) and lines[i + 1].strip().startswith("|"):
            table_rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                row_str = lines[i].strip()
                if re.match(r"^\|[\s:\-|]+\|$", row_str):
                    i += 1
                    continue
                table_rows.append(split_md_table_row(row_str))
                i += 1

            if not table_rows:
                continue

            num_cols = len(table_rows[0])
            is_formula = num_cols == 3 and table_rows[0][0] == ""
            col_widths = calc_col_widths(num_cols, table_rows[0])

            if is_formula:
                ops.append(
                    {
                        "op": "insert-table",
                        "table_data": table_rows,
                        "table_header_bold": False,
                        "table_header_bg_color": "#ffffff",
                        "table_header_text_color": "#000000",
                        "table_font_family": "Times New Roman",
                        "table_font_size": 14,
                        "table_cell_alignments": [["CENTER", "CENTER", "END"] for _ in table_rows],
                        "table_col_widths": col_widths,
                        "table_border_color": "#ffffff",
                        "table_border_width": 0,
                    }
                )
            else:
                alignments = [["CENTER"] * num_cols] + [["START"] * num_cols for _ in table_rows[1:]]
                ops.append(
                    {
                        "op": "insert-table",
                        "table_data": table_rows,
                        "table_header_bold": True,
                        "table_header_bg_color": "#ffffff",
                        "table_header_text_color": "#000000",
                        "table_font_family": "Times New Roman",
                        "table_font_size": 12,
                        "table_cell_alignments": alignments,
                        "table_col_widths": col_widths,
                        "table_border_color": "#000000",
                        "table_border_width": 0.5,
                    }
                )
            just_finished_table = True
            continue

        if stripped.startswith("# "):
            title = clean_inline_md(stripped[2:].strip())
            if title.startswith("ПРИЛОЖЕНИЕ А "):
                title = "ПРИЛОЖЕНИЕ А\n" + title[len("ПРИЛОЖЕНИЕ А "):]
            elif title.startswith("ПРИЛОЖЕНИЕ Б "):
                title = "ПРИЛОЖЕНИЕ Б\n" + title[len("ПРИЛОЖЕНИЕ Б "):]
            elif title.startswith("ПРИЛОЖЕНИЕ В "):
                title = "ПРИЛОЖЕНИЕ В\n" + title[len("ПРИЛОЖЕНИЕ В "):]
            is_center = title in CENTER_H1 or title.startswith("ПРИЛОЖЕНИЕ ")
            ops.append(
                {
                    "op": "heading",
                    "text": title,
                    "level": "1",
                    "font_family": "Times New Roman",
                    "font_size": 18,
                    "bold": True,
                    "text_color": "#000000",
                    "alignment": "CENTER" if is_center else "JUSTIFIED",
                    "indent_first_line": 0 if is_center else 35.43,
                    "space_above": 0,
                    "space_below": 12,
                }
            )
            just_finished_table = False
            i += 1
            continue

        if stripped.startswith("## "):
            title = clean_inline_md(stripped[3:].strip())
            ops.append(
                {
                    "op": "heading",
                    "text": title,
                    "level": "2",
                    "font_family": "Times New Roman",
                    "font_size": 16,
                    "bold": True,
                    "text_color": "#000000",
                    "alignment": "JUSTIFIED",
                    "indent_first_line": 35.43,
                    "space_above": 24,
                    "space_below": 12,
                }
            )
            just_finished_table = False
            i += 1
            continue

        if stripped.startswith("*Таблица ") and stripped.endswith("*"):
            ops.append(
                {
                    "op": "append",
                    "text": clean_inline_md(stripped),
                    "font_family": "Times New Roman",
                    "font_size": 12,
                    "italic": True,
                    "bold": False,
                    "text_color": "#000000",
                    "alignment": "JUSTIFIED",
                    "indent_first_line": 0,
                    "space_above": 6,
                    "space_below": 0,
                    "line_spacing": 100,
                }
            )
            just_finished_table = False
            i += 1
            continue

        if stripped.startswith("*Листинг ") and stripped.endswith("*"):
            ops.append(
                {
                    "op": "append",
                    "text": clean_inline_md(stripped),
                    "font_family": "Times New Roman",
                    "font_size": 12,
                    "italic": True,
                    "bold": False,
                    "text_color": "#000000",
                    "alignment": "START",
                    "indent_first_line": 0,
                    "space_above": 6,
                    "space_below": 0,
                    "line_spacing": 100,
                }
            )
            just_finished_table = False
            i += 1
            continue

        if stripped.startswith("**Рисунок ") and stripped.endswith("**"):
            ops.append(
                {
                    "op": "append",
                    "text": clean_inline_md(stripped),
                    "font_family": "Times New Roman",
                    "font_size": 12,
                    "bold": True,
                    "italic": False,
                    "text_color": "#000000",
                    "alignment": "CENTER",
                    "indent_first_line": 0,
                    "space_above": 0,
                    "space_below": 6,
                    "line_spacing": 100,
                }
            )
            just_finished_table = False
            i += 1
            continue

        text = clean_inline_md(stripped)
        if not text:
            i += 1
            continue

        if text == "где":
            ops.append(
                {
                    "op": "append",
                    "text": text,
                    "font_family": "Times New Roman",
                    "font_size": 14,
                    "text_color": "#000000",
                    "alignment": "START",
                    "indent_first_line": 0,
                    "space_above": 6 if just_finished_table else 0,
                    "space_below": 0,
                    "line_spacing": 150,
                }
            )
        else:
            ops.append(
                {
                    "op": "append",
                    "text": text,
                    "font_family": "Times New Roman",
                    "font_size": 14,
                    "text_color": "#000000",
                    "alignment": "JUSTIFIED",
                    "indent_first_line": 35.43,
                    "space_above": 6 if just_finished_table else 0,
                    "space_below": 0,
                    "line_spacing": 150,
                }
            )
        just_finished_table = False
        i += 1

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(ops, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated {len(ops)} operations in {OUT_JSON}")


if __name__ == "__main__":
    main()
