function valid(r) {
  return (
    r.state !== "已失效" &&
    (!r.expires || r.expires >= state.today) &&
    (!r.since || r.since <= state.today)
  );
}
function editor(r, review) {
  const form = el("form", "");
  form.className = "edit";
  form.append(
    el(
      "strong",
      r.id ? "记录 " + r.id + " · " + r.updated.slice(0, 10) : "手动录入",
    ),
  );
  const check = review ? setupReview(form, r, review) : null;
  function field(label, k, type = "text", options = null) {
    const wrap = el("label", label);
    const node = el(
      options ? "select" : type === "textarea" ? "textarea" : "input",
      "",
    );
    if (options) for (const v of options) node.add(new Option(v, v));
    else node.type = type;
    node.name = k;
    node.value = r[k] || "";
    wrap.append(node);
    form.append(wrap);
    return node;
  }
  field("内容", "title", "textarea").required = true;
  const kind = field("分类", "kind", "", state.kinds);
  field("日期 / 截止日", "day", "date");
  const times = el("div", "");
  times.className = "planTimes";
  const from = field("开始时间", "from", "time"),
    to = field("结束时间", "to", "time");
  times.append(from.parentElement, to.parentElement);
  form.append(times);
  kind.onchange = () => {
    times.hidden = kind.value !== "日程";
  };
  kind.onchange();
  const prefix = /^(\d\d:\d\d)[–-](\d\d:\d\d)\s+/.exec(r.title || "");
  if (!times.hidden && prefix) {
    from.value = prefix[1];
    to.value = prefix[2];
    form.elements.title.value = r.title.slice(prefix[0].length);
  }
  if (r.id)
    field("状态", "state", "", ["待确认", "已确认", "已完成", "已失效"]);
  field("关联标签 · 人名、项目或目标，用空格分隔", "tags");
  field("唯一属性 · 如居住城市，普通记录留空", "topic");
  field("开始生效", "since", "date");
  field("有效至", "expires", "date");
  const feedback = el("span", "");
  const save = el("button", "保存记忆");
  save.type = "submit";
  if (r.state === "待确认") {
    const accept = el("button", "确认采用"),
      reject = el("button", "忽略本条");
    accept.type = reject.type = "button";
    accept.onclick = () => {
      form.elements.state.value = "已确认";
      form.requestSubmit(save);
    };
    reject.onclick = () => {
      form.elements.state.value = "已失效";
      form.requestSubmit(save);
    };
    const controls = el("div", "");
    controls.className = "planActions";
    controls.append(accept, reject);
    form.append(controls);
  }
  form.append(save, feedback);
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (form.dataset.saving) return;
    form.dataset.saving = "yes";
    e.submitter.disabled = true;
    try {
      const obj = Object.fromEntries(new FormData(form));
      if (obj.kind === "日程" && (obj.from || obj.to)) {
        if (!obj.from || !obj.to || obj.from >= obj.to || !obj.day)
          throw Error("请选择日期并填写有效起止时间");
        if (/\d[:：]\d\d\s*[-—–~～至到]/.test(obj.title))
          throw Error("请从内容中移除重复的时间段");
        obj.title = obj.from + "–" + obj.to + " " + obj.title;
      }
      delete obj.from;
      delete obj.to;
      check?.apply(obj);
      const result = await api(r.id ? "/api/record/" + r.id : "/api/memory", {
        ...obj,
        version: r.version,
      });
      await refresh();
      if (r.id) await detail(r.source);
      else {
        $("detail").close();
        $("status").textContent = result.reply;
      }
    } catch (err) {
      feedback.textContent = err.message;
      if (check) {
        check.feedback.textContent = err.message;
        if (err.matches) {
          check.display(err.matches);
          check.feedback.scrollIntoView({ block: "center" });
        }
      }
    } finally {
      delete form.dataset.saving;
      e.submitter.disabled = false;
    }
  };
  $("entries").append(form);
}
let memoryRequest = 0;
function renderMemory() {
  const requestId = ++memoryRequest;
  const view = $("view").value,
    parent = $("results");
  parent.replaceChildren();
  const confirmed = state.records.filter(
    (r) => valid(r) && r.state === "已确认",
  );
  $("overview").textContent =
    (state.counts?.confirmed ?? confirmed.length) +
    " 条有效记忆 · " +
    (state.counts?.pending ?? state.records.filter((r) => r.state === "待确认").length) +
    " 条待确认 · " +
    (state.semantic ? "本地语义检索" : "关键词检索") +
    " · " +
    (state.connected ? "DeepSeek 已配置" : "离线模式");
  $("insightJump").hidden = view !== "全部记忆" && view !== "我的画像";
  $("auditJump").hidden = $("insightJump").hidden;
  $("create").hidden = ["复盘报告", "行为审计", "自身认知"].includes(view);
  $("lookup").hidden = ["复盘报告", "对话历史", "认知与观察", "行为审计", "自身认知"].includes(view);
  if (view === "自身认知") {
    run(async () => {
      const data = await api("/api/self-knowledge");
      if ($("view").value !== view) return;
      parent.replaceChildren(el("h2", "常咲 · 自身认知 · " + data.version));
      for (const [title, body] of data.sections) {
        const item = el("details", "");
        item.className = "card knowledge";
        item.open = title === "能力总览";
        const content = el("p", body.replace(/^### /gm, ""));
        content.style.whiteSpace = "pre-wrap";
        item.append(el("summary", title), content);
        parent.append(item);
      }
    });
    return;
  }
  if (view === "行为审计") {
    loadAudit(parent);
    return;
  }
  if (view === "认知与观察") {
    loadCognition(parent);
    return;
  }
  if (view === "复盘报告") {
    if (!state.reports) {
      const snapshot = state;
      parent.append(el("p", "正在生成复盘报告…"));
      run(async () => {
        snapshot.reports = (await api("/api/reports")).reports;
        if (snapshot === state && requestId === memoryRequest) renderMemory();
      });
      return;
    }
    renderRetrospective(parent);
    for (const period of ["日", "周", "月"]) {
      const b = el("button", period + "复盘建议");
      b.onclick = () =>
        run(async () => {
          const result = await api("/api/review", { period });
          const report = el("article", result.reply);
          const save = el("button", "存为待确认反思");
          save.onclick = () =>
            run(async () => {
              await api("/api/memory", {
                kind: "反思",
                title: result.reply.slice(0, 2000),
                day: state.today,
                review: true,
              });
              await refresh();
            });
          report.append(el("br", ""), save);
          parent.prepend(report);
        });
      parent.append(b);
    }
    for (const report of state.reports) parent.append(el("article", report));
    return;
  }
  if (view === "对话历史") {
    button(parent, "清空对话历史", async () => {
      if (confirm("清空所有对话？")) {
        await api("/api/clear", {});
        $("messages").replaceChildren();
        sessionId = "";
        await listChats();
        await refresh();
      }
    });
    for (const t of state.turns)
      parent.append(
        el(
          "article",
          t.stamp.slice(0, 16) +
            " · " +
            t.channel +
            "\n" +
            t.question +
            "\n" +
            t.answer,
        ),
      );
    return;
  }
  function card(r, reason = "") {
    button(
      parent,
      r.kind +
        " · " +
        (r.day || r.created.slice(0, 10)) +
        " · " +
        (valid(r) ? r.state : r.since > state.today ? "尚未生效" : "已失效") +
        "\n" +
        r.title +
        "\n" +
        r.tags +
        "  #" +
        r.source +
        " " +
        reason,
      () => detail(r.source),
    );
  }
  async function page(offset) {
    const snapshot = state;
    const result = await api("/api/records?" + new URLSearchParams({ view, offset }));
    if (snapshot !== state || requestId !== memoryRequest) return;
    if (view === "人物与项目") {
      groupsFor(result.items.filter((r) => valid(r) && r.state === "已确认"));
    } else {
      for (const item of result.items) card(item);
    }
    if (result.more) {
      const more = el("button", "加载更多记忆");
      more.onclick = () => run(async () => {
        more.disabled = true;
        try {
          await page(offset + result.items.length);
          more.remove();
        } finally {
          more.disabled = false;
        }
      });
      parent.append(more);
    }
    if (!parent.childElementCount)
      parent.append(el("p", "这里还没有记录。可以添加记忆，或在对话中上传资料。"));
  }
  run(() => page(0));
  function groupsFor(confirmed) {
    const groups = new Map();
    for (const r of confirmed) {
      for (const tag of r.tags.split(" ").filter(Boolean)) {
        if (!groups.has(tag)) groups.set(tag, []);
        groups.get(tag).push(r);
      }
      if (!r.tags && ["人物", "项目", "目标"].includes(r.kind)) card(r);
    }
    for (const [tag, list] of groups) {
      parent.append(el("h3", tag));
      for (const r of list) card(r);
    }
  }
}
function setupMemory() {
  $("auditJump").onclick = () => {
    $("view").value = "行为审计";
    renderMemory();
  };
  $("insightJump").onclick = () => {
    tab("memory");
    $("view").value = "认知与观察";
    renderMemory();
  };
  $("view").onchange = () => {
    $("query").value = "";
    renderMemory();
  };
  $("create").onclick = () => {
    $("sourceName").textContent = "添加记忆";
    $("original").hidden = $("download").hidden = $("forget").hidden = true;
    $("entries").replaceChildren();
    editor({ kind: "个人信息" });
    $("detail").showModal();
  };
  $("lookup").onsubmit = (e) => {
    e.preventDefault();
    run(async () => {
      if (!$("query").value.trim()) {
        renderMemory();
        return;
      }
      const requestId = ++memoryRequest;
      const { items } = await api("/api/search", {
        query: $("query").value,
        history: true,
      });
      if (requestId !== memoryRequest) return;
      $("results").replaceChildren(
        el("p", "全部记忆与原文 · " + items.length + " 条相关记录"),
      );
      for (const r of items)
        button(
          $("results"),
          r.title +
            " · " +
            r.reason +
            " · " +
            (valid(r) ? r.state : "非当前") +
            "\n" +
            r.excerpt,
          () => detail(r.source),
        );
    });
  };
  $("forget").onclick = () =>
    run(async () => {
      if (
        !confirm("永久删除这份原件、提取结果、关联索引，并清空全部对话上下文？")
      )
        return;
      await api("/api/forget/" + activeSource, {});
      $("detail").close();
      $("messages").replaceChildren();
      sessionId = "";
      await listChats();
      await refresh();
    });
  $("preferences").onsubmit = (e) => {
    e.preventDefault();
    run(async () => {
      await api("/api/settings", {
        offline: $("offline").checked,
        blocked: $("blocked").value,
        auto: $("auto").checked,
        schedule_mode: $("schedule_mode").value,
        retention: $("retention").value,
        key: $("modelKey").value,
      });
      $("modelKey").value = "";
      await refresh();
      refreshBalance();
      $("modelKey").placeholder = "设置已保存";
    });
  };
}
