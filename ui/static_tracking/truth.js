"use strict";
// The editor owns masks, transforms and undo. Annotation owns a separate ID
// graph. A cell ID is unique within a frame, even for disconnected masks.
window.gt=(()=>{
  const el=name=>$("gt"+name);
  const options={
    Status:["Unreviewed","Confirmed","Uncertain","Unresolvable","Needs recheck"],
    Reason:["","Boundary","Identity","Detection","Division","Signal loss","Other"],
    State:["Normal","Contracting","Temporarily invisible","Division","Re-spreading","Persistent contraction","Uncertain","Entry","Exit"],
    Error:["","Boundary misassignment","Over-segmentation","Under-segmentation","Missed detection","False positive","Boundary error","Static artefact","Partial detachment","Division error","Identity switch","Other"]
  };
  let data=null,enabled=false,started=false,cell=null,tracks=new Map(),queue=[],pick=null,keys=[],pickIndex=-1;
  let generation=0,galleryKey="",repairTicket,previousMode;
  const at=(i,c=cell)=>tracks.get(c)?.rows.get(i);
  const id=c=>String(c).padStart(3,"0");
  const name=c=>tracks.get(c)?.name||id(c);
  const recheck=r=>r?.recheck||r?.status==="Needs recheck";
  const unreviewed=r=>!r?.status||r.status==="Unreviewed"||recheck(r);
  const problem=r=>!!(recheck(r)||r?.removed||r?.flag||r?.agreement<.7&&r?.agreement!=null||r?.issues?.length);
  const label=(r)=>r?.removed?"Removed · resolve":r?.status||"Unreviewed";
  function order(){
    const children=new Map(data.divisions.map(e=>[e.parent,e.children]));
    const sorted=[...tracks.values()].sort((a,b)=>a.start-b.start||a.cell-b.cell);
    const visited=new Set(),all=[];
    function add(t){
      if(!t||visited.has(t.cell))return;
      visited.add(t.cell);all.push(t);
      if(el("Order").value==="family")for(const c of children.get(t.cell)||[])add(tracks.get(c));
    }
    for(const t of sorted)if(el("Order").value!=="family"||!t.parent)add(t);
    for(const t of sorted)add(t);
    // Stable partition after walking the family tree, including daughters
    // that touch the edge even when their parent stays in the field.
    queue=all.sort((a,b)=>Number(!!a.edge)-Number(!!b.edge)).filter(t=>{
      switch(el("Filter").value){
        case "pending":return !t.done;
        case "recheck":return t.check;
        case "edge":return t.edge;
        case "gaps":return t.gaps;
        case "uncertain":return t.uncertain;
        default:return true;
      }
    });
    el("List").replaceChildren(...queue.map(t=>{
      const icon=t.check?"!":t.uncertain?"?":t.done?"✓":"○";
      const opt=new Option(icon+" "+t.name+"　F"+(t.start+1)+"–"+(t.end+1)+(t.edge?" · edge":"")+(t.gaps?" · gap":""),t.cell);
      opt.dataset.flag=String(t.check);
      return opt;
    }));
    el("List").value=cell;
  }
  function rebuild(g){
    data=g;started=true;tracks=new Map();galleryKey="";generation++;
    const byFrame=new Map();
    for(const e of events){
      if(e.applied||e.dismissed)continue;
      if(!byFrame.has(e.index))byFrame.set(e.index,[]);
      byFrame.get(e.index).push(e);
    }
    let pendingCount=0,uncertain=0,checked=0;
    g.frames.forEach((rows,i)=>{
      for(const r of rows){
        if(!r.cell)continue;
        if(!tracks.has(r.cell))tracks.set(r.cell,{cell:r.cell,name:id(r.cell),start:i,rows:new Map(),done:true});
        const t=tracks.get(r.cell);
        t.end=i;t.rows.set(i,r);
        if(r.edge)t.edge=true;
        if(unreviewed(r)){t.done=false;pendingCount++;}
        if(recheck(r)){t.check=true;checked++;}
        if(["Uncertain","Unresolvable"].includes(r.status)){t.uncertain=true;uncertain++;}
        if(r.box)r.issues=(byFrame.get(i)||[]).filter(e=>overlaps(r.box,e.box)).map(e=>e.kind);
      }
    });
    for(const e of [...g.divisions].sort((a,b)=>a.index-b.index)){
      e.children.forEach((c,k)=>{
        const t=tracks.get(c);
        t.parent=e.parent;t.name=name(e.parent)+String.fromCharCode(97+k)+" #"+id(c);
      });
    }
    const all=[...tracks.values()];
    for(const t of all)t.gaps=t.end-t.start+1>t.rows.size;
    const done=all.filter(t=>t.done).length;
    el("Count").textContent=g.built?done+" / "+tracks.size+" reviewed · "+checked+" recheck":tracks.size+" initial cells";
    el("Progress").max=tracks.size||1;el("Progress").value=done;
    el("Summary").textContent=pendingCount+" pending observations · "+uncertain+" uncertain or unresolvable · "+
      all.filter(t=>t.gaps).length+" tracks with gaps · "+g.checks.length+"/"+total+" full fields checked · "+
      g.divisions.length+" divisions. IDs are provisional until reviewed.";
    el("Sources").textContent=(g.channels||[]).join(" · ")+" "+(g.notes||[]).join(" ");
    for(const k of ["Ids","Back","Confirm","Bulk","Next","Timeline"])el(k).hidden=!g.built;
    el("Build").hidden=g.built;
    el("Tip").textContent=g.built?
      "Confirm cell & next skips rechecks. After watching a track, use Confirm entire trajectory to include rechecks or select a frame range.":
      "Play with Space or browse with ← → to check the F1 masks. Return to F1 to edit and build trajectories.";
    order();
    if(!tracks.has(cell)){
      cell=queue[0]?.cell??all[0]?.cell??null;
      el("List").value=cell;
    }
  }
  function show(on){
    enabled=on;cancel();generation++;galleryKey="";
    document.body.classList.toggle("annotating",on);
    el("Open").textContent=on?"Exit annotation":started?"Resume Ground Truth":"Ground Truth";
    $("pageTitle").textContent=on?"Ground Truth":"Cell segmentation";
    for(const k of ["Side","Head","Notice"])el(k).hidden=!on;
    if(!on)el("Timeline").hidden=true;
  }
  function reset(d){
    started=!!d.hasTruth;data=null;cell=null;tracks.clear();queue=[];
    el("Gallery").open=false;el("Tiles").replaceChildren();el("Filter").value="all";
    el("Order").value="family";el("Follow").checked=true;show(false);
  }
  function position(){
    if(!started)return null;
    return {active:enabled,cell,follow:el("Follow").checked,order:el("Order").value,metric:el("Metric").value};
  }
  async function enter(pos){
    const g=await request("truth",{action:"start"});
    previousMode={scale,cx,cy,compare:$("compare").checked};
    activeEvent=-1;priorView=null;reviewInverse=null;undoTarget=null;
    closeGallery();refreshEvents();clearDraft();tool="pan";setFlagMode(false);
    $("mode").value="Outline";bandMode=$("viewBand").value="";
    if(pos){
      cell=pos.cell;el("Follow").checked=pos.follow!==false;
      el("Order").value=pos.order==="initial"?"initial":"family";
      if(pos.metric)el("Metric").value=pos.metric;
    }else{
      $("compare").checked=g.built;el("Follow").checked=g.built;
      if(!g.built){scale=1;cx=cy=.5;$("frame").value=1;}
    }
    show(true);rebuild(g);
    $("editor").open=true;
    if(!pos&&g.built)select(cell,true);
    await view();el("Head").scrollIntoView({block:"nearest"});
  }
  async function restore(d,pos){
    if(!d.hasTruth)return;
    cell=pos?.cell||null;
    if(pos?.active)await enter(pos);
  }
  el("Open").onclick=()=>task(enabled?"Leaving annotation…":"Preparing Ground Truth…",async()=>{
    if(enabled){
      show(false);clearDraft();tool="pan";
      if(previousMode){({cx,cy,scale}=previousMode);$("compare").checked=previousMode.compare;}
      await view();savePosition();
    }else{
      const fresh=!started;
      await enter();if(fresh)scheduleSave();else savePosition();
    }
  });
  async function refresh(){
    if(started)rebuild(await request("truth",{action:"read"}));
    if(!enabled)el("Timeline").hidden=true;
  }
  function controls(locked){
    el("Return").hidden=!enabled||!!data?.built||total<2;
    el("Return").disabled=locked||(!playing&&!index());
    el("Open").hidden=!token||counts.size!==total;
    el("Open").disabled=locked;
    if(started)$("all").disabled=$("single").disabled=$("maskFile").disabled=true;
    else $("all").disabled=$("single").disabled=locked||!token;
    if(!enabled)return;
    for(const item of document.querySelectorAll("#gtSide button,#gtSide select,#gtSide input,#gtHead button,#gtNotice button,#gtTimeline button"))item.disabled=locked;
    const r=at(index()),built=data?.built;
    for(const k of ["Status","Reason","State","Error","Good","Maybe","Bad"])el(k).disabled=locked||!r||!!r.removed;
    el("Remove").disabled=locked||!r||!!r.id;
    el("Invisible").disabled=locked||!!r?.id;
    el("Repair").disabled=locked||!built||!index()||index()===total-1;
    el("Confirm").disabled=el("Bulk").disabled=locked||!tracks.has(cell);
    el("Build").disabled=locked||playing||index()!==0;
    el("Use").disabled=locked||keys.length<2;
    el("Unlink").disabled=locked||!data?.divisions.some(d=>d.parent===cell);
    el("Field").disabled=locked||scale>1;
    el("FrameConfirm").disabled=locked||scale>1;
    el("Select").disabled=locked||previewOnly();
    if(previewOnly())for(const k of ["Good","Maybe","Bad","Status","Reason","State","Error"])el(k).disabled=true;
  }
  function previewOnly(){
    return enabled&&!data?.built&&(playing||index()!==0);
  }
  el("Return").onclick=()=>goFrame(0);
  function range(){
    const t=tracks.get(cell);
    return enabled&&data?.built&&t?[t.start,t.end]:null;
  }
  function closest(i){
    const t=tracks.get(cell);
    if(!t)return;
    if(t.rows.has(i))return t.rows.get(i);
    let best,dist=Infinity;
    for(const [j,r] of t.rows)if(Math.abs(j-i)<dist){dist=Math.abs(j-i);best=r;}
    return best;
  }
  function select(c,jump=true){
    cancel();pauseLoop();cell=c;el("List").value=c;galleryKey="";
    const t=tracks.get(c);
    if(!t)return;
    if(jump)$("frame").value=(t.check?[...t.rows].find(([,r])=>recheck(r))[0]:t.start)+1;
    if(el("Follow").checked&&scale<=1)scale=Math.max(1,Math.min(width,height)/85);
  }
  function visit(c,jump=true){
    if(busy||pending)return;
    select(c,jump);savePosition();view();
  }
  function neighbor(step){
    if(!queue.length)return;
    const n=queue.findIndex(t=>t.cell===cell);
    return queue[(n+step+queue.length)%queue.length].cell;
  }
  function action(type,extra={},then){
    if(busy||pending)return;
    task("Updating annotation…",async()=>{
      const result=await confirmedRequest(more=>request("truth",{action:type,cell,version:data.version,...extra,...more}));
      if(!result)return;
      rebuild(result);cancel();
      if(then)then();
      scheduleSave();await view();
    });
  }
  el("Build").onclick=()=>{
    if(!confirm("Confirm all unmarked cells across the full F1 image and create provisional tracks? Uncertain cells stay uncertain."))return;
    action("build",{},()=>{
      $("compare").checked=el("Follow").checked=true;
      el("Filter").value="all";order();select(queue[0]?.cell);
    });
  };
  el("List").onchange=()=>{visit(Number(el("List").value));el("List").blur();};
  for(const k of ["Order","Filter"])el(k).onchange=()=>{order();if(queue.length)visit(queue[0].cell);};
  el("Back").onclick=()=>visit(neighbor(-1));
  el("Next").onclick=()=>visit(neighbor(1));
  el("Confirm").onclick=()=>{
    const t=tracks.get(cell);
    if(!t)return;
    if(!confirm("Confirm the unmarked observations for Cell "+name(cell)+" across "+t.rows.size+" frames? Uncertain observations and rechecks will stay separate."))return;
    const next=neighbor(1);
    action("confirmCell",{},()=>{
      if(tracks.get(cell)?.check){
        select(cell);el("Tip").textContent="Review each changed observation with C, U or X. Resolve any removed masks.";
      }else if(queue.length)select(queue.some(t=>t.cell===next)?next:queue[0].cell);
    });
  };
  function batchSummary(t,first,last,include){
    let fresh=0,checks=0;
    for(const [i,r] of t.rows){
      if(i<first||i>last||!r.id||r.removed||["Uncertain","Unresolvable"].includes(r.status))continue;
      if(recheck(r)){if(include)checks++;}
      else if(unreviewed(r))fresh++;
    }
    return {fresh,checks,count:fresh+checks};
  }
  function batchPreview(){
    const t=tracks.get(cell),scope=el("Scope").value,range=scope==="range";
    el("Bounds").hidden=!range;
    const first=range?el("First").valueAsNumber-1:t.start;
    const last=range?el("Last").valueAsNumber-1:t.end;
    const includeRechecks=range?el("Include").checked:scope==="all";
    const valid=Number.isInteger(first)&&Number.isInteger(last)&&first>=t.start&&last<=t.end&&first<=last;
    const {fresh,checks,count}=valid?batchSummary(t,first,last,includeRechecks):{count:0};
    el("PreviewCount").textContent=!valid?"Enter a valid range within this track.":
      !count?"No eligible observations in this selection.":
      "F"+(first+1)+"–"+(last+1)+" · "+fresh+" unreviewed + "+checks+" rechecks";
    el("Accept").textContent=count?"Confirm "+count+" frame"+(count===1?"":"s"):"Confirm";
    el("Accept").disabled=!count;
    return count?{first,last,includeRechecks}:null;
  }
  el("Bulk").onclick=()=>{
    const t=tracks.get(cell);
    if(!t||pending||busy)return;
    if(playing){pauseLoop();view();}
    el("BatchTitle").textContent="Confirm trajectory · Cell "+name(cell);
    el("Span").textContent="F"+(t.start+1)+"–"+(t.end+1)+" · "+t.rows.size+" observations";
    el("Scope").value="all";el("Include").checked=true;
    for(const k of ["First","Last"]){
      const field=el(k);
      field.min=t.start+1;field.max=t.end+1;
      field.value=k==="First"?field.min:field.max;
    }
    batchPreview();el("Batch").showModal();
  };
  for(const k of ["Scope","Include","First","Last"])el(k).oninput=batchPreview;
  el("Dismiss").onclick=()=>el("Batch").close();
  el("Accept").onclick=()=>{
    const options=batchPreview();
    if(!options)return;
    el("Batch").close();
    action("confirmTrajectory",options,()=>{
      const count=data.log.at(-1).priorStatuses.length;
      el("Tip").textContent="Confirmed "+count+" frame"+(count===1?"":"s")+" for Cell "+name(cell)+
        ". "+(tracks.get(cell)?.check?"Some observations still need review.":"Use ↓ to move to the next cell.");
    });
  };
  el("Follow").onchange=()=>{if(el("Follow").checked)select(cell,false);else scale=1;view();savePosition();};
  function full(){
    pauseLoop();cancel();el("Follow").checked=false;scale=1;cx=cy=.5;view();
  }
  el("Full").onclick=full;
  $("fit").addEventListener("click",()=>{if(enabled){el("Follow").checked=false;controls(false);}});
  for(const [key,list] of Object.entries(options)){
    el(key).replaceChildren(...list.map(s=>new Option(s||"None",s)));
    el(key).onchange=()=>action("annotate",{[key.toLowerCase()]:el(key).value});
  }
  for(const [key,status] of [["Good","Confirmed"],["Maybe","Uncertain"],["Bad","Unresolvable"]])
    el(key).onclick=()=>action("annotate",{status});
  el("Field").onclick=()=>{if(scale===1)action("field",{},unchecked);else full();};
  el("FrameConfirm").onclick=()=>{
    if(scale===1&&confirm("Confirm all unmarked cells in this field? Uncertain and changed observations stay separate."))action("confirmFrame");
  };
  function unchecked(){
    const i=data.frames.findIndex((_,j)=>!data.checks.includes(j));
    if(i>=0){$("frame").value=i+1;full();}
    else el("Tip").textContent="All full fields have been checked.";
  }
  el("Inspect").onclick=unchecked;
  function findIssue(global){
    const ids=global?[...tracks.keys()]:[cell];
    const list=ids.flatMap(c=>[...tracks.get(c)?.rows||[]].filter(([,r])=>recheck(r)||unreviewed(r)&&problem(r)).map(([i])=>[c,i]));
    if(!list.length){el("Tip").textContent="No pending flagged observations in this selection.";return;}
    const pos=list.findIndex(([c,i])=>c===cell&&i===index());
    const [c,i]=list[(pos+1)%list.length];
    el("Follow").checked=true;$("frame").value=i+1;visit(c,false);
  }
  el("Problem").onclick=()=>findIssue(false);
  el("Find").onclick=()=>findIssue(true);
  for(const [k,kind] of [["Seg","segmentation"],["Tracks","tracking"]])el(k).onclick=()=>{
    const incomplete=data.checks.length!==total||[...tracks.values()].some(t=>!t.done||t.gaps);
    if(incomplete&&!confirm("Coverage is incomplete. Export a draft with review flags?"))return;
    task("Exporting reference…",async()=>download(await request("truth-export",{kind}),"_"+kind+(incomplete?"_draft":"_reference")+".zip"));
  };


  function frame(i){
    if(!enabled)return;
    if(previewOnly()){cancel();tool="pan";}
    if(pick&&pickIndex!==i)cancel();
    const t=tracks.get(cell),r=at(i),near=closest(i);
    if(near&&el("Follow").checked){cx=(near.x+.5)/width;cy=(near.y+.5)/height;}
    const title=t?"Cell "+name(cell):"No cell selected";
    el("Title").textContent=title;
    el("Current").textContent=title+" · "+(r?label(r):"No observation");
    el("Issue").textContent=r?[r.flag,...(r.issues||[]),r.agreement!=null&&r.agreement<.7?"Low agreement":""].filter(Boolean).slice(0,3).join(" · "):
      "Check for a missed mask or mark a period of invisibility.";
    el("Obs").textContent="F"+(i+1)+(r?.id?" · Mask "+r.id:"")+(r?.origin?" · "+r.origin:"");
    const family=data.divisions.find(d=>d.parent===cell);
    el("Lineage").textContent=t?["F"+(t.start+1)+"–"+(t.end+1),t.parent?"Parent "+name(t.parent):"",
      family?"Children "+family.children.map(name).join(", "):"",t.edge?"Boundary contact":"",t.gaps?"Has gaps":""].filter(Boolean).join(" · "):"";
    for(const [key,values] of Object.entries(options))el(key).value=r?.[key.toLowerCase()]||values[0];
    el("Field").textContent=data.checks.includes(i)?"Checked · next":"Field checked";
    if(!data.built){
      if(previewOnly()){
        el("Current").textContent="F"+(i+1)+" · Preview only";
        el("Issue").textContent="Return to F1 to edit. Cell IDs start after you build trajectories.";
        el("Obs").textContent="Previewing F"+(i+1);
      }
      return;
    }
    plot();gallery();
    for(const item of el("Tiles").children)item.setAttribute("aria-current",String(Number(item.dataset.frame)===i));
  }
  function colors(i){
    const map={};
    for(const r of data?.frames[i]||[]){
      if(!r.id)continue;
      map[r.id]=r.cell===cell?"current":recheck(r)?"issue":
        ["Uncertain","Unresolvable"].includes(r.status)?"unknown":
        r.edge?"edge":r.status==="Confirmed"?"confirmed":problem(r)?"issue":"other";
    }
    return map;
  }
  function labels(ctx,g,i){
    if(!enabled||comparisonBand()||i<0||i>=total)return;
    for(const r of data.frames[i]){
      if(!r.id&&r.cell!==cell)continue;
      if(!r.cell)continue;
      const x=g.x+(r.x+.5)*g.ratio,y=g.y+(r.y+.5)*g.ratio;
      ctx.save();ctx.translate(x,y);ctx.scale(flipH?-1:1,flipV?-1:1);
      const chosen=r.cell===cell||(i===pickIndex&&keys.includes(r.id));
      ctx.font=(chosen?"bold 13px ":"11px ")+"system-ui";
      ctx.textAlign="center";ctx.textBaseline="middle";
      const text=r.id?id(r.cell):r.removed?"?":"○ "+id(r.cell);
      ctx.lineWidth=3;ctx.strokeStyle="rgba(15,34,30,.92)";ctx.strokeText(text,0,0);
      ctx.fillStyle=chosen?"#ffd05b":"#fff";ctx.fillText(text,0,0);ctx.restore();
    }
  }
  function plot(){
    if(!enabled||!el("Plot").open)return;
    const canvas=el("Graph"),W=canvas.clientWidth,H=canvas.clientHeight;
    if(!W||!H)return;
    const dpr=window.devicePixelRatio||1;canvas.width=W*dpr;canvas.height=H*dpr;
    const ctx=canvas.getContext("2d");ctx.scale(dpr,dpr);
    const metric=el("Metric").value;
    const values=Array.from({length:total},(_,i)=>{
      const r=at(i),p=at(i-1);
      if(!r?.id)return null;
      if(metric==="motion")return p?.id?Math.hypot(p.x-r.x,p.y-r.y):null;
      return r[metric]??null;
    });
    const valid=values.filter(Number.isFinite);
    const fmt=v=>Number.isFinite(v)?Number(v.toPrecision(4)).toString():"—";
    el("Value").textContent=valid.length?"F"+(index()+1)+" · "+fmt(values[index()]):"Unavailable for this cell or input";
    if(!valid.length)return;
    const lo=Math.min(...valid),hi=Math.max(...valid);
    const x=i=>58+i*(W-72)/Math.max(total-1,1),y=v=>H-20-(H-31)*(v-lo)/(hi-lo||1);
    ctx.font="11px system-ui";ctx.fillStyle="#536f65";ctx.fillText(fmt(hi),2,13);ctx.fillText(fmt(lo),2,H-18);
    ctx.fillText("F1",47,H-3);ctx.fillText("F"+total,W-35,H-3);
    ctx.strokeStyle="#bdcec7";ctx.beginPath();ctx.moveTo(58,H-17);ctx.lineTo(W-14,H-17);ctx.stroke();
    ctx.strokeStyle="#087964";ctx.lineWidth=1.7;ctx.beginPath();
    values.forEach((v,i)=>{if(v!=null){if(values[i-1]!=null)ctx.lineTo(x(i),y(v));else ctx.moveTo(x(i),y(v));}});
    ctx.stroke();
    values.forEach((v,i)=>{
      if(v==null)return;
      const flag=problem(at(i));ctx.fillStyle=flag?"#d8523d":"#087964";
      ctx.beginPath();ctx.arc(x(i),y(v),flag?3:1.6,0,2*Math.PI);ctx.fill();
    });
    ctx.strokeStyle="#de9422";ctx.beginPath();ctx.moveTo(x(index()),2);ctx.lineTo(x(index()),H-10);ctx.stroke();
  }
  el("Metric").onchange=plot;el("Plot").ontoggle=plot;
  new ResizeObserver(plot).observe(el("Graph"));
  el("Graph").onclick=e=>goFrame(Math.max(0,Math.min(total-1,Math.round((e.offsetX-58)*(total-1)/Math.max(1,el("Graph").clientWidth-72)))));
  async function gallery(){
    if(!enabled||!data?.built||!el("Gallery").open||!tracks.has(cell))return;
    const key=[cell,data.version,bandMode,$("mode").value].join("/");
    if(galleryKey===key)return;
    galleryKey=key;const job=++generation;
    const target=el("Tiles");target.replaceChildren();
    const jobs=[];
    for(let i=0;i<total;i++){
      const r=at(i),ref=closest(i),button=document.createElement("button"),canvas=document.createElement("canvas");
      button.dataset.frame=i;button.classList.toggle("warning",problem(r)||!r&&i>=tracks.get(cell).start&&i<=tracks.get(cell).end);
      button.setAttribute("aria-current",String(i===index()));
      button.append(canvas,"F"+(i+1)+(r?.id?"":" · —"));
      button.title=r?.flag||r?.state||(r?"Visible":"No observation");
      button.onclick=()=>goFrame(i);target.append(button);
      if(ref)jobs.push({i,ref,canvas});
    }
    const worker=async()=>{
      while(job===generation&&jobs.length){
        const {i,ref,canvas}=jobs.shift();
        try{
          const image=await displayFrame(i);
          if(job===generation)tile(canvas,image,ref.x,ref.y,78);
        }catch{canvas.parentElement.title="Preview unavailable";}
      }
    };
    await Promise.all([worker(),worker(),worker()]);
  }
  el("Gallery").ontoggle=()=>{if(el("Gallery").open)gallery();else{generation++;galleryKey="";}};
  const hints={
    select:"Click a cell to follow it.",
    assign:"Click the mask to assign here. Any displaced mask receives a new ID.",
    swap:"Click the other cell. Their IDs will swap from this frame onward.",
    reconnect:"Click the first mask of the continuation. Tracks must not overlap.",
    invisible:"Click the last known location. No footprint will be drawn.",
    division:"Click each daughter on its first visible frame, then Continue.",
    repair:"Click 2–4 adjacent masks to redistribute their shared boundary, then Continue."
  };
  function cancel(){
    pick=null;keys=[];el("Pick").hidden=true;
  }
  function picking(type){
    if(pending||busy)return;
    pauseLoop();selectTool("pan");$("mode").value="Outline";bandMode=$("viewBand").value="";
    pick=type;keys=[];pickIndex=index();el("Pick").hidden=false;
    el("PickHint").textContent=hints[type];el("Use").hidden=!["division","repair"].includes(type);view();
  }
  for(const [k,type] of Object.entries({Repair:"repair",Select:"select",Assign:"assign",Swap:"swap",Join:"reconnect",Invisible:"invisible",Division:"division"}))
    el(k).onclick=()=>picking(type);
  el("Cancel").onclick=()=>{cancel();paint();};
  el("Break").onclick=()=>{if(confirm("Give this cell a new ID from this frame forward?"))action("break");};
  el("Unlink").onclick=()=>{if(confirm("Remove this lineage link and retain separate IDs?"))action("unlink");};
  el("Remove").onclick=()=>{if(confirm("Remove this mask-free event from the trajectory?"))action("removeEvent");};
  function intercept(point){
    if(!enabled||previewOnly()||tool!=="pan"||!point||comparisonBand())return false;
    if(!pick&&data.built)return false;
    if(pick==="invisible"){action("invisible",{point});return true;}
    const i=index(),intent=pick;
    request("mask-info",{point}).then(r=>{
      if(!enabled||busy||i!==index()||intent!==pick||!r.id)return;
      const row=data.frames[i].find(o=>o.id===r.id);
      if(!row)return;
      if(!intent||intent==="select"){visit(row.cell,false);return;}
      if(["repair","division"].includes(intent)){
        if(keys.includes(r.id))keys=keys.filter(k=>k!==r.id);
        else if(keys.length<(intent==="repair"?4:8))keys.push(r.id);
        el("PickHint").textContent=hints[intent]+" Selected masks · "+keys.join(", ");
        controls(false);paint();return;
      }
      if(confirm(hints[intent]+"\nCell "+name(cell)+" · target "+name(row.cell)+" · F"+(i+1)))action(intent,{key:r.id});
    }).catch(err=>$("message").textContent=err.message);
    return true;
  }
  el("Use").onclick=()=>{
    if(pick==="division"){
      if(confirm("Record "+keys.length+" daughters for cell "+name(cell)+" starting on F"+(index()+1)+"?"))action("division",{keys});
      return;
    }
    task("Predicting from both neighboring frames with SAM 3.1…",async()=>{
      el("PickHint").textContent="Running SAM 3.1 from both directions…";
      const r=await request("repair",{action:"preview",keys});
      repairTicket=r.ticket;
      el("RepairTitle").textContent="Repair F"+(index()+1)+" · "+keys.length+" cells";
      el("RepairInfo").textContent=r.mode+" · Check that each color follows the same cell in both references. Only pixels inside the selected masks can change.";
      const captions=["F"+index()+" · reference","F"+(index()+2)+" · reference","Forward · raw SAM","Backward · raw SAM","Current","Joint proposal"];
      el("Pictures").replaceChildren(...r.pictures.map((url,k)=>{
        const span=document.createElement("span"),img=new Image();propImage(img,url);
        img.alt=captions[k];span.append(captions[k],img);return span;
      }));
      el("ReasonText").textContent=r.reason||r.changed+" pixels reassigned. Check the boundary before accepting.";
      el("Apply").disabled=!!r.reason;cancel();el("Dialog").showModal();
    });
  };
  el("Close").onclick=()=>el("Dialog").close();
  el("Dialog").oncancel=e=>{if(busy)e.preventDefault();};
  el("Apply").onclick=()=>task("Applying joint repair…",async()=>{
    try{
      const r=await confirmedRequest(extra=>request("repair",{action:"apply",ticket:repairTicket,...extra}));
      if(!r)return;
      el("Dialog").close();cellQC.invalidate();undoTarget=reviewInverse=null;
      historyByFrame.set(index(),r);counts.set(index(),r.count);markEdited(index(),{action:"repair",box:r.box});
      scheduleSave();await refresh();await view();
    }catch(e){el("ReasonText").textContent=e.message;}
  });
  function shortcut(key){
    if(!enabled||pending||drag||points.length)return false;
    if(key==="escape"&&pick){cancel();paint();return true;}
    if(key==="f")return true;
    const button=({r:"Repair",u:"Maybe",x:"Bad",c:"Good",arrowup:"Back",arrowdown:"Next",enter:"Confirm"})[key];
    if(!button||el(button).hidden)return false;
    el(button).click();return true;
  }
  return {controls,frame,colors,labels,active:()=>enabled,refresh,reset,restore,position,range,shortcut,cancel,intercept,previewOnly};
})();
