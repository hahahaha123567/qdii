export const palette=['#28645b','#bc6546','#4b77a5','#9a689e','#9b8735','#d089aa','#5e884a','#b64c5b','#557c83','#7861ac','#7b6b54','#386a9a','#977247'];
export const defensiveGroup='防守资产';
export const escapeHtml = value => String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const format = (value,n=2) => value==null?'—':Number(value).toLocaleString('zh-CN',{minimumFractionDigits:n,maximumFractionDigits:n});
const defaultEtfCodes=new Set(['159501','513500']);
export function initialSelection(funds,saved,previousFunds){
  const codes=new Set(funds.map(f=>f.code));
  const defaultReferenceOrDefensive=f=>f.benchmark===defensiveGroup||f.currency==='CNY';
  if(Array.isArray(saved)){
    const selected=new Set(saved.filter(code=>codes.has(code)));
    if(previousFunds){
      const previousCodes=new Set(previousFunds.map(f=>f.code));
      for(const fund of funds.filter(f=>defaultReferenceOrDefensive(f)&&!previousCodes.has(f.code)))selected.add(fund.code);
    }
    return selected;
  }
  return new Set(funds.filter(f=>defaultEtfCodes.has(f.code)||defaultReferenceOrDefensive(f)).map(f=>f.code));
}
export function selectFund(selected,code,on){
  const next=new Set(selected);on?next.add(code):next.delete(code);return next;
}
export function selectGroup(selected,funds,benchmark,on){
  const next=new Set(selected);
  funds.filter(f=>f.benchmark===benchmark).forEach(f=>on?next.add(f.code):next.delete(f.code));
  return next;
}
export function fundColor(funds,fund){
  if(fund.currency)return fund.currency==='CNY'?'#172b43':'#6a536c';
  const group=funds.filter(f=>f.benchmark===fund.benchmark&&!f.currency).sort((a,b)=>a.code.localeCompare(b.code));
  return palette[group.findIndex(f=>f.code===fund.code)%palette.length];
}
const finite = value => typeof value==='number'&&Number.isFinite(value);
const adjustedClose = row => row.close*(row.return_price_factor??1);
const rangeStart = (end,days) => days&&end?new Date(Date.parse(end)-days*86400000).toISOString().slice(0,10):'';
export function buildChart(funds,{benchmark,selected,type,days=90,end='',basis='premium_same_date_pct',width=680,height=300}){
  const start=rangeStart(end,days);
  const series=funds.filter(f=>f.benchmark===benchmark&&selected.has(f.code)&&(type==='return'||!f.currency)).map(f=>({
    fund:f,color:fundColor(funds,f),rows:f.history.filter(r=>(!start||r.date>=start)&&(!end||r.date<=end))
  }));
  if(type==='return')for(const s of series){
    const price=benchmark===defensiveGroup?row=>row.return_index:adjustedClose;
    const validPrice=row=>finite(price(row))&&price(row)>0;
    const first=s.rows.find(validPrice);
    if(!first){s.rows=[];continue;}
    const base=price(first);
    s.startDate=first.date;
    s.rows=s.rows.map(row=>({...row,return_pct:validPrice(row)?(price(row)/base-1)*100:null}));
  }
  const chartValue=row=>type==='return'?row.return_pct:row[basis];
  const valid=row=>finite(chartValue(row));
  const values=series.flatMap(s=>s.rows.filter(valid).map(chartValue));
  const points=[];
  if(!values.length)return {points,svg:`<text x="${width/2}" y="${height/2}" text-anchor="middle" fill="#85908b" font-size="13">${series.length?'所选区间暂无可绘制的数据':'选择标的以查看走势'}</text>`};
  const L=58,R=16,T=18,B=32,plotW=width-L-R,plotH=height-T-B;
  let min=0,max=0;
  for(const v of values){min=Math.min(min,v);max=Math.max(max,v);}
  const pad=(max-min)*.09||.05;min-=pad;max+=pad;
  const dates=[...new Set(series.flatMap(s=>s.rows.map(r=>r.date)))].sort();
  const indices=new Map(dates.map((day,i)=>[day,i]));
  const step=plotW/dates.length;
  let x=day=>L+(indices.get(day)+.5)*step;
  let tickDates=dates;
  if(benchmark===defensiveGroup&&type==='return'){
    const group=funds.filter(f=>f.benchmark===benchmark);
    const first=group.map(f=>f.history[0]?.date).filter(Boolean).sort()[0];
    const last=group.map(f=>f.history.at(-1)?.date).filter(Boolean).sort().at(-1);
    const left=Date.parse(start||first),right=Date.parse(end||last);
    const span=right-left;
    const tickCount=Math.min(width<450?3:4,span/86400000+1);
    x=day=>span?L+16+(plotW-32)*(Date.parse(day)-left)/span:L+plotW/2;
    tickDates=Array.from({length:tickCount},(_,i)=>
      new Date(left+Math.round(span/86400000*i/(tickCount-1||1))*86400000).toISOString().slice(0,10));
  }
  const y=value=>T+(max-value)/(max-min)*plotH;
  let svg='';
  for(let i=0;i<=4;i++){
    const value=min+(max-min)*i/4,yy=y(value);
    svg+=`<path d="M${L} ${yy}H${width-R}" stroke="#e8ece5"/><text x="${L-10}" y="${yy+4}" text-anchor="end" fill="#85908b" font-size="11">${format(value)}%</text>`;
  }
  svg+=`<path d="M${L} ${y(0)}H${width-R}" stroke="#b4beb1" stroke-dasharray="3 4"/>`;
  const ticks=Math.min(width<450?3:4,tickDates.length);
  for(let i=0;i<ticks;i++){
    const day=tickDates[Math.round(i*(tickDates.length-1)/(ticks-1||1))];
    svg+=`<text x="${x(day)}" y="${height-8}" text-anchor="middle" fill="#85908b" font-size="10">${day}</text>`;
  }
  for(const s of series){
    let line='',drawing=false;
    for(const row of s.rows){
      if(!valid(row)){drawing=false;continue;}
      const value=chartValue(row),xx=x(row.date),yy=y(value);
      line+=`${drawing?'L':'M'}${xx.toFixed(2)} ${yy.toFixed(2)} `;drawing=true;
      points.push({x:xx,y:yy,date:row.date,value,code:s.fund.code,name:s.fund.name,startDate:s.startDate,currency:s.fund.currency});
    }
    const dash=s.fund.currency?' stroke-dasharray="6 3"':'';
    svg+=`<path data-series="${s.fund.code}" d="${line}" fill="none" stroke="${s.color}" stroke-width="1.7" stroke-linejoin="round"${dash}/>`;
    const own=points.filter(p=>p.code===s.fund.code);
    if(own.length===1)svg+=`<circle cx="${own[0].x}" cy="${own[0].y}" r="2.5" fill="${s.color}"/>`;
  }
  return {points,svg};
}
