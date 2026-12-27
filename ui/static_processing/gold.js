/* Full-image gold coordinates belong to this dataset. Only numerical controls
 * participate in the comparison workspace's parameter sharing. */
'use strict';
const goldUI = (() => {
  const value = id => $('#gold-'+id).value;
  const pattern = () => $('#preview-pattern').value;
  const band = () => +$('#preview-band').value;
  const enabled = () => $('#has-gold').value==='yes';
  const globalMode = () => value('method')==='global';
  const local = () => value('tracking')!=='fixed' && pattern()!==value('pattern');
  const required = () => value('position')==='both'?['left','right']:[value('position')];
  const active = () => value('position')==='both' ? value('active') : value('position');
  const rawView = () => state.canvases.find(v=>v.kind==='full_raw' && state.step===3);
  const keys = ['x_min','x_max','y_min','y_max'];
  let base={}, edits={}, positions={}, pixels=[], revision=0, timer;
  let msEdits={}, msRecords=[], cropRevision=0;

  function reset(data){
    const config=data?.gold_config||{};
    base=config.rois||{}; edits=config.overrides||{}; positions=data?.gold_positions||{};
    fillSelect($('#gold-pattern'),state.patterns,config.reference_pattern||state.patterns[0]);
    fillSelect($('#gold-band'),state.bands,config.reference_band||band());
    if(data){
      const defaults={method:data.has_gold?'global':'manual',position:'right',statistic:'median',
        weighting:'pooled',selection:'independent',tracking:'fixed',trim:10,z:3.5,low:10,high:90,margin:$('#gold-margin').defaultValue};
      for(const [key,fallback] of Object.entries(defaults))$('#gold-'+key).value=config[key]??fallback;
      $('#gold-max').value=config.max_shift??20;
    }
    resetCrop(data);
    clearPreview();
  }

  function payload(){
    const config={method:value('method'),position:value('position'),statistic:value('statistic'),
      weighting:value('weighting'),selection:value('selection'),tracking:value('tracking'),
      reference_pattern:value('pattern'),reference_band:+value('band'),max_shift:+value('max'),
      margin:+value('margin'),trim:+value('trim'),low:+value('low'),high:+value('high'),z:+value('z'),
      rois:base,overrides:value('tracking')==='fixed'?{}:edits};
    return {has_gold:enabled(),n_pixels:+$('#reference-pixels').value,gold_config:config,
      robust_z_threshold:+$('#qc-z').value,relative_threshold:+$('#qc-deviation').value};
  }

  function controls(){
    const global=globalMode(), both=value('position')==='both', stat=value('statistic');
    const automatic=value('method')==='automatic',tracking=value('tracking');
    $('#gold-regions').hidden=global;
    $('#gold-editor').hidden=$('#gold-live').hidden=!enabled();
    $('#reference-pixels').parentElement.hidden=!global && stat!=='brightest';
    $('#gold-coordinates').hidden=global;
    $('#show-gold-roi').parentElement.hidden=global;
    const show={active:!global&&both,weighting:both,trim:stat==='trimmed',z:stat==='mad',
      low:stat==='percentile',high:stat==='percentile',max:tracking==='auto',
      pattern:tracking!=='fixed',band:tracking==='auto'||value('selection')==='shared',margin:automatic};
    for(const [field,visible] of Object.entries(show))$('#gold-'+field).parentElement.hidden=!visible;
    $('#detect-gold').hidden=!automatic;
    $('#check-gold').hidden=tracking==='fixed';
    $('#gold-mode-hint').textContent=[
      automatic?'Detect on the displayed raw image, then review and adjust the rectangle.':'',
      tracking==='auto'?'X tracking uses the reference band. Check all positions before committing.':'',
      value('selection')==='shared'?'Select pixels on the reference band and reuse their locations within each pattern.':'',
      both&&value('weighting')==='equal'?'Filter each side separately and average the two signals.':''
    ].join(' ');
    const needsBase=local()&&required().some(s=>!base[s]);
    for(const k of keys)$('#gold-'+k).disabled=needsBase;
    $('#detect-gold').disabled=needsBase;
    $('#gold-edit-hint').textContent=needsBase&&!global?'Define the base ROI on '+value('pattern')+' first.':global?'Global brightest N uses the full raw image.':
      (local()?'Editing '+pattern()+' only. Reset restores the suggested ROI.':
      'Editing the base ROI. Drag a rectangle or enter bounds. Upper bounds are excluded.');
    $('#normalization-status').textContent=state.normalizationDirty?
      'Uncommitted settings. Confirm normalization before continuing.':
      state.hasGold?'Reflectance calculated for all selected images.':'Raw intensity selected.';
  }

  function rectangles(){
    if(!local())return base;
    return edits[pattern()]||positions[pattern()]?.rois||base;
  }
  function updateCoords(){
    const roi=rectangles()[active()];
    for(const k of keys)$('#gold-'+k).value=roi?.[k]??'';
  }
  function saveROI(roi){
    if(!local())positions={};
    if(local())edits[pattern()]={...rectangles(),[active()]:roi};
    else base[active()]=roi;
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
  function renderPlan(){
    const root=$('#gold-plan');root.replaceChildren();
    if(value('tracking')==='fixed'||globalMode())return;
    for(const [p,item] of Object.entries(positions)){
      const b=el('button',p+' · '+(item.error||('Δx '+item.dx+' px'+(item.manual?' · manual':''))),'secondary');
      if(item.error)b.style.color='#a03418';
      b.onclick=()=>{$('#preview-pattern').value=p;refreshView().catch(e=>notify(e.message,true));};
      root.append(b);
    }
  }
  async function preview(checkAll=false){
    const view=rawView();if(!view)return;
    if(view.goldBound!==true){bind(view);view.goldBound=true;}
    updateCoords();paint();renderPlan();
    if(!enabled())return;
    if(!globalMode()){
      const missing=required().find(s=>!base[s]);
      if(missing){
        message(local()?'Select '+value('pattern')+' in Preview pattern and define the base ROI first.':
          'Draw or detect the '+missing+' gold ROI.'+(value('position')==='both'?' Use Draw / edit to switch sides.':''));
        return;
      }
    }
    const request=++revision,epoch=state.viewEpoch;
    const current=()=>request===revision&&epoch===state.viewEpoch&&state.step===3;
    try{
      const d=await api('/api/gold-preview',{...payload(),pattern:pattern(),wavenumber:band(),
        committed:!state.normalizationDirty,check_all:checkAll});
      if(!current())return;
      Object.assign(positions,d.positions);
      pixels=d.pixels||[];
      updateCoords();paint();renderPlan();
      if(d.error){message(d.error+'. Review this pattern and adjust the ROI.',true);return;}
      renderStats(d.stats);
      const failures=Object.keys(positions).filter(p=>positions[p].error);
      message(failures.length?'Adjust gold positions for '+failures.join(', '):
        pattern()+' · '+band()+' cm⁻¹ · I_gold = '+fmt(d.stats.combined.signal),!!failures.length);
    }catch(e){if(current())message(e.message,true);}
  }
  function sharedChanged(previous){
    positions={};
    if(['gold-position','gold-tracking'].some(id=>previous[id]!==$('#'+id).value))edits={};
  }
  function changed(){
    state.normalizationDirty=true;invalidateFrom(4);clearPreview();
    $('#reflectance-preview').replaceChildren();
    normalizationControls();renderPlan();paint();
    if(state.step===3)timer=setTimeout(()=>preview(),160);
  }
  $('#gold-active').onchange=()=>{updateCoords();paint();};
  for(const id of ['show-gold-roi','show-gold-pixels'])$('#'+id).onchange=()=>paint();
  for(const node of $$('#gold-regions select,#gold-regions input')){
    node.addEventListener(node.type==='number'?'input':'change',()=>{
      positions={};
      if(['gold-position','gold-pattern','gold-tracking'].includes(node.id))edits={};
      updateCoords();changed();
    });
  }
  $('#reset-gold').onclick=()=>{
    if(local()){delete edits[pattern()];delete positions[pattern()];}
    else{base={};positions={};edits={};}
    updateCoords();changed();
  };
  $('#detect-gold').onclick=()=>busy($('#detect-gold'),async()=>{
    const result=await api('/api/gold-preview',{detect:true,position:value('position'),
      margin:+value('margin'),pattern:pattern(),wavenumber:band()});
    if(local())edits[pattern()]=result.rois;
    else{base=result.rois;positions={};}
    updateCoords();changed();notify('Review the detected gold ROI before calculating reflectance.');
  });
  $('#check-gold').onclick=()=>busy($('#check-gold'),async()=>{
    clearTimeout(timer);await preview(true);notify('Review the gold position list. Select a pattern to edit it.');
  });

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

  function resetCrop(data){
    const settings=data?.drift?.settings||{};
    $('#reuse-gold').checked=!!settings.reuse_gold;
    $('#drift-enabled').checked=!!settings.enabled;
    msEdits=settings.overrides||{};msRecords=data?.drift?.records||[];
    ++cropRevision;
    $('#drift-table').replaceChildren();$('#drift-reference').textContent='';
  }
  function cropSettings(){return {reuse_gold:$('#reuse-gold').checked,overrides:msEdits};}
  function baseChanged(){
    msEdits={};msRecords=[];++cropRevision;
    cropControls();
  }
  function cropControls(){
    const allow=state.hasGold&&!globalMode()&&value('tracking')!=='fixed';
    $('#reuse-gold').disabled=!allow;
    if(!allow)$('#reuse-gold').checked=false;
    for(const id of ['drift-side','drift-max'])$('#'+id).parentElement.hidden=!$('#drift-enabled').checked;
    const record=msRecords.find(r=>r.pattern===pattern()),offset=msEdits[pattern()]||record;
    $('#ms-current').textContent='Adjust '+pattern();
    for(const key of ['dx','dy']){
      $('#ms-'+key).value=offset?.[key]??0;$('#ms-'+key).disabled=!state.rois.on;
    }
    const hint=$('#ms-suggestion');hint.className='hint';
    hint.textContent='Offsets from the base rectangle. '+(record?
      'Suggested X shift '+(record.error?"unavailable":record.suggested_dx??record.dx)+' px. Y shift 0 px.':
      'Preview positions to check automatic shifts.');
    if(driftReference)$('#drift-reference').textContent='Base: '+driftReference.reference_pattern+' · '+driftReference.wavenumber+' cm⁻¹';
  }
  function setCrop(data){
    driftROIs=data.rois;msRecords=data.records;
    table($('#drift-table'),data.records,['pattern','suggested_dx','dx','dy','manual']);
    cropControls();drawAll();
  }
  async function previewCrop(){
    if(!state.rois.on)return;
    const payload=cropPayload(),request=++cropRevision;
    try{
      const d=await api('/api/crop-preview',payload);
      if(request===cropRevision&&state.step===4)setCrop(d);
    }catch(e){
      if(request!==cropRevision)return;
      driftROIs=null;$('#drift-table').replaceChildren();drawAll();
      $('#ms-suggestion').textContent=e.message;$('#ms-suggestion').className='error';
      notify(e.message,true);
    }
  }
  $('#preview-drift').onclick=()=>{if(!state.rois.on)notify('Draw the base ROI first.',true);else previewCrop();};
  for(const id of ['reuse-gold','drift-enabled','drift-side','drift-max'])$('#'+id).onchange=()=>{
    if(id==='reuse-gold')$('#drift-enabled').checked=false;
    if(id==='drift-enabled')$('#reuse-gold').checked=false;
    driftROIs=null;msRecords=[];invalidateFrom(5);$('#drift-table').replaceChildren();
    cropControls();drawAll();previewCrop();
  };
  for(const key of ['dx','dy'])$('#ms-'+key).oninput=()=>{
    msEdits[pattern()]={dx:+$('#ms-dx').value,dy:+$('#ms-dy').value};
    invalidateFrom(5);previewCrop();
  };
  $('#reset-ms').onclick=()=>{delete msEdits[pattern()];invalidateFrom(5);previewCrop();};
  return {reset,sharedChanged,controls,clearPreview,preview,changed,payload,trends,baseChanged,resetCrop,cropSettings,cropControls,setCrop};
})();
