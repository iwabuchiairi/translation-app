// かざして学ぶ辞書：画面の動き。外部のライブラリは使わない。
"use strict";

const $ = (id) => document.getElementById(id);
const pct = (x) => `${Math.round((x || 0) * 100)}%`;
let optionsLoaded = false;
let busy = false;
let snapId = null;

async function post(path, body) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : "{}",
  });
  return r.json();
}

function renderResult(r, frozen, threshold) {
  const card = $("card");
  card.dataset.status = r.status;
  if (r.status === "ok") {
    $("state-label").textContent = frozen ? "判定した結果" : "見えているもの";
    $("ja").textContent = r.ja;
    $("en").textContent = r.en;
    $("detail").textContent = r.detail_ja ? `くわしく：${r.detail_ja}（${r.detail_en}）` : "";
  } else if (r.status === "unknown") {
    $("state-label").textContent = "自信がありません";
    $("ja").textContent = "わからない";
    $("en").textContent = "";
    const c = r.candidates[0];
    $("detail").textContent = c ? `いちばん近いのは「${c.ja}」（${pct(c.score)}）` : "";
  } else {
    $("state-label").textContent = "待っています";
    $("ja").textContent = "—";
    $("en").textContent = "";
    $("detail").textContent = "";
  }
  $("fill").style.width = pct(r.score);
  $("mark").style.left = pct(threshold);
  $("score").textContent = r.status === "none" ? "" :
    `確信度 ${pct(r.score)}（境目 ${pct(threshold)}）・前処理 ${r.preprocess_ms} ms・推論 ${r.infer_ms} ms`;

  const ol = $("cands");
  ol.replaceChildren(...(r.candidates || []).map((c) => {
    const li = document.createElement("li");
    const w = document.createElement("span");
    w.className = "w";
    w.textContent = c.ja;
    const small = document.createElement("small");
    small.textContent = c.en;
    w.append(small);
    const p = document.createElement("span");
    p.className = "p";
    p.textContent = pct(c.score);
    const bar = document.createElement("div");
    bar.className = "bar";
    const i = document.createElement("i");
    i.style.width = pct(c.score);
    bar.append(i);
    li.append(w, p, bar);
    return li;
  }));
}

function renderStatus(s) {
  const e = s.egress;
  const net = $("net");
  const mode = e.policy === "block" ? "止める" : "記録のみ";
  net.dataset.level = e.count === 0 ? "ok" : "bad";
  $("net-text").textContent = `外部通信の試み：${e.count}件（アプリ内・${mode}）`;
  net.title = e.count ? e.recent.map((r) => `${r.event} → ${r.target}`).join("\n")
    : "このアプリの Python からの、ローカル以外への通信の試み。OS全体の確認はフェーズ5で行う。";

  const m = s.metrics;
  $("m-infer").textContent = m.infer_ms.avg == null ? "—"
    : `平均 ${m.infer_ms.avg} ms / 95% ${m.infer_ms.p95} ms`;
  $("m-temp").textContent = m.cpu_temp_c == null ? "—" : `${m.cpu_temp_c} ℃`;
  $("m-mem").textContent = `${m.rss_mb} MB`;
  const sp = s.speech;
  const playing = sp.speaking ? "（読み上げ中）" : "";
  $("m-speech").textContent = `日本語：${sp.ja} / 英語：${sp.en} / 再生：${sp.player}${playing}`;
  $("m-cam").textContent = s.camera.error ? `${s.camera.source}：${s.camera.error}` : s.camera.source;
  $("m-model").textContent = `${s.model.name}（${s.model.labels}語）`;
}

function renderOptions(o) {
  $("opt-auto").checked = o.auto_speak;
  $("opt-group").checked = o.use_group;
  $("opt-th").value = o.threshold;
  $("th-out").textContent = pct(o.threshold);
  document.querySelector(".roi").style.height = `${o.roi * 100}%`;
}

function setFrozen(frozen) {
  $("viewport").classList.toggle("frozen", frozen);
  $("frozen-badge").hidden = !frozen;
  $("btn-resume").hidden = !frozen;
  $("snap").hidden = !frozen;
  $("live").style.visibility = frozen ? "hidden" : "visible";
}

async function tick() {
  try {
    const s = await (await fetch("/api/state")).json();
    const frozen = !!s.frozen;
    if (frozen && s.frozen.frame_id !== snapId) {
      snapId = s.frozen.frame_id;
      $("snap").src = `/snapshot.jpg?t=${snapId}`;
    }
    if (!frozen) snapId = null;
    setFrozen(frozen);
    renderResult(frozen ? s.frozen : s.live, frozen, s.options.threshold);
    renderStatus(s);
    if (!optionsLoaded) {
      renderOptions(s.options);
      optionsLoaded = true;
    }
  } catch (err) {
    $("net-text").textContent = "アプリにつながりません";
  } finally {
    setTimeout(tick, 400);
  }
}

async function identify() {
  if (busy) return;
  busy = true;
  $("btn-identify").disabled = true;
  try {
    const r = await post("/api/identify");
    snapId = r.frame_id;
    $("snap").src = `/snapshot.jpg?t=${snapId}`;
  } finally {
    busy = false;
    $("btn-identify").disabled = false;
  }
}

$("btn-identify").addEventListener("click", identify);
$("btn-speak").addEventListener("click", () => post("/api/speak"));
$("btn-resume").addEventListener("click", () => post("/api/resume"));
$("opt-auto").addEventListener("change", (e) => post("/api/options", { auto_speak: e.target.checked }));
$("opt-group").addEventListener("change", (e) => post("/api/options", { use_group: e.target.checked }));
$("opt-th").addEventListener("input", (e) => { $("th-out").textContent = pct(+e.target.value); });
$("opt-th").addEventListener("change", (e) => post("/api/options", { threshold: +e.target.value }));
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !(e.target instanceof HTMLInputElement)) {
    e.preventDefault();
    identify();
  } else if (e.code === "Escape") {
    post("/api/resume");
  }
});

// 映像が途切れたら、つなぎ直す
$("live").addEventListener("error", () => setTimeout(() => { $("live").src = `/stream.mjpg?t=${Date.now()}`; }, 1000));

tick();
