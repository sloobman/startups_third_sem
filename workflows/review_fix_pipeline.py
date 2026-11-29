"""Adversarial 3-round, 4-fresh-auditor review-and-fix workflow for HoldIt coursework."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(WORKSPACES[0]) if WORKSPACES else Path.cwd()
REVIEWS_DIR = ROOT / "docs" / "reviews"
COURSEWORK_PATH = ROOT / "docs" / "coursework" / "coursework_master.md"

AUDITOR_SCHEMA = {
    "type": "object",
    "properties": {
        "auditor": {"type": "string"},
        "previous_items_status": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "resolved": {"type": "boolean"},
                    "evidence": {"type": "string"},
                },
                "required": ["id", "resolved", "evidence"],
            },
        },
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "severity": {"type": "string", "enum": ["critical", "major", "minor"]},
                    "location": {"type": "string"},
                    "issue": {"type": "string"},
                    "required_fix": {"type": "string"},
                },
                "required": ["id", "severity", "location", "issue", "required_fix"],
            },
        },
    },
    "required": ["auditor", "previous_items_status", "findings"],
}

FIX_REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "files_modified": {"type": "array", "items": {"type": "string"}},
        "verification_result": {"type": "string"},
    },
    "required": ["summary", "files_modified", "verification_result"],
}


def build_auditor_prompts(round_idx: int, prev_checklist_text: str) -> list[tuple[str, str]]:
    prev_block = (
        f"\n\nЧЕК-ЛИСТ ПРОШЛОГО РАУНДА (обязательно проверь закрытие каждого пункта и заполни previous_items_status):\n{prev_checklist_text}"
        if prev_checklist_text
        else "\n\nЭто первый раунд аудита: previous_items_status оставь пустым массивом []."
    )

    common_rules = (
        "Ты — строгий независимый проверяющий преподаватель РТУ МИРЭА, который проверяет курсовой проект «HoldIt» "
        "по дисциплине «Стартап в информационных технологиях» (автор Михлеев А. Д.). "
        "Твоя цель — найти ВСЕ реальные недочёты, неточности, несоответствия коду/фактам и пробелы, не поддакивать и не сглаживать углы. "
        "Проверяй только по реальным файлам в репозитории (используй read_file / run_command для сверки)."
        + prev_block
    )

    return [
        (
            "Auditor-Product-QA",
            common_rules
            + "\n\nТВОЯ ЗОНА АУДИТА — ПРОДУКТ, КОД, API И ТЕСТЫ:\n"
            "1. Прочитай docs/coursework/coursework_master.md (главы 2–3 и Приложение Б), а также реальные файлы "
            "index.html, styles.css, script.js, app/*, extension/*, api/*, tests/*, docs/testing/*.\n"
            "2. Сверь КАЖДУЮ цифру, имя файла, номер строки в листингах 3.1 и 3.2, брейкпоинты CSS, эндпоинты API и тестовые кейсы в тексте с фактическим кодом.\n"
            "3. Запусти `python3 -m unittest discover -s tests -p \"test_*.py\" -v` и проверь, что тесты реально проходят и соответствуют таблице 3.1 и api_protocol.json.\n"
            "4. Проверь, нет ли в тексте неподтверждённых обещаний или несоответствий между описанием клиппера/библиотеки и кодом.",
        ),
        (
            "Auditor-Business-Finance",
            common_rules
            + "\n\nТВОЯ ЗОНА АУДИТА — РЫНОК, КОНКУРЕНТЫ, TAM/SAM/SOM И ФИНМОДЕЛЬ:\n"
            "1. Прочитай docs/coursework/coursework_master.md (глава 1 и заключение), finance/generate_model.py, finance/model_summary.json и проверь листы finance/holdit_financial_model.xlsx.\n"
            "2. Проверь актуальность конкурентов (Pocket закрылся 08.07.2025, Omnivore закрылся в 2024; активные аналоги — Instapaper, Raindrop.io, Readwise Reader, Wallabag) и точность тарифов.\n"
            "3. Пересчитай вручную ключевые формулы (1.1)–(1.4), маржинальный доход (209.09), точку безубыточности, итоги таблицы 1.3, TAM/SAM/SOM и проверь, нет ли расхождений между текстом и model_summary.json.\n"
            "4. Запусти `python3 -m unittest discover -s tests -p \"test_finance*.py\" -v`. Проверь, честно ли описаны ограничения и допущения (опрос ЦА, отток, затраты на бесплатных пользователей).",
        ),
        (
            "Auditor-Architecture-Method",
            common_rules
            + "\n\nТВОЯ ЗОНА АУДИТА — МЕТОДИЧКА 2026, ТРЕБОВАНИЯ, СХЕМЫ И РОЛИ КОМАНДЫ:\n"
            "1. Прочитай .agents/skills/mirea-gdocs-normocontrol/references/coursework-structure-checklist.md и docs/coursework/coursework_master.md.\n"
            "2. Проверь наличие и содержательность всех обязательных разделов, индивидуального вклада Михлеева А. Д. и ролей команды (Волков, Дербенев, Муртазин).\n"
            "3. Проверь существование и содержание диаграмм docs/diagrams/*.dot / *.png и скриншотов docs/testing/screenshots/*.png, их соответствие рисункам 2.1–2.3 и 3.1–3.4.\n"
            "4. Проверь полноту матрицы трассируемости (docs/testing/traceability_matrix.md), реестра дефектов (docs/testing/defect_register.md) и плана регресса (docs/testing/regression_plan.md).",
        ),
        (
            "Auditor-Normocontrol-AntiAI",
            common_rules
            + "\n\nТВОЯ ЗОНА АУДИТА — НОРМОКОНТРОЛЬ РТУ МИРЭА И АНТИ-ИИ ПРОЗА:\n"
            "1. Прочитай .agents/skills/mirea-gdocs-normocontrol/SKILL.md, .agents/skills/anti-ai-coursework-ru/SKILL.md и .agents/skills/anti-ai-coursework-ru/references/russian-ai-tells.md.\n"
            "2. Прочитай целиком docs/coursework/coursework_master.md и проверь строго по чек-листу:\n"
            "   - русские кавычки «...», отсутствие англицизмов в скобках без нужды, корректные тире/дефисы;\n"
            "   - числа 1–9 без единиц измерения словами (исключая ID, номера таблиц/рисунков/формул/разделов/пунктов);\n"
            "   - отсутствие голых символов +, -, =, >, <, %, № без цифр в прозе;\n"
            "   - наличие явной ссылки в тексте на КАЖДУЮ таблицу, рисунок, формулу, листинг и источник [1]–[12];\n"
            "   - проверка на ИИ-клише, шаблонные зачины подряд, однообразную длину предложений и канцелярит.",
        ),
    ]


def format_report_md(round_idx: int, results: list[dict]) -> tuple[str, int, int, int]:
    crit = maj = mino = 0
    lines = [f"# Отчёт независимого аудита — Раунд {round_idx}", ""]
    for res in results:
        lines.append(f"## {res['auditor']}")
        if res["previous_items_status"]:
            lines.append("### Проверка прошлых замечаний")
            for item in res["previous_items_status"]:
                mark = "CLOSED" if item["resolved"] else "OPEN"
                lines.append(f"- `{item['id']}` [{mark}]: {item['evidence']}")
            lines.append("")
        lines.append("### Выявленные замечания")
        if not res["findings"]:
            lines.append("- Замечаний нет.")
        for f in res["findings"]:
            sev = f["severity"]
            if sev == "critical":
                crit += 1
            elif sev == "major":
                maj += 1
            else:
                mino += 1
            lines.append(
                f"- **[{sev.upper()}] `{f['id']}` ({f['location']}):** {f['issue']} → *Исправить:* {f['required_fix']}"
            )
        lines.append("")
    lines.insert(2, f"**Итого:** critical={crit}, major={maj}, minor={mino}\n")
    return "\n".join(lines), crit, maj, mino


def main_sync_placeholder():
    pass


REVIEWS_DIR.mkdir(parents=True, exist_ok=True)
prev_checklist = ""

for round_idx in range(1, 4):
    phase(f"Round {round_idx}: Independent Audit (4 fresh auditors)")
    prompts = build_auditor_prompts(round_idx, prev_checklist)
    audit_results = await parallel(
        prompts,
        lambda pair: agent(pair[1], schema=AUDITOR_SCHEMA, role=f"R{round_idx} {pair[0]}"),
    )

    report_md, crit, maj, mino = format_report_md(round_idx, audit_results)
    (REVIEWS_DIR / f"round_{round_idx}_report.json").write_text(
        json.dumps(audit_results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (REVIEWS_DIR / f"round_{round_idx}_report.md").write_text(report_md, encoding="utf-8")
    log(f"Round {round_idx} audit finished: critical={crit}, major={maj}, minor={mino}")

    if crit == 0 and maj == 0:
        log(f"Stopping early at Round {round_idx}: zero critical and zero major remarks.")
        break

    phase(f"Round {round_idx}: Targeted Fixes")
    fix_input = report_md

    # Step A+B: parallel technical & finance/diagram fixes (non-overlapping files)
    tech_and_fin = await parallel(
        [
            (
                "Fixer-Code-Tests",
                f"Ты исправляешь ТОЛЬКО технические файлы (index.html, styles.css, script.js, app/*, extension/*, api/*, tests/*, docs/testing/*). "
                f"НЕ трогай docs/coursework/coursework_master.md и finance/*.\n"
                f"Изучи замечания аудита ниже, исправь все технические недочёты, если они есть, и обязательно запусти "
                f"`python3 -m unittest discover -s tests -p \"test_*.py\" -v`.\n\n{fix_input}",
            ),
            (
                "Fixer-Finance-Diagrams",
                f"Ты исправляешь ТОЛЬКО файлы finance/* и docs/diagrams/* (при наличии замечаний по финмодели или диаграммам). "
                f"НЕ трогай docs/coursework/coursework_master.md и код приложения.\n"
                f"Если нужны правки в модели или диаграммах, внеси их, перегенерируй `python3 finance/generate_model.py` и/или `dot -Tpng -Gdpi=150 ...` "
                f"и проверь `python3 -m unittest discover -s tests -p \"test_finance*.py\" -v`.\n\n{fix_input}",
            ),
        ],
        lambda item: agent(item[1], schema=FIX_REPORT_SCHEMA, role=f"R{round_idx} {item[0]}"),
    )

    # Step C: sequential prose & coursework master fix (avoids write conflicts)
    prose_fix = await agent(
        f"Ты редактируешь docs/coursework/coursework_master.md так, чтобы закрыть ВСЕ замечания аудита Раунда {round_idx} "
        f"(включая critical, major и по возможности minor).\n"
        f"Учитывай результаты технических фиксеров: {json.dumps(tech_and_fin, ensure_ascii=False)}\n"
        f"Перед правкой сверь фактические номера строк листингов в script.js и api/server.py, цифры в finance/model_summary.json, "
        f"правила .agents/skills/mirea-gdocs-normocontrol/SKILL.md и .agents/skills/anti-ai-coursework-ru/SKILL.md.\n\n{fix_input}",
        schema=FIX_REPORT_SCHEMA,
        role=f"R{round_idx} Fixer-Coursework",
    )
    (REVIEWS_DIR / f"round_{round_idx}_fixes.json").write_text(
        json.dumps({"tech_and_fin": tech_and_fin, "prose_fix": prose_fix}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    log(f"Round {round_idx} fixes applied: {prose_fix['summary']}")
    prev_checklist = report_md
