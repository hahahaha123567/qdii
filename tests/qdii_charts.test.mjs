import test from 'node:test';
import assert from 'node:assert/strict';
import {initialSelection, selectGroup, selectFund, buildChart} from '../web/qdii/charts.mjs';

const row = (date, close=1.2, premium=20) => ({date,close,premium_same_date_pct:premium,premium_previous_nav_pct:10});
const funds = [
  {code:'513500',name:'博时标普500',benchmark:'标普500',history:[row('2026-10-20'),row('2026-10-21')]},
  {code:'159655',name:'华夏标普500',benchmark:'标普500',history:[row('2026-10-20')]},
  {code:'513100',name:'国泰纳指100',benchmark:'纳斯达克100',history:[row('2026-10-20')]},
];
const options = {benchmark:'标普500',selected:new Set(['513500']),end:'2026-10-21',days:90};
test('境外参考默认勾选人民币，按区间归零并只进入收益图',()=>{
  const references = ['USD','CNY'].map(currency=>({
    code:'VOO-'+currency,benchmark:'标普500',currency,history:[
      row('2026-10-01',100),row('2026-10-19',200),
      row('2026-10-21',currency==='USD'?210:220),row('2026-10-22',999),
    ],
  }));
  const available=[...funds,...references];
  const selected=initialSelection(available);
  assert.deepEqual([...selected].sort(),['513500','VOO-CNY']);
  const both=selectFund(selected,'VOO-USD',true);
  const reload=initialSelection(available,[...both],available);
  const chart=buildChart(available,{...options,type:'return',days:7,selected:reload});
  for(const [code,value] of [['VOO-USD',5],['VOO-CNY',10]]){
    const points=chart.points.filter(point=>point.code===code);
    assert.deepEqual(points.map(point=>[point.date,Math.round(point.value)]),[
      ['2026-10-19',0],['2026-10-21',value],
    ]);
  }
  const premium=buildChart(available,{...options,type:'premium',selected:both});
  assert.deepEqual([...new Set(premium.points.map(point=>point.code))],['513500']);
});

test('选择与取消联动同一指数两张图，取消全部不影响另一个指数',()=>{
  let selected = initialSelection(funds,['513500','513100']);
  assert.deepEqual([...selected].sort(),['513100','513500']);
  selected = selectFund(selected,'159655',true);
  for(const type of ['return','premium']){
    const chart=buildChart(funds,{...options,selected,type});
    assert.deepEqual([...new Set(chart.points.map(p=>p.code))].sort(),['159655','513500']);
  }
  selected=selectGroup(selected,funds,'标普500',false);
  assert.deepEqual([...selected],['513100']);
  assert.equal(buildChart(funds,{...options,selected,type:'return'}).points.length,0);
  assert.deepEqual([...initialSelection(funds,[])],[]);
});

test('未公布的溢价断线，日期区间不会混入未来记录',()=>{
  const history=[row('2026-10-19'),row('2026-10-20',1.2,null),row('2026-10-21'),row('2026-10-22')];
  const chart=buildChart([{...funds[0],history}],{...options,type:'premium'});
  assert.deepEqual(chart.points.map(p=>p.date),['2026-10-19','2026-10-21']);
  const line=chart.svg.match(/data-series="513500" d="([^"]+)"/)[1];
  assert.equal((line.match(/M/g)||[]).length,2);
  const prior=buildChart([{...funds[0],history}],{...options,type:'premium',basis:'premium_previous_nav_pct'});
  assert.equal(prior.points.length,3);
});

test('同组13只标的均可选择并绘制',()=>{
  const many=Array.from({length:13},(_,i)=>({...funds[2],code:String(159600+i)}));
  const selected=selectGroup(new Set(),many,'纳斯达克100',true);
  assert.equal(selected.size,13);
  const chart=buildChart(many,{...options,benchmark:'纳斯达克100',selected,type:'return'});
  assert.equal(new Set(chart.points.map(p=>p.code)).size,13);
});

test('场内标的默认只勾选 159501 和 513500，重新读取保留手动选择',()=>{
  const available=[...funds,{code:'159501',benchmark:'纳斯达克100',history:[]}];
  assert.deepEqual([...initialSelection(available)].sort(),['159501','513500']);
  assert.deepEqual([...initialSelection(funds)],['513500']);
  assert.deepEqual([...initialSelection(available,['513100','removed'],available)],['513100']);
  assert.deepEqual([...initialSelection(available,[],available)],[]);
});

test('防守资产默认全选，分红再投指数按所选区间首日归零',()=>{
  const fund={code:'000198',benchmark:'防守资产',history:[
    {date:'2026-10-01',return_index:1},
    {date:'2026-10-20',return_index:1.02},
    {date:'2026-10-21',return_index:1.0302}
  ]};
  const selected=initialSelection([...funds,fund]);
  assert.ok(selected.has(fund.code));
  assert.deepEqual([...initialSelection([...funds,fund],[],funds)],['000198']);
  assert.deepEqual([...initialSelection([...funds,fund],[],[...funds,fund])],[]);
  const chart=buildChart([fund],{...options,benchmark:'防守资产',selected,type:'return',days:7});
  assert.deepEqual(chart.points.map(p=>p.startDate),['2026-10-20','2026-10-20']);
  assert.deepEqual(chart.points.map(p=>Number(p.value.toFixed(6))),[0,1]);
});

test('勾选有周末收益的货基不移动防守 ETF 的横坐标',()=>{
  const cash={code:'000198',benchmark:'防守资产',history:['2026-11-06','2026-11-07','2026-11-08','2026-11-09']
    .map(date=>({date,return_index:1}))};
  const etf={code:'511990',benchmark:'防守资产',history:['2026-11-06','2026-11-09','2026-11-10']
    .map(date=>({date,return_index:1}))};
  const chart=selected=>buildChart([cash,etf],{benchmark:'防守资产',selected:new Set(selected),
    type:'return',days:0,end:'2026-11-10'}).points.filter(p=>p.code===etf.code).map(p=>p.x);
  const [friday,monday,tuesday]=chart(['511990']);
  assert.deepEqual(chart(['000198','511990']),[friday,monday,tuesday]);
  assert.ok(Math.abs((monday-friday)/(tuesday-monday)-3)<1e-9);
});
