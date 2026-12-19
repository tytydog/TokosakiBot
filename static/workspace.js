const pages = {
  home: ["首页", "home"],
  chat: ["对话", "message-circle"],
  plan: ["日历", "calendar-event"],
  goals: ["目标", "target"],
  memory: ["记忆中心", "brain"],
  profile: ["个人画像", "user-circle"],
  library: ["资料库", "folder"],
  reports: ["复盘", "chart-bar"],
  personality: ["人格", "sparkles"],
  settings: ["设置", "settings"],
};
let selectedDay,
  month,
  sessionId = "",
  running = null,
  viewId = "home";
const iso = (d) => d.toISOString().slice(0, 10);
function action(label, fn, icon) {
  const b = el("button", label);
  if (icon) {
    const i = el("i", "");
    i.className = "ti ti-" + icon;
    b.prepend(i);
  }
  b.onclick = () => run(fn);
  return b;
}
let startupBusy = false;
async function updateStartup(toggle = false) {
  if (startupBusy) return;
  startupBusy = true;
  const control = $("startupSwitch");
  const status = $("startupState");
  control.disabled = true;
  status.textContent = toggle ? "正在保存…" : "正在读取启动项…";
  try {
    const body = toggle ? { enabled: control.getAttribute("aria-checked") !== "true" } : undefined;
    const data = await api("/api/startup", body);
    control.setAttribute("aria-checked", String(data.enabled));
    status.textContent = data.enabled ? "已开启 · 当前 Windows 用户" : "已关闭 · 手动启动";
    control.disabled = false;
  } catch (error) {
    status.textContent = error.message + " 请重新进入设置重试。";
  } finally {
    startupBusy = false;
  }
}

let balanceRequest = 0;
async function refreshBalance() {
  const id = ++balanceRequest;
  const output = $("balanceValue");
  $("refreshBalance").disabled = true;
  output.textContent = "正在查询…";
  try {
    const data = await api("/api/balance");
    if (id === balanceRequest) output.textContent = data.reply;
  } catch {
    if (id === balanceRequest) output.textContent = "无法连接本机服务，请稍后重试。";
  } finally {
    if (id === balanceRequest) $("refreshBalance").disabled = false;
  }
}

function tab(id, loaded = false) {
  viewId = id;
  const page = { profile: "memory", reports: "memory" }[id] || id;
  document.querySelectorAll(".page").forEach((n) => (n.hidden = n.id !== page));
  document
    .querySelectorAll("[data-tab]")
    .forEach((b) => b.classList.toggle("active", b.dataset.tab === id));
  $("crumb").textContent =
    pages[id][0] + (id === "chat" ? " · " + state.persona_name : "");
  $("shell").classList.remove("expanded");
  if (page === "memory") {
    $("view").value =
      { profile: "我的画像", reports: "复盘报告" }[id] || "全部记忆";
    $("memoryTitle").textContent = pages[id][0];
    $("view").hidden = id !== "memory";
    $("create").hidden = id === "reports";
    renderMemory();
  }
  if (id === "chat" || id === "home")
    $(id === "home" ? "homeCompose" : "dock").append($("composer"));
  if (id === "home") $("composer").hidden = false;
  if (id === "chat") $("composer").hidden = sessionId === "qq";
  if (id === "settings") {
    $("startupPanel").hidden = !state.windows_startup;
    if (state.windows_startup) updateStartup();
    refreshBalance();
    run(loadDiagnostics);
    $("preferences").hidden = false;
    for (const k of ["offline", "auto"]) $(k).checked = state[k];
    for (const k of ["blocked", "retention", "schedule_mode"])
      $(k).value = state[k];
  }
  if (id === "personality" && !loaded) run(loadPersonas);
  window.scrollTo(0, 0);
}
async function loadDiagnostics() {
  const data = await api("/api/diagnostics");
  const panel = $("traceList");
  panel.replaceChildren();
  if (!data.items.length) panel.append(el("p", "暂无诊断记录"));
  for (const row of data.items) {
    const details = el("details", "");
    details.append(el("summary", row.stamp.slice(5, 19).replace("T", " ") +
      " · " + row.channel + " · " + row.status + " · " + row.elapsed + " ms"));
    details.append(el("small", "追踪编号 " + row.trace));
    for (const s of row.stages)
      details.append(el("p", "+" + s.at + " ms　" + s.name + "　" + s.ms + " ms　" + s.detail));
    if (row.audit.length) details.append(el("p", "相关审计 " + row.audit.join("、")));
    panel.append(details);
  }
}
function openEditor(kind, day = "") {
  $("create").click();
  const form = $("entries").querySelector("form");
  form.elements.kind.value = kind;
  form.elements.kind.dispatchEvent(new Event("change"));
  form.elements.day.value = day;
  form.elements.title.focus();
}
function chooseDay(day) {
  selectedDay = day;
  month = new Date(day + "T00:00:00Z");
  month.setUTCDate(1);
  $("period").value = "selected";
  render();
  tab("plan");
}
function dayButton(d, week = false) {
  const stamp = iso(d),
    b = action(
      (week ? "一二三四五六日"[(d.getUTCDay() + 6) % 7] + "\n" : "") +
        d.getUTCDate(),
      () => chooseDay(stamp),
    );
  b.classList.toggle("active", stamp === (week ? state.today : selectedDay));
  b.title = stamp;
  if (
    state.records.some(
      (r) =>
        valid(r) &&
        r.day === stamp &&
        ["任务", "日程", "目标"].includes(r.kind),
    )
  )
    b.classList.add("marked");
  return b;
}
function calendar() {
  month ??= new Date(state.today.slice(0, 7) + "-01T00:00:00Z");
  selectedDay ??= state.today;
  $("month").textContent =
    month.getUTCFullYear() + " 年 " + (month.getUTCMonth() + 1) + " 月";
  $("grid").replaceChildren(
    ...[..."一二三四五六日"].map((v) => el("small", v)),
  );
  for (let i = 0; i < (month.getUTCDay() + 6) % 7; i++)
    $("grid").append(el("span", ""));
  const d = new Date(month);
  while (d.getUTCMonth() === month.getUTCMonth()) {
    $("grid").append(dayButton(d));
    d.setUTCDate(d.getUTCDate() + 1);
  }
  $("week").replaceChildren();
  const mon = new Date(state.today + "T00:00:00Z");
  mon.setUTCDate(mon.getUTCDate() - ((mon.getUTCDay() + 6) % 7));
  for (let i = 0; i < 7; i++) {
    $("week").append(dayButton(mon, true));
    mon.setUTCDate(mon.getUTCDate() + 1);
  }
}
function dashboard() {
  calendar();
  const hour = Number(
    new Date().toLocaleString("en-GB", {
      timeZone: "Asia/Shanghai",
      hour: "2-digit",
      hourCycle: "h23",
    }),
  );
  $("greeting").textContent =
    (hour < 6
      ? "夜深了"
      : hour < 12
        ? "早上好"
        : hour < 14
          ? "中午好"
          : hour < 18
            ? "下午好"
            : "晚上好") + "，今天有什么计划？";
  $("dateLabel").textContent = new Date(
    state.today + "T00:00:00Z",
  ).toLocaleDateString("zh-CN", {
    month: "long",
    day: "numeric",
    weekday: "long",
    timeZone: "UTC",
  });
  $("health").textContent =
    (state.connected ? state.usage.model : "本地检索") +
    " · " +
    { local: "本机", test: "模拟", production: "服务端" }[state.environment];
  const active = state.records.filter(valid),
    today = active.filter(
      (r) => r.day === state.today && ["任务", "日程"].includes(r.kind),
    );
  $("todayItems").replaceChildren();
  for (const r of today.sort((a, b) => a.title.localeCompare(b.title)))
    button($("todayItems"), r.title + " · " + r.state, () => detail(r.source));
  if (!today.length) $("todayItems").append(el("p", "今天还没有安排"));
  const goals = active.filter((r) => r.kind === "目标");
  for (const id of ["homeGoals", "goalList"]) {
    $(id).replaceChildren();
    for (const g of goals.slice(0, id === "homeGoals" ? 3 : undefined)) {
      const tags = g.tags.split(" ").filter(Boolean);
      const tasks = active.filter(
        (r) =>
          r.kind === "任务" && tags.some((t) => r.tags.split(" ").includes(t)),
      );
      const done = tasks.filter((r) => r.state === "已完成").length;
      const card = action(g.title + " · " + g.state, () => detail(g.source));
      card.className = "card";
      if (tasks.length) {
        const bar = el("progress", "");
        bar.value = done;
        bar.max = tasks.length;
        card.append(bar, el("small", done + " / " + tasks.length + " 项完成"));
      }
      $(id).append(card);
      if (id === "goalList")
        for (const t of tasks)
          button($(id), t.title + " · " + t.state, () => detail(t.source));
    }
    if (!goals.length)
      $(id).append(
        el("p", "还没有正在跟进的目标"),
        action("设定目标", () => openEditor("目标"), "plus"),
      );
  }
  const pending = state.counts?.active_pending ?? active.filter((r) => r.state === "待确认").length,
    overdue = state.retrospective.items.filter((t) => t.status === "已错过");
  $("pending").textContent = overdue.length
    ? "有 " + overdue.length + " 项已过计划时间，查看复盘与调整建议 ›"
    : pending
      ? "有 " + pending + " 条记忆等待核对 ›"
      : "查看本周复盘与建议 ›";
  $("pending").onclick = () => {
    if (overdue.length) return tab("reports");
    if (!pending) return tab("reports");
    tab("memory");
    $("view").value = "待确认";
    renderMemory();
  };
  const usage = state.usage;
  $("usage").replaceChildren(
    el("h2", "运行状态 · v" + state.version),
    el(
      "p",
      $("health").textContent +
        " · " +
        (state.semantic ? "本地向量检索" : "关键词检索"),
    ),
  );
  for (const f of usage.features)
    $("usage").append(
      el(
        "p",
        f.feature +
          "  " +
          f.calls +
          " 次 · 输入 " +
          f.input +
          " / 输出 " +
          f.output +
          " tokens · 约 ¥" +
          f.cost.toFixed(5) +
          (f.missing ? " · " + f.missing + " 次用量未知" : ""),
      ),
    );
  if (!usage.features.length) $("usage").append(el("p", "暂无模型调用记录"));
  else
    $("usage").append(
      el("small", "按 Flash 分时单价估算，未计节假日调整和缺失用量。"),
    );
  const logs = el("details", "");
  logs.append(el("summary", "最近调用"));
  for (const r of usage.recent)
    logs.append(
      el(
        "p",
        r.stamp.slice(0, 16) +
          " · " +
          r.feature +
          " · " +
          r.status +
          " · " +
          r.elapsed +
          " ms",
      ),
    );
  $("usage").append(logs);
}
function bubble(text, mine = false) {
  const b = el("article", text);
  b.className = mine ? "mine" : "answer";
  $("messages").append(b);
  return b;
}
function formatAnswer(b, text) {
  b.replaceChildren();
  for (const s of text.split(/(#\d+)/g)) {
    if (
      /^#\d+$/.test(s) &&
      state.sources.some((x) => x.id === Number(s.slice(1)))
    )
      b.append(action(s, () => detail(Number(s.slice(1)))));
    else b.append(document.createTextNode(s));
  }
}
async function listChats() {
  const { items } = await api("/api/sessions");
  $("sessions").replaceChildren();
  $("pick").replaceChildren(new Option("新对话", ""));
  for (const s of items) {
    const b = action(s.title, () => openChat(s.id));
    b.title = s.title;
    b.classList.toggle("active", s.id === sessionId);
    $("sessions").append(b);
    $("pick").add(new Option(s.title, s.id));
  }
  if (!items.some((s) => s.id === sessionId)) sessionId = "";
  $("pick").value = sessionId;
  $("rename").disabled = $("removeChat").disabled = !sessionId;
}
let seenTurn = 0;
function chatActions(t) {
  if (!t.answer) return;
  if (!t.schedule_action) {
    $("messages").append(
      ...(t.persona === state.persona_id
        ? [action("重新生成", () => send(t.question, t.id), "refresh")]
        : []),
      action("存为计划草案", () => saveDraft(t.answer)),
      bondAction(t),
    );
    return;
  }
  if (t.persona !== state.persona_id) return;
  function reply(text) {
    $("mode").value = "auto";
    return send(text);
  }
  if (t.plan_status === "draft") {
    if (t.has_slots && state.schedule_mode !== "manual")
      $("messages").append(
        action("确认加入日历", () => reply("确认加入日历"), "calendar-event"),
      );
    $("messages").append(action("取消草稿", () => reply("取消草稿")));
  }
  if (t.plan_status === "committed")
    $("messages").append(action("撤回排程", () => reply("撤回排程")));
}
let chatEpoch = 0;
async function openChat(id = "") {
  if (running) throw Error("请先停止当前回答");
  const epoch = ++chatEpoch;
  sessionId = id;
  await listChats();
  if (epoch !== chatEpoch) return;
  const items = sessionId
    ? (await api("/api/sessions/" + sessionId)).items
    : [];
  if (epoch !== chatEpoch) return;
  $("messages").replaceChildren();
  for (const t of items) {
    bubble(t.question, true);
    if (t.answer) formatAnswer(bubble(""), t.answer);
  }
  seenTurn = items.at(-1)?.id || 0;
  if (items.length && id !== "qq") chatActions(items.at(-1));
  if (!items.length) $("messages").append(el("h2", "想聊点什么？"));
  tab("chat");
  $("messages").scrollTop = $("messages").scrollHeight;
}
async function saveDraft(answer) {
  const r = await api("/api/chat", {
    mode: "save",
    text: "计划草案：" + answer,
  });
  await refresh();
  formatAnswer(bubble(""), r.reply);
}
async function send(text, retry = null) {
  if (running || !text.trim()) return;
  chatEpoch++;
  if (viewId === "home") {
    sessionId = "";
    $("removeChat").disabled = $("rename").disabled = true;
    $("messages").replaceChildren();
    $("pick").value = "";
  }
  tab("chat");
  const mode = retry ? "ask" : $("mode").value;
  if (mode === "save") $("mode").value = "auto";
  const job = crypto.randomUUID();
  running = { job, controller: new AbortController() };
  $("pick").disabled = true;
  $("stop").hidden = false;
  $("send").hidden = true;
  $("msg").value = "";
  $("commandMenu").hidden = true;
  $("messages")
    .querySelectorAll(":scope > button,:scope > h2")
    .forEach((n) => n.remove());
  if (!retry) bubble(text, true);
  const out = bubble("正在思考…");
  let result = "",
    command = false,
    persist = false,
    done = false,
    finalSid;
  try {
    const response = await fetch("/api/stream", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + key,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        text,
        session: sessionId,
        job,
        mode,
        retry,
        seen: sessionId ? seenTurn : 0,
      }),
      signal: running.controller.signal,
    });
    if (!response.ok) throw Error("发送失败，请重新登录或重试");
    const reader = response.body
      .pipeThrough(new TextDecoderStream())
      .getReader();
    let buffer = "";
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      const lines = (buffer + part.value).split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        const obj = JSON.parse(line);
        if (obj.error) throw Error(obj.error);
        if (obj.session) finalSid = obj.session;
        if (obj.delta) {
          result += obj.delta;
          out.textContent = result;
          $("messages").scrollTop = $("messages").scrollHeight;
        }
        if (obj.done) {
          command = Boolean(obj.command);
          done = true;
          persist = obj.persist;
        }
      }
    }
    if (!done) throw Error("回答已中止");
    await refresh();
    if (persist) {
      sessionId = finalSid;
      await listChats();
      const last = (await api("/api/sessions/" + sessionId)).items.at(-1);
      if (retry) {
        const previous = out.previousElementSibling;
        if (previous?.classList.contains("answer")) previous.remove();
      }
      seenTurn = last?.id || 0;
      if (last) chatActions(last);
    }
    if (command) out.textContent = result;
    else formatAnswer(out, result);
  } catch (err) {
    out.textContent =
      (result ? result + "\n" : "") +
      (err.name === "AbortError" ? "已停止生成" : err.message);
    $("messages").append(action("重试", () => send(text, retry), "refresh"));
  } finally {
    running = null;
    $("pick").disabled = false;
    $("stop").hidden = true;
    $("send").hidden = false;
    $("messages").scrollTop = $("messages").scrollHeight;
  }
}
function setupCommandMenu() {
  const input = $("msg"), menu = $("commandMenu");
  let choices = [], selected = -1;
  function hide() {
    menu.hidden = true;
    selected = -1;
    input.removeAttribute("aria-activedescendant");
  }
  function insert(item) {
    input.value = "/" + item.name + (item.usage.includes(" ") ? " " : "");
    input.focus();
    hide();
  }
  function update() {
    hide();
    const match = input.value.match(/^\s*[/／]([^\s/／]*)$/u);
    if (!match || !state?.commands) return;
    const prefix = match[1].toLowerCase();
    choices = state.commands.filter((c) =>
      [c.name, ...c.aliases].some((a) => a.startsWith(prefix)),
    );
    choices.sort((a, b) => Number(b.name.startsWith(prefix)) - Number(a.name.startsWith(prefix)));
    if (!choices.length) return;
    menu.replaceChildren();
    for (const [index, item] of choices.entries()) {
      const option = el("button", "");
      option.type = "button";
      option.id = "slashOption" + index;
      option.tabIndex = -1;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      option.append(el("strong", "/" + item.name), el("span", item.description));
      option.title = item.example ? "/" + item.example : item.usage;
      option.onmousedown = (e) => e.preventDefault();
      option.onclick = () => insert(item);
      menu.append(option);
    }
    menu.hidden = false;
    menu.scrollTop = 0;
  }
  input.addEventListener("input", update);
  input.addEventListener("focus", update);
  document.addEventListener("pointerdown", (e) => {
    if (e.target !== input && !menu.contains(e.target)) hide();
  });
  input.onkeydown = (e) => {
    if (e.isComposing || e.shiftKey) return;
    if (!menu.hidden) {
      if (e.key === "Escape") {
        e.preventDefault();
        return hide();
      }
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const step = e.key === "ArrowDown" ? 1 : -1;
        selected = selected < 0 ? (step > 0 ? 0 : choices.length - 1)
          : (selected + step + choices.length) % choices.length;
        for (const [i, node] of [...menu.children].entries())
          node.setAttribute("aria-selected", String(i === selected));
        const node = menu.children[selected];
        input.setAttribute("aria-activedescendant", node.id);
        node.scrollIntoView({ block: "nearest" });
        return;
      }
      if (e.key === "Tab" || (selected >= 0 && e.key === "Enter")) {
        e.preventDefault();
        return insert(choices[Math.max(0, selected)]);
      }
    }
    if (e.key === "Enter") {
      e.preventDefault();
      hide();
      $("compose").requestSubmit();
    }
  };
}
function setupWorkspace() {
  for (const [id, [title, icon]] of Object.entries(pages)) {
    const b = action(title, () => {}, icon);
    b.dataset.tab = id;
    $("navigation").append(b);
    if (["home", "chat", "plan", "memory"].includes(id))
      $("mobile").append(b.cloneNode(true));
  }
  $("mobile").append(
    action("更多", () => $("shell").classList.toggle("expanded"), "menu-2"),
  );
  $("newChat").onclick = () => run(() => openChat());
  $("pick").onchange = () => run(() => openChat($("pick").value));
  $("removeChat").onclick = () =>
    run(async () => {
      if (!running && sessionId && confirm("删除此会话及全部消息？")) {
        await api("/api/sessions/" + sessionId, { delete: true });
        await openChat();
        await refresh();
      }
    });
  $("rename").onclick = () =>
    run(async () => {
      if (!sessionId) return;
      const title = prompt("会话名称", $("pick").selectedOptions[0].text);
      if (title) {
        await api("/api/sessions/" + sessionId, { title });
        await listChats();
      }
    });
  $("stop").onclick = async () => {
    if (running) {
      const job = running;
      try {
        await api("/api/stop/" + job.job, {});
      } finally {
        job.controller.abort();
      }
    }
  };
  setupCommandMenu();
  $("compose").onsubmit = (e) => {
    e.preventDefault();
    run(() => send($("msg").value));
  };
  $("settingsForm").append($("preferences"));
  $("refreshBalance").onclick = refreshBalance;
  $("startupSwitch").onclick = () => updateStartup(true);
  setupPersonas();
  setupPlanner();
  $("addTask").onclick = () => openEditor("任务", state.today);
  $("addGoal").onclick = () => openEditor("目标");
  $("addEvent").onclick = () => openEditor("日程", selectedDay);
  $("fileType").onchange = render;
  $("addFile").onclick = () => $("upload").click();
  $("drop").onkeydown = (e) => {
    if (e.key === "Enter") $("upload").click();
  };
  for (const [id, delta] of [
    ["prev", -1],
    ["next", 1],
  ])
    $(id).onclick = () => {
      month.setUTCMonth(month.getUTCMonth() + delta);
      chooseDay(iso(month));
    };
  $("quick").append(
    action("规划今天", () => showPlanner(state.today), "calendar-event"),
    action(
      "记一件事",
      () => {
        $("mode").value = "save";
        $("msg").focus();
      },
      "pencil",
    ),
    action("回顾本周", () => tab("reports"), "chart-bar"),
  );
  function theme(dark) {
    document.documentElement.classList.toggle("dark", dark);
    $("theme").lastChild.textContent = dark ? "浅色模式" : "深色模式";
    $("theme").firstChild.className = "ti ti-" + (dark ? "sun" : "moon");
  }
  theme(localStorage.theme === "dark");
  $("theme").onclick = () => {
    localStorage.theme = document.documentElement.classList.contains("dark")
      ? "light"
      : "dark";
    theme(localStorage.theme === "dark");
  };
}
