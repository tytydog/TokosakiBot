const $ = (id) => document.getElementById(id);

let key = sessionStorage.getItem("myai") || "",
  state,
  activeSource;
const fragment = new URLSearchParams(location.hash.slice(1));
if (fragment.has("key")) {
  key = fragment.get("key");
  history.replaceState(null, "", location.pathname);
}
async function api(path, body, blob = false) {
  const options = { headers: { Authorization: "Bearer " + key } };
  if (body !== undefined) {
    options.method = "POST";
    if (body instanceof FormData) options.body = body;
    else {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
  }
  const r = await fetch(path, options);
  if (r.status === 409 && path.startsWith("/api/record/")) {
    const data = await r.json();
    throw Object.assign(Error(data.error), { matches: data.matches });
  }
  if (!r.ok)
    throw Error(
      (await r.json().catch(() => ({}))).error ||
        (r.status === 403 ? "访问密钥无效" : "请求失败：" + r.status),
    );
  return blob ? r.blob() : r.json();
}
async function run(fn) {
  $("status").textContent = "处理中…";
  try {
    await fn();
    $("status").textContent = "";
  } catch (e) {
    $("status").textContent = e.message;
  }
}
function el(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
function button(parent, title, action) {
  const n = el("button", title);
  n.className = "card";
  n.onclick = () => run(action);
  parent.append(n);
}
function render() {
  dashboard();
  const q = $("search").value.toLowerCase();
  const grouped = new Map();
  if (state.library) {
    for (const item of state.records) {
      if (!grouped.has(item.source)) grouped.set(item.source, []);
      grouped.get(item.source).push(item);
    }
  }
  $("sources").replaceChildren();
  for (const s of state.library ? state.sources : []) {
    const filter = $("fileType").value;
    if (
      (filter === "文件" && !s.file) ||
      (filter === "文字记录" && s.file) ||
      (filter === "图片" && !/\.(jpe?g|png|webp|gif)$/i.test(s.name))
    )
      continue;
    const items = grouped.get(s.id) || [];
    if (
      ![s.name, ...items.map((r) => r.title + r.day)]
        .join(" ")
        .toLowerCase()
        .includes(q)
    )
      continue;
    button(
      $("sources"),
      "#" +
        s.id +
        " · " +
        s.name +
        " · " +
        s.channel +
        "\n" +
        (items[0]?.title || ""),
      () => detail(s.id),
    );
  }
  if (!$("sources").childElementCount)
    $("sources").append(el("p", "暂无匹配资料"));
  $("agenda").replaceChildren();
  const now = new Date(state.today + "T00:00:00Z"),
    monday = new Date(now);
  monday.setUTCDate(now.getUTCDate() - ((now.getUTCDay() + 6) % 7));
  const end = new Date(monday);
  end.setUTCDate(end.getUTCDate() + 6);
  const iso = (d) => d.toISOString().slice(0, 10);
  for (const r of [...state.records].sort(
    (a, b) => a.day.localeCompare(b.day) || a.title.localeCompare(b.title),
  )) {
    if (!valid(r) || !["任务", "日程", "目标"].includes(r.kind)) continue;
    if ($("period").value === "selected" && r.day !== selectedDay) continue;
    if ($("period").value === "today" && r.day !== state.today) continue;
    if (
      $("period").value === "week" &&
      !(iso(monday) <= r.day && r.day <= iso(end))
    )
      continue;
    button(
      $("agenda"),
      (r.day || "日期待定") + " · " + r.title + " · " + r.state,
      () => detail(r.source),
    );
  }
  if (!$("agenda").childElementCount)
    $("agenda").append(el("p", "这个范围内还没有安排"));
  $("qqPanel").hidden = state.local && !state.qq_status;
  if (!$("memory").hidden && !state.navigating) renderMemory();
  renderPair(state);
}
function renderPair(data) {
  $("pair").hidden = data.qq_disabled;
  if (data.qq_disabled) {
    $("pairState").textContent = "云端 QQ 网关已关闭，暂不接受绑定。";
    return;
  }
  const host = state.environment === "production" ? "云端" : "本机";
  $("pairState").textContent = (data.qq_status ? host + " QQ 机器人" + data.qq_status + "。 " : "") + (data.paired
    ? "已绑定。重新绑定会替换当前账号。"
    : "尚未绑定。在机器人私聊中发送生成的口令。");
}
let pairTimer;
$("qqPanel").ontoggle = () => {
  clearInterval(pairTimer);
  if (!$("qqPanel").open) return;
  const update = () => api("/api/pair").then(renderPair).catch(() => {
    $("pairState").textContent = "无法读取绑定状态";
  });
  update();
  pairTimer = setInterval(update, 5000);
};
async function refresh(target) {
  const library = (target || viewId) === "library";
  const data = await api("/api/data?view=" + (library ? "library" : "compact"));
  state = { ...data, library, navigating: !!target };
  render();
  state.navigating = false;
}
async function enter() {
  await refresh();
  sessionStorage.setItem("myai", key);
  $("login").hidden = true;
  $("work").hidden = false;
  $("signout").hidden = false;
  $("shell").hidden = false;
  await listChats();
  tab("home");
}
async function detail(id) {
  const s = await api("/api/source/" + id);
  activeSource = id;
  $("preview").hidden = true;
  if (s.has_file && /\.(jpe?g|png|webp|gif)$/i.test(s.name)) {
    const blob = await api("/api/source/" + id + "?file=1", undefined, true);
    $("preview").src = URL.createObjectURL(blob);
    $("preview").hidden = false;
  }
  $("sourceName").textContent = "#" + id + " · " + s.name;
  $("original").textContent = s.body;
  $("download").hidden = !s.has_file;
  $("download").onclick = () =>
    run(async () => {
      const url = URL.createObjectURL(
        await api("/api/source/" + id + "?file=1", undefined, true),
      );
      const a = document.createElement("a");
      a.href = url;
      a.download = s.name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    });
  $("entries").replaceChildren();
  $("original").hidden = false;
  $("forget").hidden = false;
  for (const r of s.records)
    editor(r, s.review[r.id]);
  if (!$("detail").open) $("detail").showModal();
}
async function upload(f) {
  if (!f) return;
  const body = new FormData();
  body.append("file", f);
  const r = await api("/api/upload", body);
  await refresh();
  if (viewId === "library") {
    const id = r.reply.match(/#(\d+)/);
    if (id) await detail(Number(id[1]));
    else alert(r.reply);
  } else {
    if (viewId === "home") await openChat();
    formatAnswer(bubble(""), r.message || r.reply);
  }
  $("upload").value = "";
}
$("drop").ondragover = (e) => e.preventDefault();
$("drop").ondrop = (e) => {
  e.preventDefault();
  run(() => upload(e.dataTransfer.files[0]));
};
$("upload").onchange = (e) => run(() => upload(e.target.files[0]));
$("auth").onsubmit = (e) => {
  e.preventDefault();
  key = $("key").value.trim();
  run(enter);
};
$("signout").onclick = () => {
  sessionStorage.clear();
  location.reload();
};
$("close").onclick = () => $("detail").close();
$("search").oninput = render;
$("period").onchange = render;
$("pair").onclick = () =>
  run(async () => {
    $("pairCode").textContent = (await api("/api/pair", {})).reply;
  });
setupWorkspace();
document.querySelectorAll("[data-tab]").forEach(
  (b) =>
    (b.onclick = () =>
      run(async () => {
        if (running) throw Error("请等待回答完成，或点击停止");
        await refresh(b.dataset.tab);
        if (b.dataset.tab === "chat" && !running) await openChat(sessionId);
        else tab(b.dataset.tab);
      })),
);
setupMemory();
$("detail").onclose = () => {
  if ($("preview").src) URL.revokeObjectURL($("preview").src);
  $("preview").hidden = true;
};
if (key) run(enter);
