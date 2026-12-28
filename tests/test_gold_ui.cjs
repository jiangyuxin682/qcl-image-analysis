const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../ui/static_processing/gold.js'),'utf8');

function setup(){
  const nodes=new Map();
  const el=()=>({value:'',style:{},append(child){this.child=child;},replaceChildren(){},parentElement:{}});
  const $=selector=>{
    if(!nodes.has(selector))nodes.set(selector,el());
    return nodes.get(selector);
  };
  for(const [key,value] of Object.entries({'has-gold':'yes','qc-deviation':'10','gold-margin':'3',
      'gold-position':'right','gold-statistic':'median',
      'preview-pattern':'p0','preview-band':'1650'}))$('#'+key).value=value;
  $('#gold-coordinates').append=label=>nodes.set('#'+label.child.id,label.child);
  const canvas={width:120,height:80,getBoundingClientRect:()=>({left:20,top:40,width:240,height:160}),
    getContext:()=>({drawImage(){},fillRect(){}}),setPointerCapture(){}};
  const plots=[],state={step:3,qc:[],patterns:['p0','p1'],bands:[1600,1650],
    canvases:[{canvas,kind:'full_raw'}],normalizationDirty:false};
  const context={state,$,$$:()=>[],el,clearTimeout(){},setTimeout(){},fillSelect(n,vs,v){n.value=String(v??vs[0]);},
    table(){},trendPlot:(...args)=>plots.push(args),normalizationControls(){},drawROIOverlay(){},
    invalidateFrom:n=>context.invalidated=n,document:{body:{classList:{contains:()=>false}}},
    QCLImages:{eventPoint:e=>({clientX:e.clientX,clientY:e.clientY})}};
  vm.createContext(context);
  const ui=vm.runInContext(source+'\ngoldUI;',context);
  return {context,state,canvas,ui,$,plots};
}

test('reverse drag uses client coordinates, invalidates downstream stages and keeps pattern overrides local',async()=>{
  const {context,canvas,ui,$,state}=setup();
  context.api=async()=>{throw Error('No gold detected');};
  await ui.preview();
  const drag=(x1,x2)=>{
    canvas.onpointerdown({clientX:x1,clientY:160});
    canvas.onpointermove({clientX:x2,clientY:60});
    canvas.onpointerup({clientX:x2,clientY:60});
  };
  drag(220,190);
  const config=()=>ui.payload().gold_config;
  assert.deepEqual({...config().rois.right},{x_min:85,x_max:100,y_min:10,y_max:60});
  assert.equal(context.invalidated,4);
  assert.equal(state.normalizationDirty,true);
  $('#preview-pattern').value='p1';
  drag(230,200);
  assert.equal(config().overrides.p1.right.x_min,90);
  assert.equal(config().rois.right.x_min,85);
  $('#reset-gold').onclick();
  assert.equal(config().overrides.p1,undefined);
});

test('two-sided trend plots follow the current band and pattern',()=>{
  const {state,ui,plots}=setup();
  state.qc=state.patterns.flatMap((pattern,frame)=>state.bands.map(wavenumber=>
    ({pattern,frame,wavenumber,gold_left:90,gold_right:100,i_goldref:95})));
  ui.trends();
  assert.equal(plots.length,2);
  assert.deepEqual(plots[0][1].map(r=>r.wavenumber),[1650,1650]);
  assert.deepEqual(plots[1][1].map(r=>r.frame),[1600,1650]);
  assert.equal(plots[1][5].length,3);
});

test('automatic detection uses the reference frame, checks every position, and leaves manual bounds intact',async()=>{
  const {context,state,ui,$,canvas}=setup();
  state.normalizationDirty=true;state.mapping={1650:[1600]};state.maxStep=3;
  $('#preview-band').value='1650';
  ui.reset();
  const requests=[];
  context.fmt=String;
  context.api=async (path,body)=>{
    requests.push(body);
    if(body.detect)return {rois:{right:{x_min:85,x_max:100,y_min:10,y_max:60}}};
    const right=body.gold_config.rois.right;
    return {positions:{p0:{dx:0,rois:{right}},p1:{dx:4,rois:{right}}},pixels:[[12,90]],stats:{combined:{signal:4}}};
  };
  await ui.preview();
  assert.equal(requests[0].pattern,'p0');
  assert.equal(requests[0].wavenumber,1600);
  assert.equal(requests[1].wavenumber,1650);
  assert.equal(requests[1].gold_config.reference_band,1600);
  assert.equal(requests[1].gold_config.reference_pattern,'p0');
  assert.equal($('#gold-reference').textContent,'p0 · 1600 cm⁻¹');
  assert.equal(requests[1].check_all,true);
  assert.equal(requests[1].relative_threshold,.1);
  assert.equal(requests[1].gold_config.statistic,'median');
  assert.equal($('#gold-status').textContent,'✓ Passed');
  assert.equal($('#gold-range').textContent,'0 to 4 px');
  assert.equal($('#normalize').disabled,false);
  canvas.onpointerdown({clientX:194,clientY:60});
  canvas.onpointerup({clientX:220,clientY:160});
  await ui.preview();
  assert.equal(requests.at(-1).check_all,true);
  assert.equal($('#gold-x_min').value,87);
  assert.equal($('#gold-manual').textContent,1);
  $('#preview-band').value='1600';
  await ui.preview();
  assert.equal(requests.at(-1).check_all,false);
  assert.equal(requests.filter(r=>r.detect).length,1);
  assert.equal($('#gold-x_min').value,87);
  $('#reset-gold').onclick();
  await ui.preview();
  assert.equal(requests.filter(r=>r.detect).length,2);
  assert.equal($('#gold-x_min').value,85);
  assert.match($('#gold-message').textContent,/I_gold = 4/);
});

test('a delayed detection cannot replace the current manual ROI',async()=>{
  const {context,state,canvas,ui}=setup();
  state.normalizationDirty=true;
  let finish;
  context.api=()=>new Promise(resolve=>{finish=resolve;});
  const pending=ui.preview();
  canvas.onpointerdown({clientX:194,clientY:60});
  canvas.onpointerup({clientX:220,clientY:160});
  finish({rois:{right:{x_min:85,x_max:100,y_min:10,y_max:60}}});
  await pending;
  assert.equal(ui.payload().gold_config.rois.right.x_min,87);
});

test('tracking failures block calculation and raw mode bypasses detection',async()=>{
  const {context,state,ui,$}=setup();
  state.normalizationDirty=true;
  const right={x_min:85,x_max:100,y_min:10,y_max:60};
  let calls=0;
  context.fmt=String;
  context.api=async (path,body)=>{
    calls++;
    if(body.detect)return {rois:{right}};
    return {positions:{p0:{dx:0,rois:{right}},p1:{error:'Maximum X drift exceeded'}},stats:{combined:{signal:4}}};
  };
  await ui.preview();
  assert.equal($('#gold-status').textContent,'Needs review');
  assert.equal($('#gold-count').textContent,'1 / 2');
  assert.equal($('#gold-failures').textContent,1);
  assert.equal($('#normalize').disabled,true);
  $('#has-gold').value='no';ui.changed();await ui.preview();
  assert.equal(calls,2);
  assert.equal($('#normalize').disabled,false);
  assert.match($('#normalize').textContent,/Skip reflectance/);
});

test('simplified controls keep legacy modes out of new calculations',()=>{
  const {ui,$,state}=setup();
  const html=fs.readFileSync(require('node:path').join(__dirname,'../ui/static_processing/index.html'),'utf8');
  assert.doesNotMatch(html,/id="(gold-tracking|gold-selection|gold-pattern|gold-band|gold-method|detect-gold|check-gold|reference-pixels)"/);
  assert.match(html,/id="gold-advanced"/);
  for(const method of ['manual','automatic','global']){
    ui.reset({has_gold:true,applied_settings:true,gold_config:{method,statistic:'brightest',tracking:'fixed',selection:'shared'}});
    ui.controls();
    const config=ui.payload().gold_config;
    assert.equal(config.tracking,'auto');
    assert.equal(config.selection,'independent');
    assert.equal(config.method,'automatic');
    assert.equal(config.statistic,'median');
  }
  state.normalizationDirty=false;state.hasGold=true;state.maxStep=4;
  ui.controls();assert.match($('#normalize').textContent,/Continue to on-MS/);
  ui.changed();assert.equal($('#normalize').textContent,'Calculate reflectance');
  $('#qc-deviation').value='15';assert.equal(ui.payload().relative_threshold,.15);
});


test('changing preview or applying old settings cannot change the first selected reference',()=>{
  const {ui,state,$}=setup();
  state.patterns=['p4','p7'];state.bands=[1070,1085,1100];
  state.mapping={1085:[1070,1100]};state.maxStep=3;state.normalizationDirty=true;
  $('#preview-pattern').value='p7';$('#preview-band').value='1100';
  const old={has_gold:true,gold_config:{method:'automatic',reference_pattern:'p7',reference_band:1085}};
  ui.reset({...old,applied_settings:true});ui.controls();
  assert.equal($('#gold-reference').textContent,'p4 · 1070 cm⁻¹');
  assert.equal(ui.payload().gold_config.reference_pattern,'p4');
  assert.equal(ui.payload().gold_config.reference_band,1070);
  state.normalizationDirty=false;state.maxStep=4;state.hasGold=true;
  ui.reset(old);ui.controls();
  assert.equal($('#gold-reference').textContent,'p7 · 1085 cm⁻¹');
  ui.changed();
  assert.equal($('#gold-reference').textContent,'p4 · 1070 cm⁻¹');
});

test('Section 4 exposes one crop action and discards stale position previews',async()=>{
  const app=fs.readFileSync(require('node:path').join(__dirname,'../ui/static_processing/app.js'),'utf8');
  const html=fs.readFileSync(require('node:path').join(__dirname,'../ui/static_processing/index.html'),'utf8');
  const section=html.split('<section data-step="4"')[1].split('</section>')[0];
  assert.doesNotMatch(section,/preview-drift|ms-current|reset-ms|drift-enabled|reuse-gold/);
  assert.match(section,/id="crop-format"/);
  assert.match(section,/<option value="size" selected>Start &amp; size<\/option>/);
  for(const axis of ['x','y']){
    assert.ok(section.includes(`id="crop-${axis}-bound" hidden>`));
    assert.ok(section.includes(`id="crop-${axis}-size">`));
  }
  assert.equal(section.match(/type="number"/g).length,6);
  assert.equal(section.match(/<button/g).length,1);
  const {context,state,$}=setup();
  const pending=[];
  context.api=(path,body)=>new Promise(resolve=>pending.push({resolve,path,body}));
  context.drawAll=()=>{};
  vm.runInContext(app.slice(app.indexOf('function showCrop()'),app.indexOf('function r0Coordinates()')),context);
  state.step=state.maxStep=4;
  state.rois={on:{x_min:20,x_max:80,y_min:10,y_max:40}};
  context.beginCrop();const first=context.previewCrop();
  $('#preview-pattern').value='p1';
  state.rois.on={...state.rois.on,x_min:25};
  context.beginCrop();const second=context.previewCrop();
  assert.equal($('#confirm-crop').disabled,true);
  assert.equal(pending[1].body.reference_pattern,'p1');
  assert.equal(pending[1].path,'/api/crop-preview');
  pending[1].resolve({rois:{p1:state.rois.on},settings:{reuse_gold:true}});
  await second;
  pending[0].resolve({rois:{p0:pending[0].body.roi}});
  await first;
  assert.equal(state.cropPlan.rois.p1.x_min,25);
  assert.equal($('#confirm-crop').disabled,false);
  assert.match($('#crop-status').textContent,/55 × 30 px/);
});

test('Section 4 keeps bounds, dimensions and shifted preview coordinates in sync',async()=>{
  const app=fs.readFileSync(require('node:path').join(__dirname,'../ui/static_processing/app.js'),'utf8');
  const {context,state,$}=setup();
  const timers=[];
  context.setTimeout=fn=>timers.push(fn);
  context.drawAll=()=>{};
  context.api=async(path,{roi})=>({rois:{p0:roi,p1:{...roi,x_min:roi.x_min+4,x_max:roi.x_max+4}},settings:{reuse_gold:true}});
  vm.runInContext(app.slice(app.indexOf('function showCrop()'),app.indexOf('function r0Coordinates()')),context);
  state.step=state.maxStep=4;
  state.rois={on:null};
  const fields=['x-start','x-end','y-start','y-end','width','height'].map(key=>$('#crop-'+key));
  for(const input of fields){
    input.validity={badInput:false};
    Object.defineProperty(input,'valueAsNumber',{get:()=>Number(input.value)});
  }
  const edit=(index,value)=>{fields[index].value=String(value);fields[index].oninput();};
  const format=value=>{$('#crop-format').value=value;$('#crop-format').onchange();};
  format('bounds');
  [20,245,0,233].forEach((v,i)=>edit(i,v));
  assert.equal($('#confirm-crop').disabled,true);
  timers.pop()();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal($('#confirm-crop').disabled,false);
  const plan=state.cropPlan;
  format('size');
  assert.equal($('#crop-x-bound').hidden,true);
  assert.equal($('#crop-x-size').hidden,false);
  assert.deepEqual(fields.map(i=>+i.value),[20,245,0,233,225,233]);
  $('#preview-pattern').value='p1';
  context.showCrop();
  assert.deepEqual(fields.map(i=>+i.value),[24,249,0,233,225,233]);
  assert.equal(state.cropPlan,plan);
  edit(0,30);
  edit(4,200);
  edit(5,100);
  assert.equal(state.cropPlan.request.reference_pattern,'p1');
  assert.deepEqual({...state.cropPlan.request.roi},{x_min:30,x_max:230,y_min:0,y_max:100});
  format('bounds');
  assert.equal(+fields[1].value,230);
  assert.equal(+fields[3].value,100);
  for(const bad of ['',31,29,45.5]){
    edit(1,bad);
    assert.equal($('#confirm-crop').disabled,true);
    assert.equal(state.rois.on,null);
  }
  edit(1,32);
  assert.equal(+fields[4].value,2);
  edit(0,-1);
  assert.equal(state.rois.on,null);
  state.rois.on={x_min:5,x_max:25,y_min:3,y_max:15};
  context.beginCrop();
  assert.deepEqual(fields.map(i=>+i.value),[5,25,3,15,20,12]);
});

test('entering Section 5 after cropping starts the spatial preview',async()=>{
  const app=fs.readFileSync(require('node:path').join(__dirname,'../ui/static_processing/app.js'),'utf8');
  const {context,state}=setup();
  const calls=[];
  Object.assign(context,{
    backgroundRows:[],backgroundRevision:0,updateSignalLabels(){},
    schedulePreview:()=>calls.push('preview'),
    spatial:{enter:()=>calls.push('enter'),tab:()=>'fourier',autoInspect:epoch=>calls.push(epoch)}
  });
  vm.runInContext(app.slice(app.indexOf('async function refreshView('),app.indexOf('function drawGoldPixels(')),context);
  state.step=5;
  state.viewEpoch=0;
  await context.refreshView();
  assert.deepEqual(calls,['enter','preview',1]);
});

test('tilted detection keeps slope until manual rectangle replacement, then restores it',async()=>{
  const {context,state,ui,$}=setup();
  state.normalizationDirty=true;
  context.fmt=String;
  const right={x_min:85,x_max:95,y_min:10,y_max:70,slope:-.08};
  context.api=async(path,body)=>{
    if(body.detect)return {rois:{right}};
    const rois=body.gold_config.rois;
    return {positions:{p0:{dx:0,rois},p1:{dx:0,rois}},pixels:[[15,90]],stats:{combined:{signal:4}}};
  };
  await ui.preview();
  assert.match($('#gold-edit-hint').textContent,/Tilt -4.57°/);
  assert.equal(ui.payload().gold_config.rois.right.slope,-.08);
  $('#gold-x_min').value='86';
  $('#gold-x_min').oninput();
  await ui.preview();
  assert.equal(ui.payload().gold_config.rois.right.slope,undefined);
  assert.doesNotMatch($('#gold-edit-hint').textContent,/Tilt/);
  $('#reset-gold').onclick();
  await ui.preview();
  assert.equal(ui.payload().gold_config.rois.right.slope,-.08);
});
