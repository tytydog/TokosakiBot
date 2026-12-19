let reviewPeriod = "本周";
function reviewNode(tag, cls, text = "") {
  const n = el(tag, text);
  n.className = cls;
  return n;
}
function showStamp(stamp) {
  return stamp.slice(0, 16).replace("T", " ");
}
function renderRetrospective(parent) {
  const data = state.retrospective;
  const records = new Map(state.records.map((r) => [r.id, r]));
  const items = data.items.map((i) => ({ ...records.get(i.id), ...i }));
  const start = {
    今天: state.today,
    本周: data.week,
    本月: state.today.slice(0, 7) + "-01",
  }[reviewPeriod];
  const inRange = (d) => d >= start && d <= state.today;
  const planned = items.filter((r) => inRange(r.day));
  const finished = planned.filter((r) => r.state === "已完成");
  const actual = items.filter((r) => inRange(r.completed.slice(0, 10)));
  const missed = items
    .filter((r) => r.status === "已错过")
    .sort((a, b) => a.day.localeCompare(b.day));
  const root = reviewNode("section", "retrospective");
  root.id = "retrospective";
  const head = reviewNode("div", "row");
  const period = el("select", "");
  period.setAttribute("aria-label", "复盘范围");
  for (const k of ["今天", "本周", "本月"]) period.add(new Option(k, k));
  period.value = reviewPeriod;
  period.onchange = () => {
    reviewPeriod = period.value;
    renderMemory();
  };
  head.append(el("h2", "计划与实际"), period);
  const metrics = reviewNode("div", "reviewMetrics");
  for (const [label, n] of [
    ["计划项", planned.length],
    ["其中已完成", finished.length],
    ["按时完成", finished.filter((r) => r.status === "按时完成").length],
    ["实际完成", actual.length],
  ]) {
    const metric = el("div", "");
    metric.append(el("strong", String(n)), el("small", label));
    metrics.append(metric);
  }
  root.append(
    head,
    metrics,
    el(
      "small",
      start +
        " 至 " +
        state.today +
        " · 按北京时间统计。任务和日程分别计数，实际完成含补做。",
    ),
  );
  const history = reviewNode("section", "reviewHistory");
  if (data.history.length) {
    history.append(el("h2", "调整记录"));
    for (const h of data.history) {
      const row = reviewNode("div", "historyRow"),
        r = records.get(h.record);
      const before = h.before;
      row.append(
        el("small", showStamp(h.stamp) + " · " + h.action + " · #" + r.source),
        el(
          "div",
          "原安排 · " +
            (before.day || "未定日期") +
            " " +
            before.title +
            " · " +
            (before.completed
              ? showStamp(before.completed) + " 完成"
              : before.state),
        ),
      );
      if (h.available) {
        for (const part of [r, records.get(h.child)].filter(Boolean)) {
          row.append(
            el(
              "div",
              "现在 · " +
                (part.day || "未定日期") +
                " " +
                part.title +
                " · " +
                (part.completed
                  ? showStamp(part.completed) + " 完成"
                  : part.state),
            ),
          );
        }

        row.append(
          action("撤回调整", async () => {
            if (
              !confirm(
                "恢复原安排？" +
                  (h.action === "拆分" ? "第二段将一并移除。" : ""),
              )
            )
              return;
            await api("/api/adjustments/undo", { id: h.id });
            await refresh();
          }),
        );
        if (r.day) row.append(action("查看日历", () => chooseDay(r.day)));
      } else row.append(el("small", "记录已有后续变动，当前不能直接撤回"));
      history.append(row);
    }
  }
  function card(r) {
    const node = reviewNode("div", "reviewItem");
    node.dataset.record = r.id;
    const info = reviewNode("div", "reviewInfo");
    info.append(
      el("small", r.kind + " · " + (r.day || "未定日期") + " · " + r.status),
      el("strong", r.title),
    );
    if (r.suggestion) info.append(el("span", r.suggestion));
    if (r.completed)
      info.append(el("span", "实际完成 · " + showStamp(r.completed)));
    if (r.linked.length)
      info.append(
        el(
          "small",
          "已有相关日程 · " +
            r.linked
              .map((i) => records.get(i).day + " " + records.get(i).title)
              .join(" / "),
        ),
      );
    const buttons = reviewNode("div", "planActions");
    if (r.state === "已确认") {
      const shift = action("顺延或拆分", () => openAdjustment(r, false));
      shift.className = "primary";
      buttons.append(
        shift,
        action("登记完成", () => openAdjustment(r, true)),
      );
    } else
      buttons.append(
        action("纠正完成时间", () => openAdjustment(r, true)),
        action("重新打开", async () => {
          if (!confirm("将该项改回未完成？")) return;
          await api("/api/adjustments/apply", {
            id: r.id,
            version: r.version,
            action: "重开",
          });
          await refresh();
        }),
      );
    buttons.append(action("核对记忆 #" + r.source, () => detail(r.source)));
    node.append(info, buttons);
    return node;
  }
  const backlog = reviewNode("section", "reviewGroup");
  backlog.append(el("h2", "已过计划时间 · " + missed.length));
  if (missed.length)
    backlog.append(
      el("small", "含此前未完成项。已完成的可以补记时间，尚未完成的可以调整。"),
    );
  else backlog.append(el("p", "没有已过计划时间的未完成项。"));
  for (const r of missed) backlog.append(card(r));
  root.append(backlog);
  const current = reviewNode("section", "reviewGroup");
  current.append(el("h2", reviewPeriod + "明细"));
  const rows = items.filter(
    (r) =>
      (inRange(r.day) || inRange(r.completed.slice(0, 10))) &&
      r.status !== "已错过",
  );
  if (!rows.length)
    current.append(
      el("p", "除上方列出的安排外，这段时间没有其他计划或完成记录。"),
    );
  for (const r of rows) current.append(card(r));
  root.append(current, history);
  parent.append(root, el("h2", "日、周、月报告"));
}

function openAdjustment(r, complete) {
  const dialog = $("adjustDialog");
  const title = el("h2", complete ? "登记实际完成时间" : "调整安排");
  title.id = "adjustTitle";
  const head = reviewNode("div", "row");
  head.append(
    title,
    action("取消", () => dialog.close()),
  );
  const message = reviewNode("div", "adjustMessage");
  message.role = "status";
  const main = reviewNode("div", "adjustMain");
  dialog.replaceChildren(
    head,
    el("p", "原安排 · " + (r.day || "未定日期") + " " + r.title),
    main,
    message,
  );
  function field(parent, label, type, value) {
    const wrap = el("label", label),
      input = el("input", "");
    input.type = type;
    input.value = value;
    wrap.append(input);
    parent.append(wrap);
    return input;
  }
  const base = { id: r.id, version: r.version };
  function command(label, fn) {
    const b = el("button", label);
    b.className = "primary";
    b.onclick = async () => {
      b.disabled = true;
      message.textContent = "";
      try {
        await fn();
      } catch (err) {
        message.textContent = err.message;
      } finally {
        b.disabled = false;
      }
    };
    return b;
  }
  async function apply(data) {
    await api("/api/adjustments/apply", { ...base, ...data });
    dialog.close();
    await run(refresh);
  }
  if (complete) {
    const now = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 16);
    const stamp = field(
      main,
      "实际完成 · 北京时间",
      "datetime-local",
      r.completed.slice(0, 16) || now,
    );
    stamp.max = now;
    main.append(
      command("确认完成", () =>
        apply({ action: "完成", completed: stamp.value }),
      ),
    );
  } else {
    const config = reviewNode("div", "adjustSettings");
    const start = field(
      config,
      "从哪天开始找空档",
      "date",
      r.day > state.today ? r.day : state.today,
    );
    start.min = start.value;
    const length = field(config, "总时长（分钟）", "number", r.duration);
    length.min = 1;
    length.max = 1439;
    const from = field(config, "每天可用 · 从", "time", "09:00"),
      to = field(config, "到", "time", "18:00");
    const op = el("select", "");
    op.setAttribute("aria-label", "调整方式");
    op.add(new Option("顺延到连续空档", "顺延"));
    op.add(new Option("拆成两个时段", "拆分"));
    if (r.status === "已错过" && r.duration >= 60) op.value = "拆分";
    const result = reviewNode("div", "adjustResult");
    let revision = 0;
    const clear = () => {
      revision++;
      result.replaceChildren();
      message.textContent = "";
    };
    config.oninput = op.onchange = clear;
    const generate = command("查找可用时段", async () => {
      clear();
      const requested = revision;
      const args = {
        ...base,
        action: op.value,
        duration: Number(length.value),
        day: start.value,
        windows: [{ start: from.value, end: to.value }],
      };
      const d = await api("/api/adjustments/preview", args);
      if (requested !== revision) return;
      result.append(el("strong", "调整草稿 · " + args.action));
      for (const msg of d.warnings) result.append(el("small", msg));
      const slots = d.slots.map((s, i) => {
        const group = reviewNode("div", "adjustSlot");
        result.append(group);
        return {
          day: field(group, "第 " + (i + 1) + " 段", "date", s.day),
          start: field(group, "开始", "time", s.start),
          end: field(group, "结束", "time", s.end),
        };
      });
      result.append(
        el(
          "small",
          "可修改日期和时间，请保持各段时长。确认会更新原记录的日期或截止日以及标题。外部截止日固定时，请改动关联日程。" +
            (args.action === "拆分" ? "第二段将单独计入" + r.kind + "。" : "") +
            "原始资料保留，调整可撤回。",
        ),
        command("确认调整", () =>
          apply({
            ...args,
            slots: slots.map((s) => ({
              day: s.day.value,
              start: s.start.value,
              end: s.end.value,
            })),
          }),
        ),
      );
    });
    main.append(
      el(
        "small",
        "从所选日期起查找七天，避开日历占用与休息偏好。检查时长和可用时间后再生成。",
      ),
      op,
      config,
      generate,
      result,
    );
  }
  dialog.showModal();
}
