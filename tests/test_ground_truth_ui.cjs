const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const code=fs.readFileSync('ui/static_tracking/truth.js','utf8');

test('F1 playback can use the full stack and locks editing until returned to F1',()=>{
  const context=vm.createContext({enabled:true,cell:1,tracks:new Map([[1,{start:0,end:0}]]),
    data:{built:false},playing:false,index:()=>0,el:()=>({})});
  vm.runInContext(code.slice(code.indexOf('function previewOnly('),code.indexOf('function closest(')),context);
  assert.equal(context.range(),null);
  assert.equal(context.previewOnly(),false);
  context.playing=true;
  assert.equal(context.previewOnly(),true);
  context.playing=false;
  context.index=()=>42;
  assert.equal(context.previewOnly(),true);
  context.data.built=true;
  assert.equal(context.previewOnly(),false);
  assert.deepEqual(Array.from(context.range()),[0,0]);
});

test('trajectory preview counts one cell and excludes protected labels and gaps',()=>{
  const t={rows:new Map([[20,{id:8,status:'Confirmed'}],[21,{id:2,recheck:true}],
    [22,{id:4}],[23,{id:1,status:'Uncertain',recheck:true}],[24,{id:0,recheck:true}],
    [26,{id:7,status:'Unresolvable'}],[27,{id:9,status:'Needs recheck'}]])};
  const context=vm.createContext({});
  vm.runInContext(code.slice(code.indexOf('const recheck='),code.indexOf('const problem='))+
    code.slice(code.indexOf('function batchSummary('),code.indexOf('function batchPreview(')),context);
  assert.equal(context.batchSummary(t,20,27,true).count,3);
  assert.equal(context.batchSummary(t,20,27,false).count,1);
  assert.equal(context.batchSummary(t,21,22,true).count,2);
  assert.equal(context.batchSummary(t,23,26,true).count,0);
});

test('review queue prioritizes interior cells and keeps family and first-frame orders distinct',()=>{
  const list={replaceChildren(){}},order={value:'family'},filter={value:'all'};
  const tracks=new Map([
    [1,{cell:1,start:0,edge:true}],
    [2,{cell:2,start:0}],
    [3,{cell:3,start:0}],
    [4,{cell:4,start:4,parent:2}],
    [5,{cell:5,start:4,parent:2,edge:true}],
    [6,{cell:6,start:8}],
  ]);
  const context=vm.createContext({
    el:n=>({Order:order,Filter:filter,List:list})[n],cell:2,tracks,
    data:{divisions:[{parent:2,children:[4,5]}]},
    Option:class {constructor(){this.dataset={};}}
  });
  vm.runInContext(code.slice(code.indexOf('function order('),code.indexOf('function rebuild(')),context);
  const ids=()=>{context.order();return Array.from(context.queue,t=>t.cell);};
  assert.deepEqual(ids(),[2,4,3,6,1,5]);
  order.value='initial';
  assert.deepEqual(ids(),[2,3,4,6,1,5]);
  filter.value='edge';
  assert.deepEqual(ids(),[1,5]);
});
