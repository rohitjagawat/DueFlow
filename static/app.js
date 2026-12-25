"use strict";
const $=s=>document.querySelector(s), content=$("#content"),modal=$("#modal");
let invoices=[], meta={}, page="overview", filter="All", query="", timer;
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
const money=v=>new Intl.NumberFormat("en-IN",{style:"currency",currency:"INR",maximumFractionDigits:2,minimumFractionDigits:0}).format(v||0);
const fmtDate=s=>s?new Date(s+"T00:00:00").toLocaleDateString("en-IN",{day:"2-digit",month:"short",year:"numeric"}):"—";
const sum=(rows,k)=>rows.reduce((s,r)=>s+r[k],0);
const btn=(label,act,cls="")=>`<button type="button" class="btn ${cls}" data-action="${act}">${label}</button>`;
const pill=(text,color)=>`<span class="pill ${color}">${esc(text)}</span>`;
const status=r=>pill(r.status,r.status==="Paid"?"green":r.status==="Overdue"?"red":"gray");
const toast=msg=>{let t=$("#toast");t.textContent=msg;t.classList.add("show");clearTimeout(timer);timer=setTimeout(()=>t.classList.remove("show"),4200)};
async function api(path,opts={}){
  if(meta.hosted && opts.body instanceof FormData && opts.body.get("file")?.size>4194304)
    throw new Error("Hosted uploads are limited to 4 MB.");
  let r=await fetch(path.startsWith("/api/")?path:"/api"+path,{...opts,headers:{...(opts.body && !(opts.body instanceof FormData)?{"Content-Type":"application/json"}:{}),...opts.headers}});if(r.status===401){location.replace('/login');throw new Error('Session expired')}if(!r.ok){let error;try{error=(await r.json()).detail}catch{error=r.statusText}throw new Error(Array.isArray(error)?error.map(x=>x.msg).join("; "):error||"Request failed")}return r.json()}
async function load(){[invoices,meta]=await Promise.all([api("/invoices"),api("/meta")]);if(meta.hosted)await loadAccount();else $("#demoBadge").hidden=!meta.demo;$("#navCount").textContent=invoices.length;$("#blockCount").textContent=invoices.filter(r=>r.issues.length).length;render()}
function header(title,sub,actions=""){return `<div class="page-head"><div><h1>${title}</h1><p>${sub}</p></div><div class="actions">${actions}</div></div>`}
function table(rows){if(!rows.length)return '<div class="empty">No invoices match. Add an invoice or change your filters.</div>';return `<div class="table-scroll"><table><thead><tr><th>Invoice / customer</th><th>Due date</th><th>Amount</th><th>Outstanding</th><th>Status</th><th>Readiness</th><th></th></tr></thead><tbody>${rows.map(r=>`<tr><td><strong>${esc(r.number)}</strong><small>${esc(r.customer)}</small></td><td>${fmtDate(r.due)}</td><td>${money(r.amount)}</td><td><strong>${money(r.balance)}</strong></td><td>${status(r)}</td><td>${r.issues.length?pill(r.issues.length+" issue"+(r.issues.length!==1?"s":""),"amber"):pill(r.status==="Paid"?"Settled":r.lines.length?"Matched":"No flags","green")}</td><td><button class="link-button" data-action="detail:${r.id}">View →</button></td></tr>`).join("")}</tbody></table></div>`}
function metric(label,val,icon,desc,cl=""){return `<div class="kpi"><div class="kpi-top">${label}<span class="metric-icon">${icon}</span></div><div class="metric ${cl}">${val}</div><small>${desc}</small></div>`}
function ageing(rows){const buckets=[["Not due",r=>r.days_overdue===0],["1–30 days",r=>r.days_overdue>0&&r.days_overdue<=30],["31–60 days",r=>r.days_overdue>30&&r.days_overdue<=60],["61+ days",r=>r.days_overdue>60]];let max=Math.max(1,...buckets.map(b=>sum(rows.filter(b[1]),"balance")));return buckets.map((b,i)=>{let v=sum(rows.filter(b[1]),"balance");return `<div class="bar-row"><span>${b[0]}</span><div class="track"><div class="fill ${i?"over":""}" style="width:${v/max*100}%"></div></div><b>${money(v)}</b></div>`}).join("")}
function overview(){let open=invoices.filter(r=>r.balance>0), late=open.filter(r=>r.status==="Overdue"), blocked=open.filter(r=>r.issues.length);return header("Receivables overview","Balances, payment delays and document discrepancies.",btn("↑ Import invoices","import")+btn("+ New invoice","new","primary"))+`<div class="kpis">${metric("Total outstanding",money(sum(open,"balance")),"₹",open.length+" open invoices")}${metric("Overdue amount",money(sum(late,"balance")),"◷",late.length+" overdue invoices","red")}${metric("Payment blockers",blocked.length,"◇",money(sum(blocked,"balance"))+" affected")}${metric("Payments recorded",money(sum(invoices,"paid")),"↘","All-time recorded payments","green")}</div><div class="two-col"><section class="panel"><div class="panel-head"><div><h2>Outstanding by age</h2><p>Open invoice balances by days overdue</p></div><span class="pill gray">INR</span></div><div class="chart">${ageing(open)}</div></section><section class="panel"><div class="panel-head"><div><h2>Priority actions</h2><p>Resolve issues holding up approval</p></div><button class="link-button" data-action="page:blockers">View all →</button></div><div class="priority">${blocked.sort((a,b)=>b.balance-a.balance).slice(0,3).map(r=>`<div class="priority-item" data-action="detail:${r.id}" tabindex="0" role="button"><span class="warning-icon">!</span><div><strong>${esc(r.customer)}</strong><small>${esc(r.issues[0])}</small></div><span class="value">${money(r.balance)}<br><small>${esc(r.number)}</small></span></div>`).join("")||'<div class="empty">No outstanding document issues.</div>'}</div></section></div><section class="panel"><div class="panel-head"><div><h2>Recent invoices</h2><p>Track balances, approvals and evidence</p></div><button class="link-button" data-action="page:invoices">View all →</button></div>${table(invoices.slice(0,7))}</section>`}
function listPage(){let blocked=page==="blockers";let rows=blocked?invoices.filter(r=>r.issues.length):invoices;rows=rows.filter(r=>(filter==="All"||r.status===filter)&&(!query||[r.customer,r.number,r.po,...r.issues].join(" ").toLowerCase().includes(query.toLowerCase())));return header(blocked?"Payment blockers":"Invoices",blocked?"Review missing documents, buyer approvals and disputes.":"Manage invoice records and track payments.",btn("↓ Export CSV","export")+btn("↑ Import","import")+btn("+ New invoice","new","primary"))+`<section class="panel"><div class="panel-head"><h2><span id="resultCount">${rows.length}</span> ${blocked?"invoices requiring action":"invoices"}</h2></div><div class="filters"><input id="search" placeholder="Search invoice, customer or PO…" value="${esc(query)}" aria-label="Search invoices"><select id="filter" class="filter" aria-label="Filter by status">${["All","Open","Overdue","Paid"].map(x=>`<option ${filter===x?"selected":""}>${x}</option>`).join("")}</select></div><div id="tableBody">${table(rows)}</div></section>`}
function report(){return header("Reports","Export records for your accountant or internal review.")+`<div class="report-card panel"><h2>Receivables report</h2><p>Invoice numbers, balances, due dates, buyer approval status and current blockers, in a single CSV file.</p>${btn("↓ Export receivables","export","primary")}</div><div class="panel"><div class="panel-head"><h2>Outstanding by age</h2></div><div class="chart">${ageing(invoices.filter(r=>r.balance>0))}</div></div>`}
function settings(){if(meta.hosted)return businessSettings();return header("Settings","Manage this local workspace.")+`<div class="report-card panel"><h2>Data storage</h2><p>Your invoices and uploaded documents are stored locally in the project’s data folder. This MVP has no authentication or cloud synchronization. Do not expose it to a public network.</p></div><div class="report-card panel"><h2>Demo records</h2><p>Remove the sample records before using real business data. New invoices will be kept.</p>${btn("Clear demo records","clear","danger")}</div>`}
function render(){let name={overview:"Overview",invoices:"Invoices",blockers:"Payment blockers",reports:"Reports",settings:"Settings"};$("#crumb").textContent=name[page];document.querySelectorAll("[data-page]").forEach(b=>b.classList.toggle("active",b.dataset.page===page));content.innerHTML=page==="overview"?overview():page==="reports"?report():page==="settings"?settings():listPage();let search=$("#search");if(search)search.addEventListener("input",e=>{query=e.target.value;let rows=invoices.filter(r=>(page!=="blockers"||r.issues.length)&&(filter==="All"||r.status===filter)&&[r.customer,r.number,r.po,...r.issues].join(" ").toLowerCase().includes(query.toLowerCase()));$("#resultCount").textContent=rows.length;$("#tableBody").innerHTML=table(rows)});$("#filter")?.addEventListener("change",e=>{filter=e.target.value;render()})}
function navigate(p){if(!["overview","invoices","blockers","reports","settings"].includes(p))p="overview";page=p;filter="All";query="";history.replaceState(null,"","#"+p);$(".sidebar").classList.remove("open");render()}
function openModal(title,html){$("#modalTitle").textContent=title;$("#modalBody").innerHTML=html;if(!modal.open)modal.showModal()}
function field(label,name,value="",type="text",required=true,extra=""){return `<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" ${required?"required":""} ${extra}></label>`}
function formError(form,e){let el=form.querySelector(".error");if(!el){el=document.createElement("div");el.className="error";form.prepend(el)}el.textContent=e.message}
function invoiceForm(id){let r=invoices.find(x=>x.id===id)||{issued:meta.today,due:meta.today,requires_pod:true,approval:"Pending"};openModal(id?"Edit invoice":"New invoice",`<form id="invoiceForm">${id?"":'<div class="detail-block" style="padding-top:0"><label>Standard extraction · PDF or TXT<input id="extractFile" type="file" accept=".pdf,.txt"></label><details class="subnote"><summary>Gemini · Scan a sample invoice</summary><p id="aiInfo"></p><label id="aiUpload" hidden>PDF, TXT, JPG or PNG · up to 4 MB<input id="aiFile" type="file" accept=".pdf,.txt,.jpg,.jpeg,.png"></label></details><p class="subnote" id="extractNotice" role="status">Standard extraction runs without Gemini. Verify suggested fields.</p></div>'}<div class="form-grid">${field("Invoice number","number",r.number)}${field("Customer","customer",r.customer)}${field("Purchase order","po",r.po,"text",false)}${field("Customer email","email",r.email,"email",false)}${field("Issue date","issued",r.issued,"date")}${field("Due date","due",r.due,"date")}${field("Invoice amount (₹)","amount",r.amount,"number",true,'min="0.01" step="0.01"')}<label>Buyer approval<select name="approval">${["Pending","Submitted","Approved","Disputed"].map(x=>`<option ${r.approval===x?"selected":""}>${x}</option>`).join("")}</select></label><label class="wide">Notes<textarea name="notes" rows="2">${esc(r.notes)}</textarea></label><label class="wide check-label"><input type="checkbox" name="requires_pod" ${r.requires_pod?"checked":""}> Require verified proof of delivery / GRN</label></div><div class="form-end">${btn("Cancel","close")}<button class="btn primary" type="submit">Save invoice</button></div></form>`);if(!id)bindExtraction();$("#invoiceForm").onsubmit=async e=>{e.preventDefault();let f=e.currentTarget,v=Object.fromEntries(new FormData(f));v.requires_pod=f.elements.requires_pod.checked;try{await api(id?"/invoices/"+id:"/invoices",{method:id?"PUT":"POST",body:JSON.stringify(v)});modal.close();await load();toast("Invoice saved")}catch(e){formError(f,e)}}}
function detail(id){let r=invoices.find(r=>r.id===id);if(!r)return;openModal(r.number+" · "+r.customer,`<div class="detail-grid"><div><small>Invoice value</small><strong>${money(r.amount)}</strong></div><div><small>Amount paid</small><strong>${money(r.paid)}</strong></div><div><small>Outstanding</small><strong>${money(r.balance)}</strong></div></div><div class="detail-block"><div class="actions">${status(r)}${pill(r.approval,"gray")}</div><p class="subnote">Due ${fmtDate(r.due)} · PO: ${esc(r.po||"Not recorded")}</p><div class="actions">${btn("Edit","edit:"+id,"small")}${r.balance>0?btn("Record payment","payment:"+id,"primary small")+btn("Draft follow-up","draft:"+id,"small"):""}${btn("Delete","delete:"+id,"danger small")}</div></div>${matchSummary(r)}<div class="detail-block"><h3>Payment blockers</h3><div class="issue-list">${r.issues.map(x=>`<div class="issue">${esc(x)}</div>`).join("")||'<p>No current blockers.</p>'}</div></div><div class="detail-block"><h3>Supporting documents</h3><p class="subnote">PDF text is extracted locally. Images and scanned PDFs require manual review. Verification is recorded only when you approve the document.</p>${r.documents.map(d=>`<div class="doc-row"><span><strong>${esc(d.kind)}</strong><br>${esc(d.name)}</span>${d.reviewed?pill("Reviewed","green"):btn("Mark reviewed","review:"+d.id+":"+id,"small")}<a class="btn small" href="/api/documents/${d.id}" download>Download</a><details style="width:100%"><summary>Extracted text / check</summary><pre>${esc(d.extracted||"No selectable text. Review the original file.")}</pre>${d.po_missing?'<p class="subnote">PO number not found in extracted text. Check manually; this is not proof of a mismatch.</p>':""}</details></div>`).join("")}<form id="docForm"><div class="form-grid" style="margin-top:14px"><label>Document type<select name="kind"><option>Invoice</option><option>PO</option><option>POD</option><option>GRN</option><option>Other</option></select></label><label>File (up to ${meta.hosted?4:10} MB)<input name="file" type="file" required accept=".pdf,.txt,.png,.jpg,.jpeg"></label></div><div class="form-end"><button class="btn" type="submit">Upload document</button></div></form></div><div class="detail-block"><h3>Payment history</h3><div id="paymentHistory"><p>Loading…</p></div></div>${r.notes?`<p class="subnote">${esc(r.notes)}</p>`:""}`);$("#docForm").onsubmit=async e=>{e.preventDefault();let f=e.currentTarget;try{await api("/invoices/"+id+"/documents",{method:"POST",body:new FormData(f)});await load();detail(id);toast("Document uploaded")}catch(e){formError(f,e)}};api("/invoices/"+id+"/payments").then(rows=>{let el=$("#paymentHistory");if(el)el.innerHTML=rows.length?rows.map(p=>`<div class="doc-row"><span>${fmtDate(p.paid_on)} · ${esc(p.reference||"No reference")}</span><strong>${money(p.amount)}</strong></div>`).join(""):"<p>No payment entries. Demo records may include a starting balance.</p>"}).catch(e=>toast(e.message))}
function payment(id){let r=invoices.find(x=>x.id===id);openModal("Record payment",`<p class="subnote">Outstanding: ${money(r.balance)}</p><form id="payForm"><div class="form-grid">${field("Payment amount (₹)","amount",r.balance,"number",true,'min="0.01" step="0.01" max="'+r.balance+'"')}${field("Payment date","paid_on",meta.today,"date")}${field("Reference / UTR","reference","","text",false)}</div><div class="form-end"><button class="btn primary" type="submit">Save payment</button></div></form>`);$("#payForm").onsubmit=async e=>{e.preventDefault();let f=e.currentTarget;try{await api("/invoices/"+id+"/payments",{method:"POST",body:JSON.stringify(Object.fromEntries(new FormData(f)))});await load();detail(id);toast("Payment recorded")}catch(e){formError(f,e)}}}
function draft(id){let r=invoices.find(x=>x.id===id);let msg=lang=>lang==="hi"?`नमस्ते ${r.customer},\nकृपया चालान ${r.number} (बकाया ${money(r.balance)}, देय तिथि ${fmtDate(r.due)}) की भुगतान स्थिति की जानकारी दें। यदि किसी दस्तावेज़ या स्पष्टीकरण की आवश्यकता है तो कृपया बताएं। धन्यवाद।`:`Hello ${r.customer},\n\nCould you please confirm the payment or approval status of invoice ${r.number}? The outstanding balance is ${money(r.balance)}, and the due date is ${fmtDate(r.due)}.\n\nPlease let us know if you require any supporting documents or clarification. Thank you.`;openModal("Follow-up draft",`<p class="subnote">Review and copy this template. Nothing is sent automatically.</p><label>Language<select id="lang"><option value="en">English</option><option value="hi">Hindi</option></select></label><textarea id="draftText" rows="8" style="margin-top:12px">${esc(msg("en"))}</textarea><div class="form-end">${btn("Copy message","copy","primary")}</div>`);$("#lang").onchange=e=>$("#draftText").value=msg(e.target.value)}
function importModal(){openModal("Import invoices",`<p>Upload a CSV or Excel workbook with the columns below. Date format: YYYY-MM-DD. Maximum 2,000 rows. Duplicates are skipped and reported.</p><p class="subnote"><code>number, customer, po, issued, due, amount, email, approval, requires_pod</code></p><a class="link-button" href="/static/template.csv" download>Download sample CSV</a><form id="impForm"><label style="margin-top:18px">CSV / Excel file<input type="file" name="file" accept=".csv,.xlsx" required></label><div class="form-end"><button class="btn primary" type="submit">Import records</button></div></form><div id="importResult"></div>`);$("#impForm").onsubmit=async e=>{e.preventDefault();let f=e.currentTarget;try{let r=await api("/import",{method:"POST",body:new FormData(f)});await load();$("#importResult").innerHTML=`<p>Imported ${r.imported} invoice(s). ${r.errors.length} row(s) skipped.</p>${r.errors.slice(0,20).map(x=>`<div class="error">Row ${x.row}: ${esc(x.error)}</div>`).join("")}`;toast("Import completed")}catch(e){formError(f,e)}}}
document.addEventListener("click",async e=>{let el=e.target.closest("[data-action],[data-page]");if(!el)return;let act=el.dataset.action||"page:"+el.dataset.page;let [a,id,arg]=act.split(":");let n=Number(id);if(el.tagName==="BUTTON"&&el.type!=="submit")e.preventDefault();try{switch(a){case"logout":await api("/api/logout",{method:"POST"});location.replace("/login");break;case"billing":await manageBilling(id);break;case"page":navigate(id);break;case"match":matchEditor(n);break;case"new":invoiceForm();break;case"edit":invoiceForm(n);break;case"detail":detail(n);break;case"payment":payment(n);break;case"draft":draft(n);break;case"import":importModal();break;case"close":modal.close();break;case"export":location.href="/api/export";break;case"copy":await navigator.clipboard.writeText($("#draftText").value);toast("Copied to clipboard");break;case"review":if(confirm("Confirm that you reviewed the original file and verified it belongs to this invoice?")){await api("/documents/"+n+"/review",{method:"POST"});await load();detail(Number(arg));toast("Document marked reviewed")}break;case"delete":if(confirm("Delete this invoice and its documents and payment history?")){await api("/invoices/"+n,{method:"DELETE"});modal.close();await load();toast("Invoice deleted")}break;case"clear":if(confirm("Remove sample invoices and their documents?")){await api("/demo/clear",{method:"POST"});await load();toast("Demo records cleared")}break}}catch(e){toast(e.message)}})
document.addEventListener("keydown",e=>{if((e.key==="Enter"||e.key===" ")&&e.target.matches(".priority-item")){e.preventDefault();e.target.click()}})
$("#closeModal").onclick=()=>modal.close();$("#menuBtn").onclick=()=>$(".sidebar").classList.toggle("open");$("#refreshBtn").onclick=()=>load().then(()=>toast("Workspace refreshed")).catch(e=>toast(e.message));window.addEventListener("hashchange",()=>navigate(location.hash.slice(1)));
page=["overview","invoices","blockers","reports","settings"].includes(location.hash.slice(1))?location.hash.slice(1):"overview";load().catch(e=>{content.innerHTML='<div class="error">Could not connect to DueFlow API. Check that the server is running.</div>';toast(e.message)});
function suggestedLine(r){
  const line={};
  for(const [kind,qty,price] of [["PO","ordered","po_price"],["Invoice","billed","price"],["GRN","received"]]){
    const docs=r.documents.filter(d=>d.kind===kind&&d.extracted);
    if(docs.length!==1)continue;
    const read=pattern=>{
      const hits=[...docs[0].extracted.matchAll(pattern)];
      return hits.length===1?hits[0][1]:"";
    };
    line[qty]=read(/^[ \t]*(?:(?:received|ordered|billed)[ \t]+)?(?:qty|quantity)[ \t]*[:=][ \t]*(\d+(?:\.\d{1,3})?)[ \t]*$/gim);
    if(price)line[price]=read(/^[ \t]*(?:unit price|rate)[ \t]*[:=][ \t]*(?:INR|₹|Rs\.?)?[ \t]*(\d+(?:\.\d{1,2})?)[ \t]*$/gim);
  }
  return line;
}
function matchEditor(id){
  const r=invoices.find(x=>x.id===id);
  const suggestion=r.lines.length?{}:suggestedLine(r);
  openModal("Three-way match · "+r.number,`
    <p>Compare the same item and unit across all three documents. Use prices before tax. Verify each entry before saving.</p>
    <div class="actions subnote">${r.documents.filter(d=>["Invoice","PO","GRN"].includes(d.kind)).map(d=>`<a class="btn small" href="/api/documents/${d.id}" download>${esc(d.kind)} ↓ ${esc(d.name)}</a>`).join("")}</div>
    ${Object.values(suggestion).some(Boolean)?'<div class="issue">Suggested from document text. Check that the values refer to the same item.</div>':""}
    <form id="matching"><div id="lines"></div>
      ${btn("+ Add item","addLine","small")}
      <div class="form-end">${btn("Cancel","detail:"+id)}<button class="btn primary">Save & compare</button></div>
    </form>`);
  const form=$("#matching");
  function add(line={}){
    const entry=document.createElement("fieldset");
    const num=(label,key,price=false)=>field(label,key,line[key],"number",true,
      'min="'+(price||key==="received"?0:0.001)+'" step="'+(price?0.01:0.001)+'"');
    entry.innerHTML=`<div class="lineHead">${field("Item / SKU","item",line.item,"text",true,'maxlength="100"')}${btn("Remove","removeLine","small danger")}</div>
      <div class="matchGrid"><b>Source</b><b>Quantity</b><b>Unit price (₹)</b>
      <strong>PO</strong>${num("Ordered","ordered")}${num("Agreed","po_price",true)}
      <strong>Invoice</strong>${num("Billed","billed")}${num("Charged","price",true)}
      <strong>GRN</strong>${num("Received","received")}</div>`;
    entry.querySelector("button").onclick=()=>entry.remove();
    $("#lines").append(entry);
  }
  (r.lines.length?r.lines:[suggestion]).forEach(add);
  form.querySelector('[data-action="addLine"]').onclick=()=>add();
  form.onsubmit=async e=>{
    e.preventDefault();
    const lines=Array.from(form.querySelectorAll("fieldset"),el=>Object.fromEntries(Array.from(el.querySelectorAll("input"),x=>[x.name,x.value])));
    if(!lines.length&&!confirm("Clear all comparison entries for this invoice?"))return;
    try{
      await api("/invoices/"+id+"/match",{method:"PUT",body:JSON.stringify({lines})});
      await load();detail(id);
    }catch(err){formError(form,err)}
  };
}
function matchSummary(r){
  return `<div class="detail-block"><div class="lineHead"><h3>Three-way match</h3>${btn(r.lines.length?"Edit comparison":"Compare items","match:"+r.id,"small primary")}</div>
    <p class="subnote">${!r.lines.length?"Check invoice quantities and prices against the PO and goods receipt.":r.differences.length?r.differences.length+" differences · Verify quantities with receiving and rates with the buyer before correcting the invoice.":"Quantities and prices agree for all "+r.lines.length+" entered item(s)."}</p>
    ${r.status==="Paid"?r.differences.map(v=>`<div class="issue">${esc(v)}</div>`).join(""):""}</div>`;
}
let owner;
async function loadAccount(){
  owner=await api("/account");
  $(".workspace strong").textContent=owner.business;
  $(".workspace small").textContent=owner.login;
  $(".avatar").textContent=owner.business[0].toUpperCase();
  $(".side-bottom").innerHTML=btn("Sign out","logout","small");
  $(".profile").textContent=owner.login.slice(0,2).toUpperCase();
  $("#demoBadge").textContent=owner.writable?(owner.status==="trial"?"Trial":owner.status):"Read only";
  $("#demoBadge").hidden=false;
}
async function manageBilling(action){
  if(action==="cancel"&&!confirm("Cancel the subscription now? Access continues through your paid period."))return;
  const response=await fetch(action==="start"?"/billing/start":"/billing/manage/"+action,{method:"POST"});
  const data=await response.json();
  if(!response.ok)throw new Error(data.detail);
  if(data.url)location.assign(data.url);
  else await load();
}
function businessSettings(){
  const date=ts=>new Date(ts*1000).toLocaleString("en-IN");
  const renewable=["trial","cancelled","completed","expired","created"].includes(owner.status);
  return header("Business settings",esc(owner.business),btn("Sign out","logout"))+
  `<section class="panel report-card"><h2>Subscription · ${esc(owner.status)}</h2>
  <p>${owner.writable?"Editing enabled until "+date(owner.access_until):"Read only. You can still download documents and export your data."}</p>
  <p>${owner.plan?esc(owner.plan)+" · 12 billing cycles. Review the terms at Razorpay checkout.":"Checkout is not configured. No payments will be collected."}</p>
  <div class="actions">${owner.plan&&renewable?btn(owner.status==="created"?"Resume checkout":"Subscribe","billing:start","primary"):""}
  ${owner.plan&&owner.status!=="trial"?btn("Refresh billing","billing:refresh"):""}
  ${owner.plan&&["active","authenticated","pending","halted"].includes(owner.status)?btn("Cancel subscription","billing:cancel","danger"):""}</div></section>
  <section class="panel report-card"><h2>Recent account activity</h2>
  ${owner.activity.map(a=>`<p>${date(a.at)} · ${esc(a.action)}</p>`).join("")||"<p>No recent changes.</p>"}</section>`;
}

function bindExtraction(){
  const form=$("#invoiceForm"), notice=$("#extractNotice");
  $("#aiInfo").textContent=meta.gemini?
    "Google may use free-tier files for model training and human review. Only use synthetic or anonymised samples. Never send personal or confidential information.":
    "Gemini is not configured yet. Standard extraction is available.";
  $("#aiUpload").hidden=!meta.gemini;
  for(const input of [$("#extractFile"),$("#aiFile")]){
    input.onchange=async()=>{
      const file=input.files[0], ai=input.id==="aiFile";
      if(!file)return;
      input.value="";
      if(ai&&!confirm("Send this file to Google Gemini? Confirm it contains no confidential, personal or sensitive data. Google may use it for model improvement and human review."))return;
      const fd=new FormData();
      fd.append("file",file);
      if(ai)fd.append("consent","true");
      const controls=Array.from(form.elements).filter(x=>x.type!=="button");
      controls.forEach(x=>x.disabled=true);
      notice.textContent=ai?"Reading sample with Gemini…":"Reading document…";
      try{
        const result=await api(ai?"/extract/gemini":"/extract",{method:"POST",body:fd});
        for(const [key,val] of Object.entries(result.suggestions)){
          if(["customer","number","po","issued","due","amount"].includes(key))form.elements[key].value=val;
        }
        notice.textContent=Object.keys(result.suggestions).length+" fields suggested. "+result.notice;
      }catch(err){notice.textContent=err.message}
      finally{controls.forEach(x=>x.disabled=false)}
    };
  }
}
