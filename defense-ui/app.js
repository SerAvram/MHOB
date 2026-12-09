'use strict';
const $ = id => document.getElementById(id);
const data = RC2_DATA;
const palette = ['#38d9c7','#ffa669','#8da7ff','#f98dad','#cfac70','#74c3ec','#d7b2ee','#b7d57b','#edbf62','#96c7b7','#fab4c4','#a7b1c4'];
const algOrder = ['B','M0','DABC'];
let current = data.scenarios['grid-n4-high-r000'] || data.scenarios[Object.keys(data.scenarios)[0]];
let selectedAlg = 'M0';
let time = 0, maxTime = 1, playing=false, lastFrame=0, nodePositions={}, visibleRobotNodes=[], mapScale=1;
let filtered = data.paired;
function fmt(n,d=2){return Number(n).toLocaleString('uk-UA',{maximumFractionDigits:d});}
function escapeHTML(s){return String(s).replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));}
function cmp(a,b){if(a.jt!==b.jt)return a.jt<b.jt ? -1:1;if(a.jl!==b.jl)return a.jl<b.jl?-1:1;return 0;}
function setFilters(){
 let f=$('family').value,n=$('fleet').value,l=$('load').value;
 filtered=data.paired.filter(r=>(f==='all'||r.t===f)&&(n==='all'||r.n===Number(n))&&(l==='all'||r.load===l));
 let previous=$('scenario').value || current.id;
 $('scenario').innerHTML=filtered.map(r=>`<option value="${escapeHTML(r.id)}">${escapeHTML(r.id)}</option>`).join('');
 if(filtered.some(r=>r.id===previous))$('scenario').value=previous;
 else $('scenario').selectedIndex=0;
 if(filtered.length)loadScenario($('scenario').value);
 renderOutcomes();
}
function renderOutcomes(){
 let fleet=[4,8,12], html='';
 for(let n of fleet){
 const rows=filtered.filter(r=>r.n===n);let m=0,d=0,t=0;
 for(let r of rows){let rel=cmp({jt:r.m,jl:data.scenarios[r.id].alg.M0.jl},{jt:r.d,jl:data.scenarios[r.id].alg.DABC.jl});if(rel<0)m++;else if(rel>0)d++;else t++;}
 const total=rows.length||1;
 html+=`<div class="fleet"><b>${n} AMR</b><div class="stack" title="MHBO-W: ${m}; D-ABC: ${d}; нічиї: ${t}"><i style="width:${100*m/total}%;background:#39d3c7"></i><i style="width:${100*d/total}%;background:#f3a86a"></i><i style="width:${100*t/total}%;background:#6f829b"></i></div><span class="small">${m} / ${d} / ${t}</span></div>`;
 }
 let m=0,d=0,t=0; for(let r of filtered){let rel=cmp(data.scenarios[r.id].alg.M0,data.scenarios[r.id].alg.DABC);rel<0?m++:rel>0?d++:t++;}
 $('outcome-chart').innerHTML=html+`<div class="small">Вибрано <b>${filtered.length}</b> сценаріїв; MHBO-W / D-ABC / нічиї = <b>${m} / ${d} / ${t}</b></div>`;
}
function loadScenario(id){
 current=data.scenarios[id]||current;
 selectedAlg=$('algorithm').value;
 playing=false;$('play').textContent='▶ Відтворити';
 const all=current.alg[selectedAlg].ops.flatMap(r=>r[1]);
 maxTime=Math.max(1,...all.map(o=>typeof o[2]==='number'?o[2]:0))*current.quantum;
 time=0; $('time-slider').max=maxTime; $('time-slider').value=0;
 $('scen-title').textContent=current.id;
 $('scene-badge').textContent=current.n+' AMR · '+current.t.replace('_','-');
 $('scene-observed').textContent=`Фактична потенційна конкуренція: ${current.observed}; peak=${current.peak}`;
 let alg=current.alg;
 let vals={
  'Статус':['VALID','VALID','VALID'],
  'Jₜ, с':[alg.B.jt,alg.M0.jt,alg.DABC.jt],
  'Jₗ, м':[alg.B.jl,alg.M0.jl,alg.DABC.jl],
  'Час оптимізації, с':[alg.B.wall,alg.M0.wall,alg.DABC.wall],
  'EVAL':[alg.B.evals,alg.M0.evals,alg.DABC.evals]
 };
 let best=Math.min(alg.B.jt,alg.M0.jt,alg.DABC.jt);
 $('metrics-table').innerHTML=Object.entries(vals).map(([key,vs])=>`<tr><td>${escapeHTML(key)}</td>${vs.map(v=>`<td class="${key==='Jₜ, с' && v===best?'best':''}"><b>${typeof v==='number'?fmt(v,3):v}</b></td>`).join('')}</tr>`).join('');
 renderMapBase();renderTimeline();renderTime();
}
function initMapPoint(v, view){return [view.pad+(v[1]-view.minX)*view.scale,view.pad+(view.maxY-v[2])*view.scale];}
function svg(tag,attrs={}){const e=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));return e;}
function renderMapBase(){
 const map=$('warehouse-map');map.replaceChildren();
 const xs=current.nodes.map(x=>x[1]),ys=current.nodes.map(x=>x[2]);
 const minX=Math.min(...xs),minY=Math.min(...ys),maxX=Math.max(...xs),maxY=Math.max(...ys);
 const width=720,height=375,pad=42;
 const scale=Math.min((width-2*pad)/Math.max(1,maxX-minX),(height-2*pad)/Math.max(1,maxY-minY));
 let view={pad,minX,maxY,scale};map.setAttribute('viewBox',`0 0 ${width} ${height}`);
 nodePositions=Object.fromEntries(current.nodes.map(v=>[v[0],initMapPoint(v,view)]));
 let distinct=new Set();
 for(let e of current.edges){let key=e.slice().sort().join('|');if(distinct.has(key))continue;distinct.add(key);let a=nodePositions[e[0]],b=nodePositions[e[1]];if(a&&b)map.appendChild(svg('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],stroke:'#39516c','stroke-width':2}));}
 const bgRoutes=svg('g',{opacity:.35});
 const ops=current.alg[selectedAlg].ops;
 ops.forEach(([rid,operations],i)=>{
 let color=palette[i%palette.length];
 for(let op of operations) if(op[0]==='move'){
  let parts=op[4].split('>'),a=nodePositions[parts[0]],b=nodePositions[parts[1]];
  if(a&&b)bgRoutes.appendChild(svg('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],stroke:color,'stroke-width':4,'stroke-linecap':'round'}));
 }
 });map.appendChild(bgRoutes);
 current.nodes.forEach(v=>{
  let a=nodePositions[v[0]];let type=v[0][0];let fill=type==='S'?'#245f60':type==='D'?'#754c41':type==='P'?'#39556f':'#263f5c';
  map.appendChild(svg('circle',{cx:a[0],cy:a[1],r:type==='C'?3:6,fill,stroke:type==='C'?'#597491':'#79a9aa','stroke-width':1}));
  if(type!=='C'){
    let txt=svg('text',{x:a[0]+8,y:a[1]-8,fill:'#abc9dd','font-size':11});txt.textContent=v[0];map.appendChild(txt);
  }
 });
 const layer=svg('g',{id:'robot-layer'});map.appendChild(layer);
 let initial=Object.fromEntries(current.starts);
 visibleRobotNodes=current.alg[selectedAlg].ops.map(([rid],i)=>{
  const pos=nodePositions[initial[rid]]||[pad,pad];
  const g=svg('g');let ring=svg('circle',{cx:pos[0],cy:pos[1],r:11,fill:palette[i%palette.length],stroke:'#f7f7fc','stroke-width':1.5});
  const label=svg('text',{x:pos[0],y:pos[1]+3,'text-anchor':'middle','font-size':9,'font-weight':700,fill:'#09111c'});label.textContent=rid.slice(-2);g.append(ring,label);layer.append(g);return {rid,ring,label};
 });
}
function getPos(rid,t){
 const entries=current.alg[selectedAlg].ops;let ops=(entries.find(r=>r[0]===rid)||[null,[]])[1];
 const start=Object.fromEntries(current.starts)[rid];let vertex=start;
 const tick=t/current.quantum;
 for(let op of ops){
  let [kind,lo,hi,v,edge]=op;
  if(tick<lo)break;
  if(kind==='move'){
    let [a,b]=edge.split('>');if(tick<(hi??1e99)){let from=nodePositions[a],to=nodePositions[b];if(!from||!to)break;let u=Math.max(0,Math.min(1,(tick-lo)/Math.max(.001,hi-lo)));return [from[0]+(to[0]-from[0])*u,from[1]+(to[1]-from[1])*u];}vertex=b;
  } else if(v){vertex=v;}
 }
 return nodePositions[vertex]||nodePositions[start]||[40,40];
}
function renderTime(){
 $('time-label').textContent=`${fmt(time,1)} / ${fmt(maxTime,0)} с`;
 $('time-slider').value=Math.min(time,maxTime);
 for(let ro of visibleRobotNodes){let p=getPos(ro.rid,time);ro.ring.setAttribute('cx',p[0]);ro.ring.setAttribute('cy',p[1]);ro.label.setAttribute('x',p[0]);ro.label.setAttribute('y',p[1]+3);}
 document.querySelectorAll('.vline').forEach(el=>el.style.left=(100*time/maxTime)+'%');
}
function renderTimeline(){
 const rows=current.alg[selectedAlg].ops;
 $('active-robots').textContent='Роботів у плані: '+rows.length;
 let html='';
 for(let [rid,ops] of rows){html+=`<div class="timeline-row"><span class="r-label">${escapeHTML(rid)}</span><div class="track">`;
  for(let op of ops){let [kind,lo,hi,v,edge]=op; if(typeof hi!=='number'||hi===lo)continue;
    let left=100*(lo*current.quantum/maxTime),width=100*((hi-lo)*current.quantum/maxTime);
    html+=`<i class="op ${escapeHTML(kind)}" style="left:${left}%;width:${width}%" title="${escapeHTML(kind)} · ${fmt(lo*current.quantum)}–${fmt(hi*current.quantum)} с · ${escapeHTML(edge||v)}"></i>`;
  }html+='<i class="vline" style="left:0%"></i></div></div>';
 }
 $('timeline').innerHTML=html;
}
function animationFrame(now){if(playing){if(lastFrame) time+=(now-lastFrame)/1000*Number($('speed').value);if(time>=maxTime){time=maxTime;playing=false;$('play').textContent='▶ Відтворити';}renderTime();}lastFrame=now;requestAnimationFrame(animationFrame);}
$('play').addEventListener('click',()=>{if(time>=maxTime)time=0;playing=!playing;$('play').textContent=playing?'❚❚ Пауза':'▶ Відтворити';lastFrame=0;renderTime();});
$('time-slider').addEventListener('input',e=>{time=Number(e.target.value);playing=false;$('play').textContent='▶ Відтворити';renderTime();});
$('algorithm').addEventListener('change',()=>loadScenario($('scenario').value));
for(let id of ['family','fleet','load'])$(id).addEventListener('change',setFilters);
$('scenario').addEventListener('change',()=>loadScenario($('scenario').value));
$('manifest').textContent=data.manifest;
$('digest').textContent=data.frozenSha;
setFilters(); $('scenario').value=current.id;loadScenario(current.id);requestAnimationFrame(animationFrame);
