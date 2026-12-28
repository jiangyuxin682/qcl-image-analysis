/* Full-image gold coordinates belong to this dataset. Only numerical controls
 * participate in the comparison workspace's parameter sharing. */
'use strict';
const goldUI = (() => {
  const value = id => $('#gold-'+id).value;
  const pattern = () => $('#preview-pattern').value;
  const band = () => +$('#preview-band').value;
  const enabled = () => $('#has-gold').value==='yes';
  const local = () => pattern()!==state.patterns[0];
  const required = () => value('position')==='both'?['left','right']:[value('position')];
  const baseAdjusted = () => required().some(side=>manualSides.has(side));
  const active = () => value('position')==='both' ? value('active') : value('position');
  const rawView = () => state.canvases.find(v=>v.kind==='full_raw' && state.step===3);
  const keys = ['x_min','x_max','y_min','y_max'];
  const statistics={median:'Median',mean:'Mean',mad:'MAD rejection'};
  let base={}, edits={}, positions={}, pixels=[], revision=0, timer;
  let manualSides=new Set(), pending=false, problem='', savedConfig=null;
  const committed=()=>!state.normalizationDirty&&state.maxStep>=4;
  // A reproduced project displays its saved reference until the next calculation.
  const referencePattern=()=>committed()&&savedConfig?.reference_pattern||state.patterns[0];
  const referenceBand=()=>committed()&&savedConfig?.reference_band||state.bands[0];
  const globalMode=()=>committed()&&savedConfig?.method==='global';
  const missing=()=>required().filter(side=>!base[side]);
  const complete=()=>state.patterns.every(p=>positions[p]);
  const failures=()=>state.patterns.filter(p=>positions[p]?.error);

  function reset(data){
    const config=data?.gold_config||{};
    savedConfig=data&&!data.applied_settings?config:null;
    base={...config.rois};edits={...config.overrides};positions={...data?.gold_positions};
    manualSides=new Set(config.manual_sides||(config.method==='manual'?Object.keys(base):[]));
    if(savedConfig?.reference_pattern&&savedConfig.reference_pattern!==state.patterns[0]){
      // Rebase future edits on the saved rectangle for the first selected pattern.
      base={...positions[state.patterns[0]]?.rois};
      manualSides=new Set(edits[state.patterns[0]]?Object.keys(base):[]);
      delete edits[state.patterns[0]];
    }
    pending=false;problem='';
    if(data){
      const defaults={position:'right',weighting:'pooled',z:3.5,margin:3,max:20};
      for(const [key,fallback] of Object.entries(defaults))$('#gold-'+key).value=config[key==='max'?'max_shift':key]??fallback;
      $('#gold-statistic').value=statistics[config.statistic]?config.statistic:'median';
    }
    $('#gold-advanced').open=$('#gold-details').open=false;
    clearPreview();
  }

  function payload(){
    const config={method:'automatic',position:value('position'),statistic:value('statistic'),
      weighting:value('weighting'),selection:'independent',tracking:'auto',
      reference_pattern:state.patterns[0],reference_band:state.bands[0],max_shift:+value('max'),
      margin:+value('margin'),z:+value('z'),rois:base,overrides:edits,
      manual_sides:[...manualSides].filter(side=>required().includes(side))};
    return {has_gold:enabled(),gold_config:config,robust_z_threshold:+$('#qc-z').value,
      relative_threshold:+$('#qc-deviation').value/100};
  }

  function controls(){
    const both=value('position')==='both',global=globalMode();
    $('#gold-options').hidden=$('#gold-editor').hidden=$('#gold-live').hidden=!enabled();
    for(const n of $$('input[name="gold-side"]'))n.checked=n.value===value('position');
    $('#gold-coordinates').hidden=$('#show-gold-roi').parentElement.hidden=global;
    $('#gold-active').parentElement.hidden=!both||global;
    $('#gold-weighting').parentElement.hidden=!both;
    $('#gold-z').parentElement.hidden=value('statistic')!=='mad';
    const needsBase=local()&&missing().length>0;
    for(const k of keys)$('#gold-'+k).disabled=needsBase;
    $('#gold-edit-hint').textContent=global?'Showing saved full-image pixels. Restore automatic ROI to start a new track.':
      needsBase?'Define the base ROI on '+state.patterns[0]+' first.':
      local()?'Editing '+pattern()+' only. Restore automatic ROI to remove its adjustment.':
      'Drag to adjust the base ROI or enter bounds. Upper bounds are excluded.';
    const slope=rectangles()[active()]?.slope;
    if(!global&&!needsBase&&slope){
      const angle=(Math.atan(slope)*180/Math.PI).toFixed(2);
      const scope=local()?pattern()+' only':'the base ROI';
      $('#gold-edit-hint').textContent='Tilt '+angle+'° from vertical · X bounds at mid-height. Drag or edit bounds to replace '+scope+' with a rectangle.';
    }
    const method=baseAdjusted()?'Manually adjusted ROI':'Gold ROI detected';
    const hint=$('#gold-mode-hint');
    const legacy=committed()&&savedConfig&&(global||savedConfig.tracking!=='auto'||savedConfig.selection!=='independent'||!statistics[savedConfig.statistic]);
    hint.className=problem?'error':'';
    hint.textContent=legacy?'Showing saved project selections. Recalculation uses automatic X tracking and independent pixels.':
      problem||((missing().length?(pending?'Detecting gold…':'Waiting for gold ROI'):method)+' · '+statistics[value('statistic')]+' · Automatic X');
    $('#gold-plan').hidden=global;
    $('#gold-qc').hidden=!committed()||!enabled();
    $('#gold-reference').textContent=referencePattern()+' · '+referenceBand()+' cm⁻¹';
    const action=$('#normalize');
    action.textContent=committed()?'Continue to on-MS region →':
      enabled()?'Calculate reflectance':'Skip reflectance · continue with raw intensity →';
    action.disabled=!committed()&&enabled()&&(pending||!!problem||!!missing().length||!complete()||!!failures().length);
    const flagged=committed()&&enabled()?state.qc.filter(row=>row.reference_valid===false).length:0;
    $('#normalization-status').textContent=committed()?
      (enabled()?'Reflectance calculated. '+(flagged?flagged+' reference(s) flagged. Review the QC plots.':'Review the images and QC plots below.'):'Raw intensity selected.'):
      !enabled()?'Each image will use its raw intensity.':failures().length?'Correct the flagged patterns before calculating.':'';
  }

  function rectangles(){
    if(committed()&&positions[pattern()]?.rois)return positions[pattern()].rois;
    if(!local())return base;
    return edits[pattern()]||positions[pattern()]?.rois||base;
  }
  function updateCoords(){
    const roi=rectangles()[active()];
    for(const k of keys)$('#gold-'+k).value=roi?.[k]??'';
  }
  function saveROI(roi){
    if(local()){
      edits[pattern()]={...rectangles(),[active()]:roi};
      delete positions[pattern()];
    }else{
      positions={};base[active()]=roi;manualSides.add(active());
    }
  }
  for(const key of keys){
    const label=el('label',key.replace('_',' ')),input=el('input');
    input.id='gold-'+key;input.type='number';input.min=0;
    input.oninput=()=>{
      saveROI(Object.fromEntries(keys.map(k=>[k,+$('#gold-'+k).value])));
      changed();
    };
    label.append(input);$('#gold-coordinates').append(label);
  }

  function paint(draft){
    const view=rawView();if(!view)return;
    const {canvas,image}=view,ctx=canvas.getContext('2d');
    ctx.drawImage(image,0,0,canvas.width,canvas.height);
    if(enabled() && $('#show-gold-pixels').checked){
      ctx.fillStyle='rgba(0,234,255,.65)';
      for(const [y,x] of pixels)ctx.fillRect(x,y,1,1);
    }
    const regions=[];
    if(enabled()&&!globalMode()&&$('#show-gold-roi').checked){
      for(const side of required()){
        regions.push({roi:side===active()&&draft?draft:rectangles()[side],
          color:side===active()?'#81ff26':'#ffcc40'});
      }
    }
    drawROIOverlay(canvas,regions);
  }

  function bind(view){
    const canvas=view.canvas;
    let start;
    const point=e=>{
      const r=canvas.getBoundingClientRect(),p=QCLImages.eventPoint(e,canvas);
      return [Math.min(canvas.width,Math.max(0,(p.clientX-r.left)*canvas.width/r.width)),
              Math.min(canvas.height,Math.max(0,(p.clientY-r.top)*canvas.height/r.height))];
    };
    const box=e=>{
      const [x,y]=point(e);
      return {x_min:Math.floor(Math.min(start[0],x)),x_max:Math.ceil(Math.max(start[0],x)),
              y_min:Math.floor(Math.min(start[1],y)),y_max:Math.ceil(Math.max(start[1],y))};
    };
    canvas.onpointerdown=e=>{
      if(!enabled()||globalMode()||$('#gold-x_min').disabled||document.body.classList.contains('busy'))return;
      start=point(e);canvas.setPointerCapture(e.pointerId);
    };
    canvas.onpointermove=e=>{if(start)paint(box(e));};
    canvas.onpointercancel=()=>{start=null;paint();};
    canvas.onpointerup=e=>{
      if(!start)return;
      const roi=box(e);start=null;
      if(roi.x_max>roi.x_min&&roi.y_max>roi.y_min){
        saveROI(roi);updateCoords();changed();
      }
    };
  }

  function message(text,error=false){
    $('#gold-message').textContent=text;$('#gold-message').className=error?'error':'hint';
  }
  function clearPreview(){
    ++revision;clearTimeout(timer);pixels=[];
    $('#gold-stats').replaceChildren();message('');
  }
  function renderStats(stats){
    const labels={total:'Total pixels',selected:'Selected pixels',fraction:'Selected (%)',
      mean:'Mean',median:'Median',sd:'Sample SD',cv:'CV (%)',signal:'Reference signal'};
    const names=Object.keys(stats).length===2?[Object.keys(stats)[0]]:Object.keys(stats);
    const rows=Object.entries(labels).map(([k,Metric])=>{
      const row={Metric};
      for(const name of names)row[name]=k==='fraction'?100*stats[name][k]:stats[name][k];
      return row;
    });
    table($('#gold-stats'),rows,['Metric',...names]);
  }
  function jump(p){
    $('#preview-pattern').value=p;
    return refreshView().catch(e=>notify(e.message,true));
  }
  function details(){
    if(!$('#gold-details').open)return;
    const frames=new Map((state.qc||[]).map(row=>[row.pattern,row.frame]));
    const rows=state.patterns.map((p,i)=>{
      const pos=positions[p],ref=p===referencePattern();
      const manual=pos?.manual||(ref&&baseAdjusted());
      return {pattern:p,frame:frames.get(p)??i,dx:pos?.dx??null,manual:manual?pos?.dx:null,
        status:pos?.error||(!pos?'Pending':manual?'Manual':ref?'Reference':'Tracked')};
    }).sort((a,b)=>a.frame-b.frame);
    trendPlot($('#gold-shift-chart'),rows,'dx','Δx (px)','No valid positions yet.',[['dx','#157e69'],['manual','#c86a24']]);
    const tableRoot=$('#gold-shift-table');table(tableRoot,rows,['pattern','dx','status']);
    tableRoot.querySelectorAll('tbody tr').forEach((row,i)=>{
      const p=rows[i].pattern,b=el('button',p,'secondary');
      b.onclick=()=>jump(p);row.cells[0].replaceChildren(b);
    });
  }
  $('#gold-details').ontoggle=details;
  function renderPlan(){
    const failed=failures(),valid=state.patterns.filter(p=>Number.isFinite(positions[p]?.dx));
    const shifts=valid.map(p=>positions[p].dx),status=$('#gold-status');
    const manual=valid.filter(p=>positions[p].manual||p===referencePattern()&&baseAdjusted()).length;
    status.className=failed.length||problem?'error':'';
    status.textContent=pending?'Checking…':problem||failed.length?'Needs review':complete()?'✓ Passed':'Pending';
    $('#gold-count').textContent=valid.length+' / '+state.patterns.length;
    $('#gold-range').textContent=shifts.length?Math.min(...shifts)+' to '+Math.max(...shifts)+' px':'—';
    $('#gold-manual').textContent=manual;
    $('#gold-failures').textContent=failed.length;
    const issues=$('#gold-issues');issues.replaceChildren();
    for(const p of failed){
      const b=el('button',p,'secondary');b.title=positions[p].error;b.onclick=()=>jump(p);issues.append(b);
    }
    if(missing().length&&local()&&!globalMode()){
      const b=el('button','Edit base on '+state.patterns[0],'secondary');
      b.onclick=()=>jump(state.patterns[0]);issues.append(b);
    }
    details();controls();
  }
  async function preview(){
    const view=rawView();if(!view)return;
    if(view.goldBound!==true){bind(view);view.goldBound=true;}
    updateCoords();paint();
    if(!enabled()){pending=false;controls();return;}
    const request=++revision,epoch=state.viewEpoch;
    const current=()=>request===revision&&epoch===state.viewEpoch&&state.step===3;
    const saved=committed();
    problem='';pending=true;renderPlan();
    try{
      if(!saved&&missing().length){
        const sides=missing();
        message('Detecting gold on '+state.patterns[0]+'…');
        const result=await api('/api/gold-preview',{detect:true,position:sides.length===2?'both':sides[0],
          margin:+value('margin'),pattern:state.patterns[0],wavenumber:state.bands[0]});
        if(!current())return;
        Object.assign(base,result.rois);
        updateCoords();paint();controls();
      }
      const checkAll=!saved&&!complete();
      const d=await api('/api/gold-preview',{...payload(),pattern:pattern(),wavenumber:band(),
        committed:saved,check_all:checkAll});
      if(!current())return;
      if(saved||checkAll)positions=d.positions;
      else Object.assign(positions,d.positions);
      pixels=d.pixels||[];
      updateCoords();paint();
      if(d.error){
        if(!positions[pattern()]?.error)problem=d.error;
        message(d.error+'. Review this pattern and adjust the ROI.',true);return;
      }
      renderStats(d.stats);
      message(pattern()+' · '+band()+' cm⁻¹ · I_gold = '+fmt(d.stats.combined.signal));
    }catch(e){
      if(current()){
        problem=e.message+(missing().length?' Draw the missing ROI on '+state.patterns[0]+'.':'');
        message(problem,true);
      }
    }finally{
      if(current()){pending=false;renderPlan();}
    }
  }
  function clearAutomatic(){
    for(const side of required())if(!manualSides.has(side))delete base[side];
  }
  function sharedChanged(previous){
    positions={};
    if(previous['gold-position']!==value('position'))edits={};
    if(previous['gold-position']!==value('position')||previous['gold-margin']!==value('margin'))clearAutomatic();
  }
  function changed(){
    if(referencePattern()!==state.patterns[0]||referenceBand()!==state.bands[0]){
      positions={};clearAutomatic();
    }
    state.normalizationDirty=true;invalidateFrom(4);clearPreview();
    pending=enabled();problem='';
    $('#reflectance-preview').replaceChildren();
    updateCoords();renderPlan();paint();
    if(state.step===3)timer=setTimeout(()=>preview(),160);
  }
  $('#gold-active').onchange=()=>{updateCoords();paint();controls();};
  for(const id of ['show-gold-roi','show-gold-pixels'])$('#'+id).onchange=()=>paint();
  for(const n of $$('input[name="gold-side"]'))n.onchange=()=>{
    if(!n.checked)return;
    $('#gold-position').value=n.value;
    edits={};positions={};clearAutomatic();changed();publishShared();
  };
  for(const node of $$('#gold-advanced select,#gold-advanced input')){
    node.addEventListener(node.type==='number'?'input':'change',()=>{
      if(node.id==='gold-margin')clearAutomatic();
      if(['gold-margin','gold-max'].includes(node.id))positions={};
      changed();
    });
  }
  $('#reset-gold').onclick=()=>{
    if(local()&&!globalMode()){delete edits[pattern()];delete positions[pattern()];}
    else{base={};positions={};manualSides.clear();}
    changed();
  };

  function trends(){
    const both=state.qc.some(r=>'gold_left' in r && 'gold_right' in r);
    const series=both?[['gold_left','#a15520'],['gold_right','#405eae'],['i_goldref','#157e69']]:[['i_goldref','#157e69']];
    const legend=$('#gold-legend');legend.replaceChildren();
    for(const [key,color] of series){
      const item=el('span',({gold_left:'Left',gold_right:'Right',i_goldref:'Reference'})[key]);
      item.style.color=color;legend.append(item);
    }
    legend.append('All selected patterns, including QC flags.');
    const rows=state.qc.filter(r=>r.wavenumber===band()).sort((a,b)=>a.frame-b.frame);
    const bands=state.qc.filter(r=>r.pattern===pattern()).sort((a,b)=>a.wavenumber-b.wavenumber);
    const columns=series.map(([field])=>field);
    trendPlot($('#gold-trend-chart'),rows,'i_goldref','I_goldref',undefined,series);
    table($('#gold-trend-table'),rows,['pattern',...columns]);
    $('#gold-band-title').textContent='Gold signal vs. wavenumber · '+pattern();
    trendPlot($('#gold-band-chart'),bands.map(r=>({...r,frame:r.wavenumber})),
      'i_goldref','I_goldref',undefined,series,'Wavenumber (cm⁻¹)');
    table($('#gold-band-table'),bands,['wavenumber',...columns]);
  }

  function normalized(){savedConfig=null;}
  function hasShifts(){return !globalMode()&&savedConfig?.tracking!=='fixed';}
  return {reset,sharedChanged,controls,clearPreview,preview,changed,payload,trends,normalized,hasShifts};
})();
