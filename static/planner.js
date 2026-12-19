let planDraft = null,
  planPending = false;
function showPlanner(day) {
  if (!planDraft && !planPending) {
    $("planDate").min = state.today;
    $("planDate").value = day < state.today ? state.today : day;
    $("planAI").disabled = !state.connected;
    if (!state.connected) $("planAI").checked = false;
  }
  chooseDay(planDraft?.day || $("planDate").value);
  $("planner").hidden = false;
  $("planner").scrollIntoView({ block: "start" });
}
function planTime(label, value) {
  const wrap = el("label", label),
    input = el("input", "");
  input.type = "time";
  input.value = value;
  input.required = true;
  wrap.append(input);
  return wrap;
}
function addWindow(from = "", to = "") {
  const row = el("div", "");
  row.className = "planTimes";
  const remove = action("移除", () => {
    row.remove();
    syncWindows();
  });
  remove.type = "button";
  row.append(planTime("从", from), planTime("到", to), remove);
  $("windows").append(row);
  syncWindows();
}
function syncWindows() {
  const n = $("windows").childElementCount;
  $("addWindow").disabled = n >= 8;
  $("windows")
    .querySelectorAll("button")
    .forEach((b) => (b.disabled = n === 1));
}
function planSource(text, id) {
  const b = action(text, () => detail(id));
  b.className = "planSource";
  return b;
}
function planBusy(value) {
  planPending = value;
  for (const id of ["planControls", "cancelPlan", "revisePlan", "addStep"])
    $(id).disabled = value;
  $("planItems")
    .querySelectorAll("fieldset")
    .forEach((n) => (n.disabled = value));
}
function resetPlanner() {
  planDraft = null;
  $("planStatus").textContent = "";
  $("planItems").replaceChildren();
  $("planBasis").replaceChildren();
  $("planForm").hidden = false;
  $("draftView").hidden = true;
}
function displayPlan(data) {
  $("planForm").hidden = true;
  $("draftView").hidden = false;
  const basis = $("planBasis");
  basis.replaceChildren(
    el(
      "strong",
      data.day + " · " + (data.ai ? "DeepSeek 建议 · 本地排程" : "本地排程"),
    ),
    el(
      "p",
      "生成时可用时段 · " +
        (data.free.map((s) => s.join(" – ")).join(" / ") || "无"),
    ),
  );
  for (const w of data.warnings) basis.append(el("p", w));
  if (data.busy.length || data.preferences.length) {
    const panel = el("details", "");
    panel.append(
      el(
        "summary",
        "查看依据 · " +
          data.busy.length +
          " 项占用，" +
          data.preferences.length +
          " 条偏好",
      ),
    );
    for (const r of data.busy) panel.append(planSource(r.label, r.source));
    for (const p of data.preferences)
      panel.append(planSource("偏好 #" + p.source + " · " + p.title, p.source));
    basis.append(panel);
  }
  $("planItems").replaceChildren();
  for (const t of data.items) addPlanItem(t);
}
function addPlanItem(t) {
  const card = el("fieldset", ""),
    title = el("input", ""),
    times = el("div", ""),
    buttons = el("div", ""),
    feedback = el("span", "");
  card.className = "planItem";
  if (t.origin) {
    const o = t.origin;
    card.append(
      planSource(
        o.kind +
          " #" +
          o.source +
          " · " +
          o.title +
          (o.deadline ? " · 截止 " + o.deadline : ""),
        o.source,
      ),
    );
  }
  if (t.notes?.length) card.append(el("small", t.notes.join(" / ")));
  if (t.reason) card.append(el("p", "AI 建议 · " + t.reason));
  title.value = t.title;
  title.maxLength = 500;
  title.placeholder = "安排什么？";
  title.setAttribute("aria-label", "日程内容");
  times.className = "planTimes";
  times.append(planTime("开始", t.start), planTime("结束", t.end));
  const [start, end] = times.querySelectorAll("input");
  buttons.className = "planActions";
  const save = action("确认加入日历", async () => {
    if (planPending) return;
    feedback.textContent = "正在核对日历…";
    planBusy(true);
    try {
      const result = await api("/api/plans/confirm", {
        day: planDraft.day,
        windows: planDraft.windows,
        token: t.token,
        origin: t.origin,
        title: title.value,
        start: start.value,
        end: end.value,
      });
      card.replaceChildren(
        el(
          "strong",
          (result.repeated ? "已在日历中" : "已加入日历") +
            " · " +
            start.value +
            "–" +
            end.value +
            " " +
            title.value,
        ),
      );
      await refresh();
      chooseDay(planDraft.day);
      card.scrollIntoView({ block: "nearest" });
    } catch (e) {
      feedback.textContent = e.message;
    } finally {
      planBusy(false);
    }
  });
  save.className = "primary";
  buttons.append(
    save,
    action("跳过", () => card.remove()),
  );
  card.append(title, times, buttons, feedback);
  $("planItems").append(card);
  return title;
}
function setupPlanner() {
  $("openPlan").onclick = () => showPlanner(selectedDay);
  addWindow("09:00", "12:00");
  addWindow("14:00", "21:00");
  $("addWindow").onclick = () => addWindow();
  $("cancelPlan").onclick = () => {
    resetPlanner();
    $("planner").hidden = true;
  };
  $("revisePlan").onclick = () => {
    resetPlanner();
    $("planner").scrollIntoView({ block: "start" });
  };
  $("addStep").onclick = () => {
    const token = Array.from(crypto.getRandomValues(new Uint8Array(16)), (v) =>
      v.toString(16).padStart(2, "0"),
    ).join("");
    addPlanItem({ token, title: "", start: "", end: "" }).focus();
  };
  $("planForm").onsubmit = async (e) => {
    e.preventDefault();
    if (planPending) return;
    const windows = Array.from($("windows").children, (row) => {
      const [a, b] = row.querySelectorAll("input");
      return { start: a.value, end: b.value };
    });
    planBusy(true);
    $("planStatus").textContent = "正在核对空闲时间和截止日…";
    try {
      const data = await api("/api/plans/draft", {
        day: $("planDate").value,
        windows,
        ai: $("planAI").checked,
      });
      planDraft = { day: data.day, windows };
      chooseDay(data.day);
      displayPlan(data);
      $("planStatus").textContent = "";
      $("planner").scrollIntoView({ block: "start" });
    } catch (err) {
      $("planStatus").textContent = err.message;
    } finally {
      planBusy(false);
    }
  };
}
