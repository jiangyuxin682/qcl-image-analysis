const {test}=require('node:test');
const assert=require('node:assert/strict');
const {parse,compare,axis,nearest}=require('../ui/static_processing/ftir.js');

test('HYPERION TXT and reversed rows give the same descending spectrum',()=>{
  const sample=parse('\uFEFF3997.9140619040,0.1148318276\r\n3995.9854974747,0.1147860065\r\n');
  assert.deepEqual(sample,parse('3995.9854974747 0.1147860065\n3997.9140619040 0.1148318276'));
  assert.equal(sample[0].value,0.1148318276);
});
test('bad rows and ambiguous grids are rejected',()=>{
  for(const bad of ['','1,2','0,1','1,','1,NaN','1,2,3','1,1\n1,2','1,1\n3,1\n2,1'])
    assert.throws(()=>parse(bad));
});
test('absorbance uses base ten and skips nonpositive values',()=>{
  const result=compare(parse('4,1\n3,10\n2,0\n1,1'),parse('4,10\n3,1\n2,2\n1,-1'));
  assert.deepEqual(result.points.map(p=>p.a),[1,-1,null,null]);
  assert.equal(result.invalid,2);
});
test('reference is interpolated in wavenumber without extrapolation',()=>{
  const sample=parse('5,1\n4,1\n3,1\n2,1\n1,1');
  const result=compare(sample,parse('2,4\n4,2'));
  assert.equal(result.interpolated,1);
  assert.deepEqual(result.points.map(p=>p.ref),[2,3,4]);
  assert.equal(result.points[1].a,Math.log10(3));
  assert.equal(compare(sample,parse('6,1\n7,1')).points.length,0);
});
test('cursor follows the closest plotted sample after reciprocal conversion',()=>{
  const grid=[4000,2000,1000];
  assert.deepEqual(grid.map(n=>axis(n,false)),grid);
  const xs=grid.map(n=>axis(n,true));
  assert.deepEqual(xs,[2.5,5,10]);
  assert.deepEqual([2,4,7,10,11].map(x=>nearest(xs,x)),[0,1,1,2,2]);
});

test('FTIR ranges validate bounds and preserve the spectral interval across units',()=>{
  const {range,reciprocal}=require('../ui/static_processing/ftir.js');
  assert.deepEqual(range(-1,2),[-1,2]);
  for(const pair of [[0,1],[2,1],[1,1],[NaN,2],[1,Infinity]])
    assert.throws(()=>range(...pair,true));
  assert.deepEqual(reciprocal([1000,4000]),[2.5,10]);
  assert.deepEqual(reciprocal([2.5,10]),[1000,4000]);
});
test('CSV retains undefined absorbance as blank and exports both X units',()=>{
  const {absorbanceCSV}=require('../ui/static_processing/ftir.js');
  const {points}=compare(parse('2000,1\n1000,0'),parse('2000,10\n1000,10'));
  assert.deepEqual(absorbanceCSV(points).trim().split('\r\n'),[
    'wavenumber_cm-1,wavelength_um,absorbance','2000,5,1','1000,10,'
  ]);
});
