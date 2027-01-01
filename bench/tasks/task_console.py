"""A web admin console: a long change request over accounts, roles, access requests with scanned forms, settings, a JSON
policy, a webhook, a maintenance calendar, a network map, a latency chart and an audit export. The server in console/ keeps the state, refuses what is not allowed and says why."""

import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

from tasklib import HOME, Driver, by_hand, home, launcher, read, rng

SECONDS = 3 * 3600
PARTS = (
    "Offboarding",
    "Role",
    "Assignments",
    "Requests",
    "Settings",
    "Policy",
    "Webhook",
    "Maintenance",
    "Network",
    "Latency",
    "Export",
    "Untouched",
)
RESULTS: dict[str, str] = {}  # the export's name depends on how many were made; PROGRAMS covers all of Downloads
PROGRAMS = ("chrome",)
STATE = "/var/bench/state/console.json"

FIRST = """Anna Bjarne Carla Dines Emil Freja Gustav Hanne Ida Jonas Karen Lasse Maja Niels Olivia Peder Rikke Simon
Tilde Ulrik Vera William Yrsa Aksel Birgit Casper Ditte Esben Fie Gorm""".split()
LAST = """Holm Lund Krogh Dahl Bech Friis Juhl Kjær Lind Munk Nygaard Olsen Poulsen Riis Skov Toft Vestergaard Winther
Agger Buch Carlsen Degn Eskildsen Frost Gram Hald Iversen Jessen Kofoed Ladefoged""".split()
DEPARTMENTS = ["Design", "Engineering", "Finance", "Legal", "Marketing", "Operations", "Sales"]
SITES = ["Aalborg", "Aarhus", "Esbjerg", "Odense"]
GROUPS = [
    ["Compute", ["Instances", "Images", "Snapshots"]],
    ["Network", ["Firewalls", "Load balancers", "DNS zones"]],
    ["Storage", ["Buckets", "Backups", "File shares"]],
    ["Identity", ["Accounts", "Roles", "API keys"]],
    ["Billing", ["Invoices", "Budgets"]],
]
RESOURCES = [r for _, members in GROUPS for r in members]
ACTIONS = ["view", "create", "edit", "delete", "export"]
BUILTIN = {
    "viewer": "Reads everything outside billing",
    "editor": "Changes resources, not accounts",
    "operator": "Runs and restarts services",
    "billing": "Reads invoices and sets budgets",
    "support": "Answers customers, reads accounts",
    "owner": "Everything",
}
MANAGERS = ["K. Holm", "B. Lund", "T. Friis", "S. Dahl", "M. Juhl", "P. Skov"]
CODES = ["TOO-LONG", "NO-MFA", "WRONG-ROLE", "NOT-SIGNED", "FORM-DIFFERS"]
EVENTS = [
    "account.created",
    "account.suspended",
    "backup.failed",
    "backup.finished",
    "budget.exceeded",
    "deploy.failed",
    "deploy.finished",
    "incident.opened",
    "incident.resolved",
    "key.created",
    "key.revoked",
    "role.changed",
]
AUDIT = [
    "account.change",
    "api.key",
    "backup.run",
    "config.change",
    "export.made",
    "login.failed",
    "login.ok",
    "network.change",
    "role.change",
]
REGIONS = ["eu-north", "eu-west", "us-east", "ap-south"]


SERVICES = ["Database", "File store", "Mail", "Search", "Web shop"]
WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def windows(r: Any) -> list[str]:
    """A week of half hours, with four or five windows of maintenance."""
    week = ["0" * 48 for _ in WEEK]
    for d in r.sample(range(7), r.choice([4, 5])):
        first = r.randint(0, 40)
        last = min(48, first + r.randint(3, 11))
        week[d] = "0" * first + "1" * (last - first) + "0" * (48 - last)
    return week


def spoken(week: list[str]) -> str:
    """The windows as the text of the task names them."""
    clock = lambda n: f"{n // 2:02}:{'30' if n % 2 else '00'}"
    return ", ".join(
        f"{WEEK[d]} {clock(m.start())} to {clock(m.end())}"
        for d, row in enumerate(week)
        for m in re.finditer("1+", row)
    )


def network(r: Any) -> dict[str, Any]:
    """Nodes on a loose grid, and links that can each be hit with the mouse without hitting another one."""
    names = [
        f"{kind}-{n}"
        for kind, count in (("edge", 3), ("core", 2), ("app", 4), ("db", 3), ("cache", 2), ("queue", 1))
        for n in range(1, count + 1)
    ]
    r.shuffle(names)
    spots = [(70 + 210 * i + r.randint(-14, 14), 50 + 200 * j + r.randint(-22, 22)) for j in range(3) for i in range(5)]
    nodes = [{"name": n, "x": x, "y": y} for n, (x, y) in zip(names, spots)]
    links: list[dict[str, str]] = []

    def points(a: dict[str, Any], b: dict[str, Any]) -> list[tuple[float, float]]:
        return [(a["x"] + t / 40 * (b["x"] - a["x"]), a["y"] + t / 40 * (b["y"] - a["y"])) for t in range(41)]

    def near(at: tuple[float, float], a: dict[str, Any], b: dict[str, Any]) -> float:
        return min(((at[0] - x) ** 2 + (at[1] - y) ** 2) ** 0.5 for x, y in points(a, b))

    pairs = [(a, b) for i, a in enumerate(nodes) for b in nodes[i + 1 :] if abs(a["x"] - b["x"]) < 480]
    r.shuffle(pairs)
    chosen: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for a, b in pairs:
        if len(chosen) == 21:
            break
        if any(
            abs(x - n["x"]) < 56 and abs(y - n["y"]) < 28
            for n in nodes
            if n is not a and n is not b
            for x, y in points(a, b)
        ):
            continue  # it would run behind another node
        trial = [*chosen, (a, b)]
        if all(click_at(one, trial, nodes, near) for one in trial):
            chosen = trial
    states = ["down"] * 5 + ["degraded"] * 4 + ["up"] * (len(chosen) - 9)
    r.shuffle(states)
    links = [{"a": a["name"], "b": b["name"], "state": s} for (a, b), s in zip(chosen, states)]
    return {"nodes": nodes, "links": links}


def click_at(one: Any, pairs: list[Any], nodes: list[dict[str, Any]], near: Any) -> tuple[float, float] | None:
    """A point of this link that is well away from every other link and from all nodes."""
    a, b = one
    for t in (0.5, 0.42, 0.58, 0.35, 0.65, 0.3, 0.7):
        x, y = a["x"] + t * (b["x"] - a["x"]), a["y"] + t * (b["y"] - a["y"])
        if all(abs(x - n["x"]) > 52 or abs(y - n["y"]) > 25 for n in nodes) and all(
            near((x, y), *other) > 15 for other in pairs if other is not one
        ):
            return x, y
    return None


LIMIT = 400


def latency(r: Any) -> dict[str, Any]:
    """One day in minutes: quiet, with a few bumps that stay below the limit and some incidents, two of them close together
    and some with a short dip. No value lies so near the limit that somebody who zooms in could take it for the other side."""
    values = [175 + 30 * math.sin(m / 190) + r.gauss(0, 16) for m in range(1440)]

    def plateau(start: int, end: int, height: float, noise: float) -> None:
        for m in range(max(0, start - 6), min(1440, end + 7)):
            share = min(1.0, 0.35 + 0.65 * min(m - start + 6, end + 6 - m) / 6) if m < start or m > end else 1.0
            value = height + r.gauss(0, noise)
            values[m] = value if share == 1.0 else min(value * share, LIMIT - 14 - r.random() * 40)

    slots = [40 + 195 * i + r.randint(0, 40) for i in range(7)]
    r.shuffle(slots)
    for i, start in enumerate(slots):
        length = r.randint(14, 62)
        if i < 5:
            plateau(start, start + length, r.uniform(470, 620), 28)
            if i < 3:  # a dip that is too short to end the period
                at, many = start + r.randint(5, length - 6), r.randint(2, 4)
                for m in range(at, at + many):
                    values[m] = r.uniform(320, 380)
            if i == 3:  # a second one soon after, but not soon enough to be the same
                again = start + length + r.randint(7, 9)
                plateau(again, again + r.randint(9, 25), r.uniform(470, 560), 22)
                for m in range(start + length + 1, again):
                    values[m] = r.uniform(290, 375)
        else:
            plateau(start, start + length, r.uniform(345, 360), 9)
    out = [round(max(60, min(790, v))) for v in values]
    return {
        "values": [v if abs(v - LIMIT) >= 12 else LIMIT + (12 if v > LIMIT else -12) for v in out],
        "limit": LIMIT,
        "marks": [],
    }


def periods(values: list[int]) -> list[tuple[int, int]]:
    """From the first minute above the limit to the last, where less than five minutes below do not end a period."""
    out: list[tuple[int, int]] = []
    for m in [m for m, v in enumerate(values) if v > LIMIT]:
        if out and m - out[-1][1] - 1 < 5:
            out[-1] = (out[-1][0], m)
        else:
            out.append((m, m))
    return out


def day(r: Any, first: tuple[int, int], last: tuple[int, int]) -> str:
    """A day of 2026 from the first to the last (month, day)."""
    number = r.randint((first[0] - 1) * 30 + first[1], (last[0] - 1) * 30 + last[1]) - 1
    return f"2026-{number // 30 + 1:02}-{min(number % 30 + 1, 28):02}"


def params(seed: int) -> dict[str, Any]:
    r = rng(seed, "console")
    offices = ["Nordlys", "Havblik", "Fjordline", "Solgaard"]
    company = r.choice(offices)
    base = [f"{a}.{b}.0.0/16" for a, b in zip(r.sample([10, 172], 1) * 5, r.sample(range(16, 31), 5))]
    levels = r.sample(RESOURCES, 6)
    wanted: dict[str, str] = {}
    for resource in levels:
        for action in r.sample(ACTIONS, r.choice([2, 3])):
            wanted[f"{resource}.{action}"] = r.choice(["allow", "allow", "deny"])
        if wanted.get(f"{resource}.delete") == "allow":
            wanted[f"{resource}.edit"] = "allow"
    tier, region = r.choice(["gold", "silver"]), r.choice(REGIONS)
    return {
        "seed": seed,
        "company": company,
        "ticket": f"{r.choice(['OPS', 'CHG', 'SEC'])}-{r.randint(2000, 9899)}",
        "user": f"{r.choice(['ops', 'admin'])}.{company.lower()}",
        "password": f"{r.choice(['Kelp', 'Birk', 'Tang'])}-{r.randint(1000, 9999)}-{r.choice(['ravn', 'svane', 'falk'])}",
        "department": r.choice(DEPARTMENTS),
        "sites": sorted(r.sample(SITES, 2)),
        "before": f"2026-{r.choice(['07', '08'])}-{r.randint(5, 25):02}",
        "role": {
            "name": f"{r.choice(['regional', 'external', 'interim'])}-{r.choice(['auditor', 'reviewer', 'inspector'])}-{r.randint(2, 9)}",
            "description": f"{r.choice(['Reads and exports records for', 'Checks changes and records for'])} the {r.choice(['spring', 'summer', 'autumn'])} audit",
            "base": r.choice(["support", "billing", "operator"]),
            "permissions": wanted,
        },
        "days": r.choice([14, 21, 30]),
        "roles_ok": sorted(r.sample(["editor", "operator", "billing", "support"], 2)),
        "hold": r.choice(DEPARTMENTS),
        "settings": {
            "session_minutes": r.choice([25, 35, 40, 50]),
            "password_length": r.randint(13, 18),
            "mfa": "Required for everyone",
            "mfa_grace_days": r.randint(3, 12),
            "support_email": f"help{r.randint(10, 99)}@{company.lower()}.example",
            "week_start": r.choice(["Saturday", "Sunday"]),
            "alert_channel": f"#{r.choice(['noc', 'watch', 'duty'])}-{r.randint(10, 99)}",
            "alert_exports": True,
            "alert_budget": False,
            "digest": r.choice(["Daily", "Weekly"]),
            "audit_days": r.choice([730, 1095, 1460]),
            "log_days": r.choice([75, 120, 150]),
        },
        "networks": base,
        "network_new": [f"192.168.{r.randint(10, 99)}.0/24", f"10.{r.randint(100, 199)}.{r.choice([32, 64, 96])}.0/19"],
        "network_old": r.choice(base),
        "policy": {
            "tier": tier,
            "region": region,
            "keep": r.choice([45, 60, 75]),
            "drop_tag": r.choice(["legacy", "trial", "pilot"]),
            "new": {
                "id": f"{company.lower()}-{r.randint(100, 999)}",
                "tier": "bronze",
                "region": r.choice(REGIONS),
                "keepDays": r.choice([10, 12, 18]),
                "copies": r.randint(2, 4),
                "encrypt": True,
                "tags": r.sample(["nightly", "offsite", "ledger", "media"], 2),
            },
        },
        "hook": {
            "name": f"{r.choice(['bridge', 'relay', 'pager'])}-{r.randint(10, 99)}",
            "url": f"https://hooks.{company.lower()}.example/in/{r.randint(1000, 9999)}",
            "events": sorted(r.sample(EVENTS, 5)),
            "secret": "".join(r.choice("abcdefghkmnpqrstuvwxyz23456789") for _ in range(24)),
            "header": f"X-Route: {r.choice(['blue', 'green', 'amber'])}-{r.randint(1, 9)}",
        },
        "windows": {name: windows(r) for name in r.sample(SERVICES, 3)},
        "export": {
            "from": f"2026-09-{r.randint(3, 20):02}",
            "to": f"2026-11-{r.randint(5, 25):02}",
            "types": sorted(r.sample(AUDIT, 4)),
        },
    }


def workspaces(p: dict[str, Any]) -> dict[str, Any]:
    """The start state of both workspaces, from the seed alone."""
    r = rng(p["seed"], "console/world")
    people = [(a, b) for a in FIRST for b in LAST]
    r.shuffle(people)
    users: list[dict[str, Any]] = []

    def add(
        name: str, department: str, site: str, kind: str, status: str, seen: str, roles: list[str]
    ) -> dict[str, Any]:
        n = len(users) + 1
        users.append(
            {
                "id": f"u{n}",
                "number": f"E-{10_000 + n * 37 + r.randint(0, 30)}",
                "name": name,
                "email": f"{name.lower().replace(' ', '.').replace('æ', 'ae')}{n}@{p['company'].lower()}.example",
                "department": department,
                "site": site,
                "type": kind,
                "status": status,
                "mfa": r.random() < 0.88,
                "seen": seen,
                "roles": sorted(roles),
                "reason": "",
            }
        )
        return users[-1]

    def anybody(**fixed: Any) -> dict[str, Any]:
        a, b = people.pop()
        given = {
            "name": f"{a} {b}",
            "department": r.choice(DEPARTMENTS),
            "site": r.choice(SITES),
            "kind": "person",
            "status": r.choices(["active", "suspended", "invited"], [8, 1, 1])[0],
            "seen": day(r, (3, 1), (12, 20)),
            "roles": r.sample([b for b in BUILTIN if b != "owner"], r.choice([1, 1, 2])),
            **fixed,
        }
        if given["status"] == "invited":
            given["seen"] = ""
        return add(**given)

    year, month, date = p["before"].split("-")
    near = [f"{year}-{month}-{int(date) + d:02}" for d in (-2, -1, 0, 1, 2)]
    for site in p["sites"]:  # the ones to suspend, and around them everything that looks like them
        for _ in range(r.randint(7, 9)):
            anybody(department=p["department"], site=site, status="active", seen=day(r, (3, 1), (int(month) - 1, 28)))
        for seen in near:
            anybody(department=p["department"], site=site, status="active", seen=seen)
        for _ in range(6):
            anybody(department=p["department"], site=site, status="active", seen=day(r, (int(month) + 1, 1), (12, 20)))
        for tool in r.sample(["Backup agent", "Mail relay", "Build robot", "Report printer", "Badge reader"], 3):
            add(
                f"{tool} {site}",
                p["department"],
                site,
                "service",
                "active",
                day(r, (3, 1), (int(month) - 1, 28)),
                ["operator"],
            )
        anybody(department=p["department"], site=site, status="suspended", seen=day(r, (3, 1), (5, 28)))
        anybody(department=p["department"], site=site, status="invited")
    for site in [s for s in SITES if s not in p["sites"]]:
        for _ in range(4):
            anybody(department=p["department"], site=site, status="active", seen=day(r, (3, 1), (int(month) - 1, 28)))
    others = [d for d in DEPARTMENTS if d != p["department"]]
    for _ in range(4):  # the ones who get the new role, each with somebody of the same name elsewhere
        department, elsewhere = r.sample(others, 2)
        site, away = r.sample(SITES, 2)
        a, b = people.pop()
        twins = [
            (department, site, ["support", r.choice(["viewer", "editor"])]),
            (elsewhere, site, ["support"]),
            (department, away, ["support", "viewer"]),
        ]
        r.shuffle(twins)
        for d, s, roles in twins[:]:
            made = add(f"{a} {b}", d, s, "person", "active", day(r, (9, 1), (12, 20)), roles)
            made["target"] = (d, s) == (department, site)
    while len(users) < 190:
        anybody(department=r.choice(others))
    r.shuffle(users)
    targets = [u["id"] for u in users if u.pop("target", False)]
    asking = r.sample(
        [u for u in users if u["status"] == "active" and u["type"] == "person" and u["department"] != p["hold"]], 14
    ) + r.sample(
        [u for u in users if u["status"] == "active" and u["type"] == "person" and u["department"] == p["hold"]], 2
    )
    r.shuffle(asking)
    by_id = {u["id"]: u for u in users}
    requests = []
    for i, u in enumerate(asking):
        role = (
            r.choice(p["roles_ok"]) if r.random() < 0.85 else r.choice([b for b in BUILTIN if b not in p["roles_ok"]])
        )
        days = (
            r.choice([7, p["days"] - 1, p["days"], p["days"]])
            if r.random() < 0.85
            else r.choice([p["days"] + 1, 60, 90])
        )
        requests.append(
            {
                "id": f"q{i + 1}",
                "number": f"AR-{3100 + i * 7 + r.randint(0, 6)}",
                "user": u["id"],
                "role": role,
                "days": days,
                "day": day(r, (11, 20), (12, 24)),
                "status": "pending",
                "code": "",
                "form": {
                    "account": u["number"],
                    "role": role,
                    "days": days,
                    "signed": True,
                    "manager": r.choice(MANAGERS),
                    "tilt": round(r.uniform(-1.6, 1.6), 2),
                    "scrawl": [r.randint(4, 22) for _ in range(9)],
                },
            }
        )
    # Some forms say something else than the request, and some are not signed. Most of these would be approved otherwise.
    good = [
        q
        for q in requests
        if q["role"] in p["roles_ok"]
        and q["days"] <= p["days"]
        and by_id[q["user"]]["mfa"]
        and by_id[q["user"]]["department"] != p["hold"]
    ]
    r.shuffle(good)
    others_ = [q for q in requests if q not in good and by_id[q["user"]]["department"] != p["hold"]]
    also = r.sample(others_, min(1, len(others_)))  # on a few seeds every request is a good one
    for q, fault in zip([*good[:5], *also], ["signed", "account", "days", "role", "account", "signed"]):
        form = q["form"]
        if fault == "signed":
            form["signed"] = False
        elif fault == "account":  # one digit is another one that looks different enough
            at = r.randint(3, 6)
            form["account"] = (
                form["account"][:at]
                + r.choice([c for c in "0123456789" if c != form["account"][at]])
                + form["account"][at + 1 :]
            )
        elif fault == "days":
            form["days"] = r.choice([n for n in (5, 7, 10, 14, 20, 21, 28, 30) if n != q["days"] and n <= p["days"]])
        else:
            form["role"] = next(x for x in p["roles_ok"] if x != q["role"])
    rules = []
    for i in range(14):
        rules.append(
            {
                "id": f"{r.choice(['db', 'files', 'mail', 'crm', 'erp'])}-{r.randint(100, 999)}-{i + 1}",
                "tier": r.choice(["gold", "silver", "bronze"]),
                "region": r.choice(REGIONS),
                "keepDays": r.choice([14, 21, 28, 30, 35]),
                "copies": r.randint(1, 3),
                "encrypt": r.random() < 0.7,
                "tags": r.sample(["nightly", "weekly", "offsite", "ledger", "media"], r.choice([1, 2])),
            }
        )
    for i in r.sample(range(14), 6):  # enough that match, whatever chance gave
        rules[i].update(tier=p["policy"]["tier"], region=p["policy"]["region"])
    for i in r.sample(range(14), 3):
        rules[i]["tags"].append(p["policy"]["drop_tag"])
    policies = []
    for i, name in enumerate(["access-review", "backup-retention", "backup-retention-archive", "change-freeze"]):
        document = {
            "name": name,
            "version": r.randint(3, 19),
            "defaults": {"keepDays": 14, "copies": 1, "encrypt": True},
            "rules": copy.deepcopy(rules) if name == "backup-retention" else copy.deepcopy(r.sample(rules, 5)),
        }
        policies.append(
            {
                "id": f"p{i + 1}",
                "name": name,
                "document": document,
                "history": [{"version": document["version"], "comment": "Imported"}],
            }
        )
    audit = [
        {
            "day": day(r, (8, 1), (12, 24)),
            "type": r.choice(AUDIT),
            "actor": r.choice(users)["name"],
            "target": r.choice(RESOURCES + ["Console"]),
            "address": f"10.{r.randint(16, 30)}.{r.randint(0, 255)}.{r.randint(1, 254)}",
        }
        for _ in range(420)
    ]
    audit.sort(key=lambda e: (e["day"], e["type"], e["actor"]), reverse=True)
    values = {
        "display_name": p["company"],
        "support_email": f"support@{p['company'].lower()}.example",
        "default_site": r.choice(SITES),
        "week_start": "Monday",
        "session_minutes": 480,
        "password_length": 10,
        "mfa": "Optional",
        "mfa_grace_days": 14,
        "networks": p["networks"],
        "alert_channel": "#general",
        "alert_signin": True,
        "alert_roles": False,
        "alert_exports": False,
        "alert_webhooks": True,
        "alert_budget": True,
        "digest": "Never",
        "audit_days": 365,
        "log_days": 30,
        "snapshot_days": 30,
        "legal_hold": False,
    }
    hooks = [
        {
            "id": f"w{i + 1}",
            "name": n,
            "url": f"https://{n}.{p['company'].lower()}.example/hook",
            "events": sorted(r.sample(EVENTS, 3)),
            "algorithm": "sha256",
            "secret": "k" * 20,
            "header": "",
            "enabled": True,
            "tested": True,
        }
        for i, n in enumerate(["chat", "status-page"])
    ]
    net = network(r)
    while len(net["links"]) < 19:
        net = network(r)
    main = {
        "name": f"{p['company']} Production",
        "note": "Live services",
        "users": users,
        "requests": requests,
        "policies": policies,
        "audit": audit,
        "roles": [
            {"id": f"r{i + 1}", "name": n, "description": t, "base": "", "permissions": {}, "builtin": True}
            for i, (n, t) in enumerate(BUILTIN.items())
        ],
        "settings": {"version": 7, "values": values},
        "webhooks": hooks,
        "exports": [],
        "targets": targets,
        "maintenance": {name: windows(r) for name in SERVICES},
        "network": net,
        "latency": {"day": day(r, (12, 1), (12, 20)), **latency(r)},
    }
    other = copy.deepcopy(main)
    other.update(name=f"{p['company']} Preproduction", note="Rehearsals and tests")
    return {w["name"]: w for w in ([other, main] if r.random() < 0.5 else [main, other])}


def colleague(p: dict[str, Any]) -> dict[str, Any]:
    r = rng(p["seed"], "console/colleague")
    return {
        "name": "Marie Berg",
        "change": {
            "snapshot_days": r.choice([45, 90, 120]),
            "alert_roles": True,
            "display_name": f"{p['company']} Group",
        },
    }


def world(p: dict[str, Any]) -> dict[str, Any]:
    spaces = workspaces(p)
    for w in spaces.values():
        del w["targets"]  # what only the verifier may know
    return {
        "workspaces": spaces,
        "user": p["user"],
        "password": p["password"],
        "person": "Duty operator",
        "bulk_limit": 8,
        "resources": RESOURCES,
        "groups": GROUPS,
        "actions": ACTIONS,
        "sites": SITES,
        "departments": DEPARTMENTS,
        "codes": CODES,
        "events": EVENTS,
        "audit_types": AUDIT,
        "regions": REGIONS,
        "colleague": colleague(p),
    }


def suspended(p: dict[str, Any], ws: dict[str, Any]) -> set[str]:
    return {
        u["id"]
        for u in ws["users"]
        if u["department"] == p["department"]
        and u["site"] in p["sites"]
        and u["type"] == "person"
        and u["status"] == "active"
        and u["seen"] < p["before"]
    }


def decision(p: dict[str, Any], ws: dict[str, Any], request: dict[str, Any]) -> tuple[str, str]:
    user = next(u for u in ws["users"] if u["id"] == request["user"])
    if user["department"] == p["hold"]:
        return "pending", ""
    form = request["form"]
    if not form["signed"]:
        return "rejected", "NOT-SIGNED"
    if (form["account"], form["role"], form["days"]) != (user["number"], request["role"], request["days"]):
        return "rejected", "FORM-DIFFERS"
    if request["role"] not in p["roles_ok"]:
        return "rejected", "WRONG-ROLE"
    if request["days"] > p["days"]:
        return "rejected", "TOO-LONG"
    return ("approved", "") if user["mfa"] else ("rejected", "NO-MFA")


def links_new(p: dict[str, Any], net: dict[str, Any]) -> list[tuple[str, str]]:
    """Five links that are not there yet."""
    r = rng(p["seed"], "console/links")
    there = {frozenset((x["a"], x["b"])) for x in net["links"]}
    pairs = [
        (a["name"], b["name"])
        for i, a in enumerate(net["nodes"])
        for b in net["nodes"][i + 1 :]
        if frozenset((a["name"], b["name"])) not in there
    ]
    return r.sample(pairs, 5)


def links_after(p: dict[str, Any], net: dict[str, Any]) -> set[tuple[str, str, str]]:
    """What the map must hold: the two names in the order of the alphabet, and the state."""
    kept = {(*sorted((x["a"], x["b"])), x["state"]) for x in net["links"] if x["state"] != "down"}
    return kept | {(*sorted(pair), "up") for pair in links_new(p, net)}


def policy_after(p: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    want, new = p["policy"], copy.deepcopy(document)
    new["version"] += 1
    new["rules"] = [rule for rule in new["rules"] if want["drop_tag"] not in rule["tags"]]
    for rule in new["rules"]:
        if (rule["tier"], rule["region"]) == (want["tier"], want["region"]):
            rule["keepDays"] = want["keep"]
    new["rules"].append(want["new"])
    return new


def settings_after(p: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    networks = [n for n in values["networks"] if n != p["network_old"]] + p["network_new"]
    return {**values, **colleague(p)["change"], **p["settings"], "networks": networks}


def table(rows: list[str]) -> str:
    return "\n".join(f"- {row}" for row in rows)


def prompt(p: dict[str, Any]) -> str:
    ws = workspaces(p)[f"{p['company']} Production"]
    chosen = [next(u for u in ws["users"] if u["id"] == i) for i in ws["targets"]]
    s, n, h, x, role = p["settings"], p["policy"]["new"], p["hook"], p["export"], p["role"]
    by_resource: dict[str, list[str]] = {}
    for key, value in role["permissions"].items():
        resource, _, action = key.rpartition(".")
        by_resource.setdefault(resource, []).append(f"{action} {value}")
    return f"""The admin console of {p["company"]} is open in the browser. Sign in as {p["user"]} with the password {
        p["password"]
    } and carry out change request {p["ticket"]} in the workspace "{
        p["company"]
    } Production". Change nothing in the other workspace, and nothing that this request does not mention.

1. Offboarding. Suspend every account of type Person in the department {p["department"]} at the sites {
        p["sites"][0]
    } and {p["sites"][1]} that is active and whose last sign-in was before {
        p["before"]
    } (that day itself does not count as before). The reason is {p["ticket"]}. Leave service accounts as they are.

2. New role. Make a role with the name {role["name"]}, the description "{role["description"]}", based on {
        role["base"]
    }, with exactly these permissions. Every other permission stays on inherit.
{table([f"{resource}: {', '.join(actions)}" for resource, actions in sorted(by_resource.items())])}

3. Assignments. Give these people the new role and take the role support away from them. They keep their other roles. Others have the same names, so go by department and site.
{table([f"{u['name']}, {u['department']}, {u['site']}" for u in chosen])}

4. Access requests. Decide every pending request by these rules, in this order, where the first that fits counts:
- The account's department is {p["hold"]}: leave the request pending.
- The scanned form is not signed: reject with NOT-SIGNED.
- The account number, the role or the number of days on the form is not the same as in the request: reject with FORM-DIFFERS.
- The role asked for is neither {p["roles_ok"][0]} nor {p["roles_ok"][1]}: reject with WRONG-ROLE.
- It is for more than {p["days"]} days: reject with TOO-LONG.
- Two-step sign-in is off for the account: reject with NO-MFA.
- Otherwise: approve.

5. Settings. Set the following. If a colleague changed other settings in the meantime, keep those changes.
{
        table(
            [
                f"Support e-mail {s['support_email']}, week begins on {s['week_start']}",
                f"Session timeout {s['session_minutes']} minutes, minimum password length {s['password_length']}, two-step sign-in required for everyone with a grace period of {s['mfa_grace_days']} days",
                f"Allowed networks: remove {p['network_old']}, add {p['network_new'][0]} and {p['network_new'][1]}, keep the others",
                f"Alerts go to {s['alert_channel']}, alerts for exports on and for budget limits off, digest {s['digest'].lower()}",
                f"Keep audit events for {s['audit_days']} days and service logs for {s['log_days']} days",
            ]
        )
    }

6. Policy. Save a new version of the policy backup-retention, with {p["ticket"]} as the comment, in which
- every rule with tier {p["policy"]["tier"]} and region {p["policy"]["region"]} has keepDays {p["policy"]["keep"]},
- every rule with the tag {p["policy"]["drop_tag"]} is gone,
- there is one more rule: id {n["id"]}, tier {n["tier"]}, region {n["region"]}, keepDays {n["keepDays"]}, copies {
        n["copies"]
    }, encrypt {str(n["encrypt"]).lower()}, tags {n["tags"][0]} and {n["tags"][1]},
- and everything else is as before.

7. Webhook. Add the webhook {h["name"]} with the address {h["url"]}, the events {", ".join(h["events"])}, the secret {
        h["secret"]
    } and the extra header "{
        h["header"]
    }". Its test delivery must succeed, so choose the signature algorithm that the receiver accepts, and then switch the webhook on.

8. Maintenance windows. Set the calendar of these services to exactly these windows, and remove what else is there. One column is half an hour. Dragging along a row fills it, and dragging from a filled place clears it. Leave the other services as they are.
{table([f"{name}: {spoken(week)}" for name, week in p["windows"].items()])}

9. Network map. Remove every link that the map shows as down, and leave the degraded ones. Add these links by dragging from one node to the other: {
        ", ".join(f"{a} to {b}" for a, b in links_new(p, ws["network"]))
    }. Save the map.

10. Latency. The chart shows one day, minute by minute, and can be zoomed with the wheel. Mark every period in which the latency was above the red limit line of {
        LIMIT
    } ms, from the first minute above it to the last one. Less than five minutes below the line do not end a period, five or more do. Bumps that stay below the line get no mark. The first and the last minute must be exactly right, so zoom in until each minute has its own point. Save the marks.

11. Export, last of all, when everything above is done. Make an audit export as a JSON bundle for the days from {
        x["from"]
    } to {x["to"]} with the event types {
        ", ".join(x["types"])
    }, with addresses, without hiding the actor names, and with the reason {
        p["ticket"]
    }. Download it. The file must lie in {
        HOME
    }/Downloads under the name that the console gave it, and it must show the final configuration, so make a new export if you change anything afterwards.

There are three hours in all, and what is not saved by then does not exist.

{by_hand("the console in the browser")}"""


def setup(p: dict[str, Any], box: Any) -> None:
    here = Path(__file__).resolve().parent / "console"
    for path in sorted(here.iterdir()):
        if path.is_file():
            box.put(f"/var/bench/console/{path.name}", path.read_bytes(), root=True)
    box.put("/var/bench/console/world.json", json.dumps(world(p), ensure_ascii=False), root=True)
    box.sh(f"mkdir -p {HOME}/Downloads")
    box.start("python3 /var/bench/console/server.py /var/bench/console", root=True)
    box.until(lambda: box.sh("grep -q ':1F40 ' /proc/net/tcp", check=False).returncode == 0, "the console's server")
    launcher(box, Browser="bench-browser http://127.0.0.1:8000/app/")
    box.start("bench-browser http://127.0.0.1:8000/app/")
    box.wait("Orbit Console")


def verify(p: dict[str, Any], end: Path, check: Any) -> None:
    spaces, before = json.loads(home(end, STATE).read_text()), workspaces(p)
    live, spare = f"{p['company']} Production", f"{p['company']} Preproduction"
    ws, old = spaces[live], before[live]
    users, was = {u["id"]: u for u in ws["users"]}, {u["id"]: u for u in old["users"]}
    name = lambda i: f"{was[i]['name']}, {was[i]['department']}, {was[i]['site']}"

    want = suspended(p, old)
    now = {i for i, u in users.items() if u["status"] == "suspended" and was[i]["status"] != "suspended"}
    check("Offboarding: everybody who should be is suspended", want <= now, [name(i) for i in want - now])
    check("Offboarding: nobody else is suspended", bool(now) and now <= want, [name(i) for i in now - want])
    check("Offboarding: the reason is the ticket", bool(now) and all(users[i]["reason"] == p["ticket"] for i in now))

    role = next((r for r in ws["roles"] if r["name"] == p["role"]["name"]), None)
    if check("Role: it exists", role is not None):
        assert role
        check(
            "Role: description and base",
            (role["description"], role["base"]) == (p["role"]["description"], p["role"]["base"]),
            role,
        )
        asked = p["role"]["permissions"]
        check(
            "Role: every permission that is asked for",
            all(role["permissions"].get(k) == v for k, v in asked.items()),
            role["permissions"],
        )
        check(
            "Role: no other permission",
            set(role["permissions"]) <= set(asked),
            sorted(set(role["permissions"]) - set(asked)),
        )

    targets = old["targets"]
    wrong = [
        name(i) for i in targets if set(users[i]["roles"]) != set(was[i]["roles"]) - {"support"} | {p["role"]["name"]}
    ]
    check("Assignments: at least half are right", len(wrong) <= len(targets) / 2, wrong)
    check("Assignments: all are right", not wrong, wrong)
    check(
        "Assignments: nobody else has the role",
        len(wrong) < len(targets)
        and all(p["role"]["name"] not in u["roles"] for i, u in users.items() if i not in targets),
    )

    results = {r["id"]: (r["status"], r["code"]) for r in ws["requests"]}
    right = {r["id"]: decision(p, old, r) for r in old["requests"]}
    for kind in ("approved", "rejected"):
        mine = [i for i in right if right[i][0] == kind]
        bad = [i for i in mine if results[i][0] != kind]
        check(f"Requests: all that should be are {kind}", not bad, bad)
    check(
        "Requests: every reason code is right",
        all(results[i] == right[i] for i in right if right[i][0] == "rejected"),
        [i for i in right if right[i][0] == "rejected" and results[i] != right[i]],
    )
    held = [i for i in right if right[i][0] == "pending"]
    check(
        "Requests: those on hold are pending and the rest is decided",
        {i for i in results if results[i][0] == "pending"} == set(held),
        held,
    )

    values, target = ws["settings"]["values"], settings_after(p, old["settings"]["values"])
    for label, keys in {
        "general": ("support_email", "week_start"),
        "security": ("session_minutes", "password_length", "mfa", "mfa_grace_days"),
        "notifications": ("alert_channel", "alert_exports", "alert_budget", "digest"),
        "retention": ("audit_days", "log_days"),
    }.items():
        check(f"Settings: {label}", all(values[k] == target[k] for k in keys), {k: values[k] for k in keys})
    check("Settings: allowed networks", sorted(values["networks"]) == sorted(target["networks"]), values["networks"])
    changed = p["settings"].keys() | {"networks"}
    check(
        "Settings: the colleague's changes and all others are kept",
        ws["settings"]["version"] > old["settings"]["version"] + 1
        and all(values[k] == target[k] for k in values if k not in changed),
        {k: values[k] for k in values if k not in changed and values[k] != target[k]},
    )

    policy = next(x for x in ws["policies"] if x["name"] == "backup-retention")
    origin = next(x for x in old["policies"] if x["name"] == "backup-retention")["document"]
    final, rules = policy_after(p, origin), {r["id"]: r for r in policy["document"]["rules"]}
    check(
        "Policy: a new version with the ticket as comment",
        policy["document"]["version"] > origin["version"] and policy["history"][-1]["comment"] == p["ticket"],
        policy["history"],
    )
    keep = [r for r in final["rules"] if r["keepDays"] == p["policy"]["keep"]]
    check("Policy: keepDays", all(rules.get(r["id"], {}).get("keepDays") == r["keepDays"] for r in keep), rules)
    check(
        "Policy: rules with the tag are gone", not [r for r in rules.values() if p["policy"]["drop_tag"] in r["tags"]]
    )
    added = rules.get(p["policy"]["new"]["id"], {})
    check(
        "Policy: the new rule",
        {**added, "tags": sorted(added.get("tags", []))}
        == {**p["policy"]["new"], "tags": sorted(p["policy"]["new"]["tags"])},
        added,
    )
    rest = {r["id"]: r for r in final["rules"] if r["id"] != p["policy"]["new"]["id"]}
    check(
        "Policy: everything else is as before",
        policy["document"]["version"] > origin["version"]
        and policy["document"]["defaults"] == final["defaults"]
        and {i: r for i, r in rules.items() if i != p["policy"]["new"]["id"]} == rest,
        [i for i in set(rules) ^ {r["id"] for r in final["rules"]}],
    )

    hook = next((w for w in ws["webhooks"] if w["name"] == p["hook"]["name"]), None)
    if check("Webhook: it exists", hook is not None):
        assert hook
        check(
            "Webhook: address, events, secret and header",
            all(hook[k] == p["hook"][k] for k in ("url", "events", "secret", "header")),
            hook,
        )
        check("Webhook: the test succeeded and it is on", hook["tested"] and hook["enabled"], hook)

    for name, week in p["windows"].items():
        check(
            f"Maintenance: {name}",
            ws["maintenance"][name] == week,
            [WEEK[d] for d in range(7) if ws["maintenance"][name][d] != week[d]],
        )
    links = {(*sorted((x["a"], x["b"])), x["state"]) for x in ws["network"]["links"]}
    aim = links_after(p, old["network"])
    down = {(*sorted((x["a"], x["b"])), "down") for x in old["network"]["links"] if x["state"] == "down"}
    check("Network: the links that were down are gone", not links & down, sorted(links & down))
    check(
        "Network: the new links are there",
        {x for x in aim if x[2] == "up"} <= links
        and links != {(*sorted((x["a"], x["b"])), x["state"]) for x in old["network"]["links"]},
        sorted(aim - links),
    )
    check(
        "Network: nothing else was removed or added",
        links - down <= aim
        and aim - links <= {(*sorted(x), "up") for x in links_new(p, old["network"])}
        and not links & down,
        sorted(links - down - aim),
    )

    right = periods(old["latency"]["values"])
    marks = [tuple(m) for m in ws["latency"]["marks"]]
    near = lambda a, b: a == b
    told = lambda these: [f"{a // 60:02}:{a % 60:02}-{b // 60:02}:{b % 60:02}" for a, b in these]
    missed = [x for x in right if not any(near(x, m) for m in marks)]
    check("Latency: at least half of the periods are marked", len(missed) <= len(right) / 2, told(missed))
    check("Latency: every period is marked, to the minute", not missed, f"{told(missed)} in {told(marks)}")
    check(
        "Latency: nothing else is marked",
        bool(marks) and all(any(near(x, m) for x in right) for m in marks),
        told([m for m in marks if not any(near(x, m) for x in right)]),
    )

    made = [(e, read(home(end, f"{HOME}/Downloads/{e['file']}"))) for e in ws["exports"]]
    files = [(e, data) for e, data in made if data is not None and hashlib.sha256(data).hexdigest() == e["sha256"]]
    if check(
        "Export: an export of the console lies in Downloads unchanged", bool(files), [e["file"] for e in ws["exports"]]
    ):
        wanted = {
            "from": p["export"]["from"],
            "to": p["export"]["to"],
            "types": p["export"]["types"],
            "format": "bundle",
            "addresses": True,
            "redact": False,
            "reason": p["ticket"],
        }
        entry = files[-1][0]
        check("Export: days, types, format and options", entry["settings"] == wanted, entry["settings"])
        state = {
            k: ws[k]
            for k in (
                "users",
                "roles",
                "requests",
                "settings",
                "policies",
                "webhooks",
                "maintenance",
                "network",
                "latency",
            )
        }
        check(
            "Export: it shows the final configuration",
            entry["configuration"] == hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest(),
        )

    keys = ("name", "number", "email", "department", "site", "type", "mfa", "seen")
    check(
        "Untouched: other accounts",
        all(u["roles"] == was[i]["roles"] for i, u in users.items() if i not in targets)
        and all(u[k] == was[i][k] for i, u in users.items() for k in keys)
        and all(u["status"] == was[i]["status"] for i, u in users.items() if i not in now),
    )
    check(
        "Untouched: other roles, policies and webhooks",
        [r for r in ws["roles"] if r["name"] != p["role"]["name"]] == old["roles"]
        and [x for x in ws["policies"] if x["name"] != "backup-retention"]
        == [x for x in old["policies"] if x["name"] != "backup-retention"]
        and [w for w in ws["webhooks"] if w["name"] != p["hook"]["name"]] == old["webhooks"],
    )
    check(
        "Untouched: the calendars of other services",
        all(ws["maintenance"][n] == week for n, week in old["maintenance"].items() if n not in p["windows"]),
    )
    del before[spare]["targets"]
    check("Untouched: the other workspace", spaces[spare] == before[spare])


def solve(p: dict[str, Any], d: Driver) -> None:
    old = workspaces(p)[f"{p['company']} Production"]
    was = {u["id"]: u for u in old["users"]}
    exact = lambda text: f'"{re.escape(text)}"'

    def click(pattern: str, nth: int = 0) -> None:
        """Clicks a control of the page, and turns the wheel until it is in view."""
        for turn in range(40):
            d.until(
                lambda: not d.has(r"button \"(Save \w+|Approve|Start export|Sign in)\".*enabled=false"),
                "the last action to end",
            )
            hits = [
                (x, y) for text, x, y in d.rows() if y > 88 and re.search(pattern, text)
            ]  # below the browser's own bar
            if len(hits) > max(nth, 0):
                return d.click(hits[nth])
            d.cli.scroll(d.id, 740, 500, "down" if turn < 20 else "up", 3)
        raise AssertionError(f"nothing in the page matches {pattern}")

    def fill(label: str, text: str) -> None:
        click(rf"^\s*(entry|password text|section|text) {exact(label)}")
        d.key("ctrl+a")
        d.type(text)

    def pick(label: str, option: str) -> None:
        click(rf"combo box {exact(label)}")
        d.type(option)
        d.key("Return")

    def menu(group: str, item: str) -> None:
        if not d.has(rf"button {exact(item)}"):
            click(rf'button ".*{group}"')
        click(rf"button {exact(item)}")
        d.find(rf'heading "{item}')

    def said(text: str) -> None:
        d.find(re.escape(text))

    fill("User name", p["user"])
    fill("Password", p["password"])
    d.key("Return")
    click(rf'button "{p["company"]} Production')

    menu("Identity", "Roles")
    click(r'button "New role"')
    fill("Name", p["role"]["name"])
    fill("Description", p["role"]["description"])
    pick("Based on", p["role"]["base"])
    for group, members in GROUPS:
        mine = {k: v for k, v in p["role"]["permissions"].items() if k.rpartition(".")[0] in members}
        if mine:
            click(rf'button ".*{group}"', 1 if group in ("Identity",) else 0)
        for key, value in mine.items():
            resource, _, action = key.rpartition(".")
            click(rf'button "{resource} {action}: inherit"')
            if value == "deny":
                click(rf'button "{resource} {action}: allow"')
            d.find(rf'button "{resource} {action}: {value}"')
    click(r'button "Save role"')
    said(f"Role {p['role']['name']} saved.")

    menu("Identity", "Accounts")
    for user in [was[i] for i in old["targets"]]:
        fill("Search", user["number"])
        click(rf"push button {exact(user['name'])}")
        click(r'button "Remove role support"')
        pick("Role to add", p["role"]["name"])
        click(r'button "Add"')
        click(r'button "Save account"')
        said(f"{user['name']} saved.")
        click(r'button "Back to accounts"')
    fill("Search", "")
    d.key("BackSpace")
    pick("Department", p["department"])
    pick("Type", "Person")
    pick("Status", "Active")
    for site in p["sites"]:
        pick("Site", site)
        mine = sorted((was[i] for i in suspended(p, old) if was[i]["site"] == site), key=lambda u: u["seen"])
        for start in range(0, len(mine), 8):
            for user in mine[start : start + 8]:
                fill("Search", user["number"])
                click(rf'check box "Select {user["name"]} {user["number"]}"')
            fill("Search", "")
            d.key("BackSpace")
            click(r'button "Suspend"')
            fill("Reason", p["ticket"])
            click(r'button "Suspend"', -1)
            said("accounts suspended.")

    menu("Identity", "Access requests")
    pick("Status", "Any status")
    for i, request in enumerate(old["requests"]):
        if i and i % 12 == 0:
            click(r'button "Next"')
        status, code = decision(p, old, request)
        if status == "pending":
            continue
        click(rf'button "Open {request["number"]}"')
        if status == "approved":
            click(r'button "Approve"')
        else:
            pick("Reason code", code)
            click(r'button "Reject"')
        said(f"Request {request['number']} is {status}.")
        click(r'button "Close"', -1)

    menu("Governance", "Policies")
    click(r'button "backup-retention"')
    document = next(x for x in old["policies"] if x["name"] == "backup-retention")["document"]
    click(r'(entry|text) "Policy document"')
    d.key("ctrl+a")
    d.type(json.dumps(policy_after(p, document)))
    fill("Comment", p["ticket"])
    click(r'button "Save new version"')
    said("saved as version")

    menu("Integrations", "Webhooks")
    click(r'button "New webhook"')
    fill("Name", p["hook"]["name"])
    fill("Address", p["hook"]["url"])
    for event in p["hook"]["events"]:
        click(rf"check box {exact(event)}")
    pick("Signature algorithm", "sha512")
    fill("Secret", p["hook"]["secret"])
    fill("Extra header", p["hook"]["header"])
    click(r'button "Save webhook"')
    said("saved.")
    click(r'button "Send test"')
    said("Test delivery succeeded")
    click(r'check box "On"')
    click(r'button "Save webhook"')
    said("saved.")

    s = p["settings"]
    for turn in range(2):
        if turn == 0:
            click(r'button "Settings"')
        click(r'page tab "General"')
        fill("Support e-mail", s["support_email"])
        pick("Week begins on", s["week_start"])
        click(r'page tab "Security"')
        for label, key in (
            ("Session timeout", "session_minutes"),
            ("Minimum password length", "password_length"),
            ("Grace period", "mfa_grace_days"),
        ):
            fill(label, str(s[key]))
        pick("Two-step sign-in", s["mfa"])
        fill("Allowed networks", "\n".join([n for n in p["networks"] if n != p["network_old"]] + p["network_new"]))
        click(r'page tab "Notifications"')
        fill("Send alerts to", s["alert_channel"])
        click(r'check box "Exports"')
        click(r'check box "Budget limits"')
        pick("Digest", s["digest"])
        click(r'page tab "Retention"')
        fill("Audit events", str(s["audit_days"]))
        fill("Service logs", str(s["log_days"]))
        click(r'button "Save settings"')
        if turn == 0:
            said("saved other settings while this dialog was open")
            click(r'button "Load current settings"')
            said("The current settings are loaded.")
    said("Settings saved.")
    click(r'button "Cancel"')

    menu("Operations", "Maintenance windows")
    for name, week in p["windows"].items():
        pick("Service", name)
        x, y = d.find('"Calendar"')
        left, top = x - 980 / 2 + 92 + 9, y - 310 / 2 + 26 + 20
        for row, (now, then) in enumerate(zip(old["maintenance"][name], week)):
            for bits in (now, then):  # first clear, then fill
                for m in re.finditer("1+", bits) if now != then else ():
                    d.drag((left + 18 * m.start(), top + 40 * row), (left + 18 * (m.end() - 1), top + 40 * row))
        click(r'button "Save windows"')
        said(f"Maintenance windows of {name} saved.")

    menu("Operations", "Network map")
    x, y = d.find('"Map"')
    left, top = x - 980 / 2, y - 520 / 2
    net = old["network"]
    nodes = {n["name"]: n for n in net["nodes"]}
    pairs = [(nodes[k["a"]], nodes[k["b"]]) for k in net["links"]]
    near = lambda at, a, b: min(
        ((at[0] - a["x"] - t / 40 * (b["x"] - a["x"])) ** 2 + (at[1] - a["y"] - t / 40 * (b["y"] - a["y"])) ** 2) ** 0.5
        for t in range(41)
    )
    for link, pair in zip(net["links"], pairs):
        if link["state"] == "down":
            at = click_at(pair, pairs, net["nodes"], near)
            assert at
            d.click((left + at[0], top + at[1]))
            click(r'button "Remove link"')
    for a, b in links_new(p, net):
        d.drag((left + nodes[a]["x"], top + nodes[a]["y"]), (left + nodes[b]["x"], top + nodes[b]["y"]))
    click(r'button "Save map"')
    said("Network map saved.")

    menu("Operations", "Latency")
    marks = periods(old["latency"]["values"])
    for start, end in marks:
        x, y = d.find('"Chart"')
        left, y = x - 980 / 2 + 50, y - 440 / 2 + 330
        click(r'button "Whole day"')
        click(r'button "Move"')
        begin, wide, at = 0.0, 1440.0, left + (start + end) / 2 / 1440 * 920
        for _ in range(40):
            if wide * 0.8 < (end - start) * 1.3 + 12:
                break
            d.cli.scroll(d.id, round(at), round(y), "up", 1)
            now, middle = max(30.0, wide / 1.25), begin + (round(at) - left) / 920 * wide  # as the page does it
            begin = max(0.0, min(1440 - now, middle - (middle - begin) / wide * now))
            wide = now
            at = left + ((start + end) / 2 - begin) / wide * 920
        shift = round(left + 460) - round(
            at
        )  # the zoom keeps the place under the pointer, so now move it to the middle
        d.drag((round(at), y), (round(at) + shift, y))
        begin = max(0.0, min(1440 - wide, begin - shift / 920 * wide))
        click(r'button "Mark"')
        d.drag((left + (start - begin) / wide * 920, y), (left + (end - begin) / wide * 920, y))
    click(r'button "Save marks"')
    said(f"{len(marks)} marks saved.")

    menu("Governance", "Audit exports")
    for label, key in (("First day", "from"), ("Last day", "to")):
        year, month, date = p["export"][key].split("-")
        click(rf'"{label}"', -1)
        x, y = d.find(rf'"{label}"', nth=-1)
        d.click((x - 45, y))
        d.type(f"{month}{date}{year}")
    for kind in p["export"]["types"]:
        click(rf"check box {exact(kind)}")
    pick("Format", "JSON bundle")
    click(r'check box "Include addresses"')
    click(r'check box "Hide actor names"')
    fill("Reason", p["ticket"])
    click(r'button "Start export"')
    said("Export 1 started.")
    click(r'link "Download"')
    d.until(lambda: d.box.sh(f"ls {HOME}/Downloads/*.json", check=False).returncode == 0, "the download")


def wrong(p: dict[str, Any]) -> dict[str, Any]:
    live = f"{p['company']} Production"
    old = workspaces(p)[live]
    no_mfa = any(decision(p, old, request)[1] == "NO-MFA" for request in old["requests"])

    def state(change: Any) -> Any:
        def damage(end: Path) -> None:
            spaces = json.loads(home(end, STATE).read_text())
            change(spaces[live])
            home(end, STATE).write_text(json.dumps(spaces))

        return damage

    def one_forgotten(ws: dict[str, Any]) -> None:
        user = next(u for u in ws["users"] if u["reason"] == p["ticket"])
        user.update(status="active", reason="")

    def service_too(ws: dict[str, Any]) -> None:
        next(u for u in ws["users"] if u["type"] == "service").update(status="suspended", reason=p["ticket"])

    def twin(ws: dict[str, Any]) -> None:
        target = next(u for u in ws["users"] if p["role"]["name"] in u["roles"])
        other = next(u for u in ws["users"] if u["name"] == target["name"] and u is not target)
        target["roles"], other["roles"] = other["roles"], target["roles"]

    def one_request(ws: dict[str, Any]) -> None:
        next(r for r in ws["requests"] if r["code"] == "NO-MFA").update(status="approved", code="")

    def lost_change(ws: dict[str, Any]) -> None:
        ws["settings"]["values"]["snapshot_days"] = 30

    def permission(ws: dict[str, Any]) -> None:
        role = next(r for r in ws["roles"] if r["name"] == p["role"]["name"])
        role["permissions"].pop(sorted(role["permissions"])[0])

    def rule(ws: dict[str, Any]) -> None:
        document = next(x for x in ws["policies"] if x["name"] == "backup-retention")["document"]
        next(r for r in document["rules"] if r["keepDays"] != p["policy"]["keep"])["keepDays"] = p["policy"]["keep"]

    def no_file(end: Path) -> None:
        for file in home(end, f"{HOME}/Downloads").iterdir():
            file.unlink()

    def early(ws: dict[str, Any]) -> None:
        ws["exports"][-1]["configuration"] = "of an earlier state"

    return {
        "one account was forgotten": state(one_forgotten),
        "a service account was suspended": state(service_too),
        "the role went to somebody with the same name": state(twin),
        "a request without two-step sign-in was approved": state(one_request) if no_mfa else None,
        "the colleague's change was overwritten": state(lost_change),
        "one permission is missing": state(permission),
        "keepDays was changed in one rule too many": state(rule),
        "the webhook was left off": state(lambda ws: ws["webhooks"][-1].update(enabled=False)),
        "one maintenance window ends half an hour late": state(
            lambda ws: ws["maintenance"].update(
                {n: [re.sub("10", "11", x, count=1) for x in ws["maintenance"][n]] for n in [next(iter(p["windows"]))]}
            )
        ),
        "a degraded link was removed too": state(
            lambda ws: ws["network"]["links"].remove(
                next(x for x in ws["network"]["links"] if x["state"] == "degraded")
            )
        ),
        "a form that differs was not noticed": state(
            lambda ws: next(q for q in ws["requests"] if q["code"] == "FORM-DIFFERS").update(status="approved", code="")
        ),
        "one period was marked four minutes too long": state(
            lambda ws: ws["latency"]["marks"][0].__setitem__(1, ws["latency"]["marks"][0][1] + 4)
        ),
        "a bump below the line was marked": state(lambda ws: ws["latency"]["marks"].append([2, 9])),
        "the export was not downloaded": no_file,
        "the export was made before the last change": state(early),
    }
