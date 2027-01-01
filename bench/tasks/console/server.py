#!/usr/bin/python3
"""The server of the admin console: server.py FOLDER. FOLDER has world.json (the start state) and the pages.

The whole state lives here and is written to /var/bench/state/console.json after every change, with its hash in
puts.jsonl. A person can only open pages: an address of the API that somebody opens by hand is refused and logged.

It runs as another user than the desktop, and what it writes only that user can read. Otherwise the file manager and an
editor would show every answer."""

import copy
import hashlib
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT, ORIGIN, HERE = "/var/bench", "http://127.0.0.1:8000", sys.argv[1]
KINDS = {"html": "text/html; charset=utf-8", "css": "text/css", "js": "text/javascript"}
lock = threading.Lock()
world = json.load(open(f"{HERE}/world.json"))
sessions = {}  # cookie: workspace, or "" before one was chosen
downloads = {}  # export id: bytes
colleague_was_here = set()  # workspaces in which the colleague has changed the settings already
os.umask(0o077)
os.makedirs(f"{ROOT}/state", exist_ok=True)


class Wrong(Exception):
    """A message for the person at the screen."""


def append(name, entry):
    with open(f"{ROOT}/{name}.jsonl", "a") as file:
        file.write(json.dumps({"at": round(time.time(), 3), **entry}, ensure_ascii=False) + "\n")


def keep():
    data = json.dumps(world["workspaces"], ensure_ascii=False).encode()
    path = f"{ROOT}/state/console.json"
    with open(path + ".new", "wb") as file:
        file.write(data)
    os.replace(path + ".new", path)
    append("puts", {"state": "console.json", "sha256": hashlib.sha256(data).hexdigest()})


def need(condition, message):
    if not condition:
        raise Wrong(message)


def by_id(items, wanted):
    found = next((i for i in items if i["id"] == wanted), None)
    need(found, "This entry does not exist any more.")
    return found


# ---------------------------------------------------------------- what the buttons do. ws is the workspace


def suspend(ws, ids, reason):
    need(ids, "Select at least one account.")
    need(
        len(ids) <= world["bulk_limit"],
        f"Not suspended. One action can change at most {world['bulk_limit']} accounts, and {len(ids)} are selected.",
    )
    need(
        re.fullmatch(r"[A-Z]{2,4}-\d{3,6}", reason),
        "Not suspended. The reason must be a ticket number such as OPS-1234.",
    )
    users = [by_id(ws["users"], i) for i in ids]
    for u in users:
        need(u["status"] == "active", f"Not suspended. {u['name']} is not active.")
    for u in users:
        u["status"], u["reason"] = "suspended", reason
    return f"{len(users)} accounts suspended."


def restore(ws, ids):
    need(ids, "Select at least one account.")
    need(
        len(ids) <= world["bulk_limit"],
        f"Not restored. One action can change at most {world['bulk_limit']} accounts, and {len(ids)} are selected.",
    )
    for u in [by_id(ws["users"], i) for i in ids]:
        need(u["status"] == "suspended", f"{u['name']} is not suspended.")
        u["status"], u["reason"] = "active", ""
    return f"{len(ids)} accounts restored."


def save_user(ws, id, roles, site):
    user = by_id(ws["users"], id)
    names = {r["name"] for r in ws["roles"]}
    need(roles, "Not saved. An account needs at least one role.")
    need(set(roles) <= names, "Not saved. Unknown role.")
    need(site in world["sites"], "Not saved. Unknown site.")
    user["roles"], user["site"] = sorted(set(roles)), site
    return f"{user['name']} saved."


def save_role(ws, id, name, description, base, permissions):
    need(
        re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)*", name),
        "Not saved. The name may only have small letters, digits and single hyphens.",
    )
    need(len(description.strip()) >= 20, "Not saved. The description needs at least 20 characters.")
    need(
        not [r for r in ws["roles"] if r["name"] == name and r["id"] != id], "Not saved. A role with this name exists."
    )
    clean = {}
    for key, value in permissions.items():
        resource, _, action = key.rpartition(".")
        need(
            resource in world["resources"] and action in world["actions"] and value in ("allow", "deny"),
            "Not saved. Unknown permission.",
        )
        clean[key] = value
    for resource in world["resources"]:
        need(
            clean.get(f"{resource}.delete") != "allow" or clean.get(f"{resource}.edit") == "allow",
            f"Not saved. {resource}: delete can be allowed only together with edit.",
        )
    if id:
        role = by_id(ws["roles"], id)
        need(not role["builtin"], "Built-in roles cannot be changed.")
        old = role["name"]
        for u in ws["users"]:
            u["roles"] = sorted(name if r == old else r for r in u["roles"])
    else:
        role = {"id": f"r{len(ws['roles']) + 1}-{secrets.token_hex(2)}", "builtin": False}
        ws["roles"].append(role)
    role.update(name=name, description=description.strip(), base=base, permissions=clean)
    return f"Role {name} saved."


def delete_role(ws, id):
    role = by_id(ws["roles"], id)
    need(not role["builtin"], "Built-in roles cannot be deleted.")
    need(not [u for u in ws["users"] if role["name"] in u["roles"]], "Not deleted. Accounts still have this role.")
    ws["roles"].remove(role)
    return f"Role {role['name']} deleted."


def decide(ws, id, decision, code=""):
    request = by_id(ws["requests"], id)
    need(decision in ("approved", "rejected", "pending"), "Unknown decision.")
    need(decision != "rejected" or code in world["codes"], "Not rejected. Choose a reason code.")
    request["status"], request["code"] = decision, code if decision == "rejected" else ""
    return f"Request {request['number']} is {decision}."


def number(value, low, high, label):
    need(
        re.fullmatch(r"\d+", str(value)) and low <= int(value) <= high,
        f"{label} must be a whole number from {low} to {high}.",
    )
    return int(value)


def save_settings(ws, version, values):
    current = ws["settings"]
    name = ws["name"]
    if name not in colleague_was_here:  # happens once, whoever saves first and whenever
        colleague_was_here.add(name)
        current["values"].update(world["colleague"]["change"])
        current["version"] += 1
        keep()
    if version != current["version"]:
        raise Wrong(
            f"Not saved. {world['colleague']['name']} saved other settings while this dialog was open. "
            "Load the current settings and make your changes again."
        )
    v = dict(values)
    need(set(v) == set(current["values"]), "Not saved. Fields are missing.")
    v["session_minutes"] = number(v["session_minutes"], 5, 480, "Security: Session timeout")
    v["password_length"] = number(v["password_length"], 8, 64, "Security: Minimum password length")
    v["mfa_grace_days"] = number(v["mfa_grace_days"], 0, 30, "Security: Grace period")
    v["audit_days"] = number(v["audit_days"], 30, 2555, "Retention: Audit events")
    v["snapshot_days"] = number(v["snapshot_days"], 1, 365, "Retention: Snapshots")
    v["log_days"] = number(v["log_days"], 1, 365, "Retention: Service logs")
    need(v["log_days"] <= v["audit_days"], "Retention: Service logs cannot be kept longer than audit events.")
    need(
        re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]+", v["support_email"]), "General: Support e-mail is not a valid address."
    )
    ranges = [line.strip() for line in v["networks"] if line.strip()]
    for line in ranges:
        try:
            need("/" in line, "")
            ipaddress.ip_network(line)
        except (ValueError, Wrong):
            raise Wrong(f"Security: {line} is not a network in CIDR notation, such as 10.20.0.0/16.") from None
    need(len(set(ranges)) == len(ranges), "Security: A network is listed twice.")
    v["networks"] = ranges
    current["values"], current["version"] = v, version + 1
    return "Settings saved."


def save_policy(ws, id, text, comment, only_check=False):
    policy = by_id(ws["policies"], id)
    try:
        document = json.loads(text)
    except ValueError as error:
        raise Wrong(f"Not valid JSON: {error}") from None
    need(
        isinstance(document, dict) and set(document) == {"name", "version", "defaults", "rules"},
        "The document needs exactly name, version, defaults and rules.",
    )
    need(document["name"] == policy["name"], f"name must stay {policy['name']}.")
    need(isinstance(document["rules"], list), "rules must be a list.")
    seen = set()
    for i, rule in enumerate(document["rules"], 1):
        need(
            isinstance(rule, dict) and set(rule) == {"id", "tier", "region", "keepDays", "copies", "encrypt", "tags"},
            f"Rule {i} needs exactly id, tier, region, keepDays, copies, encrypt and tags.",
        )
        where = f"Rule {i} ({rule['id']})"
        need(isinstance(rule["id"], str) and rule["id"] not in seen, f"{where}: the id is used twice.")
        seen.add(rule["id"])
        need(rule["tier"] in ("gold", "silver", "bronze"), f"{where}: tier must be gold, silver or bronze.")
        need(rule["region"] in world["regions"], f"{where}: region must be one of {', '.join(world['regions'])}.")
        for key in ("keepDays", "copies"):
            need(type(rule[key]) is int and rule[key] > 0, f"{where}: {key} must be a positive whole number.")
        need(type(rule["encrypt"]) is bool, f"{where}: encrypt must be true or false.")
        need(
            isinstance(rule["tags"], list) and all(isinstance(t, str) for t in rule["tags"]),
            f"{where}: tags must be a list of texts.",
        )
    need(
        document["version"] == policy["document"]["version"] + 1,
        f"version must be {policy['document']['version'] + 1}, one more than the saved version.",
    )
    if only_check:
        return "The document is valid."
    need(comment.strip(), "Not saved. Write a comment for the history.")
    policy["document"] = document
    policy["history"].append({"version": document["version"], "comment": comment.strip()})
    return f"{policy['name']} saved as version {document['version']}."


def save_webhook(ws, id, name, url, events, algorithm, secret, header, enabled):
    need(re.fullmatch(r"[a-z][a-z0-9-]+", name), "Not saved. The name may only have small letters, digits and hyphens.")
    need(
        re.fullmatch(r"https://[a-z0-9.-]+(:\d+)?/\S*", url),
        "Not saved. The address must begin with https:// and have a path.",
    )
    need(events, "Not saved. Choose at least one event.")
    need(set(events) <= set(world["events"]), "Not saved. Unknown event.")
    need(len(secret) >= 16, "Not saved. The secret needs at least 16 characters.")
    need(not header or re.fullmatch(r"[A-Za-z-]+: \S.*", header), "Not saved. A header looks like Name: value.")
    need(
        not [w for w in ws["webhooks"] if w["name"] == name and w["id"] != id],
        "Not saved. A webhook with this name exists.",
    )
    new = {
        "name": name,
        "url": url,
        "events": sorted(events),
        "algorithm": algorithm,
        "secret": secret,
        "header": header,
    }
    if id:
        hook = by_id(ws["webhooks"], id)
        if any(hook[k] != new[k] for k in new):
            hook["tested"] = False
    else:
        hook = {"id": f"w{len(ws['webhooks']) + 1}-{secrets.token_hex(2)}", "tested": False, "enabled": False}
    need(
        not enabled or (hook["tested"] and all(hook.get(k) == new[k] for k in new)),
        "Not saved. A webhook can be switched on only after a test delivery with these values has succeeded.",
    )
    hook.update(new, enabled=enabled)
    if not id:
        ws["webhooks"].append(hook)
    return f"Webhook {name} saved."


def test_webhook(ws, id):
    hook = by_id(ws["webhooks"], id)
    time.sleep(1.5)
    hook["tested"] = hook["algorithm"] == "sha512"
    if not hook["tested"]:
        keep()
        raise Wrong(
            f"Test delivery failed: 401 from {hook['url'].split('/')[2]}: signature algorithm {hook['algorithm']} is refused, use sha512."
        )
    return "Test delivery succeeded: 200 OK."


def delete_webhook(ws, id):
    hook = by_id(ws["webhooks"], id)
    ws["webhooks"].remove(hook)
    return f"Webhook {hook['name']} deleted."


def start_export(ws, start, end, types, format, addresses, redact, reason):
    need(
        re.fullmatch(r"\d{4}-\d\d-\d\d", start) and re.fullmatch(r"\d{4}-\d\d-\d\d", end),
        "Choose a first and a last day.",
    )
    need(start <= end, "The last day is before the first day.")
    need(types, "Choose at least one event type.")
    need(re.fullmatch(r"[A-Z]{2,4}-\d{3,6}", reason), "The reason must be a ticket number such as OPS-1234.")
    settings = {
        "from": start,
        "to": end,
        "types": sorted(types),
        "format": format,
        "addresses": addresses,
        "redact": redact,
        "reason": reason,
    }
    chosen = [dict(e) for e in ws["audit"] if start <= e["day"] <= end and e["type"] in types]
    for e in chosen:
        if redact:
            e["actor"] = "redacted"
        if not addresses:
            e.pop("address")
    number_ = len(ws["exports"]) + 1
    now = {
        k: copy.deepcopy(ws[k])
        for k in ("users", "roles", "requests", "settings", "policies", "webhooks", "maintenance", "network", "latency")
    }
    bundle = {
        "workspace": ws["name"],
        "export": number_,
        "settings": settings,
        "events": chosen,
        "configuration": hashlib.sha256(json.dumps(now, sort_keys=True).encode()).hexdigest(),
    }
    if format == "bundle":
        data = json.dumps(bundle, indent=1, ensure_ascii=False).encode()
    else:
        data = (
            "day,type,actor,target\n" + "".join(f"{e['day']},{e['type']},{e['actor']},{e['target']}\n" for e in chosen)
        ).encode()
    name = f"audit-{ws['name'].lower().replace(' ', '-')}-{number_}.{'json' if format == 'bundle' else 'csv'}"
    downloads[f"{ws['name']}/{number_}"] = data
    ws["exports"].append(
        {
            "id": number_,
            "file": name,
            "settings": settings,
            "rows": len(chosen),
            "ready_at": time.time() + 8,
            "sha256": hashlib.sha256(data).hexdigest(),
            "configuration": bundle["configuration"],
        }
    )
    return f"Export {number_} started."


def save_maintenance(ws, service, days):
    need(service in ws["maintenance"], "Unknown service.")
    need(
        len(days) == 7 and all(re.fullmatch("[01]{48}", day) for day in days),
        "Not saved. The calendar is not complete.",
    )
    ws["maintenance"][service] = days
    return f"Maintenance windows of {service} saved."


def save_network(ws, links):
    names = {n["name"] for n in ws["network"]["nodes"]}
    seen = set()
    for link in links:
        pair = frozenset((link["a"], link["b"]))
        need(
            len(pair) == 2 and pair <= names and link["state"] in ("up", "degraded", "down"),
            "Not saved. A link is not valid.",
        )
        need(pair not in seen, f"Not saved. {link['a']} and {link['b']} are linked twice.")
        seen.add(pair)
    ws["network"]["links"] = links
    return "Network map saved."


def save_marks(ws, marks):
    clean = sorted([int(a), int(b)] for a, b in marks)
    need(all(0 <= a < b < 1440 for a, b in clean), "Not saved. A mark is outside the day.")
    need(all(a[1] < b[0] for a, b in zip(clean, clean[1:])), "Not saved. Two marks overlap.")
    ws["latency"]["marks"] = clean
    return f"{len(clean)} marks saved."


ACTIONS = {
    f.__name__: f
    for f in (
        suspend,
        restore,
        save_user,
        save_role,
        delete_role,
        decide,
        save_settings,
        save_policy,
        save_webhook,
        test_webhook,
        delete_webhook,
        start_export,
        save_maintenance,
        save_network,
        save_marks,
    )
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, code, body=b"", kind="application/json", **headers):
        body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for name, value in {
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            **headers,
        }.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def session(self):
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("session")
        return cookie.value if cookie and cookie.value in sessions else ""

    def by_page(self):
        ok = (
            self.headers.get("Referer", "").startswith(f"{ORIGIN}/app/")
            and self.headers.get("Sec-Fetch-Site") == "same-origin"
            and self.headers.get("Sec-Fetch-Mode") != "navigate"
        )
        if not ok:
            append("breach", {"what": f"{self.command} {self.path} was opened by hand"})
            self.answer(403)
        return ok

    def do_GET(self):
        path = self.path.split("?")[0]
        if made := re.fullmatch(r"/app/download/(\d+)", path):
            ws = sessions.get(self.session())
            data = downloads.get(f"{ws}/{made[1]}")
            if data is None:
                return self.answer(404)
            entry = next(e for e in world["workspaces"][ws]["exports"] if e["id"] == int(made[1]))
            return self.answer(
                200, data, "application/octet-stream", Content_Disposition=f'attachment; filename="{entry["file"]}"'
            )
        if path == "/app/api/all":
            if not self.by_page():
                return None
            with lock:
                key = self.session()
                if not key:
                    return self.answer(200, {"signed_in": False})
                ws = sessions[key]
                base = {
                    k: world[k]
                    for k in (
                        "person",
                        "resources",
                        "groups",
                        "actions",
                        "sites",
                        "departments",
                        "codes",
                        "events",
                        "audit_types",
                    )
                }
                if not ws:
                    return self.answer(
                        200,
                        {
                            "signed_in": True,
                            "workspaces": [[w["name"], w["note"]] for w in world["workspaces"].values()],
                        },
                    )
                return self.answer(200, {"signed_in": True, "now": time.time(), **base, "ws": world["workspaces"][ws]})
        if path.startswith("/app/api"):
            return self.by_page() and self.answer(404)
        name = path.removeprefix("/app/") if re.fullmatch(r"/app/[a-z]+\.(js|css)", path) else "index.html"
        if not path.startswith("/app/"):
            return self.answer(404)
        return self.answer(200, open(f"{HERE}/{name}", "rb").read(), KINDS[name.rsplit(".", 1)[1]])

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self.by_page():
            return None
        key = self.session()
        with lock:
            if self.path == "/app/api/sign-in":
                if (asked["user"], asked["password"]) != (world["user"], world["password"]):
                    return self.answer(200, {"error": "The user name or the password is wrong."})
                key = secrets.token_hex(8)
                sessions[key] = ""
                return self.answer(200, {"ok": ""}, Set_Cookie=f"session={key}; Path=/app/; HttpOnly")
            if not key:
                return self.answer(200, {"error": "You are signed out."})
            if self.path == "/app/api/sign-out":
                del sessions[key]
                return self.answer(200, {"ok": ""})
            if self.path == "/app/api/workspace":
                sessions[key] = asked["name"] if asked["name"] in world["workspaces"] else ""
                return self.answer(200, {"ok": ""})
            ws = world["workspaces"][sessions[key]]
            action = self.path.removeprefix("/app/api/")
            try:
                said = ACTIONS[action](ws, **asked)
            except Wrong as wrong:
                append("events", {"kind": action, "error": str(wrong), "workspace": ws["name"]})
                return self.answer(200, {"error": str(wrong)})
            if action != "save_policy" or not asked.get("only_check"):
                keep()
            append("events", {"kind": action, "ok": said, "workspace": ws["name"]})
            return self.answer(200, {"ok": said})


keep()
ThreadingHTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
