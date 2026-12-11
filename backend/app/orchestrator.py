"""Friday -> Jarvis -> Edith pipeline (LangGraph) + direct agent chat.

Hand-offs are structured: every one is stored on the task with task_id, project_id,
from/to, status and a summary. Agents never message each other free-form.
"""
import json
import re
from datetime import datetime, timezone
from typing import TypedDict
from bson import ObjectId
from langgraph.graph import END, StateGraph
from . import gateway
from . import github as gh
from . import qa
from . import workspace as ws
from .agents import (JARVIS_FILES_SYSTEM, PLAN_SYSTEM, QA_SYSTEM, SYSTEMS, is_pipeline,
                     parse_files, parse_mentions, strip_tags)
from .config import settings
from .db import db


def now():
    return datetime.now(timezone.utc)


async def agent_doc(key: str) -> dict:
    return await db.agents.find_one({"key": key})


async def project_context(pid: str) -> str:
    proj = await db.projects.find_one({"_id": ObjectId(pid)}) or {}
    mem = await db.project_memory.find_one({"project_id": pid}) or {}
    recent = [m async for m in db.messages.find({"project_id": pid}).sort("created_at", -1).limit(12)]
    tasks = [t async for t in db.tasks.find({"project_id": pid}).sort("created_at", -1).limit(3)]
    repo = proj.get("repo_full_name") or "NOT LINKED (the founder must create or link one in the GitHub tab before /task can commit code)"
    lines = [f"PROJECT: {proj.get('name', '?')} | GitHub repo: {repo} | status: {proj.get('status', '?')}"]
    if proj.get("description"):
        lines.append(f"DESCRIPTION: {proj['description']}")
    if mem.get("notes"):
        lines.append(f"PROJECT MEMORY (founder notes):\n{mem['notes']}")
    files = await ws.paths_summary(pid)
    if files:
        lines.append(files)
    if tasks:
        lines.append("RECENT TASKS:\n" + "\n".join(f"- {t['goal']} [{t['status']}]" for t in tasks))
    if recent:  # newest first, generous per-message cap, honest marker when shortened
        budget, chunks = 24000, []
        for m in recent:
            t = m["text"]
            cap = min(len(t), 8000, budget)
            if cap <= 0:
                break
            budget -= cap
            more = f"\n[... {len(t) - cap} more characters not shown here]" if cap < len(t) else ""
            chunks.append(f"{m['author']}: {t[:cap]}{more}")
        lines.append("RECENT CHAT:\n" + "\n\n".join(reversed(chunks)))
    return "\n\n".join(lines)


async def post(pid: str, author: str, text: str, out: list) -> None:
    doc = {"project_id": pid, "author": author, "text": text, "created_at": now()}
    res = await db.messages.insert_one(doc)
    doc["id"] = str(res.inserted_id)
    doc.pop("_id", None)
    out.append(doc)


def parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        return d if isinstance(d, dict) else None
    except json.JSONDecodeError:
        return None


# ---------- pipeline ----------
class S(TypedDict, total=False):
    pid: str
    request: str
    context: str
    task_id: str
    goal: str
    criteria: list
    work: str
    verdict: str
    summary: str
    findings: list
    attempts: int
    out: list
    repo: str
    base: str
    branch: str
    changes: list
    commit: str
    pr_number: int
    pr_url: str
    run: dict


async def handoff(task_id: str, pid: str, frm: str, to: str, status: str, summary: str,
                  branch: str | None = None, commit: str | None = None):
    await db.tasks.update_one({"_id": ObjectId(task_id)}, {
        "$push": {"handoffs": {"task_id": task_id, "project_id": pid, "from": frm, "to": to,
                               "status": status, "summary": summary[:500], "branch": branch,
                               "commit": commit, "at": now()}},
        "$set": {"status": status, "updated_at": now()}})


async def n_friday(s: S) -> S:
    out = s["out"]
    text = await gateway.complete(await agent_doc("friday"), PLAN_SYSTEM,
                                  f"{s['context']}\n\nFOUNDER REQUEST:\n{s['request']}", s["pid"])
    plan = parse_json(text) or {}
    goal = str(plan.get("goal") or s["request"])[:300]
    criteria = [str(c) for c in plan.get("acceptance_criteria", []) if c][:8] or \
        ["Request is fully addressed", "Code is complete and runnable", "Edge cases are handled"]
    res = await db.tasks.insert_one({
        "project_id": s["pid"], "goal": goal, "criteria": criteria, "status": "planned",
        "handoffs": [], "work": "", "verdict": None, "findings": [], "summary": "",
        "repo": s.get("repo"), "branch": None, "commit": None, "pr_number": None, "pr_url": None,
        "created_at": now(), "updated_at": now()})
    tid = str(res.inserted_id)
    await handoff(tid, s["pid"], "friday", "jarvis", "in_progress", f"Task created: {goal}")
    await post(s["pid"], "friday", "Task created: " + goal + "\n\nAcceptance criteria:\n" +
               "\n".join(f"• {c}" for c in criteria) + "\n\nHanding off to Jarvis.", out)
    return {"task_id": tid, "goal": goal, "criteria": criteria, "attempts": 0, "out": out}


async def n_jarvis(s: S) -> S:
    out, pid = s["out"], s["pid"]
    retry = ""
    if s.get("findings"):
        retry = ("\n\nREVIEWER FINDINGS TO FIX (previous attempt failed):\n" +
                 "\n".join(f"- {f}" for f in s["findings"]) +
                 "\n\nReturn the complete corrected files.")
    attempts = s.get("attempts", 0) + 1
    if s.get("repo") and not await ws.rows(pid):  # first run on an existing repo: start from its code
        try:
            await ws.pull(pid, s["repo"])
        except gh.GitHubError:
            pass  # empty or unreadable repo: start from scratch
    prompt = (f"{s['context']}\n\nTASK: {s['goal']}\nACCEPTANCE CRITERIA:\n" +
              "\n".join(f"- {c}" for c in s["criteria"]) + retry + "\n\n" + await ws.context(pid))
    text = await gateway.complete(await agent_doc("jarvis"), JARVIS_FILES_SYSTEM, prompt, pid,
                                  s["task_id"], max_tokens=12000)
    summary, files = parse_files(text)
    err = ""
    try:
        changes = gh.validate_changes(files)
    except gh.PolicyError as e:
        changes, err = [], str(e)
    if not changes:
        msg = f"Jarvis did not return a usable set of files: {err or 'no <<<FILE ...>>> blocks found'}"
        await post(pid, "jarvis", msg, out)
        return {"changes": [], "attempts": attempts, "verdict": "fail", "summary": msg, "findings": [msg], "out": out}
    await ws.replace_many(pid, changes, "jarvis")
    work = (summary or "Changes prepared") + "\nFiles: " + ", ".join(p for p, _ in changes)
    await db.tasks.update_one({"_id": ObjectId(s["task_id"])}, {"$set": {"work": work}})
    await post(pid, "jarvis", work + "\nSaved to the Code tab.", out)
    return {"changes": changes, "work": work, "attempts": attempts, "out": out}


def after_jarvis(s: S) -> str:
    if s.get("changes"):
        return "commit_pr" if s.get("repo") else "test"
    return "jarvis" if s["attempts"] <= settings.max_qa_retries else "finalize"


def slug(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:30] or "task"


async def n_commit(s: S) -> S:
    out, repo, tid = s["out"], s["repo"], s["task_id"]
    branch = s.get("branch")
    if not branch:
        branch = f"technova/{tid[-6:]}-{slug(s['goal'])}"
        await gh.create_branch(repo, branch, s["base"])
    sha = await gh.commit_files(repo, branch, s["changes"],
                                f"{s['goal'][:60]}\n\nTechNova task {tid}, attempt {s['attempts']}")
    pr = {"number": s.get("pr_number"), "url": s.get("pr_url")}
    if not pr["number"]:
        body = (f"**Goal:** {s['goal']}\n\n**Acceptance criteria:**\n" +
                "\n".join(f"- {c}" for c in s["criteria"]) + f"\n\nTechNova task `{tid}`. Opened by Jarvis.")
        pr = await gh.open_pr(repo, branch, s["base"], f"[TechNova] {s['goal'][:80]}", body)
    await db.tasks.update_one({"_id": ObjectId(tid)}, {"$set": {
        "branch": branch, "commit": sha, "pr_number": pr["number"], "pr_url": pr["url"]}})
    await handoff(tid, s["pid"], "jarvis", "edith", "in_qa",
                  f"Committed {len(s['changes'])} file(s), PR #{pr['number']}", branch, sha)
    await post(s["pid"], "jarvis", f"Committed {len(s['changes'])} file(s) to `{branch}` ({sha[:7]}).\n"
               f"Pull request #{pr['number']}: {pr['url']}", out)
    return {"branch": branch, "commit": sha, "pr_number": pr["number"], "pr_url": pr["url"]}


async def n_test(s: S) -> S:
    if not qa.enabled():
        return {"run": None}
    repo, sha = s.get("repo"), s.get("commit")
    data = None if (repo and sha) else await ws.to_zip(s["pid"])  # no repo yet: test the workspace itself
    run = await qa.run_tests(s["pid"], s["task_id"], repo, sha, data)
    if not run:
        return {"run": None}
    await post(s["pid"], "edith", qa.summary_line(run), s["out"])
    return {"run": run}


def render_files(changes, budget: int = 60000) -> str:
    """Whole files only. Anything that does not fit is named, never cut mid-file."""
    shown, omitted, used = [], [], 0
    for path, data in changes:
        t = data.decode(errors="replace")
        if used + len(t) > budget:
            omitted.append(path)
            continue
        used += len(t)
        shown.append(f"### {path} ({len(t)} characters, shown in full)\n{t}")
    out = "SUBMITTED FILES:\n" + "\n\n".join(shown)
    if omitted:
        out += ("\n\n[Not shown only because of the review window; this is NOT a defect in the work: "
                + ", ".join(omitted) + "]")
    return out


async def n_edith(s: S) -> S:
    out = s["out"]
    submitted = render_files(s.get("changes") or [])
    prompt = (f"TASK: {s['goal']}\nACCEPTANCE CRITERIA:\n" + "\n".join(f"- {c}" for c in s["criteria"]) +
              f"\n\n{submitted}\n\n{qa.evidence(s.get('run'))}")
    text = await gateway.complete(await agent_doc("edith"), QA_SYSTEM, prompt, s["pid"], s["task_id"])
    r = parse_json(text) or {}
    verdict = "pass" if str(r.get("verdict", "")).lower() == "pass" else "fail"
    findings = [str(f) for f in r.get("findings", [])] if verdict == "fail" else []
    summary = str(r.get("summary") or ("QA could not parse a structured result." if not r else ""))
    hard = qa.hard_findings(s.get("run"))
    if hard:  # real test/security evidence overrides the model's opinion
        verdict, findings = "fail", hard + findings
        summary = "Failed on automated evidence. " + summary
    await db.tasks.update_one({"_id": ObjectId(s["task_id"])},
                              {"$set": {"verdict": verdict, "findings": findings, "summary": summary}})
    await post(s["pid"], "edith", f"QA verdict: {verdict.upper()}\n{summary}" +
               ("\n" + "\n".join(f"• {f}" for f in findings) if findings else ""), out)
    return {"verdict": verdict, "findings": findings, "summary": summary, "out": out}


def after_edith(s: S) -> str:
    if s["verdict"] == "fail" and s["attempts"] <= settings.max_qa_retries:
        return "jarvis"
    return "finalize"


async def n_finalize(s: S) -> S:
    ok = s["verdict"] == "pass"
    await handoff(s["task_id"], s["pid"], "edith", "friday",
                  "ready_for_review" if ok else "failed_qa", s["summary"], s.get("branch"), s.get("commit"))
    if ok:
        msg = ("Task passed QA. Review and merge the pull request from the Tasks tab: " + s["pr_url"]
               if s.get("pr_url") else "Task passed QA. The files are in the Code tab: review them, then link a GitHub repo "
               "and use Push to GitHub to open a pull request.")
    else:
        msg = "Task did not pass QA after retries. Open Tasks to see Edith's findings."
        if s.get("pr_url"):
            msg += f" The PR stays open for inspection: {s['pr_url']}"
    await post(s["pid"], "friday", msg, s["out"])
    return {}


def build_graph():
    g = StateGraph(S)
    g.add_node("friday", n_friday)
    g.add_node("jarvis", n_jarvis)
    g.add_node("commit_pr", n_commit)
    g.add_node("edith", n_edith)
    g.add_node("finalize", n_finalize)
    g.set_entry_point("friday")
    g.add_edge("friday", "jarvis")
    g.add_conditional_edges("jarvis", after_jarvis, {"commit_pr": "commit_pr", "test": "test",
                                                      "jarvis": "jarvis", "finalize": "finalize"})
    g.add_node("test", n_test)
    g.add_edge("commit_pr", "test")
    g.add_edge("test", "edith")
    g.add_conditional_edges("edith", after_edith, {"jarvis": "jarvis", "finalize": "finalize"})
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()


# ---------- entry point ----------
async def handle_message(pid: str, text: str) -> list[dict]:
    out: list[dict] = []
    try:
        context = await project_context(pid)
        if is_pipeline(text):
            request = strip_tags(text)
            if not request:
                await post(pid, "system", "Give me a goal, e.g. '/task add a login page'.", out)
                return out
            proj = await db.projects.find_one({"_id": ObjectId(pid)}) or {}
            repo = proj.get("repo_full_name") if gh.configured() else None
            state = {"pid": pid, "request": request, "context": context, "out": out}
            if repo:
                state.update(repo=repo, base=await gh.default_branch(repo))
            await GRAPH.ainvoke(state, {"recursion_limit": 30})
        else:
            for key in parse_mentions(text):
                agent = await agent_doc(key)
                reply = await gateway.complete(agent, SYSTEMS[key],
                                               f"{context}\n\nFOUNDER MESSAGE:\n{strip_tags(text) or text}", pid)
                await post(pid, key, reply, out)
    except gateway.GatewayError as e:
        await post(pid, "system", f"Model error: {e}", out)
    except gh.GitHubError as e:
        await post(pid, "system", f"GitHub error: {e}", out)
    return out
