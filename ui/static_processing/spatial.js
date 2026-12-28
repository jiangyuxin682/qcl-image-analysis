// Section 5. The active group owns the settings displayed in each editor.
const spatial=(()=>{
  const fields={
    fourier:{real_padding:'real-padding',profile:'aps-profile',peak_source:'aps-source',sensitivity:'aps-sensitivity',
      min_persistence:'aps-persistence',peak_tolerance:'aps-tolerance',min_frequency:'aps-min',
      aps_strength:'aps-strength',butterworth_order:'aps-order',
      enabled:'fourier-enabled',mode:'filter-mode',sigma_x:'notch-sigma-x',sigma_y:'notch-sigma-y',
      strength:'notch-strength',protect_radius:'protect-radius',cutoff_x:'cutoff-x',cutoff_y:'cutoff-y',butterworth_cutoff:'butterworth-cutoff',pad_pixels:'fourier-pad',axis:'fft-axis'},
    rolling:{enabled:'rolling-enabled',reject_bright_outliers:'rb-reject-bright',fitting:'poly-fitting',huber:'poly-huber',
      iterations:'poly-iterations',tolerance:'poly-tolerance',height_mode:'height-mode',height_percent:'height-percent',
      radius:'rb-radius',kernel_height:'rb-height',feature_polarity:'rb-polarity',smooth_sigma:'rb-sigma',pad_pixels:'rb-pad'}
  };
  const read=id=>{
    const n=$('#'+id);
    if(n.type==='checkbox')return n.checked;
    return n.type==='number'?Number(n.value):n.value;
  };
  const preferences={joint:'advice-joint',scope:'advice-scope',preference:'advice-preference',protect:'advice-protect',
    width:'advice-width',unit:'advice-unit',pixel_um:'advice-pixel',recovery:'advice-recovery'};
  const defaults={assignments:{},peak_edits:{},recommendation:{},fourier:{notches:[],centers:[],preserve_mean:true},
    rolling:{method:'polynomial',order:1,min_background:1e-6,reference_level:null}};
  for(const [stage,keys] of Object.entries(fields))for(const [key,id] of Object.entries(keys)){
    defaults[stage][key]=read(id);
    $('#'+id).oninput=()=>{
      active()[stage][key]=read(id);
      if(id==='aps-source')current('fourier').source_pattern=read(id)==='single'?$('#preview-pattern').value:null;
      visibility();processingChanged();
    };
  }
  for(const [key,id] of Object.entries(preferences)){
    defaults.recommendation[key]=read(id);
    $('#'+id).oninput=()=>{
      config.recommendation[key]=read(id);visibility();sync();publishShared();schedulePreview();
    };
  }
  let config=structuredClone(defaults),pane='fourier',validation=null,dataset=null;
  $('#flat-model').oninput=()=>{
    const r=current('rolling'),model=read('flat-model');
    r.method=model==='rolling'?'rolling':'polynomial';
    r.order=model==='quadratic'?2:1;
    visibility();processingChanged();
  };
  function reportTable(root,rows,keys){
    table(root,rows,keys);
    const labels={fy:'fy',fx:'fx',sigma_x:'σ X',sigma_y:'σ Y',period_pixels:'Period (px)',persistence:'Persistence (%)',
      prominence:'Local z',gradient_rms:'RMS gradient',tile_spread_pct:'Tile spread (%)',noise_proxy_sd:'Noise proxy SD',sd:'SD',
      width_um:'FWHM (µm)',width_px:'FWHM (px)',width_pct:'Width (%)',peak_pct:'Peak (%)',integral_pct:'Integral (%)',
      peak_pct_n:'Valid peaks',integral_pct_n:'Valid integrals',width_pct_n:'Valid widths',noise_reduction_pct:'Variation reduction (%)'};
    root.querySelectorAll('th').forEach((n,i)=>{
      const key=keys[i];n.textContent=labels[key]||key[0].toUpperCase()+key.slice(1).replace('_pct',' (%)').replaceAll('_',' ');
    });
  }
  const band=()=>+$('#preview-band').value;
  const group=(k,w=band())=>config.assignments[k]?.groups.find(g=>g.bands.includes(w));
  const current=(k,w)=>group(k,w)?.settings||config[k];
  const active=()=>({fourier:current('fourier'),rolling:current('rolling')});
  const notches=()=>current('fourier').notches;
  const adaptive=(f=current('fourier'))=>['adaptive_butterworth','adaptive'].includes(f.mode);
  function filterLabel(f){
    if(!f.enabled||f.mode==='none')return 'Off';
    if(f.mode==='adaptive')return 'Adaptive peaks only (D)';
    if(f.mode==='adaptive_butterworth')return 'Adaptive + Butterworth (C) · '+f.butterworth_cutoff+' cycles/px';
    const detail=[f.mode!=='lowpass'?f.notches.filter(n=>n.enabled).length+' pairs':'',
      f.mode!=='notch'?'cutoff '+f.cutoff_x+' × '+f.cutoff_y:''].filter(Boolean).join(' · ');
    return f.mode+' · '+detail;
  }
  const button=(name,fn)=>{const n=el('button',name,'secondary');n.onclick=fn;return n;};
  // At the Nyquist edge, +0.5 and -0.5 represent the same frequency.
  const wrapped=d=>d-Math.round(d);
  const same=(a,b)=>[1,-1].some(sign=>Math.hypot(wrapped(a.fx-sign*b.fx),wrapped(a.fy-sign*b.fy))<1e-7);
  function normalize(k,value,base){
    const obj={...structuredClone(base),...structuredClone(value)};
    if(k==='fourier'&&obj.mode==='none'){obj.enabled=false;obj.mode='notch';}
    if(k==='rolling'&&value.method==='rolling'&&!value.height_mode)obj.height_mode='absolute';
    if(k==='fourier'&&!value.notches&&value.centers){
      obj.notches=[];
      for(const [fy,fx] of value.centers)if(!obj.notches.some(p=>same(p,{fy,fx})))
        obj.notches.push({fy,fx,enabled:true,sigma_x:obj.sigma_x,sigma_y:obj.sigma_y,strength:obj.strength});
      obj.centers=[];
    }
    return obj;
  }
  function restore(p){
    dataset=state.discovery;
    config={assignments:structuredClone(p.assignments||{}),peak_edits:structuredClone(p.peak_edits||{}),
      recommendation:{...defaults.recommendation,joint:false,...p.recommendation}};
    for(const k of Object.keys(fields)){
      // Projects from before the adaptive modes used unpadded notches by default.
      const saved=k==='rolling'?{reject_bright_outliers:false,...p[k]}:
        !adaptive(p[k])?{mode:'notch',pad_pixels:0,...p[k]}:p[k];
      config[k]=normalize(k,saved,defaults[k]);
      if(k==='fourier'&&!p[k].profile)config[k].profile='biresonant';
      if(k==='rolling'&&!p[k].method){
        config[k].method='rolling';
        config[k].height_mode=p[k].height_mode||'absolute';
      }
      if(config.assignments[k]?.mode==='global')delete config.assignments[k];
      for(const g of config.assignments[k]?.groups||[])g.settings=normalize(k,g.settings,config[k]);
    }
    range();enter();
  }
  function range(){
    const frames=state.qc.map(q=>q.frame);
    if(frames.length){$('#fft-start').value=Math.min(...frames);$('#fft-end').value=Math.max(...frames);}
  }
  function configure(){
    if(dataset!==state.discovery){
      dataset=state.discovery;
      config=structuredClone(defaults);
      setAssignment('fourier','individual');
      open('fourier');
    }
    for(const [k,a] of Object.entries(config.assignments)){
      const list=a.groups.flatMap(g=>g.bands);
      if(list.length===state.bands.length&&state.bands.every(w=>list.includes(w)))continue;
      if(a.mode==='individual'){
        const prior=a.groups;
        a.groups=state.bands.map(w=>prior.find(g=>g.bands.includes(w))||
          {name:String(w),bands:[w],settings:structuredClone(config[k])});
      }else delete config.assignments[k];
    }
    range();enter();
  }
  function byReferences(){
    let parts=state.bands.map(w=>[w]);
    for(const [center,refs] of Object.entries(state.mapping)){
      const linked=[+center,...refs.map(Number)];
      const matched=parts.filter(p=>p.some(w=>linked.includes(w)));
      parts=parts.filter(p=>!matched.includes(p));
      if(matched.length)parts.push(matched.flat().sort((a,b)=>a-b));
    }
    return parts.sort((a,b)=>a[0]-b[0]);
  }
  function rebuild(){enter();processingChanged();}
  function setAssignment(k,mode){
    config[k]=structuredClone(current(k));
    if(mode==='global')delete config.assignments[k];
    else {
      const parts=mode==='individual'?state.bands.map(w=>[w]):byReferences();
      config.assignments[k]={mode,groups:parts.map((bands,i)=>({
        name:mode==='individual'?String(bands[0]):'Group '+(i+1),bands,settings:structuredClone(config[k])
      }))};
    }
  }
  function assign(k,mode){setAssignment(k,mode);rebuild();}
  function editor(k){
    const root=$('#'+k+'-groups'),a=config.assignments[k],scope=$('#'+k+'-scope');
    scope.value=a?.mode||'global';scope.onchange=()=>assign(k,scope.value);
    root.replaceChildren();
    if(!a){root.append(el('p','Shared by all involved bands.','hint'));return;}
    const groups=a.groups;
    if(groups.length>1)root.append(button('Apply current settings to all bands',()=>{
      const settings=current(k);
      for(const g of groups)g.settings=structuredClone(settings);
      rebuild();
    }));
    if(a.mode==='individual'){
      const select=el('select');
      select.setAttribute('aria-label','Copy '+(k==='fourier'?'Fourier':'flat-field')+' settings from band');
      select.append(new Option('Copy settings from…',''));
      for(const w of state.bands)if(w!==band())select.append(new Option(w+' cm⁻¹',w));
      select.onchange=()=>{
        if(select.value){group(k).settings=structuredClone(current(k,+select.value));rebuild();}
      };
      if(groups.length>1)root.append(select);
      return;
    }
    if(a.mode==='grouped'){
      root.append(button('Group by references',()=>assign(k,'grouped')),button('Split off current band',()=>{
        const g=group(k);
        if(!g){notify('Choose a new assignment mode for this set of bands.',true);return;}
        if(g.bands.length===1){notify('This band already has its own group.');return;}
        g.bands=g.bands.filter(w=>w!==band());
        groups.push({name:'Band '+band(),bands:[band()],settings:structuredClone(g.settings)});rebuild();
      }));
    }
    groups.forEach((g,i)=>{
      const box=el('div',undefined,'s5-group'+(g===group(k)?' selected':''));
      const name=el('input');name.value=g.name;name.setAttribute('aria-label','Group name');
      name.onchange=()=>{g.name=name.value.trim()||g.name;rebuild();};
      box.append(name,button('Edit',()=>{
        if(!g.bands.includes(band()))$('#preview-band').value=g.bands[0];
        open(k==='fourier'?'fourier':'flat',true);
      }));
      if(groups.length>1){
        const select=el('select');select.append(new Option('Copy settings from…',''));
        groups.forEach((h,j)=>{if(i!==j)select.append(new Option(h.name,j));});
        select.onchange=()=>{if(select.value!==''){g.settings=structuredClone(groups[+select.value].settings);rebuild();}};
        box.append(select);
        if(a.mode==='grouped'){
          const first=groups[i===0?1:0];
          box.append(button('Merge into '+first.name,()=>{
            first.bands.push(...g.bands);groups.splice(i,1);rebuild();
          }));
        }
      }
      box.append(el('small',g.bands.join(' · ')+' cm⁻¹'));root.append(box);
    });
    if(a.mode==='grouped'&&groups.length>1){
      const targets=el('div',undefined,'s5-three');
      for(const w of state.bands){
        const label=el('label',w+' cm⁻¹'),select=el('select');
        groups.forEach((g,i)=>select.append(new Option(g.name,i,false,g.bands.includes(w))));
        select.onchange=()=>{
          const old=group(k,w);old.bands=old.bands.filter(b=>w!==b);groups[+select.value].bands.push(w);
          a.groups=groups.filter(g=>g.bands.length);rebuild();
        };
        label.append(select);targets.append(label);
      }
      root.append(targets);
    }
  }
  function clearValidation(){validation=null;$('#val-result').hidden=true;}
  function sync(){
    $('#spatial-config').value=JSON.stringify(config);
    const name=(k,w)=>group(k,w)?.name||'Global';
    const scope=k=>config.assignments[k]?.mode==='individual'?'per band':group(k)?.name||'all bands';
    $('#s5-current').textContent=band()+' cm⁻¹   ·   Fourier '+scope('fourier')+'   ·   Flat-field '+scope('rolling');
    const rows=state.bands.map(w=>{
      const f=current('fourier',w),r=current('rolling',w);
      return {band:w,Fourier:name('fourier',w),filter:filterLabel(f),
        'Flat-field':name('rolling',w),model:!r.enabled?'Off':r.method==='polynomial'?r.fitting+' · order '+r.order:'Ball · '+r.radius+' px'};
    });
    if(rows.length)reportTable($('#s5-bands'),rows,Object.keys(rows[0]));
    const filtered=rows.filter(r=>r.filter!=='Off').length,corrected=rows.filter(r=>r.model!=='Off').length;
    $('#s5-coverage').textContent='Fourier '+filtered+'/'+rows.length+' bands   ·   Flat-field '+corrected+'/'+rows.length+' bands';
    $('#process').textContent=filtered||corrected?'Process all bands →':'Continue without correction →';
    clearValidation();
    $('#metrics-download').disabled=true;
    for(const id of ['fit-stats','height-effective','s5-metrics'])$('#'+id).replaceChildren();
    for(const c of $$('#profile-x,#profile-y'))c.width=c.width;
  }
  function visibility(){
    filterMode();
    const automatic=adaptive(),withLowpass=current('fourier').mode==='adaptive_butterworth';
    $('#adaptive-plot').hidden=$('#adaptive-settings').hidden=!automatic;
    $('#fft-options').hidden=$('#inspection-settings').hidden=$('#fft-plot').hidden=automatic;
    $('#butterworth-settings').hidden=!withLowpass;
    const f=current('fourier'),general=f.profile==='general';
    $('#real-padding-options').hidden=$('#aps-advanced').hidden=!automatic;
    $('#aps-general').hidden=!general;
    $('#aps-order-field').hidden=$('#advice-controls').hidden=!withLowpass;
    $('#aps-anchor').hidden=f.peak_source!=='single';
    $('#aps-persistence').disabled=f.peak_source==='single'||state.patterns?.length===1;
    $('#feature-settings').hidden=!config.recommendation.protect;
    $('#advice-pixel').parentElement.hidden=config.recommendation.unit==='px';
    $('#adaptive-check').hidden=general||band()!==1085;
    $('#aps-reset').hidden=!general||!config.peak_edits[band()]?.length;
    $('#adaptive-description').textContent=withLowpass
      ?'Active peaks are suppressed before the low-pass. With no active peaks, only the low-pass runs.'
      :'No low-pass smoothing. With no active peaks, the input is unchanged.';
    if(!general)$('#adaptive-description').textContent='Fixed frequency windows for the biresonant scan at 2 µm/pixel.';
    const r=current('rolling'),poly=r.method==='polynomial',relative=read('height-mode')==='relative';
    $('#model-choice').hidden=$('#flat-settings').hidden=!r.enabled;
    const model=$('#flat-model');
    model.value=poly?(r.order===2?'quadratic':'plane'):'rolling';
    const robust=r.fitting==='huber';
    model.options[0].textContent=robust?'Robust plane':'Plane (OLS)';
    model.options[1].textContent=robust?'Robust quadratic':'Quadratic (OLS)';
    $('#polynomial-options').hidden=!poly;$('#ball-options').hidden=poly;
    $('#rb-outlier-options').hidden=r.feature_polarity!=='dark';
    $('#huber-options').hidden=read('poly-fitting')!=='huber';
    $('#height-percent').parentElement.hidden=!relative;$('#rb-height').parentElement.hidden=relative;
    $('#fft-range').hidden=$('#fft-run').hidden=read('fft-source')==='single';
  }
  function enter(){
    for(const [key,id] of Object.entries(preferences)){
      const n=$('#'+id);n[n.type==='checkbox'?'checked':'value']=config.recommendation[key];
    }
    for(const [k,keys] of Object.entries(fields)){
      editor(k);
      for(const [key,id] of Object.entries(keys)){
        const n=$('#'+id);n[n.type==='checkbox'?'checked':'value']=current(k)[key];
      }
    }
    visibility();renderBank();sync();
  }
  function open(name,refresh=false){
    pane=name;
    for(const n of $$('[data-pane]'))n.hidden=n.dataset.pane!==name;
    for(const n of $$('[data-tab]'))n.setAttribute('aria-pressed',String(n.dataset.tab===name));
    if(refresh)refreshView().catch(e=>notify(e.message,true));
    else if(state.step===5){
      schedulePreview();
      if(name==='fourier')autoInspect(state.viewEpoch);
    }
  }
  for(const n of $$('[data-tab]'))n.onclick=()=>open(n.dataset.tab);
  open('fourier');
  function renderBank(){
    const root=$('#notch-bank');root.replaceChildren();
    $('#clear-notches').hidden=!notches().length;
    if(!notches().length){root.append(el('p','Click the spectrum to add a peak pair.','hint'));return;}
    notches().forEach((p,index)=>{
      const row=el('div',undefined,'s5-pair'),details=el('details'),summary=el('summary');
      const fields=el('div',undefined,'s5-three');
      function describe(){
        const norm=Math.hypot(p.fx,p.fy),axis=current('fourier').axis;
        const direction=Math.abs(p.fx)<=axis?'Horizontal':Math.abs(p.fy)<=axis?'Vertical':'Off-axis';
        summary.textContent=[p.enabled===false?'Off · '+direction:direction,
          norm?(1/norm).toFixed(2)+' px':'—',+(100*p.strength).toFixed(1)+'%'].join('   ·   ');
      }
      for(const [key,label] of Object.entries({enabled:'Enabled',fx:'fx',fy:'fy',sigma_x:'σ X',sigma_y:'σ Y',strength:'Strength'})){
        const input=el('input'),wrapper=el('label',label);
        if(key==='enabled'){input.type='checkbox';input.checked=p.enabled!==false;wrapper.className='check';}
        else{input.type='number';input.step='any';input.value=p[key];}
        input.oninput=()=>{p[key]=key==='enabled'?input.checked:+input.value;describe();processingChanged();};
        if(key==='enabled')wrapper.prepend(input);else wrapper.append(input);
        fields.append(wrapper);
      }
      describe();
      details.append(summary,fields,el('p','Frequency and σ in cycles/pixel. Strength ranges from 0 to 1.','hint'));
      const remove=button('×',()=>{notches().splice(index,1);renderBank();processingChanged();});
      remove.setAttribute('aria-label','Remove peak pair '+(index+1));
      row.append(details,remove);root.append(row);
    });
  }
  function add(points){
    const f=current('fourier');
    if(adaptive(f)||!points.length)return;
    if(points.some(p=>Math.hypot(p.fy,p.fx)<=f.protect_radius)){
      notify('Choose a notch outside the protected low-frequency disk.',true);return;
    }
    for(const p of points)if(!notches().some(n=>same(n,p)))notches().push({
      enabled:true,fy:p.fy,fx:p.fx,sigma_y:p.sigma_y??f.sigma_y,sigma_x:p.sigma_x??f.sigma_x,strength:f.strength
    });
    f.enabled=true;
    if(f.mode==='none')f.mode='notch';
    if(f.mode==='lowpass')f.mode='combined';
    $('#filter-mode').value=f.mode;$('#fourier-enabled').checked=true;visibility();renderBank();processingChanged();
  }
  $('#clear-notches').onclick=()=>{current('fourier').notches=[];renderBank();processingChanged();};
  // FFT bins are centered at floor(N/2) for both odd and even sizes.
  function peakTargets({width,height,peaks}){
    const mirror=(i,n)=>(2*Math.floor(n/2)-i+n)%n;
    return peaks.map(peak=>{
      const {ix,iy}=peak,mx=mirror(ix,width),my=mirror(iy,height);
      const center=(x,y)=>({x:(x+.5)/width,y:(y+.5)/height});
      const points=[center(ix,iy)];
      if(mx!==ix||my!==iy)points.push(center(mx,my));
      return {peak,points};
    });
  }
  const snapRadius=14;
  let showTarget=null;
  function bindSpectrum(canvas,data,toggle=null){
    const targets=peakTargets(data),status=$(toggle?'#aps-pick':'#fft-pick');
    const select=p=>toggle?toggle(p):add([p]);
    let current=null,manual=false;
    const rings=[el('span',undefined,'fft-ring'),el('span',undefined,'fft-ring')];
    canvas.tabIndex=0;
    canvas.setAttribute('aria-label','FFT peak selection');
    canvas.setAttribute('aria-describedby',toggle?'aps-pick aps-help':'fft-pick fft-pick-help');
    function highlight(target){
      manual=false;
      current=target;
      canvas.style.cursor=target?'pointer':'crosshair';
      rings.forEach((ring,i)=>{
        const point=target?.points[i];
        if(!point){ring.remove();return;}
        ring.style.left=point.x*100+'%';ring.style.top=point.y*100+'%';
        canvas.parentElement.append(ring);
      });
      const p=target?.peak;
      status.textContent=p?'Peak #'+p.rank+' · '+p.period_pixels.toFixed(2)+' px · '+
        (toggle?p.confidence+' · '+(p.active?'Click to disable':'Click to enable'):(notches().some(n=>same(n,p))?'Already added':'Click or press Enter to add')):
        'Hover near a peak to highlight its pair.';
    }
    if(!toggle)showTarget=peak=>highlight(targets.find(t=>t.peak===peak));
    highlight(null);
    function pick(e){
      const box=canvas.getBoundingClientRect();
      const x=e.clientX-box.left,y=e.clientY-box.top;
      if(e.shiftKey){
        const bin=(v,extent,n)=>Math.max(0,Math.min(n-1,Math.floor(v*n/extent)));
        return {fx:data.fx[bin(x,box.width,data.width)],fy:data.fy[bin(y,box.height,data.height)]};
      }
      // Measure in CSS pixels so resizing the spectrum never changes the hit radius.
      let best=null,distance=snapRadius;
      for(const t of targets)for(const point of t.points){
        const d=Math.hypot(x-point.x*box.width,y-point.y*box.height);
        if(d<distance||(!best&&d===distance)){best=t;distance=d;}
      }
      return best;
    }
    canvas.onpointermove=e=>{
      const target=e.shiftKey?null:pick(e);
      if(target===current&&manual===e.shiftKey)return;
      highlight(target);
      manual=e.shiftKey;
      if(manual)status.textContent='Manual selection · Shift-click to add this frequency.';
    };
    canvas.onpointerleave=canvas.onblur=()=>highlight(null);
    canvas.onclick=e=>{
      if(document.body.classList.contains('busy'))return;
      const target=pick(e);
      if(e.shiftKey){select(target);highlight(null);return;}
      if(target)select(target.peak);
      highlight(target);
      if(!target)status.textContent='No nearby peak. Shift-click to add a manual frequency.';
    };
    canvas.onkeydown=e=>{
      if(!targets.length||document.body.classList.contains('busy'))return;
      if(e.key==='Escape'){highlight(null);return;}
      if(e.key==='Enter'&&current){e.preventDefault();select(current.peak);highlight(current);return;}
      const step={ArrowRight:1,ArrowDown:1,ArrowLeft:-1,ArrowUp:-1}[e.key];
      if(!step)return;
      e.preventDefault();
      const i=current?targets.indexOf(current):step>0?-1:0;
      highlight(targets[(i+step+targets.length)%targets.length]);
    };
  }
  function candidates(peaks){
    const root=$('#peak-list');root.replaceChildren();
    if(!peaks.length){root.append(el('p','No matching candidates.','hint'));return;}
    reportTable(root,peaks,['rank','fy','fx','period_pixels','amplitude','persistence','prominence','sigma_y','sigma_x']);
    root.querySelector('thead tr').prepend(el('th','Pair'));
    root.querySelectorAll('tbody tr').forEach((tr,i)=>{
      const td=el('td'),p=peaks[i],exists=notches().some(n=>same(n,p));
      const b=button(exists?'Added':'Add',()=>{add([p]);showTarget?.(null);});
      b.disabled=exists;td.append(b);tr.prepend(td);
      tr.onpointerenter=b.onfocus=()=>showTarget?.(p);
      tr.onpointerleave=b.onblur=()=>showTarget?.(null);
    });
  }
  let jobId=0;
  async function job(path,payload){
    const id=++jobId,cancel=$('#s5-cancel');
    cancel.hidden=false;cancel.disabled=false;cancel.textContent='Cancel operation';
    cancel.onclick=async()=>{
      cancel.disabled=true;cancel.textContent='Cancelling…';
      try{await api('/api/cancel-spatial',{});}catch(e){notify(e.message,true);}
    };
    showBatchProgress({status:'Starting',completed:0,total:0});
    const timer=setInterval(async()=>{
      try{const p=await api('/api/process-progress');if(id===jobId)showBatchProgress(p);}catch{}
    },400);
    try{return await api(path,payload);}
    finally{clearInterval(timer);jobId++;cancel.hidden=true;$('#batch-progress').hidden=true;}
  }
  let inspectionRevision=0,inspectionTimer;
  async function spectrum(params){
    const revision=inspectionRevision;
    const inspection={source:read('fft-source'),start:read('fft-start'),end:read('fft-end'),step:read('fft-step'),
      window:read('inspection-window'),normalize:read('fft-normalize'),exclude:read('fft-exclude'),
      direction:read('fft-direction'),limit:read('fft-limit'),axis:read('fft-axis'),
      prominence:read('fft-z'),persistence:read('fft-persist'),min_frequency:Math.max(read('candidate-min'),read('protect-radius'))};
    const d=await (inspection.source==='single'?api:job)('/api/inspect-fft',{...params,inspection});
    if(revision===inspectionRevision&&+params.wavenumber===band())$('#fft-info').textContent=d.frames+' frame(s) · '+d.peaks.length+' candidates · '+(d.source==='persistence'?'persistence (%)':'log(1 + magnitude)')+' · '+d.source;
    return d;
  }
  function clearSpectrum(){
    clearTimeout(inspectionTimer);
    ++inspectionRevision;
    showTarget=null;$('#fft-pick').textContent='';
    $('#spectrum-preview').replaceChildren();$('#padding-preview').replaceChildren();renderPeaks([]);
    state.canvases=state.canvases.filter(v=>v.kind!=='spectrum');
  }
  function autoInspect(epoch){
    if(adaptive()){clearSpectrum();return;}
    if(read('fft-source')==='single')return inspect(epoch).catch(e=>notify(e.message,true));
    clearSpectrum();
    $('#fft-info').textContent='Click Calculate FFT to inspect this frame range.';
  }
  async function inspect(epoch){
    clearSpectrum();
    const revision=inspectionRevision;
    $('#fft-info').textContent='Calculating spectrum…';
    try{
      await heatmap($('#spectrum-preview'),'spectrum','Spatial FFT · cycles/pixel',null,epoch);
    }catch(e){
      if(epoch!==state.viewEpoch||revision!==inspectionRevision)return;
      $('#fft-info').textContent=e.message;throw e;
    }
  }
  function inspectionChanged(){
    visibility();
    clearSpectrum();
    if(read('fft-source')!=='single'){autoInspect(state.viewEpoch);return;}
    $('#fft-info').textContent='Updating spectrum…';
    const epoch=state.viewEpoch;
    inspectionTimer=setTimeout(()=>{
      if(epoch===state.viewEpoch&&state.step===5&&pane==='fourier')autoInspect(epoch);
    },200);
  }
  for(const id of ['fft-options','inspection-settings','protect-radius'])$('#'+id).addEventListener('input',inspectionChanged);
  $('#fft-run').onclick=()=>busy($('#fft-run'),async()=>{
    await inspect(state.viewEpoch);notify($('#fft-info').textContent);
  });
  function csv(filename,rows,metadata){
    const keys=[...new Set(rows.flatMap(r=>Object.keys(r)))];
    const quote=v=>'"'+String(v??'').replaceAll('"','""')+'"';
    const suffix=Object.values(metadata).map(quote).join(',');
    const lines=[[...keys,...Object.keys(metadata)].join(','),...rows.map(r=>keys.map(k=>quote(r[k])).join(',')+','+suffix)];
    const a=el('a');a.download=filename+'.csv';a.href=URL.createObjectURL(new Blob([lines.join('\r\n')],{type:'text/csv'}));
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  const palette=['#586f77','#c86a24','#6351b0','#008365'];
  function plot(c,series,xLabel,yLabel,scatter=false){
    const ctx=c.getContext('2d'),w=c.width=1040,h=c.height=560;
    const points=series.flatMap(s=>s.points).filter(p=>Number.isFinite(p[1]));
    const bounds=axis=>{
      let a=Infinity,b=-Infinity;
      for(const p of points){a=Math.min(a,p[axis]);b=Math.max(b,p[axis]);}
      const pad=(b-a)*.06||.5;return [a-pad,b+pad];
    };
    ctx.font='22px system-ui';ctx.fillStyle='#28473e';
    if(!points.length){ctx.fillText('No valid measurements',50,90);return;}
    const [l,r]=bounds(0),[b,t]=bounds(1);
    const X=x=>130+(w-175)*(x-l)/(r-l),Y=y=>h-100-(h-182)*(y-b)/(t-b);
    ctx.fillText(yLabel,18,30);ctx.textAlign='center';ctx.fillText(xLabel,w/2,h-12);
    for(let i=0;i<=4;i++){
      const x=l+(r-l)*i/4,y=b+(t-b)*i/4;
      ctx.textAlign='center';ctx.fillText(+x.toPrecision(4),X(x),h-63);
      ctx.textAlign='right';ctx.fillText(+y.toPrecision(4),120,Y(y)+6);
      ctx.fillStyle='#dae6e1';ctx.fillRect(130,Y(y),w-175,2);ctx.fillStyle='#28473e';
    }
    series.forEach(({name,points},i)=>{
      ctx.strokeStyle=ctx.fillStyle=palette[i%4];ctx.lineWidth=3;ctx.textAlign='left';
      ctx.fillText('● '+name,150+i*210,62);
      let prev=null;
      for(const [x,y,id] of points){
        if(!Number.isFinite(y)){prev=null;continue;}
        if(!scatter&&prev){ctx.beginPath();ctx.moveTo(...prev);ctx.lineTo(X(x),Y(y));ctx.stroke();}
        if(scatter||points.length<=30){ctx.beginPath();ctx.arc(X(x),Y(y),6,0,Math.PI*2);ctx.fill();}
        if(id&&points.length<16)ctx.fillText(id,X(x)+7,Y(y)-5);
        prev=[X(x),Y(y)];
      }
    });
  }
  function metrics(m){
    const root=$('#s5-metrics'),fit=$('#fit-stats'),rows=[];
    root.replaceChildren();fit.replaceChildren();
    function section(parent,title,data){
      if(!data.length)return;
      const box=el('div',undefined,'table-wrap');
      parent.append(el('h4',title),box);reportTable(box,data,Object.keys(data[0]));
      rows.push(...data.map(d=>({metric:title,...d})));
    }
    const stats=Object.entries(m.spatial).map(([stage,d])=>({stage,...d}));
    section(root,'Signal and spatial variation',stats);
    section(root,'Fourier power',Object.entries(m.power).map(([direction,d])=>({direction,...d})));
    section(root,'Notch attenuation · nearest frequency bin',m.peaks);
    section(fit,'Across the crop',stats.map(({stage,x_slope,y_slope,tile_spread_pct})=>({stage,x_slope,y_slope,tile_spread_pct})));
    const {profiles,power,peaks,spatial:_,...details}=m;
    section(fit,'Correction diagnostics',[details]);
    $('#height-effective').textContent=[
      m.effective_height==null?'':'Effective height '+fmt(m.effective_height),
      m.bright_outliers_replaced==null?'':m.bright_outliers_replaced+' bright pixels replaced for background fitting only'
    ].filter(Boolean).join(' · ');
    for(const axis of ['x','y'])plot($('#profile-'+axis),Object.entries(profiles).map(([name,a])=>({
      name,points:a[axis].map((v,i)=>[i,v])
    })),axis.toUpperCase()+' (px)','Median signal');
    const meta={pattern:read('preview-pattern'),wavenumber:band(),settings:JSON.stringify(active())};
    $('#metrics-download').disabled=false;$('#metrics-download').onclick=()=>csv('diagnostics_'+meta.pattern+'_'+meta.wavenumber,rows,meta);
  }
  const sweepInputs=$$('#sweep-fields input');
  const list=id=>read(id).split(',').map(s=>s.trim()).filter(Boolean).map(Number);
  function options(){
    const sweep={};
    if(read('val-sweep'))for(const n of sweepInputs)if(n.value.trim())sweep[n.id.slice(6)]=list(n.id);
    return {widths:list('val-widths'),positions:read('val-count'),seed:read('val-seed'),amplitude:read('val-amplitude'),pixel_um:read('val-pixel'),sweep};
  }
  function estimate(){
    clearValidation();$('#sweep-fields').hidden=!read('val-sweep');
    const v=options(),n=Object.values(v.sweep).reduce((n,l)=>n*l.length,1);
    $('#val-cost').textContent=n+' combination(s) · '+n*v.positions*v.widths.length+' injections';
  }
  for(const n of $$('#s5-validation input'))n.oninput=estimate;
  estimate();
  function drawValidation(){
    const d=validation,which=$('#val-case').selectedIndex+1,width=+read('val-width'),root=$('#val-plots');
    root.replaceChildren();
    const rows=d.summary.filter(r=>r.case===which),names=[...new Set(rows.map(r=>r.stage))];
    const card=title=>{
      const box=el('div',undefined,'card'),canvas=el('canvas',undefined,'chart');
      box.append(el('h3',title),canvas);root.append(box);return canvas;
    };
    for(const [key,title] of [['peak_pct','Peak recovery'],['integral_pct','Integrated recovery'],['width_pct','Width recovery']]){
      plot(card(title),names.map(name=>({name,points:rows.filter(r=>r.stage===name).map(r=>[r.width_um,r[key]])})),'Injected FWHM (µm)','Recovery (%)');
    }
    const map=card('Combined peak recovery · crop coordinates'),ctx=map.getContext('2d');
    map.width=map.height=750;map.style.aspectRatio='1';map.style.maxWidth='420px';
    const [h,w]=d.shape,scale=640/Math.max(w,h);
    ctx.fillStyle='#eaf0ef';ctx.fillRect(50,40,w*scale,h*scale);
    ctx.font='20px system-ui';ctx.fillStyle='#204035';ctx.fillText('0',23,40);ctx.fillText(w+' px',w*scale-10,32);ctx.fillText(h+' px',10,68+h*scale);
    const positions=d.rows.filter(r=>r.case===which&&r.width_px===width&&r.stage==='Combined');
    const detail=el('p','Hover over a point to inspect peak recovery.','hint');map.parentElement.append(detail);
    map.onpointermove=e=>{
      const rect=map.getBoundingClientRect(),x=(e.clientX-rect.left)*750/rect.width,y=(e.clientY-rect.top)*750/rect.height;
      const dist=r=>Math.hypot(x-50-r.x*scale,y-40-r.y*scale);
      const nearest=positions.reduce((a,b)=>dist(a)<dist(b)?a:b);
      detail.textContent=dist(nearest)<20?'x '+nearest.x+' · y '+nearest.y+' · '+(nearest.peak_pct==null?'Invalid':fmt(nearest.peak_pct)+'%'):'Hover over a point to inspect peak recovery.';
    };
    for(const r of positions){
      ctx.fillStyle=r.peak_pct==null?'#777':'hsl('+Math.min(240,Math.max(0,r.peak_pct*2))+',70%,40%)';
      ctx.beginPath();ctx.arc(50+r.x*scale,40+r.y*scale,9,0,7);ctx.fill();
    }
    ctx.fillStyle='#972e12';ctx.fillText('0%',80,740);ctx.fillStyle='#649200';ctx.fillText('50%',235,740);ctx.fillStyle='#1471ac';ctx.fillText('100%',390,740);ctx.fillStyle='#777';ctx.fillText('Invalid',560,740);
    plot(card('Variation reduction vs. peak recovery'),names.map(name=>({name,points:d.summary.filter(r=>r.stage===name&&r.width_px===width).map(r=>[r.noise_reduction_pct,r.peak_pct,r.case]).filter(p=>p[0]!=null)})),'Fine-scale variation reduction (%) · labels show case number','Peak recovery (%)',true);
    reportTable($('#val-table'),rows,Object.keys(rows[0]));
  }
  $('#val-case').onchange=$('#val-width').onchange=drawValidation;
  $('#run-validation').onclick=()=>busy($('#run-validation'),async()=>{
    clearValidation();
    const payload={...imageParams('reflectance'),...config,validation:options()},key=JSON.stringify(payload);
    if(!payload.validation.widths.length||read('val-sweep')&&!Object.keys(payload.validation.sweep).length)throw Error('Enter widths and at least one value for an enabled sweep.');
    const d=await job('/api/validate-spatial',payload);
    if(key!==JSON.stringify({...imageParams('reflectance'),...config,validation:options()}))return;
    validation=d;
    fillSelect($('#val-case'),d.cases.map((v,i)=>(i+1)+' · '+(Object.entries(v).map(([k,x])=>k+'='+x).join(', ')||'Active settings')));
    fillSelect($('#val-width'),[...new Set(d.summary.map(r=>r.width_px))]);
    $('#val-result').hidden=false;drawValidation();notify('Validation complete. Processing settings are unchanged.');
    $('#val-download').onclick=()=>csv('injection_'+payload.pattern+'_'+payload.wavenumber,d.rows,{
      pattern:payload.pattern,wavenumber:payload.wavenumber,seed:d.options.seed,amplitude:d.options.amplitude,
      pixel_um:d.options.pixel_um,base_settings:JSON.stringify(d.settings),validation:JSON.stringify(d.options)
    });
  });
  sync();
  function togglePeak(p){
    const f=current('fourier');
    if(!adaptive(f)||f.profile!=='general')return;
    if(Math.hypot(p.fx,p.fy)<=f.min_frequency){notify('Choose a frequency outside the protected radius.',true);return;}
    const edits=config.peak_edits[band()]||[],old=edits.find(x=>same(x,p));
    const next=edits.filter(x=>!same(x,p));
    const active=p.active===undefined?true:!p.active;
    const automatic=p.auto_active??(old?!old.active:!!p.active);
    if(active!==automatic)next.push({fy:p.fy,fx:p.fx,active});
    config.peak_edits[band()]=next;
    visibility();processingChanged();
  }
  $('#aps-reset').onclick=()=>{delete config.peak_edits[band()];visibility();processingChanged();};
  $('#aps-anchor').onclick=()=>{current('fourier').source_pattern=$('#preview-pattern').value;processingChanged();};
  function useCutoff(value,order){
    if(!Number.isFinite(value)||value<=0||value>.5)return;
    const update={butterworth_cutoff:value};
    if(order!=null){
      if(!Number.isInteger(order)||order<2||order>6)return;
      update.butterworth_order=order;
      $('#aps-order').value=order;
    }
    if(config.recommendation.scope==='current'){
      Object.assign(current('fourier'),update);
    }else{
      Object.assign(config.fourier,update);
      for(const g of config.assignments.fourier?.groups||[])Object.assign(g.settings,update);
    }
    $('#butterworth-cutoff').value=value;
    processingChanged();
  }
  return {enter,configure,restore,sync,active,adaptive,togglePeak,useCutoff,peakTargets,settings:()=>config,notches,add,bindSpectrum,candidates,spectrum,inspect,metrics,job,autoInspect,tab:()=>pane};
})();
