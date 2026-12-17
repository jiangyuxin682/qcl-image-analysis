"use strict";
const $ = id => document.getElementById(id);
let token, total, base, lastSettings, busy = false, stop = false, revision = 0;
const counts = new Map();
const index = () => Number($("frame").value) - 1;

async function request(action, data) {
  const response = await fetch("/" + action, {
    method: "POST", headers: {"X-QCL": "tracking", "X-Stack":token || ""},
    body: data instanceof File ? data : JSON.stringify({token, index:index(), ...data})
  });
  if (!response.ok) throw new Error(await response.text());
  return response.headers.get("Content-Type").includes("json") ? response.json() : response.blob();
}

function controls() {
  const locked = busy || Boolean(pending);
  for (const id of ["params","file","frame","jump","mode","compare"]) $(id).disabled = locked;
  $("maskFile").disabled = locked || !token;
  editControls();
  qcControls(locked);
  $("prev").disabled = locked || !index();
  $("next").disabled = locked || index() >= total - 1;
  $("save").disabled = locked || !counts.has(index());
  $("original").disabled = $("saveAll").disabled = locked || counts.size !== total;
  $("progress").value = counts.size;
  if (!busy && token) $("status").textContent = counts.size + " / " + total + " segmented";
}

async function task(label, fn) {
  if (busy) return;
  busy = true;
  $("message").textContent = "";
  $("status").textContent = label;
  controls();
  try {
    await fn();
  } catch (error) {
    if (label.startsWith("Checking temporal")) $("qcStatus").textContent = "Scan failed. See message above.";
    $("message").textContent = error.message;
    $("message").scrollIntoView({block:"nearest"});

    if (!token) $("status").textContent = "Waiting for data";
  } finally {
    busy = false;
    $("stop").hidden = true;
    controls();
  }
}

const panes = [$("before"), $("center"), $("after")];
const pictures = new Map(), historyByFrame = new Map();
const tools = {
  pan: ["Pan", "Scroll to zoom. Drag to pan. Zoom and position stay linked across frames."],
  split: ["Split", "Drag a cut from outside to outside across one mask."],
  merge: ["Merge", "Click inside two masks to give both the first label."],
  delete: ["Delete", "Click inside the mask to remove."],
  draw: ["Draw", "Drag around a new cell on empty background. Release to close the outline."],
  watershed: ["Watershed", "Click a merged mask to suggest two cells using shape and image gradients."],
  seeds: ["Two seeds", "Click two cell centers inside one merged mask to guide watershed."]
};
let tool = "pan", points = [], drag, pending, previewImage, width, height;
let scale = 1, cx = .5, cy = .5;

function editControls() {
  const state = historyByFrame.get(index());
  const locked = busy || Boolean(pending);
  $("undo").disabled = locked || !state?.undo;
  $("redo").disabled = locked || !state?.redo;
  $("reset").disabled = locked || !state?.changed;
  $("apply").disabled = busy || !pending;
  $("pending").hidden = !pending;
  $("cancel").disabled = busy || (!pending && !points.length && !drag);
  for (const b of $("tools").children) {
    b.disabled = locked || (b.dataset.tool !== "pan" && !counts.has(index()));
    b.setAttribute("aria-pressed", String(b.dataset.tool === tool));
  }
  $("center").classList.toggle("editable", tool !== "pan" && !pending);
  $("guide").textContent = tools[tool][1] + (points.length === 1 && !drag ? " Select the second point." : "");
}

function geometry(canvas) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  const ratio = Math.min(w / width, h / height) * scale;
  return {w,h,ratio,x:w/2-cx*width*ratio,y:h/2-cy*height*ratio};
}

function paint() {
  if (!width) return;
  $("zoom").textContent = Number(scale.toFixed(2)) + "×";
  const main = geometry($("center"));
  if (!main.ratio) return;
  const mx = Math.min(.5,main.w/(2*width*main.ratio));
  const my = Math.min(.5,main.h/(2*height*main.ratio));
  cx = Math.max(mx,Math.min(1-mx,cx));
  cy = Math.max(my,Math.min(1-my,cy));
  for (const canvas of panes) {
    if (canvas.parentElement.hidden) continue;
    const g = geometry(canvas), dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(g.w*dpr);
    canvas.height = Math.round(g.h*dpr);
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr,dpr);
    ctx.imageSmoothingEnabled = false;
    const active = canvas === $("center");
    const pic = active && previewImage ? previewImage : pictures.get(canvas);
    if (pic) ctx.drawImage(pic,g.x,g.y,width*g.ratio,height*g.ratio);
    const item=events[activeEvent];
    if (item?.index===index() && pic && !previewImage) {
      const [x,y,r,b]=item.box;
      ctx.strokeStyle="#ffbd47";
      ctx.lineWidth=2;
      ctx.strokeRect(g.x+(x-2)*g.ratio,g.y+(y-2)*g.ratio,(r-x+4)*g.ratio,(b-y+4)*g.ratio);
    }
    if (!active || !points.length || previewImage) continue;
    ctx.strokeStyle = "#ffba34";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    for (const [x,y] of points) ctx.lineTo(g.x+(x+.5)*g.ratio,g.y+(y+.5)*g.ratio);
    ctx.stroke();
    if (points.length <= 2) for (const [x,y] of points) {
      ctx.beginPath();
      ctx.arc(g.x+(x+.5)*g.ratio,g.y+(y+.5)*g.ratio,5,0,Math.PI*2);
      ctx.stroke();
    }
  }
}

function zoom(factor, canvas=$("center"), e) {
  const g = geometry(canvas), rect = canvas.getBoundingClientRect();
  const next = Math.min(24, Math.max(1, scale*factor));
  if (e && g.ratio) {
    cx += (e.clientX-rect.left-g.w/2)*(1-scale/next)/(width*g.ratio);
    cy += (e.clientY-rect.top-g.h/2)*(1-scale/next)/(height*g.ratio);
  }
  scale = next;
  paint();
}
$("plus").onclick = () => zoom(1.5);
$("minus").onclick = () => zoom(1/1.5);
$("fit").onclick = () => { scale=1; cx=cy=.5; paint(); };
new ResizeObserver(paint).observe($("center"));

function pixel(e) {
  const canvas = $("center"), rect = canvas.getBoundingClientRect(), g = geometry(canvas);
  const x = Math.floor((e.clientX-rect.left-g.x)/g.ratio);
  const y = Math.floor((e.clientY-rect.top-g.y)/g.ratio);
  return x>=0 && x<width && y>=0 && y<height ? [x,y] : null;
}
function clearDraft() {
  pending = previewImage = drag = null;
  points = [];
}
function selectTool(name) {
  clearDraft();
  tool = name;
  controls();
  paint();
}
for (const [name,[label]] of Object.entries(tools)) {
  const b = document.createElement("button");
  b.className = "secondary";
  b.textContent = label;
  b.dataset.tool = name;
  b.onclick = () => selectTool(name);
  $("tools").append(b);
}
$("cancel").onclick = () => selectTool(tool);

async function bitmap(blob) {
  const img = new Image();
  img.src = URL.createObjectURL(blob);
  try { await img.decode(); return img; }
  finally { URL.revokeObjectURL(img.src); }
}

function proposeEdit() {
  const edit = {action:tool,points};
  task("Preparing preview…", async () => {
    points = [];
    paint();
    previewImage = await bitmap(await request("edit", {...edit,preview:true}));
    pending = edit;
    $("proposal").textContent = tools[tool][0] + " on frame " + (index()+1);
    paint();
  });
}

function commit(edit) {
  task("Updating masks…", async () => {
    const result = await request("edit",edit);
    historyByFrame.set(index(),result);
    markEdited(index(),edit.action==="temporal");
    counts.set(index(), result.count);
    clearDraft();
    if ($("mode").value === "Original") $("mode").value = "Outline";
    await view();
  });
}
$("apply").onclick = () => commit(pending);
for (const action of ["undo","redo","reset"]) $(action).onclick = () => commit({action});

for (const canvas of panes) {
  canvas.onwheel = e => {
    e.preventDefault();
    zoom(Math.exp(-e.deltaY*.002),canvas,e);
  };
  canvas.onpointerdown = e => {
    if (busy || drag || e.button !== 0 || !pictures.has(canvas)) return;
    const pan = canvas !== $("center") || pending || tool === "pan" || e.shiftKey;
    if (!pan) {
      const p = pixel(e);
      if (!p || !counts.has(index())) return;
      points.push(p);
      if (!["split","draw"].includes(tool)) {
        if (["merge","seeds"].includes(tool) && points.length === 1) {
          paint(); editControls(); return;
        }
        proposeEdit();
        return;
      }
    }
    canvas.setPointerCapture(e.pointerId);
    drag = {id:e.pointerId, pan, x:e.clientX, y:e.clientY, cx, cy};
    editControls();
  };
  canvas.onpointermove = e => {
    if (drag?.id !== e.pointerId) return;
    if (drag.pan) {
      const g = geometry(canvas);
      cx = drag.cx - (e.clientX-drag.x)/(width*g.ratio);
      cy = drag.cy - (e.clientY-drag.y)/(height*g.ratio);
    } else {
      const p = pixel(e);
      if (p && (p[0] !== points.at(-1)[0] || p[1] !== points.at(-1)[1])) points.push(p);
    }
    paint();
  };
  canvas.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    const {pan} = drag;
    drag = null;
    if (!pan) {
      const end = pixel(e);
      if (end) points.push(end);
      proposeEdit();
    } else editControls();
  };
  canvas.onpointercancel = () => { if (drag && !drag.pan) points=[]; drag=null; paint(); editControls(); };
}

async function view() {
  const current = ++revision, i = index();
  clearDraft();
  if (!counts.has(i)) tool = "pan";
  controls();
  const compare = $("compare").checked;
  $("workspace").classList.toggle("compare",compare);
  $("counter").textContent = "Frame " + (i+1) + " / " + total;
  $("jump").value = i+1;
  $("count").textContent = counts.has(i) ? counts.get(i) + " masks" +
    (historyByFrame.get(i)?.changed ? " · Corrected" : "") : "Not segmented";
  pictures.clear();
  const jobs = panes.map(async (canvas,j) => {
    const k = i+j-1;
    canvas.parentElement.hidden = !compare && j !== 1;
    const valid = k>=0 && k<total;
    canvas.previousElementSibling.textContent = ["Previous","Current","Next"][j] +
      (valid ? " · "+(k+1)+(counts.has(k) ? " · "+counts.get(k)+" masks" : "") : " · unavailable");
    if (!valid || canvas.parentElement.hidden) return;
    const pic = await bitmap(await request("view", {index:k,mode:$("mode").value}));
    if (current === revision) { pictures.set(canvas,pic); paint(); }
  });
  paint();
  try { await Promise.all(jobs); }
  catch (error) { if (current === revision) $("message").textContent = error.message; }
}
$("compare").onchange = view;
$("jump").onchange = () => {
  $("frame").value = Math.max(1,Math.min(total,Math.round(Number($("jump").value))));
  view();
};
$("file").onchange = () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (!file || (counts.size && !confirm("Replace this stack and discard its masks?"))) return;
  task("Reading TIFF…", async () => {
    let data = await request("load", file);
    const zAsTime = Boolean(data.confirmZ);
    if (zAsTime) {
      if (!confirm(data.confirmZ)) {
        if (!token) $("status").textContent = "Waiting for data";
        return;
      }
      data = await request("load-z-as-time", file);
    }
    token = data.token;
    invalidateQC();
    const [n,h,w] = data.shape;
    total = n;
    width = w; height = h;
    scale = 1; cx = cy = .5;
    historyByFrame.clear();
    lastSettings = undefined;
    $("maskInfo").textContent = "Choose a matching label stack to skip segmentation.";
    base = file.name.replace(/\.tiff?$/i,"");
    $("info").textContent = [file.name, n+" frames", w+" × "+h+" px", data.dtype].join(" · ");
    if (zAsTime) $("info").textContent += " · Z pages read as time (ZYX → TYX)";
    counts.clear();
    $("jump").max = $("progress").max = $("frame").max = n;
    $("frame").value = 1;
    $("analysis").hidden = false;
    $("detail").textContent = "Try a single frame first. Model loading may take a minute.";
    document.querySelectorAll("nav button").forEach(b => b.disabled = false);
    await view();

  });
};

$("maskFile").onchange = () => {
  const file = $("maskFile").files[0];
  $("maskFile").value = "";
  if (!file || (counts.size && !confirm("Replace all current masks and edit history?"))) return;
  task("Reading labels…", async () => {
    let data = await request("masks",file);
    if (data.confirmZ) {
      if (!confirm(data.confirmZ)) return;
      data = await request("masks-z-as-time",file);
    }
    invalidateQC();
    counts.clear();
    historyByFrame.clear();
    lastSettings = undefined;
    data.counts.forEach((count,i) => counts.set(i,count));
    $("maskInfo").textContent = file.name + " · " + total + " mask frames loaded";
    $("detail").textContent = "Imported labels · no Cellpose run needed.";
    $("mode").value = "Outline";
    await view();
    document.querySelector('[data-target="workspace"]').click();
  });
};

document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
  document.querySelector("nav .active").classList.remove("active");
  b.classList.add("active");
  $(b.dataset.target).scrollIntoView({block:"start"});
});
$("frame").oninput = $("mode").onchange = view;
$("prev").onclick = () => { $("frame").stepDown(); view(); };
$("next").onclick = () => { $("frame").stepUp(); view(); };
$("stop").onclick = () => { stop = true; $("stop").disabled = true; };

$("form").onsubmit = event => {
  event.preventDefault();
  const all = event.submitter === $("all");
  const settings = {};
  for (const el of $("params").elements) {
    if (el.tagName !== "BUTTON") settings[el.id] = el.type === "checkbox" ? el.checked : el.value;
  }
  const key = JSON.stringify(settings);
  if (counts.size && key !== lastSettings &&
      !confirm("Running with new settings will clear all previous masks. Continue?")) return;
  if (key === lastSettings && [...historyByFrame].some(([i,state]) => state.changed && (all || i === index())) &&
      !confirm("This will overwrite corrected masks in the requested frames. Continue?")) return;
  task("Segmenting…", async () => {
    stop = false;
    $("stop").disabled = false;
    $("stop").hidden = !all;
    const start = all ? 0 : index(), end = all ? total : start + 1;
    for (let i = start; i < end && !stop; i++) {
      $("detail").textContent = "Running " + settings.model + " · frame " + (i+1) + " / " + total;
      const result = await request("segment", {index:i, settings});
      if (events.length) invalidateQC();
      if (key !== lastSettings) {
        counts.clear();
        historyByFrame.clear();
        $("maskInfo").textContent = "Using Cellpose masks.";
      }
      historyByFrame.delete(i);
      lastSettings = key;
      counts.set(i,result.count);
      $("frame").value = i+1;
      $("detail").textContent = settings.model + " · " + result.device + " · " + result.done + " / " + total + " segmented";
      await view();
    }
    if (stop) $("detail").textContent += " · Stopped";
  });
};

function save(full,original=false) {
  task("Exporting…", async () => {
    const blob = await request("export", {full,original});
    const a = document.createElement("a");
    a.download = base + (original ? "_original_masks" : full ? "_masks" : "_mask_"+(index()+1)) + ".tif";
    a.href = URL.createObjectURL(blob);
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  });
}
$("save").onclick = () => save(false);
$("saveAll").onclick = () => save(true);

$("original").onclick = () => save(true,true);
let events = [], activeEvent = -1, scannedWindow = 0;
function qcControls(locked) {
  $("qcParams").disabled = locked;
  $("qcRun").disabled = locked || total < 2 || counts.size !== total;
  $("qcList").disabled = locked;
  $("qcBack").disabled = locked || activeEvent <= 0;
  $("qcNext").disabled = locked || activeEvent >= events.length - 1;
  const item = events[activeEvent];
  $("qcFocus").hidden = !item || item.index !== index();
  $("qcPreview").disabled = locked || !item?.points.length || Boolean(item.stale || item.applied);
  $("qcClose").disabled = locked;
}

function invalidateQC() {
  events = [];
  activeEvent = -1;
  $("qcList").hidden = $("qcFocus").hidden = true;
  $("qcStatus").textContent = "Use a complete mask stack to scan for local changes.";
  paint();
}
function describe(item) {
  const status = item.applied ? "Applied" : item.stale ? "Rescan" :
    item.strong ? "Strict match" : item.points.length ? "Split suggested" : "Review";
  return "F" + (item.index+1) + " · " + item.kind + " · " + item.previous + " → " +
    item.current + " · " + (item.change>0?"+":"") + item.change + "% · " + status;
}
function refreshEvents() {
  $("qcList").hidden = !events.length;
  $("qcEvents").replaceChildren(...events.map((item,k) => new Option(describe(item),k)));
  $("qcEvents").selectedIndex = Math.max(0, activeEvent);
  const applied = events.filter(e=>e.applied).length;
  const proposals = events.filter(e=>e.points.length && !e.applied && !e.stale).length;
  $("qcStatus").textContent = events.length + " local changes · " + proposals +
    " suggestions · " + applied + " applied" + (events.some(e=>e.stale) ? " · Rerun QC for updated matches." : "");
  const item = events[activeEvent];
  if (item) $("qcLabel").textContent = (activeEvent+1)+"/"+events.length+" · "+describe(item)+
    (item.areas ? " · Proposed areas " + item.areas.join(" / ") + " px²" : "");
}
function markEdited(i, accepted) {
  if (!events.length) return;
  for (const item of events) {
    if (Math.abs(item.index-i)<=scannedWindow) item.stale=true;
    if (item.index===i) item.applied=false;
  }
  if (accepted && events[activeEvent]) events[activeEvent].applied=true;
  refreshEvents();
}
function inspect(k) {
  if (busy || pending || !events[k]) return;
  activeEvent=k;
  const item=events[k], [x,y,r,b]=item.box;
  $("frame").value=item.index+1;
  $("compare").checked=true;
  $("mode").value="Outline";
  tool="pan";
  cx=(x+r)/(2*width); cy=(y+b)/(2*height);
  scale=Math.min(12,Math.max(1,Math.min(width/(r-x+20),height/(b-y+20))));
  refreshEvents();
  view();
  $("qcFocus").scrollIntoView({block:"start"});
}
$("qcOpen").onclick = () => inspect($("qcEvents").selectedIndex);
$("qcEvents").onchange = $("qcOpen").onclick;
$("qcBack").onclick = () => inspect(activeEvent-1);
$("qcNext").onclick = () => inspect(activeEvent+1);
$("qcClose").onclick = () => { activeEvent=-1; controls(); paint(); };
$("qcPreview").onclick = () => {
  const item=events[activeEvent];
  if (item.index !== index() || item.stale || item.applied) return;
  task("Preparing split…", async () => {
    const edit={action:"temporal",points:item.points};
    clearDraft();
    previewImage=await bitmap(await request("edit",{...edit,preview:true}));
    pending=edit;
    $("proposal").textContent="Temporal split · frame "+(index()+1);
    paint();
  });
};
$("qcForm").oninput = () => {
  const limit=Math.max(1,Number($("windowSize").value));
  $("persistence").max=limit;
  if (Number($("persistence").value)>limit) $("persistence").value=limit;
  $("qcMode").disabled=!$("suggest").checked;
  invalidateQC();
};
$("qcForm").onsubmit = e => {
  e.preventDefault();
  const settings={
    window:Number($("windowSize").value), margin:Number($("margin").value),
    persistence:Number($("persistence").value), overlap:Number($("overlap").value),
    decrease:Number($("decrease").value), exclude_edges:$("excludeEdges").checked,
    gaps:$("gaps").checked, increases:$("increases").checked, suggest:$("suggest").checked
  };
  const auto=settings.suggest && $("qcMode").value==="auto";
  if (auto && !confirm("Apply strict two-cell splits across the stack? You can undo each affected frame.")) return;
  task("Checking temporal consistency…",async()=>{
    invalidateQC();
    $("qcStatus").textContent="Checking "+total+" frames…";
    const result=await request("temporal",{settings,auto});
    events=result.issues;
    scannedWindow=settings.window;
    for (const [key,state] of Object.entries(result.updates)) {
      counts.set(Number(key),state.count);
      historyByFrame.set(Number(key),state);
      for (const item of events) if (!item.applied && Math.abs(item.index-Number(key))<=scannedWindow) item.stale=true;
    }
    events.sort((a,b)=>Number(!a.points.length)-Number(!b.points.length) || a.index-b.index);
    refreshEvents();
    if (auto) await view();
    $("qcStatus").scrollIntoView({block:"nearest"});
  });
};

fetch("/editor-version").then(r => r.json()).then(data => {
  if (data.version !== 2) throw new Error("Version mismatch");
  controls();
}).catch(() => {
  $("message").textContent = "This server predates temporal QC. Start the updated app_tracking.py and use the URL printed in Terminal.";
});
