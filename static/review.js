// Python offsets count Unicode code points.
function highlightEvidence(ev) {
  const text = Array.from($("original").textContent);
  const mark = el("mark", text.slice(ev.start, ev.end).join(""));
  $("original").replaceChildren(
    text.slice(0, ev.start).join(""),
    mark,
    text.slice(ev.end).join(""),
  );
  mark.scrollIntoView({ block: "center" });
}
function evidenceBlock(ev, own = false) {
  const block = el("div", "");
  block.className = "evidence";
  block.append(el("small", ev.location));
  if (ev.quote) {
    block.append(el("div", ev.quote));
    if (own) {
      const jump = action("定位原文", () => highlightEvidence(ev));
      jump.type = "button";
      block.append(jump);
    }
  }
  return block;
}
function setupReview(form, r, review) {
  const box = el("div", "");
  box.className = "reviewBox";
  const feedback = el("span", "");
  feedback.role = "status";
  const list = el("div", "");
  box.append(
    el("strong", "当前来源 #" + r.source + " · " + r.kind + " " + r.day),
    evidenceBlock(review.evidence, true),
    list,
    feedback,
  );
  form.append(box);
  let matches = [],
    select = [];
  function display(rows) {
    matches = rows;
    select = [];
    list.replaceChildren();
    if (matches.length) {
      list.append(el("strong", "请比较 " + matches.length + " 条相关记录"));
      for (const m of matches) {
        const card = el("div", "");
        card.className = "candidate";
        const open = action(
          "查看来源 #" + m.source + " · " + m.name,
          async () => {
            let original = card.querySelector("pre");
            if (!original) {
              const src = await api("/api/source/" + m.source);
              original = el("pre", src.body);
              card.append(original);
            } else original.hidden = !original.hidden;
          },
        );
        open.type = "button";
        card.append(
          el("strong", m.reason + " · " + m.state + " · 记录 " + m.id),
          el("div", m.title + (m.day ? " · 日期 " + m.day : "")),
          open,
          evidenceBlock(m.evidence),
        );
        const choice = el("select", "");
        choice.setAttribute("aria-label", "处理记录 " + m.id);
        choice.add(new Option("请选择处理方式", ""));
        choice.add(new Option("采用本条，让记录 " + m.id + " 失效", "replace"));
        if (m.reason.startsWith("疑似"))
          choice.add(new Option("不同事项，分别保留", "keep"));
        select.push(choice);
        card.append(choice);
        list.append(card);
      }
    }
  }
  display(review.matches);
  return {
    display,
    feedback,
    apply(obj) {
      if (obj.state !== "已确认") return;
      if (select.some((s) => !s.value)) {
        box.scrollIntoView({ block: "start" });
        throw Error("请先选择每条相关记录的处理方式，或忽略当前记录。");
      }
      obj.reviewed = matches.map((m) => [m.id, m.version]);
      obj.supersede = matches
        .filter((_, i) => select[i].value === "replace")
        .map((m) => m.id);
    },
  };
}
