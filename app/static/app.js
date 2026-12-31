const $ = id => document.getElementById(id);
const pause = ms => new Promise(done => setTimeout(done, ms));
const LOOK = { "Approved": "ok", "Approved with a note": "ok", "On hold": "hold", "Sent back": "problem", "Rejected": "problem" };
const STEPS = [["Receive", "App"], ["Read", "AI"], ["Check the invoice", "Rules"], ["Find the order", "Rules"],
               ["Compare", "Rules"], ["Check history", "Rules"], ["Decide", "Rules"], ["Act", "App"]];
let current, running = false;

// ---------- small helpers. Text is always set as text, never as HTML, because it comes from invoices ----------
async function call(url, options) {
  let reply;
  try { reply = await fetch(url, options); }
  catch { throw new Error("The app is not responding. Is it still running?"); }
  const body = await reply.json().catch(() => ({}));
  if (!reply.ok) throw Object.assign(new Error(typeof body.detail === "string" ? body.detail : "Something went wrong."), { status: reply.status });
  return body;
}
const send = (method, data) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
function make(tag, words = "", look = "") {
  const el = document.createElement(tag);
  el.textContent = words; el.className = look;
  return el;
}
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + name); svg.setAttribute("aria-hidden", "true"); svg.append(use);
  return svg;
}
function money(n) {
  if (n === null || n === undefined) return null;
  const paise = Number.isInteger(n) ? 0 : 2;
  return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: paise, maximumFractionDigits: paise });
}
const day = words => /^\d{4}-\d\d-\d\d$/.test(words ?? "")
  ? new Date(words + "T00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : words;
function busy(on) { running = on; document.querySelectorAll("button, input").forEach(el => el.disabled = on); }

// ---------- signing in. The server checks it too, so hiding a button is never what protects an action ----------
const DEMO_PASSWORD = "demo-bills";          // public on purpose: these accounts only exist for the demo
let signedIn;
function showPerson(name) {
  $("me").textContent = name ?? ""; $("me").hidden = !name; $("sign").textContent = name ? "Sign out" : "Sign in";
}
function askToSignIn() {
  $("sign-in-form").reset(); $("sign-in-problem").hidden = true; $("sign-in").showModal();
  return new Promise(done => { signedIn = false; $("sign-in").onclose = () => done(signedIn); });
}
$("sign-in-form").onsubmit = async event => {
  event.preventDefault();
  const buttons = $("sign-in").querySelectorAll("button"); buttons.forEach(button => button.disabled = true);
  try {
    showPerson((await call("/api/sign-in", send("POST", { username: $("username").value, password: $("password").value }))).name);
    signedIn = true; $("sign-in").close();
  } catch (error) { $("sign-in-problem").textContent = error.message; $("sign-in-problem").hidden = false; }
  buttons.forEach(button => button.disabled = false);
};
for (const button of $("demo-people").querySelectorAll("button")) button.onclick = () => {
  $("username").value = button.dataset.username; $("password").value = DEMO_PASSWORD; $("sign-in-form").requestSubmit();
};
$("sign-in-close").onclick = () => $("sign-in").close();
$("sign").onclick = async () => {
  if ($("me").hidden) return askToSignIn();
  try { showPerson((await call("/api/sign-out", { method: "POST" })).name); } catch { /* still signed in, and the name still shows */ }
};
async function callAsPerson(url, options) {
  try { return await call(url, options); }
  catch (error) {
    if (error.status !== 401) throw error;
    const was = running;
    showPerson(null); busy(false);
    if (!await askToSignIn()) throw error;
    busy(was);
    return call(url, options);
  }
}

// ---------- the 8 steps ----------
STEPS.forEach(([name, who], i) => {
  const line = make("li", "", "wait");
  line.append(make("span", i + 1, "dot"), make("b", name), make("span", who, who === "AI" ? "who ai" : "who"), make("span", "", "words"));
  $("steps").append(line);
});
function step(n, state, words) {
  const line = $("steps").children[n - 1], mark = { ok: "check", note: "alert", problem: "alert", skipped: "skip" }[state];
  line.className = state;
  line.querySelector(".dot").replaceChildren(mark ? icon(mark) : String(n));
  line.querySelector(".words").textContent = words;
}
function clearFrom(n) {
  for (let i = 8; i >= n; i--) step(i, "wait", "");
  $("retry").hidden = $("review").hidden = true;
  for (const tab of $("tabs").children) tab.hidden = tab.dataset.panel !== "run";
  showPanel("run");
}

// ---------- the decision, and the tabs under it ----------
function decision(status, sentence, look, others = [], toPass = "") {
  const box = $("decision"), list = box.querySelector("ul");
  box.className = "decision " + look;
  box.querySelector(".pill").textContent = status;
  box.querySelector(".reason").textContent = sentence;
  $("to-pass").textContent = toPass; $("to-pass").hidden = !toPass;
  list.replaceChildren(...others.map(words => make("li", words))); list.hidden = !others.length;
}
function showFacts(reading) {
  const facts = [["Vendor", reading?.vendor_name], ["Invoice number", reading?.invoice_number], ["Order number", reading?.po_number],
    ["Total with tax", money(reading?.total)]];
  $("facts").replaceChildren(...facts.map(([name, value]) => {
    const cell = make("div"); cell.append(make("dt", name), make("dd", value ?? (reading ? "Not on it" : "Reading"), value ? "" : "empty")); return cell;
  }));
}
function showPanel(name) {
  for (const tab of $("tabs").children) {
    tab.setAttribute("aria-selected", tab.dataset.panel === name);
    $(tab.dataset.panel).hidden = tab.dataset.panel !== name;
  }
}
for (const tab of $("tabs").children) tab.onclick = () => showPanel(tab.dataset.panel);

function goHome(problem = "") {
  current = null;
  $("case").hidden = true; $("home").hidden = false; $("pdf").removeAttribute("src");
  $("home-error").textContent = problem; $("home-error").hidden = !problem;
}

// ---------- the evidence ----------
function part(look, share) { const el = make("i", "", look); if (share !== undefined) el.style.flex = `${share} 1 0`; return el; }
function legend(entries) {
  const box = make("div", "", "legend");
  box.append(...entries.map(([look, words]) => { const line = make("span"); line.append(part(look), words); return line; }));
  return box;
}
function balanceBar(b, small) {
  const box = make("div", "", "balance"), bar = make("div", "", "bar-chart"), left = Math.max(b.ordered - b.billed, 0);
  const within = Math.min(b.this_bill, left), over = b.this_bill - within, scale = Math.max(b.ordered, b.billed + b.this_bill);
  const entries = [];
  if (b.billed) { bar.append(part("billed", b.billed)); entries.push(["billed", `${money(b.billed)} already billed`]); }
  if (within) { bar.append(part("within", within)); entries.push(["within", `${money(within)} from this invoice`]); }
  if (over) { bar.append(part(small ? "over small" : "over", over)); entries.push([small ? "over small" : "over", `${money(over)} over the order`]); }
  if (scale > b.billed + b.this_bill) bar.append(part("", scale - b.billed - b.this_bill));
  const limit = make("div", "", "limit"); limit.style.left = `calc(${100 * b.ordered / scale}% - 1px)`;
  limit.append(make("span", `${b.po_number} is for ${money(b.ordered)}`)); bar.append(limit);
  box.append(bar, legend(entries));
  return box;
}
function showTable({ title, columns, rows }) {
  const table = make("table", "", "sheet-table"), head = make("thead"), top = head.insertRow(), body = make("tbody");
  top.append(...["", ...columns].map(words => make("th", words)));
  for (const { label, cells } of rows) {
    const line = body.insertRow();
    line.append(make("th", label), ...cells.map(c => make("td", (label.endsWith("date") ? day(c.text) : c.text) ?? "Not on the invoice", c.state)));
  }
  table.append(head, body);
  return [make("h2", title), table];
}
function showEvidence({ reading, result, review }) {
  const box = $("tables");
  box.replaceChildren(...result.tables.flatMap(showTable));
  if (!result.tables.length) box.append(make("h2", "Compared with the order"), make("p", "There is no order to compare this with."));
  else if (box.querySelector("td.bad, td.note")) box.append(make("p", "Red does not match. Yellow needs a look, or is within the allowance.", "key"));
  if (result.balance) box.querySelector("h2:last-of-type").after(balanceBar(result.balance, !result.rows.includes("over what is left")));

  const more = make("details"), read = make("table", "", "sheet-table");
  const facts = [["Vendor", reading.vendor_name], ["Invoice number", reading.invoice_number], ["Invoice date", day(reading.invoice_date)],
    ["Order number", reading.po_number], ...reading.items.map((item, i) => ["Item " + (i + 1),
      `${item.description ?? "?"}: ${item.quantity?.toLocaleString("en-IN") ?? "?"} × ${money(item.unit_price) ?? "?"} = ${money(item.amount) ?? "?"}`]),
    ["Payment due", reading.due_date ? day(reading.due_date) : reading.payment_days != null ? `Within ${reading.payment_days} days` : null],
    ["Before tax", money(reading.amount_before_tax)], ["Tax", money(reading.tax)], ["Total", money(reading.total)]];
  for (const [name, value] of facts) read.insertRow().append(make("th", name), make("td", value ?? "Not on the invoice", value ? "" : "note"));
  more.append(make("summary", "Everything the AI read"), read);
  box.append(more);

  const email = review?.email ?? result.email;
  $("email-to").textContent = email.to || "The person who sent the file";
  $("email-subject").textContent = email.subject;
  $("email-body").value = email.body;
  for (const tab of $("tabs").children) tab.hidden = false;
}
function openCase(invoice) {
  current = invoice;
  const url = `/api/invoices/${invoice.id}/pdf`;
  $("pdf").src = url + "#toolbar=0&navpanes=0&view=FitH"; $("full").href = url;
  $("home").hidden = true; $("case").hidden = false;
  $("case-number").textContent = invoice.case_number; showFacts(invoice.reading);
  clearFrom(1);
  step(1, "ok", `Saved as ${invoice.case_number}`);
}
function showResult(invoice) {
  const { result, review } = invoice;
  if (review) {
    const when = new Date(review.at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
    const order = review.decision === "Approved" && review.po_number ? ` for ${review.po_number}` : "";
    decision(`${review.decision} by ${review.by ?? "a person"}`, `Decided${order} on ${when}.`, LOOK[review.decision],
      ["The rules had put it on hold: " + result.reason, ...result.others]);
  } else decision(result.decision, result.reason, LOOK[result.decision], result.others.map(words => "Also: " + words), result.to_pass);
  showReview(invoice); showEvidence(invoice);
}
function showReview({ id, result, review }) {
  $("review").hidden = result.decision !== "On hold" || Boolean(review);
  const known = result.record?.po_number;
  $("review-note").textContent = "Final, and saved with your name and the time.";
  const approvals = known ? [["Approve", known]]
    : result.orders.length ? result.orders.map(po => [`Approve for ${po}`, po]) : [["Approve without an order", null]];
  $("choices").replaceChildren(...[...approvals.map(([label, po]) => [label, "Approved", po]), ["Reject", "Rejected", null]]
    .map(([label, decision, po_number]) => {
      const button = make("button", label, decision === "Approved" ? "yes" : "no");
      button.onclick = async () => {
        busy(true);
        try { showResult(await callAsPerson(`/api/invoices/${id}/review`, send("POST", { decision, po_number }))); refresh(); }
        catch (error) { $("review-note").textContent = "Not saved. " + error.message; }
        busy(false);
      };
      return button;
    }));
}
function readStep(reading) {
  showFacts(reading);
  step(2, reading.is_invoice ? "ok" : "problem", reading.is_invoice ? "Details copied from the page" : "This is not an invoice");
}

// ---------- the live run ----------
async function read() {
  busy(true); clearFrom(2); step(1, "ok", `Saved as ${current.case_number}`);
  decision("Checking", "AI is reading the invoice", "busy");
  $("sheet").classList.add("reading");
  let at = 2;
  try {
    step(2, "busy", "Reading the page");
    readStep((await call(`/api/invoices/${current.id}/read`, { method: "POST" })).reading);
    $("sheet").classList.remove("reading");
    at = 3;
    $("decision").querySelector(".reason").textContent = "Fixed rules are checking it";
    const invoice = await call(`/api/invoices/${current.id}/check`, { method: "POST" });
    for (const found of invoice.result.steps) {
      at = found.number;
      step(at, "busy", "Checking"); await pause(450);
      step(at, found.state, found.text);
    }
    showResult(invoice); refresh();
  } catch (error) {
    step(at, "problem", error.message);
    decision("Not finished", "This invoice has not been decided", "problem", [error.message]);
    $("retry").hidden = false;
  }
  $("sheet").classList.remove("reading");
  busy(false);
}
async function start(url, options) {
  busy(true); location.hash = "check"; scrollTo(0, 0);
  try { openCase(await call(url, { method: "POST", ...options })); }
  catch (error) { goHome(error.message); busy(false); return; }
  await read();
}
function upload(file) { if (file && !running) start("/api/invoices?file_name=" + encodeURIComponent(file.name), { body: file }); }

$("file").onchange = event => { upload(event.target.files[0]); event.target.value = ""; };
$("another").onclick = event => { event.preventDefault(); if (!running) goHome(); };
$("tab-check").onclick = () => { if (location.hash !== "#dashboard" && !running) goHome(); };
addEventListener("dragover", event => { event.preventDefault(); document.body.classList.add("dragging"); });
addEventListener("dragleave", event => { if (!event.relatedTarget) document.body.classList.remove("dragging"); });
addEventListener("drop", event => { event.preventDefault(); document.body.classList.remove("dragging"); upload(event.dataTransfer.files[0]); });
$("retry").onclick = read;
$("copy").onclick = async () => {
  const label = $("copy").querySelector("span");
  const words = `To: ${$("email-to").textContent}\nSubject: ${$("email-subject").textContent}\n\n${$("email-body").value}`;
  try { await navigator.clipboard.writeText(words); label.textContent = "Copied"; }
  catch { label.textContent = "Could not copy. Select the text instead."; }
  await pause(1800); label.textContent = "Copy email";
};

// ---------- the orders the bills are compared with ----------
async function showOrders() {
  let orders;
  try { orders = await call("/api/orders"); }
  catch (error) { $("orders-note").textContent = error.message; return; }
  $("order-list").replaceChildren(...orders.map(order => {
    const line = make("tr"), bills = make("td");
    bills.append(...order.bills.map(bill => {
      const open = make("button", bill.case_number); open.onclick = () => openPast(bill.id); return open;
    }));
    if (!order.bills.length) bills.textContent = "None yet";
    const number = make("td", order.po_number);
    if (order.added_by) number.append(make("small", `Added by ${order.added_by}`));
    line.append(number, make("td", order.vendor_name), make("td", order.item),
      ...[order.quantity.toLocaleString("en-IN"), money(order.unit_price), money(order.amount), money(order.billed), money(order.left)].map(text => make("td", text, "num")), bills);
    return line;
  }));
}

$("new-order").onclick = async () => {
  if ($("me").hidden && !await askToSignIn()) return;
  $("order-form").reset(); $("order-problem").hidden = true; showOrderTotal(); $("order-box").showModal();
  try { $("order-vendor").replaceChildren(...(await call("/api/vendors")).map(name => make("option", name))); }
  catch (error) { showOrderProblem(error.message); }
};
function showOrderProblem(words) { $("order-problem").textContent = words; $("order-problem").hidden = false; }
function showOrderTotal() {
  const total = $("order-quantity").value * $("order-price").value;
  $("order-total").textContent = "Order value: " + (total ? money(Math.round(total * 100) / 100) : "fill in quantity and price");
}
$("order-form").oninput = showOrderTotal;
$("order-close").onclick = () => $("order-box").close();
$("order-form").onsubmit = async event => {
  event.preventDefault();
  const save = $("order-form").querySelector(".yes"); save.disabled = true;
  try {
    await callAsPerson("/api/orders", send("POST", { po_number: $("order-number").value, vendor_name: $("order-vendor").value,
      item: $("order-item").value, quantity: $("order-quantity").value, unit_price: $("order-price").value }));
    $("order-box").close(); await showOrders();
  } catch (error) { showOrderProblem(error.message); }
  save.disabled = false;
};

// ---------- the dashboard ----------
function dueWords({ due, days_left: left }) {
  if (!due) return "No due date on the bill";
  const days = n => `${n} ${n === 1 ? "day" : "days"}`;
  return left < 0 ? `Late by ${days(-left)}. It was due ${day(due)}` : `Due ${day(due)}, ` + (left ? `${days(left)} left` : "today");
}
const paidDay = time => new Date(time).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
const waiting = run => run.decision === "On hold" && !run.review;
async function refresh() {
  let d;
  try { d = await call("/api/dashboard"); }
  catch (error) { $("dashboard-note").textContent = error.message; return; }
  $("waiting").textContent = d.held; $("waiting").hidden = !d.held;
  $("waiting").title = `${d.held} waiting for a person`;
  $("dashboard-note").textContent = d.bills ? "Test data, counted since the last reset." : "No invoices checked yet. Run a sample first, and the results show up here.";
  $("summary").hidden = $("runs-panel").hidden = $("track-panel").hidden = !d.bills; $("queue").hidden = !d.held; $("unpaid").hidden = !d.unpaid.length;

  const figure = (label, value, detail) => {
    const box = make("div"); box.append(make("span", label), make("strong", value), make("p", detail)); return box;
  };
  const bills = n => `${n} ${n === 1 ? "bill" : "bills"}`;
  $("numbers").replaceChildren(
    figure("Held for review", money(d.held_amount), `${bills(d.held)} waiting, before tax`),
    figure("Duplicates caught", d.duplicates_held + d.duplicates_rejected, `${d.duplicates_held} likely, ${d.duplicates_rejected} exact`),
    figure("Needed no person", (d.no_person_percent ?? 0) + "%", `${d.approved} of ${bills(d.bills)} approved by the rules`));
  $("queue-count").textContent = bills(d.held); $("runs-count").textContent = bills(d.bills);
  const groups = [["c-paid", "Paid"], ["c-ok", "To be paid"], ["c-hold", "On hold"], ["c-back", "Sent back"], ["c-problem", "Rejected"]]
    .map(([look, status]) => [look, status.toLowerCase(), d.runs.filter(run => run.status === status).length]).filter(([, , n]) => n);
  const bar = make("div", "", "bar-chart"); bar.append(...groups.map(([look, , n]) => part(look, n)));
  $("outcomes").replaceChildren(bar, legend(groups.map(([look, words, n]) => [look, `${n} ${words}`])));

  $("queue-list").replaceChildren(...d.runs.filter(waiting).map(run => {
    const line = make("li"), words = make("div"), open = make("button", "Review");
    open.setAttribute("aria-label", `Review ${run.case_number}`); open.onclick = () => openPast(run.id);
    words.append(make("b", [run.vendor_name, run.invoice_number].filter(Boolean).join(", ")), make("p", run.reason));
    line.append(make("strong", money(run.amount) ?? "No amount"), words, open);
    return line;
  }));
  $("unpaid-count").textContent = `${bills(d.unpaid.length)}, ${money(d.unpaid.reduce((sum, bill) => sum + bill.total, 0))} with tax`;
  $("unpaid-list").replaceChildren(...d.unpaid.map(bill => {
    const line = make("li"), words = make("div"), paid = make("button", "Mark as paid"), late = bill.days_left !== null && bill.days_left < 0;
    paid.setAttribute("aria-label", `Mark ${bill.case_number} as paid`);
    paid.onclick = async () => {
      paid.disabled = true;
      try { await callAsPerson(`/api/invoices/${bill.id}/paid`, { method: "POST" }); await refresh(); }
      catch (error) { words.querySelector("p").textContent = "Not saved. " + error.message; paid.disabled = false; }
    };
    words.append(make("b", [bill.vendor_name, bill.invoice_number].filter(Boolean).join(", ")), make("p", dueWords(bill), late ? "late" : ""));
    line.append(make("strong", money(bill.total) ?? "No amount"), words, paid);
    return line;
  }));
  const late = new Set(d.unpaid.filter(bill => bill.days_left !== null && bill.days_left < 0).map(bill => bill.id));
  const payment = run => run.status === "Paid" ? ["Paid " + paidDay(run.paid_at), "chip ok"] : late.has(run.id) ? ["Late", "chip problem"]
    : run.status === "To be paid" ? ["Not paid yet"] : run.status === "On hold" ? ["Paused"] : ["None due"];
  showTrack(d.track);
  $("runs").replaceChildren(...d.runs.map(run => {
    const line = make("tr"), first = make("td"), decision = make("td"), pay = make("td"), open = make("button", run.case_number);
    open.onclick = () => openPast(run.id); first.append(open);
    decision.append(make("span", run.review ? `${run.review} by ${run.review_by ?? "a person"}` : run.decision, "chip " + LOOK[run.review ?? run.decision]));
    pay.append(make("span", ...payment(run)));
    line.append(first, make("td", run.vendor_name ?? "Unknown"), make("td", run.invoice_number ?? "None"),
      make("td", money(run.amount) ?? "None", "num"), decision, pay, make("td", run.reason));
    return line;
  }));
}
function showTrack(events) {
  $("track").replaceChildren(...events.map(event => {
    const line = make("tr"), first = make("td"), what = make("td"), open = make("button", event.case_number);
    open.onclick = () => openPast(event.id); first.append(open);
    const look = event.what === "Marked as paid" ? "ok" : LOOK[event.what] ?? "ok";
    what.append(make("span", event.what, "chip " + look));
    const when = new Date(event.at).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
    line.append(first, make("td", when), what, make("td", event.by), make("td", [event.vendor_name, event.invoice_number].filter(Boolean).join(", ")));
    return line;
  }));
}
async function openPast(id) {
  if (running) return;
  const invoice = await call("/api/invoices/" + id);
  openCase(invoice); readStep(invoice.reading);
  for (const found of invoice.result.steps) step(found.number, found.state, found.text);
  showResult(invoice);
  location.hash = "check"; scrollTo(0, 0);
}
const TABS = ["check", "orders", "dashboard"];
function showTab() {
  const tab = TABS.find(name => location.hash === "#" + name) ?? "check";
  for (const name of TABS) {
    $(name).hidden = name !== tab;
    if (name === tab) $("tab-" + name).setAttribute("aria-current", "page"); else $("tab-" + name).removeAttribute("aria-current");
  }
  if (tab === "dashboard") refresh();
  if (tab === "orders") showOrders();
}
addEventListener("hashchange", () => { showTab(); scrollTo(0, 0); });

// ---------- samples, the allowance setting and reset ----------
async function showSamples() {
  for (const [name, { case: number, title, vendor }] of Object.entries(await call("/api/samples"))) {
    const button = make("button"), words = make("span", title);
    words.append(make("small", vendor)); button.append(make("b", number), words);
    button.onclick = () => start("/api/samples/" + name);
    $("samples").append(button);
  }
}
async function showLimit() { $("limit").value = (await call("/api/tolerance")).percent; }
$("limit-form").onsubmit = async event => {
  event.preventDefault();
  try {
    await callAsPerson("/api/tolerance", send("PUT", { percent: $("limit").value }));
    $("limit-note").textContent = `Saved. The next bill uses ${$("limit").value}%.`;
  } catch (error) { $("limit-note").textContent = "Not saved. " + error.message; }
};
$("reset").onclick = async () => {
  const label = $("reset").querySelector("span");
  busy(true);
  try {
    await call("/api/reset", { method: "POST" });
    goHome(); $("limit-note").textContent = "Above this, a person decides.";
    await Promise.all([showLimit(), refresh(), showOrders()]);
    label.textContent = "Demo is reset"; await pause(900); $("settings").open = false;
  } catch { label.textContent = "Reset failed"; await pause(2500); }
  label.textContent = "Reset demo"; busy(false);
};
addEventListener("click", event => { if (!$("settings").contains(event.target) && !$("sign-in").contains(event.target)) $("settings").open = false; });
clearFrom(1); showTab(); showSamples(); showLimit(); refresh();
call("/api/me").then(({ name }) => showPerson(name)).catch(() => {});
