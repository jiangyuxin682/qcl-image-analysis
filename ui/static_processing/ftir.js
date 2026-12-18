/* Browser-local antenna spectra. Keep the original wavenumbers for all calculations. */
'use strict';
(function(){
  function parse(text){
    const rows=[];
    let direction=0;
    for(const [index,line] of text.split(/\r\n?|\n/).entries()){
      if(!line.trim())continue;
      const cells=line.trim().split(line.includes(',')?',':/\s+/);
      const [wn,value]=cells.map(Number);
      if(cells.length!==2||!cells[1].trim()||!Number.isFinite(wn)||wn<=0||!Number.isFinite(value)){
        throw Error(`Line ${index+1} must contain a positive wavenumber and a numeric reflectance.`);
      }
      if(rows.length){
        const sign=Math.sign(wn-rows[rows.length-1].wn);
        if(!sign||(direction&&sign!==direction))throw Error(`Wavenumbers must be strictly ordered (line ${index+1}).`);
        direction=sign;
      }
      rows.push({wn,value});
    }
    if(rows.length<2)throw Error('At least two spectral points are required.');
    return direction>0?rows.reverse():rows;
  }

  // Both inputs are descending. Evaluate R₀ only at sample positions inside its domain.
  function compare(sample,reference){
    let j=0,interpolated=0,invalid=0;
    const points=[];
    for(const {wn,value} of sample){
      while(j<reference.length&&reference[j].wn>wn)j++;
      if(j===reference.length)break;
      const right=reference[j];
      let ref=right.value;
      if(wn!==right.wn){
        if(!j)continue;
        const left=reference[j-1];
        ref+=(left.value-ref)*(wn-right.wn)/(left.wn-right.wn);
        interpolated++;
      }
      const a=value>0&&ref>0?Math.log10(ref)-Math.log10(value):null;
      if(a===null)invalid++;
      points.push({wn,value,ref,a});
    }
    return {points,interpolated,invalid};
  }
  const axis=(wn,wavelength)=>wavelength?10000/wn:wn;
  function nearest(xs,x){
    let lo=0,hi=xs.length-1;
    while(lo<hi){
      const mid=(lo+hi)>>1;
      if(xs[mid]<x)lo=mid+1;
      else hi=mid;
    }
    return lo&&x-xs[lo-1]<xs[lo]-x?lo-1:lo;
  }
  function range(low,high,positive=false){
    if(!Number.isFinite(low)||!Number.isFinite(high)||low>=high||!Number.isFinite(high-low))
      throw Error('Enter a numeric minimum below the maximum for each axis.');
    if(positive&&low<=0)throw Error('X values must be positive.');
    return [low,high];
  }
  function reciprocal([low,high]){
    return [10000/high,10000/low];
  }
  function absorbanceCSV(points){
    return ['wavenumber_cm-1,wavelength_um,absorbance',
      ...points.map(p=>[p.wn,10000/p.wn,p.a].join(','))].join('\r\n')+'\r\n';
  }
  if(typeof document==='undefined'){module.exports={parse,compare,axis,nearest,range,reciprocal,absorbanceCSV};return;}
  const panel=document.querySelector('#ftir-panel');
  if(!panel)return;
  const el=id=>panel.querySelector('#ftir-'+id);
  const plots=el('plots'),status=el('status');
  const emptyStatus=status.textContent;
  const spectra={r:null,ref:null},errors={r:'',ref:''};
  let wavelength=false,view={},csvPoints=null;
  const feedback=el('feedback');
  const unit=()=>wavelength?'µm':'cm⁻¹';
  const format=n=>n===null?'—':String(Number(n.toPrecision(7)));
  function svg(parent,tag,attrs={},text){
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value);
    if(text!==undefined)node.textContent=text;
    parent.append(node);
    return node;
  }

  function draw(points,paired){
    const left=105,right=916,top=16,bottom=242;
    if(!view.x){
      const bounds=[points[points.length-1].wn,points[0].wn];
      view.x=wavelength?reciprocal(bounds):bounds;
    }
    const [start,end]=wavelength?view.x:[view.x[1],view.x[0]];
    const xs=points.map(p=>left+(axis(p.wn,wavelength)-start)/(end-start)*(right-left));
    const cursors=[];
    function chart(title,series){
      const figure=document.createElement('figure'),caption=document.createElement('figcaption');
      const label=document.createElement('strong'),readout=document.createElement('output');
      label.textContent=title;
      caption.append(label);
      for(const [,name,color] of series){
        const key=document.createElement('b');
        key.style.color=color;
        key.textContent='━ '+name;
        caption.append(key);
      }
      caption.append(readout);
      figure.append(caption);
      plots.append(figure);
      const root=svg(figure,'svg',{viewBox:'0 0 960 305',role:'img','aria-label':title+' vs '+unit()});
      const id=series[0][0];
      let min=Infinity,max=-Infinity;
      for(const p of points)for(const [key] of series){
        if(p[key]!==null){min=Math.min(min,p[key]);max=Math.max(max,p[key]);}
      }
      const pad=(max-min)*.07||Math.abs(max)*.05||.01;
      if(!view[id])view[id]=[min-pad,max+pad];
      [min,max]=view[id];
      const clipId='ftir-clip-'+id;
      const clip=svg(svg(root,'defs'),'clipPath',{id:clipId});
      svg(clip,'rect',{x:left,y:top,width:right-left,height:bottom-top});
      const y=v=>bottom-(v-min)/(max-min)*(bottom-top);
      const grid={stroke:'#dce6df','stroke-dasharray':'4 4'};
      const tick={fill:'#506760','text-anchor':'middle'};
      for(let i=0;i<=5;i++){
        const x=left+(right-left)*i/5;
        svg(root,'line',{...grid,x1:x,x2:x,y1:top,y2:bottom});
        svg(root,'text',{...tick,x,y:bottom+23},Number((start+(end-start)*i/5).toPrecision(6)));
      }
      for(let i=0;i<=4;i++){
        const v=min+(max-min)*i/4;
        svg(root,'line',{...grid,x1:left,x2:right,y1:y(v),y2:y(v)});
        svg(root,'text',{...tick,x:left-10,y:y(v)+5,'text-anchor':'end'},Number(v.toPrecision(6)));
      }
      svg(root,'text',{...tick,x:(left+right)/2,y:293},wavelength?'Wavelength (µm)':'Wavenumber (cm⁻¹)');
      const curves=svg(root,'g',{'clip-path':'url(#'+clipId+')'});
      for(const [key,,color] of series){
        let d='',connected=false;
        points.forEach((p,i)=>{
          if(p[key]===null){connected=false;return;}
          d+=(connected?'L':'M')+xs[i].toFixed(3)+','+y(p[key]).toFixed(3);
          if(!connected&&points[i+1]?.[key]==null)svg(curves,'circle',{cx:xs[i],cy:y(p[key]),r:2,fill:color});
          connected=true;
        });
        svg(curves,'path',{d,fill:'none',stroke:color,'stroke-width':2,'stroke-linejoin':'round'});
      }
      const cursor=svg(root,'g',{class:'ftir-transient','pointer-events':'none'});
      svg(cursor,'line',{x1:0,x2:0,y1:top,y2:bottom,stroke:'#617c74','stroke-dasharray':'4 3'});
      const dots=series.map(([,,fill])=>svg(cursor,'circle',{cx:0,r:5,fill,stroke:'white'}));
      function show(i){
        cursor.style.display=i===null?'none':'';
        if(i===null){readout.textContent='Move over the plot to inspect values';return;}
        const p=points[i];
        cursor.setAttribute('transform',`translate(${xs[i]} 0)`);
        const values=series.map(([key,name],j)=>{
          dots[j].style.display=p[key]===null||p[key]<min||p[key]>max?'none':'';
          if(p[key]!==null)dots[j].setAttribute('cy',y(p[key]));
          return name+' = '+format(p[key]);
        });
        readout.textContent=[format(axis(p.wn,wavelength))+' '+unit(),...values].join('   ·   ');
      }
      show(null);
      cursors.push(show);
      const position=e=>new DOMPoint(e.clientX,e.clientY).matrixTransform(root.getScreenCTM().inverse());
      const inside=p=>p.x>=left&&p.x<=right&&p.y>=top&&p.y<=bottom;
      const clamp=p=>({x:Math.max(left,Math.min(right,p.x)),y:Math.max(top,Math.min(bottom,p.y))});
      let drag=null;
      function cancel(){
        if(!drag)return;
        drag.box.remove();
        drag=null;
      }
      root.addEventListener('pointerdown',e=>{
        const p=position(e);
        if(e.button!==0||drag||!inside(p))return;
        root.setPointerCapture(e.pointerId);
        const box=svg(root,'rect',{class:'ftir-transient',fill:'#137e6b','fill-opacity':.14,stroke:'#137e6b'});
        drag={p,box,pointer:e.pointerId};
        cursors.forEach(update=>update(null));
      });
      root.addEventListener('pointermove',e=>{
        const p=position(e);
        if(drag){
          if(e.pointerId!==drag.pointer)return;
          const q=clamp(p);
          for(const [axis,size] of [['x','width'],['y','height']]){
            drag.box.setAttribute(axis,Math.min(q[axis],drag.p[axis]));
            drag.box.setAttribute(size,Math.abs(q[axis]-drag.p[axis]));
          }
          return;
        }
        const i=nearest(xs,p.x);
        const index=inside(p)&&xs[i]>=left&&xs[i]<=right?i:null;
        cursors.forEach(update=>update(index));
      });
      root.addEventListener('pointerup',e=>{
        if(!drag||drag.pointer!==e.pointerId)return;
        const p=drag.p,q=clamp(position(e));
        cancel();
        const fromX=x=>start+(x-left)/(right-left)*(end-start);
        const fromY=y=>min+(bottom-y)/(bottom-top)*(max-min);
        const next={...view};
        if(Math.abs(p.x-q.x)>4)next.x=[fromX(p.x),fromX(q.x)].sort((a,b)=>a-b);
        if(Math.abs(p.y-q.y)>4)next[id]=[fromY(Math.max(p.y,q.y)),fromY(Math.min(p.y,q.y))];
        if(next.x!==view.x||next[id]!==view[id])applyView(next);
      });
      root.addEventListener('lostpointercapture',cancel);
      root.addEventListener('pointercancel',cancel);
      root.addEventListener('pointerleave',()=>cursors.forEach(update=>update(null)));
    }
    const lines=[['value','R','#087e70']];
    if(paired)lines.push(['ref','R₀','#c66317']);
    chart('Reflectance',lines);
    if(paired&&points.some(p=>p.a!==null)){
      csvPoints=points;
      chart('Absorbance',[['a','A','#7940b5']]);
    }
    el('unit').textContent=unit();
    el('a-range').hidden=!csvPoints;
    el('csv').disabled=!csvPoints;
    for(const [key,[low,high]] of Object.entries(view)){
      el(key+'-min').value=low;
      el(key+'-max').value=high;
    }
  }

  function render(next={}){
    view=next;
    csvPoints=null;
    feedback.textContent='';
    el('view').hidden=!spectra.r;
    plots.replaceChildren();
    el('clear').disabled=!el('ref').files.length;
    el('clear-plots').disabled=!el('r').files.length&&!el('ref').files.length;
    el('wn').setAttribute('aria-pressed',String(!wavelength));
    el('wl').setAttribute('aria-pressed',String(wavelength));
    const {r,ref}=spectra;
    const messages=Object.values(errors).filter(Boolean);
    if(!r)messages.push('Choose a sample R to display the spectrum.');
    else if(!ref){
      messages.push(`R · ${r.length} points. Add R₀ to calculate absorbance.`);
      draw(r,false);
    }else{
      const {points,interpolated,invalid}=compare(r,ref);
      if(points.length<2){
        messages.push('Fewer than two R points overlap R₀. Showing R only.');
        draw(r,false);
      }else{
        messages.push(`${points.length} shared points on the R grid.`);
        if(points.length!==r.length||points.length!==ref.length)messages.push('Both plots use the overlapping range only.');
        if(interpolated)messages.push(`R₀ was linearly interpolated in wavenumber at ${interpolated} points.`);
        if(invalid)messages.push(`Absorbance is undefined at ${invalid} points where R or R₀ is zero or negative.`);
        draw(points,true);
      }
    }
    status.textContent=el('clear-plots').disabled?emptyStatus:messages.join(' ');
  }
  for(const key of ['r','ref']){
    const input=el(key);
    input.addEventListener('change',async()=>{
      const file=input.files[0];
      spectra[key]=null;
      errors[key]=file?'Reading '+file.name+'…':'';
      render();
      if(!file)return;
      try{
        const text=await file.text();
        if(input.files[0]!==file)return;
        spectra[key]=parse(text);
        errors[key]='';
      }catch(error){
        if(input.files[0]!==file)return;
        errors[key]=file.name+' · '+error.message;
      }
      render();
    });
  }
  el('clear-plots').addEventListener('click',()=>{
    for(const key of ['r','ref']){
      el(key).value='';
      spectra[key]=null;
      errors[key]='';
    }
    render();
  });
  el('clear').addEventListener('click',()=>{
    el('ref').value='';
    spectra.ref=null;
    errors.ref='';
    render();
  });
  function applyView(next){
    try{
      for(const [key,[low,high]] of Object.entries(next))range(low,high,key==='x');
    }catch(error){feedback.textContent=error.message;return;}
    render(next);
  }
  function applyInputs(){
    const next={};
    for(const key of Object.keys(view)){
      next[key]=['min','max'].map(side=>el(key+'-'+side).valueAsNumber);
    }
    applyView(next);
  }
  el('apply').addEventListener('click',applyInputs);
  el('view').addEventListener('keydown',e=>{
    if(e.key==='Enter'&&e.target.type==='number'){e.preventDefault();applyInputs();}
  });
  el('reset').addEventListener('click',()=>render());
  for(const key of ['wn','wl']){
    el(key).addEventListener('click',()=>{
      if(wavelength===(key==='wl'))return;
      wavelength=key==='wl';
      render(view.x?{...view,x:reciprocal(view.x)}:{});
    });
  }

  const basename=()=>el('r').files[0].name.replace(/\.[^.]+$/,'');
  function download(blob,filename){
    const link=document.createElement('a');
    link.href=URL.createObjectURL(blob);
    link.download=filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  }
  el('csv').addEventListener('click',()=>{
    if(csvPoints)download(new Blob([absorbanceCSV(csvPoints)],{type:'text/csv;charset=utf-8'}),basename()+'-absorbance.csv');
  });

  async function plotPNG(){
    const figures=plots.querySelectorAll('figure');
    const height=48+figures.length*350;
    const sheet=svg(document.createDocumentFragment(),'svg',{width:960,height,viewBox:`0 0 960 ${height}`,
      'font-family':'Arial, sans-serif','font-size':14,fill:'#213a35'});
    svg(sheet,'rect',{width:960,height,fill:'white'});
    svg(sheet,'text',{x:28,y:31,'font-weight':'bold','font-size':20},'FTIR spectra');
    figures.forEach((figure,i)=>{
      const offset=48+i*350;
      svg(sheet,'text',{x:28,y:offset+20,'font-size':16,'font-weight':'bold'},figure.querySelector('strong').textContent);
      figure.querySelectorAll('b').forEach((key,j)=>{
        const x=172+j*90;
        svg(sheet,'line',{x1:x,x2:x+24,y1:offset+15,y2:offset+15,stroke:key.style.color,'stroke-width':3});
        svg(sheet,'text',{x:x+32,y:offset+20,fill:key.style.color},key.textContent.slice(2));
      });
      const plot=figure.querySelector('svg').cloneNode(true);
      plot.querySelectorAll('.ftir-transient').forEach(node=>node.remove());
      plot.setAttribute('width',960);
      plot.setAttribute('height',305);
      plot.setAttribute('y',offset+32);
      sheet.append(plot);
    });
    const url=URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(sheet)],{type:'image/svg+xml;charset=utf-8'}));
    try{
      const image=new Image();
      image.src=url;
      await image.decode();
      const canvas=document.createElement('canvas');
      canvas.width=1920;
      canvas.height=height*2;
      canvas.getContext('2d').drawImage(image,0,0,canvas.width,canvas.height);
      const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
      if(!blob)throw Error('Could not create the PNG.');
      return blob;
    }finally{URL.revokeObjectURL(url);}
  }
  el('png').addEventListener('click',async()=>{
    el('png').disabled=true;
    const filename=basename()+'-ftir.png';
    try{download(await plotPNG(),filename);}
    catch(error){feedback.textContent='PNG download failed. '+error.message;}
    finally{el('png').disabled=false;}
  });
})();
