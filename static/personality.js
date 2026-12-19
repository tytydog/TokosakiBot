let personState,
  trialHistory = [],
  dirtyPersona = false,
  trialEpoch = 0;
function personaConfig() {
  const data = Object.fromEntries(new FormData($("personaForm")));
  for (const input of $("personaForm").querySelectorAll("input[type=range]"))
    data[input.name] = Number(input.value);
  return data;
}
function resetTrial() {
  trialEpoch++;
  trialHistory = [];
  $("trialLog").replaceChildren();
  $("layers").replaceChildren();
}
function showPane(name) {
  for (const panel of document.querySelectorAll(".personPane"))
    panel.hidden = panel.id !== name;
  for (const b of document.querySelectorAll("[data-pane]"))
    b.classList.toggle("selected", b.dataset.pane === name);
  $("personFeedback").textContent = "";
}
function fillPersona(profile) {
  dirtyPersona = false;
  resetTrial();
  $("sample").value = "";
  $("bondBody").value = "";
  $("oldPreview").replaceChildren();
  const fields = $("personaForm").elements;
  for (const [name, value] of Object.entries(profile.config)) {
    fields[name].value = value;
    if (fields[name].type === "range")
      fields[name].nextElementSibling.textContent = value;
  }
  const active = personState.active === profile.persona;
  $("activate").hidden = active || !profile.persona;
  $("revision").textContent = profile.persona
    ? "v" + profile.revision + (active ? " · 使用中" : "")
    : "未保存";
  $("saveHint").textContent = active
    ? "保存后从下一条回答开始生效。"
    : "保存后可单独启用。";
  $("savePersona").textContent = profile.persona ? "保存版本" : "创建人格";
  for (const b of document.querySelectorAll(
    "[data-pane=bonds],[data-pane=versions]",
  ))
    b.disabled = !profile.persona;
  showPane("identity");
}
function discardDraft() {
  return !dirtyPersona || confirm("放弃尚未保存的人设修改？");
}
async function loadPersonas(id) {
  if (id === undefined && dirtyPersona) return;
  personState = await api("/api/personas" + (id ? "?id=" + id : ""));
  const p = personState.selected;
  $("personaList").replaceChildren();
  for (const choice of personState.choices)
    $("personaList").add(
      new Option(
        choice.name + (personState.active === choice.id ? " · 当前" : ""),
        choice.id,
        false,
        p.persona === choice.id,
      ),
    );
  fillPersona(p);
  $("bondKind").replaceChildren(
    ...personState.kinds.map((k) => new Option(k, k)),
  );
  renderBonds();
  $("versionList").replaceChildren();
  for (const v of personState.versions) {
    const row = el("div", "");
    row.className = "personBar panel";
    row.append(
      el("strong", "v" + v.revision + " · " + v.note),
      el("small", v.stamp.slice(0, 16).replace("T", " ")),
      action("查看", async () => {
        const data = await api("/api/personas/preview", {
          id: p.persona,
          target: v.revision,
        });
        $("oldPreview").replaceChildren(
          el("h2", "v" + v.revision + " 人设 · 结合当前资料预览"),
          el("pre", data.prompt),
        );
        $("oldPreview").scrollIntoView({ block: "nearest" });
      }),
    );
    if (v.revision !== p.revision)
      row.append(
        action("恢复", async () => {
          if (
            discardDraft() &&
            confirm("将 v" + v.revision + " 恢复为新版本？")
          )
            await updatePersona("restore", { target: v.revision });
        }),
      );
    $("versionList").append(row);
  }
}
function renderBonds() {
  $("bondList").replaceChildren();
  for (const item of personState.bonds) {
    const row = el("article", "");
    row.append(
      el("small", item.kind + " · " + item.stamp.slice(0, 10)),
      el("p", item.body),
      action("移除", async () => {
        if (confirm("从相处记录中移除这条内容？"))
          await updatePersona("forget", { bond: item.id });
      }),
    );
    $("bondList").append(row);
  }
}
async function updatePersona(operation, extra = {}) {
  const p = personState.selected;
  const result = await api("/api/personas", {
    id: p.persona,
    revision: p.revision,
    action: operation,
    ...extra,
  });
  if (["remember", "forget"].includes(operation)) {
    personState.bonds = (await api("/api/personas?id=" + p.persona)).bonds;
    $("bondBody").value = "";
    renderBonds();
  } else {
    await refresh();
    await loadPersonas(result.id);
  }
  $("personFeedback").textContent =
    {
      activate: "已启用，下一次回答将使用这个人格。",
      restore: "已恢复为新版本。",
      remember: "已记录。",
      forget: "已移除。",
    }[operation] || "人设已保存。";
}
async function simulate(test, active = false) {
  const question = $("sample").value.trim();
  const epoch = trialEpoch;
  const data = await api("/api/personas/preview", {
    id: personState.selected.persona,
    config: personaConfig(),
    active,
    test,
    question,
    recent: trialHistory.slice(-4),
  });
  if (epoch !== trialEpoch) return;
  if (test) {
    trialHistory.push([question, data.answer.slice(0, 4000)]);
    $("trialLog").append(el("article", question + "\n\n" + data.answer));
    $("sample").value = "";
  }
  $("layers").replaceChildren(
    el(
      "h2",
      test ? "本次试聊提示词" : active ? "当前生效提示词" : "草稿提示词",
    ),
  );
  for (const [name, body] of Object.entries(data.layers)) {
    const d = el("details", "");
    d.append(el("summary", name), el("pre", body));
    $("layers").append(d);
  }
  const full = el("details", "");
  full.append(el("summary", "完整系统提示词"), el("pre", data.prompt));
  $("layers").append(full);
}
function setupPersonas() {
  const specs = {
    who: {
      name: "名字",
      role: "身份",
      background: "背景设定",
      character: "性格特征",
      values: "价值观",
    },
    tone: {
      address: "怎么称呼我",
      relationship: "我们的关系",
      style: "语言风格",
    },
    rules: {
      judgment: "独立判断与提出异议",
      comfort: "倾听与安慰",
      planning: "规划与督促",
      custom: "补充系统提示词",
    },
  };
  for (const [group, fields] of Object.entries(specs)) {
    for (const [key, label] of Object.entries(fields)) {
      const wrap = el("label", label),
        short = ["name", "address", "role", "relationship"].includes(key);
      const node = el(short ? "input" : "textarea", "");
      node.name = key;
      node.id = "person-" + key;
      node.maxLength =
        key === "custom" ? 4000 : ["name", "address"].includes(key) ? 48 : 600;
      node.required = key === "name";
      wrap.append(node);
      $(group).append(wrap);
    }
  }
  const toneLabel = el("label", "操作回复语气"),
    tone = el("select", "");
  tone.name = "receipt_tone";
  tone.id = "person-receipt_tone";
  for (const value of ["自动", "自然", "简洁", "温柔", "活泼"])
    tone.add(new Option(value === "自动" ? "自动（跟随当前人格）" : value, value));
  toneLabel.append(tone);
  $("tone").append(toneLabel);
  for (const [key, label] of Object.entries({
    humor: "幽默",
    closeness: "亲密",
    initiative: "主动",
    rationality: "理性",
  })) {
    const wrap = el("label", label);
    wrap.className = "dial";
    const input = el("input", "");
    input.name = key;
    input.type = "range";
    input.min = 1;
    input.max = 5;
    const output = el("span", "");
    input.oninput = () => (output.textContent = input.value);
    wrap.append(input, output);
    $("tone").append(wrap);
  }
  for (const b of document.querySelectorAll("[data-pane]"))
    b.onclick = () => showPane(b.dataset.pane);
  $("personaForm").oninput = () => {
    dirtyPersona = true;
    resetTrial();
    $("personFeedback").textContent = "修改尚未保存";
  };
  $("personaList").onchange = () => {
    if (discardDraft()) run(() => loadPersonas(Number($("personaList").value)));
    else $("personaList").value = personState.selected.persona || "";
  };
  $("newPersona").onclick = () => {
    if (!personState || !discardDraft()) return;
    personState.selected = {
      persona: null,
      revision: 0,
      config: { ...personState.defaults, name: "" },
    };
    if (!$("personaList").querySelector('option[value=""]'))
      $("personaList").add(new Option("新建人格", ""));
    $("personaList").value = "";
    fillPersona(personState.selected);
    dirtyPersona = true;
    $("person-name").focus();
  };
  $("personaForm").onsubmit = (e) => {
    e.preventDefault();
    run(() =>
      updatePersona(personState.selected.persona ? "save" : "create", {
        config: personaConfig(),
      }),
    );
  };
  $("activate").onclick = () =>
    run(async () => {
      if (dirtyPersona) throw Error("请先保存人设修改");
      await updatePersona("activate");
    });
  $("bondForm").onsubmit = (e) => {
    e.preventDefault();
    run(() =>
      updatePersona("remember", {
        kind: $("bondKind").value,
        body: $("bondBody").value,
      }),
    );
  };
  $("previewDraft").onclick = () => run(() => simulate(false));
  $("previewActive").onclick = () => run(() => simulate(false, true));
  $("testPersona").onclick = () =>
    run(async () => {
      $("testPersona").disabled = true;
      try {
        await simulate(true);
      } finally {
        $("testPersona").disabled = false;
      }
    });
  $("clearTrial").onclick = () => {
    resetTrial();
    $("sample").value = "";
  };
  window.addEventListener("beforeunload", (e) => {
    if (dirtyPersona) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

function bondAction(turn) {
  return action("记入相处记录", async () => {
    if (!discardDraft()) return;
    await loadPersonas(turn.persona);
    tab("personality", true);
    showPane("bonds");
    $("bondKind").value = "重要讨论";
    $("bondBody").value = turn.question.slice(0, 500);
    $("bondBody").focus();
  });
}
