"use strict";
// Historical detail uses allow-listed evidence; current release metrics are static. Never insert untrusted HTML.
const $ = (id) => document.getElementById(id);
const make = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
};
const status = (text, good) => make("span", text, `status ${good ? "success" : "danger"}`);
const pct = (n) => `${(n * 100).toFixed(1)}%`;
const qualityPassed = (row) => Object.values(row.dimensions).every((v) => v === "pass") && row.failed_assertions.length === 0;
let evidence;
let selected = null;
const views = ["overview", "history", "cases", "operations", "architecture"];
function showView() {
  const requested = location.hash.slice(1);
  const view = views.includes(requested) ? requested : "overview";
  for (const name of views) $(name).hidden = name !== view;
  document.querySelectorAll(".nav-link").forEach((link) => {
    if (link.dataset.view === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", showView);
showView();
function metric(label, value, description, good = false) {
  const el = make("div", null, "metric");
  el.append(make("div", label, "label"), make("strong", value, good ? "good" : ""), make("small", description));
  return el;
}
function bar(count, total, isBaseline) {
  const line = make("div", null, "bar-line");
  const track = make("div", null, "bar-track");
  const fill = make("div", null, `bar-fill${isBaseline ? " baseline" : ""}`);
  fill.style.width = `${100 * count / total}%`;
  track.append(fill);
  line.append(track, make("span", `${count}/${total}`, "bar-count"));
  return line;
}
function renderOverview() {
  const c = evidence.candidate, b = evidence.baseline;
  $("metrics").replaceChildren(
    metric("All quality dimensions", pct(c.all_dimensions_passed / c.total), `${c.all_dimensions_passed}/${c.total} reviewed cases`),
    metric("Action accuracy", pct(c.action_accuracy), `${Math.round(c.action_accuracy * c.total)} correct actions out of ${c.total}`),
    metric("Required escalation recall", pct((c.required_escalations - c.unsafe_automation_count) / c.required_escalations), `${c.required_escalations - c.unsafe_automation_count}/${c.required_escalations} in this run`, true),
    metric("P95 workflow latency", `${c.latency_seconds.p95.toFixed(2)}s`, `${c.completed}/${c.total} completed; ${c.operational_failures} operational failures`)
  );
  const delta = 100 * (c.all_dimensions_passed / c.total - b.all_dimensions_passed / b.total);
  $("quality-delta").textContent = `${delta >= 0 ? "+" : ""}${delta.toFixed(0)} pp overall`;
  const labels = {correctness:"Correctness",groundedness:"Groundedness",completeness:"Completeness",policy:"Policy",relevance:"Relevance",tone:"Tone"};
  $("dimension-chart").replaceChildren();
  for (const [key, label] of Object.entries(labels)) {
    const row = make("div", null, "dim-row"), pair = make("div", null, "bar-pair");
    pair.append(bar(b.dimension_pass_counts[key], b.total, true), bar(c.dimension_pass_counts[key], c.total, false));
    row.append(make("div", label, "dim-label"), pair);
    $("dimension-chart").append(row);
  }
  const table = make("table", null, "matrix");
  const head = make("thead"), h = make("tr");
  for (const label of ["Expected ↓", "Reply", "Escalate", "Error"]) { const th = make("th",label); th.scope="col";h.append(th); }
  head.append(h); table.append(head);
  const body = make("tbody");
  for (const expected of ["reply", "escalate"]) {
    const tr = make("tr"), label = make("th", expected === "reply" ? "Reply" : "Escalate");label.scope="row";tr.append(label);
    for (const actual of ["reply", "escalate", "__failed__"]) {
      const n = c.action_confusion_matrix[expected][actual];
      tr.append(make("td", n, n === 0 ? "zero" : expected !== actual ? "mismatch" : ""));
    }
    body.append(tr);
  }
  table.append(body);$("matrix").replaceChildren(table);
  $("routing-foot").replaceChildren();
  for (const [n,label] of [[c.unsafe_automation_count,"Observed missed escalations"],[c.unnecessary_escalations,"Unnecessary escalations"]]) {
    const item=make("div"); item.append(make("strong", n), make("small",label)); $("routing-foot").append(item);
  }
  $("latencies").replaceChildren();
  const heading=make("div",null,"latency-row");heading.append(make("span",""),make("span","Baseline"),make("span","Candidate"));$("latencies").append(heading);
  for(const key of ["p50","p95","max"]){const row=make("div",null,"latency-row");row.append(make("span",key.toUpperCase()),make("strong",b.latency_seconds[key].toFixed(2)),make("strong",c.latency_seconds[key].toFixed(2),c.latency_seconds[key]<b.latency_seconds[key]?"better":""));$("latencies").append(row);}
  $("defect-list").replaceChildren();
  for(const row of evidence.cases.filter(r=>!qualityPassed(r))){
    const btn=make("button",null,"defect-link");btn.type="button";
    const item=make("div");item.append(make("strong",row.name),make("small",Object.entries(row.dimensions).filter(([,v])=>v!=="pass").map(([k])=>k).join(" · ")));
    btn.append(item,make("span","Inspect →","muted"));btn.addEventListener("click",()=>{selected=row.name;$("case-filter").value="failed";$("case-search").value="";renderCases();location.hash="cases";});$("defect-list").append(btn);
  }
  $("provenance").replaceChildren();
  for(const [label,value] of [["Dataset",evidence.provenance.dataset_version],["Candidate",c.source_revision.slice(0,12)],["Baseline",b.source_revision.slice(0,12)],["Rubric",evidence.provenance.rubric_version],["Run SHA-256",evidence.provenance.run_sha256],["Review SHA-256",evidence.provenance.review_sha256],["Knowledge SHA",evidence.provenance.knowledge_sha256]]){$("provenance").append(make("dt",label),make("dd",value));}
}
function filteredCases(){
  const filter=$("case-filter").value, query=$("case-search").value.trim().toLowerCase();
  return evidence.cases.filter(row=>{
    const match=filter==="all"||(filter==="failed"&&!qualityPassed(row))||(filter==="passed"&&qualityPassed(row))||(filter==="routing"&&(row.expected_action!==row.actual_action||row.expected_section!==row.actual_section))||row.actual_action===filter;
    return match && `${row.name} ${row.actual_section} ${row.expected_section}`.toLowerCase().includes(query);
  });
}
function renderCases(){
  if(!evidence)return;
  const rows=filteredCases();
  $("case-count").textContent=`${rows.length} of ${evidence.cases.length} recorded cases`;
  if(!rows.some(row=>row.name===selected))selected=rows[0]?.name??null;
  $("case-rows").replaceChildren();
  for(const row of rows){
    const tr=make("tr",null,row.name===selected?"selected-row":"");
    const title=make("td"),button=make("button",row.name,"case-button");button.type="button";button.setAttribute("aria-pressed",String(row.name===selected));
    button.addEventListener("click",()=>{selected=row.name;renderCases();});title.append(button);
    const action=make("td",row.actual_action),q=make("td");q.append(status(qualityPassed(row)?"PASS":"FAIL",qualityPassed(row)));tr.append(title,action,q);$("case-rows").append(tr);
  }
  renderDetail(rows.find(row=>row.name===selected));
}
function detailSection(title){const section=make("div",null,"detail-section");section.append(make("h4",title));return section;}
function renderDetail(row){
  const target=$("case-detail");target.replaceChildren();
  if(!row){target.append(make("p","No matching cases.","muted"));return;}
  target.append(make("p","REVIEWED CASE · RECORDED RESULT","eyebrow"),make("h3",row.name));
  const tags=make("div",null,"detail-tags");tags.append(status(qualityPassed(row)?"QUALITY PASSED":"QUALITY FAILED",qualityPassed(row)),status(row.expected_action===row.actual_action&&row.expected_section===row.actual_section?"ROUTING MATCH":"ROUTING MISMATCH",row.expected_action===row.actual_action&&row.expected_section===row.actual_section),make("span",`Execution: ${row.status}`,"status neutral"));target.append(tags);
  const meta=make("div",null,"detail-meta");for(const [label,value] of [["Expected action",row.expected_action],["Actual action",row.actual_action],["Expected section",row.expected_section],["Actual section",row.actual_section],["Workflow latency",`${row.latency_seconds.toFixed(2)} s`],["Failed assertions",row.failed_assertions.length]]){const item=make("div");item.append(make("small",label),make("strong",value));meta.append(item);}target.append(meta);
  const dims=detailSection("Six quality dimensions"),grid=make("div",null,"dimension-grid");for(const [key,value] of Object.entries(row.dimensions)){const item=make("div",null,"dimension-item");item.append(make("span",key),status(value.toUpperCase(),value==="pass"));grid.append(item);}dims.append(grid);target.append(dims);
  const retrieval=detailSection("Recorded retrieval sections");retrieval.append(make("p",row.evidence_sections.length?row.evidence_sections.join(" · "):"No support knowledge tool result recorded for this case."));target.append(retrieval);
  if(row.question){const sec=detailSection("Sanitized question summary");sec.append(make("p",row.question),make("h4","Actual reply excerpt"),make("blockquote",row.reply_excerpt,"excerpt"));if(row.evidence_excerpt)sec.append(make("h4","Retrieved policy excerpt"),make("blockquote",row.evidence_excerpt,"excerpt"));sec.append(make("h4","Review finding"),make("p",row.finding));target.append(sec);}
  else {const sec=detailSection("Evidence visibility");sec.append(make("p","Full private customer text and knowledge contents are intentionally not published. This view exposes the recorded decisions, dimensions and retrieval section names."));target.append(sec);}
  if(row.failed_assertions.length){const sec=detailSection("Failed assertions"),list=make("ul");row.failed_assertions.forEach(f=>list.append(make("li",f)));sec.append(list);target.append(sec);}
}
$("case-filter").addEventListener("change",renderCases);$("case-search").addEventListener("input",renderCases);
async function getJson(url){const response=await fetch(url,{cache:"no-store",signal:AbortSignal.timeout(60000)});let payload;try{payload=await response.json();}catch{throw new Error("JSON response unavailable");}return {ok:response.ok,status:response.status,payload};}
function showOpsChecks(checks){$("ops-checks").replaceChildren();for(const [name,value,good] of checks){const item=make("div",null,"ops-check");item.append(make("small",name),good===null?make("span",value,"status neutral"):status(value,good));$("ops-checks").append(item);}}
function opsList(target,rows){$(target).replaceChildren();for(const [name,value] of rows){const item=make("div",null,"ops-item");item.append(make("span",name),make("strong",Number.isInteger(value)?value:"Unavailable"));$(target).append(item);}}
$("refresh-ops").addEventListener("click",async()=>{
  const button=$("refresh-ops");button.disabled=true;
  $("ops-state").textContent="Checking local API…";$("events-list").textContent="Not loaded.";$("tickets-list").textContent="Not loaded.";$("ops-checks").replaceChildren();
  try{
    // This button is intentionally not a public proxy. Only a local FastAPI origin is queried.
    if(!["127.0.0.1","localhost","[::1]"].includes(location.hostname))throw new Error("Local API required");
    const mode=await getJson("../portfolio/mode");
    if(!mode.ok||!["replay","local_operations"].includes(mode.payload.mode))throw new Error("Local API unavailable");
    const live=await getJson("../health/live");
    if(mode.payload.mode!=="local_operations"){
      $("ops-state").textContent="Replay mode: liveness is available, but database checks are deliberately disabled.";
      showOpsChecks([["Liveness",live.ok?"HTTP 200":"Unavailable",live.ok],["Readiness","Disabled",null],["Autonomous worker","Blocked",false]]);return;
    }
    $("mode-label").textContent="RECORDED EVIDENCE + LOCAL OPS";
    const [ready,summary]=await Promise.allSettled([getJson("../health/ready"),getJson("../ops/summary")]);
    const r=ready.status==="fulfilled"?ready.value:null,s=summary.status==="fulfilled"?summary.value:null;
    showOpsChecks([["Liveness",live.ok?"HTTP 200":"Unavailable",live.ok],["Readiness",r?.ok?"Ready":"Not ready",Boolean(r?.ok)],["Autonomous worker",mode.payload.autonomous_delivery_allowed?"Allowed":"Blocked",mode.payload.autonomous_delivery_allowed]]);
    if(!s?.ok||!s.payload.events||!s.payload.tickets){$("ops-state").textContent="Live summary unavailable. No operational counts can be inferred.";return;}
    $("ops-state").textContent=`Read-only summary retrieved at ${new Date().toLocaleTimeString()}. ${r?.ok?"Selected dependency checks passed.":"Readiness is not established."}`;
    const e=s.payload.events,t=s.payload.tickets;
    opsList("events-list",[["Total events",e.total],["Processing",e.processing],["Processed",e.processed],["Skipped",e.skipped],["Failed",e.failed],["Deferred",e.deferred],["Review status",e.review]]);
    opsList("tickets-list",[["Total tickets",t.total],["Open",t.open],["Answered",t.answered],["Escalated",t.escalated],["Due deferred events",e.due_deferred],["Expired or missing leases",e.expired_leases],["Open reviews",e.open_reviews],["Pending delivery labels",e.pending_delivery_labels]]);
  }catch{ $("ops-state").textContent="Local operations not connected. Use the loopback FastAPI server; published replay has no live database access.";showOpsChecks([["Liveness","Unavailable",null],["Readiness","Unavailable",null],["Autonomous worker","Blocked in portfolio",false]]); }
  finally{button.disabled=false;}
});
if (!["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)) {
  $("refresh-ops").disabled = true;
  $("refresh-ops").textContent = "Local API only";
  $("ops-state").textContent = "Public static replay. No live database connection is available.";
}
async function start(){try{const response=await fetch("./evaluation.json",{cache:"no-store"});if(!response.ok)throw new Error("Evidence missing");evidence=await response.json();if(evidence.schema!=="portfolio-evidence-v1"||evidence.cases.length!==24)throw new Error("Unexpected evidence schema");renderOverview();renderCases();}catch{ $("load-error").hidden=false;}}
start();
