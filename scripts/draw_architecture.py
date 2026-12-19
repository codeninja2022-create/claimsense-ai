"""Generate docs/architecture.svg (hand-placed swimlane layout). Run: python -m scripts.draw_architecture"""
from __future__ import annotations

from html import escape
from pathlib import Path

W, H = 1700, 1110
C = {  # palette
    "human": ("#EAF7EE", "#2F855A"), "client": ("#F2F2F2", "#718096"), "det": ("#EBF4FF", "#2B6CB0"),
    "model": ("#FFF8E6", "#B7791F"), "ops": ("#F7F7F7", "#A0AEC0"), "red": "#C0392B", "ink": "#1A202C",
    "mute": "#4A5568",
}
out: list[str] = []


def zone(x, y, w, h, kind, title, sub="", dashed=False):
    fill, stroke = C[kind]
    dash = ' stroke-dasharray="8 5"' if dashed else ""
    sw = 2.5 if dashed else 1.4
    st = C["red"] if dashed else stroke
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="{st}" stroke-width="{sw}"{dash}/>')
    out.append(f'<text x="{x+14}" y="{y+20}" class="zt" fill="{stroke}">{escape(title)}</text>')
    if sub:
        out.append(f'<text x="{x+14}" y="{y+36}" class="zs">{escape(sub)}</text>')


def box(x, y, w, h, kind, title, lines=(), strong=False):
    _, stroke = C[kind]
    sw = 2.4 if strong else 1.3
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#FFFFFF" stroke="{stroke}" stroke-width="{sw}"/>')
    ty = y + 18
    out.append(f'<text x="{x+w/2}" y="{ty}" class="bt" text-anchor="middle">{escape(title)}</text>')
    for i, ln in enumerate(lines):
        out.append(f'<text x="{x+w/2}" y="{ty+15+i*13}" class="bs" text-anchor="middle">{escape(ln)}</text>')


def arrow(pts, label, red=False, both=False, dashed=False, badge_at=None):
    col = C["red"] if red else "#4A5568"
    sw = 2.4 if red else 1.4
    d = "M" + " L".join(f"{x},{y}" for x, y in pts)
    mk = "ar" if red else "ag"
    extra = f' marker-start="url(#{mk}s)"' if both else ""
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{sw}" marker-end="url(#{mk})"{extra}{dash}/>')
    if badge_at is None:  # midpoint of longest segment
        segs = list(zip(pts, pts[1:]))
        (x1, y1), (x2, y2) = max(segs, key=lambda s: abs(s[0][0]-s[1][0]) + abs(s[0][1]-s[1][1]))
        badge_at = ((x1 + x2) / 2, (y1 + y2) / 2)
    bx, by = badge_at
    out.append(f'<circle cx="{bx}" cy="{by}" r="13" fill="{col}" stroke="#fff" stroke-width="1.5"/>')
    out.append(f'<text x="{bx}" y="{by+3.5}" class="bd" text-anchor="middle">{label}</text>')


out.append(f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Inter, DejaVu Sans, sans-serif">
<defs>
 <marker id="ag" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#4A5568"/></marker>
 <marker id="ags" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="#4A5568"/></marker>
 <marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{C['red']}"/></marker>
 <marker id="ars" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{C['red']}"/></marker>
</defs>
<style>
 .zt{{font-size:13px;font-weight:700;letter-spacing:.3px}} .zs{{font-size:10.5px;fill:#4A5568}}
 .bt{{font-size:12px;font-weight:700;fill:#1A202C}} .bs{{font-size:10px;fill:#4A5568}}
 .bd{{font-size:9.5px;font-weight:700;fill:#fff}} .lg{{font-size:10.5px;fill:#1A202C}} .lgb{{font-size:10.5px;font-weight:700}}
 .t1{{font-size:18px;font-weight:700;fill:#1A202C}} .t2{{font-size:11.5px;fill:#4A5568}}
</style>
<rect width="{W}" height="{H}" fill="#FFFFFF"/>
<text x="20" y="28" class="t1">ClaimSense AI: runtime architecture, data flows and the code/model boundary</text>
<text x="20" y="46" class="t2">Each arrow is a numbered data flow (key below). Red arrows cross the boundary between deterministic code and model judgment.</text>
''')

# ---------------- zones ----------------
zone(20, 66, 450, 128, "human", "", "")
out.append('<text x="232" y="86" class="zt" fill="#2F855A">HUMAN</text><text x="290" y="86" class="zs">accountable for every outcome</text>')
zone(690, 66, 500, 128, "client", "CLIENT SYSTEMS", "synthetic stand-ins, reached only through the MCP door")
zone(20, 208, 1660, 318, "det", "", "")
out.append('<text x="905" y="438" class="zt" fill="#2B6CB0">DETERMINISTIC CODE</text>')
for i, t in enumerate(["identity · access control ·", "policy dates · money · validation", "Python 3.12 · FastAPI · ECS Fargate", "unit-tested · makes no model calls"]):
    out.append(f'<text x="905" y="{456+i*14}" class="zs">{t}</text>')
zone(20, 560, 1660, 150, "model", "MODEL JUDGMENT", "", dashed=True)
for i, t in enumerate(["OpenAI Agents SDK, strict structured", "output. Every judgment cites the",
                       "clause, document or field it relied on.", "Agents never see tokens, pick IDs,",
                       "compute money, write, or decide access."]):
    out.append(f'<text x="34" y="{600+i*14}" class="zs">{escape(t)}</text>')
zone(20, 728, 1660, 120, "ops", "CHANGE CONTROL AND PLATFORM (AWS)")

# colour key (top right)
kx, ky = 1215, 78
out.append(f'<text x="{kx}" y="{ky+10}" class="lgb" fill="#1A202C">Key</text>')
for i, (k, t) in enumerate([("det", "deterministic code (ours)"), ("model", "model judgment (ours)"),
                            ("human", "human decision"), ("client", "client system of record")]):
    f, s = C[k]
    out.append(f'<rect x="{kx}" y="{ky+20+i*20}" width="16" height="12" rx="3" fill="{f}" stroke="{s}"/>')
    out.append(f'<text x="{kx+24}" y="{ky+30+i*20}" class="lg">{t}</text>')
out.append(f'<line x1="{kx+230}" y1="{ky+26}" x2="{kx+270}" y2="{ky+26}" stroke="{C["red"]}" stroke-width="2.4"/>')
out.append(f'<text x="{kx+278}" y="{ky+30}" class="lg">crosses the boundary</text>')
out.append(f'<line x1="{kx+230}" y1="{ky+46}" x2="{kx+270}" y2="{ky+46}" stroke="#4A5568" stroke-width="1.4" stroke-dasharray="5 4"/>')
out.append(f'<text x="{kx+278}" y="{ky+50}" class="lg">refusal / review path</text>')
out.append(f'<text x="{kx+230}" y="{ky+70}" class="lg">thick border = control point</text>')

# ---------------- boxes ----------------
box(40, 102, 175, 74, "human", "Adjuster web UI", ["SPA on S3 + CloudFront", "shows provenance per value"])
box(260, 102, 195, 74, "human", "Licensed adjuster", ["confirms or overrides;", "only path to claim_status"])
for i, (t, s) in enumerate([("CMS", "claims, recs, decisions"), ("PAS", "policies + clause corpus"),
                            ("DMS", "documents + OCR text")]):
    box(705 + i * 160, 112, 150, 62, "client", t, [s, ["RDS Postgres", "RDS + pgvector", "S3 + metadata"][i]])

box(40, 248, 175, 56, "det", "API + AuthN", ["verify Cognito JWT"])
box(40, 330, 175, 78, "det", "Authorisation", ["RBAC + assignment AZ-01..05", "runs BEFORE any data read", "or agent call"], strong=True)
box(40, 440, 175, 64, "det", "Audit writer", ["append-only DynamoDB", "every call, granted or denied"])
box(255, 330, 170, 78, "det", "Pipeline orchestrator", ["fixed agent order", "timeouts · 1 retry", "binds run_id to user"])
box(460, 300, 200, 108, "det", "Dossier builder", ["in force? (dates, inclusive)", "lines carried · deductibles",
                                                  "repair/ACV ratio · history count", "doc completeness · contradictions"])
box(700, 232, 480, 58, "det", "ClaimSense MCP server: the one governed door", ["MCP tools · per-user RBAC · claim-scoped · Idempotency-Key · append-only audit"], strong=True)
box(680, 410, 200, 92, "det", "search_clauses wrapper", ["binds claim_id, policy_form,", "as_of in code; records", "retrieved_ids for the run"])
box(1180, 410, 200, 100, "det", "Post-validator", ["strict schema · quotes verbatim", "cited clauses ⊆ retrieved_ids",
                                                   "R1 no APPROVE out of term", "R2 no APPROVE line not carried"], strong=True)
box(1420, 410, 210, 100, "det", "Payout + fallback", ["min(repair, ACV) − deductible", "Decimal, APPROVE only",
                                                      "invalid/timeout → ROUTE", "manual_review (fallback tag)"])
box(1420, 232, 210, 58, "det", "Response assembler", ["tags code | model | fallback"])

for i, (t, l1, l2) in enumerate([("File Reader", "narrative vs documents", "vs history → FileFindings"),
                                  ("Coverage", "which clause responds or", "excludes → clause_ids"),
                                  ("Risk Assessor", "fraud · total loss · injury", "→ RiskAssessment"),
                                  ("Decision Drafter", "APPROVE|FLAG|ROUTE|DENY", "no money fields")]):
    box(440 + i * 245 if i else 440, 592, 200, 92, "model", f"{i+1}. {t}", [l1, l2])
# x positions: 440, 685, 930, 1175

# ---------------- boundary line ----------------
out.append(f'<line x1="20" y1="543" x2="1680" y2="543" stroke="{C["red"]}" stroke-width="3" stroke-dasharray="12 6"/>')
out.append(f'<rect x="830" y="528" width="330" height="31" rx="15" fill="#FFFFFF" stroke="{C["red"]}" stroke-width="2"/>')
out.append(f'<text x="995" y="541" text-anchor="middle" style="font-size:11px;font-weight:700" fill="{C["red"]}">DETERMINISTIC ↔ MODEL BOUNDARY</text>')
out.append(f'<text x="995" y="554" text-anchor="middle" style="font-size:9.5px" fill="{C["red"]}">in: sealed dossier · out: typed JSON, validated in code</text>')

# ---------------- flows ----------------
arrow([(110, 176), (110, 246)], "F1")
arrow([(127, 304), (127, 328)], "F2", badge_at=(150, 316))
arrow([(127, 408), (127, 438)], "F3", badge_at=(150, 423))
arrow([(40, 369), (28, 369), (28, 139), (38, 139)], "F4", dashed=True, badge_at=(28, 250))
arrow([(215, 369), (253, 369)], "F5", badge_at=(234, 352))
arrow([(425, 369), (458, 369)], "F6", badge_at=(441, 352))
arrow([(560, 300), (560, 261), (698, 261)], "F7", badge_at=(630, 261))
arrow([(780, 232), (780, 176)], "F8a", both=True, badge_at=(780, 204))
arrow([(940, 232), (940, 176)], "F8b", both=True, badge_at=(940, 204))
arrow([(1100, 232), (1100, 176)], "F8c", both=True, badge_at=(1100, 204))
arrow([(540, 408), (540, 590)], "F9", red=True, badge_at=(540, 470))
arrow([(640, 638), (683, 638)], "F10", badge_at=(661, 622))
arrow([(760, 590), (760, 504)], "F11", red=True, badge_at=(745, 570))
arrow([(800, 504), (800, 590)], "F13", red=True, badge_at=(815, 570))
arrow([(780, 410), (780, 292)], "F12", both=True, badge_at=(780, 350))
arrow([(885, 638), (928, 638)], "F14", badge_at=(906, 622))
arrow([(1130, 638), (1173, 638)], "F15", badge_at=(1151, 622))
arrow([(1280, 592), (1280, 512)], "F16", red=True, badge_at=(1280, 570))
arrow([(1380, 460), (1418, 460)], "F17", badge_at=(1399, 444))
arrow([(1450, 410), (1450, 316), (1150, 316), (1150, 292)], "F18", badge_at=(1300, 316))
arrow([(1600, 410), (1600, 292)], "F19", badge_at=(1600, 350))
arrow([(1630, 261), (1662, 261), (1662, 58), (127, 58), (127, 100)], "F20", badge_at=(900, 58))
arrow([(357, 176), (357, 276), (217, 276)], "F21", badge_at=(357, 230))
arrow([(215, 139), (258, 139)], "F26", dashed=True, badge_at=(236, 139))

# ops row
ops = [(40, "GitHub Actions", ["unit + contract tests →", "eval gate (150 cases)"]), (330, "ECR", ["push only if", "gate is green"]),
       (590, "ECS Fargate", ["rolling deploy; previous", "task def kept for rollback"]),
       (880, "CloudWatch", ["logs · error rate · volume", "p95 latency · alarm → SNS"]),
       (1170, "Secrets Manager · KMS · IAM", ["OpenAI key, DB creds", "least-privilege task roles"])]
for x, t, ls in ops:
    box(x, 762, 230 if x != 1170 else 260, 70, "ops", t, ls)
arrow([(270, 797), (328, 797)], "F22", badge_at=(299, 797))
arrow([(560, 797), (588, 797)], "F23", badge_at=(574, 780))
arrow([(820, 797), (878, 797)], "F24", badge_at=(849, 797))
arrow([(1168, 797), (1112, 797)], "F25", badge_at=(1140, 797))

# ---------------- flow key ----------------
key = [
 ("F1", "UI → API: POST /claims/{id}/first-pass with bearer JWT"),
 ("F2", "verified identity: user_id, roles, licensed flag"),
 ("F3", "audit event (user, action, resource, granted|denied)"),
 ("F4", "refusal: 403 REFUSED, identical body, no claim data"),
 ("F5", "granted context + new run_id"),
 ("F6", "build dossier(claim_id, as_of)"),
 ("F7", "MCP read tools: get_claim, history, policy, documents, text"),
 ("F8a", "door → claims system: reads + idempotent writes"),
 ("F8b", "door → policy system: policy for claim, clause search"),
 ("F8c", "door → document store: reads + draft doc requests"),
 ("F9", "sealed dossier: facts read-only, doc text quoted untrusted"),
 ("F10", "FileFindings (typed, cited)"),
 ("F11", "tool call search_clauses(query, coverage_line)"),
 ("F12", "MCP tool search_clauses ⇄ hits (form, date bound in code)"),
 ("F13", "ClauseHit[] + retrieved_ids back to the agent"),
 ("F14", "CoverageAssessment (responding / excluding clause_ids)"),
 ("F15", "RiskAssessment (fraud, total loss, injury findings)"),
 ("F16", "DraftDecision JSON: outcome, judgments, citations"),
 ("F17", "valid → payout; invalid twice → deterministic fallback"),
 ("F18", "MCP tool submit_recommendation, key rec-{claim}-{run}"),
 ("F19", "Recommendation (facts + judgments + payout)"),
 ("F20", "response: decision, reasoning, citations, provenance tags"),
 ("F21", "adjuster confirm|override → record_adjuster_decision"),
 ("F22", "container image, only when the eval gate passes"),
 ("F23", "deploy new task definition"),
 ("F24", "logs, metrics, traces from every task"),
 ("F25", "secrets injected at task start (never in image or env file)"),
 ("F26", "adjuster reviews the recommendation in the UI"),
]
zone(20, 862, 1660, 236, "ops", "DATA FLOW KEY")
cols, per = 3, 10
for i, (k, t) in enumerate(key):
    cx, cy = 40 + (i // per) * 550, 900 + (i % per) * 19.5
    red = k in ("F9", "F11", "F13", "F16")
    out.append(f'<text x="{cx}" y="{cy}" class="lgb" fill="{C["red"] if red else "#1A202C"}">{k}</text>')
    out.append(f'<text x="{cx+38}" y="{cy}" class="lg">{escape(t)}</text>')

out.append("</svg>")
Path("docs/architecture.svg").write_text("\n".join(out))
print("wrote docs/architecture.svg")
