let insightPage = "观察";
function insightNode(tag, cls, text = "") {
  const n = el(tag, text);
  n.className = cls;
  return n;
}
async function loadCognition(parent) {
  const root = insightNode("div", "cognition", "正在整理本地记录…");
  parent.replaceChildren(root);
  try {
    const data = await api("/api/cognition?references=1");
    if (!root.isConnected) return;
    const records = new Map(data.references.map((r) => [r.id, r]));
    const labels = ["自动", "一般", "关注", "重要"];
    function source(id) {
      const r = records.get(id);
      if (!r) return el("small", "记录有更新，请刷新");
      return action("#" + r.source + " · " + r.title, () => detail(r.source));
    }
    function draw() {
      root.replaceChildren();
      const tabs = insightNode("div", "cogTabs");
      for (const page of ["观察", "记忆分层", "关联与变化", "会话摘要"]) {
        const b = action(page, () => {
          insightPage = page;
          draw();
        });
        b.setAttribute("aria-pressed", String(page === insightPage));
        tabs.append(b);
      }
      root.append(tabs);
      function panel(title) {
        const block = insightNode("section", "cogPanel");
        block.append(el("h2", title));
        root.append(block);
        return block;
      }
      if (insightPage === "观察") {
        const stats = panel("近 30 天 · 按时完成情况");
        const metrics = insightNode("div", "cogStats");
        for (const s of data.stats) {
          const tile = el("div", "");
          tile.append(
            el("small", s.period),
            el("strong", s.done + " / " + s.total),
          );
          metrics.append(tile);
        }
        stats.append(
          metrics,
          el(
            "small",
            "按计划开始时间分组。只统计已结束且有明确时段的任务和日程，未登记完成也会影响结果。",
          ),
        );
        const proposals = panel("等你核对 · " + data.suggestions.length);
        proposals.append(
          el("p", "以下是本地推测。只有你确认后才会成为偏好并用于后续规划。"),
        );
        if (!data.suggestions.length)
          proposals.append(
            el(
              "small",
              "暂无新建议。两个时段各满 3 项、按时率相差至少 25 个百分点，或跨会话重复表达偏好时，会在这里提醒你。",
            ),
          );
        for (const s of data.suggestions) {
          const item = insightNode("section", "proposal");
          const links = el("details", "");
          links.append(el("summary", "核对依据 · " + s.evidence.length));
          for (const ref of s.evidence) {
            if (ref.session)
              links.append(
                action(ref.day + " · " + ref.text, () => openChat(ref.session)),
              );
            else
              links.append(
                el(
                  "small",
                  ref.day + (ref.on_time ? " · 按时完成" : " · 未按时登记完成"),
                ),
                source(ref.id),
              );
          }
          const field = el("label", "要记住的偏好（可修改）"),
            input = el("input", "");
          input.value = s.title;
          input.maxLength = 300;
          field.append(input);
          const buttons = insightNode("div", "planActions");
          for (const [name, op] of [
            ["确认记住", "accept"],
            ["忽略本次", "dismiss"],
          ]) {
            const b = action(name, async () => {
              const saved = await api("/api/cognition/decision", {
                key: s.key,
                action: op,
                title: input.value,
              });
              await refresh();
              $("status").textContent = saved.id
                ? "已保存偏好"
                : "已忽略本次观察";
            });
            if (op === "accept") b.className = "primary";
            buttons.append(b);
          }
          item.append(el("strong", s.reason), links, field, buttons);
          proposals.append(item);
        }
        const accepted = data.cards.filter((c) => c.trust === "已确认的观察");
        if (accepted.length) {
          const list = panel("已确认的偏好");
          for (const c of accepted) list.append(source(c.id));
        }
      } else if (insightPage === "记忆分层") {
        const main = panel("重要性与依据");
        main.append(
          el(
            "small",
            "重要性影响检索顺序。相同内容与有效期的记录合并展示，所有来源仍然保留。调整重要性对整组生效。",
          ),
        );
        const cards = [...data.cards].sort((a, b) => b.level - a.level);
        const layer = el("select", "");
        layer.setAttribute("aria-label", "筛选记忆层");
        for (const k of ["全部", ...new Set(cards.map((c) => c.layer))])
          layer.add(new Option(k, k));
        const list = el("div", "");
        main.append(layer, list);
        function show() {
          list.replaceChildren();
          for (const c of cards) {
            if (layer.value !== "全部" && layer.value !== c.layer) continue;
            const row = insightNode("div", "memoryRank"),
              r = records.get(c.id);
            if (!r) continue;
            const select = el("select", "");
            select.setAttribute("aria-label", "调整重要性");
            labels.forEach((s, i) =>
              select.add(new Option(i ? s : "自动 · " + labels[c.level], i)),
            );
            select.value = c.custom ? c.level : 0;
            select.onchange = () =>
              run(async () => {
                await api("/api/cognition/priority", {
                  id: r.id,
                  version: r.version,
                  level: Number(select.value),
                });
                await refresh();
              });
            row.append(
              el(
                "small",
                c.layer +
                  " · " +
                  c.trust +
                  " · " +
                  c.members.length +
                  " 个来源",
              ),
              select,
            );
            for (const id of c.members) row.append(source(id));
            list.append(row);
          }
          if (!list.childElementCount)
            list.append(el("p", "暂无可展示的记忆。"));
        }
        layer.onchange = show;
        show();
        const bonds = panel("关系记忆 · " + state.persona_name);
        for (const r of data.bonds)
          bonds.append(
            el("div", r.stamp.slice(0, 10) + " · " + r.kind + " · " + r.body),
          );
        bonds.append(action("管理相处记录", () => tab("personality")));
      } else if (insightPage === "关联与变化") {
        const related = panel("人物、项目与目标");
        related.append(el("small", "根据共同标签和名称提及关联已确认的记忆。"));
        for (const [tag, ids] of Object.entries(data.links)) {
          related.append(el("h3", tag));
          for (const id of ids) related.append(source(id));
        }
        if (!Object.keys(data.links).length)
          related.append(
            el("p", "给两条记录加上相同标签，就能在这里看到关联。"),
          );
        const past = panel("同一属性的变化");
        for (const [topic, ids] of Object.entries(data.timeline)) {
          past.append(el("h3", topic));
          for (const id of ids) {
            const r = records.get(id);
            if (!r) continue;
            past.append(
              el(
                "small",
                (r.since ? "自 " + r.since : "录入 " + r.created.slice(0, 10)) +
                  (r.expires ? " · 有效至 " + r.expires : "") +
                  " · " +
                  (valid(r)
                    ? r.state
                    : r.since > state.today
                      ? "尚未生效"
                      : "历史记录"),
              ),
              source(id),
            );
          }
        }
        if (!Object.keys(data.timeline).length)
          past.append(el("p", "相同唯一属性的记录会按时间排列。"));
      } else {
        root.append(
          el(
            "p",
            "按当前人格整理保留中的用户原话，优先提取偏好、决定和重复内容。仅同一会话的早期摘录用于续聊。",
          ),
        );
        for (const s of data.summaries) {
          const box = panel(
            s.day + " · " + s.channel + " · " + s.count + " 轮",
          );
          for (const i of s.items)
            box.append(
              el("div", i.text + (i.count > 1 ? " × " + i.count : "")),
            );
          box.append(action("打开会话", () => openChat(s.session)));
        }
        if (!data.summaries.length) root.append(el("p", "没有可整理的对话。"));
      }
    }
    draw();
  } catch (e) {
    root.textContent = e.message;
  }
}
