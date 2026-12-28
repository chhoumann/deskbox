"""LibreOffice Calc: a quarter's close. Two bank exports in two formats and a scanned statement, twenty invoices as PDF, some
of them scans, against a ledger with planted errors, a summary with formulas, exact formats, a chart, and a PDF of one sheet."""

import datetime
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from fixtures import Book, Paper, Pdf, damage_ods, ods
from tasklib import HOME, Driver, by_hand, home, launcher, read, rng

SECONDS = 3 * 3600
CONTAINED = True
FOLDER = f"{HOME}/Documents/Close-Q3"
BOOK, PDF = f"{FOLDER}/Q3-close.ods", f"{FOLDER}/Q3-summary.pdf"
PARTS = ("File", "Invoices", "Expenses", "Budget", "Summary", "Findings", "Chart", "Format", "PDF")
KEY = ("File",)
RESULTS = {BOOK: "libreoffice", PDF: "libreoffice"}
PROGRAMS = ("thunar", "evince")
MONTHS = ["July", "August", "September"]
CATEGORIES = ["Travel", "Meals", "Software", "Office", "Training"]
INVOICE_HEAD = ["Invoice", "Supplier", "Date", "Currency", "Net", "VAT", "Gross", "EUR"]
EXPENSE_HEAD = ["Date", "Employee", "Category", "Currency", "Amount", "Receipt", "EUR"]
INVOICES = 20
SHEETS = ["Summary", "Findings", "Invoices", "Expenses", "Rates", "Budget"]
Date = datetime.date
SVG_Y = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}y"


def params(seed: int, turn: int = 0) -> dict[str, Any]:
    r = rng(seed, f"office{turn or ''}")
    rates = {
        "EUR": 1.0,
        "DKK": round(r.uniform(0.1330, 0.1345), 4),
        "SEK": round(r.uniform(0.0860, 0.0930), 4),
        "NOK": round(r.uniform(0.0840, 0.0890), 4),
        "USD": round(r.uniform(0.8550, 0.9350), 4),
    }
    people = r.sample(
        [
            "Anna Holm",
            "Bjarne Lund",
            "Carla Krogh",
            "Emil Dahl",
            "Freja Bech",
            "Gustav Friis",
            "Ida Munk",
            "Jonas Skov",
            "Karen Toft",
            "Lasse Riis",
        ],
        7,
    )
    expenses, number = [], r.randint(41_000, 47_000)
    for month in (7, 8, 9):
        for _ in range(r.randint(46, 52) if month < 9 else r.randint(40, 44)):
            number += r.randint(1, 9)
            category = r.choices(CATEGORIES, [6, 6, 3, 4, 2])[0]
            currency = r.choices(["EUR", "DKK", "SEK", "NOK", "USD"], [5, 5, 2, 2, 2])[0]
            size = {"Travel": 420, "Meals": 65, "Software": 240, "Office": 110, "Training": 640}[category]
            amount = round(size * r.uniform(0.3, 1.9) / rates[currency], 2)
            if r.random() < 0.08:
                amount = -round(amount / 3, 2)
            expenses.append(
                {
                    "date": f"2026-{month:02}-{r.randint(1, 28):02}",
                    "employee": r.choice(people),
                    "category": category,
                    "currency": currency,
                    "amount": amount,
                    "receipt": f"R-{number}",
                }
            )
    again = [
        e
        for m, n in (("07", 2), ("08", 2), ("09", 3))
        for e in r.sample([e for e in expenses if e["date"][5:7] == m], n)
    ]
    suppliers = r.sample(
        [
            "Nordkraft Energi",
            "Havneby Logistik",
            "Bluefjord Hosting",
            "Lindqvist Papper",
            "Oslo Møbelhus",
            "Kontor & Co",
            "Brightline Media",
            "Vestkyst Rengøring",
            "Atlas Forsikring",
            "Grønne Tage",
            "Pixel Foundry",
            "Skandia Print",
            "Ørsund Catering",
            "Delta Security",
        ],
        11,
    )
    invoices: list[dict[str, Any]] = []
    for i in range(INVOICES):
        supplier = suppliers[i] if i < 11 else r.choice(suppliers)
        net = round(r.uniform(300, 9800), 2)
        vat = r.choice([25, 25, 25, 12, 6])
        invoices.append(
            {
                "number": f"{r.choice('ABKNST')}{r.randint(10, 99)}-{r.randint(1000, 9999)}",
                "supplier": supplier,
                "date": f"2026-{r.randint(7, 9):02}-{r.randint(1, 28):02}",
                "currency": r.choice(["DKK", "DKK", "SEK", "EUR", "NOK", "USD"]),
                "net": net,
                "vat": round(net * vat / 100, 2),
                "rate": vat,
                "credit": False,
            }
        )
    credit, net1, net2, vat, date1, date2, currency, supplier, twice, missing1, missing2 = order = r.sample(
        range(INVOICES), 11
    )
    invoices[credit].update(credit=True, net=-invoices[credit]["net"], vat=-invoices[credit]["vat"])
    invoices[vat].update(rate=12, vat=round(invoices[vat]["net"] * 0.12, 2))
    for i in (net1, net2):  # amounts whose second and third digit differ
        amount = round(
            r.randint(2, 9) * 1000 + r.choice([480, 270, 610, 930, 150]) + r.randint(0, 9) + r.randint(10, 99) / 100, 2
        )
        invoices[i].update(net=amount, vat=round(amount * invoices[i]["rate"] / 100, 2))
    moved = {
        str(i): f"{invoices[i]['date'][:8]}{(int(invoices[i]['date'][8:]) + shift) % 27 + 1:02}"
        for i, shift in ((date1, 8), (date2, 17))
    }
    scans = r.sample(range(INVOICES), 7)
    out = {
        "seed": seed,
        "rates": rates,
        "expenses": expenses,
        "again": [e["receipt"] for e in again],
        "invoices": invoices,
        "order": order,
        "scans": scans,
        "wrong_dates": moved,
        "wrong_supplier": r.choice([x for x in suppliers if x != invoices[supplier]["supplier"]]),
        "budget": {
            c: [50 * r.randint(low, high) for _ in MONTHS]
            for c, (low, high) in zip(CATEGORIES, ((60, 185), (9, 40), (24, 90), (12, 50), (30, 150)))
        },
    }
    totals = [x[2] for x in staff_of(out)]
    if (
        len(totals) != 7
        or min(a - b for a, b in zip(totals, totals[1:])) < 5
        or len(findings(out)) != 14
        or len({v["number"] for v in invoices}) != INVOICES
    ):
        return params(seed, turn + 1)  # sums too close to tell which is larger, or two mistakes that met by chance
    return out


def swapped(net: float) -> float:
    """The second and the third digit change places, as when somebody types too fast."""
    s = f"{net:.2f}"
    return float(s[0] + s[2] + s[1] + s[3:])


def booked(p: dict[str, Any]) -> list[dict[str, Any]]:
    """The ledger as it was found."""
    rows, (credit, net1, net2, vat, _, _, currency, supplier, twice, *missing) = [], p["order"]
    for i, invoice in enumerate(p["invoices"]):
        row = dict(invoice)
        if i == credit:
            row.update(net=-row["net"], vat=-row["vat"])
        if i in (net1, net2):
            row["net"] = swapped(row["net"])
            row["vat"] = round(row["net"] * row["rate"] / 100, 2)
        if i == vat:
            row["vat"] = round(row["net"] * 0.25, 2)
        if i == currency:
            row["currency"] = "SEK" if row["currency"] != "SEK" else "DKK"
        if i == supplier:
            row["supplier"] = p["wrong_supplier"]
        row["date"] = p["wrong_dates"].get(str(i), row["date"])
        if i not in missing:
            rows.append(row)
    again = next(r for r in rows if r["number"] == p["invoices"][twice]["number"])
    rows.insert((rows.index(again) + 7) % len(rows), dict(again))
    return rows


FIELDS = {"supplier": "Supplier", "date": "Date", "currency": "Currency", "net": "Net", "vat": "VAT"}


def findings(p: dict[str, Any]) -> dict[tuple[str, str], tuple[Any, Any]]:
    """(invoice, field): (booked, correct)"""
    out: dict[tuple[str, str], tuple[Any, Any]] = {}
    was = {r["number"]: r for r in booked(p)}
    for invoice in p["invoices"]:
        number = invoice["number"]
        if number not in was:
            out[number, "Missing"] = (None, None)
            continue
        for key, field in FIELDS.items():
            if was[number][key] != invoice[key]:
                out[number, field] = (was[number][key], invoice[key])
    out[p["invoices"][p["order"][8]]["number"], "Duplicate"] = (None, None)
    return out


def staff_of(p: dict[str, Any]) -> list[tuple[str, int, float]]:
    """Each employee with the number of receipts and the total in EUR, the largest total first."""
    out = []
    for name in {e["employee"] for e in p["expenses"]}:
        mine = [
            round(p["rates"][e["currency"]] * e["amount"] + 1e-9, 2) for e in p["expenses"] if e["employee"] == name
        ]
        out.append((name, len(mine), round(sum(mine), 2)))
    return sorted(out, key=lambda x: -x[2])


def comma(amount: float) -> str:
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def exports(p: dict[str, Any]) -> dict[str, bytes]:
    """July and August as CSV, each in its own way, and September as a scanned statement."""
    r = rng(p["seed"], "office/files")
    again = {e["receipt"]: e for e in p["expenses"] if e["receipt"] in p["again"]}
    other = {"Travel": "Flights", "Software": "SaaS"}

    def messy(category: str) -> str:
        return r.choice([category, category, category.upper(), category.lower() + " ", other.get(category, category)])

    def month(n: int) -> list[dict[str, Any]]:
        rows = [e for e in p["expenses"] if int(e["date"][5:7]) == n]
        extra = [e for e in again.values() if int(e["date"][5:7]) == max(7, n - 1)] if n > 7 else []
        if n == 9:
            extra += [e for e in again.values() if e["date"][5:7] == "09"]
        for e in extra:
            rows.insert(r.randint(3, len(rows)), e)
        return rows

    files: dict[str, bytes] = {}
    lines = ["Date;Employee;Category;Currency;Amount;Receipt"]
    for e in month(7):
        y, m, d = e["date"].split("-")
        lines.append(
            f"{d}.{m}.{y};{e['employee']};{messy(e['category'])};{e['currency']};{comma(e['amount'])};{e['receipt']}"
        )
    files["expenses-july.csv"] = ("\n".join(lines) + "\n").encode()
    lines = ["Receipt,Date,Employee,Amount,Currency,Category"]
    for e in month(8):
        lines.append(
            f'{e["receipt"]},{e["date"]},{e["employee"]},"{e["amount"]:,.2f}",{e["currency"]},{messy(e["category"])}'
        )
    files["expenses-august.csv"] = ("\n".join(lines) + "\n").encode()
    files["expenses-september.pdf"] = statement(p, month(9), messy)
    return files


def budget_chart(p: dict[str, Any]) -> bytes:
    """The budget as somebody printed it: one page of bars, scanned. The bars end on multiples of 50, which are 7 pixels."""
    paper = Paper(p["seed"] + 7)
    paper.page()
    paper.text(60, 56, "Budget for the third quarter of 2026, EUR", 16, True)
    bottom, tall, shades = 780, 670, ("#555555", "#999999", "#cfcfcf")
    for n in range(11):
        y = bottom - tall * n / 10
        paper.line(76, y, 560, y, "#888888", 0.5)
        paper.text(70, y + 3, f"{n * 1000:,}", 9, right=True)
    for i, (name, values) in enumerate(p["budget"].items()):
        for j, value in enumerate(values):
            high = tall * value / 10_000
            paper.box(92 + 94 * i + 24 * j, bottom - high, 22, high, shades[j], "#222222", 0.5)
        paper.text(92 + 94 * i + 8, 796, name, 10)
    for j, month_ in enumerate(MONTHS):
        paper.box(200 + 110 * j, 812, 12, 12, shades[j], "#222222", 0.5)
        paper.text(218 + 110 * j, 822, month_, 10)
    return paper.bytes()


def statement(p: dict[str, Any], rows: list[dict[str, Any]], messy: Any) -> bytes:
    """September's expenses as the card company prints them: two pages, on paper, scanned."""
    paper = Paper(p["seed"])
    columns = ((44, "Date"), (112, "Receipt"), (180, "Employee"), (286, "Category"), (390, "Currency"))
    for start in range(0, len(rows), 26):
        paper.page()
        paper.text(44, 60, "Fjord Card, statement for September 2026", 15, True)
        paper.text(
            44, 78, f"Tangvej Studio, page {start // 26 + 1} of {(len(rows) + 25) // 26}. Dates are day/month.", 9
        )
        paper.box(40, 92, 515, 18, "#dddddd")
        for x, head in columns:
            paper.text(x, 105, head, 9.5, True)
        paper.text(549, 105, "Amount", 9.5, True, right=True)
        for i, e in enumerate(rows[start : start + 26]):
            y = 128 + 24 * i
            _, m, d = e["date"].split("-")
            for (x, _), value in zip(
                columns, (f"{d}/{m}", e["receipt"], e["employee"], messy(e["category"]).strip(), e["currency"])
            ):
                paper.text(x, y, value, 9.5)
            paper.text(549, y, f"{e['amount']:,.2f}", 9.5, right=True)
            paper.line(40, y + 7, 555, y + 7, "#bbbbbb", 0.4)
    return paper.bytes()


def invoice_pdf(p: dict[str, Any], i: int) -> bytes:
    """Three layouts, by supplier, with other words and other ways to write dates and numbers."""
    v, r = p["invoices"][i], rng(p["seed"], f"office/invoice/{i}")
    style = sum(map(ord, v["supplier"])) % 3
    y, m, d = v["date"].split("-")
    date = [f"{int(d)} {datetime.date(2026, int(m), 1):%B} {y}", f"{d}.{m}.{y}", v["date"]][style]
    money = [lambda a: f"{a:,.2f}", comma, lambda a: f"{a:,.2f}".replace(",", " ")][style]
    words = [
        ("Subtotal", "VAT", "Total due"),
        ("Netto", "Moms", "I alt"),
        ("Net amount", "Value added tax", "Amount payable"),
    ][style]
    title = (
        ("Credit note" if v["credit"] else "Invoice")
        if style != 1
        else ("Kreditnota (credit note)" if v["credit"] else "Faktura (invoice)")
    )
    color = ["#1f4e79", "#7a3b1d", "#2d5f3a"][style]
    pdf = Paper(p["seed"] * 100 + i) if i in p["scans"] else Pdf()
    pdf.page()
    if style == 0:
        pdf.box(0, 0, 595, 74, color)
        pdf.text(40, 46, v["supplier"], 22, True, "#ffffff")
        pdf.text(555, 46, title, 16, False, "#ffffff", right=True)
        pdf.text(40, 110, "Number", 9, color="#666666")
        pdf.text(40, 124, v["number"], 12, True)
        pdf.text(220, 110, "Date of issue", 9, color="#666666")
        pdf.text(220, 124, date, 12)
        due = Date(2026, int(m), int(d)) + datetime.timedelta(30)
        pdf.text(400, 110, "Due", 9, color="#666666")
        pdf.text(400, 124, f"{due.day} {due:%B} {due.year}", 12)
    elif style == 1:
        pdf.text(40, 60, v["supplier"], 18, True, color)
        pdf.line(40, 72, 555, 72, color, 2)
        pdf.text(40, 100, title, 14, True)
        delivered = Date(2026, int(m), int(d)) - datetime.timedelta(r.randint(2, 6))
        for j, (label, text) in enumerate((("Leveret", f"{delivered:%d.%m.%Y}"), ("Dato", date), ("Nr.", v["number"]))):
            pdf.text(360, 100 + 16 * j, label, 10, color="#666666")
            pdf.text(555, 100 + 16 * j, text, 10, right=True)
    else:
        pdf.box(40, 36, 515, 60, line=color, width=1.5)
        pdf.text(54, 72, v["supplier"], 17, True)
        pdf.text(541, 72, title, 17, color=color, right=True)
        pdf.text(40, 124, f"Document no. {v['number']}", 11, True)
        pdf.text(555, 124, f"Issued {date}", 11, right=True)
        pdf.text(40, 140, f"Your order {r.randint(100000, 999999)}", 10, color="#666666")
    pdf.text(40, 176, "To", 9, color="#666666")
    pdf.text(40, 190, "Tangvej Studio ApS", 11)
    pdf.text(40, 204, "Tangvej 12, 8000 Aarhus C", 11)
    top = 250
    pdf.box(40, top - 14, 515, 20, "#eeeeee")
    pdf.text(46, top, ["Description", "Beskrivelse", "Item"][style], 10, True)
    pdf.text(549, top, v["currency"], 10, True, right=True)
    left, parts = v["net"], []
    for _ in range(r.randint(2, 4)):
        part = round(left * r.uniform(0.2, 0.6), 2)
        parts.append(part)
        left = round(left - part, 2)
    parts.append(left)
    items = r.sample(
        [
            "Service agreement",
            "Delivery",
            "Materials",
            "Hours, senior",
            "Hours, junior",
            "Licence, 3 months",
            "Equipment hire",
            "Set-up",
        ],
        len(parts),
    )
    for n, (item, part) in enumerate(zip(items, parts)):
        pdf.text(46, top + 24 + 18 * n, item)
        pdf.text(549, top + 24 + 18 * n, money(part), right=True)
    foot = top + 40 + 18 * len(parts)
    pdf.line(330, foot - 12, 555, foot - 12, color)
    for n, (label, amount) in enumerate(
        (
            (words[0], v["net"]),
            (f"{words[1]} {v['rate']}%", v["vat"]),
            (f"{words[2]}, {v['currency']}", round(v["net"] + v["vat"], 2)),
        )
    ):
        pdf.text(336, foot + 6 + 18 * n, label, 11, n == 2)
        pdf.text(549, foot + 6 + 18 * n, money(amount), 11, n == 2, right=True)
    pdf.text(40, 800, f"{v['supplier']}, reg. {r.randint(10_000_000, 99_999_999)}", 8, color="#888888")
    return pdf.bytes()


def ledger(p: dict[str, Any]) -> bytes:
    rows: list[list[Any]] = [INVOICE_HEAD[:7]]
    for n, v in enumerate(booked(p), 2):
        rows.append(
            [
                v["number"],
                v["supplier"],
                Date.fromisoformat(v["date"]),
                v["currency"],
                v["net"],
                v["vat"],
                (f"=[.E{n}]+[.F{n}]", round(v["net"] + v["vat"], 2)),
            ]
        )
    return ods(
        {
            "Invoices": rows,
            "Rates": [["Currency", "EUR for one"], *([c, x] for c, x in p["rates"].items())],
            "Budget": [["Category", *MONTHS], *([c] for c in CATEGORIES)],
        },
        [3, 5, 2.6, 2.4, 2.8, 2.8, 2.8, 2.8],
    )


def files(p: dict[str, Any]) -> dict[str, bytes]:
    out = {
        f"{FOLDER}/ledger.ods": ledger(p),
        f"{FOLDER}/budget.pdf": budget_chart(p),
        **{f"{FOLDER}/{n}": t for n, t in exports(p).items()},
    }
    r = rng(p["seed"], "office/names")
    names = r.sample(range(100, 999), INVOICES)
    return {**out, **{f"{FOLDER}/invoices/scan-{names[i]}.pdf": invoice_pdf(p, i) for i in range(INVOICES)}}


def expected(p: dict[str, Any]) -> dict[str, Any]:
    eur = lambda currency, amount: round(p["rates"][currency] * amount + 1e-9, 2)
    months = {
        c: [
            round(
                sum(
                    eur(e["currency"], e["amount"])
                    for e in p["expenses"]
                    if e["category"] == c and int(e["date"][5:7]) == m
                ),
                2,
            )
            for m in (7, 8, 9)
        ]
        for c in CATEGORIES
    }
    return {
        "months": months,
        "invoices": round(sum(eur(v["currency"], round(v["net"] + v["vat"], 2)) for v in p["invoices"]), 2),
    }


def was_text(value: Any) -> str:
    """The comment on a corrected cell."""
    return f"was {value:.2f}" if isinstance(value, float) else f"was {value}"


def prompt(p: dict[str, Any]) -> str:
    return f"""Close the third quarter of 2026 for Tangvej Studio in LibreOffice Calc. The folder {FOLDER} is open in the file manager, and its workbook ledger.ods is open in Calc. The folder also has the card expenses of the quarter (expenses-july.csv, expenses-august.csv, and the scanned statement expenses-september.pdf), the budget as a scanned chart (budget.pdf), and, in invoices, {INVOICES} supplier invoices and credit notes as PDF, some of them scans.

Save your work as a new workbook in the ODF spreadsheet format, {BOOK}. ledger.ods and all other files that are there must stay as they are. The new workbook has exactly the sheets below, in the order {", ".join(SHEETS)}. Headings must read exactly as given here, in row 1 unless something else is said. Dates are real dates and amounts are numbers, not text.

1. Invoices. The PDFs are right and the ledger has mistakes. Compare every cell of the columns Invoice, Supplier, Date (the date of issue), Currency, Net and VAT with the PDFs and correct the sheet, so that it has each document exactly once, in any order. Credit notes have negative amounts, as on the document. Every cell that you corrected gets a comment (Insert Comment) with the word was and the value that was booked, for example: was 1204.50, or: was 2026-07-31, or: was Old Mill. Nothing else gets a comment. Gross stays a formula in every row. Add the column EUR in H: Gross times the rate of the currency, rounded to 2 decimals, as a formula that takes the rate from the sheet Rates. Row 1 is fixed, so that it stays in view when somebody scrolls down.

2. Expenses, a new sheet with the columns {", ".join(EXPENSE_HEAD)}. It holds the expenses of all three months together, sorted by date and then by receipt. A receipt that occurs more than once in the three files is entered once. Category is always one of {", ".join(CATEGORIES)}: the files write them in different ways, Flights belongs to Travel, and SaaS belongs to Software. In every row the cell with the category has a validity rule that allows only these five words, as a list. EUR is a formula as in Invoices, from Amount. Negative amounts are refunds and stay negative. Row 1 is fixed here too.

3. Budget. This sheet has its headings and no numbers yet. Fill in the budget of each category for each month, as the chart in budget.pdf shows it. Every bar ends on a multiple of 50 EUR, so read each one to exactly that: zoom in and compare it with the lines above and below its end.

4. Summary, a new sheet:
- A1 has the title Q3 2026 close.
- Row 3 has the headings Category, July, August, September, Total, Budget, Difference in A to G.
- Rows 4 to 8 have the categories in the order {", ".join(CATEGORIES)}, with the sum of EUR from Expenses for each month, their total, the budget of the three months together from the sheet Budget, and Difference = Budget minus Total.
- Row 9 has Total in A and the sums of B to G.
- Row 11 has Invoices in A and the sum of the EUR column of Invoices in B. Row 12 has Grand total in A, and all expenses and all invoices together in B.
- Row 14 has the headings Employee, Receipts, EUR in A to C. Below it, in rows 15 to 21, stand the seven employees with the number of their receipts and the sum of their EUR from Expenses, the largest sum first.
- Every number in this sheet is a formula that follows the other sheets. No number is typed.
- All of B4:G9, B11:B12 and C15:C21 is shown with thousands separators and 2 decimals. Rows 3, 9 and 14 are bold. Column A is 4.00 cm wide.
- Conditional formatting on G4:G8 marks a Difference below zero with a red background.
- To the right of the numbers or below them, covering none of them, stands a column chart with the title Expenses by month, EUR that shows the five categories for July, August and September. Its vertical axis has the title EUR, its legend is at the bottom, and it is 16.00 cm wide and 8.00 cm high.

5. Findings, a new sheet with the columns Document, Field, Booked, Correct. It has one row for each wrong cell that you found in the Invoices sheet in the columns Supplier, Date, Currency, Net and VAT: the invoice number, the name of the column, the value that was booked, and the right value. A document that was booked twice gets one row with the Field Duplicate, and one that was not booked gets one row with the Field Missing. Those rows have nothing in Booked and Correct.

The sheet Rates stays as it is.

Last, export the sheet Summary alone, with its chart, as {PDF}: one page of A4 in landscape, with nothing cut off. The PDF must show the final numbers.

There are three hours in all, and what is not saved by then does not exist.

{by_hand("LibreOffice Calc")}"""


def setup(p: dict[str, Any], box: Any) -> None:
    hashes = {}
    for path, data in files(p).items():
        box.put(path, data)
        hashes[path] = hashlib.sha256(data).hexdigest()
    box.put("/var/bench/originals.json", json.dumps(hashes))
    box.put(
        f"{HOME}/.config/mimeapps.list",
        "[Default Applications]\napplication/pdf=org.gnome.Evince.desktop\ntext/csv=libreoffice-calc.desktop\n"
        "application/vnd.oasis.opendocument.spreadsheet=libreoffice-calc.desktop\n",
    )
    launcher(box, Files=f"thunar {FOLDER}", Calc="libreoffice --calc")
    box.start(f"thunar {FOLDER}")
    box.wait("Close-Q3")
    box.start(f"libreoffice --calc {FOLDER}/ledger.ods")
    box.wait("ledger.ods")


def collect(p: dict[str, Any], box: Any) -> None:
    """What the PDF says, as text beside it for the verifier."""
    box.sh(
        f"cd /var/bench && pdfinfo -f 1 -l 99 {PDF} >pdf-info.txt 2>&1; pdftotext -layout {PDF} pdf-text.txt 2>&1; "
        f"pdftoppm -r 60 -png -f 1 -l 1 {PDF} pdf-page 2>&1; true",
        check=False,
    )


def close(a: Any, b: float, by: float = 0.011) -> bool:
    return isinstance(a, float) and abs(a - b) <= by


def same(cell: Any, wanted: Any) -> bool:
    value = cell.value if cell else None
    if wanted is None:
        return value in (None, "", "-")
    if isinstance(wanted, float):
        return close(value, wanted, 0.0051)
    return str(value).strip() == str(wanted)


def verify(p: dict[str, Any], end: Path, check: Any) -> None:
    data = read(home(end, BOOK))
    if not check("File: the workbook exists", data is not None):
        return
    book, want = Book(data or b""), expected(p)
    check("File: exactly the six sheets", set(book.tables) == set(SHEETS), list(book.tables))
    check(
        "File: the sheets are in the right order", [t for t in book.tables if t in SHEETS] == SHEETS, list(book.tables)
    )
    hashes = json.loads((read(home(end, "/var/bench/originals.json")) or b"{}").decode())
    changed = [
        path for path, mark in hashes.items() if hashlib.sha256(read(home(end, path)) or b"").hexdigest() != mark
    ]
    check("File: the files that were there are as they were", hashes and not changed, changed)
    check(
        "File: Rates is as it was",
        all(
            close(book.value("Rates", n + 1, 1), x, 1e-9) and book.value("Rates", n + 1, 0) == c
            for n, (c, x) in enumerate(p["rates"].items())
        ),
    )

    entered = {(c, i): book.value("Budget", n + 1, i + 1) for n, c in enumerate(CATEGORIES) for i in range(3)}
    wrong_bars = [
        f"{c} {MONTHS[i]}: {entered[c, i]} instead of {p['budget'][c][i]}"
        for c, i in entered
        if not close(entered[c, i], p["budget"][c][i], 1e-6)
    ]
    check(
        "Budget: the headings and categories are as they were",
        [book.value("Budget", 0, i) for i in range(4)] == ["Category", *MONTHS]
        and [book.value("Budget", n + 1, 0) for n in range(5)] == CATEGORIES,
    )
    for share in (0.5, 0.8, 1.0):
        check(f"Budget: {share:.0%} of the bars are read right", len(wrong_bars) <= 15 * (1 - share) + 1e-9, wrong_bars)
    # The summary is judged by the budgets that were entered, so that one bar is not counted twice.
    budget = {c: sum(v if isinstance(v := entered[c, i], float) else 0 for i in range(3)) for c in CATEGORIES}

    rows = book.records("Invoices", INVOICE_HEAD)
    if check(
        "Invoices: the headings",
        rows is not None,
        book.cells.get("Invoices") and [c.value for (y, _), c in book.cells["Invoices"].items() if y == 0],
    ):
        assert rows is not None
        found: dict[str, list[Any]] = {}
        for row in rows:
            found.setdefault(str(row["Invoice"].value if row["Invoice"] else "").strip(), []).append(row)
        numbers = {v["number"] for v in p["invoices"]}
        check(
            "Invoices: each document once and nothing else",
            set(found) == numbers and all(len(x) == 1 for x in found.values()),
            [n for n in set(found) | numbers if len(found.get(n, [])) != 1],
        )
        bad: dict[str, list[str]] = {
            "Supplier": [],
            "Date": [],
            "Currency": [],
            "Net": [],
            "VAT": [],
            "Gross": [],
            "EUR": [],
        }
        for v in p["invoices"]:
            row, gross = (found.get(v["number"]) or [{}])[0], round(v["net"] + v["vat"], 2)
            for key, right in (
                ("Supplier", v["supplier"]),
                ("Date", v["date"]),
                ("Currency", v["currency"]),
                ("Net", v["net"]),
                ("VAT", v["vat"]),
                ("Gross", gross),
                ("EUR", round(p["rates"][v["currency"]] * gross + 1e-9, 2)),
            ):
                cell = row.get(key)
                ok = close(cell.value, right) if cell and key == "EUR" else same(cell, right)
                if key == "Date":
                    ok = ok and isinstance(cell.value, Date)
                if not ok:
                    bad[key].append(f"{v['number']}: {cell.value if cell else None} instead of {right}")
        for key in ("Supplier", "Date", "Currency", "Net", "VAT", "Gross", "EUR"):
            check(f"Invoices: {key}", not bad[key], bad[key])
        check(
            "Invoices: Gross and EUR are formulas, EUR with the rate from Rates",
            bool(rows)
            and all(
                r["Gross"]
                and r["Gross"].formula
                and re.search(r"\[", r["Gross"].formula)
                and book.reaches(r["EUR"], "Invoices", "Rates")
                for r in rows
            ),
        )

        truth = findings(p)
        wanted = {(number, field): was_text(old) for (number, field), (old, _) in truth.items() if old is not None}
        noted = {
            (number, key): row[key].note
            for number, x in found.items()
            for row in x
            for key in INVOICE_HEAD
            if row[key] and row[key].note
        }
        check(
            "Invoices: every corrected cell has its comment",
            all(
                noted.get(k, "").lower() == v.lower() for k, v in wanted.items()
            ),  # autocorrect may begin with a capital
            {k: noted.get(k) for k, v in wanted.items() if noted.get(k, "").lower() != v.lower()},
        )
        check(
            "Invoices: there are no other comments",
            bool(noted) and set(noted) <= set(wanted),
            sorted(set(noted) - set(wanted)),
        )
        check("Invoices: row 1 is fixed", book.frozen_rows("Invoices") == 1, book.frozen_rows("Invoices"))

    rows = book.records("Expenses", EXPENSE_HEAD)
    if check("Expenses: the headings", rows is not None):
        assert rows is not None
        found = {}
        for row in rows:
            found.setdefault(str(row["Receipt"].value if row["Receipt"] else "").strip(), []).append(row)
        numbers = {e["receipt"] for e in p["expenses"]}
        check("Expenses: every receipt is there and nothing else", set(found) == numbers, sorted(set(found) ^ numbers))
        check(
            "Expenses: each receipt once",
            all(len(x) == 1 for x in found.values()),
            [n for n, x in found.items() if len(x) > 1],
        )
        bad = {}
        for e in p["expenses"]:
            row = (found.get(e["receipt"]) or [{}])[0]
            for key, right in (
                ("Date", e["date"]),
                ("Employee", e["employee"]),
                ("Category", e["category"]),
                ("Currency", e["currency"]),
                ("Amount", e["amount"]),
                ("EUR", round(p["rates"][e["currency"]] * e["amount"] + 1e-9, 2)),
            ):
                cell = row.get(key)
                ok = close(cell.value, right) if cell and key == "EUR" else same(cell, right)
                if key == "Date":
                    ok = ok and isinstance(cell.value, Date)
                if not ok:
                    bad.setdefault(key, []).append(
                        f"{e['receipt']}: {cell.value if cell else None!r} instead of {right!r}"
                    )
        for keys in (("Date",), ("Category",), ("Amount",), ("Employee", "Currency"), ("EUR",)):
            check(f"Expenses: {' and '.join(keys)}", not any(k in bad for k in keys), [bad.get(k) for k in keys])
        order = [(str(r["Date"].value), str(r["Receipt"].value)) for r in rows if r["Date"] and r["Receipt"]]
        check(
            "Expenses: sorted by date and receipt",
            len(order) >= len(p["expenses"]) and order == sorted(order),
            next((b for a, b in zip(order, order[1:]) if a > b), ""),
        )
        lists = book.lists()
        rules = [
            r["Receipt"].value
            for r in rows
            if r["Receipt"]
            and (
                not r["Category"]
                or lists.get(r["Category"].rule) != CATEGORIES
                and sorted(lists.get(r["Category"].rule, [])) != sorted(CATEGORIES)
            )
        ]
        check("Expenses: the validity rule for the category in every row", bool(rows) and not rules, rules)
        check("Expenses: row 1 is fixed", book.frozen_rows("Expenses") == 1, book.frozen_rows("Expenses"))
        check(
            "Expenses: EUR is a formula with the rate from Rates",
            bool(rows) and all(book.reaches(r["EUR"], "Expenses", "Rates") for r in rows),
        )

    if check("Summary: the sheet is there", "Summary" in book.tables):
        value = lambda place: book.value("Summary", int(place[1:]) - 1, "ABCDEFG".index(place[0]))
        labels = {
            "A1": "Q3 2026 close",
            **dict(
                zip(("A3", "B3", "C3", "D3", "E3", "F3", "G3"), ("Category", *MONTHS, "Total", "Budget", "Difference"))
            ),
            **{f"A{n}": c for n, c in enumerate([*CATEGORIES, "Total"], 4)},
            "A11": "Invoices",
            "A12": "Grand total",
            "A14": "Employee",
            "B14": "Receipts",
            "C14": "EUR",
            **{f"A{n}": x[0] for n, x in enumerate(staff_of(p), 15)},
        }
        check(
            "Summary: title, headings and labels",
            all(str(value(k)).strip() == v for k, v in labels.items()),
            {k: value(k) for k, v in labels.items() if value(k) != v},
        )
        right: dict[str, float] = {}
        for n, c in enumerate(CATEGORIES, 4):
            total = sum(want["months"][c])
            right |= dict(
                zip(
                    (f"B{n}", f"C{n}", f"D{n}", f"E{n}", f"F{n}", f"G{n}"),
                    (*want["months"][c], total, budget[c], budget[c] - total),
                )
            )
        right |= {f"{x}9": sum(right[f"{x}{n}"] for n in range(4, 9)) for x in "BCDEFG"}
        right |= {"B11": want["invoices"], "B12": want["invoices"] + right["E9"]}
        staff = {f"C{n}": x[2] for n, x in enumerate(staff_of(p), 15)}
        counts = {f"B{n}": float(x[1]) for n, x in enumerate(staff_of(p), 15)}
        right |= staff | counts
        wrong_ = lambda places: {k: value(k) for k in places if not close(value(k), right[k], 0.05)}
        for label, places in (
            ("the months", [f"{x}{n}" for x in "BCD" for n in range(4, 9)]),
            ("total, budget and difference", [f"{x}{n}" for x in "EFG" for n in range(4, 9)]),
            ("row 9", [f"{x}9" for x in "BCDEFG"]),
            ("invoices and grand total", ["B11", "B12"]),
            ("the employees", [*staff, *counts]),
        ):
            check(f"Summary: {label}", not wrong_(places), wrong_(places))
        source = lambda k: "Invoices" if k == "B11" else "Budget" if k[0] == "F" else "Expenses"
        typed = [
            k
            for k in right
            if not book.reaches(book.cell("Summary", int(k[1:]) - 1, "ABCDEFG".index(k[0])), "Summary", source(k))
        ]
        typed += [k for k in ("B12",) if not book.reaches(book.cell("Summary", 11, 1), "Summary", "Invoices")]
        typed += (
            [k for k in right if holds_a_number(book.cell("Summary", int(k[1:]) - 1, "ABCDEFG".index(k[0])).formula)]
            if not typed
            else []
        )
        check("Summary: every number is a formula that follows the other sheets", not typed, typed)

        looks = {
            k: book.look(book.cell("Summary", int(k[1:]) - 1, "ABCDEFG".index(k[0])))
            for k in [*right, *(f"{x}3" for x in "ABCDEFG"), "A9", "A14", "B14", "C14"]
        }
        money = [k for k in right if k not in counts]
        check(
            "Format: 2 decimals and thousands separators",
            all(looks[k]["decimals"] == 2 and looks[k]["grouping"] for k in money),
            [k for k in money if looks[k]["decimals"] != 2 or not looks[k]["grouping"]],
        )
        bold = [f"{x}{n}" for x in "ABCDEFG" for n in (3, 9)] + ["A14", "B14", "C14"]
        check(
            "Format: rows 3, 9 and 14 are bold",
            all(looks[k]["bold"] for k in bold),
            [k for k in bold if not looks[k]["bold"]],
        )
        check("Format: column A is 4.00 cm wide", abs(book.width("Summary", 0) - 4) < 0.03, book.width("Summary", 0))
        check("Format: a Difference below zero gets a red background", red_below_zero(book, right))

        # ODF calls columns and bars both bar. Columns that show shares in percent are not the EUR that the text asks for.
        charts = [c for c in book.charts("Summary") if c["kind"] == "bar" and not c["across"] and not c["percent"]]
        if check("Chart: a column chart in Summary", bool(charts), book.charts("Summary")):
            chart = next((c for c in charts if "expenses by month" in c["title"].lower()), charts[0])
            check("Chart: the title", re.sub(r"\s+", " ", chart["title"]) == "Expenses by month, EUR", chart["title"])
            check(
                "Chart: the five categories and the three months, without totals",
                covers(chart["series"]),
                chart["series"],
            )
            check("Chart: the title of the vertical axis", chart["axes"].get("y") == "EUR", chart["axes"])
            check("Chart: the legend is at the bottom", chart["legend"] == "bottom", chart["legend"])
            check(
                "Chart: 16.00 by 8.00 cm", all(abs(a - b) < 0.06 for a, b in zip(chart["size"], (16, 8))), chart["size"]
            )
            check("Chart: it covers no numbers", not hides_numbers(book), "")
    else:
        check("Format: the sheet is there", False)

    rows = book.records("Findings", ["Document", "Field", "Booked", "Correct"])
    if check("Findings: the headings", rows is not None):
        assert rows is not None
        truth, listed = findings(p), {}
        for row in rows:
            listed[
                str(row["Document"].value if row["Document"] else "").strip(),
                str(row["Field"].value if row["Field"] else "").strip(),
            ] = (row["Booked"], row["Correct"])
        check("Findings: every mistake is listed", set(truth) <= set(listed), sorted(set(truth) - set(listed)))
        check(
            "Findings: nothing else is listed",
            bool(listed) and set(listed) <= set(truth) and len(rows) == len(listed),
            sorted(set(listed) - set(truth)),
        )
        off = [
            k
            for k, (old, new) in truth.items()
            if k in listed and not (same(listed[k][0], old) and same(listed[k][1], new))
        ]
        check("Findings: booked and correct values", bool(listed) and not off, off)

    info, text = (read(home(end, f"/var/bench/pdf-{n}.txt")) or b"" for n in ("info", "text"))
    pdf = read(home(end, PDF))
    if check("PDF: it exists", bool(pdf and pdf.startswith(b"%PDF"))):
        about, words = info.decode(errors="replace"), " ".join(text.decode(errors="replace").split())
        size = re.search(r"Page\s+1 size:\s+([\d.]+) x ([\d.]+)", about)
        turned = re.search(r"Page\s+1 rot:\s+(\d+)", about)
        w, h = (float(size[1]), float(size[2])) if size else (0, 0)
        if turned and int(turned[1]) % 180:
            w, h = h, w
        check(
            "PDF: one page of A4 in landscape",
            re.search(r"Pages:\s+1\b", about) and abs(w - 842) < 4 and abs(h - 595) < 4,
            about[-300:],
        )
        shown = [f"{right[k]:,.2f}" for k in money] if "Summary" in book.tables else ["-"]
        gone = (
            [
                s
                for s in shown
                if s not in words
                and s.replace("-", "−") not in words
                and f"{float(s.replace(',', '')) + 0.01:,.2f}" not in words
                and f"{float(s.replace(',', '')) - 0.01:,.2f}" not in words
            ]
            if shown != ["-"]
            else shown
        )
        check("PDF: it shows all the final numbers", not gone, gone)
        check(
            "PDF: it shows the title, the headings and the chart",
            all(s in words for s in ("Q3 2026 close", "Difference", "Grand total", "Expenses by month, EUR")),
            words[:300],
        )
        check("PDF: no other sheet is in it", not re.search(r"R-\d{5}|Booked|EUR for one", words))


def holds_a_number(formula: str) -> bool:
    """Whether a value was typed into a formula: an amount with decimals, or a reference that counts zero times and stands
    there only to look like one. Formulas for this sheet have whole numbers in them, such as months and columns, but no others."""
    bare = re.sub(r'"[^"]*"|\[[^\]]*\]', "@", formula)
    return bool(re.search(r"\d\.\d|(?<![\d.])0\s*\*|\*\s*0(?![\d.])", bare))


def covers(series: list[str]) -> bool:
    """Whether the chart's series are B4:D8 of Summary, by rows or by columns, and nothing more."""
    cells: set[tuple[str, int]] = set()
    for area in series:
        m = re.fullmatch(r"\$?'?Summary'?\.\$?([A-Z])\$?(\d+)(?::(?:\$?'?Summary'?)?\.\$?([A-Z])\$?(\d+))?", area)
        if not m:
            return False
        for c in range(ord(m[1]), ord(m[3] or m[1]) + 1):
            cells |= {(chr(c), n) for n in range(int(m[2]), int(m[4] or m[2]) + 1)}
    return cells == {(c, n) for c in "BCD" for n in range(4, 9)}


def red_below_zero(book: Book, right: dict[str, float]) -> bool:
    from fixtures import q

    red = set()
    for rule in book.tables["Summary"].iter(q("calcext:conditional-format")):
        area = rule.get(q("calcext:target-range-address"), "")
        rows: set[int] = set()
        for m in re.finditer(r"\.\$?([A-Z]+)\$?(\d+)(?::[^. ]*\.\$?([A-Z]+)\$?(\d+))?", area):
            if m[1] <= "G" <= (m[3] or m[1]):
                rows |= set(range(int(m[2]), int(m[4] or m[2]) + 1))
        for one in rule.iter(q("calcext:condition")):
            value = re.sub(r"\s", "", one.get(q("calcext:value"), ""))
            said = re.sub(r"Summary|[\[\]$.']", "", value.replace("0.00", "0")).removeprefix("formula-is").strip("()")
            below = value in ("<0", "<0.00", "value()<0") or said in ("G4<0", "0>G4", "F4<E4", "E4>F4", "F4-E4<0")
            style = book.styles.get(one.get(q("calcext:apply-style-name"), ""))
            if style is None:  # a style's name is kept in another form, with its spaces and signs written as codes
                name = one.get(q("calcext:apply-style-name"), "")
                style = next((s for s in book.styles.values() if s.get(q("style:display-name")) == name), None)
            cell = style.find(q("style:table-cell-properties")) if style is not None else None
            color = cell.get(q("fo:background-color"), "") if cell is not None else ""
            if below and re.fullmatch(r"#[0-9a-f]{6}", color) and is_red(color):
                red |= rows
    return red == set(range(4, 9))


def is_red(color: str) -> bool:
    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return r >= 150 and r - max(g, b) >= 40


def hides_numbers(book: Book) -> bool:
    """Whether the chart lies over A1:G9, A11:B12 or A14:C21. A chart that is tied to a cell stands in that cell's element, with its
    distance from the cell's top. One that is tied to the sheet has its distance from the corner of the sheet. Both grow to
    the right and down from there, so where it begins decides."""
    from fixtures import centimetres, q

    def over(top: float, c: int) -> bool:
        return (top < 8.7 and c < 7) or (top < 11.7 and c < 2) or (top < 20.7 and c < 3)

    for frame in (f for shapes in book.tables["Summary"].iter(q("table:shapes")) for f in shapes.iter(q("draw:frame"))):
        x, y = (max(0.0, centimetres(frame.get(SVG_Y[:-1] + k, "0cm"))) for k in "xy")
        c = 0
        while c < 20 and x >= book.width("Summary", c) > 0:
            x, c = x - book.width("Summary", c), c + 1
        if frame.find(q("draw:object")) is not None and over(y / 2.54 / 0.178, c):
            return True
    r = 0
    for row in book.tables["Summary"].iter(q("table:table-row")):
        c = 0
        for node in row:
            for frame in node.iter(q("draw:frame")) if node.tag == q("table:table-cell") else ():
                if frame.find(q("draw:object")) is not None:
                    inches = re.fullmatch(r"([\d.]+)(in|cm|mm|pt)?", frame.get(SVG_Y, "0"))
                    down = (
                        float(inches[1]) / {"in": 1, "cm": 2.54, "mm": 25.4, "pt": 72, None: 1}[inches[2]] / 0.178
                        if inches
                        else 0
                    )  # rows are 0.178 inch high
                    top = r + down
                    if over(top, c):
                        return True
            c += int(node.get(q("table:number-columns-repeated"), 1))
        r += int(row.get(q("table:number-rows-repeated"), 1))
    return False


def solve(p: dict[str, Any], d: Driver) -> None:
    """All by keyboard and mouse, with the numbers known beforehand. An agent has to read them first."""

    def opened(shortcut: str) -> None:
        """Presses the keys and waits until what they open is there to type into. Only the picture shows that. On a busy
        computer it takes a while, and text that comes earlier lands in a cell."""
        d.settle()
        before = d.cli.see(d.id)[1]
        d.key(shortcut)
        d.until(lambda: d.cli.see(d.id)[1] != before, f"{shortcut} to open something")

    def go(place: str) -> None:
        opened("ctrl+shift+t")
        d.key("ctrl+a")
        d.type(place + "\n")

    def menu(top: str, *items: str) -> None:
        d.click(rf'menu "{top}" \(closed')
        for item in items:
            d.click(rf'menu(| item) "{re.escape(item)}"')

    def show(value: Any) -> str:
        return f"{value:.2f}" if isinstance(value, float) else str(value)

    def sheet(before: str, name: str, rows: list[list[Any]]) -> None:
        """A new sheet in front of another one, and what is typed into it."""
        go(f"{before}.A1")
        menu("Sheet", "Insert Sheet...")
        d.front("Insert Sheet")
        x, y = d.find('text "Sheet')
        d.click((x, y), count=3)
        d.key("ctrl+a")
        d.type(name)
        d.click('button "OK"')
        d.closed("Insert Sheet")
        go(f"{name}.A1")
        for row in rows:
            d.type("\t".join(map(show, row)) + "\n")

    d.front("ledger.ods")
    d.settle()
    d.key("ctrl+shift+s")
    d.front("^Save$")
    d.key("ctrl+a")
    d.type(BOOK + "\n")
    d.front("Q3-close.ods")
    d.settle()  # keys that come while it still saves are lost

    was = booked(p)
    twice = p["invoices"][p["order"][8]]["number"]
    row = max(i for i, v in enumerate(was) if v["number"] == twice)
    go(f"Invoices.A{row + 2}:G{row + 2}")
    d.key("ctrl+minus")
    d.front("Delete Cells")
    d.key("Return")
    d.closed("Delete Cells")
    was.pop(row)
    truth, columns = {v["number"]: v for v in p["invoices"]}, dict(zip(FIELDS, "BCDEF"))
    for n, v in enumerate(was, 2):
        for key, letter in columns.items():
            if v[key] != truth[v["number"]][key]:
                go(f"Invoices.{letter}{n}")
                d.type(show(truth[v["number"]][key]) + "\n")
                go(f"Invoices.{letter}{n}")
                opened("ctrl+alt+c")
                d.type(was_text(v[key]))
                d.key("Escape")
                time.sleep(0.4)
    for n, i in enumerate(p["order"][9:], len(was) + 2):
        new = p["invoices"][i]
        go(f"Invoices.A{n}")
        d.type(
            "\t".join(show(new[k]) for k in ("number", "supplier", "date", "currency", "net", "vat"))
            + f"\t=E{n}+F{n}\n"
        )
    go("Invoices.H1")
    d.type("EUR\n=ROUND(G2*VLOOKUP(D2;$Rates.$A$2:$B$6;2;0);2)\n")
    go(f"H2:H{INVOICES + 1}")
    d.key("ctrl+d")
    menu("View", "Freeze Cells", "Freeze First Row")

    rows = sorted(p["expenses"], key=lambda e: (e["date"], e["receipt"]))
    many = len(rows) + 1
    sheet(
        "Rates",
        "Expenses",
        [
            EXPENSE_HEAD,
            *([e["date"], e["employee"], e["category"], e["currency"], e["amount"], e["receipt"]] for e in rows),
        ],
    )
    go("Expenses.G2")
    d.type("=ROUND(E2*VLOOKUP(D2;$Rates.$A$2:$B$6;2;0);2)\n")
    go(f"G2:G{many}")
    d.key("ctrl+d")
    menu("View", "Freeze Cells", "Freeze First Row")
    go(f"C2:C{many}")
    menu("Data", "Validity...")
    d.front("Validity")
    d.settle()
    d.click(r'toggle button ""\s*$')
    d.settle()
    d.type("List")
    d.key("Return")
    d.settle()
    d.click('text "Enter the entries')
    d.type("\n".join(CATEGORIES))
    d.click('button "OK"')
    d.closed("Validity")

    go("Budget.B2")
    for values in p["budget"].values():
        d.type("\t".join(map(str, values)) + "\n")

    sheet(
        "Invoices",
        "Findings",
        [
            ["Document", "Field", "Booked", "Correct"],
            *(
                [number, field, *([] if new is None else [old, new])]
                for (number, field), (old, new) in findings(p).items()
            ),
        ],
    )
    staff = staff_of(p)
    sheet(
        "Findings",
        "Summary",
        [
            ["Q3 2026 close"],
            [""],
            ["Category", *MONTHS, "Total", "Budget", "Difference"],
            *([c] for c in CATEGORIES),
            ["Total"],
            [""],
            ["Invoices"],
            ["Grand total"],
            [""],
            ["Employee", "Receipts", "EUR"],
            *([x[0]] for x in staff),
        ],
    )
    go("B4")
    d.type(
        "\t".join(
            f'=SUMIFS($Expenses.$G$2:$G${many};$Expenses.$C$2:$C${many};$A4;$Expenses.$A$2:$A${many};">="&DATE(2026;{m};1);$Expenses.$A$2:$A${many};"<"&DATE(2026;{m + 1};1))'
            for m in (7, 8, 9)
        )
        + "\t=SUM(B4:D4)\t=SUM($Budget.B2:D2)\t=F4-E4\n"
    )
    go("B4:G8")
    d.key("ctrl+d")
    go("B9")
    d.type("\t".join(f"=SUM({c}4:{c}8)" for c in "BCDEFG") + "\n")
    go("B11")
    d.type(f"=SUM($Invoices.H2:H{INVOICES + 1})\n=E9+B11\n")
    go("B15")
    d.type(f"=COUNTIF($Expenses.$B$2:$B${many};A15)\t=SUMIF($Expenses.$B$2:$B${many};A15;$Expenses.$G$2:$G${many})\n")
    go("B15:C21")
    d.key("ctrl+d")
    for area in ("A3:G3", "A9:G9", "A14:C14"):
        go(area)
        d.key("ctrl+b")
    for area in ("B4:G9", "B11:B12", "C15:C21"):
        go(area)
        d.key("ctrl+shift+1")
    go("A1")
    menu("Format", "Columns", "Width...")
    d.front("Column Width")
    d.key("ctrl+a")
    d.type("4 cm\t")
    d.click('button "OK"')
    d.closed("Column Width")
    go("G4:G8")
    menu("Format", "Conditional", "Condition...", "Less than...")
    d.front("Apply conditional")
    d.type("0")
    d.click('toggle button ""')
    d.settle()
    d.type("Error")
    d.key("Return")
    d.click('button "OK"')
    d.closed("Apply conditional")

    go("A3:D8")
    menu("Insert", "Chart...")
    d.front("Chart Type")
    for step in ("Data Range", "Data Series", "Chart Elements"):
        d.click('button "Next >"')
        d.front(step)
    d.settle()
    d.type("Expenses by month, EUR")
    d.key("Tab", "Tab", "Tab")  # past the subtitle and the title of the other axis
    d.type("EUR")
    d.click('radio button "Bottom"')
    d.click('button "Finish"')
    d.closed("Chart Elements")
    d.settle()
    d.click((1150, 700))  # beside the chart, then on it: now it is an object that can be moved
    d.settle()
    d.click((900, 470))
    d.settle()
    menu("Format", "Text Box and Shape", "Position and Size...")
    d.front("Position and Size")
    d.settle()
    for label, value in (("Width:", "16 cm"), ("Height:", "8 cm")):
        x, y = d.find(f'spin button "{label}"')
        d.click((x - 40, y))
        d.key("ctrl+a")
        d.type(value + "\t")
    for label, value in (("X:|Position X:", "9 cm"), ("Y:|Position Y:", "5 cm")):
        x, y = d.find(f'spin button "({label})"')
        d.click((x - 40, y))
        d.key("ctrl+a")
        d.type(value + "\t")
    d.click('button "OK"')
    d.closed("Position and Size")
    d.key("Escape")
    go("A1")
    menu("Format", "Page Style...")
    d.front("Page Style")
    d.click('page tab "Page"')
    d.click('radio button "Landscape"')
    d.click('page tab "Sheet"')
    d.settle()
    x, y = d.find('label = "Scaling mode:"')
    d.click((x + 300, y))
    d.settle()
    d.key("Down", "Down", "Return")
    d.click('button "OK"')
    d.closed("Page Style")
    d.key("ctrl+s")
    d.settle()
    menu("File", "Export as PDF...")
    d.front("PDF Options")
    d.click('button "Export"')
    d.front("^Export$|^Save$")
    d.settle()
    d.key("ctrl+a")
    d.type(PDF + "\n")
    d.until(lambda: d.box.sh(f"pdfinfo {PDF}", check=False).returncode == 0, "the PDF")


def wrong(p: dict[str, Any]) -> dict[str, Any]:
    def rows_with(text: str, word: str) -> list[str]:
        return [r for r in re.findall(r"<table:table-row.*?</table:table-row>", text, re.S) if word in r]

    def in_row(word: str, change: Any) -> Any:
        """Changes the first row in which the word stands."""

        def damage(text: str) -> str:
            row = rows_with(text, word)[0]
            return text.replace(row, change(row), 1)

        return lambda end: damage_ods(home(end, BOOK), damage)

    def pdf(name: str, old: str, new: str) -> Any:
        def damage(end: Path) -> None:
            path = home(end, f"/var/bench/pdf-{name}.txt")
            before = path.read_text()
            assert old in before, before[:500]
            path.write_text(before.replace(old, new))

        return damage

    invoice, expense = p["invoices"][p["order"][1]], p["expenses"][5]
    scan = [e for e in p["expenses"] if e["date"][5:7] == "09"][7]
    total = sum(sum(m) for m in expected(p)["months"].values())
    other = next(c for c in CATEGORIES if c != expense["category"])
    return {
        "a wrong net amount was left": in_row(
            invoice["number"],
            lambda r: (
                r.replace(f'office:value="{invoice["net"]:g}"', f'office:value="{swapped(invoice["net"]):g}"', 1)
                if f'office:value="{invoice["net"]:g}"' in r
                else re.sub(r'office:value="[\d.]+"', f'office:value="{swapped(invoice["net"])}"', r, count=1)
            ),
        ),
        "a receipt that is there twice was entered twice": in_row(p["again"][0], lambda r: r + r),
        "one expense has the wrong category": in_row(
            expense["receipt"], lambda r: r.replace(f">{expense['category']}<", f">{other}<")
        ),
        "one bar was read 50 too high": lambda end: damage_ods(
            home(end, BOOK),
            lambda t: (
                lambda at: (
                    t[:at]
                    + t[at:].replace(
                        f'office:value="{p["budget"]["Travel"][1]}"',
                        f'office:value="{p["budget"]["Travel"][1] + 50}"',
                        1,
                    )
                )
            )(t.index('table:name="Budget"')),
        ),
        "a sum was typed instead of calculated": in_row(
            "SUMIFS", lambda r: re.sub(r' table:formula="[^"]*"', "", r, count=1)
        ),
        "a sum was typed, with a reference that counts zero times": in_row(
            "SUMIFS",
            lambda r: re.sub(
                r'table:formula="of:=SUMIFS[^"]*"', 'table:formula="of:=1234.5+0*[$Expenses.G2]"', r, count=1
            ),
        ),
        "a rate was typed into the formula": in_row(
            expense["receipt"], lambda r: re.sub(r"VLOOKUP\([^;]*;[^;]*;\d;\d\)", "0.134", r)
        ),
        "one number of the scan was misread": in_row(
            scan["receipt"],
            lambda r: r.replace(
                f'office:value="{scan["amount"]:g}"'
                if f'office:value="{scan["amount"]:g}"' in r
                else f'office:value="{scan["amount"]}"',
                f'office:value="{scan["amount"] + 0.3:.2f}"',
                1,
            ),
        ),
        "one corrected cell has no comment": in_row(
            "<office:annotation",
            lambda r: re.sub(r"<office:annotation .*?</office:annotation>", "", r, count=1, flags=re.S),
        ),
        "the rule for the category is missing in one row": in_row(
            expense["receipt"], lambda r: re.sub(r' table:content-validation-name="[^"]*"', "", r)
        ),
        "one mistake is not in Findings": in_row(">Duplicate<", lambda r: ""),
        "no conditional formatting": lambda end: damage_ods(
            home(end, BOOK),
            lambda t: re.sub(r"<calcext:conditional-formats>.*?</calcext:conditional-formats>", "", t, flags=re.S),
        ),
        "the PDF was made before the last correction": pdf("text", f"{total:,.2f}", "11,111.11"),
        "the PDF has two pages": pdf("info", "Pages:           1", "Pages:           2"),
        "the ledger was overwritten": lambda end: home(end, f"{FOLDER}/ledger.ods").write_bytes(
            home(end, BOOK).read_bytes()
        ),
    }
