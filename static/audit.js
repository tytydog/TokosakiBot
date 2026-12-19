function loadAudit(parent) {
  const root = el("section", "");
  root.className = "audit";
  const search = el("form", "");
  const actor = el("select", "");
  actor.setAttribute("aria-label", "操作者");
  actor.add(new Option("全部操作者", ""));
  for (const label of ["用户", "AI", "系统"]) actor.add(new Option(label, label));
  const query = el("input", "");
  query.setAttribute("aria-label", "审计搜索");
  query.placeholder = "关键词、今天、QQ 或日期";
  query.maxLength = 100;
  const submit = el("button", "查询");
  const list = el("div", "");
  search.append(actor, query, submit);
  root.append(el("h2", "行为审计"), search, list);
  parent.append(root);
  let generation = 0;

  function entry(r) {
    const card = el("details", "");
    const header = el("summary", "");
    const title = el("strong", r.action + (r.undone_by ? " · 已撤销" : ""));
    const stamp = el("small", "#" + r.id + " · " + r.stamp.slice(0, 16).replace("T", " ") +
      " · " + r.channel + " · " + r.actor);
    const excerpt = el("span", r.text.length > 125 ? r.text.slice(0, 125) + "…" : r.text);
    header.append(title, stamp, excerpt);
    const body = el("div", "");
    card.append(header, body);
    card.ontoggle = () => {
      if (!card.open) return;
      body.textContent = "正在读取…";
      run(async () => {
        const d = await api("/api/audit/" + r.id);
        body.replaceChildren();
        function field(label, value) {
          if (!value) return;
          const line = el("p", "");
          line.append(el("b", label + "　"), document.createTextNode(value));
          body.append(line);
        }
        field("原因", d.reason);
        if (d.text !== d.reason) field("变更", d.text);
        field("触发消息", d.question);
        if (d.quote !== d.question) field("原文", d.quote);
        if (d.record) field("记忆编号", String(d.record));
        if (d.source)
          body.append(action("查看来源 · " + d.name, () => detail(d.source)));
        for (const item of d.related)
          field("同次操作 #" + item.id, item.action + " · " + item.text);
        if (d.undone_by) field("撤销记录", "#" + d.undone_by);
        if (d.undo_of) field("原操作", "#" + d.undo_of);
        if (!d.reversible) {
          if (!d.undone_by) field("撤销限制", d.limit);
          return;
        }
        const undo = action("撤销本次操作", async () => {
          const count = d.related.length + 1;
          if (!confirm("撤销 #" + d.id + " 所在的整次操作（共 " + count +
            " 条）？新增项会失效，修改项恢复原值。")) return;
          undo.disabled = true;
          try {
            const result = await api("/api/audit/" + d.id + "/undo", {});
            await refresh();
            if (root.isConnected) await show(1);
            $("overview").textContent = result.reply;
          } finally {
            undo.disabled = false;
          }
        });
        body.append(undo);
      });
    };
    return card;
  }

  async function show(page) {
    const id = ++generation;
    const params = new URLSearchParams({ q: (actor.value + " " + query.value).trim(), page });
    const data = await api("/api/audit?" + params);
    if (id !== generation || !root.isConnected) return;
    list.replaceChildren(...data.items.map(entry));
    if (!data.items.length) list.append(el("p", "没有匹配的记录。审计仅覆盖启用后的操作。"));
    const pages = el("div", "");
    pages.className = "row";
    if (page > 1) pages.append(action("上一页", () => show(page - 1)));
    if (page > 1 || data.more) pages.append(el("small", "第 " + page + " 页"));
    if (data.more) pages.append(action("下一页", () => show(page + 1)));
    list.append(pages);
  }
  actor.onchange = () => run(() => show(1));
  search.onsubmit = (event) => {
    event.preventDefault();
    run(() => show(1));
  };
  run(() => show(1));
}
