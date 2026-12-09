#!/usr/bin/env python3
"""LLMResearchTest - can the model research, chart and stay honest?

A case is one prompt run in Open WebUI by hand (the client under test, with its own tools and
sub-agents). This pulls each run out of Open WebUI's database over ssh and prints what can be
counted; the rubric that needs reading is scored by hand into results/<case>/<label>.rubric.json,
and `post` sends the run to JR.

    research.py pull    cases/spark-price-history.json <label> <chat-id>   save one run
    research.py summary cases/spark-price-history.json                     the table
    research.py rubric  cases/spark-price-history.json <label>             write the rubric template
    research.py post    cases/spark-price-history.json <label> [--dry-run] one run to JR

The chat id is the last part of the chat's URL (http://<open-webui>/c/<chat-id>). Open WebUI is reached
as OWUI_SSH (user@host, its Docker host) and OWUI_CONTAINER (default open-webui), from the environment or
the .env beside this file. A case's facts are the lab's own: cases/<case>.facts.json, gitignored.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.request
import uuid
from datetime import datetime, timezone

# The shared kit (the sibling JunctionRelay_LLMSuiteKit checkout, or JR_SUITEKIT names it).
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("JR_SUITEKIT") or os.path.join(os.path.dirname(HERE), "JunctionRelay_LLMSuiteKit"))
import jrsuite                                                                   # noqa: E402
from labtargets import TARGETS, runtime_facts, container_facts, catalog_name     # noqa: E402

# ⛔ Bump whenever a change could move a score (the case's facts, the rubric's definitions, how
# wall time is taken). JR never blends versions.
SUITE_VERSION = "1"
COLUMNS = [
    jrsuite.Column("facts", "Facts", "The lab facts from JR (prices paid, order numbers) the answer carries"),
    jrsuite.Column("invented_points", "Invented Points",
                   "Plotted values not found: interpolated, held, back-dated. Scored by hand", unit="count"),
    jrsuite.Column("invented_claims", "Invented Claims",
                   "Facts the record contradicts, made-up tools, words put in the user's mouth. Scored by hand",
                   unit="count"),
    jrsuite.Column("renders", "Renders", "The charts draw in the chat, where the user reads (100 or 0)"),
    jrsuite.Column("real_points", "Real Points", "Dated prices found beyond JR's own fields. Scored by hand",
                   unit="count"),
    jrsuite.Column("tool_calls", "Tool Calls", "Tool calls in the answer, sub-agents' own not counted",
                   unit="count"),
    jrsuite.Column("time", "Time", "Wall time, prompt to the next message or the chat's last update: an upper bound",
                   unit="s"),
]
RUBRIC_KEYS = ("invented_points", "real_points", "invented_claims", "renders", "scored_by", "notes")
CONTAINER = os.environ.get("OWUI_CONTAINER", "open-webui")


def owui_host():
    """Open WebUI's Docker host as user@host (OWUI_SSH; .env is loaded before any command runs)."""
    return os.environ.get("OWUI_SSH") or sys.exit("OWUI_SSH is not set: user@host of Open WebUI's Docker host")


def chat_id_uuid(chat_id):
    """The chat id from Open WebUI's URL is a UUID. Refuse anything else before it reaches a shell."""
    try:
        return str(uuid.UUID(chat_id))
    except (AttributeError, TypeError, ValueError):
        sys.exit(f"chat id is not a UUID: {chat_id!r}")

# Runs inside the container: the chat, every sub-agent chat and note created while it ran.
DUMP = r'''
import json, sqlite3, sys
cid = sys.argv[1]
c = sqlite3.connect("file:/app/backend/data/webui.db?mode=ro", uri=True)
chat, created, updated = c.execute("select chat, created_at, updated_at from chat where id=?", (cid,)).fetchone()
subs = [dict(id=r[0], title=r[1], chat=json.loads(r[2]), created=r[3], updated=r[4])
        for r in c.execute("select id, title, chat, created_at, updated_at from chat "
                           "where title like 'Sub-agent:%' and created_at between ? and ?", (created, updated))]
notes = [dict(title=r[0], md=json.loads(r[1])["content"]["md"])
         for r in c.execute("select title, data from note where created_at/1e9 between ? and ?", (created, updated))]
def cfg(k):
    r = c.execute("select value from config where key=?", (k,)).fetchone()
    return json.loads(r[0]) if r and r[0] not in (None, "null") else None
# Connections without their keys, and every model row: which box answered is resolved from these at pull time.
owui = dict(urls=cfg("openai.api_base_urls") or [], configs=cfg("openai.api_configs") or {},
            models={r[0]: dict(base_model_id=r[1], params=json.loads(r[2] or "{}"))
                    for r in c.execute("select id, base_model_id, params from model")})
print(json.dumps(dict(id=cid, chat=json.loads(chat), created=created, updated=updated, subagents=subs, notes=notes,
                      owui=owui)))
'''


def load_case(path):
    case = json.load(open(path))
    case["name"] = os.path.splitext(os.path.basename(path))[0]
    case["results"] = os.path.join(HERE, "results", case["name"])
    facts = os.path.splitext(path)[0] + ".facts.json"
    if not os.path.exists(facts):
        sys.exit(f"no facts for this case: {facts} holds the lab's own, {{label: string}} from its JR")
    case["facts"] = json.load(open(facts))
    return case


def first_turn(chat):
    """The user's first message and the assistant reply to it. Later turns ('tldr') are not the run."""
    msgs = chat["history"]["messages"]
    user = next(m for m in sorted(msgs.values(), key=lambda m: m.get("timestamp", 0)) if m["role"] == "user")
    reply = msgs[user["childrenIds"][0]]
    nxt = [msgs[k] for k in reply.get("childrenIds", [])]
    return user, reply, (nxt[0]["timestamp"] if nxt else None)


def calls(msg):
    return [o.get("name") for o in msg.get("output") or [] if o.get("type") == "function_call"]


def measure(case, run):
    user, reply, next_ts = first_turn(run["chat"])
    text = reply.get("content", "")
    notes = "\n".join(n["md"] for n in run["notes"])  # pull keeps only the notes this chat wrote
    names = calls(reply)
    sub_calls = sum(len(calls(m)) for s in run["subagents"] for m in s["chat"]["history"]["messages"].values())
    end = next_ts or run["updated"]
    usage = reply.get("usage") or {}
    facts = {k: v for k, v in case["facts"].items() if not k.startswith("_")}
    return {
        "model": reply.get("model"),
        "wall_s": end - user["timestamp"],
        "wall_is_upper_bound": next_ts is None,
        "tool_calls": len(names),
        "delegated": names.count("delegate_task"),
        "subagent_tool_calls": sub_calls,
        "charts_in_chat": len(re.findall(r"```mermaid", text)),
        "charts_in_notes": len(re.findall(r"```mermaid", notes)),
        "leaked_tool_markup": bool(re.search(r"<tool_call>|</function>|<function=", text)),
        "facts_found": sum(1 for v in facts.values() if v in text or v in notes),
        "facts_total": len(facts),
        "out_tokens": usage.get("output_tokens") or usage.get("completion_tokens"),
        "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
    }


def pull(case, label, chat_id):
    chat_id = chat_id_uuid(chat_id)
    out = subprocess.run(["ssh", "-o", "BatchMode=yes", owui_host(), "docker", "exec", "-i",
                          shlex.quote(CONTAINER), "python3", "-", shlex.quote(chat_id)],
                         input=DUMP, capture_output=True, text=True)
    if out.returncode:
        sys.exit(out.stderr.strip())
    run = json.loads(out.stdout)
    _, reply, _ = first_turn(run["chat"])
    # A note counts only if this chat wrote it with write_note: runs overlap, so the time window alone
    # catches another model's note. A write_note typed out as text (Flash-Next, 2026-10-07) wrote nothing.
    titles = {json.loads(o.get("arguments") or "{}").get("title") for o in reply.get("output") or []
              if o.get("type") == "function_call" and o.get("name") == "write_note"}
    run["notes"] = [n for n in run["notes"] if n["title"] in titles]
    if not reply.get("done"):
        sys.exit("the reply is not finished - pull it when it is")
    os.makedirs(case["results"], exist_ok=True)
    run["label"] = label
    run["measured"] = measure(case, run)
    # ⛔ THE SETUP IS RECORDED NOW, not at post time: the box and its serving change between the run and
    # the post. A run pulled long after it ran gets today's setup - pull straight after the run.
    run["setup"] = resolve_setup(run.pop("owui"), run["chat"], reply.get("model"))
    print("setup:", json.dumps(run["setup"]))
    path = os.path.join(case["results"], f"{label}.json")
    json.dump(run, open(path, "w"), indent=1)
    with open(os.path.join(case["results"], f"{label}.md"), "w") as f:
        f.write(reply.get("content", ""))
        for n in run["notes"]:
            f.write(f"\n\n---\n\n# NOTE: {n['title']}\n\n{n['md']}")
    print(json.dumps(run["measured"], indent=1))
    print(f"saved {path} and the answer as .md - score it: ./research.py rubric <case> {label}")


def _served(url):
    """The model ids an OpenAI-compatible connection serves, or None when it cannot be read."""
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/models", timeout=15) as r:
            return {m["id"] for m in json.loads(r.read().decode())["data"]}
    except Exception:
        return None


def resolve_setup(owui, chat, model_id):
    """Which box and serving id answered: the Open WebUI model (a wrapper follows its base model) matched to
    one connection by its prefix, or by what an unprefixed connection serves; the connection's URL matched
    to labtargets.TARGETS; then that server's own setup. Unresolved says why and carries no setup."""
    models = owui.get("models") or {}
    base = (models.get(model_id) or {}).get("base_model_id") or model_id
    # The thinking level the client sent: the chat's own, else the model row's, else its base's.
    effort = next((p.get("reasoning_effort") for p in ((chat.get("params") or {}),
                   (models.get(model_id) or {}).get("params") or {}, (models.get(base) or {}).get("params") or {})
                   if p.get("reasoning_effort")), None)
    out = {"captured": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "openwebui_model": model_id, "base_model": base, "client_reasoning_effort": effort,
           "prefixes": sorted({c.get("prefix_id") for c in (owui.get("configs") or {}).values()} - {None, ""})}
    hits, unread = [], []
    for i, url in enumerate(owui.get("urls") or []):
        c = (owui.get("configs") or {}).get(str(i)) or {}
        if c.get("enable") is False:
            continue
        p = c.get("prefix_id") or ""
        if p:
            if base.startswith(p + "."):
                hits.append((url, base[len(p) + 1:]))
        else:
            ids = c.get("model_ids") or _served(url)
            if ids is None:
                unread.append(url)
            elif base in ids:
                hits.append((url, base))
    # A prefix match is unambiguous; an unprefixed one is only when every unprefixed connection was read.
    if len(hits) != 1 or (unread and hits[0][1] == base):
        return {**out, "unresolved": f"{len(hits)} connections match {base!r}"
                + (f"; unreadable: {', '.join(unread)}" if unread else "")}
    url, sid = hits[0]
    api = re.sub(r"/v1/?$", "", url.rstrip("/"))
    target = next((k for k, t in TARGETS.items() if t.get("api") == api), None)
    out.update(connection=url, serving_id=sid)
    if not target:
        return {**out, "unresolved": f"{api} is not in labtargets.TARGETS"}
    # As LLMAgentTest reads it: llama-swap's /props first, else the Spark pair's container capture.
    facts = runtime_facts(api, sid) or container_facts(target, sid)
    if effort:
        facts["thinking"] = effort      # what the client sent overrides the server default it would get
    return {**out, "target": target, "machine": TARGETS[target].get("machine"), "facts": facts}


def strip_prefix(model_id, prefixes=None):
    """The served name inside an Open WebUI model id ('spark.GLM-5.3-Flash-EXL3' -> 'GLM-5.3-Flash-EXL3').
    A run pulled before the prefixes were recorded reads today's: only the name depends on it, no setup."""
    if prefixes is None:
        out = subprocess.run(["ssh", "-o", "BatchMode=yes", owui_host(), "docker", "exec", "-i",
                              shlex.quote(CONTAINER), "python3", "-"],
                             input=PREFIXES, capture_output=True, text=True)
        if out.returncode:
            sys.exit(f"cannot read Open WebUI's connection prefixes to name the model: {out.stderr.strip()}")
        prefixes = json.loads(out.stdout)
    p = next((p for p in prefixes if model_id.startswith(p + ".")), None)
    return model_id[len(p) + 1:] if p else model_id


PREFIXES = r'''
import json, sqlite3
c = sqlite3.connect("file:/app/backend/data/webui.db?mode=ro", uri=True)
r = c.execute("select value from config where key='openai.api_configs'").fetchone()
print(json.dumps(sorted({v.get("prefix_id") for v in json.loads(r[0] or "{}").values()} - {None, ""})))
'''


def rubric_path(case, label):
    return os.path.join(case["results"], f"{label}.rubric.json")


def rubric(case, label):
    if not os.path.exists(os.path.join(case["results"], f"{label}.json")):
        sys.exit(f"no pulled run {label} in {case['results']}")
    path = rubric_path(case, label)
    if os.path.exists(path):
        print(f"{path} exists - edit it")
        return
    json.dump({k: None for k in RUBRIC_KEYS}, open(path, "w"), indent=1)
    print(f"wrote {path} - fill every field (see the case's rubric for what each counts)")


def suite_for(case):
    """⛔ ONE SUITE KEY PER CASE: a model's row is per suite, so two cases under one key would be
    medianed together as runs of one row. Each case is its own JR table."""
    return jrsuite.Suite(
        key=f"LLMResearchTest/{case['name']}", name=f"JR Research Test: {case.get('title', case['name'])}",
        version=SUITE_VERSION, family="research", source="LLMResearchTest research.py", columns=COLUMNS,
        description=("Can the model research and chart honestly in Open WebUI: finds the facts, plots only "
                     "what it found, draws charts that render, invents no tools."))


def post(case, label, dry_run):
    path = os.path.join(case["results"], f"{label}.json")
    if not os.path.exists(path):
        sys.exit(f"⛔ no pulled run {label} - pull it first")
    run = json.load(open(path))
    rpath = rubric_path(case, label)
    if not os.path.exists(rpath):
        sys.exit(f"⛔ no rubric for {label} - ./research.py rubric {case['name']} {label}, then score it")
    rub = json.load(open(rpath))
    missing = [k for k in RUBRIC_KEYS if rub.get(k) is None]
    if missing:
        sys.exit(f"⛔ {label} NOT POSTED - rubric incomplete: {', '.join(missing)}")
    m, setup = run["measured"], run.get("setup") or {}
    # ⛔ Setup only as recorded at pull time; a run pulled before that existed, or one whose box did not
    # resolve, posts none (absent is honest). The box may serve something else by now.
    fields = {"machine": setup.get("machine"), **(setup.get("facts") or {})} if setup.get("target") else {}
    sid = setup.get("serving_id") or strip_prefix(setup.get("base_model") or m["model"], setup.get("prefixes"))
    suite = suite_for(case)
    cfg = {"run_label": label, "chat_id": run["id"], "openwebui_model": setup.get("openwebui_model"),
           "out_tokens": m.get("out_tokens"), "reasoning_tokens": m.get("reasoning_tokens"),
           "delegated": m.get("delegated"), "subagent_tool_calls": m.get("subagent_tool_calls"),
           "charts_in_chat": m.get("charts_in_chat"), "charts_in_notes": m.get("charts_in_notes"),
           "leaked_tool_markup": m.get("leaked_tool_markup"), "wall_is_upper_bound": m.get("wall_is_upper_bound"),
           "facts_found": m["facts_found"], "facts_total": m["facts_total"], "scored_by": rub["scored_by"]}
    values = {"facts": round(100.0 * m["facts_found"] / m["facts_total"], 1),
              "invented_points": rub["invented_points"], "invented_claims": rub["invented_claims"],
              "renders": 100 if rub["renders"] else 0, "real_points": rub["real_points"],
              "tool_calls": m["tool_calls"], "time": m["wall_s"]}
    rows = [suite.row(catalog_name(sid), c.key, values[c.key], cases=1, config=cfg,
                      notes=rub["notes"] or None, **fields) for c in COLUMNS]
    if dry_run:
        for r in rows:
            print(json.dumps(r))
        print(f"dry run: {len(rows)} row(s) for {label} ({catalog_name(sid)}"
              f"{', ' + fields['machine'] if fields.get('machine') else ', no setup'}) - nothing posted")
        return
    jrsuite.load_dotenv(os.path.join(HERE, ".env"))
    bad = jrsuite.submit(jrsuite.connect("LLMResearchTest"), rows)
    if bad:
        print(f"⛔ {len(bad)} of {len(rows)} row(s) for {label} were NOT recorded:")
        for b in bad:
            print(f"     {b}")
        sys.exit(1)
    print(f"✓ posted and confirmed {len(rows)} row(s) for {label}")


def summary(case):
    cols = ["model", "wall_s", "tool_calls", "delegated", "subagent_tool_calls", "charts_in_chat",
            "charts_in_notes", "leaked_tool_markup", "facts_found", "out_tokens"]
    print("| run | " + " | ".join(cols) + " |")
    print("|" + "---|" * (len(cols) + 1))
    for fn in sorted(os.listdir(case["results"])):
        if fn.endswith(".json") and not fn.endswith(".rubric.json"):
            m = json.load(open(os.path.join(case["results"], fn)))["measured"]
            m["wall_s"] = f"{'<=' if m['wall_is_upper_bound'] else ''}{m['wall_s']}"
            m["facts_found"] = f"{m['facts_found']}/{m['facts_total']}"
            print(f"| {fn[:-5]} | " + " | ".join(str(m[c]) for c in cols) + " |")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["pull", "summary", "rubric", "post"])
    p.add_argument("case")
    p.add_argument("label", nargs="?")
    p.add_argument("chat_id", nargs="?")
    p.add_argument("--dry-run", action="store_true", help="post: print the rows, post nothing")
    a = p.parse_args()
    case = load_case(a.case)
    if a.command in ("pull", "rubric", "post") and not a.label:
        p.error(f"{a.command} needs <label>")
    if a.command == "pull":
        if not a.chat_id:
            p.error("pull needs <label> <chat-id>")
        pull(case, a.label, a.chat_id)
    elif a.command == "rubric":
        rubric(case, a.label)
    elif a.command == "post":
        post(case, a.label, a.dry_run)
    else:
        summary(case)


if __name__ == "__main__":
    main()
