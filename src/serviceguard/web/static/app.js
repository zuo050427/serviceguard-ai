// 浏览器端只负责调用 JSON API 和渲染页面，不在前端重复业务安全规则。
const state = {
  currentRunId: null,
  conversationId: null,
  customerId: null,
  accessToken: null,
  reviewerToken: null
};
const titles = { workbench: "协作工作台", tickets: "售后工单", approvals: "人工审批", runs: "运行轨迹" };

function node(tag, className, text) {
  // 统一用 textContent 写入服务器数据，避免把不可信内容当 HTML 执行。
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}

function formatTime(value) {
  // 把 API 返回的 ISO 时间按中文本地格式展示，空时间统一显示破折号。
  return value ? new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short" }).format(new Date(value)) : "—";
}

function label(value) {
  // 后端保留稳定英文枚举，前端在这里集中翻译成人类可读中文。
  const labels = {
    rules: "规则基线", single_agent: "单 Agent", adaptive_multi_agent: "自适应多 Agent", smart_hybrid: "智能混合",
    low: "低", medium: "中", high: "高", faq: "知识问答", order_status: "订单查询",
    troubleshoot: "故障排查", refund: "退款", replacement: "换货", knowledge: "知识专员",
    order: "订单专员", support: "技术专员", policy: "政策专员", completed: "已完成",
    blocked: "已拦截", waiting_approval: "等待审批", needs_confirmation: "需要确认", needs_clarification: "需要补充信息", succeeded: "成功",
    failed: "失败", running: "运行中", pending: "待审批", approved: "已批准", rejected: "已拒绝",
    triaged: "已分诊", in_progress: "处理中", new: "新建"
  };
  return labels[value] || value || "—";
}

async function api(path, options = {}) {
  // fetch 的统一包装：自动发送 JSON，并把非 2xx 响应转换成 Error。
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (state.accessToken && !headers.Authorization) {
    headers.Authorization = `Bearer ${state.accessToken}`;
  }
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let detail = `请求失败 (${response.status})`;
    try { detail = (await response.json()).detail || detail; } catch (_) { /* use fallback */ }
    if (response.status === 401 && path !== "/api/reviewer-session" && !options.headers?.Authorization) {
      state.accessToken = null;
    }
    throw new Error(detail);
  }
  if (response.status === 204) return null;
  return response.json();
}

async function ensureSession(customerId, accessCode) {
  // 顾客改变或令牌不存在时重新验证；令牌只保存在当前页面内存中。
  if (state.accessToken && state.customerId === customerId) return;
  const session = await api("/api/session", {
    method: "POST",
    body: JSON.stringify({ customer_id: customerId, access_code: accessCode })
  });
  state.accessToken = session.access_token;
  if (state.customerId !== customerId) state.conversationId = null;
  state.customerId = customerId;
}

async function ensureReviewerSession() {
  // 顾客令牌和审核令牌角色分离，顾客不能直接批准高风险动作。
  if (state.reviewerToken) return true;
  const accessCode = window.prompt("请输入人工审核访问码（本地默认 serviceguard-reviewer）");
  if (!accessCode) return false;
  const session = await api("/api/reviewer-session", {
    method: "POST",
    body: JSON.stringify({ access_code: accessCode })
  });
  state.reviewerToken = session.access_token;
  return true;
}

function showToast(message) {
  // 右下角短暂提示成功或错误，不打断当前页面操作。
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.add("show");
  window.setTimeout(() => toast.classList.remove("show"), 2800);
}

async function loadDashboard() {
  // 并行刷新时调用该函数，填充顶部四张统计卡片。
  const data = await api("/api/dashboard");
  document.getElementById("metricCustomers").textContent = data.customers;
  document.getElementById("metricTickets").textContent = data.tickets;
  document.getElementById("metricApprovals").textContent = data.pending_approvals;
  document.getElementById("metricRuns").textContent = data.runs;
  document.getElementById("approvalBadge").textContent = data.pending_approvals;
}

async function loadCustomers() {
  // 顾客列表用于本地演示身份选择；数据本身均为虚构数据。
  const items = await api("/api/customers");
  const select = document.getElementById("customerSelect");
  select.replaceChildren(...items.map(item => {
    const option = node("option", "", `${item.name} · ${item.id}`);
    option.value = item.id;
    return option;
  }));
}

async function loadTickets() {
  // 根据当前筛选条件获取工单，并安全地创建表格 DOM。
  const status = document.getElementById("ticketStatusFilter").value;
  const items = await api(`/api/tickets${status ? `?status=${encodeURIComponent(status)}` : ""}`);
  const body = document.getElementById("ticketTable");
  body.replaceChildren(...items.map(item => {
    const row = node("tr");
    const ticket = node("td"); ticket.append(node("strong", "", item.subject), node("small", "", item.id));
    const customer = node("td"); customer.append(node("strong", "", item.customer_id), node("small", "", item.order_id || "无关联订单"));
    const intent = node("td"); intent.append(node("span", "tag", label(item.intent)));
    const risk = node("td"); risk.append(node("span", `tag ${item.risk}`, label(item.risk)));
    const statusCell = node("td"); statusCell.append(node("span", `tag ${item.status}`, label(item.status)));
    row.append(ticket, customer, intent, risk, statusCell, node("td", "", formatTime(item.updated_at)));
    return row;
  }));
}

async function decideApproval(id, approved) {
  // 先验证独立审核角色，再收集理由；顾客会话令牌不能代替审核令牌。
  try {
    if (!await ensureReviewerSession()) return;
    const reason = window.prompt(approved ? "请输入批准理由（仍需后续人工执行）" : "请输入拒绝理由");
    if (!reason || reason.trim().length < 2) return;
    await api(`/api/approvals/${id}/decision`, {
      method: "POST",
      headers: { Authorization: `Bearer ${state.reviewerToken}` },
      body: JSON.stringify({ approved, review_reason: reason.trim() })
    });
    showToast(approved ? "审批已批准并写入审计日志" : "审批已拒绝并写入审计日志");
    await refreshAll();
  } catch (error) {
    state.reviewerToken = null;
    showToast(error.message);
  }
}

async function loadApprovals() {
  // 只加载待审批项，并为每项绑定明确的批准/拒绝事件。
  const items = await api("/api/approvals?status=pending");
  const list = document.getElementById("approvalList");
  if (!items.length) {
    list.replaceChildren(node("div", "empty-card", "当前没有待处理审批。运行一条已确认的退款或换货请求后，这里会出现审批卡片。"));
    return;
  }
  list.replaceChildren(...items.map(item => {
    const card = node("article", "approval-card");
    const top = node("div", "card-top");
    const title = node("div"); title.append(node("p", "section-index", item.id), node("h3", "", `${label(item.action_type)}申请`));
    top.append(title, node("span", "tag pending", "等待人工"));
    const meta = node("div", "approval-meta");
    const ticket = node("div"); ticket.append(node("small", "", "关联工单"), node("strong", "", item.ticket_id));
    const created = node("div"); created.append(node("small", "", "申请时间"), node("strong", "", formatTime(item.created_at)));
    meta.append(ticket, created);
    const actions = node("div", "approval-actions");
    const reject = node("button", "reject", "拒绝"); reject.type = "button"; reject.addEventListener("click", () => decideApproval(item.id, false));
    const approve = node("button", "approve", "批准进入后续人工执行"); approve.type = "button"; approve.addEventListener("click", () => decideApproval(item.id, true));
    actions.append(reject, approve); card.append(top, node("p", "", item.request_reason), meta, actions); return card;
  }));
}

async function loadRuns() {
  // 加载最近运行摘要；鼠标点击或键盘 Enter 都能打开详情。
  const items = await api("/api/runs");
  const body = document.getElementById("runTable");
  body.replaceChildren(...items.map(item => {
    const row = node("tr"); row.tabIndex = 0; row.setAttribute("role", "button");
    const id = node("td"); id.append(node("strong", "", item.id.slice(0, 8)), node("small", "", item.ticket_id || "未关联工单"));
    const mode = node("td"); mode.append(node("strong", "", label(item.mode)), node("small", "", item.model));
    const status = node("td"); status.append(node("span", `tag ${item.status}`, label(item.status)));
    row.append(id, mode, status, node("td", "", `${item.input_tokens} / ${item.output_tokens}`), node("td", "", `${item.latency_ms} ms`), node("td", "", formatTime(item.created_at)));
    row.addEventListener("click", () => openRun(item.id));
    row.addEventListener("keydown", event => { if (event.key === "Enter") openRun(item.id); });
    return row;
  }));
}

async function openRun(runId) {
  // 运行详情显示工具参数、结果、错误和证据，用于审计与学习。
  if (!runId) return;
  const item = await api(`/api/runs/${runId}`);
  const content = document.getElementById("runDialogContent");
  const grid = node("div", "detail-grid");
  [["运行 ID", item.id], ["模式", label(item.mode)], ["模型", item.model], ["状态", label(item.status)], ["输入 Token", item.input_tokens], ["输出 Token", item.output_tokens], ["总延迟", `${item.latency_ms} ms`], ["关联工单", item.ticket_id || "无"]].forEach(([key, value]) => {
    const box = node("div"); box.append(node("small", "", key), node("strong", "", String(value))); grid.append(box);
  });
  const tools = item.tool_calls.map(call => {
    const card = node("article", "tool-card"); const header = node("header");
    header.append(node("strong", "", `${call.sequence_no}. ${call.tool_name}`), node("span", `tag ${call.status}`, label(call.status)));
    card.append(header, node("pre", "", JSON.stringify({ arguments: call.arguments, result: call.result, error: call.error }, null, 2))); return card;
  });
  const evidence = node("div", "evidence-list"); item.evidence.forEach(entry => {
    const card = node("div", "evidence-item"); card.append(node("strong", "", `${entry.source_type} · ${entry.source_id}`), node("p", "", entry.excerpt)); evidence.append(card);
  });
  content.replaceChildren(grid, node("h3", "", `工具调用 · ${item.tool_calls.length}`), ...tools, node("h3", "", `证据 · ${item.evidence.length}`), evidence);
  document.getElementById("runDialog").showModal();
}

function renderAgentResult(data) {
  // 把一次 Agent 响应拆分为路由、决策、回答、轨迹和证据五部分。
  state.currentRunId = data.run_id;
  state.conversationId = data.conversation_id;
  document.getElementById("emptyResult").classList.add("hidden");
  document.getElementById("resultContent").classList.remove("hidden");
  const status = document.getElementById("resultStatus"); status.className = `status-pill ${data.status}`; status.textContent = label(data.status);
  const routing = document.getElementById("resultRouting");
  routing.classList.toggle("hidden", data.mode !== "smart_hybrid");
  document.getElementById("resultSelectedMode").textContent = label(data.selected_mode);
  document.getElementById("resultRoutingReason").textContent = data.routing_reason;
  document.getElementById("resultRoutingMetrics").textContent = `模型节点 ${data.model_calls} · API 请求 ${data.api_calls} · 预计节省 ${data.estimated_model_calls_saved} 次调用`;
  const contextParts = [
    `会话 ${data.conversation_id.slice(0, 8)}`,
    `长期偏好 ${data.memory_count}`,
    data.query_rewritten ? "已结合历史改写检索问题" : "使用原始问题"
  ];
  if (data.missing_fields.length) contextParts.push(`待补充：${data.missing_fields.join("、")}`);
  document.getElementById("resultContext").textContent = contextParts.join(" · ");
  document.getElementById("resultIntent").textContent = label(data.intent);
  document.getElementById("resultRisk").textContent = label(data.risk);
  document.getElementById("resultSpecialist").textContent = label(data.specialist);
  document.getElementById("resultAnswer").textContent = data.answer;
  document.getElementById("traceList").replaceChildren(...data.trace.map(item => {
    const row = node("li", "", `${item.actor} · ${item.action}`); row.append(node("small", "", item.detail)); return row;
  }));
  document.getElementById("evidenceList").replaceChildren(...data.evidence.map(item => {
    const card = node("div", "evidence-item"); card.append(node("strong", "", `${item.source_type} · ${item.source_id}`), node("p", "", item.excerpt)); return card;
  }));
}

async function submitAgent(event) {
  // 先换取签名会话，再提交不包含 customer_id 的业务请求。
  event.preventDefault();
  const values = new FormData(event.currentTarget);
  const payload = {
    mode: values.get("mode"), message: values.get("message"),
    customer_confirmed: values.has("customer_confirmed"),
    order_id: values.get("order_id") || null, ticket_id: values.get("ticket_id") || null
  };
  const button = document.getElementById("agentSubmit"); button.disabled = true; button.firstChild.textContent = "处理中 ";
  // 请求期间禁用按钮，防止用户重复提交产生两次 Agent 运行。
  try {
    await ensureSession(values.get("customer_id"), values.get("access_code"));
    payload.conversation_id = state.conversationId;
    const result = await api("/api/agent/respond", { method: "POST", body: JSON.stringify(payload) });
    renderAgentResult(result); await refreshAll(); showToast("Agent 运行完成，轨迹已保存");
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; button.firstChild.textContent = "开始处理 "; }
}

function startNewConversation() {
  // 保留当前已验证身份，只清空会话和当前运行展示。
  state.conversationId = null;
  state.currentRunId = null;
  document.getElementById("resultContent").classList.add("hidden");
  document.getElementById("emptyResult").classList.remove("hidden");
  document.getElementById("resultStatus").className = "status-pill neutral";
  document.getElementById("resultStatus").textContent = "等待请求";
  showToast("已开始新会话，长期偏好仍会保留");
}

async function refreshAll() {
  // 四组互不依赖的数据并行加载，缩短刷新等待时间。
  try { await Promise.all([loadDashboard(), loadTickets(), loadApprovals(), loadRuns()]); }
  catch (error) { showToast(error.message); }
}

// 以下是页面启动时的一次性事件绑定和首屏数据加载。
document.querySelectorAll(".nav-item").forEach(button => button.addEventListener("click", () => {
  document.querySelectorAll(".nav-item").forEach(item => item.classList.toggle("active", item === button));
  document.querySelectorAll(".view").forEach(view => view.classList.toggle("active", view.id === `view-${button.dataset.view}`));
  document.getElementById("pageTitle").textContent = titles[button.dataset.view];
}));
document.getElementById("modeSelect").value = window.SERVICEGUARD.defaultMode;
function updateCostNotice(mode) {
  // 根据当前模式和 LLM 总开关，提前提示是否可能消耗 API 额度。
  let message;
  if (mode === "rules") message = "规则模式不会产生模型费用。";
  else if (!window.SERVICEGUARD.llmEnabled) message = "模型未启用，将使用离线启发式网关。";
  else if (mode === "smart_hybrid") message = "智能混合会优先走单 Agent，仅高风险动作增加政策审查。";
  else message = "此模式将调用 DeepSeek，可能产生少量费用。";
  document.getElementById("costNotice").textContent = message;
}
document.getElementById("modeSelect").addEventListener("change", event => updateCostNotice(event.target.value));
updateCostNotice(document.getElementById("modeSelect").value);
document.getElementById("agentForm").addEventListener("submit", submitAgent);
document.getElementById("newConversationButton").addEventListener("click", startNewConversation);
document.getElementById("ticketStatusFilter").addEventListener("change", loadTickets);
document.getElementById("refreshButton").addEventListener("click", refreshAll);
document.getElementById("openCurrentRun").addEventListener("click", () => openRun(state.currentRunId));
document.getElementById("closeDialog").addEventListener("click", () => document.getElementById("runDialog").close());
Promise.all([loadCustomers(), refreshAll()]).catch(error => showToast(error.message));
