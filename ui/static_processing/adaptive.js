// Section 5 peak review and non-committing cutoff advice.
const adaptiveUI=(()=>{
  const tabs=$$('[data-aps-view]');
  let view='peak-map';
  function reset(automatic){
    $('#radial-panel').hidden=$('#aps-interaction').hidden=$('#aps-tabs').hidden=true;
    $('#use-cutoff').disabled=true;
    $('#use-cutoff').onclick=null;
    $('#real-padding-status').textContent='';
    if(!automatic)return;
    const enabled=spatial.active().fourier.enabled;
    $('#adaptive-preview').replaceChildren(el('p','Updating preview…','hint'));
    $('#cutoff-result').textContent=enabled?'Estimating cutoff…':'Enable filtering to estimate a cutoff';
    $('#cutoff-detail').textContent='';
    $('#aps-status').textContent=enabled?'Analyzing frequencies…':'Off';
  }
  function overlay(root,info,card){
    const img=root.querySelector('img'),holder=el('div',undefined,'aps-picker');
    img.replaceWith(holder);holder.append(img);
    img.style.width='100%';img.draggable=false;
    const data={...info,width:card.width,height:card.height};
    for(const {peak,points} of spatial.peakTargets(data))for(const point of points){
      const ring=el('span',undefined,'aps-marker'+(peak.active?' active':''));
      ring.style.left=point.x*100+'%';ring.style.top=point.y*100+'%';
      holder.append(ring);
    }
    spatial.bindSpectrum(img,data,spatial.togglePeak);
    const rows=$('#aps-pairs');
    rows.replaceChildren();
    if(!info.peaks.length){
      rows.append(el('p','No candidates. Shift-click the spectrum to add a pair.','hint'));
      return;
    }
    const t=el('table'),head=el('tr');
    for(const label of ['Use','#','Confidence','fx','fy','Period (px)','Persistence'])head.append(el('th',label));
    t.append(head);
    for(const p of info.peaks){
      const row=el('tr'),select=el('input'),td=el('td');
      select.type='checkbox';select.checked=p.active;
      select.setAttribute('aria-label','Use peak pair '+p.rank);
      select.onchange=()=>spatial.togglePeak(p);
      td.append(select);row.append(td);
      for(const v of [p.rank,p.confidence,p.fx.toFixed(3),p.fy.toFixed(3),p.period_pixels.toFixed(2),
        p.persistence==null||info.anchors===1?'—':p.persistence.toFixed(0)+'%'])row.append(el('td',v));
      t.append(row);
    }
    rows.append(t);
  }
  function render(result,renderCard){
    const f=spatial.active().fourier,info=result.peak_info,root=$('#adaptive-preview');
    const lowpass=f.mode==='adaptive_butterworth';
    const m=result.real_margins;
    $('#real-padding-status').textContent=m?
      'Real pixels · left '+m.left+' · right '+m.right+' · top '+m.top+' · bottom '+m.bottom+
      (Object.values(m).every(n=>n===0)?' · Reflection only':' · See Padding geometry in Diagnostics'):'';

    if(info){
      const source=info.pattern||'Median of '+info.anchors+' patterns';
      const active=info.peaks.filter(p=>p.active).length;
      const count=info.peaks.filter(p=>p.confidence!=='Manual').length;
      const edits=info.peaks.filter(p=>p.edited).length;
      $('#aps-status').textContent=source+' · '+count+' detected · '+active+' active · '+edits+' edited';
      if(!active)$('#adaptive-description').textContent=lowpass?
        'No active pairs. Only the Butterworth low-pass is applied.':'No active pairs. The input is unchanged.';
    }else if(f.enabled)$('#aps-status').textContent='Biresonant preset · fixed search windows';
    $('#aps-tabs').hidden=!f.enabled;
    const enabled=key=>key==='peak-map'?!!info:key==='transmission'?lowpass:true;
    if(!f.enabled)view='peak-map';
    else if(!enabled(view))view=info?'peak-map':'aps-mask';
    function show(){
      root.replaceChildren();
      for(const tab of tabs){
        const key=tab.dataset.apsView;
        tab.hidden=!enabled(key);
        tab.setAttribute('aria-pressed',String(key===view));
        tab.onclick=()=>{view=key;show();};
      }
      const role=f.enabled?view:'fft-before';
      const card=result.diagnostics.find(d=>d.role===role);
      const labels={'peak-map':'Detection FFT · cycles/pixel','aps-mask':'Adaptive transmission',
        transmission:'Combined transmission','fft-before':'Input FFT · filtering off'};
      renderCard(root,card,labels[role]);
      $('#aps-interaction').hidden=role!=='peak-map';
      if(role==='peak-map')overlay(root,info,card);
    }
    show();
  }

  function radial(d,f){
    const {curve:c,cutoff}=d,canvas=$('#radial-chart');
    const ctx=canvas.getContext('2d'),width=canvas.width=1200,height=canvas.height=500;
    const x=v=>85+2050*v;
    const power=c.power.filter(v=>v>0);
    const max=Math.max(...power,1e-30);
    const db=v=>10*Math.log10(Math.max(v/max,1e-12));
    const bottom=Math.max(-120,Math.floor(Math.min(-20,...power.map(db))/10)*10-10);
    const y=v=>65+338*Math.min(1,v/bottom);
    const right=v=>403-338*v;
    const line=(a,b,x2,y2,color,dash=[])=>{
      ctx.beginPath();ctx.strokeStyle=color;ctx.setLineDash(dash);
      ctx.moveTo(a,b);ctx.lineTo(x2,y2);ctx.stroke();
    };
    ctx.font='18px system-ui';ctx.lineWidth=1.5;ctx.fillStyle='#415d57';
    for(let i=0;i<=5;i++){
      const v=i/10;
      line(x(v),65,x(v),403,'#dce6df');
      line(85,right(i/5),1110,right(i/5),'#dce6df');
      ctx.fillText(v.toFixed(1),x(v)-13,430);
      ctx.fillText((i/5).toFixed(1),1122,right(i/5)+6);
      ctx.textAlign='right';ctx.fillText(Math.round(bottom*(1-i/5)),72,right(i/5)+6);ctx.textAlign='left';
    }
    ctx.fillText('Relative power (dB)',85,48);
    ctx.fillText('Transmission',1015,48);
    ctx.fillText('Spatial frequency (cycles/pixel)',460,460);
    const legend=(pos,color,label,dash=[])=>{
      line(pos,485,pos+28,485,color,dash);
      ctx.fillStyle='#294841';ctx.fillText(label,pos+37,491);
    };
    const curve=(values,color,project)=>{
      if(!values)return;
      ctx.beginPath();ctx.setLineDash([]);ctx.strokeStyle=color;
      let start=true;
      values.forEach((v,i)=>{
        if(v==null){start=true;return;}
        ctx[start?'moveTo':'lineTo'](x(c.frequency[i]),project(v));
        start=false;
      });
      ctx.stroke();
    };
    ctx.lineWidth=3;
    curve(c.power,'#235d93',v=>y(db(v)));
    curve(c.signal,'#138365',v=>y(db(v)));
    if(c.floor)line(85,y(db(c.floor)),1110,y(db(c.floor)),'#8655a1',[7,5]);
    curve(c.frequency.map(v=>1/(1+(v/f.butterworth_cutoff)**(2*f.butterworth_order))),'#b36c20',right);
    line(x(f.butterworth_cutoff),65,x(f.butterworth_cutoff),403,'#243d43');
    if(cutoff!=null)line(x(cutoff),65,x(cutoff),403,'#cf3c49',[9,7]);
    legend(50,'#235d93','Measured');legend(220,'#138365','Signal estimate');
    legend(420,'#8655a1','Noise floor',[7,5]);legend(590,'#b36c20','Butterworth');
    legend(774,'#243d43','Current '+f.butterworth_cutoff);
    if(cutoff!=null)legend(955,'#cf3c49','Suggested '+fmt(cutoff),[9,7]);
    const band=$('#preview-band').value;
    $('#radial-info').textContent=band+' cm⁻¹ · Median radial power after APS, before low-pass. '+c.reason;
    if(d.order!=null){
      $('#radial-info').textContent+=' Suggested pair · '+fmt(d.recovery)+'% modeled peak recovery · '+
        fmt(d.ringing)+'% step overshoot. Both simulations cover the low-pass alone.';
    }
    table($('#radial-bands'),d.bands,d.order==null?['band','cutoff','confidence','reason']:['band','cutoff','order','confidence','reason']);
    $('#radial-panel').hidden=false;
  }
  async function advise(parameters,current){
    const title=$('#cutoff-result'),detail=$('#cutoff-detail'),use=$('#use-cutoff');
    const all=parameters.recommendation.scope==='all';
    const request=structuredClone({...parameters,wavenumber:+$('#preview-band').value});
    try{
      let d;
      do{
        d=await api('/api/recommend-cutoff',request);
        if(!current())return;
        if(!d.done)title.textContent='Estimating cutoff · '+d.completed+' / '+d.total;
      }while(!d.done);
      const f=spatial.active().fourier;
      radial(d,f);
      if(d.cutoff==null){title.textContent='No recommendation';detail.textContent=d.reason;return;}
      const joint=d.order!=null;
      title.textContent='Suggested '+fmt(d.cutoff)+(joint?' · Order '+d.order:'')+' · '+d.confidence+' confidence';
      const scope='Sets '+(joint?'cutoff and order':'cutoff')+' for '+(all?'all '+d.count+' bands.':
        parameters.assignments.fourier?.mode==='individual'?'this band.':'this assignment.');
      detail.textContent=(all?d.used+' of '+d.count+' bands used. ':'')+scope+
        (d.minimum==null?'':' Feature minimum '+fmt(d.minimum)+'.');
      use.disabled=false;
      use.onclick=()=>{if(current())spatial.useCutoff(d.cutoff,d.order);};
    }catch(e){
      if(current()){title.textContent='No recommendation';detail.textContent=e.message;}
    }
  }
  return {reset,render,advise};
})();
