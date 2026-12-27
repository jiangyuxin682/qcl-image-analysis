const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../ui/static_processing/gold.js'),'utf8');

function setup(){
  const nodes=new Map();
  const el=()=>({value:'',style:{},append(){},replaceChildren(){},parentElement:{}});
  const $=selector=>{
    if(!nodes.has(selector))nodes.set(selector,el());
    return nodes.get(selector);
  };
  for(const [key,value] of Object.entries({'has-gold':'yes','gold-method':'manual',
      'gold-position':'right','gold-statistic':'median','gold-tracking':'fixed',
      'gold-pattern':'p0','preview-pattern':'p0','preview-band':'1650'}))$('#'+key).value=value;
  const canvas={width:120,height:80,getBoundingClientRect:()=>({left:20,top:40,width:240,height:160}),
    getContext:()=>({drawImage(){},fillRect(){}}),setPointerCapture(){}};
  const plots=[],state={step:3,patterns:['p0','p1'],bands:[1600,1650],
    canvases:[{canvas,kind:'full_raw'}],normalizationDirty:false};
  const context={state,$,$$:()=>[],el,clearTimeout(){},setTimeout(){},fillSelect(){},
    table(){},trendPlot:(...args)=>plots.push(args),normalizationControls(){},drawROIOverlay(){},
    invalidateFrom:n=>context.invalidated=n,document:{body:{classList:{contains:()=>false}}},
    QCLImages:{eventPoint:e=>({clientX:e.clientX,clientY:e.clientY})}};
  vm.createContext(context);
  const ui=vm.runInContext(source+'\ngoldUI;',context);
  return {context,state,canvas,ui,$,plots};
}

test('reverse drag uses client coordinates, invalidates downstream stages and keeps pattern overrides local',async()=>{
  const {context,canvas,ui,$,state}=setup();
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
  $('#gold-tracking').value='manual';$('#preview-pattern').value='p1';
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
