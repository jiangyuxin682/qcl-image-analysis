const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const read=name=>fs.readFileSync(path.join(__dirname,'../ui/static_processing',name),'utf8');
const html=read('index.html').split('<section data-step="5"')[1].split('</section>')[0];

function setup(){
  const el=(tag,textContent)=>({tag,textContent,value:'',children:[],parentElement:{},style:{},remove(){},
    replaceChildren(){this.children=[];},append(...items){this.children.push(...items);},
    prepend(...items){this.children.unshift(...items);},querySelectorAll:()=>[],addEventListener(){},setAttribute(){}});
  const nodes=new Map();
  const $=id=>{
    if(!nodes.has(id))nodes.set(id,el('div'));
    return nodes.get(id);
  };
  for(const [tag,id] of html.matchAll(/<input[^>]*id="([^"]+)"[^>]*>/g)){
    Object.assign($('#'+id),{type:tag.match(/type="([^"]+)"/)?.[1],checked:tag.includes('checked'),
      value:tag.match(/value="([^"]*)"/)?.[1]||''});
  }
  for(const [,id,body] of html.matchAll(/<select id="([^"]+)">([\s\S]*?)<\/select>/g)){
    const options=Array.from(body.matchAll(/<option value="([^"]+)"( selected)?>/g),([,value,selected])=>({value,selected}));
    if(options.length)Object.assign($('#'+id),{options,value:(options.find(o=>o.selected)||options[0]).value});
  }
  const state={step:2,discovery:{},qc:[],bands:[1070,1085,1100],mapping:{1085:[1070,1100]}};
  $('#preview-band').value='1085';
  const context={state,el,$,$$:()=>[],structuredClone,Option:class {},table(){},filterMode(){},
    document:{body:{classList:{contains:()=>false}}},
    processingChanged(){spatial.sync();}};
  const spatial=vm.runInNewContext(read('spatial.js')+'\nspatial;',context);
  spatial.configure();
  return {state,$,spatial};
}

test('Section 5 defaults to two tabs and disabled corrections, with a global Huber plane',()=>{
  assert.deepEqual(Array.from(html.matchAll(/data-tab="(.*?)"/g),m=>m[1]),['fourier','flat']);
  assert.doesNotMatch(html,/id="(fft-auto|add-notch)"|option value="none"/);
  for(const id of ['s5-validation','s5-assignment','s5-diagnostics'])assert.ok(html.includes('<details id="'+id+'"'));
  const {spatial,$}=setup();
  assert.equal(spatial.tab(),'fourier');
  assert.equal($('#fft-direction').value,'axes');
  assert.equal($('#fft-run').hidden,true);
  assert.match($('#process').textContent,/Continue without correction/);
  assert.equal(spatial.active().fourier.enabled,false);
  assert.equal(spatial.active().rolling.enabled,false);
  assert.equal($('#rolling-scope').value,'global');
  $('#rolling-enabled').checked=true;
  $('#rolling-enabled').oninput();
  assert.equal($('#flat-model').value,'plane');
  assert.equal(spatial.active().rolling.fitting,'huber');
  assert.equal(spatial.active().rolling.order,1);
  assert.match($('#process').textContent,/Process all bands/);
  $('#flat-model').value='quadratic';$('#flat-model').oninput();
  $('#preview-band').value='1100';spatial.enter();
  assert.equal(spatial.active().rolling.order,2);
});

test('Fourier selections are independent and applying to all copies each peak by value',()=>{
  const {spatial,$}=setup();
  assert.equal($('#fourier-scope').value,'individual');
  $('#filter-mode').value='notch';$('#filter-mode').oninput();
  spatial.add([{fx:0,fy:.1}]);
  assert.equal(spatial.notches().length,1);
  $('#preview-band').value='1070';spatial.enter();
  assert.equal(spatial.notches().length,0);
  assert.match($('#process').textContent,/Process all bands/);
  $('#preview-band').value='1085';spatial.enter();
  const copy=$('#fourier-groups').children.find(n=>n.textContent==='Apply current settings to all bands');
  copy.onclick();
  spatial.notches()[0].strength=.4;
  $('#preview-band').value='1070';spatial.enter();
  assert.equal(spatial.notches()[0].strength,.9);
  assert.equal($('#fourier-scope').value,'individual');
});

test('old disabled Fourier modes and absolute rolling heights survive restoration',()=>{
  const {spatial,$}=setup();
  spatial.restore({fourier:{mode:'none',enabled:true},rolling:{enabled:true,kernel_height:.3}});
  assert.equal(spatial.active().fourier.enabled,false);
  assert.equal($('#filter-mode').value,'notch');
  assert.equal($('#flat-model').value,'rolling');
  assert.equal($('#height-mode').value,'absolute');
  assert.equal($('#rb-height').value,.3);
  assert.equal($('#rb-reject-bright').checked,false);
});

test('new rolling fits reject bright outliers only with dark features and restore saved settings',()=>{
  const {spatial,$}=setup();
  $('#rolling-enabled').checked=true;$('#rolling-enabled').oninput();
  $('#flat-model').value='rolling';$('#flat-model').oninput();
  assert.equal(spatial.active().rolling.reject_bright_outliers,true);
  assert.equal($('#rb-outlier-options').hidden,false);
  const saved=structuredClone(spatial.active());
  $('#rb-reject-bright').checked=false;$('#rb-reject-bright').oninput();
  assert.equal(spatial.active().rolling.reject_bright_outliers,false);
  $('#rb-polarity').value='bright';$('#rb-polarity').oninput();
  assert.equal($('#rb-outlier-options').hidden,true);
  spatial.restore(saved);
  assert.equal($('#rb-reject-bright').checked,true);
  assert.equal($('#rb-outlier-options').hidden,false);
});

function spectrum(width,height,coords){
  const {spatial,$}=setup(),rings=new Set();
  $('#filter-mode').value='notch';$('#filter-mode').oninput();
  const canvas={style:{},setAttribute(){},parentElement:{append(r){rings.add(r);r.remove=()=>rings.delete(r);}}};
  const axis=n=>Array.from({length:n},(_,i)=>(i-Math.floor(n/2))/n);
  const fx=axis(width),fy=axis(height);
  const peaks=coords.map(([ix,iy],i)=>({ix,iy,rank:i+1,fx:fx[ix],fy:fy[iy],
    period_pixels:1/Math.hypot(fx[ix],fy[iy]),sigma_x:.012,sigma_y:.021}));
  const box={width:400,height:300,left:35,top:70};
  canvas.getBoundingClientRect=()=>box;
  const at=(i,j,dx=0)=>({clientX:box.left+(i+.5)*box.width/width+dx,
    clientY:box.top+(j+.5)*box.height/height,shiftKey:false});
  spatial.bindSpectrum(canvas,{width,height,fx,fy,peaks});
  return {canvas,spatial,$,at,box,rings,peaks};
}

test('FFT hover and click use screen distance on either half of an odd, rectangular spectrum',()=>{
  const {canvas,spatial,$,at,box,rings,peaks}=spectrum(225,233,[[160,180]]);
  for(const width of [250,800]){
    box.width=width;
    canvas.onpointermove(at(160,180,12));
    assert.match($('#fft-pick').textContent,/Peak #1 /);
    assert.equal(rings.size,2);
    assert.equal(spatial.notches().length,0);
    canvas.onclick(at(160,180,16));
    assert.equal(spatial.active().fourier.enabled,false);
    assert.equal(rings.size,0);
  }
  canvas.onclick(at(64,52,-10));
  canvas.onclick(at(160,180));
  assert.equal(spatial.notches().length,1);
  assert.equal(spatial.notches()[0].sigma_x,peaks[0].sigma_x);
  assert.equal(spatial.notches()[0].fy,peaks[0].fy);
  canvas.onclick({...at(160,180,10),shiftKey:true});
  assert.equal(spatial.notches().length,2);
  assert.notEqual(spatial.notches()[1].fx,peaks[0].fx);
});

test('nearest crowded candidate wins, arrow keys cycle by rank, Nyquist mirrors collapse',()=>{
  const {canvas,spatial,$,at,rings,peaks}=spectrum(200,200,[[125,100],[127,100],[0,100]]);
  const key=key=>canvas.onkeydown({key,preventDefault(){}});
  canvas.onpointermove(at(127,100,-1));
  assert.match($('#fft-pick').textContent,/Peak #2 /);
  key('ArrowRight');
  assert.equal(rings.size,1);
  key('ArrowRight');
  key('Enter');
  assert.equal(spatial.notches()[0].fx,peaks[0].fx);
  key('Escape');
  assert.equal(rings.size,0);
  canvas.onclick(at(127,100,-1));
  assert.equal(spatial.notches()[1].fx,peaks[1].fx);
  canvas.onpointerleave();
  assert.equal(rings.size,0);
});

test('C needs no clicks, D skips the cutoff, and manual picks survive switching modes',()=>{
  const {spatial,$}=setup();
  const setMode=mode=>{$('#filter-mode').value=mode;$('#filter-mode').oninput();};
  assert.equal(spatial.active().fourier.mode,'adaptive_butterworth');
  assert.equal(spatial.active().fourier.pad_pixels,16);
  assert.equal(spatial.active().fourier.butterworth_cutoff,.35);
  assert.equal(spatial.active().fourier.butterworth_order,4);
  assert.equal(spatial.active().fourier.profile,'general');
  assert.equal($('#adaptive-check').hidden,true);
  $('#fourier-enabled').checked=true;$('#fourier-enabled').oninput();
  assert.equal($('#fft-plot').hidden,true);
  assert.equal($('#adaptive-plot').hidden,false);
  assert.equal($('#butterworth-settings').hidden,false);
  spatial.add([{fy:0,fx:.12}]);
  assert.equal(spatial.notches().length,0);
  $('#butterworth-cutoff').value='.27';$('#butterworth-cutoff').oninput();
  setMode('notch');
  assert.equal($('#fft-plot').hidden,false);
  spatial.add([{fy:0,fx:.12}]);
  setMode('adaptive');
  assert.equal($('#butterworth-settings').hidden,true);
  setMode('adaptive_butterworth');
  const restored=JSON.parse($('#spatial-config').value);
  spatial.restore(restored);
  assert.equal(spatial.active().fourier.butterworth_cutoff,.27);
  assert.equal(spatial.notches().length,1);
  $('#preview-band').value='1070';spatial.enter();
  assert.equal($('#adaptive-check').hidden,true);
  assert.equal(spatial.active().fourier.butterworth_cutoff,.35);
  assert.equal(spatial.active().fourier.butterworth_order,4);
  assert.equal(spatial.active().fourier.enabled,false);
});

test('implicit legacy notch settings retain zero padding',()=>{
  const {spatial}=setup();
  spatial.restore({fourier:{enabled:true,centers:[[0,.2]]},rolling:{enabled:false}});
  assert.equal(spatial.active().fourier.mode,'notch');
  assert.equal(spatial.active().fourier.pad_pixels,0);
  assert.equal(spatial.notches().length,1);
});

test('recommended cutoff changes only the cutoff and peak edits belong to one band',()=>{
  const {spatial,$}=setup();
  assert.equal(spatial.settings().recommendation.scope,'all');
  assert.equal(spatial.settings().recommendation.protect,false);
  $('#fourier-enabled').checked=true;$('#fourier-enabled').oninput();
  const p={fx:.16,fy:.04,active:true};
  spatial.togglePeak(p);
  assert.equal(spatial.settings().peak_edits[1085][0].active,false);
  spatial.useCutoff(.36);
  spatial.restore(JSON.parse($('#spatial-config').value));
  assert.equal(spatial.active().fourier.enabled,true);
  assert.equal(spatial.active().fourier.butterworth_cutoff,.36);
  assert.equal(spatial.settings().peak_edits[1085][0].active,false);
  $('#preview-band').value='1070';spatial.enter();
  assert.equal(spatial.settings().peak_edits[1070],undefined);
  assert.equal(spatial.active().fourier.enabled,false);
  assert.equal(spatial.active().fourier.butterworth_cutoff,.36);
  spatial.settings().recommendation.scope='current';
  spatial.useCutoff(.26);
  assert.equal(spatial.active().fourier.butterworth_cutoff,.26);
  $('#preview-band').value='1085';spatial.enter();
  assert.equal(spatial.active().fourier.butterworth_cutoff,.36);
  spatial.togglePeak({fx:-.16,fy:-.04,active:false,auto_active:true});
  assert.equal(spatial.settings().peak_edits[1085].length,0);
});

test('single-image detection pins the reference and old adaptive projects keep the preset',()=>{
  const {spatial,$}=setup();
  $('#preview-pattern').value='pattern2';
  $('#aps-source').value='single';$('#aps-source').oninput();
  $('#preview-pattern').value='pattern0';spatial.enter();
  assert.equal(spatial.active().fourier.source_pattern,'pattern2');
  spatial.restore({fourier:{enabled:true,mode:'adaptive_butterworth'},rolling:{enabled:false}});
  assert.equal(spatial.active().fourier.profile,'biresonant');
});

test('joint advice applies both values on request while real padding stays per assignment',()=>{
  const {spatial,$}=setup();
  assert.equal(spatial.settings().recommendation.joint,true);
  assert.equal(spatial.active().fourier.real_padding,false);
  $('#real-padding').checked=true;$('#real-padding').oninput();
  spatial.useCutoff(.29,5);
  assert.equal(spatial.active().fourier.real_padding,true);
  assert.equal($('#aps-order').value,5);
  $('#preview-band').value='1070';spatial.enter();
  assert.equal(spatial.active().fourier.butterworth_order,5);
  assert.equal(spatial.active().fourier.butterworth_cutoff,.29);
  assert.equal(spatial.active().fourier.real_padding,false);
  spatial.settings().recommendation.scope='current';
  spatial.useCutoff(.32,3);
  spatial.useCutoff(.31);
  assert.equal(spatial.active().fourier.butterworth_order,3);
  $('#preview-band').value='1085';spatial.enter();
  assert.equal(spatial.active().fourier.butterworth_order,5);
  assert.equal(spatial.active().fourier.real_padding,true);
});
