#!/usr/bin/env python3
"""Full MIREA normocontrol post-formatting for t.sawjosem6ch."""

from __future__ import annotations

import json
from pathlib import Path

SCRATCH = Path(
    "/home/astralinux.ru/amikhleev/.gemini/antigravity/brain/616af24f-abb9-48b0-8127-7303bd5acfb0/scratch"
)
TAB_JSON = SCRATCH / "tab_v2.json"
OUT_JSON = SCRATCH / "post_format.json"
TAB_ID = "t.sawjosem6ch"


def para_text(p: dict) -> str:
    return "".join(e.get("textRun", {}).get("content", "") for e in p.get("elements", []))


def main() -> None:
    doc = json.loads(TAB_JSON.read_text(encoding="utf-8"))
    content = doc["body"]["content"]
    ops: list[dict] = []

    seen_minobrnauki = 0
    for idx, elem in enumerate(content):
        if "paragraph" in elem:
            p = elem["paragraph"]
            ps = p.get("paragraphStyle", {})
            named = ps.get("namedStyleType", "NORMAL_TEXT")
            txt = para_text(p).strip()
            has_img = any("inlineObjectElement" in e for e in p.get("elements", []))
            rng = {"startIndex": elem["startIndex"], "endIndex": elem["endIndex"], "tabId": TAB_ID}

            if txt == "МИНОБРНАУКИ РОССИИ":
                seen_minobrnauki += 1
                if seen_minobrnauki == 2:
                    ops.append({
                        "op": "raw",
                        "raw_request": {
                            "updateParagraphStyle": {
                                "paragraphStyle": {"pageBreakBefore": True, "keepWithNext": True},
                                "fields": "pageBreakBefore,keepWithNext",
                                "range": rng,
                            }
                        },
                    })
                    continue

            if txt == "СОДЕРЖАНИЕ":
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateParagraphStyle": {
                            "paragraphStyle": {"pageBreakBefore": True, "keepWithNext": True},
                            "fields": "pageBreakBefore,keepWithNext",
                            "range": rng,
                        }
                    },
                })
                continue

            # Center images & keepWithNext (except gerb at index 1 which is followed by title text)
            if has_img:
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateParagraphStyle": {
                            "paragraphStyle": {
                                "alignment": "CENTER",
                                "indentFirstLine": {"magnitude": 0, "unit": "PT"},
                                "spaceAbove": {"magnitude": 4, "unit": "PT"},
                                "spaceBelow": {"magnitude": 2, "unit": "PT"},
                                "keepWithNext": True,
                            },
                            "fields": "alignment,indentFirstLine,spaceAbove,spaceBelow,keepWithNext",
                            "range": rng,
                        }
                    },
                })
                continue

            # HEADING_1: pageBreakBefore + keepWithNext + avoidWidowAndOrphan
            if named == "HEADING_1":
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateParagraphStyle": {
                            "paragraphStyle": {
                                "pageBreakBefore": True,
                                "keepWithNext": True,
                                "avoidWidowAndOrphan": True,
                            },
                            "fields": "pageBreakBefore,keepWithNext,avoidWidowAndOrphan",
                            "range": rng,
                        }
                    },
                })
                continue

            # HEADING_2: keepWithNext + avoidWidowAndOrphan + explicit 16 pt + JUSTIFIED
            if named == "HEADING_2":
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateParagraphStyle": {
                            "paragraphStyle": {
                                "alignment": "JUSTIFIED",
                                "keepWithNext": True,
                                "avoidWidowAndOrphan": True,
                            },
                            "fields": "alignment,keepWithNext,avoidWidowAndOrphan",
                            "range": rng,
                        }
                    },
                })
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateTextStyle": {
                            "textStyle": {
                                "fontSize": {"magnitude": 16, "unit": "PT"},
                                "foregroundColor": {"color": {"rgbColor": {}}},
                            },
                            "fields": "fontSize,foregroundColor",
                            "range": rng,
                        }
                    },
                })
                continue

            # Empty spacer paragraphs immediately before tables/headings -> shrink to 1 PT + keepWithNext
            if txt == "" and idx + 1 < len(content):
                nxt = content[idx + 1]
                if "table" in nxt or (
                    "paragraph" in nxt
                    and nxt["paragraph"].get("paragraphStyle", {}).get("namedStyleType") == "HEADING_1"
                ):
                    ops.append({
                        "op": "raw",
                        "raw_request": {
                            "updateParagraphStyle": {
                                "paragraphStyle": {
                                    "lineSpacing": 100,
                                    "spaceAbove": {"magnitude": 0, "unit": "PT"},
                                    "spaceBelow": {"magnitude": 0, "unit": "PT"},
                                    "keepWithNext": True,
                                },
                                "fields": "lineSpacing,spaceAbove,spaceBelow,keepWithNext",
                                "range": rng,
                            }
                        },
                    })
                    ops.append({
                        "op": "raw",
                        "raw_request": {
                            "updateTextStyle": {
                                "textStyle": {"fontSize": {"magnitude": 1, "unit": "PT"}},
                                "fields": "fontSize",
                                "range": rng,
                            }
                        },
                    })
                    continue

            # Table captions, Listing captions, "где" -> keepWithNext + avoidWidowAndOrphan
            if txt.startswith("Таблица ") or txt.startswith("Листинг ") or txt == "где":
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateParagraphStyle": {
                            "paragraphStyle": {
                                "keepWithNext": True,
                                "avoidWidowAndOrphan": True,
                            },
                            "fields": "keepWithNext,avoidWidowAndOrphan",
                            "range": rng,
                        }
                    },
                })
            else:
                # Normal body paragraphs -> avoidWidowAndOrphan + explicit #000000
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateParagraphStyle": {
                            "paragraphStyle": {"avoidWidowAndOrphan": True},
                            "fields": "avoidWidowAndOrphan",
                            "range": rng,
                        }
                    },
                })

            # Explicit #000000 text color on non-empty paragraphs
            if txt:
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateTextStyle": {
                            "textStyle": {"foregroundColor": {"color": {"rgbColor": {}}}},
                            "fields": "foregroundColor",
                            "range": rng,
                        }
                    },
                })

        elif "table" in elem:
            t = elem["table"]
            rows = t.get("rows", 0)
            cols = t.get("columns", 0)
            # Prevent any single table row (or 1x1 code/JSON listing box) from splitting across pages
            ops.append({
                "op": "raw",
                "raw_request": {
                    "updateTableRowStyle": {
                        "tableRowStyle": {"preventOverflow": True},
                        "fields": "preventOverflow",
                        "rowIndices": list(range(rows)),
                        "tableStartLocation": {"index": elem["startIndex"], "tabId": TAB_ID},
                    }
                },
            })
            # Tighten horizontal cell padding on data tables
            if rows >= 4 and cols >= 3:
                ops.append({
                    "op": "raw",
                    "raw_request": {
                        "updateTableCellStyle": {
                            "tableCellStyle": {
                                "paddingLeft": {"magnitude": 2.5, "unit": "PT"},
                                "paddingRight": {"magnitude": 2.5, "unit": "PT"},
                                "paddingTop": {"magnitude": 2.5, "unit": "PT"},
                                "paddingBottom": {"magnitude": 2.5, "unit": "PT"},
                            },
                            "fields": "paddingLeft,paddingRight,paddingTop,paddingBottom",
                            "tableRange": {
                                "columnSpan": cols,
                                "rowSpan": rows,
                                "tableCellLocation": {
                                    "columnIndex": 0,
                                    "rowIndex": 0,
                                    "tableStartLocation": {"index": elem["startIndex"], "tabId": TAB_ID},
                                },
                            },
                        }
                    },
                })

    # Subscript formatting for formulas, "где" explanations, and Table 1.2
    sub_tokens = [
        ("R_t", "R", "t"),
        ("E_t", "E", "t"),
        ("P_t", "P", "t"),
        ("M_t", "M", "t"),
        ("N_p,t", "N", "p,t"),
        ("N_f,t", "N", "f,t"),
        ("F_и", "F", "и"),
        ("F_с", "F", "с"),
        ("k_э", "k", "э"),
        ("k_н", "k", "н"),
        ("V_f", "V", "f"),
        ("V_p", "V", "p"),
        ("m_u", "m", "u"),
        ("N_be", "N", "be"),
        ("N̄_f", "N̄", "f"),
        ("C_0", "C", "0"),
        ("c_1", "c", "1"),
        ("c_2", "c", "2"),
        ("r_p", "r", "p"),
        ("r_f", "r", "f"),
    ]

    edits: list[tuple[int, str, str]] = []

    def scan_elements(elems: list[dict]) -> None:
        for el in elems:
            if "paragraph" in el:
                for run in el["paragraph"].get("elements", []):
                    if "textRun" in run:
                        txt = run["textRun"]["content"]
                        base_idx = run["startIndex"]
                        for full, base_ch, sub_ch in sub_tokens:
                            pos = 0
                            while True:
                                idx = txt.find(full, pos)
                                if idx == -1:
                                    break
                                before_ok = idx == 0 or not txt[idx - 1].isalnum()
                                after_pos = idx + len(full)
                                after_ok = after_pos >= len(txt) or (not txt[after_pos].isalnum() and txt[after_pos] != "_")
                                if before_ok and after_ok:
                                    underscore_abs = base_idx + idx + len(base_ch)
                                    edits.append((underscore_abs, base_ch, sub_ch))
                                pos = idx + len(full)
            elif "table" in el:
                for row in el["table"].get("tableRows", []):
                    for cell in row.get("tableCells", []):
                        scan_elements(cell.get("content", []))

    scan_elements(content)
    edits.sort(key=lambda x: x[0], reverse=True)
    for underscore_abs, _base_ch, sub_ch in edits:
        ops.append({
            "op": "raw",
            "raw_request": {
                "deleteContentRange": {
                    "range": {"startIndex": underscore_abs, "endIndex": underscore_abs + 1, "tabId": TAB_ID}
                }
            },
        })
        ops.append({
            "op": "raw",
            "raw_request": {
                "updateTextStyle": {
                    "textStyle": {"baselineOffset": "SUBSCRIPT"},
                    "fields": "baselineOffset",
                    "range": {
                        "startIndex": underscore_abs,
                        "endIndex": underscore_abs + len(sub_ch),
                        "tabId": TAB_ID,
                    },
                }
            },
        })

    # Separate gerb (index 1) from "МИНОБРНАУКИ РОССИИ" (index 2)
    ops.append({
        "op": "raw",
        "raw_request": {
            "insertText": {
                "location": {"index": 2, "tabId": TAB_ID},
                "text": "\n",
            }
        },
    })

    OUT_JSON.write_text(json.dumps(ops, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated {len(ops)} post-format operations ({len(edits)} subscripts)")


if __name__ == "__main__":
    main()
