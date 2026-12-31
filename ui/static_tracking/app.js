"use strict";
const $ = id => document.getElementById(id);
const integrated = location.pathname === "/segmentation";
const dataset = new URLSearchParams(location.search).get("dataset") || "default";
let snapshot, current, project;
let evidence={}, pendingProcessingZip;
const comparisonControls=["enhancedMode","differenceCheck","blendCheck","recoverCheck","autoQuality","reviewOrder"];
const comparisonBand=()=>["difference","blend"].includes(bandMode);
let token, total, base, lastSettings, busy = false, stop = false, revision = 0;
const counts = new Map();
const index = () => Number($("frame").value) - 1;

async function request(action, data) {
  const path = integrated ? "/api/segmentation/" + action + "?" + new URLSearchParams({dataset}) : "/" + action;
  const response = await fetch(path, {
    method: "POST", headers: {"X-QCL": "tracking", "X-Stack":token || ""},
    body: data instanceof File ? data : JSON.stringify({token, index:index(), ...data})
  });
  if (!response.ok) throw new Error(integrated ? (await response.json()).error : await response.text());
  return response.headers.get("Content-Type").includes("json") ? response.json() : response.blob();
}

function controls() {
  const locked = busy || Boolean(pending);
  cellQC.lock(locked);
  $("enhanced").disabled=locked;
  $("saveImage").disabled=$("saveMovie").disabled=locked||!token;
  $("flagMode").disabled=locked||!counts.has(index())||comparisonBand()||["Static","Before edits"].includes($("mode").value);
  $("saveBar").hidden=!counts.size;
  for (const id of ["params","file","frame","jump","mode","compare"]) $(id).disabled = locked;
  $("processingSource").disabled = locked;
  $("maskFile").disabled = locked || !token;
  $("staticView").disabled = $("staticSave").disabled = locked;
  $("staticControls").disabled = locked || counts.size > 0;
  $("staticLock").hidden = !counts.size;
  if (counts.size || $("mode").value !== "Static") $("staticEdit").checked=false;
  $("staticView").textContent=$("mode").value==="Static" ? "Hide map" : "Show map";
  editControls();
  qcControls(locked);
  $("prev").disabled = locked || !index();
  $("next").disabled = locked || index() >= total - 1;
  $("save").disabled = locked || (!$("output").value.toLowerCase().includes("frame") ? counts.size !== total : !counts.has(index()));
  $("progress").value = counts.size;
  if (!busy && token) $("status").textContent = counts.size + " / " + total + " segmented";
  window.gt?.controls(locked);
}

async function task(label, fn) {
  if (busy) return;
  pauseLoop();
  busy = true;
  $("message").textContent = "";
  $("status").textContent = label;
  controls();
  try {
    await fn();
  } catch (error) {
    if (label.startsWith("Checking temporal") || $("qcStatus").textContent==="Checking masks…") $("qcStatus").textContent = "Scan failed. See message above.";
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
let maskLocks=[];
const tools = {
  pan: ["Pan", "Scroll to zoom. Drag to pan. Zoom and position stay linked across frames."],
  propagate: ["Propagate · P", "Click a corrected cell to lock it or preview nearby frames with SAM 3.1. Merge disconnected regions first if they belong to one cell."],
  split: ["Split", "Drag a cut from outside to outside across one mask."],
  merge: ["Merge", "Click two masks to give them one label. Disconnected regions stay separate with no artificial bridge."],
  delete: ["Delete", "Click inside the mask to remove."],
  draw: ["Draw", "Drag around a new cell on empty background. Release to close the outline."],
  watershed: ["Watershed", "Click a merged mask to suggest two cells using shape and image gradients."],
  peak:["Add peak · A","Click an isolated signal to detect its boundary."],
  three:["Three seeds","Click three centers inside one connected mask."],
  paint:["Brush +","Start inside a mask and paint over empty pixels."],
  erase:["Brush −","Start inside a mask and erase along the stroke."],
  seeds: ["Two seeds", "Click two cell centers inside one merged mask to guide watershed."]
};
let tool = "pan", points = [], drag, pending, previewImage, width, height;
let scale = 1, cx = .5, cy = .5;
let flipH=false,flipV=false,flagging=false,priorView=null;
function orientation(horizontal,vertical){
  flipH=horizontal;flipV=vertical;
  $("viewer").style.setProperty("--mirror-x",flipH?-1:1);
  $("viewer").style.setProperty("--mirror-y",flipV?-1:1);
  $("flipH").setAttribute("aria-pressed",String(flipH));
  $("flipV").setAttribute("aria-pressed",String(flipV));
}
$("flipH").onclick=()=>{orientation(!flipH,flipV);scheduleSave();};
$("flipV").onclick=()=>{orientation(flipH,!flipV);scheduleSave();};

// Canvas, labels, strokes and previews share the same transform. All editor
// operations, including zoom and drag, continue to use acquisition coordinates.
function canvasPoint(e,canvas){
  const rect=canvas.getBoundingClientRect();
  return [flipH?rect.right-e.clientX:e.clientX-rect.left,
          flipV?rect.bottom-e.clientY:e.clientY-rect.top];
}
function setFlagMode(on,hint=""){
  flagging=on;
  $("flagMode").setAttribute("aria-pressed",String(on));
  $("flagHint").hidden=!on&&!hint;
  $("flagHint").textContent=hint||"Click a mask to add it to Review. Press F or Esc to cancel.";
  $("center").classList.toggle("flagging",on);
}
$("flagMode").onclick=()=>{
  if(!flagging){pauseLoop();selectTool("pan");}
  setFlagMode(!flagging);
};
function flagCell(cell){
  if(!cell?.id){setFlagMode(true,"No mask here. Click inside an outline or press Esc.");return;}
  const i=index(),box=cell.box;
  const prior=events.find(e=>e.flagged&&e.index===i&&needsReview(e)&&e.box.every((n,j)=>n===box[j]));
  if(!prior){
    events.push({index:i,kind:"Manual flag",flagged:true,box,points:[],mask_id:cell.id,queue:"edits"});
    reviewInverse=null;
    if(!selected())$("filter").value="review";
    refreshEvents();scheduleSave();
  }
  setFlagMode(false,"F"+(i+1)+" · Mask "+cell.id+(prior?" already in Review":" added to Review")+" · Flagged by me");
}
function flagAt(point){
  task("Finding mask…",async()=>flagCell(await request("mask-info",{point})));
}

function editControls() {
  const state = historyByFrame.get(index());
  const readOnly = window.gt?.previewOnly();
  const locked = busy || Boolean(pending) || readOnly;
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
  $("center").classList.toggle("editable", (tool !== "pan" && !pending) || $("staticEdit").checked);
  $("guide").textContent = readOnly ? "Return to F1 to edit masks." : tools[tool][1] + (points.length && !drag ? " Select the next center." : "");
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
  repaintStrip();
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
    if(pic && !previewImage && $("mode").value==="Outline")window.gt?.labels(ctx,g,index()+panes.indexOf(canvas)-1);
    if ($("mode").value==="Static" && !$("uncertainPanel").hidden && !counts.size) {
      const p=$("uncertainList").selectedOptions[0].dataset;
      ctx.strokeStyle="#65e3ff";
      ctx.lineWidth=2;
      ctx.strokeRect(g.x+(Number(p.x)-3)*g.ratio,g.y+(Number(p.y)-3)*g.ratio,7*g.ratio,7*g.ratio);
    }
    const item=events[activeEvent];
    if (item?.index===index() && pic && !previewImage && $("mode").value!=="Original" && (!suggestion||active)) {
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
  const g = geometry(canvas);
  const next = Math.min(24, Math.max(1, scale*factor));
  if (e && g.ratio) {
    const [x,y]=canvasPoint(e,canvas);
    cx += (x-g.w/2)*(1-scale/next)/(width*g.ratio);
    cy += (y-g.h/2)*(1-scale/next)/(height*g.ratio);
  }
  scale = next;
  paint();
}
$("plus").onclick = () => zoom(1.5);
$("minus").onclick = () => zoom(1/1.5);
$("fit").onclick = () => { scale=1; cx=cy=.5; paint(); };
new ResizeObserver(paint).observe($("center"));

function pixel(e) {
  const canvas=$("center"),g=geometry(canvas);
  const [u,v]=canvasPoint(e,canvas);
  const x=Math.floor((u-g.x)/g.ratio);
  const y=Math.floor((v-g.y)/g.ratio);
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
  b.onclick = () => openTool(name);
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
  const edit = {action:tool,points,spots:{sensitivity:Number($("spotSigma").value),maximum:Number($("spotArea").value),invert:$("invert").checked}};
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
    const result = await confirmedRequest(extra=>request("edit",{...edit,...extra}));
    if(!result)return;
    cellQC.invalidate();
    undoTarget=edit.review?index():null;
    historyByFrame.set(index(),result);
    const previous=related(),pos=visible.indexOf(previous[0]);
    // Restore the exact review state for an immediate reversal. A new
    // decision or a rescan invalidates this shortcut, never other frames.
    const reverse=reviewInverse?.index===index()&&reviewInverse.action===edit.action;
    const prior=events.map(e=>({...e}));
    if(reverse){
      events=reviewInverse.events;
      refreshEvents();
    }else markEdited(index(),{...edit,box:result.box});
    reviewInverse={index:index(),action:edit.action==="undo"?"redo":"undo",events:prior};
    counts.set(index(), result.count);
    clearDraft();
    $("mode").value = "Outline";
    bandMode=$("viewBand").value="";
    scheduleSave();
    await window.gt?.refresh();
    if(edit.review || (selected()?.manual && selected().applied && !["reset","undo","redo"].includes(edit.action) && !prior[activeEvent]?.applied)){
      setTimeout(()=>finishDecision(previous,pos,true),0);
    }else await view();
  });
}
$("apply").onclick = () => commit(pending);
$("undoAccepted").onclick=()=>{
  if(undoTarget==null||pending||busy)return;
  $("frame").value=undoTarget+1;
  activeEvent=-1;
  commit({action:"undo"});
};
for (const action of ["undo","redo","reset"]) $(action).onclick = () => commit({action});

for (const canvas of panes) {
  canvas.onwheel = e => {
    e.preventDefault();
    zoom(Math.exp(-e.deltaY*.002),canvas,e);
  };
  canvas.onpointerdown = e => {
    if (playing){pauseLoop();view();return;}
    if (busy || drag || e.button !== 0 || !pictures.has(canvas)) return;
    if(canvas===$("center")&&!pending&&!e.shiftKey&&window.gt?.intercept(pixel(e)))return;
    if(canvas===$("center") && flagging && !e.shiftKey){
      const point=pixel(e);if(point)flagAt(point);
      return;
    }
    if(canvas===$("center") && cellQC.isOverlay() && !e.shiftKey && tool==="pan"){
      const point=pixel(e);
      if(point)cellQC.inspectPoint(point);
      return;
    }
    if (canvas === $("center") && $("staticEdit").checked && !e.shiftKey) {
      const point = pixel(e);
      if (point) changeStatic("point", point);
      return;
    }
    const pan = canvas !== $("center") || pending || tool === "pan" || e.shiftKey;
    if (!pan) {
      const p = pixel(e);
      if (!p || !counts.has(index())) return;
      if(tool==="propagate"){selectSeed(p);return;}
      points.push(p);
      if (!["split","draw","paint","erase"].includes(tool)) {
        if ((["merge","seeds"].includes(tool) && points.length === 1)||(tool==="three"&&points.length<3)) {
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
      cx = drag.cx - (flipH?-1:1)*(e.clientX-drag.x)/(width*g.ratio);
      cy = drag.cy - (flipV?-1:1)*(e.clientY-drag.y)/(height*g.ratio);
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
  window.gt?.frame(i);
  setFlagMode(false);
  const legend={
    Confidence:"Agreement · Green ≥ 0.85 · Amber 0.70–0.85 · Red < 0.70 · Purple unmatched",
    Disagreement:"Only uncertain outlines · Amber medium · Red low · Purple unmatched",
    Missing:"Blue shows two-sided 1555 − 1502 candidates before review. Existing outlines are gold.",
    Hollows:"Gold crosses mark internal dark regions at both 1555 and 1658. Nuclear identity is unconfirmed. Missing crosses do not lower QC."
  }[$("mode").value];
  $("agreementLegend").hidden=!legend&&!comparisonBand();
  $("agreementLegend").textContent=legend||"Comparison prediction only. Return to 1555 to edit primary masks.";
  if(legend||comparisonBand())tool="pan";
  if(cellQC.isOverlay()){tool="pan";activeEvent=-1;}
  if(!selected()&&priorView){
    ({cx,cy,scale}=priorView);
    $("compare").checked=priorView.compare;
    priorView=null;
  }
  $("workspace").classList.toggle("focus",!!selected());
  $("mode").querySelector('option[value="Quality"]')?.toggleAttribute("disabled",!!selected());
  cellQC.updateView();
  clearDraft();
  if (!counts.has(i)) tool = "pan";
  controls();
  const e=selected();
  suggestion=null;
  const suggest=e?.index===i&&e.points.length&&!e.applied&&!e.stale&&!e.dismissed&&
    !bandMode&&!playing&&tool==="pan"&&$("mode").value==="Outline"&&$("compare").checked;
  const compare=$("compare").checked&&!playing;
  if(!e)$("strip").replaceChildren();
  qcControls(busy||!!pending);
  $("workspace").classList.toggle("compare",compare);
  $("counter").textContent = "Frame " + (i+1) + " / " + total;
  if (snapshot) $("counter").textContent += " · " + snapshot.frames[i].pattern;
  $("jump").value = i+1;
  $("count").textContent = counts.has(i) ? counts.get(i) + " masks" +
    (historyByFrame.get(i)?.changed ? " · Corrected" : "") : "Not segmented";
  const protectedHere=maskLocks.filter(([j])=>i===j).length;
  if(protectedHere)$("count").textContent+=" · "+protectedHere+" locked";
  $("lockInfo").hidden=!maskLocks.length;
  $("lockInfo").textContent="Locked masks · "+maskLocks.map(([j,k])=>"F"+(j+1)+" #"+k).join(", ")+". Press P and click a cell to unlock.";
  pictures.clear();
  const jobs = panes.map(async (canvas,j) => {
    const k = suggest?i:i+j-1;
    canvas.parentElement.hidden = !compare && j !== 1;
    const valid = k>=0 && k<total;
    canvas.previousElementSibling.textContent = ["Previous","Current","Next"][j] +
      (valid ? " · "+(k+1)+(counts.has(k) ? " · "+counts.get(k)+" masks" : "") : " · unavailable");
    if(suggest)canvas.previousElementSibling.textContent=["Image · F"+(i+1),"Current outline","Suggested · "+editNames[e.action]][j];
    if (!valid || canvas.parentElement.hidden) return;
    const pic=suggest&&j===2?await bitmap(await request("edit",{index:i,action:e.action,points:e.points,preview:true})):
        await displayFrame(k,suggest&&j===0?"Original":$("mode").value);
    if(current===revision&&suggest&&j===2){suggestion=pic;qcControls(busy||!!pending);}
    if (current === revision) { pictures.set(canvas,pic); paint(); }
  });
  paint();
  try { await Promise.all([...jobs,filmStrip(current)]); }
  catch (error) { if (current === revision) $("message").textContent = error.message; }
}
$("compare").onchange = ()=>{savePosition();view();};
$("jump").onchange = () => {
  pauseLoop();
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
    await openStack(data, file.name, zAsTime);
  });
};

function showStatic(info) {
  $("staticPanel").hidden=!integrated;
  const uncertain=info.uncertain || [];
  $("staticTitle").textContent="Static artefacts · "+info.regions+(info.regions===1 ? " region" : " regions")+
    (uncertain.length ? " · "+uncertain.length+" uncertain" : "")+(info.enabled ? "" : " · off");
  $("uncertainPanel").hidden=!uncertain.length;
  $("uncertainList").replaceChildren(...uncertain.map(p=>{
    const option=new Option("("+p.x+", "+p.y+") · "+p.hits+"/"+total+" frames · "+(p.bands.length+1)+" bands",p.id);
    option.dataset.x=p.x; option.dataset.y=p.y;
    return option;
  }));
  $("staticEnabled").checked=info.enabled;
  const source=info.manual ? "Custom map" : total<12 ? "Auto detection needs 12 frames" :
    (info.basis==="raw" ? "Raw intensity" : "Selected stage")+" · "+info.bands.join(", ")+" cm⁻¹";
  $("staticInfo").textContent=source+" · "+info.pixels+" pixels ("+(100*info.pixels/(width*height)).toFixed(2)+"%). "+
    (info.skipped.length ? "Skipped unmatched bands "+info.skipped.join(", ")+". " : "")+
    (info.refined ? info.refined+" confirmed after segmentation. " : "")+
    (info.warning || "Orange marks possible fixed defects. Correction preserves the original data and excludes marked pixels from signal TIFFs.");
}
function changeStatic(action, point, file) {
  task("Updating static map…",async()=>{
    let data;
    try {
      data=file ? await request("static-import",file) : await request("static",{action,point,candidate:Number($("uncertainList").value)});
    } catch (error) {
      if (action==="toggle") $("staticEnabled").checked=!$("staticEnabled").checked;
      throw error;
    }
    token=data.token;
    showStatic(data.static);
    $("mode").value="Static";
    await view();
  });
}
$("staticView").onclick=()=>{
  $("mode").value=$("mode").value==="Static" ? "Outline" : "Static";
  view();
};
$("staticPanel").ontoggle=()=>{
  if (!$("staticPanel").open) { $("staticEdit").checked=false; editControls(); }
};
$("staticEdit").onchange=()=>{ $("mode").value="Static"; view(); };
$("staticEnabled").onchange=()=>changeStatic("toggle");
$("staticReset").onclick=()=>changeStatic("reset");
$("confirmStatic").onclick=()=>changeStatic("confirm");
$("keepStatic").onclick=()=>changeStatic("keep");
$("findStatic").onclick=$("uncertainList").onchange=()=>{
  const p=$("uncertainList").selectedOptions[0].dataset;
  cx=(Number(p.x)+.5)/width; cy=(Number(p.y)+.5)/height;
  scale=Math.min(12,Math.max(1,Math.min(width,height)/36));
  $("mode").value="Static";
  view();
};
$("staticLoad").onclick=()=>$("staticFile").click();
$("staticFile").onchange=()=>{
  const file=$("staticFile").files[0];
  $("staticFile").value="";
  if (file && confirm("Use this map only if the crop and pixel coordinates match. Replace the current map?"))
    changeStatic("import",null,file);
};
$("staticSave").onclick=()=>task("Exporting map…",async()=>download(await request("static-export",{}),"_static.tif"));

function comparisonInputs(){
  if(!integrated||!evidence.eligible||$("enhancedMode").value!=="enhanced")return [];
  return ["difference","blend"].filter(name=>evidence[name]&&$(name+"Check").checked);
}
function updateEvidence(info=evidence){
  evidence=info||{};
  const eligible=integrated&&!!evidence.eligible, enhanced=$("enhancedMode").value==="enhanced";
  $("enhanced").hidden=!eligible;
  $("enhancedOptions").hidden=!eligible||!enhanced;
  $("differenceCheck").disabled=!evidence.difference;
  $("blendCheck").disabled=!evidence.blend;
  $("recoverCheck").disabled=!evidence.difference||!$("differenceCheck").checked||total<3;
  $("enhancedLink").hidden=!eligible||!enhanced||!!evidence.difference;
  $("enhancedLink").textContent=pendingProcessingZip?"Link raw folder":"Link processing ZIP";
  const names=comparisonInputs();
  const inputs=names.map(n=>n==="blend"?"90/10 blend":"1555 − 1502");
  $("enhancedHint").textContent=enhanced?[
    inputs.length?"1555 primary · "+inputs.join(" · ")+".":"1555 only. No comparison inputs selected or available.",
    evidence.note||(!evidence.difference?"Link the original processing ZIP for difference images.":""),
    !evidence.blend?"Aligned 1658 unavailable.":"",
    counts.size&&!lastSettings?"Imported masks · model comparisons unavailable.":counts.size===total?"Use Check masks to keep your outlines.":""
  ].filter(Boolean).join(" "):"Use only the selected primary image for segmentation.";
  const active=evidence.active||[];

  for(const [key,label] of [["difference","1555 − 1502 · prediction"],["blend","90/10 · prediction"]]){
    const opt=$("viewBand").querySelector('[value="'+key+'"]');
    if(active.includes(key)&&!opt)$("viewBand").add(new Option(label,key));
    if(!active.includes(key)&&opt){if(bandMode===key)bandMode=$("viewBand").value="";opt.remove();}
  }
  $("viewBand").hidden=$("viewBand").options.length<2;
  for(const [key,label] of [["Confidence","Segmentation confidence"],["Disagreement","Segmentation disagreement"],["Missing","Missing cell candidates"],["Hollows","Nuclear candidates · experimental"]]){
    const opt=$("mode").querySelector('[value="'+key+'"]');
    const show=key==="Hollows"?evidence.blend:key==="Missing"?evidence.missing:active.length;
    if(show&&!opt)$("mode").add(new Option(label,key));
    if(!show&&opt){if($("mode").value===key)$("mode").value="Outline";opt.remove();}
  }
}
for(const id of comparisonControls.slice(0,-1))$(id).onchange=()=>{
  updateEvidence();
  if(counts.size)$("qcStatus").textContent="Run Check masks to apply comparison settings without re-segmenting.";
  scheduleSave();
};
$("enhancedLink").onclick=()=>pendingProcessingZip?$("relink").click():$("spectraFile").click();
async function openStack(data, name, zAsTime=false) {
    window.gt?.reset(data);
    clearTimeout(autosaveTimer);autosaveTimer=null;localRevision=null;saveVersion++;
    token = data.token;
    snapshot = data.source;decisions=[];
    cellQC.reset(data);
    updateWarning();
    invalidateQC();
    tool="pan";bandMode="";
    $("viewBand").replaceChildren(new Option(snapshot?.wavenumber?snapshot.wavenumber+" cm⁻¹":"Primary",""));
    if(snapshot?.aux_band)$("viewBand").add(new Option(snapshot.aux_band+" cm⁻¹ · reference","aux"));
    $("crossOption").hidden=$("viewBand").hidden=!snapshot?.aux_band;
    $("relink").hidden=!integrated||!data.relink;
    $("projectHint").textContent="Includes input images"+(snapshot?.aux_band?", "+snapshot.aux_band+" cm⁻¹ reference":"")+", masks, review and edit history. "+(snapshot?.stage==="raw"?"Selected raw crops included.":"Original raw folder stays separate.");
    $("saveStatus").textContent=$("autosave").checked?"Local autosave on":"Autosave off";
    $("zipState").textContent="";
    priorView=null;orientation(false,false);$("orientTiff").checked=false;
    $("filter").value="review";$("speed").value="2 fps";
    const [n,h,w] = data.shape;
    total = n;
    width = w; height = h;
    $("staticPanel").open=false;
    showStatic(data.static);
    scale = 1; cx = cy = .5;
    maskLocks=data.locks||[];
    historyByFrame.clear();
    lastSettings = undefined;
    $("maskInfo").textContent = "Choose a matching label stack to skip segmentation.";
    base = name.replace(/\.tiff?$/i,"");
    $("info").textContent = [name, n+" frames", w+" × "+h+" px", data.dtype].join(" · ");
    if (zAsTime) $("info").textContent += " · Z pages read as time (ZYX → TYX)";
    counts.clear();
    pendingProcessingZip=null;
    $("enhancedMode").value="enhanced";$("reviewOrder").value="smart";
    for(const id of ["differenceCheck","blendCheck","recoverCheck","autoQuality"])$(id).checked=true;
    updateEvidence(data.evidence||{});
    $("jump").max = $("progress").max = $("frame").max = n;
    $("frame").value = 1;
    $("analysis").hidden = false;
    $("detail").textContent = "Try a single frame first. Model loading may take a minute.";
    $("import").open = false;
    $("existing").hidden = false;
    $("mode").value="Outline";
    $("compare").checked=false;
    $("output").value="stack";
    $("editor").open=false;
    await view();
}

const stageLabels = {
  baseline:"Baseline-corrected absorbance", absorbance:"Absorbance",
  rolling:"Flat-field corrected", fourier:"Fourier filtered",
  reflectance:"Reflectance", raw:"Raw intensity (cropped)"
};
const selectedSource = () => $("origin").value === "zip" ? project : current;
function updateWarning() {
  $("stale").hidden = !(snapshot?.origin === "processing" && current?.version !== snapshot.version);
  if (!$("stale").hidden) $("import").open=true;
}
function showBands() {
  const bands = selectedSource()?.sources[$("stage").value] || [];
  $("band").replaceChildren(...bands.map(w => new Option(w,w)));
  if($("stage").value==="baseline"&&bands.includes(1555))$("band").value=1555;
  const pendingFolder=$("origin").value==="zip" && project && !project.hasRaw && !project.skipRaw;
  $("loadImages").disabled = !bands.length || Boolean(pendingFolder);
}
function showSources(preserveSelection=false) {
  const stage=$("stage").value, band=$("band").value;
  const zip = $("origin").value === "zip";
  $("zipPicker").hidden = !zip;
  const source = selectedSource();
  const options = Object.keys(stageLabels).filter(k => source?.sources[k]?.length);
  $("stage").replaceChildren(...options.map(k => new Option(stageLabels[k], k)));
  if (preserveSelection===true && options.includes(stage)) $("stage").value=stage;
  $("rawPrompt").hidden=!zip || !project || (project.hasRaw && !project.folder);
  if (!$("rawPrompt").hidden) {
    const canSkip=Object.keys(project.sources).length>0 && !project.folder;
    $("rawTitle").textContent=project.folder ? "Raw images verified" :
      project.skipRaw ? "Using processed images only" : "Raw images are missing from this ZIP";
    $("rawHint").textContent=project.folder ? project.inputCount+" images · "+project.folder :
      "Choose the experiment folder or its stacks folder containing pattern folders and lineScan CSVs. "+
      (canSkip ? "Raw images help detect fixed defects and reconstruct missing absorbance for Enhanced QCL." :
        "This ZIP needs the original images to reconstruct the saved stages.");
    $("chooseRaw").textContent=project.folder ? "Change folder" : "Choose raw image folder";
    $("skipRaw").hidden=!canSkip || Boolean(project.skipRaw);
  }
  $("sourceHint").textContent = zip ? (project ? project.name +
    (project.recomputed ? " · Saved stages reconstructed." : project.hasRaw && !project.folder ? " · Raw images included." : "") :
    "Choose a processing ZIP. If needed, you can link the original raw image folder here.") :
    (options.length ? "Available stages use committed numeric pixels, before display adjustments." :
    "Crop the on-MS region first, or choose Processing ZIP.");
  showBands();
  if (preserveSelection===true && source?.sources[stage]?.includes(Number(band))) $("band").value=band;
  updateWarning();
}
async function refreshSources() {
  const result = await request("sources", {});
  if (current && current.version === result.version) return;
  current = result;
  if (!project && !Object.keys(current.sources).length) $("origin").value = "zip";
  else if (!project) $("origin").value = "current";
  if ($("origin").value === "current" || !project) showSources();
  updateWarning();
}
$("origin").onchange = showSources;
$("stage").onchange = showBands;
$("projectZip").onchange = () => {
  const file = $("projectZip").files[0];
  $("projectZip").value = "";
  if (!file) return;
  if (file.size > 1024**3) { $("message").textContent = "Choose a ZIP up to 1 GiB."; return; }
  task("Validating project…", async () => {
    project = {...await request("project", file), name:file.name};
    showSources();
    $("status").textContent = project.hasRaw ? "Choose a stage and band" : "Choose raw images";
  });
};
$("skipRaw").onclick=()=>{
  project.skipRaw=true;
  showSources(true);
  $("status").textContent="Choose a stage and band";
};
$("chooseRaw").onclick=()=>task("Choosing raw images…",async()=>{
  const response=await fetch("/api/choose-folder",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
  const choice=await response.json();
  if (!response.ok) throw Error(choice.error || "Folder selection failed.");
  if (!choice.path) { $("status").textContent="Folder selection cancelled"; return; }
  $("status").textContent="Checking "+project.inputCount+" raw images…";
  const linked=await request("raw-folder",{project:project.id,path:choice.path});
  project={...linked,name:project.name};
  showSources(true);
  $("status").textContent="Choose a stage and band";
});
$("loadImages").onclick = () => {
  if (counts.size && !confirm("Replace this snapshot and discard its masks and edit history?")) return;
  const source = selectedSource(), stage = $("stage").value, band = $("band").value;
  task("Loading images, checking fixed spots and preparing comparison inputs…", async () => {
    const data = await request("load", {stage,band,version:source.version,project:source.id});
    await openStack(data, [source.name || "Current processing", stageLabels[stage], band+" cm⁻¹"].join(" · "));
    base = "QCL_"+stage+"_"+band;
    $("import").open=false;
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
    cellQC.invalidate();decisions=[];invalidateQC();
    counts.clear();
    historyByFrame.clear();
    lastSettings = undefined;
    data.counts.forEach((count,i) => counts.set(i,count));
    updateEvidence({...evidence, active:[], missing:false});
    $("output").value="stack";
    $("maskInfo").textContent = file.name + " · " + total + " mask frames loaded";
    $("detail").textContent = "Imported labels · no Cellpose run needed.";
    scheduleSave();
    $("mode").value = "Outline";
    await view();
    $("import").open=false;
  });
};

$("frame").oninput = ()=>{pauseLoop();savePosition();view();};
$("mode").onchange=()=>{
  if(!["Original","Outline","Masks"].includes($("mode").value)&&comparisonBand())bandMode=$("viewBand").value="";
  pauseLoop();view();
};
$("prev").onclick = () => goFrame(index()-1);
$("next").onclick = () => goFrame(index()+1);
$("stop").onclick = () => { stop = true; $("stop").disabled = true; };

$("form").onsubmit = event => {
  event.preventDefault();
  const all = event.submitter === $("all");
  if (all && !$("qcForm").reportValidity()) return;
  const settings = {};
  for (const el of $("params").elements) {
    if (el.tagName !== "BUTTON"&&!comparisonControls.includes(el.id)) settings[el.id] = el.type === "checkbox" ? el.checked : el.value;
  }
  const key = JSON.stringify(settings);
  if(maskLocks.some(([j])=>all||j===index()||key!==lastSettings)){
    $("message").textContent="Unlock the protected masks first with P. Locked frames · "+[...new Set(maskLocks.map(([j])=>j+1))].join(", ");
    $("message").scrollIntoView({block:"nearest"});return;
  }
  if (counts.size && key !== lastSettings &&
      !confirm("Running with new settings will clear all previous masks. Continue?")) return;
  if (key === lastSettings && [...historyByFrame].some(([i,state]) => state.changed && (all || i === index())) &&
      !confirm("This will overwrite corrected masks in the requested frames. Continue?")) return;
  if(events.length && key===lastSettings && ![...historyByFrame].some(([i,h])=>h.changed&&(all||i===index())) &&
    !confirm("Running segmentation clears the review queue and decisions. Save a ZIP first if you need them. Continue?"))return;
  task("Segmenting…", async () => {
    if (["Static","Corrected"].includes($("mode").value)) $("mode").value="Outline";
    $("staticEdit").checked=false;
    stop = false;
    $("stop").disabled = false;
    $("stop").hidden = !all;
    const start = all ? 0 : index(), end = all ? total : start + 1;
    for (let i = start; i < end && !stop; i++) {
      $("detail").textContent = "Running " + settings.model + " · frame " + (i+1) + " / " + total;
      const result = await request("segment", {index:i, settings});
      if(i===start)updateEvidence({...evidence,active:[],missing:false});
      cellQC.invalidate();
      if (events.length) {decisions=[];invalidateQC();}
      if (key !== lastSettings) {
        counts.clear();
        historyByFrame.clear();
        $("maskInfo").textContent = "Using Cellpose masks.";
      }
      historyByFrame.delete(i);
      lastSettings = key;
      counts.set(i,result.count);
      scheduleSave();
      $("frame").value = i+1;
      $("detail").textContent = settings.model + " · " + result.device + " · " + result.done + " / " + total + " segmented";
      await view();
    }
    if (integrated && all && !stop && !$("uncertainPanel").hidden && $("staticEnabled").checked) {
      $("detail").textContent="Checking fixed spots in uncovered frames…";
      const refined=await request("refine-static",{});
      showStatic(refined.static);
      for (const i of refined.rerun) {
        if (stop) break;
        $("detail").textContent="Updating frame "+(i+1)+" after static correction…";
        const result=await request("segment",{index:i,settings});
        counts.set(i,result.count);
      }
      $("detail").textContent=settings.model+" · "+counts.size+" / "+total+" segmented";
    }
    if (stop) $("detail").textContent += " · Stopped";
    else if (all) await reviewMasks(true);
    else $("output").value="frame";
  });
};

function signalSettings() {
  return {invert:$("invert").checked, sigma:Number($("signalSigma").value)};
}
function download(blob, name) {
  const a = document.createElement("a");
  a.download = base + name;
  a.href = URL.createObjectURL(blob);
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
$("save").onclick = () => {
  const type = $("output").value, full = !type.toLowerCase().includes("frame");
  const signal = type.startsWith("signal");
  if (signal && !$("signalSigma").reportValidity()) return;
  task("Exporting…", async () => {
    const match=$("orientTiff").checked;
    const blob = await request("export", {full,flipH:match&&flipH,flipV:match&&flipV,original:type==="original",signal:signal ? signalSettings() : null});
    download(blob, "_"+(signal ? "signal" : type==="original" ? "original" : "footprints")+
      (full ? "" : "_"+(index()+1))+(match?orientationSuffix():"")+".tif");
  });
};
$("output").onchange = controls;
$("signalSigma").onchange = () => { if ($("mode").value === "Signal") view(); };
$("editor").ontoggle = () => { if (!$("editor").open && !pending && tool!=="pan"){selectTool("pan");view();} };
let events = [], visible = [], activeEvent = -1, scannedWindow = 0;
const editNames = {delete:"Remove mask",spot:"Add mask",recover:"Add cell",merge:"Join masks",temporal:"Split mask"};
let reviewInverse=null, undoTarget=null, decisions=[], groups=[], playing=false, clockId, suggestion, galleryPage=0, galleryRevision=0, bandMode="", autosaveTimer;
const selected=()=>events[activeEvent];
const related=()=>selected()?groups.find(g=>g.includes(activeEvent))||[]:[];
const currentGroup=()=>related()[0];
const needsReview=e=>!e.applied&&!e.dismissed&&!e.stale&&!e.skipped&&e.kind!=="Possible artefact";
const openFinding=e=>needsReview(e)||e.skipped||e.stale;
let contexts=new Map();
function priority(e){
  if(e.flagged||e.action==="recover"||e.children||contexts.get(e)==="mixed"||
     ["Possible division","Possible adhesion","Possible merge","Count decrease","Lost overlap","Possible gap"].includes(e.kind))return 1;
  if(e.action==="spot"||contexts.get(e)==="edge")return 3;
  return 2;
}
const filters={
  flags:e=>e.flagged&&needsReview(e),
  shape:e=>needsReview(e)&&["Possible merge","Possible adhesion","Possible over-segmentation","Count decrease","Count increase","Uncertain decrease"].includes(e.kind),
  edge:e=>needsReview(e)&&!!contexts.get(e),
  missing:e=>e.action==="recover",disagreement:e=>e.agreement<.85&&e.agreement!=null||e.enhanced&&e.action!=="recover",
  review:needsReview, edits:e=>needsReview(e)&&e.queue==="edits",
  continuity:e=>needsReview(e)&&e.queue==="continuity",counts:e=>needsReview(e)&&e.queue==="counts",
  follow:e=>e.evidence,division:e=>e.kind==="Possible division",spots:e=>e.action==="spot",
  artefact:e=>e.kind==="Possible artefact",applied:e=>e.applied,kept:e=>e.dismissed,
  skipped:e=>e.skipped,recheck:e=>e.stale,all:()=>true
};
function qcControls(locked) {
  const e=selected(), here=e?.index===index(), g=related();
  for (const id of ["resume","recover","viewBand","relink","speed","member","division","childCount","record","qcClose","editHere","galleryClose","galleryNext","galleryBack"]) $(id).disabled=locked;
  $("undoAccepted").hidden=undoTarget==null||undoTarget===index()||!historyByFrame.get(undoTarget)?.undo;
  $("undoAccepted").disabled=locked;
  if(undoTarget!=null)$("undoAccepted").textContent="Undo accepted · F"+(undoTarget+1);
  $("reopen").hidden=!e?.dismissed&&!e?.skipped;
  $("reopen").disabled=locked||playing;
  $("saveProject").disabled=locked||!counts.size;
  $("qcParams").disabled=$("qcList").disabled=locked;
  $("handoff").disabled=locked||!total||counts.size!==total;
  $("trackHint").textContent=counts.size===total?"All masks included · "+groups.filter(g=>g.some(k=>openFinding(events[k]))).length+" unresolved events. Export a tracking input ZIP.":"Segment all frames to prepare the tracking ZIP.";
  $("qcRun").disabled=locked||!counts.size||(!$("spots").checked&&(total<2||counts.size!==total)&&!comparisonInputs().length);
  $("qcOpen").disabled=$("showGallery").disabled=locked||!visible.length;
  const pos=visible.indexOf(g[0]);
  $("qcBack").disabled=locked||pos<=0;
  $("qcNext").disabled=locked||pos===visible.length-1||!visible.length;
  $("qcFocus").hidden=!e;
  $("filmHelp").hidden=!e;
  $("play").disabled=locked||!total||total<2;
  if(!playing)$("play").textContent=e?"▶ Event":"▶ Play";
  $("play").title=e?"Loop this event":"Play the full stack";
  $("flipH").disabled=$("flipV").disabled=locked;
  $("qcPreview").hidden=tool!=="pan"||!$("compare").checked||$("mode").value!=="Outline"||!here||!e?.points.length||!!(e?.stale||e?.applied||e?.dismissed||bandMode);
  $("qcPreview").disabled=locked||!suggestion||playing;
  $("qcPreview").textContent="Accept · "+(editNames[e?.action]||"edit")+" ↵";
  $("dismiss").hidden=!here||!!(e?.applied||e?.dismissed||e?.stale||e?.kind==="Possible division");
  $("dismiss").disabled=$("skip").disabled=$("keepGroup").disabled=locked||playing;
  $("skip").hidden=!g.some(k=>needsReview(events[k]));
  $("keepGroup").hidden=g.filter(k=>needsReview(events[k])&&events[k].kind!=="Possible division").length<2;
  $("decision").hidden=e?.kind!=="Possible division"||!!e.stale;
  $("record").disabled=locked||playing||!$("division").value;
  $("followFrame").hidden=!e?.followed;
  $("followFrame").disabled=locked;
  if(e?.followed) $("followFrame").textContent="F"+((e.return_frame??e.until)+1)+" ↗";
  $("output").disabled=$("signalSigma").disabled=locked;
}
function invalidateQC() {
  pauseLoop();
  suggestion=null;reviewInverse=null;undoTarget=null; groups=[]; events=[];visible=[];activeEvent=-1;
  closeGallery(); $("strip").replaceChildren();
  $("reviewProgress").hidden=$("qcList").hidden=$("qcFocus").hidden=true;
  $("qcStatus").textContent="Check masks to update observations.";
  $("reviewSummary").textContent="";
  paint();
}
function statusOf(e) {
  if(e.stale)return "Recheck";
  if(e.applied)return e.automatic?"Auto-corrected":e.manual?"Manually corrected":"Accepted";
  if(e.skipped)return "Skipped";
  if(e.division)return e.division;
  if(e.dismissed)return "Kept";
  return e.points.length?editNames[e.action]:"Review";
}
function describe(e) {
  const parts=["P"+priority(e),"F"+(e.index+1),e.kind,statusOf(e)];
  if(e.support)parts.push("1555 − 1502 · "+e.points.length+" px²","Before / after IoU "+e.support.map(v=>v.toFixed(2)).join(" / "));
  if(e.agreement!=null)parts.push(e.confidence+" agreement · IoU "+e.agreement.toFixed(2));
  if(e.kind==="Possible division")parts.push("1 → "+e.children+" candidate regions");
  if(e.confirmed!=null)parts.push("Also seen at F"+(e.confirmed+1));
  if(e.seed_frame!=null)parts.push("Seeds from F"+(e.seed_frame+1));
  if(e.evidence)parts.push(e.evidence,e.followed+" follow-up frames");
  else if(e.action==="spot")parts.push(e.points.length+" px²",e.visible?"Peak in "+e.repeated+"/"+e.visible+" clear frames":"");
  else if(e.change!=null)parts.push(e.previous+" → "+e.current,e.change+"% area");
  if(e.cross_band)parts.push("Verified with "+snapshot.aux_band+" cm⁻¹");
  if(e.stale)parts.push("Run Check masks to update");
  return parts.filter(Boolean).join(" · ");
}
function refreshEvents(){
  const map=new Map();
  events.forEach((e,k)=>{
    const id=e.group??"single"+k;
    if(!map.has(id))map.set(id,[]);
    map.get(id).push(k);
  });
  groups=[...map.values()];
  contexts=new Map(events.map(e=>{
    const [x,y,r,b]=e.box;
    return [e,cellQC.boundaryContext(e)||((!x||!y||r===width||b===height)?"edge":null)];
  }));
  const showing=filters[$("filter").value]||filters.review;
  const method=$("reviewOrder").value;
  const order=e=>method==="frame"?e.index:method==="smart"?priority(e):
    e.action==="recover"?-2:e.kind==="Possible division"?-1:e.agreement??(e.points.length ? .86 : 1.1);
  // Present the highest-priority matching finding first without changing stored group IDs.
  const rank=k=>showing(events[k])?order(events[k]):Infinity;
  for(const g of groups)g.sort((a,b)=>rank(a)-rank(b)||events[a].index-events[b].index);
  groups.sort((a,b)=>rank(a[0])-rank(b[0])||events[a[0]].index-events[b[0]].index);
  visible=groups.filter(g=>g.some(k=>showing(events[k]))).map(g=>g[0]);
  $("qcList").hidden=!events.length;
  const opts=[];
  for(const g of groups){
    if(!visible.includes(g[0]))continue;
    const e=events[g.find(k=>showing(events[k]))];
    const suffix=e.kind==="Possible division"?" 1 → "+e.children:"";
    const o=new Option((method==="smart"?"P"+priority(e)+" · ":"")+"F"+(e.index+1)+" · "+e.kind+suffix+(e.confidence?" · "+e.confidence:"")+(g.length>1?"  ×"+g.length:""),g[0]);
    o.title=g.map(k=>describe(events[k])).join("\n");
    opts.push(o);
  }
  $("qcEvents").replaceChildren(...opts);
  const g=related(), pos=visible.indexOf(g[0]);
  $("qcEvents").selectedIndex=Math.max(0,pos);
  const pendingGroups=groups.filter(g=>g.some(k=>openFinding(events[k]))).length;
  const all=groups.filter(g=>g.some(k=>events[k].kind!=="Possible artefact")).length;
  $("reviewProgress").hidden=!all;
  $("reviewProgress").max=all||1;
  $("reviewProgress").value=Math.max(0,all-pendingGroups);
  $("qcStatus").textContent=groups.filter(g=>g.some(k=>needsReview(events[k]))).length+" pending events";
  $("reviewSummary").textContent=[
    events.filter(needsReview).length+" findings",events.filter(filters.applied).length+" applied",
    events.filter(filters.skipped).length+" skipped", events.filter(filters.recheck).length+" recheck"].join(" · ");
  for(const o of $("filter").options){
    o.dataset.label??=o.text;
    o.text=o.dataset.label+" ("+groups.filter(g=>g.some(k=>filters[o.value](events[k]))).length+")";
  }
  const e=selected();
  if(e){
    $("eventNo").textContent=pos<0?"Event":"Event "+(pos+1)+" / "+visible.length;
    $("member").hidden=g.length<2;
    $("member").replaceChildren(...[...g].sort((a,b)=>events[a].index-events[b].index)
      .map(k=>new Option("F"+(events[k].index+1)+" · "+events[k].kind+" · "+statusOf(events[k]),k)));
    $("member").value=activeEvent;
    $("member").title=g.length+" related findings";
    $("qcLabel").textContent=describe(e);
    $("decisionText").textContent=e.division?"Recorded · "+e.division:"";
  }
  qcControls(busy||!!pending);
}
function overlaps(a,b){return a[0]<b[2]&&b[0]<a[2]&&a[1]<b[3]&&b[1]<a[3];}
function markEdited(i,edit){
  const hit=selected();
  if(!edit.box)return;
  for(const e of events){
    if(!overlaps(e.box,edit.box)||Math.abs(e.index-i)>scannedWindow)continue;
    // Only invalidate confirmed identities if one of their reference masks changed.
    if(e.division&&![e.reference,e.return_frame,e.confirmed].includes(i))continue;
    if(e.applied&&i!==e.index)continue;
    if(e.action==="spot"&&i!==e.index&&!e.dismissed&&!e.skipped)continue;
    if(e.flagged)continue;
    e.stale=true; e.applied=e.dismissed=e.skipped=false;
  }
  if(hit&&hit.index===i&&(edit.review||(!["reset","undo","redo","propagate"].includes(edit.action)&&overlaps(edit.box,hit.box)&&hit.kind!=="Possible division"))){
    Object.assign(hit,{applied:true,automatic:false,manual:!edit.review,stale:false,skipped:false,dismissed:false});
  }
  refreshEvents();
}
let loopRevision=0;
function pauseLoop(){
  loopRevision++;clearTimeout(clockId); playing=false;
  $("play").textContent=selected()?"▶ Event":"▶ Play";
}
function eventRange(){
  const g=related().map(k=>events[k]);
  const start=Math.min(...g.map(e=>e.reference??e.index)), end=Math.max(...g.map(e=>e.confirmed??e.return_frame??e.until??e.index));
  const pad=g.some(e=>e.kind==="Possible division")?0:g.some(e=>e.action==="spot")?3:2;
  return [Math.max(0,start-pad),Math.min(total-1,end+pad)];
}
function inspect(k,exact=false){
  if(busy||pending||!events[k])return;
  pauseLoop();closeGallery();
  priorView??={scale,cx,cy,compare:$("compare").checked};
  const g=groups.find(g=>g.includes(k));
  activeEvent=exact?k:g.find(j=>filters[$("filter").value](events[j]))??k;
  const item=selected(),[x,y,r,b]=item.box;
  $("frame").value=item.index+1;
  $("division").value=item.divisionValue||"";
  $("childCount").value=item.childCount||4;
  $("childCount").hidden=$("division").value!=="other";
  $("compare").checked=total>1||!!item.points.length;
  $("mode").value="Outline";
  bandMode=$("viewBand").value="";
  tool="pan";
  cx=(x+r)/(2*width);cy=(y+b)/(2*height);
  scale=Math.min(12,Math.max(1,Math.min(width/(r-x+20),height/(b-y+20))));
  refreshEvents();
  savePosition();
  view().then(()=>{
    if(selected()===item)$("viewer").scrollIntoView({block:"start",behavior:"instant"});
  });
  if(document.activeElement?.tagName==="SELECT")document.activeElement.blur();
}
function finishDecision(oldGroup,pos,afterCommit=false){
  if(!afterCommit)reviewInverse=null;
  pauseLoop();activeEvent=-1;
  refreshEvents();scheduleSave();
  const remaining=oldGroup.find(k=>needsReview(events[k]));
  if(remaining!=null){inspect(remaining,true);return;}
  if(visible.length){
    let next=visible.includes(oldGroup[0])?visible.indexOf(oldGroup[0])+1:Math.max(0,pos);
    if(next<visible.length){inspect(visible[next]);return;}
    if(!visible.includes(oldGroup[0])){inspect(visible[0]);return;}
  }
  view();savePosition();
}
$("member").onchange=()=>inspect(Number($("member").value),true);
$("filter").onchange=()=>{activeEvent=-1;pauseLoop();closeGallery();refreshEvents();savePosition();view();};
$("reviewOrder").onchange=()=>{pauseLoop();closeGallery();refreshEvents();scheduleSave();};
$("qcOpen").onclick=()=>{if(visible.length)inspect(Number($("qcEvents").value));};
$("qcEvents").onchange=$("qcOpen").onclick;
$("qcBack").onclick=()=>inspect(visible[visible.indexOf(currentGroup())-1]);
$("qcNext").onclick=()=>inspect(visible[visible.indexOf(currentGroup())+1]);
$("followFrame").onclick=()=>goFrame(selected().return_frame??selected().until);
$("qcClose").onclick=()=>{
  pauseLoop();activeEvent=-1;refreshEvents();view();savePosition();
};
$("division").onchange=()=>{$("childCount").hidden=$("division").value!=="other";qcControls(false);};
$("record").onclick=()=>{
  const e=selected(),v=$("division").value;
  if(!v||(v==="other"&&!$("childCount").reportValidity()))return;
  const n=v==="other"?Number($("childCount").value):Number(v)||null;
  Object.assign(e,{division:n?"1 → "+n:v==="no"?"No division":"Uncertain",divisionValue:v,childCount:n,dismissed:true,skipped:false});
  decisions.push({...e,recorded_at:new Date().toISOString()});
  cellQC.invalidate();
  finishDecision(related(),visible.indexOf(currentGroup()));
};
$("dismiss").onclick=()=>{
  Object.assign(selected(),{dismissed:true,skipped:false});
  finishDecision(related(),visible.indexOf(currentGroup()));
};
$("reopen").onclick=()=>{
  reviewInverse=null;
  const e=selected();
  if(e.division)decisions.push({...e,revoked:true,recorded_at:new Date().toISOString()});
  if(e.division)cellQC.invalidate();
  delete e.division;delete e.divisionValue;delete e.childCount;
  e.dismissed=e.skipped=false;
  $("filter").value="review";
  refreshEvents();inspect(activeEvent,true);scheduleSave();
};
$("keepGroup").onclick=()=>{
  if(!confirm("Keep the current masks for all remaining non-division findings in this event?"))return;
  for(const k of related())if(needsReview(events[k])&&events[k].kind!=="Possible division")events[k].dismissed=true;
  finishDecision(related(),visible.indexOf(currentGroup()));
};
$("skip").onclick=()=>{
  for(const k of related())if(needsReview(events[k]))events[k].skipped=true;
  finishDecision(related(),visible.indexOf(currentGroup()));
};
$("qcPreview").onclick=()=>commit({action:selected().action,points:selected().points,review:true});
$("editHere").onclick=()=>openTool("pan");
$("discard").onclick=()=>selectTool("pan");
function goFrame(i){
  if(busy||pending)return;
  pauseLoop();$("frame").value=i+1;savePosition();view();
}
$("play").onclick=()=>{
  if(playing){pauseLoop();view();return;}
  const [a,b]=selected()?eventRange():window.gt?.range()||[0,total-1];
  playing=true;$("play").textContent="Ⅱ Pause";
  let i=selected()||index()>=b||index()<a?a:index();const cycle=++loopRevision;
  async function tick(){
    if(!playing)return;
    $("frame").value=i+1; i=i===b?a:i+1;
    await view();
    if(playing&&cycle===loopRevision)clockId=setTimeout(tick,1000/parseInt($("speed").value,10));
  }
  tick();
};

function orientationSuffix(){
  return (flipH?"_flipH":"")+(flipV?"_flipV":"");
}
$("saveImage").onclick=()=>task("Preparing PNG…",async()=>{
  const pic=await displayFrame(index());
  const canvas=document.createElement("canvas");
  canvas.width=width;canvas.height=height;
  const ctx=canvas.getContext("2d");
  ctx.setTransform(flipH?-1:1,0,0,flipV?-1:1,flipH?width:0,flipV?height:0);
  ctx.drawImage(pic,0,0);
  download(await new Promise(resolve=>canvas.toBlob(resolve)),"_F"+(index()+1)+orientationSuffix()+".png");
});
$("saveMovie").onclick=()=>task("Encoding stack…",async()=>{
  const mode=$("mode").value;
  const frameColors=mode==="Quality"?Array.from({length:total},(_,i)=>cellQC.colors(i)):undefined;
  const movie=await request("movie",{mode,frameColors,signal:signalSettings(),fps:parseInt($("speed").value,10),
    flipH,flipV,aux:bandMode==="aux",raw:bandMode==="raw",comparison:comparisonBand()?bandMode:undefined});
  download(movie,"_stack"+orientationSuffix()+".mp4");
});
function displayFrame(i,mode=$("mode").value){
  if(window.gt?.active()&&mode==="Outline"&&!comparisonBand()&&bandMode!=="raw")return request("view",{index:i,mode:"Annotation",colors:window.gt.colors(i),aux:bandMode==="aux"}).then(bitmap);
  if(comparisonBand())return request("view",{index:i,mode,comparison:bandMode}).then(bitmap);
  if(mode==="Quality")return request("view",{index:i,mode,colors:cellQC.colors(i),aux:bandMode==="aux",raw:bandMode==="raw"}).then(bitmap);
  return request("view",{index:i,mode,signal:signalSettings(),aux:bandMode==="aux",raw:bandMode==="raw"}).then(bitmap);
}
function tile(canvas,pic,x,y,size){
  canvas.width=canvas.height=180;
  const ctx=canvas.getContext("2d");
  const side=Math.max(1,Math.min(size,width,height));
  ctx.imageSmoothingEnabled=false;
  ctx.drawImage(pic,Math.max(0,Math.min(width-side,x-side/2)),Math.max(0,Math.min(height-side,y-side/2)),
    side,side,0,0,180,180);
}
function repaintStrip(){
  for(const canvas of $("strip").querySelectorAll("canvas")){
    if(canvas.pic)tile(canvas,canvas.pic,cx*width,cy*height,Math.min(width,height)/scale);
  }
}
async function filmStrip(current){
  const e=selected();
  if(!e)return;
  if(playing){
    for(const b of $("strip").children)b.setAttribute("aria-current",String(Number(b.dataset.k)===index()));
    return;
  }
  const [a,b]=eventRange();
  const step=Math.max(1,Math.ceil((b-a)/7));
  const frames=new Set([a,b,e.index,index()]);
  for(let k=a;k<=b;k+=step)frames.add(k);
  $("strip").replaceChildren();
  await Promise.all([...frames].sort((x,y)=>x-y).map(async k=>{
    const button=document.createElement("button"),c=document.createElement("canvas");
    button.dataset.k=k;
    button.setAttribute("aria-current",String(k===index()));
    button.append(c,"F"+(k+1));
    button.onclick=()=>goFrame(k);
    $("strip").append(button);
    const pic=await displayFrame(k);
    if(current===revision){c.pic=pic;repaintStrip();}
  }));
}
function closeGallery(){
  galleryRevision++;
  $("gallery").hidden=true;
  $("galleryGrid").replaceChildren();
}
async function gallery(page){
  if(busy||pending||!visible.length)return;
  pauseLoop();activeEvent=-1;refreshEvents();
  const rev=++galleryRevision;
  const pages=Math.ceil(visible.length/9);
  galleryPage=Math.min(pages-1,Math.max(0,page));
  $("page").textContent=(galleryPage+1)+" / "+pages;
  $("gallery").hidden=false;
  $("galleryGrid").replaceChildren();
  $("gallery").scrollIntoView({block:"start"});
  view();
  try{
    for(const k of visible.slice(galleryPage*9,galleryPage*9+9)){
      const e=events[k], [x,y,r,b]=e.box;
      const btn=document.createElement("button"),title=document.createElement("small");
      title.textContent="F"+(e.index+1)+" · "+e.kind;
      btn.className="secondary";btn.append(title);
      btn.onclick=()=>inspect(k);
      $("galleryGrid").append(btn);
      for(const j of [-1,0,1]){
        const pic=await displayFrame(Math.min(total-1,Math.max(0,e.index+j)),"Outline");
        if(rev!==galleryRevision)return;
        const c=document.createElement("canvas");tile(c,pic,(x+r)/2,(y+b)/2,Math.max(36,r-x+14,b-y+14));
        btn.append(c);
      }
    }
  }catch(error){$("message").textContent=error.message;}
}
$("showGallery").onclick=()=>gallery(0);
$("galleryNext").onclick=()=>gallery(galleryPage+1);
$("galleryBack").onclick=()=>gallery(galleryPage-1);
$("galleryClose").onclick=closeGallery;
function openTool(name){
  if(window.gt?.previewOnly())return;
  window.gt?.cancel();
  if(pending||busy||!counts.has(index()))return;
  setFlagMode(false);
  pauseLoop();$("editor").open=true;
  bandMode=$("viewBand").value="";$("mode").value="Outline";
  selectTool(name);view();
}
$("viewBand").onchange=()=>{
  bandMode=$("viewBand").value;
  if(comparisonBand()||["Confidence","Disagreement","Missing","Hollows"].includes($("mode").value))$("mode").value="Outline";
  pauseLoop();view();
};
$("undoHints").textContent=(/Mac|iPhone|iPad/.test(navigator.platform)?"⌘ Z · Undo　⌘ ⇧ Z · Redo":"Ctrl Z · Undo　Ctrl Shift Z · Redo");
document.addEventListener("keydown",e=>{
  if($("propDialog").open||$("gtDialog").open||$("gtBatch").open)return;
  if(!token||busy||e.isComposing||e.altKey||e.target.closest("input,textarea,select,[contenteditable=true]"))return;
  const key=e.key.toLowerCase();
  if(e.repeat&&!["arrowleft","arrowright"].includes(key))return;
  if(e.metaKey||e.ctrlKey){
    if(key==="z"){e.preventDefault();$(e.shiftKey?"redo":$("undoAccepted").hidden?"undo":"undoAccepted").click();}
    return;
  }
  if(window.gt?.shortcut(key)){e.preventDefault();return;}
  if(key==="escape"&&flagging){e.preventDefault();setFlagMode(false);return;}
  if(key==="escape"){
    e.preventDefault();pauseLoop();closeGallery();
    if(pending||points.length||tool!=="pan"){selectTool("pan");view();}
    else $("qcClose").click();
    return;
  }
  if(key==="f"&&!pending&&!drag){e.preventDefault();$("flagMode").click();return;}
  if(key==="?"){
    $("shortcuts").open=!$("shortcuts").open;
    if($("shortcuts").open)$("shortcuts").scrollIntoView({block:"nearest"});
    return;
  }
  if(key==="enter"){
    if(pending){e.preventDefault();$("apply").click();}
    else if(selected()){
      e.preventDefault();
      if(!$("qcPreview").hidden)$("qcPreview").click();
    }
    return;
  }
  if(pending||drag||points.length)return;
  const shortcut={p:"propagate",m:"merge",d:"split",a:"peak",delete:"delete",backspace:"delete",e:"pan"};
  if(Object.hasOwn(shortcut,key)){e.preventDefault();openTool(shortcut[key]);return;}
  if(key==="h"){
    e.preventDefault();$("mode").value=$("mode").value==="Original"?"Outline":"Original";view();return;
  }
  if(key==="b"&&!$("viewBand").hidden){
    e.preventDefault();$("viewBand").selectedIndex=($("viewBand").selectedIndex+1)%$("viewBand").length;
    $("viewBand").onchange();return;
  }
  const id=({arrowleft:"prev",arrowright:"next",arrowup:"qcBack",arrowdown:"qcNext"," ":"play",k:"dismiss",s:"skip"})[key];
  if(id&&(selected()||["prev","next","play"].includes(id))&&!$(id).hidden){
    e.preventDefault();$(id).click();
  }
});
function keyOf(e){
  return JSON.stringify([e.index,e.kind,e.box,e.points,e.return_frame,e.children,e.confirmed,e.child_ids]);
}
function restoreDecisions(old){
  const prior=new Map(old.filter(e=>!e.stale).map(e=>[keyOf(e),e]));
  for(const e of events){
    const prev=prior.get(keyOf(e));
    if(prev&&!e.applied)for(const key of ["dismissed","skipped","division","divisionValue","childCount"]){
      if(prev[key]!=null)e[key]=prev[key];
    }
  }
  for(const e of prior.values()){
    if(e.flagged)events.push({...e});
    else if(e.applied&&!events.some(item=>keyOf(item)===keyOf(e))){
      events.push({...e,group:"applied-"+events.length});
    }
  }
}

// The browser keeps one recovery copy per dataset and server origin.
const recoveryKey=(integrated?"processing:":"tiff:")+dataset;
function localSession(value){
  return new Promise((resolve,reject)=>{
    const open=indexedDB.open("qcl-segmentation",1);
    open.onupgradeneeded=()=>open.result.createObjectStore("sessions");
    open.onerror=()=>reject(open.error);
    open.onsuccess=()=>{
      const db=open.result, tx=db.transaction("sessions",value===undefined?"readonly":"readwrite");
      const store=tx.objectStore("sessions");
      const req=value===undefined?store.get(recoveryKey):value===null?store.delete(recoveryKey):store.put(value,recoveryKey);
      tx.oncomplete=()=>{db.close();resolve(req.result);};
      tx.onabort=()=>{db.close();reject(tx.error);};
    };
  });
}
function recoveryLabel(entry){
  $("recover").hidden=!entry;
  $("recovery").textContent=entry?entry.name+" · "+new Date(entry.time).toLocaleString():"";
}
localSession().then(recoveryLabel).catch(()=>$("recovery").textContent="Browser recovery unavailable. Save a ZIP.");
function sessionData(){
  const params={};
  for(const id of ["reviewOrder","enhancedMode"])params[id]=$(id).value;
  for(const el of document.querySelectorAll("#qcParams input,#qcParams select,#params input,#params select")){
    params[el.id]=el.type==="checkbox"?el.checked:el.value;
  }
  return {events,decisions,reviewLayout:2,cellSelection:cellQC.values(),scannedWindow,base,params,...position()};
}
function position(){
  return {annotation:window.gt?.position(),activeEvent,filter:$("filter").value,frame:index(),scale,cx,cy,compare:$("compare").checked,
    flipH,flipV,speed:$("speed").value};
}
// Navigating events must not rewrite a large ZIP on every arrow press.
// Only restore a bookmark alongside the matching local autosave revision.
let localRevision=null,saveVersion=0;
function savePosition(){
  if(!counts.size||!$("autosave").checked)return;
  if(localRevision===null){if(!autosaveTimer)scheduleSave(false);return;}
  try{
    localStorage.setItem("resume:"+recoveryKey,JSON.stringify({time:localRevision,view:position()}));
  }catch{/* The full recovery ZIP still has its own saved position. */}

}
function scheduleSave(dirty=true){
  clearTimeout(autosaveTimer);
  if(!counts.size)return;
  if(dirty)$("zipState").textContent="Changes not exported";
  const version=++saveVersion;
  localRevision=null;
  if(!$("autosave").checked)return;
  const expected=token;
  $("saveStatus").textContent="Saving locally…";
  const save=async()=>{
    if(token!==expected||version!==saveVersion)return;
    if(busy){autosaveTimer=setTimeout(save,900);return;}
    try{
      const blob=await request("save-session",{review:sessionData(),recovery:true});
      if(expected!==token||version!==saveVersion||!$("autosave").checked)return;
      const entry={blob,time:Date.now(),name:base};
      await localSession(entry);
      if(version!==saveVersion)return;
      recoveryLabel(entry);localRevision=entry.time;savePosition();
      $("saveStatus").textContent="Autosaved here · "+new Date(entry.time).toLocaleTimeString();
    }catch(error){
      if(version===saveVersion)$("saveStatus").textContent="Autosave failed. Save ZIP. "+error.message;
    }finally{if(version===saveVersion)autosaveTimer=null;}
  };
  autosaveTimer=setTimeout(save,900);
}
$("autosave").onchange=async()=>{
  if($("autosave").checked){scheduleSave(false);return;}
  clearTimeout(autosaveTimer);autosaveTimer=null;saveVersion++;
  $("saveStatus").textContent="Autosave off.";
  if(!$("recover").hidden&&confirm("Remove the local recovery copy for this dataset?")){
    await localSession(null);recoveryLabel(null);
  }
};
function exportProject(tracking=false){
  const unresolved=groups.filter(g=>g.some(k=>openFinding(events[k]))).length;
  if(tracking&&unresolved&&!confirm(unresolved+" unresolved events will remain in the ZIP. Include all masks and continue?"))return;
  task("Saving project…",async()=>{
    const review=sessionData();
    if(tracking)review.trackingInput={frames:total,unresolved,includeAllMasks:true};
    const blob=await request("save-session",{review});
    download(blob,tracking?"_Tracking_input.zip":"_Segmentation.zip");
    $("zipState").textContent="ZIP exported · "+new Date().toLocaleTimeString();
  });
}
$("saveProject").onclick=()=>exportProject();
$("handoff").onclick=()=>exportProject(true);
function resumeProject(file,recoveryTime=null){
  if(!file||(counts.size&&!confirm("Open this project and replace the current stack, masks and review?")))return;
  task("Restoring project…",async()=>{
    const data=await request("resume",file);
    const r=data.review;
    if(recoveryTime!=null){
      try{
        const bookmark=JSON.parse(localStorage.getItem("resume:"+recoveryKey));
        if(bookmark?.time===recoveryTime)Object.assign(r,bookmark.view);
      }catch{/* Fall back to the position embedded in the recovery ZIP. */}
    }
    await openStack(data,file.name);
    base=r.base||"QCL";
    localRevision=recoveryTime;
    orientation(r.flipH===true,r.flipV===true);
    if(["1 fps","2 fps","4 fps","8 fps"].includes(r.speed))$("speed").value=r.speed;
    for(const [id,value] of Object.entries(r.params||{})){
      // Older projects used confidence as their implicit default.
      if(id==="reviewOrder"&&!r.reviewLayout&&value==="confidence")continue;
      const el=$(id);
      if(!el?.matches("#qcParams input,#qcParams select,#params input,#params select,#enhancedMode,#reviewOrder"))continue;
      if(el.type==="checkbox")el.checked=!!value;else el.value=value;
    }
    $("persistence").max=$("windowSize").value;
    lastSettings=data.settings?.model?JSON.stringify(data.settings):undefined;
    for(const [i,count] of Object.entries(data.counts))counts.set(Number(i),count);
    for(const [i,h] of Object.entries(data.histories))historyByFrame.set(Number(i),h);
    updateEvidence();
    events=r.events;decisions=r.decisions||[];scannedWindow=r.scannedWindow||0;
    activeEvent=events[r.activeEvent]?r.activeEvent:-1;
    if(selected())priorView={cx:.5,cy:.5,scale:1,compare:false};
    $("filter").value=Object.hasOwn(filters,r.filter)?r.filter:"review";
    $("frame").value=(r.frame||0)+1;
    scale=r.scale||1;cx=r.cx??.5;cy=r.cy??.5;$("compare").checked=!!r.compare;
    $("detail").textContent=counts.size+" frames restored · "+(data.settings?.model||"imported labels");
    $("division").value=selected()?.divisionValue||"";
    $("childCount").value=selected()?.childCount||4;
    $("childCount").hidden=$("division").value!=="other";
    await cellQC.restore(data);
    await window.gt?.restore(data,r.annotation);
    refreshEvents();await view();
    $("saveStatus").textContent=recoveryTime?"Recovered · "+new Date(recoveryTime).toLocaleTimeString():"Project restored";
    $("zipState").textContent=recoveryTime?"Save ZIP for a portable copy":"";
    if(selected())$("viewer").scrollIntoView({block:"start"});
  });
}
$("recover").onclick=async()=>{
  const entry=await localSession();
  if(entry)resumeProject(new File([entry.blob],entry.name+".zip"),entry.time);
};
$("resume").onclick=()=>$("resumeFile").click();
$("resumeFile").onchange=()=>{
  const file=$("resumeFile").files[0];$("resumeFile").value="";
  resumeProject(file);
};
$("relink").onclick=()=>task("Checking raw folder…",async()=>{
  const r=await fetch("/api/choose-folder",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
  const choice=await r.json();
  if(!r.ok)throw Error(choice.error||"Folder selection failed");
  if(!choice.path)return;
  const result=await request("relink",{path:choice.path});
  if(pendingProcessingZip){
    await cellQC.link(pendingProcessingZip);
    await view();
    return;
  }
  if(!$("viewBand").querySelector('[value="raw"]'))$("viewBand").add(new Option("Raw "+result.band,"raw"));
  $("viewBand").hidden=false;$("viewBand").value="raw";$("viewBand").onchange();
});
$("qcForm").oninput = () => {
  const limit=Math.max(1,Number($("windowSize").value));
  $("persistence").max=limit;
  if (Number($("persistence").value)>limit) $("persistence").value=limit;
  $("qcMode").disabled=!$("suggest").checked;
  controls();
  $("policy").textContent=$("suggest").checked && $("qcMode").value==="auto" ?
    "Automatic checks after Segment all. Only strict matches are corrected." :
    "Automatic checks after Segment all. Review every edit.";
  $("qcStatus").textContent="Run Check masks to apply new settings.";
};
$("invert").onchange = () => { if ($("mode").value==="Signal") view();};
async function reviewMasks(afterSegmentation=false) {
  const settings={
    window:Number($("windowSize").value), margin:Number($("margin").value),
    persistence:Number($("persistence").value), overlap:Number($("overlap").value),
    decrease:Number($("decrease").value), exclude_edges:$("excludeEdges").checked,
    area_changes:$("areaChanges").checked, gaps:$("gaps").checked,
    increases:$("increases").checked, suggest:$("suggest").checked, followup:Number($("followup").value),
    max_children:Number($("maxChildren").value)
  };
  const spots={sensitivity:Number($("spotSigma").value),maximum:Number($("spotArea").value),invert:$("invert").checked};
  const auto=settings.suggest && $("qcMode").value==="auto" &&
    (afterSegmentation||(!historyByFrame.size&&snapshot?.origin!=="session"));
  const old=events;
  const protectedRegions=old.filter(e=>e.dismissed||e.skipped).map(e=>[e.index,e.box]);
  $("qcStatus").textContent="Checking masks…";
  const complete=total>=2 && counts.size===total;
  const inputs=lastSettings?comparisonInputs():[];
  if(inputs.length){
    stop=false;
    $("stop").disabled=$("stop").hidden=false;
    for(const i of counts.keys()){
      const text="Comparing segmentation inputs · "+(i+1)+" / "+total;
      $("status").textContent=$("qcStatus").textContent=text;
      try{
        await request("agreement",{index:i,inputs});
      }catch(error){
        $("qcStatus").textContent="Comparison incomplete. Retry Check masks or choose Primary only.";
        throw error;
      }
      if(stop){
        $("qcStatus").textContent="Comparison stopped. Check masks resumes with cached predictions.";
        return;
      }
    }
  }
  $("stop").hidden=true;
  $("qcStatus").textContent="Checking masks…";
  const enhanced={inputs,missing:$("recoverCheck").checked&&$("gaps").checked};
  const result=complete ? await request("temporal",{settings,auto,...enhanced,protected:protectedRegions,cross:$("cross").checked,spots:$("spots").checked ? spots : null}) :
      await request("spots",{settings:spots,...enhanced,skipSpots:!$("spots").checked});
  updateEvidence(result.evidence);
  cellQC.invalidate();invalidateQC();
  events=result.issues;
  if(result.warning)$("message").textContent=result.warning;
  scannedWindow=Math.max(settings.window,settings.followup+1);
  for (const [key,state] of Object.entries(result.updates || {})) {
    counts.set(Number(key),state.count);
    historyByFrame.set(Number(key),state);
  }
  for (const e of events) {
    if (!complete&&!e.enhanced){e.action="spot";e.queue="edits";}
    if (e.applied) e.automatic=true;
  }
  const corrected=result.refreshed?[]:events.filter(e=>e.applied);
  for (const e of events) {
    if (!e.applied && corrected.some(c=>Math.abs(e.index-c.index)<=scannedWindow && overlaps(e.box,c.box))) e.stale=true;
  }
  restoreDecisions(old);
  const priority=e=>e.action==="recover"?-1:e.children ? (e.evidence ? 0 : 1) : e.points.length ? 2 : 3;
  events.sort((a,b)=>priority(a)-priority(b) || a.index-b.index);
  $("filter").value=events.some(needsReview) ? "review" : "all";
  refreshEvents();
  scheduleSave();
  if (!complete) $("qcStatus").textContent+=" · Temporal checks need a complete time series.";
  await view();
  if(afterSegmentation&&inputs.length&&$("autoQuality").checked)await cellQC.runBatch();
}
$("qcForm").onsubmit=e=>{e.preventDefault();task("Checking temporal consistency…",reviewMasks);};
$("speed").onchange=savePosition;
$("report").onclick=()=>{
  const rows=[["frame","pattern","observation","status","x0","y0","x1","y1","followup_frames","return_frame","evidence","peak_frames","clear_frames","reference_frame","reference_area_px","window_end_frame","wavenumber","stage","candidate_regions","seed_frame","group","queue","division_decision","parent_mask_id","candidate_mask_ids","confirmed_mask_ids","cross_band"]];
  rows[0].push("agreement","confidence","support_before","support_after");
  for (const e of events) rows.push([e.index+1,snapshot?.frames[e.index]?.pattern,e.kind,statusOf(e),...e.box,
    e.followed,e.return_frame==null?"":e.return_frame+1,e.evidence,e.repeated,e.visible,
    e.reference==null?"":e.reference+1,e.reference_area,e.until==null?"":e.until+1,snapshot?.wavenumber,snapshot?.stage,
    e.children,e.seed_frame==null?"":e.seed_frame+1,e.group,e.queue,e.division,e.parent_id,e.child_ids?.join(" "),e.confirmed_ids?.join(" "),e.cross_band,e.agreement,e.confidence,e.support?.[0],e.support?.[1]]);
  const csv=rows.map(row=>row.map(v=>'"'+String(v??"").replaceAll('"','""')+'"').join(",")).join("\n");
  download(new Blob([csv],{type:"text/csv"}),"_review.csv");
};
if (integrated) {
  $("processingSource").hidden = false;
  $("tiffSource").hidden = true;
  $("info").textContent = "";

  window.addEventListener("message", e => {
    if (e.origin === location.origin && e.source === parent && e.data?.type === "refresh-sources")
      refreshSources().catch(error => $("message").textContent = error.message);
  });
  controls();
  refreshSources().catch(error => $("message").textContent = error.message);
} else fetch("/editor-version").then(r => r.json()).then(data => {
  if (data.version !== 2) throw new Error("Version mismatch");
  controls();
}).catch(() => {
  $("message").textContent = "This server predates temporal QC. Start the updated app_tracking.py and use the URL printed in Terminal.";
});

// One server-side proposal per workspace. Only selected frame indices return
// to the server, never image data or labels from the browser.
const propDialog=$("propDialog");
let propSeed=null,propTicket=null;
function propImage(img,url){
  img.src=url;
  img.style.transform="scale("+(flipH?-1:1)+","+(flipV?-1:1)+")";
}
function checkedFrames(){
  return [...$("propRows").querySelectorAll("input:checked")].map(el=>Number(el.value));
}
function propControls(){
  const n=checkedFrames().length;
  for(const el of propDialog.querySelectorAll("button, select"))el.disabled=busy;
  $("propApply").disabled=busy||!propTicket||!n;
  $("propApply").textContent=(n?"Apply "+n+" selected":"Apply selected")+" & lock source";
  $("propLock").textContent=propSeed?.locked?"Unlock mask":"Lock mask";
}
function clearProp(discard=true){
  if(propTicket&&discard)request("propagation",{action:"discard",id:propTicket}).catch(()=>{});
  propTicket=null;
  $("propRows").replaceChildren();
  $("propStatus").textContent="";
  propControls();
}
function selectSeed(point){
  task("Selecting source cell…",async()=>{
    const source=await request("propagation",{action:"select",point});
    propSeed={point,key:source.key,locked:source.locked,index:index()};
    clearProp();
    $("propSource").textContent="F"+(index()+1)+" · Mask "+source.key+" · "+source.parts+(source.parts===1?" region":" disconnected regions");
    $("propMode").textContent=source.mode+" · Lock protects this frame only.";
    propImage($("propSeed"),source.image);
    propDialog.showModal();
    propDialog.scrollTop=0;
  }).finally(propControls);
}
function propAction(label,fn){
  if(busy)return;
  task(label,async()=>{
    propControls();
    $("propStatus").textContent=label;
    try{await fn();}
    catch(error){$("propStatus").textContent=error.message;}
  }).finally(propControls);
}
function propRequest(action,extra={}){
  const {index,point,key}=propSeed;
  return request("propagation",{action,index,point,key,...extra});
}
function showProposal(row){
  const wrap=document.createElement("div"), label=document.createElement("label");
  wrap.className="propRow";
  const choice=document.createElement("input");
  choice.type="checkbox";choice.value=row.index;
  choice.disabled=!row.changed;
  choice.onchange=propControls;
  label.append(choice,"F"+(row.index+1)+" · "+(row.changed?row.changed+" pixels changed":"Unchanged")+
    (row.parts>1?" · "+row.parts+" regions":"")+
    (row.fragments.length?" · Includes mask "+row.fragments.join(", "):""));
  wrap.append(label);
  for(const [caption,url] of [["Current",row.before],["Proposed",row.after]]){
    const item=document.createElement("span"),img=new Image();
    img.alt=caption+" outline on F"+(row.index+1);
    propImage(img,url);item.append(caption,img);wrap.append(item);
  }
  $("propRows").append(wrap);
}
$("propDirection").onchange=$("propRadius").onchange=()=>clearProp();
$("propLock").onclick=()=>propAction("Updating lock…",async()=>{
  const locked=!propSeed.locked;
  const result=await propRequest("lock",{locked});
  maskLocks=result.locks;propSeed.locked=locked;
  clearProp(false);
  $("propStatus").textContent=locked?"Source locked.":"Source unlocked.";
  scheduleSave();await view();
});
$("propPreview").onclick=()=>propAction("Running SAM 3.1 locally…",async()=>{
  clearProp(false);
  $("propStatus").textContent="Running SAM 3.1 locally… Masks stay unchanged until you apply.";
  const result=await propRequest("preview",{direction:$("propDirection").value,radius:Number($("propRadius").value)});
  propTicket=result.id;
  $("propStatus").textContent=[result.rows.some(r=>r.changed)?"Select the frames to update. Review each outline before applying.":"No changes available.",
    ...result.stops.map(s=>"Stopped at "+s)].join("\n");
  result.rows.forEach(showProposal);
  for(const r of result.conflicts||[]){
    const label=document.createElement("p"),img=new Image();
    label.textContent="F"+(r.index+1)+" · Raw SAM prediction · reference only";
    propImage(img,r.image);$("propRows").append(label,img);
  }
});
$("propApply").onclick=()=>propAction("Applying selected frames…",async()=>{
  const frames=checkedFrames();
  const result=await confirmedRequest(extra=>propRequest("apply",{id:propTicket,frames,...extra}));
  if(!result){$("propStatus").textContent="No changes applied.";return;}
  propTicket=null;maskLocks=result.locks;
  cellQC.invalidate();undoTarget=reviewInverse=null;
  for(const [key,state] of Object.entries(result.updates)){
    const i=Number(key);
    historyByFrame.set(i,state);counts.set(i,state.count);
    markEdited(i,{action:"propagate",box:state.box});
  }
  propDialog.close();
  scheduleSave();
  await window.gt?.refresh();
  $("detail").textContent="Updated "+frames.map(i=>"F"+(i+1)).join(", ")+". Source locked. Undo on each changed frame.";
  await view();
});
$("propClose").onclick=()=>propDialog.close();
propDialog.oncancel=e=>{if(busy)e.preventDefault();};
propDialog.onclose=()=>{clearProp();propSeed=null;selectTool("pan");};
async function confirmedRequest(send){
  const result=await send({});
  if(!result.recheck)return result;
  const names=result.recheck.slice(0,8).map(([i,c])=>"F"+(i+1)+" · Cell "+c);
  if(!confirm("This changes "+result.recheck.length+" confirmed observations. Mark affected observations for recheck and continue?\n"+names.join(", ")))return null;
  const second=await send({allowRecheck:result.version});
  if(second.recheck)throw Error("Annotations changed. Please try again.");
  return second;
}
