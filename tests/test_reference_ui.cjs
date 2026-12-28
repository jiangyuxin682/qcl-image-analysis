const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../ui/static_processing/app.js'),'utf8');
function setup(bands){
  const nodes=new Map();
  const $=id=>{
    if(!nodes.has(id))nodes.set(id,{value:'',options:[],removeAttribute(k){delete this[k]}});
    return nodes.get(id);
  };
  const state={bands,mapping:{1502:[]},maxStep:6};
  const context={$,state,fillSelect(node,choices,value){
    node.options=choices.map(x=>({value:x}));node.value=String(value);
  }};
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function r0Options()'),source.indexOf("$('#r0-apply-all').onclick")),context);
  vm.runInContext(source.slice(source.indexOf('function referenceTime('),source.indexOf('function r0Mode()')),context);
  $('#r0-method').value='cellpose';
  return context;
}
test('Section 6 chooses the amide pair, a single amide or a configurable alternative',()=>{
  for(const [bands,expected] of [[[1555,1658],[1555,1658]],[[1555],[1555]],[[1658],[1658]],[[1502,1799],[1502]]]){
    const c=setup(bands);
    c.renderR0References();
    const params=c.r0PreviewParams();
    assert.equal(params.r0_method,'cellpose');
    assert.deepEqual(JSON.parse(params.r0_options).selection_bands,expected);
    assert.equal(c.$('#r0-closing-label').hidden,true);
    assert.equal(c.$('#r0-cellpose').hidden,false);
    c.$('#r0-auto-band').value=String(bands.at(-1));
    assert.deepEqual([...c.r0Options().selection_bands],[bands.at(-1)]);
    c.state.maxStep=7;
    assert.equal(c.r0PreviewParams().r0_method,'saved');
    c.$('#r0-method').value='robust';
    c.r0Visibility();
    assert.equal(c.$('#r0-cellpose').hidden,true);
  }
});
test('Section 6 separates model loading from timed segmentation progress',()=>{
  const c=setup([1555]);
  c.renderReferenceProgress({phase:'load',status:'Loading'},true);
  assert.equal(c.$('#r0-bar').value,undefined);
  c.renderReferenceProgress({phase:'segment',status:'Segmenting cells',pattern:'pattern3',
    wavenumber:1555,completed:4,total:10,cached:2,unit:'images',elapsed_seconds:61,remaining_seconds:93},false);
  assert.equal(c.$('#r0-bar').value,40);
  const info=c.$('#r0-detail').textContent;
  for(const expected of ['pattern3','1555','2 cached','1m 01s','1m 33s'])assert.ok(info.includes(expected));
});
