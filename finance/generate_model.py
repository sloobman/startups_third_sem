"""Generate HoldIt financial model (.xlsx) using pure Python OpenXML.

Builds a valid multi-sheet Excel workbook with live formulas and cached values:
- Assumptions (confirmed market prices vs author hypotheses, FX note)
- TAM_SAM_SOM (bottom-up and top-down market sizing linked to Monthly_PnL_12M)
- Competitors (active 2026 landscape, academic discounts, RF card limits)
- Monthly_PnL_12M (Free/Paid cohort accumulation, churn, seasonality, taxes, fees)
- Forecast_36M (three-year plan: AI module costs, stepped team support, payback and peak funding)
- Sensitivity (break-even N_be formula block + sensitivity by price, conversion, and churn)

Model timeline (matches the coursework text):
- months 1-6: MVP, fixed costs 12 250 RUB/mo (infra 4 250 + part-time support 8 000);
- months 7-12: commercial growth, fixed costs 35 500 RUB/mo (infra 5 500 + support 30 000);
- months 13-24: second year, fixed costs 57 500 RUB/mo (infra 7 500 + support 50 000), signups x2, marketing x2;
- months 25-36: third year, fixed costs 84 500 RUB/mo (infra 9 500 + support 75 000), signups x3.1, marketing x3;
- variable costs include AI/NLP modules: 8 RUB/mo per paid user and 0.5 RUB/mo per active free user.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import zipfile
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
OUT_XLSX = Path(__file__).resolve().parent / "holdit_financial_model.xlsx"
OUT_SUMMARY_JSON = Path(__file__).resolve().parent / "model_summary.json"


@dataclass
class Cell:
    value: str | int | float
    formula: str | None = None
    num_fmt: str | None = None


def col_letter(idx_1based: int) -> str:
    res = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _simulate_cohort_12m(
    months: list[tuple[str, int, float, float]],
    price: float,
    conv_new: float,
    conv_base: float,
    churn_free: float,
    churn_paid: float,
    acquiring_rate: float,
    tax_rate: float,
    v_free: float,
    v_paid: float,
    fixed_schedule: list[float],
) -> dict:
    """Simulate 12-month cohort dynamics without intermediate kopeck rounding."""
    f_p, p_p, cum_rev, cum_p = 0.0, 0.0, 0.0, 0.0
    trace = []
    for m_idx, (_, base_s, s_k, mkt_c) in enumerate(months):
        ns = round(base_s * s_k)
        np_ = round(ns * conv_new + f_p * conv_base)
        cp_ = round(p_p * churn_paid)
        p_e = max(0, p_p + np_ - cp_)
        f_e = max(0, f_p + ns - round(f_p * churn_free) - np_)
        rev = p_e * price
        exp = fixed_schedule[m_idx] + mkt_c + rev * (acquiring_rate + tax_rate) + f_e * v_free + p_e * v_paid
        op = rev - exp
        cum_rev += rev
        cum_p += op
        trace.append({
            "month_num": m_idx + 1,
            "new_signups": int(ns),
            "new_paid": int(np_),
            "churned_paid": int(cp_),
            "free_end": int(f_e),
            "paid_end": int(p_e),
            "revenue": rev,
            "expenses": exp,
            "op_profit": op,
        })
        f_p, p_p = f_e, p_e
    return {
        "m12_paid": int(p_p),
        "year1_revenue": round(cum_rev, 2),
        "year1_op_profit": round(cum_p, 2),
        "trace": trace,
    }


def compute_model_data() -> dict:
    # Confirmed / benchmark inputs and author hypotheses
    price_pro = 249.0  # RUB/month
    acquiring_rate = 0.028  # 2.8% YooKassa / CloudPayments card acquiring
    tax_rate = 0.06  # 6% USN "Income"
    # Variable costs include AI/NLP modules (summarisation, key points, background indexing)
    v_paid_storage = 18.0  # RUB/month storage and sync per paid user
    v_paid_ai = 8.0  # RUB/month AI/NLP per paid user
    v_paid = v_paid_storage + v_paid_ai  # 26.0 RUB/month
    v_free_storage = 4.0  # RUB/month storage and parsing per active free user
    v_free_ai = 0.5  # RUB/month AI/NLP per active free user
    v_free = v_free_storage + v_free_ai  # 4.5 RUB/month
    fixed_infra = 4250.0  # MVP: VPS 2400 + DB/S3 1600 + domain/SSL 250
    fixed_support = 8000.0  # MVP: part-time team maintenance allowance
    fixed_total = fixed_infra + fixed_support  # 12250 RUB/mo at MVP
    c0_mvp = 180000.0  # Initial MVP development labor estimate

    # Stepped fixed costs: infra grows with load, support grows to commercial operation
    fixed_growth = 5500.0 + 30000.0  # months 7-12: 35 500
    fixed_year2 = 7500.0 + 50000.0  # months 13-24: 57 500
    fixed_year3 = 9500.0 + 75000.0  # months 25-36: 84 500

    conversion_new = 0.032  # 3.2% conversion from new monthly signups
    conversion_base = 0.003  # 0.3%/mo late conversion from accumulated active free users
    churn_free = 0.12  # 12%/mo free tier inactivity churn
    churn_paid = 0.06  # 6%/mo paid subscription churn

    # 36 months starting September (academic/work launch cycle).
    # Base signups repeat the first-year seasonal profile; years 2 and 3 scale it x2 and x3.1,
    # marketing scales x2 and x3, fixed costs step per the schedule above.
    base12 = [380, 460, 540, 600, 640, 720, 800, 880, 950, 980, 1020, 1100]
    season12 = [1.15, 1.20, 1.15, 1.00, 0.85, 1.10, 1.15, 1.15, 1.10, 0.90, 0.85, 0.90]
    mkt12 = [8000, 8500, 9000, 9000, 8500, 10000, 11000, 11000, 11000, 9500, 9500, 10500]

    months: list[tuple[str, int, float, float]] = []
    for m in range(1, 37):
        i = (m - 1) % 12
        if m <= 12:
            base_s, k_mkt = base12[i], 1.0
        elif m <= 24:
            base_s, k_mkt = round(base12[i] * 2.0), 2.0
        else:
            base_s, k_mkt = round(base12[i] * 3.1), 3.0
        months.append((f"Мес. {m}", base_s, season12[i], mkt12[i] * k_mkt))

    def fixed_for_month(m: int) -> float:
        if m <= 6:
            return fixed_total
        if m <= 12:
            return fixed_growth
        if m <= 24:
            return fixed_year2
        return fixed_year3

    pnl_rows = []
    free_prev = 0.0
    paid_prev = 0.0
    cum_op_profit = 0.0

    for idx, (label, base_signups, season_k, mkt_cost) in enumerate(months, start=1):
        new_signups = round(base_signups * season_k)
        new_paid = round(new_signups * conversion_new + free_prev * conversion_base)
        churned_paid = round(paid_prev * churn_paid)
        paid_end = max(0, paid_prev + new_paid - churned_paid)

        churned_free = round(free_prev * churn_free)
        free_end = max(0, free_prev + new_signups - churned_free - new_paid)

        fixed_month = fixed_for_month(idx)
        revenue = round(paid_end * price_pro, 2)
        fee_and_tax = round(revenue * (acquiring_rate + tax_rate), 2)
        free_infra_cost = round(free_end * v_free, 2)
        paid_infra_cost = round(paid_end * v_paid, 2)
        total_expenses = round(fixed_month + mkt_cost + fee_and_tax + free_infra_cost + paid_infra_cost, 2)
        op_profit = round(revenue - total_expenses, 2)
        cum_op_profit = round(cum_op_profit + op_profit, 2)
        net_with_c0 = round(cum_op_profit - c0_mvp, 2)

        pnl_rows.append({
            "month_num": idx,
            "label": label,
            "base_signups": base_signups,
            "season_k": season_k,
            "new_signups": new_signups,
            "new_paid": new_paid,
            "churned_paid": churned_paid,
            "free_end": int(free_end),
            "paid_end": int(paid_end),
            "revenue": revenue,
            "fee_and_tax": fee_and_tax,
            "free_infra_cost": free_infra_cost,
            "paid_infra_cost": paid_infra_cost,
            "mkt_cost": mkt_cost,
            "fixed_total": fixed_month,
            "total_expenses": total_expenses,
            "op_profit": op_profit,
            "cum_op_profit": cum_op_profit,
            "net_with_c0": net_with_c0,
        })
        free_prev = free_end
        paid_prev = paid_end

    year1_rows = pnl_rows[:12]
    fixed_schedule_12 = [r["fixed_total"] for r in year1_rows]
    unit_margin = price_pro * (1.0 - acquiring_rate - tax_rate) - v_paid
    # Monthly break-even paid users at annual average free base and avg marketing
    avg_free = sum(r["free_end"] for r in year1_rows) / len(year1_rows)
    avg_mkt = sum(r["mkt_cost"] for r in year1_rows) / len(year1_rows)
    avg_fixed = sum(fixed_schedule_12) / len(fixed_schedule_12)
    breakeven_paid = math.ceil((avg_fixed + avg_mkt + avg_free * v_free) / unit_margin)

    # Sensitivity grid (Price vs Conversion -> Month-12 Paid Users & Year-1 Op Profit)
    months12 = months[:12]
    sensitivity = []
    for p_test in (199.0, 249.0, 299.0, 349.0):
        for conv_test in (0.025, 0.032, 0.035, 0.05):
            sim = _simulate_cohort_12m(
                months12, p_test, conv_test, conversion_base,
                churn_free, churn_paid, acquiring_rate, tax_rate,
                v_free, v_paid, fixed_schedule_12,
            )
            sensitivity.append({
                "price": p_test,
                "conversion": conv_test,
                "m12_paid": sim["m12_paid"],
                "year1_op_profit": sim["year1_op_profit"],
                "year1_net": round(sim["year1_op_profit"] - c0_mvp, 2),
                "trace": sim["trace"],
            })

    # Churn sensitivity at baseline price (249 RUB) and conversion (3.2%)
    churn_sensitivity = []
    for churn_test in (0.04, 0.06, 0.08, 0.10):
        sim = _simulate_cohort_12m(
            months12, price_pro, conversion_new, conversion_base,
            churn_free, churn_test, acquiring_rate, tax_rate,
            v_free, v_paid, fixed_schedule_12,
        )
        churn_sensitivity.append({
            "churn_paid": churn_test,
            "m12_paid": sim["m12_paid"],
            "year1_revenue": sim["year1_revenue"],
            "year1_op_profit": sim["year1_op_profit"],
            "year1_net": round(sim["year1_op_profit"] - c0_mvp, 2),
            "trace": sim["trace"],
        })

    # Acquiring & 54-FZ fiscalization stress scenarios (basic 3.5% tariff, check fees, VAT on fee)
    total_paid_user_months = sum(r["paid_end"] for r in year1_rows)
    year1_rev_base = round(sum(r["revenue"] for r in year1_rows), 2)
    year1_op_base = round(sum(r["op_profit"] for r in year1_rows), 2)
    acquiring_scenarios = [
        ("Базовый (спецтариф 2,8%, без чека)", acquiring_rate, 0.0, 0.0),
        ("Базовый тариф ЮKassa 3,5% (без чека)", 0.035, 0.0, 0.0),
        ("Тариф 3,5% + чек 54-ФЗ (1,50 руб./платёж)", 0.035, 1.50, 0.0),
        ("Тариф 3,5% + чек 1,50 руб. + касса 1 500 руб./мес.", 0.035, 1.50, 1500.0),
        ("Тариф 3,5% + НДС 20% на комиссию (4,2%) + чек 1,50 руб.", 0.042, 1.50, 0.0),
    ]
    acquiring_sensitivity = []
    for label_acq, rate_acq, check_fee, kkt_fixed in acquiring_scenarios:
        mu_acq = price_pro * (1.0 - rate_acq - tax_rate) - v_paid - check_fee
        n_be_acq = math.ceil((avg_fixed + avg_mkt + avg_free * v_free + kkt_fixed) / mu_acq)
        op_acq = round(
            year1_op_base
            - year1_rev_base * (rate_acq - acquiring_rate)
            - total_paid_user_months * check_fee
            - 12.0 * kkt_fixed,
            2,
        )
        acquiring_sensitivity.append({
            "label": label_acq,
            "acquiring_rate": rate_acq,
            "check_fee": check_fee,
            "kkt_fixed": kkt_fixed,
            "unit_margin": round(mu_acq, 6),
            "breakeven_paid": n_be_acq,
            "year1_op_profit": op_acq,
        })

    def _aggregate(rows: list[dict]) -> dict:
        return {
            "revenue": round(sum(r["revenue"] for r in rows), 2),
            "expenses": round(sum(r["total_expenses"] for r in rows), 2),
            "op_profit": round(sum(r["op_profit"] for r in rows), 2),
            "net_with_c0": rows[-1]["net_with_c0"],
            "paid_end": rows[-1]["paid_end"],
            "free_end": rows[-1]["free_end"],
        }

    first_positive_month = next((r["month_num"] for r in pnl_rows if r["op_profit"] > 0), None)
    peak_row = min(pnl_rows, key=lambda r: r["net_with_c0"])
    payback_month = next((r["month_num"] for r in pnl_rows if r["net_with_c0"] > 0), None)

    return {
        "params": {
            "price_pro": price_pro,
            "acquiring_rate": acquiring_rate,
            "tax_rate": tax_rate,
            "v_paid": v_paid,
            "v_paid_storage": v_paid_storage,
            "v_paid_ai": v_paid_ai,
            "v_free": v_free,
            "v_free_storage": v_free_storage,
            "v_free_ai": v_free_ai,
            "fixed_infra": fixed_infra,
            "fixed_support": fixed_support,
            "fixed_total": fixed_total,
            "fixed_growth": fixed_growth,
            "fixed_year2": fixed_year2,
            "fixed_year3": fixed_year3,
            "c0_mvp": c0_mvp,
            "conversion_new": conversion_new,
            "conversion_base": conversion_base,
            "churn_free": churn_free,
            "churn_paid": churn_paid,
            "avg_free": round(avg_free, 2),
            "avg_mkt": round(avg_mkt, 2),
            "avg_fixed": round(avg_fixed, 2),
            "unit_margin": round(unit_margin, 2),
            "unit_margin_exact": round(unit_margin, 6),
            "breakeven_paid": breakeven_paid,
        },
        "pnl_rows": year1_rows,
        "forecast_rows": pnl_rows,
        "totals": {
            "total_signups": sum(r["new_signups"] for r in year1_rows),
            "m12_free": year1_rows[-1]["free_end"],
            "m12_paid": year1_rows[-1]["paid_end"],
            "year1_revenue": round(sum(r["revenue"] for r in year1_rows), 2),
            "year1_expenses": round(sum(r["total_expenses"] for r in year1_rows), 2),
            "year1_op_profit": round(sum(r["op_profit"] for r in year1_rows), 2),
            "year1_net_with_c0": year1_rows[-1]["net_with_c0"],
            "first_positive_month": first_positive_month,
            "year2": _aggregate(pnl_rows[12:24]),
            "year3": _aggregate(pnl_rows[24:36]),
            "total_36m": {
                "revenue": round(sum(r["revenue"] for r in pnl_rows), 2),
                "expenses": round(sum(r["total_expenses"] for r in pnl_rows), 2),
                "op_profit": round(sum(r["op_profit"] for r in pnl_rows), 2),
                "net_with_c0": pnl_rows[-1]["net_with_c0"],
                "m36_free": pnl_rows[-1]["free_end"],
                "m36_paid": pnl_rows[-1]["paid_end"],
            },
            "payback_month": payback_month,
            "peak_funding": round(-peak_row["net_with_c0"], 2),
            "peak_funding_month": peak_row["month_num"],
        },
        "sensitivity": sensitivity,
        "churn_sensitivity": churn_sensitivity,
        "acquiring_sensitivity": acquiring_sensitivity,
    }


def build_sheets(model: dict) -> list[tuple[str, list[list[Cell]]]]:
    p = model["params"]

    # Sheet 1: Assumptions
    assumptions_rows = [
        [Cell("Параметр"), Cell("Значение"), Cell("Ед. изм."), Cell("Статус"), Cell("Обоснование")],
        [Cell("Цена подписки HoldIt Pro"), Cell(p["price_pro"], num_fmt="0.00"), Cell("руб./мес."), Cell("Авторское допущение"), Cell("При курсе ~90–95 руб./долл. США (нояб. 2026) ниже Instapaper ($5.99 ≈ 550–570 руб.) и Readwise ($8.99–$12.99 ≈ 810–1 230 руб.); годовой тариф 2 190 руб./год в базовом P&L не применяется")],
        [Cell("Комиссия эквайринга"), Cell(p["acquiring_rate"], num_fmt="0.0%"), Cell("доля выручки"), Cell("Допущение / спецтариф"), Cell("Специальный/сниженный тариф ЮKassa по картам РФ (2,8%); при базовом тарифе 3,5% и оплате чеков 54-ФЗ/НДС на комиссию издержки выше")],
        [Cell("Налог УСН (Доходы)"), Cell(p["tax_rate"], num_fmt="0.0%"), Cell("доля выручки"), Cell("Подтверждено НК РФ"), Cell("Спецрежим УСН 6% для малого ИТ-проекта")],
        [Cell("Переменные затраты на платного клиента"), Cell(p["v_paid"], num_fmt="0.00"), Cell("руб./мес."), Cell("Расчёт по тарифам"), Cell("Хранение безлимитного архива, резервирование S3, трафик синхронизации (18,00) + модули AI/NLP: суммаризация, тезисы, фоновая индексация (8,00)")],
        [Cell("Переменные затраты на бесплатного клиента"), Cell(p["v_free"], num_fmt="0.00"), Cell("руб./мес."), Cell("Расчёт по тарифам"), Cell("Квота 100 статей (до 50 МБ), парсинг и индекс в БД (4,00) + фоновые AI/NLP-операции (0,50)")],
        [Cell("Инфраструктура (VPS + БД/S3 + домен)"), Cell(p["fixed_infra"], num_fmt="0.00"), Cell("руб./мес."), Cell("Подтверждено прайсом"), Cell("Selectel/Timeweb VPS 4 vCPU/8 GB (2400) + PostgreSQL/S3 (1600) + домен (250)")],
        [Cell("Поддержка и сопровождение (part-time)"), Cell(p["fixed_support"], num_fmt="0.00"), Cell("руб./мес."), Cell("Авторское допущение"), Cell("Компенсация часов сопровождения командой без штатных окладов")],
        [Cell("Итого постоянные расходы"), Cell(p["fixed_total"], formula="=B7+B8", num_fmt="0.00"), Cell("руб./мес."), Cell("Формула"), Cell("Сумма инфраструктуры и сопровождения")],
        [Cell("Условные затраты на MVP (C0)"), Cell(p["c0_mvp"], num_fmt="0.00"), Cell("руб."), Cell("Авторское допущение"), Cell("Оценка трудозатрат команды (4 участника) на разработку прототипа")],
        [Cell("Конверсия новых Free -> Pro"), Cell(p["conversion_new"], num_fmt="0.0%"), Cell("в месяц"), Cell("Бенчмарк SaaS"), Cell("Первичная конверсия новых регистраций (ориентир отрасли 2–5%)")],
        [Cell("Доконверсия накопленной базы Free"), Cell(p["conversion_base"], num_fmt="0.0%"), Cell("в месяц"), Cell("Бенчмарк SaaS"), Cell("Поздний переход активных бесплатных пользователей при заполнении квоты 100 статей")],
        [Cell("Месячный отток платных (Churn Paid)"), Cell(p["churn_paid"], num_fmt="0.0%"), Cell("в месяц"), Cell("Бенчмарк SaaS"), Cell("Средний отток потребительских утилит чтения и заметок")],
        [Cell("Месячный отток бесплатных (Churn Free)"), Cell(p["churn_free"], num_fmt="0.0%"), Cell("в месяц"), Cell("Авторское допущение"), Cell("Потеря активности части бесплатных регистраций")],
        [Cell("Маржинальный доход с 1 Pro-подписки"), Cell(p["unit_margin_exact"], formula="=B2*(1-B3-B4)-B5", num_fmt="0.00"), Cell("руб./мес."), Cell("Формула"), Cell("Выручка за вычетом эквайринга, налога и серверных затрат")],
        [Cell("Сопровождение: MVP (мес. 1–6)"), Cell(p["fixed_total"], num_fmt="0.00"), Cell("руб./мес."), Cell("Ступенчатый график"), Cell("Инфраструктура 4 250 + part-time сопровождение 8 000")],
        [Cell("Сопровождение: рост (мес. 7–12)"), Cell(p["fixed_growth"], num_fmt="0.00"), Cell("руб./мес."), Cell("Ступенчатый график"), Cell("Инфраструктура 5 500 + сопровождение 30 000")],
        [Cell("Сопровождение: 2-й год (мес. 13–24)"), Cell(p["fixed_year2"], num_fmt="0.00"), Cell("руб./мес."), Cell("Ступенчатый график"), Cell("Инфраструктура 7 500 + сопровождение 50 000; маркетинг ×2, поток регистраций ×2")],
        [Cell("Сопровождение: 3-й год (мес. 25–36)"), Cell(p["fixed_year3"], num_fmt="0.00"), Cell("руб./мес."), Cell("Ступенчатый график"), Cell("Инфраструктура 9 500 + сопровождение 75 000; маркетинг ×3, поток регистраций ×3,1")],
        [Cell("Срок окупаемости инвестиций"), Cell(model["totals"]["payback_month"], num_fmt="0"), Cell("мес."), Cell("Расчёт Forecast_36M"), Cell("Месяц, в котором накопленный итог с учётом C0 становится положительным")],
        [Cell("Пиковая потребность в финансировании"), Cell(model["totals"]["peak_funding"], num_fmt="0.00"), Cell("руб."), Cell("Расчёт Forecast_36M"), Cell("Максимальный накопленный кассовый разрыв с учётом C0 (месяц %s)" % model["totals"]["peak_funding_month"])],
    ]

    # Sheet 2: TAM_SAM_SOM
    total_new_paid = sum(r["new_paid"] for r in model["pnl_rows"])
    tam_rows = [
        [Cell("Уровень рынка"), Cell("Аудитория (воронка), чел."), Cell("Годовой оборот, руб."), Cell("Платящая аудитория (Pro), чел."), Cell("Коэффициент / допущение / расчёт"), Cell("Источник")],
        [Cell("TAM (студенты вузов + ИТ/аналитики РФ)"), Cell(5400000), Cell(5400000 * 249 * 12, formula="=B2*Assumptions!B2*12", num_fmt="0.00"), Cell(5400000, formula="=B2"), Cell("~4,3 млн студентов вузов + ~1,1 млн занятых в ИКТ-секторе (оценка); расчёт по 249 руб./мес. (без годовой скидки)"), Cell("Росстат / Минцифры / Минобрнауки РФ (агрегированные оценки)")],
        [Cell("SAM (регулярные пользователи отложенного чтения в РФ)"), Cell(1188000, formula="=B2*0.22"), Cell(1188000 * 249 * 12 * 0.12, formula="=D3*Assumptions!B2*12", num_fmt="0.00"), Cell(142560, formula="=B3*0.12"), Cell("Экспертные допущения команды: 22% читают лонгриды/PDF регулярно; 12% готовы оплачивать SaaS (142,6 тыс. платящих по 249 руб./мес.)"), Cell("Экспертное допущение команды (консервативнее 34,4% в опросе n=32)")],
        [Cell("SOM (целевой охват 1-го года, регистрации)"), Cell(model["totals"]["total_signups"], formula="=Monthly_PnL_12M!C14"), Cell(model["totals"]["year1_revenue"], formula="=Monthly_PnL_12M!H14", num_fmt="0.00"), Cell(total_new_paid, formula="=Monthly_PnL_12M!D14"), Cell("9 262 регистраций за год; 387 новых Pro за год (выручка по 249 руб./мес.)"), Cell("Прогноз на вкладке Monthly_PnL_12M")],
        [Cell("SOM (активная база на конец 12-го мес.)"), Cell(model["totals"]["m12_free"], formula="=Monthly_PnL_12M!F14"), Cell(""), Cell(model["totals"]["m12_paid"], formula="=Monthly_PnL_12M!G14"), Cell("5 266 активных Free и 300 активных Pro на конец 12-го мес. с учётом оттока"), Cell("Прогноз на вкладке Monthly_PnL_12M")],
    ]

    # Sheet 3: Competitors
    comp_rows = [
        [Cell("Сервис"), Cell("Статус 2026"), Cell("Бесплатный тариф"), Cell("Платный тариф"), Cell("Ключевой недостаток / позиция HoldIt")],
        [Cell("Mozilla Pocket"), Cell("Закрыт 08.07.2025"), Cell("Прекратил работу"), Cell("Прекратил работу"), Cell("Освободил массовую аудиторию; рассматривается только как контекст")],
        [Cell("Omnivore"), Cell("Закрыт (ElevenLabs, 2024)"), Cell("Прекратил работу"), Cell("Прекратил работу"), Cell("Показал высокий спрос на чистый open/local-first ридер")],
        [Cell("Instapaper"), Cell("Действующий"), Cell("Безлимит ссылок, лимит 5 заметок и 10 ИИ-сводок/мес."), Cell("$5.99/мес. ($59.99/год)"), Cell("Нет оплаты картами РФ; полнотекстовый поиск и PDF только в Premium")],
        [Cell("Raindrop.io"), Cell("Действующий"), Cell("Безлимит закладок и тегов"), Cell("$3.00/мес. ($28.00/год)"), Cell("Менеджер закладок, а не специализированный чистый офлайн-ридер")],
        [Cell("Readwise Reader"), Cell("Действующий"), Cell("Только триал 30 дней"), Cell("$8.99–$12.99/мес. ($7.99–$9.99 при оплате за год; −50% вузам)"), Cell("Высокая цена в валюте даже со студенческой скидкой 50%; нет оплаты картами РФ; перегруженный UI")],
        [Cell("Wallabag"), Cell("Действующий (OSS)"), Cell("Только self-hosted на своём VPS"), Cell("от €11/год на wallabag.it (нет оплаты картами РФ)"), Cell("Бесплатный режим требует администрирования собственного VPS; хостинг wallabag.it недоступен картам РФ")],
        [Cell("HoldIt (проект)"), Cell("Разрабатываемый MVP"), Cell("До 100 статей, до 5 заметок/статью, локальный поиск в IndexedDB (< 200 мс)"), Cell("249 руб./мес. (2 190 руб./год): безлимит архива и заметок, серверный поиск, экспорт .md"), Cell("Оплата в рублях, локализация 152-ФЗ, чистый ридер (базовый P&L по 249 руб./мес.)")],
    ]

    # Sheet 4: Monthly_PnL_12M
    season_names = ["Сен", "Окт", "Ноя", "Дек", "Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг"]
    pnl_header = [
        "Месяц", "Сезонность", "Новые регистрации (всего)", "Новые Pro", "Отток Pro",
        "Активные Free", "Активные Pro", "Выручка, руб.",
        "Налог и экв., руб.", "Затраты Free, руб.", "Затраты Pro, руб.",
        "Маркетинг, руб.", "Постоянные, руб.", "Итого расходы, руб.",
        "Опер. прибыль, руб.", "Накоп. прибыль, руб.", "Итог с учётом C0, руб."
    ]
    pnl_sheet = [[Cell(h) for h in pnl_header]]
    for idx, r in enumerate(model["pnl_rows"], start=2):
        prev_row = idx - 1
        free_formula = (
            f"=MAX(0, C{idx}-D{idx})"
            if idx == 2
            else f"=MAX(0, F{prev_row}+C{idx}-ROUND(F{prev_row}*Assumptions!$B$14,0)-D{idx})"
        )
        new_paid_formula = (
            f"=ROUND(C{idx}*Assumptions!$B$11,0)"
            if idx == 2
            else f"=ROUND(C{idx}*Assumptions!$B$11+F{prev_row}*Assumptions!$B$12,0)"
        )
        churn_paid_formula = "=0" if idx == 2 else f"=ROUND(G{prev_row}*Assumptions!$B$13,0)"
        paid_end_formula = f"=MAX(0, D{idx}-E{idx})" if idx == 2 else f"=MAX(0, G{prev_row}+D{idx}-E{idx})"
        cum_formula = f"=O{idx}" if idx == 2 else f"=P{prev_row}+O{idx}"

        pnl_sheet.append([
            Cell(f'{r["month_num"]} ({season_names[(r["month_num"] - 1) % 12]})'),
            Cell(r["season_k"], num_fmt="0.00"),
            Cell(r["new_signups"], formula=f"=ROUND({r['base_signups']}*B{idx},0)"),            Cell(r["new_paid"], formula=new_paid_formula),
            Cell(r["churned_paid"], formula=churn_paid_formula),
            Cell(r["free_end"], formula=free_formula),
            Cell(r["paid_end"], formula=paid_end_formula),
            Cell(r["revenue"], formula=f"=ROUND(G{idx}*Assumptions!$B$2,2)", num_fmt="0.00"),
            Cell(r["fee_and_tax"], formula=f"=ROUND(H{idx}*(Assumptions!$B$3+Assumptions!$B$4),2)", num_fmt="0.00"),
            Cell(r["free_infra_cost"], formula=f"=ROUND(F{idx}*Assumptions!$B$6,2)", num_fmt="0.00"),
            Cell(r["paid_infra_cost"], formula=f"=ROUND(G{idx}*Assumptions!$B$5,2)", num_fmt="0.00"),
            Cell(r["mkt_cost"], num_fmt="0.00"),
            Cell(r["fixed_total"], num_fmt="0.00"),
            Cell(r["total_expenses"], formula=f"=SUM(I{idx}:M{idx})", num_fmt="0.00"),
            Cell(r["op_profit"], formula=f"=H{idx}-N{idx}", num_fmt="0.00"),
            Cell(r["cum_op_profit"], formula=cum_formula, num_fmt="0.00"),
            Cell(r["net_with_c0"], formula=f"=P{idx}-Assumptions!$B$10", num_fmt="0.00"),
        ])

    t = model["totals"]
    pnl_sheet.append([
        Cell("Итого за 12 мес."),
        Cell(""),
        Cell(t["total_signups"], formula="=SUM(C2:C13)"),
        Cell(sum(r["new_paid"] for r in model["pnl_rows"]), formula="=SUM(D2:D13)"),
        Cell(sum(r["churned_paid"] for r in model["pnl_rows"]), formula="=SUM(E2:E13)"),
        Cell(t["m12_free"], formula="=F13"),
        Cell(t["m12_paid"], formula="=G13"),
        Cell(t["year1_revenue"], formula="=SUM(H2:H13)", num_fmt="0.00"),
        Cell(sum(r["fee_and_tax"] for r in model["pnl_rows"]), formula="=SUM(I2:I13)", num_fmt="0.00"),
        Cell(sum(r["free_infra_cost"] for r in model["pnl_rows"]), formula="=SUM(J2:J13)", num_fmt="0.00"),
        Cell(sum(r["paid_infra_cost"] for r in model["pnl_rows"]), formula="=SUM(K2:K13)", num_fmt="0.00"),
        Cell(sum(r["mkt_cost"] for r in model["pnl_rows"]), formula="=SUM(L2:L13)", num_fmt="0.00"),
        Cell(sum(r["fixed_total"] for r in model["pnl_rows"]), formula="=SUM(M2:M13)", num_fmt="0.00"),
        Cell(t["year1_expenses"], formula="=SUM(N2:N13)", num_fmt="0.00"),
        Cell(t["year1_op_profit"], formula="=SUM(O2:O13)", num_fmt="0.00"),
        Cell(t["year1_op_profit"], formula="=P13", num_fmt="0.00"),
        Cell(t["year1_net_with_c0"], formula="=Q13", num_fmt="0.00"),
    ])

    # Sheet 5: Forecast_36M (three-year plan)
    fc_sheet = [[Cell(h) for h in pnl_header]]
    for idx, r in enumerate(model["forecast_rows"], start=2):
        prev_row = idx - 1
        free_formula = (
            f"=MAX(0, C{idx}-D{idx})"
            if idx == 2
            else f"=MAX(0, F{prev_row}+C{idx}-ROUND(F{prev_row}*Assumptions!$B$14,0)-D{idx})"
        )
        new_paid_formula = (
            f"=ROUND(C{idx}*Assumptions!$B$11,0)"
            if idx == 2
            else f"=ROUND(C{idx}*Assumptions!$B$11+F{prev_row}*Assumptions!$B$12,0)"
        )
        churn_paid_formula = "=0" if idx == 2 else f"=ROUND(G{prev_row}*Assumptions!$B$13,0)"
        paid_end_formula = f"=MAX(0, D{idx}-E{idx})" if idx == 2 else f"=MAX(0, G{prev_row}+D{idx}-E{idx})"
        cum_formula = f"=O{idx}" if idx == 2 else f"=P{prev_row}+O{idx}"

        fc_sheet.append([
            Cell(r["label"]),
            Cell(r["season_k"], num_fmt="0.00"),
            Cell(r["new_signups"], formula=f"=ROUND({r['base_signups']}*B{idx},0)"),
            Cell(r["new_paid"], formula=new_paid_formula),
            Cell(r["churned_paid"], formula=churn_paid_formula),
            Cell(r["free_end"], formula=free_formula),
            Cell(r["paid_end"], formula=paid_end_formula),
            Cell(r["revenue"], formula=f"=ROUND(G{idx}*Assumptions!$B$2,2)", num_fmt="0.00"),
            Cell(r["fee_and_tax"], formula=f"=ROUND(H{idx}*(Assumptions!$B$3+Assumptions!$B$4),2)", num_fmt="0.00"),
            Cell(r["free_infra_cost"], formula=f"=ROUND(F{idx}*Assumptions!$B$6,2)", num_fmt="0.00"),
            Cell(r["paid_infra_cost"], formula=f"=ROUND(G{idx}*Assumptions!$B$5,2)", num_fmt="0.00"),
            Cell(r["mkt_cost"], num_fmt="0.00"),
            Cell(r["fixed_total"], num_fmt="0.00"),
            Cell(r["total_expenses"], formula=f"=SUM(I{idx}:M{idx})", num_fmt="0.00"),
            Cell(r["op_profit"], formula=f"=H{idx}-N{idx}", num_fmt="0.00"),
            Cell(r["cum_op_profit"], formula=cum_formula, num_fmt="0.00"),
            Cell(r["net_with_c0"], formula=f"=P{idx}-Assumptions!$B$10", num_fmt="0.00"),
        ])

    last = 2 + len(model["forecast_rows"]) - 1
    t36 = model["totals"]["total_36m"]
    fc_sheet.append([
        Cell("Итого за 36 мес."),
        Cell(""),
        Cell(sum(r["new_signups"] for r in model["forecast_rows"]), formula=f"=SUM(C2:C{last})"),
        Cell(sum(r["new_paid"] for r in model["forecast_rows"]), formula=f"=SUM(D2:D{last})"),
        Cell(sum(r["churned_paid"] for r in model["forecast_rows"]), formula=f"=SUM(E2:E{last})"),
        Cell(t36["m36_free"], formula=f"=F{last}"),
        Cell(t36["m36_paid"], formula=f"=G{last}"),
        Cell(t36["revenue"], formula=f"=SUM(H2:H{last})", num_fmt="0.00"),
        Cell(sum(r["fee_and_tax"] for r in model["forecast_rows"]), formula=f"=SUM(I2:I{last})", num_fmt="0.00"),
        Cell(sum(r["free_infra_cost"] for r in model["forecast_rows"]), formula=f"=SUM(J2:J{last})", num_fmt="0.00"),
        Cell(sum(r["paid_infra_cost"] for r in model["forecast_rows"]), formula=f"=SUM(K2:K{last})", num_fmt="0.00"),
        Cell(sum(r["mkt_cost"] for r in model["forecast_rows"]), formula=f"=SUM(L2:L{last})", num_fmt="0.00"),
        Cell(sum(r["fixed_total"] for r in model["forecast_rows"]), formula=f"=SUM(M2:M{last})", num_fmt="0.00"),
        Cell(t36["expenses"], formula=f"=SUM(N2:N{last})", num_fmt="0.00"),
        Cell(t36["op_profit"], formula=f"=SUM(O2:O{last})", num_fmt="0.00"),
        Cell(t36["op_profit"], formula=f"=P{last}", num_fmt="0.00"),
        Cell(t36["net_with_c0"], formula=f"=Q{last}", num_fmt="0.00"),
    ])

    y2 = model["totals"]["year2"]
    y3 = model["totals"]["year3"]
    fc_sheet.append([Cell("") for _ in range(17)])
    fc_sheet.append([Cell("Сводка по годам"), Cell("Платных на конец периода"), Cell("Выручка, руб."), Cell("Расходы, руб."), Cell("Операционный результат, руб."), Cell("Накопленный итог с C0, руб.")] + [Cell("") for _ in range(11)])
    fc_sheet.append([Cell("Год 1 (мес. 1–12)"), Cell(model["totals"]["m12_paid"]), Cell(model["totals"]["year1_revenue"], num_fmt="0.00"), Cell(model["totals"]["year1_expenses"], num_fmt="0.00"), Cell(model["totals"]["year1_op_profit"], num_fmt="0.00"), Cell(model["totals"]["year1_net_with_c0"], num_fmt="0.00")] + [Cell("") for _ in range(11)])
    fc_sheet.append([Cell("Год 2 (мес. 13–24)"), Cell(y2["paid_end"]), Cell(y2["revenue"], num_fmt="0.00"), Cell(y2["expenses"], num_fmt="0.00"), Cell(y2["op_profit"], num_fmt="0.00"), Cell(y2["net_with_c0"], num_fmt="0.00")] + [Cell("") for _ in range(11)])
    fc_sheet.append([Cell("Год 3 (мес. 25–36)"), Cell(y3["paid_end"]), Cell(y3["revenue"], num_fmt="0.00"), Cell(y3["expenses"], num_fmt="0.00"), Cell(y3["op_profit"], num_fmt="0.00"), Cell(y3["net_with_c0"], num_fmt="0.00")] + [Cell("") for _ in range(11)])
    fc_sheet.append([Cell("Итого за 36 мес."), Cell(t36["m36_paid"]), Cell(t36["revenue"], num_fmt="0.00"), Cell(t36["expenses"], num_fmt="0.00"), Cell(t36["op_profit"], num_fmt="0.00"), Cell(t36["net_with_c0"], num_fmt="0.00")] + [Cell("") for _ in range(11)])
    fc_sheet.append([Cell("") for _ in range(17)])
    fc_sheet.append([Cell("Первый месяц операционной прибыли"), Cell(model["totals"]["first_positive_month"]), Cell("Срок окупаемости инвестиций, мес."), Cell(model["totals"]["payback_month"]), Cell("Пиковая потребность в финансировании, руб."), Cell(model["totals"]["peak_funding"], num_fmt="0.00")] + [Cell("") for _ in range(11)])

    # Sheet 6: Sensitivity (Break-even N_be + Price/Conversion + Churn)
    avg_free_cost = round(p["avg_free"] * p["v_free"], 2)
    sens_rows: list[list[Cell]] = [
        [
            Cell("Показатель точки безубыточности (формулы)"),
            Cell("Значение"),
            Cell("Ед. изм."),
            Cell("Примечание / связь с листами"),
            Cell(""),
        ],
        [
            Cell("Средние постоянные расходы за год (F_и + F_с)"),
            Cell(p["avg_fixed"], formula="=AVERAGE(Monthly_PnL_12M!M2:M13)", num_fmt="0.00"),
            Cell("руб./мес."),
            Cell("Среднее по Monthly_PnL_12M!M2:M13 (ступенчатый график сопровождения)"),
            Cell(""),
        ],
        [
            Cell("Средний бюджет маркетинга за год (M_avg)"),
            Cell(p["avg_mkt"], formula="=AVERAGE(Monthly_PnL_12M!L2:L13)", num_fmt="0.00"),
            Cell("руб./мес."),
            Cell("Среднее по Monthly_PnL_12M!L2:L13"),
            Cell(""),
        ],
        [
            Cell("Средняя база активных Free за год (N_f_avg)"),
            Cell(p["avg_free"], formula="=AVERAGE(Monthly_PnL_12M!F2:F13)", num_fmt="0.00"),
            Cell("чел."),
            Cell("Среднее по Monthly_PnL_12M!F2:F13"),
            Cell(""),
        ],
        [
            Cell("Средние затраты на Free-базу (V_f * N_f_avg)"),
            Cell(avg_free_cost, formula="=B4*Assumptions!B6", num_fmt="0.00"),
            Cell("руб./мес."),
            Cell("Учёт нагрузки бесплатных пользователей"),
            Cell(""),
        ],
        [
            Cell("Маржинальный доход с 1 Pro-подписки"),
            Cell(p["unit_margin_exact"], formula="=Assumptions!B15", num_fmt="0.00"),
            Cell("руб./мес."),
            Cell("Ссылка на Assumptions!B15"),
            Cell(""),
        ],
        [
            Cell("Точка операционной безубыточности (N_be)"),
            Cell(p["breakeven_paid"], formula="=ROUNDUP((B2+B3+B5)/B6,0)"),
            Cell("чел."),
            Cell("Статическая оценка при средних M_avg и N_f_avg; факт выхода в плюс — 20-й мес. по Forecast_36M"),
            Cell(""),
        ],
        [Cell(""), Cell(""), Cell(""), Cell(""), Cell("")],
        [
            Cell("Цена Pro, руб."),
            Cell("Конверсия Free->Pro"),
            Cell("Платных на 12-й мес."),
            Cell("Опер. результат за год, руб."),
            Cell("Итог с учётом C0, руб."),
        ],
    ]
    helper_start_row = 36
    helper_rows: list[list[Cell]] = []

    def append_helper_trace(
        scenario_label: str,
        trace: list[dict],
        price_ref: str,
        conv_ref: str,
        churn_ref: str,
    ) -> tuple[int, int]:
        start_r = helper_start_row + len(helper_rows)
        for m_idx, tr in enumerate(trace):
            r = helper_start_row + len(helper_rows)
            pnl_r = 2 + m_idx
            c_formula = (
                f"=ROUND(B{r}*{conv_ref},0)"
                if m_idx == 0
                else f"=ROUND(B{r}*{conv_ref}+E{r-1}*Assumptions!$B$12,0)"
            )
            d_formula = "=0" if m_idx == 0 else f"=ROUND(F{r-1}*{churn_ref},0)"
            e_formula = (
                f"=MAX(0,B{r}-C{r})"
                if m_idx == 0
                else f"=MAX(0,E{r-1}+B{r}-ROUND(E{r-1}*Assumptions!$B$14,0)-C{r})"
            )
            f_formula = (
                f"=MAX(0,C{r}-D{r})"
                if m_idx == 0
                else f"=MAX(0,F{r-1}+C{r}-D{r})"
            )
            helper_rows.append([
                Cell(f"{scenario_label} Мес.{m_idx + 1}"),
                Cell(tr["new_signups"], formula=f"=Monthly_PnL_12M!C{pnl_r}"),
                Cell(tr["new_paid"], formula=c_formula),
                Cell(tr["churned_paid"], formula=d_formula),
                Cell(tr["free_end"], formula=e_formula),
                Cell(tr["paid_end"], formula=f_formula),
                Cell(tr["revenue"], formula=f"=F{r}*{price_ref}", num_fmt="0.00"),
                Cell(
                    tr["expenses"],
                    formula=f"=Monthly_PnL_12M!M{pnl_r}+Monthly_PnL_12M!L{pnl_r}+G{r}*(Assumptions!$B$3+Assumptions!$B$4)+E{r}*Assumptions!$B$6+F{r}*Assumptions!$B$5",
                    num_fmt="0.00",
                ),
                Cell(tr["op_profit"], formula=f"=G{r}-H{r}", num_fmt="0.00"),
            ])
        end_r = helper_start_row + len(helper_rows) - 1
        return start_r, end_r

    for idx_s, s in enumerate(model["sensitivity"], start=1):
        r_idx = len(sens_rows) + 1
        st_r, en_r = append_helper_trace(
            f"PC-{idx_s:02d}", s["trace"], f"$A${r_idx}", f"$B${r_idx}", "Assumptions!$B$13"
        )
        sens_rows.append([
            Cell(s["price"], num_fmt="0.00"),
            Cell(s["conversion"], num_fmt="0.0%"),
            Cell(s["m12_paid"], formula=f"=F{en_r}"),
            Cell(s["year1_op_profit"], formula=f"=SUM(I{st_r}:I{en_r})", num_fmt="0.00"),
            Cell(s["year1_net"], formula=f"=D{r_idx}-Assumptions!$B$10", num_fmt="0.00"),
        ])

    sens_rows.append([Cell(""), Cell(""), Cell(""), Cell(""), Cell("")])
    sens_rows.append([
        Cell("Отток Pro (Churn Paid, при 249 руб. и c1=3,2%)"),
        Cell("Платных на 12-й мес."),
        Cell("Выручка за год, руб."),
        Cell("Опер. результат за год, руб."),
        Cell("Итог с учётом C0, руб."),
    ])
    for idx_c, cs in enumerate(model["churn_sensitivity"], start=1):
        r_idx = len(sens_rows) + 1
        st_r, en_r = append_helper_trace(
            f"CH-{idx_c:02d}", cs["trace"], "Assumptions!$B$2", "Assumptions!$B$11", f"$A${r_idx}"
        )
        sens_rows.append([
            Cell(cs["churn_paid"], num_fmt="0.0%"),
            Cell(cs["m12_paid"], formula=f"=F{en_r}"),
            Cell(cs["year1_revenue"], formula=f"=SUM(G{st_r}:G{en_r})", num_fmt="0.00"),
            Cell(cs["year1_op_profit"], formula=f"=SUM(I{st_r}:I{en_r})", num_fmt="0.00"),
            Cell(cs["year1_net"], formula=f"=D{r_idx}-Assumptions!$B$10", num_fmt="0.00"),
        ])
    sens_rows.append([
        Cell("Примечание: все матрицы чувствительности пересчитываются формулами по помесячным блокам (строки 36–275) без промежуточного округления налогов/эквайринга до копеек (отличие базового сценария от Monthly_PnL_12M!O14 <= 0,01 руб.)."),
        Cell(""), Cell(""), Cell(""), Cell(""),
    ])
    sens_rows.append([Cell(""), Cell(""), Cell(""), Cell(""), Cell("")])
    sens_rows.append([
        Cell("Вспомогательные расчёты сценариев (t=1..12)"),
        Cell(""), Cell(""), Cell(""), Cell(""),
    ])
    sens_rows.append([
        Cell("Сценарий / месяц"),
        Cell("Новые регистрации"),
        Cell("Новые Pro"),
        Cell("Отток Pro"),
        Cell("Активные Free"),
        Cell("Активные Pro"),
        Cell("Выручка, руб."),
        Cell("Расходы, руб."),
        Cell("Опер. результат, руб."),
    ])
    assert len(sens_rows) + 1 == helper_start_row
    sens_rows.extend(helper_rows)

    # Link the printed summary to the monthly cash flows.
    assumptions_rows[4][3].value = 'Допущение модели'
    assumptions_rows[5][3].value = 'Допущение модели'
    assumptions_rows[10][3].value = 'Допущение модели'
    assumptions_rows[11][3].value = 'Допущение модели'
    assumptions_rows[10][4].value = 'Доля новых регистраций с переходом на Pro. Опрос использован для выбора диапазона цен.'
    assumptions_rows[11][4].value = 'Доля читателей Free предыдущего месяца, которые переходят на Pro в текущем месяце.'
    assumptions_rows[19][4].value = 'Первый месяц с неотрицательным накопленным итогом после начальных вложений. Горизонт расчёта — 36 месяцев.'
    assumptions_rows[20][4].value = 'Наибольший накопленный дефицит с учётом начальных вложений за период прогноза.'
    comp_rows[7][1].value = 'Гипотеза для финансовой модели'
    comp_rows[7][2].value = 'В расчёте Free принята квота до 100 статей. Это допущение о затратах на хранение.'
    comp_rows[7][3].value = 'Расчётная цена 249 руб. в месяц за расширенный архив и обработку материалов.'
    comp_rows[7][4].value = 'Платёжная гипотеза проекта. Тарифы и квоты не входят в проверку серверных функций.'
    tam_rows[3][4].value = 'Годовые регистрации и переходы на Pro, включая читателей из базы Free.'
    tam_rows[4][4].value = 'Активные Free и Pro на конец августа с учётом оттока.'
    sens_rows[6][3].value = 'При средних расходах первого года. Месячные пороги приведены в Forecast_36M, столбец R.'

    assumptions_rows[15][1].formula = "=B9"
    assumptions_rows[19][1].formula = "=Forecast_36M!D46"
    assumptions_rows[20][1].formula = "=Forecast_36M!F46"
    fc_sheet[0].extend([Cell("Порог Pro за месяц, чел."), Cell("Прибыль за месяц, 1 = да"),
                        Cell("Вложения покрыты, 1 = да")])
    for n in range(2, 38):
        period = 16 if n <= 7 else 17 if n <= 13 else 18 if n <= 25 else 19
        row = fc_sheet[n - 1]
        row[12].formula = f"=Assumptions!$B${period}"
        if n <= 13:
            pnl_sheet[n - 1][12].formula = row[12].formula
            row[1].formula = f"=Monthly_PnL_12M!B{n}"
            row[11].formula = f"=Monthly_PnL_12M!L{n}"
        unit = assumptions_rows[14][1].value
        cost = sum(row[idx].value for idx in (9, 11, 12))
        row.extend([
            Cell(math.ceil(cost / unit), formula=f'=IF(Assumptions!$B$15>0,ROUNDUP((J{n}+L{n}+M{n})/Assumptions!$B$15,0),"нет")'),
            Cell(int(row[14].value > 0), formula=f"=IF(O{n}>0,1,0)"),
            Cell(int(row[16].value >= 0), formula=f"=IF(Q{n}>=0,1,0)"),
        ])
    for year in range(3):
        start, end = 2+12*year, 13+12*year
        annual = fc_sheet[40+year]
        annual[1].formula = f"=G{end}"
        for index, col in enumerate("HNO", 2):
            annual[index].formula = f"=SUM({col}{start}:{col}{end})"
        annual[5].formula = f"=Q{end}"
    for index, col in enumerate("GHNOQ", 1):
        fc_sheet[43][index].formula = f"={col}38"
    fc_sheet[45][1].formula = '=IF(MAX(S2:S37)=0,"нет",MATCH(1,S2:S37,0))'
    fc_sheet[45][3].formula = '=IF(MAX(T2:T37)=0,"нет",MATCH(1,T2:T37,0))'
    fc_sheet[45][5].formula = "=MAX(0,-MIN(Q2:Q37))"

    return [
        ("Assumptions", assumptions_rows),
        ("TAM_SAM_SOM", tam_rows),
        ("Competitors", comp_rows),
        ("Monthly_PnL_12M", pnl_sheet),
        ("Forecast_36M", fc_sheet),
        ("Sensitivity", sens_rows),
    ]


def render_worksheet_xml(rows: list[list[Cell]]) -> str:
    xml_rows = []
    for r_idx, row in enumerate(rows, start=1):
        cells_xml = []
        for c_idx, cell in enumerate(row, start=1):
            ref = f"{col_letter(c_idx)}{r_idx}"
            if isinstance(cell.value, str) and cell.formula is None:
                val_xml = f'<v>{escape(cell.value)}</v>'
                cells_xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(cell.value)}</t></is></c>')
            else:
                f_xml = f"<f>{escape(cell.formula[1:])}</f>" if cell.formula else ""
                v_str = str(cell.value)
                if r_idx == 1:
                    style_attr = ' s="1"'
                elif cell.num_fmt == "0.00":
                    style_attr = ' s="2"'
                elif cell.num_fmt == "0.0%":
                    style_attr = ' s="3"'
                else:
                    style_attr = ""
                cells_xml.append(f'<c r="{ref}"{style_attr}>{f_xml}<v>{escape(v_str)}</v></c>')
        xml_rows.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(xml_rows)}</sheetData>'
        '</worksheet>'
    )


def write_xlsx(sheets: list[tuple[str, list[list[Cell]]]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content_types_overrides = "\n".join(
        f'  <Override PartName="/xl/worksheets/sheet{i}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    content_types = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
{content_types_overrides}
</Types>"""

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

    wb_sheets = "\n".join(
        f'    <sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
        for i, (name, _) in enumerate(sheets, start=1)
    )
    workbook_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
{wb_sheets}
  </sheets>
  <calcPr calcMode="autoNoTable" iterate="1" iterateCount="100" iterateDelta="0.001"/>
</workbook>"""

    wb_rels_items = "\n".join(
        f'  <Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    wb_rels = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
{wb_rels_items}
  <Relationship Id="rId{len(sheets)+1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

    styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="1">
    <numFmt numFmtId="164" formatCode="0.0%"/>
  </numFmts>
  <fonts count="2">
    <font><sz val="11"/><name val="Calibri"/></font>
    <font><b/><sz val="11"/><name val="Calibri"/></font>
  </fonts>
  <fills count="2">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFEFEFEF"/></patternFill></fill>
  </fills>
  <borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="4">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="1" borderId="0" xfId="0" applyFont="1" applyFill="1"/>
    <xf numFmtId="2" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
  </cellXfs>
</styleSheet>"""

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        for idx, (_, rows) in enumerate(sheets, start=1):
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", render_worksheet_xml(rows))


if __name__ == "__main__":
    model = compute_model_data()
    sheets = build_sheets(model)
    write_xlsx(sheets, OUT_XLSX)
    summary_data = {
        "params": model["params"],
        "pnl_rows": model["pnl_rows"],
        "forecast_rows": model["forecast_rows"],
        "totals": model["totals"],
        "sensitivity": [{k: v for k, v in s.items() if k != "trace"} for s in model["sensitivity"]],
        "churn_sensitivity": [{k: v for k, v in cs.items() if k != "trace"} for cs in model["churn_sensitivity"]],
        "acquiring_sensitivity": model["acquiring_sensitivity"],
    }
    OUT_SUMMARY_JSON.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {OUT_XLSX} and {OUT_SUMMARY_JSON}")
    print("Totals:", json.dumps(model["totals"], ensure_ascii=False))
    print("Break-even paid users:", model["params"]["breakeven_paid"])
