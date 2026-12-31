"use strict";

// Quality is a derived view over the primary masks. Never change labels or review flags here.
const cellQC = (() => {
  let report, stopping=false, inspected, extra=[], ticket=0;
  const labels={Reliable:"Reliable",Review:"Uncertain",Low:"Low quality",Edited:"Edited"};
  const settings=["qualityCross","qualityTta","qualityMargin","qualitySigma","qualityDefects"];
  const layers=["seg","confidence","fov","spectral"];
  const format=(n,digits=2)=>n==null?"—":Number(n).toFixed(digits);
  const percent=x=>x==null?"—":format(100*x,1)+"%";
  const status=message=>$("qualityStatus").textContent=message;
  const isOverlay=()=>!!report && $("mode").value==="Quality";
  const windowOptions=()=>({margin:Number($("qualityMargin").value),sigma:Number($("qualitySigma").value),
    defects:Number($("qualityDefects").value),cross:$("qualityCross").checked,tta:$("qualityTta").checked});
  function lock(locked){
    $("qualityRun").disabled=locked||!token||counts.size!==total;
    $("qualityControls").disabled=$("qualityToggle").disabled=locked;
  }
  function clear(message){
    ticket++;
    report=inspected=null;
    if($("mode").value==="Quality")$("mode").value="Outline";
    $("mode").querySelector('option[value="Quality"]')?.remove();

    for(const id of ["qualityInfo","qualityResults","qualityLegend"])$(id).hidden=true;
    $("qualityToggle").textContent="QC settings";
    $("qualityNote").textContent="";
    $("qualityRun").textContent="Run QC";
    status(message);
  }
  function invalidate(){
    if(!report)return;
    clear("Masks or review evidence changed. Run QC to refresh.");
    request("quality/invalidate",{}).catch(error=>status(error.message));
    refreshEvents();
  }
  function bandList(){
    const available=[snapshot.wavenumber,snapshot.aux_band,...extra].filter(Boolean);
    $("qualityBands").textContent="Available · "+available.join(", ")+" cm⁻¹. Effective area uses 1555 only.";
    $("linkSpectra").hidden=snapshot.stage==="raw"||([1085,1555,1658,1740].every(w=>available.includes(w))&&
      !(snapshot.stage==="baseline"&&snapshot.wavenumber===1555));
  }
  function reset(data){
    clear("Check segmentation, visibility and spectral measurements.");
    $("cellQuality").hidden=$("qualityToggle").hidden=!integrated||!snapshot;
    if($("cellQuality").hidden)return;
    extra=data.measurementBands||[];
    bandList();
    for(const id of settings){
      const el=$(id);
      if(el.type==="checkbox")el.checked=el.defaultChecked;
      else el.value=el.defaultValue;
    }
    $("qualityMode").value="seg";
  }
  function values(){
    return {valid:!!report,layer:$("qualityMode").value,band:$("qualityBand").value};
  }
  function install(data,saved={}){
    if(!data.frames)return;
    report=data;
    if(!$("mode").querySelector('[value="Quality"]'))$("mode").add(new Option("Segmentation QC","Quality"));
    for(const [k,id] of Object.entries({margin:"qualityMargin",sigma:"qualitySigma",defects:"qualityDefects",cross:"qualityCross",tta:"qualityTta"})){
      const el=$(id);
      if(el.type==="checkbox")el.checked=data.settings[k];else el.value=data.settings[k];
    }
    $("qualityBand").replaceChildren(...data.bands.map(w=>new Option(w+" cm⁻¹",w)));
    $("qualityBand").value=data.bands.includes(Number(saved.band))?saved.band:snapshot.wavenumber;
    $("qualityMode").value=layers.includes(saved.layer)?saved.layer:"seg";
    $("qualityResults").hidden=false;
    $("qualityRun").textContent="Run again";
    $("qualityNote").textContent=data.notes.join(" ");
    const rows=report.frames.flat();
    const hasAgreement=rows.some(r=>r.agreement!=null);
    $("qualityMode").querySelector('[value="confidence"]').disabled=!hasAgreement;
    if(!hasAgreement&&$("qualityMode").value==="confidence")$("qualityMode").value="seg";
    const tested=rows.filter(r=>r.tta!=null).length;
    status(total+" frames · "+rows.length.toLocaleString()+" instances · "+tested.toLocaleString()+" tested with TTA");
    summarize();
    refreshEvents();
  }
  async function restore(data){
    if(integrated&&data.hasQC)install(await request("quality/report",{}),data.review.cellSelection);
  }
  function level(value){
    if(value==="Edited")return "edited";
    if(value==="Full"||value==="Reliable")return "good";
    if(value==="Low"||value==="Border")return "low";
    return "review";
  }
  function color(r){
    switch($("qualityMode").value){
      case "confidence":return ({High:"good",Medium:"review",Low:"low"})[r.confidence]||"unknown";
      case "spectral":return level(r.bands[$("qualityBand").value]);
      case "fov":return level(r.fov);
      default:return level(r.seg);
    }
  }
  function colors(i){
    return Object.fromEntries(report.frames[i].map(r=>[r.id,color(r)]));
  }
  function boundaryContext(e){
    if(!report)return null;
    const [x,y,b,h]=e.box;
    const cells=report.frames[e.index].filter(r=>{
      const [u,v,right,bottom]=r.box;
      const area=Math.max(0,Math.min(b,right)-Math.max(x,u))*Math.max(0,Math.min(h,bottom)-Math.max(y,v));
      return area>=.3*Math.min((right-u)*(bottom-v),(b-x)*(h-y));
    });
    if(!cells.some(r=>r.fov==="Border"))return null;
    return cells.every(r=>r.fov==="Border")?"edge":"mixed";
  }
  function plot(id,series){
    const canvas=$(id),ctx=canvas.getContext("2d");
    ctx.clearRect(0,0,canvas.width,canvas.height);
    const max=Math.max(1,...series),dx=canvas.width/series.length;
    ctx.fillStyle="#168473";
    series.forEach((count,j)=>{
      const h=count/max*(canvas.height-6);
      ctx.fillRect(j*dx,canvas.height-h,Math.max(1,dx-2),h);
    });
    canvas.title="Peak count "+max;
    canvas.onmousemove=e=>{
      const k=Math.min(series.length-1,Math.floor(e.offsetX/canvas.clientWidth*series.length));
      canvas.title=(id==="selectionPlot"?"Frame "+(k+1):"IoU "+format(k/10,1)+"–"+format((k+1)/10,1))+" · "+series[k];
    };
  }
  function table(root,head,rows){
    const t=document.createElement("table");
    for(const [i,row] of [head,...rows].entries()){
      const tr=t.insertRow();
      for(const v of row){
        const c=document.createElement(i?"td":"th");c.textContent=v;tr.append(c);
      }
    }
    root.append(t);
  }
  function summarize(){
    const all=report.frames.flat(),n=all.length;
    const tested=all.filter(r=>r.agreement!=null);
    if(tested.length){
      $("qualityNote").textContent=report.notes.join(" ")+" Input agreement · "+
        ["High","Medium","Low","Uncertain"].map(v=>v+" "+tested.filter(r=>r.confidence===v).length).join(" · ");
    }
    const tally=fn=>{
      const counts={good:0,edited:0,review:0,low:0};
      for(const r of all)counts[fn(r)]++;
      return [counts.good+counts.edited,counts.review,counts.low];
    };
    const totals=Object.keys(labels).map(k=>all.filter(r=>r.seg===k).length);
    $("qualityCount").textContent=totals.map((count,i)=>count+" "+Object.values(labels)[i].toLowerCase()).join(" · ");
    $("qualityStrip").replaceChildren(...totals.map((count,i)=>{
      const part=document.createElement("span");
      part.style.width=100*count/(n||1)+"%";
      part.style.background=["#168473","#edb345","#df6559","#549bea"][i];return part;
    }));
    const band=$("qualityBand").value,root=$("qualityTables");
    root.replaceChildren();
    table(root,["All frames","Good","Review","Low"],[
      ["Outlines incl. edits",...tally(r=>level(r.seg))],["Band "+band,...tally(r=>level(r.bands[band]))]]);
    table(root,["Visibility","Full","Near","Border"],[["Masks",...tally(r=>level(r.fov))]]);
    const histogram=Array(10).fill(0),issues=new Map();
    for(const r of all){
      if(r.temporal!=null)histogram[Math.min(9,Math.floor(r.temporal*10))]++;
      for(const text of r.reasons)issues.set(text,(issues.get(text)||0)+1);
    }
    plot("selectionPlot",report.frames.map(rows=>rows.length));
    plot("qualityHist",histogram);
    $("qualityReasons").textContent=all.filter(r=>r.manual).length+" edited instances · "+
      report.missing.length+" empty event regions. Flags can overlap. "+
      [...issues].sort((a,b)=>b[1]-a[1]).map(([text,c])=>text+" "+c).join(" · ");
  }
  function updateView(){
    $("qualityLegend").hidden=!isOverlay();
    const layer=$("qualityMode").value;
    const help=({
      seg:Object.values(labels),confidence:["High","Medium","Low","Unmatched"],
      fov:["Full","Near edge","Border"],spectral:["Reliable","Review","Low quality"]
    })[layer];
    $("qualityLegend").querySelectorAll("span i").forEach((dot,i)=>{
      if(i===4)return;
      dot.parentNode.hidden=!help[i];
      if(help[i])dot.parentNode.lastChild.textContent=help[i];
      if(i===3)dot.style.background=layer==="confidence"?"#9871bf":"#549bea";
    });
    $("qualityBand").parentElement.hidden=layer!=="spectral";
    $("qualityInfo").hidden=true;
    inspected=null;ticket++;
    if(!report)return;
    $("qualityToggle").textContent=isOverlay()?"Hide QC":"Show QC";
    const rows=report.frames[index()]||[];
    const missing=report.missing.filter(e=>e.index===index()).length;
    $("qualityFrame").textContent=(missing?missing+" undetected · ":"")+$("qualityMode").selectedOptions[0].text+" · "+
        rows.length+" masks · "+rows.filter(r=>r.fov==="Border").length+" touching edge";
  }
  function show(){
    if(!report){
      $("cellQuality").scrollIntoView({block:"center"});return;
    }
    pauseLoop();closeGallery();activeEvent=-1;tool="pan";clearDraft();
    bandMode=$("viewBand").value="";
    $("mode").value="Quality";$("compare").checked=false;
    refreshEvents();view();
  }
  function showDetails(r){
    const panel=$("qualityInfo");
    panel.replaceChildren();
    panel.hidden=false;
    if(!r){panel.textContent="No mask at this pixel.";return;}
    let root=panel;
    const line=(text,cls="")=>{
      const div=document.createElement("div");div.className=cls;div.textContent=text;root.append(div);return div;
    };
    const heading=line("F"+(r.index+1)+" · Mask "+r.id+" · "+labels[r.seg]+" outline","inline");
    const close=document.createElement("button");close.className="secondary";close.textContent="Close";
    close.onclick=()=>{panel.hidden=true;};heading.append(close);
    line([r.area+" px²",r.fov+" · "+r.distance+" px to edge",r.state+(r.state==="Spread"?" (assumed)":" (event)"),
      r.manual?"Manual edit on record":""].filter(Boolean).join("　"));
    line([1555,1658].filter(w=>r.bands[w]).map(w=>w+" cm⁻¹ mean "+format(r.bands[w].mean,5)).join("　"));
    const edit=document.createElement("button"), flag=document.createElement("button");
    edit.textContent="Edit mask";flag.textContent="Flag for review";
    edit.className=flag.className="secondary";
    edit.onclick=()=>openTool("pan");
    flag.onclick=()=>flagCell(r);
    panel.append(edit,flag);
    const details=title=>{
      const box=document.createElement("details"),summary=document.createElement("summary");
      summary.textContent=title;box.append(summary);panel.append(box);return box;
    };
    root=details("Detailed metrics");
    if(r.reasons.length)line(r.reasons.join(" · "));
    line("Circularity "+format(r.circularity)+" · Solidity "+format(r.solidity)+" · Aspect ratio "+format(r.aspect)+" · Components "+r.components);
    line("Footprint "+r.area+" px² · Valid "+r.valid+" · Defects "+percent(r.defect_fraction)+
      " · Effective at 1555 "+(r.signal_area??"—")+" px² · Coverage "+percent(r.coverage));
    line("IoU · Previous "+format(r.previous_iou)+" · Next "+format(r.next_iou)+" · 1555/1658 "+
      format(r.cross)+" · TTA "+format(r.tta)+" · Boundary support "+percent(r.boundary));
    if(r.agreement!=null){
      line("Input agreement · "+r.confidence+" · Minimum IoU "+format(r.agreement)+
        " · 1555 − 1502 "+format(r.difference_iou)+" · 90/10 "+format(r.blend_iou));
      line("Boundary stability (±1 px) "+percent(r.boundary_stability)+" · Largest area difference "+
        percent(r.comparison_area_delta)+(r.disagreement?" · "+r.disagreement:""));
    }
    root=details("Spectral measurements");
    table(root,["cm⁻¹","Mean","Sum","Median","SD","CNR","QC"],Object.entries(r.bands).map(([wave,b])=>
      [wave,format(b.mean,5),format(b.sum,4),format(b.median,5),format(b.sd,5),format(b.cnr),b.quality]));
    line("1555 / 1658 · "+format(r.ratio_1555_1658,4)+"　Sums use valid pixels only. "+Object.entries(r.bands)
      .filter(([,b])=>b.reasons.length).map(([wave,b])=>wave+" · "+b.reasons.join(", ")).join("　"),"hint");
  }
  async function inspectPoint(point){
    const t=++ticket;
    try{
      const {cell}=await request("quality/cell",{point});
      if(t===ticket){inspected=cell;showDetails(cell);}
    }catch(error){$("message").textContent=error.message;}
  }

  function run(){
    if(!settings.every(id=>$(id).reportValidity()))return;
    task("Running cell QC…",()=>runBatch());
  }
  async function runBatch(){
      stopping=false;
      $("qualityStop").hidden=$("qualityProgress").hidden=false;
      $("qualityProgress").max=total;$("qualityProgress").value=0;
      let committed=false;
      try{
        const saved=values();
        await request("quality/start",{settings:windowOptions(),events});
        for(let i=0;i<total&&!stopping;i++){
          status("Checking frame "+(i+1)+" / "+total);
          $("status").textContent="Cell QC · "+(i+1)+" / "+total;
          const result=await request("quality/step",{index:i});
          $("qualityProgress").value=i+1;
          if(result.frames){
            committed=true;
            install(result,saved);
            await view();
            scheduleSave();
          }
        }
      }finally{
        $("qualityStop").hidden=$("qualityProgress").hidden=true;
        if(!committed){
          status("QC incomplete. No new results applied.");
          await request("quality/stop",{}).catch(()=>{});
        }
      }
  }
  async function link(file){
    const result=await request("spectra",file);
    if(result.aux_band&&!snapshot.aux_band){
      snapshot.aux_band=result.aux_band;
      $("viewBand").add(new Option(snapshot.aux_band+" cm⁻¹ · reference","aux"));
      $("crossOption").hidden=false;
    }
    pendingProcessingZip=result.needRaw?file:null;
    if(result.needRaw)$("relink").hidden=false;
    updateEvidence(result.evidence);
    extra=result.measurementBands;bandList();invalidate();
    status(result.needRaw?"Link the original raw folder to restore comparison inputs.":"Inputs updated. Check masks, then run QC.");
    scheduleSave();
  }
  document.addEventListener("DOMContentLoaded",()=>{
    if(!integrated)return;
    $("qualityRun").onclick=run;
    $("qualityStop").onclick=()=>{stopping=true;status("Stopping after this frame…");};
    $("qualityShow").onclick=show;
    $("qualityToggle").onclick=()=>{if(isOverlay()){$("mode").value="Outline";view();}else show();};

    $("qualityMode").onchange=()=>{show();scheduleSave();};
    $("qualityBand").onchange=()=>{
      summarize();if(isOverlay())view();scheduleSave();
    };
    for(const id of settings)$(id).onchange=()=>{
      if(report)status("Settings changed. Run again to update QC.");
    };
    $("qualityCsv").onclick=()=>task("Exporting cell QC…",async()=>{
      download(await request("quality/csv",{}),"_Cell_QC.csv");
    });
    $("linkSpectra").onclick=()=>$("spectraFile").click();
    $("spectraFile").onchange=()=>{
      const file=$("spectraFile").files[0];$("spectraFile").value="";
      if(!file)return;
      task("Verifying and reconstructing comparison inputs…",async()=>{
        await link(file);
        await view();
      });
    };
  });
  return {lock,reset,invalidate,install,restore,values,colors,updateView,isOverlay,inspectPoint,boundaryContext,link,runBatch};
})();
