"""Dashboard — action-first: what needs doing, then the portfolio."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from .. import auth, changes, monitor, workflow
from ..db import ChangeEvent, User, get_session
from ..web import base_context, render

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, session: Session = Depends(get_session), user: User = Depends(auth.require_user)):
    projects = auth.visible_projects(session, user).order_by().all()
    subs = [s for p in projects for s in p.submissions]
    prog = workflow.progress(subs)
    docs = [d for p in projects for d in p.documents]
    issued = [d for d in docs if d.status == "issued"]
    outdated = [d for d in docs if d.status == "outdated"]
    expiring = changes.expiring(session, auth.client_ids(session, user))
    open_changes = auth.visible_changes(session, user).filter(ChangeEvent.status == "open") \
        .order_by(ChangeEvent.created_at.desc()).all()

    rows = []
    for p in sorted(projects, key=lambda p: p.target_date or p.created_at.date()):
        pr = workflow.progress(p.submissions)
        rows.append({"p": p, "prog": pr, "stage": workflow.project_stage(p),
                     "docs": [d for d in p.documents if d.status in ("issued", "outdated", "draft")]})

    todo = []
    for p in projects:
        pr = workflow.progress(p.submissions)
        link = f"/projects/{p.id}"
        if pr["rejected"]:
            todo.append(dict(level="red", owner="client", title=f"{pr['rejected']} item(s) sent back for rework",
                             title_zh=f"{pr['rejected']} 项已退回，需返工",
                             sub=f"{p.code} · {p.title}", href=f"{link}/collect?status=rejected"))
        if pr["awaiting_ai"]:
            todo.append(dict(level="orange", owner="expert", title=f"{pr['awaiting_ai']} submission(s) waiting for AI pre-review",
                             title_zh=f"{pr['awaiting_ai']} 项提交待 AI 初审",
                             sub=f"{p.code} · {p.client.name}", href=f"/review?project={p.id}"))
        if pr["awaiting_expert"]:
            todo.append(dict(level="orange", owner="expert", title=f"{pr['awaiting_expert']} item(s) ready for expert decision",
                             title_zh=f"{pr['awaiting_expert']} 项待专家决定",
                             sub=f"{p.code} · {p.client.name}", href=f"/review?project={p.id}"))
        if workflow.project_stage(p) == "ready":
            todo.append(dict(level="green", owner="expert", title="All items closed — issue TD & DoC",
                             title_zh="全部条目已关闭——可签发 TD 与 DoC",
                             sub=f"{p.code} · {p.title}", href=f"{link}/documents"))
        if pr["pending"] and not user.is_expert:
            todo.append(dict(level="yellow", owner="client", title=f"{pr['pending']} item(s) still to collect",
                             title_zh=f"{pr['pending']} 项仍待收集",
                             sub=f"{p.code} · {p.title}", href=f"{link}/collect?status=pending"))
    for d in outdated:
        todo.append(dict(level="red", owner="expert", title=f"{d.kind} {d.number} needs an update",
                         title_zh=f"{d.kind} {d.number} 需要更新", sub=d.outdated_reason,
                         sub_zh=changes.outdated_reason_zh(d.outdated_reason), href=f"/projects/{d.project_id}/documents"))
    for ev in open_changes:
        n_comp, n_sub = len(ev.impact.get('components', [])), len(ev.impact.get('submissions', []))
        en, zh = changes.title_pair(ev)
        todo.append(dict(level="orange", owner="both", title=f"{ev.code} {en}", title_zh=f"{ev.code} {zh}" if zh else "",
                         sub=f"{n_comp} component(s) · {n_sub} item(s) affected — review the impact",
                         sub_zh=f"涉及 {n_comp} 个组件 · {n_sub} 个条目——请评估影响",
                         href=f"/changes/{ev.id}"))
    rank = {"red": 0, "orange": 1, "yellow": 2, "green": 3}
    mine = [t for t in todo if t["owner"] in ("both", "expert" if user.is_expert else "client")]
    mine.sort(key=lambda t: rank[t["level"]])

    kpis = {
        "readiness": prog["pct"], "awaiting": prog["awaiting_expert"] + prog["awaiting_ai"],
        "to_action": prog["pending"] + prog["rejected"], "projects": len(projects),
        "issued": len(issued), "outdated": len(outdated), "expiring": len(expiring),
        "changes": len(open_changes), "total_items": prog["total"], "done": prog["done"],
        "drafts": sum(1 for d in docs if d.status == "draft"),
    }
    flow = [
        ("Collect", "收集", f"{prog['pending'] + prog['rejected']:,} open", f"{prog['pending'] + prog['rejected']:,} 项未完成",
         "Client uploads data & evidence per item", "客户按条目上传数据与证据"),
        ("AI pre-review", "AI 初审", f"{prog['awaiting_ai']:,} waiting", f"{prog['awaiting_ai']:,} 项待处理",
         "Checks against the PPWR knowledge base", "依据 PPWR 知识库检查"),
        ("Expert review", "专家复审", f"{prog['awaiting_expert']:,} waiting", f"{prog['awaiting_expert']:,} 项待处理",
         "TÜV SÜD approves, rejects or marks N/A", "TÜV SÜD 批准、退回或确认不适用"),
        ("Generate", "生成", f"{kpis['drafts']:,} draft docs", f"{kpis['drafts']:,} 份草稿文件",
         "TD (Annex VII) & DoC (Annex VIII) from live data", "依据实时数据生成 TD（附件 VII）与 DoC（附件 VIII）"),
        ("Issue & maintain", "签发与维护", f"{len(issued):,} issued · {len(outdated)} outdated",
         f"{len(issued):,} 份已签发 · {len(outdated)} 份需更新",
         "Changes re-open what they touch", "变更会重新打开受影响的条目"),
    ]
    return render("dashboard.html", base_context(request, session, "dashboard", rows=rows, todo=mine[:9],
                                                 kpis=kpis, flow=flow, expiring=expiring[:6],
                                                 reg_updates=monitor.visible_updates(session).limit(4).all(),
                                                 reg_seen=monitor.acked_ids(session, user)))
