"""生成「回答全貌」自包含 HTML 报告页。

数据来自 trace_replay 的结构化结果，向量坐标来自随包发布的
static/vector_points.json。页面默认折叠，点步骤展开看中间结果和向量图。
"""

import json
from pathlib import Path

_STATIC = Path(__file__).resolve().parents[1] / "static" / "vector_points.json"


def load_vector_points() -> dict:
    if not _STATIC.exists():
        return {"count": 0, "pca": [0, 0], "points": []}
    return json.loads(_STATIC.read_text(encoding="utf-8"))


_REPORT_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>回答全貌 · Adaptive-RAG</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1c2230;--line:#30363d;--text:#e6edf3;--muted:#8b949e;--accent:#58a6ff;
--bm25:#58a6ff;--bge:#bc8cff;--rrf:#e3b341;--pick:#3fb950;--warn:#f0883e}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:30px 24px 70px}
.brand{display:flex;align-items:center;gap:9px;color:var(--muted);font-size:12px;margin-bottom:20px}
.brand b{color:var(--text);font-size:14px}.brand .dot{width:8px;height:8px;border-radius:50%;background:var(--accent)}
h1{font-size:24px;margin:0 0 14px}
.query{background:linear-gradient(135deg,#161b22,#1c2433);border:1px solid var(--line);border-left:3px solid var(--accent);border-radius:12px;padding:16px 20px;font-size:16px;margin-bottom:14px}
.query .lbl{display:block;color:var(--accent);font-size:11px;letter-spacing:.08em;margin-bottom:4px}
.metrics{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-bottom:24px}
.metric{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.metric b{display:block;font-size:18px;color:var(--text);line-height:1.3;word-break:break-all}
.metric span{font-size:11px;color:var(--muted)}
.section-title{font-size:13px;color:var(--muted);letter-spacing:.06em;margin:0 0 12px;text-transform:uppercase}
.flow{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:28px}
.flow-node{padding:6px 11px;border-radius:8px;background:var(--panel);border:1px solid var(--line);font-size:11px;color:var(--muted);white-space:nowrap;cursor:pointer;font-family:inherit}
.flow-node.on{color:var(--text);border-color:#3d6fb4;background:#152238}
.flow-node:hover{border-color:var(--accent);background:#1d3352;color:#fff}
.flow-arrow{color:#3d4756;font-size:11px}
.answer{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin-bottom:26px;overflow:hidden}
.answer summary,.step summary{cursor:pointer;list-style:none;padding:13px 17px;display:flex;align-items:center;gap:10px;user-select:none}
.answer summary::-webkit-details-marker,.step summary::-webkit-details-marker{display:none}
.answer summary:hover,.step summary:hover{background:var(--panel2)}
.answer summary .chev,.step summary .chev{color:var(--muted);font-size:11px;transition:transform .15s}
details[open]>.answer summary .chev,details[open]>summary .chev{transform:rotate(90deg)}
.answer summary b{color:var(--accent);font-size:13px}
.answer-body{padding:0 18px 16px;white-space:pre-wrap;word-break:break-word;font-size:13px;border-top:1px solid var(--line)}
.steps{display:grid;gap:9px}
.step{background:var(--panel);border:1px solid var(--line);border-radius:11px;overflow:hidden}
.step.kind-rerank{border-left:3px solid var(--pick)}.step.kind-retrieval{border-left:3px solid var(--bge)}
.step.kind-llm{border-left:3px solid var(--accent)}.step.kind-confirm{border-left:3px solid var(--warn)}
.step.kind-done{border-left:3px solid #3fb950}
.step summary .num{color:var(--muted);font:11px ui-monospace,Menlo,monospace;min-width:22px}
.step summary .stage{font-weight:600;font-size:13px;min-width:96px}
.step summary .detail{flex:1;color:var(--muted);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.step summary .dur{color:#6e7681;font:10px ui-monospace,Menlo,monospace}
.step-static{padding:13px 17px;display:flex;align-items:center;gap:10px}
.step-static .num{color:var(--muted);font:11px ui-monospace,Menlo,monospace;min-width:22px}
.step-static .stage{font-weight:600;font-size:13px;min-width:96px}
.step-static .detail{flex:1;color:var(--muted);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.step-static .dur{color:#6e7681;font:10px ui-monospace,Menlo,monospace}
.step.flash{outline:2px solid var(--accent);outline-offset:1px}
.step-body{padding:4px 17px 16px;border-top:1px solid var(--line)}
.group{margin-top:12px}
.group-title{font-size:11px;color:var(--accent);margin-bottom:6px;letter-spacing:.03em}
.group-text{background:var(--panel2);border-radius:7px;padding:9px 11px;font-size:12px;white-space:pre-wrap;word-break:break-word}
.group-list{margin:0;padding-left:20px;font-size:12px;color:#c9d1d9}
.group-list li{margin:3px 0}
.tbl-wrap{overflow:auto;max-height:300px;border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:11px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);position:sticky;top:0;background:var(--panel2);z-index:1}
td{max-width:420px;overflow:hidden;text-overflow:ellipsis}
.viz{margin:12px 0;border:1px solid var(--line);border-radius:9px;background:#0f141b;padding:12px}
.viz-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.viz-head b{font-size:12px}.viz-head span{font-size:10px;color:var(--muted)}
.viz canvas{width:100%;height:300px;display:block;border-radius:6px}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:8px;font-size:10px;color:var(--muted)}
.legend i{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:4px;vertical-align:-1px}
.foot{color:var(--muted);font-size:11px;margin-top:28px;line-height:1.8}
td.clickable{color:var(--accent);cursor:pointer;text-decoration:underline;text-decoration-color:#2b4a6b;text-underline-offset:2px}
td.clickable:hover{color:#79c0ff;text-decoration-color:#79c0ff}
#drawer{position:fixed;right:0;top:0;bottom:0;width:min(560px,94vw);background:var(--panel);border-left:1px solid var(--line);box-shadow:-12px 0 32px rgba(0,0,0,.35);transform:translateX(100%);transition:transform .2s;z-index:20;display:flex;flex-direction:column}
#drawer.open{transform:none}
.drawer-head{display:flex;align-items:center;gap:10px;padding:16px 18px;border-bottom:1px solid var(--line)}
.drawer-head b{font-size:14px;flex:1;word-break:break-all}
.drawer-close{background:none;border:0;color:var(--muted);font-size:22px;cursor:pointer;line-height:1}
.drawer-body{padding:16px 18px;overflow:auto}
.drawer-meta{color:var(--muted);font-size:11px;margin-bottom:12px;display:flex;flex-wrap:wrap;gap:6px 14px}
.drawer-meta span b{color:var(--text)}
.chunk-card{border:1px solid var(--line);border-radius:9px;margin-bottom:9px;overflow:hidden}
.chunk-card summary{cursor:pointer;list-style:none;padding:9px 11px;background:var(--panel2);font-size:12px;display:flex;gap:8px;align-items:center}
.chunk-card summary::-webkit-details-marker{display:none}
.chunk-card summary:hover{background:#232b3a}
.chunk-card summary .cs{flex:1}.chunk-card summary .ci{color:var(--accent);font:10px ui-monospace,Menlo,monospace}
.chunk-card pre{margin:0;padding:11px;white-space:pre-wrap;word-break:break-word;font-size:12px;line-height:1.7;border-top:1px solid var(--line)}
.chunk-content{white-space:pre-wrap;word-break:break-word;background:var(--panel2);border-radius:8px;padding:13px;font-size:12px;line-height:1.75}
.ctx{display:flex;flex-wrap:wrap;gap:8px;margin:-10px 0 22px}
.ctx span{padding:5px 10px;border-radius:7px;background:var(--panel);border:1px solid var(--line);font-size:11px;color:var(--muted)}
.ctx span b{color:var(--accent);font-family:ui-monospace,Menlo,monospace;font-weight:500}
.ctx span.note{color:#6e7681;font-style:italic}
.arch{margin-top:16px}
.arch-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}
.arch-item{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:12px 14px}
.arch-item b{display:block;font-size:12px;color:var(--text);margin-bottom:3px}
.arch-item span{font-size:11px;color:var(--muted);line-height:1.6}
.arch-tag{display:inline-block;font-size:9px;color:#6e7681;border:1px solid #3a4150;border-radius:4px;padding:1px 5px;margin-bottom:6px}
@media(max-width:760px){.metrics{grid-template-columns:repeat(2,1fr)}.step summary .detail{display:none}.arch-grid{grid-template-columns:1fr}}
</style></head><body>
<div class="wrap">
<div class="brand"><span class="dot"></span><b>Adaptive-RAG</b> · 回答全貌<span id="tid"></span></div>
<h1>这次回答，都发生了什么</h1>
<div class="query"><span class="lbl">用户问题</span><span id="q"></span></div>
<div class="metrics" id="metrics"></div>
<div class="ctx" id="ctx"></div>
<div class="section-title">执行链路</div>
<div class="flow" id="flow"></div>
<div class="section-title">回答</div>
<details class="answer" open><summary><span class="chev">▶</span><b>最终回答</b><span id="answerHint"></span></summary><div class="answer-body" id="answer">（此回答未随回放保存正文）</div></details>
<div class="section-title">逐步详情 · 点任意一步展开</div>
<div class="steps" id="steps"></div>
<div class="arch">
  <div class="section-title">项目架构说明（非本次 trace 数据，供讲解用）</div>
  <div class="arch-grid">
    <div class="arch-item"><span class="arch-tag">多轮会话</span><b>会话与持久化</b><span>每轮带 session_id，用户消息和回答落 SQLite，历史取最近 20 条；user_id 区分用户。</span></div>
    <div class="arch-item"><span class="arch-tag">上下文</span><b>滚动摘要 + 分层压缩</b><span>超预算时先截工具返回，再压老轮次，最后滑动窗口留最近 4 轮 + 滚动摘要；上下文注入意图/路由/改写/生成/校验各环节。</span></div>
    <div class="arch-item"><span class="arch-tag">检索</span><b>双路召回 + 精排</b><span>BM25 与 bge 向量各召回，RRF 融合后 cross-encoder 精排；向量存储可插拔，默认内存版，配 QDRANT_URL 切 Qdrant。</span></div>
    <div class="arch-item"><span class="arch-tag">安全</span><b>写操作人工确认</b><span>写操作先生成待确认动作，下一轮带 confirm_action_id 回来才执行，并做幂等校验。</span></div>
  </div>
</div>
<div class="foot" id="foot"></div>
</div>
<div id="drawer"><div class="drawer-head"><b id="drawerTitle"></b><button class="drawer-close" onclick="closeDrawer()" aria-label="关闭">×</button></div><div class="drawer-body" id="drawerBody"></div></div>
<script>
const DATA = __REPLAY__;
const VEC = __VECTORS__;
let ANSWER = __ANSWER__;
try{ANSWER = sessionStorage.getItem('report_answer_'+(DATA.trace_id||'')) || ANSWER;}catch(e){}
const COLOR={bm25:'#58a6ff',bge:'#bc8cff',rrf:'#e3b341',pick:'#3fb950',base:'#30363d'};
const esc=t=>String(t??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const s=DATA.summary||{};
document.getElementById('tid').textContent=' · '+esc(DATA.trace_id||'');
document.getElementById('q').textContent=esc(s.query&&s.query!=='-'?s.query:'（旧日志未记录问题）');
const metrics=[['策略',s.strategy],['意图',s.intent],['总耗时',(s.latency_ms!=='-'?s.latency_ms:'?')+' ms'],['LLM 调用',s.llm_calls],['tokens',s.tokens]];
document.getElementById('metrics').innerHTML=metrics.map(([k,v])=>`<div class="metric"><b>${esc(v&&v!=='-'?v:'—')}</b><span>${k}</span></div>`).join('');
const ctxBits=[['用户',s.user_id],['会话',s.session_id],['请求',s.request_id],['历史轮次',s.history_turns!=='-'?s.history_turns+' 轮':null]];
document.getElementById('ctx').innerHTML=ctxBits.filter(([,v])=>v&&v!=='-').map(([k,v])=>`<span>${k} <b>${esc(v)}</b></span>`).join('')+`<span class="note">${s.session_id&&s.session_id!=='-'?'本次请求来自真实会话':'旧日志未记录 session_id'}</span>`;
if(ANSWER){document.getElementById('answer').textContent=ANSWER;document.getElementById('answerHint').textContent=' · '+ANSWER.length+' 字';}
const steps=DATA.steps||[];
const flowOrder=['query','other','llm','llm','retrieval','retrieval','rerank','llm','llm','done'];
document.getElementById('flow').innerHTML=steps.map((st,i)=>
  `<button type="button" class="flow-node on" data-step="${i}" title="点开看这步详情">${i+1} ${esc(st.stage)}</button>${i<steps.length-1?'<span class="flow-arrow">›</span>':''}`).join('');
function jumpTo(i){
  const d=document.querySelector('.step[data-i="'+i+'"]');
  if(!d)return;
  if(d.tagName==='DETAILS')d.open=true;
  d.scrollIntoView({behavior:'smooth',block:'center'});
  d.classList.add('flash');setTimeout(()=>d.classList.remove('flash'),1200);
}
document.querySelectorAll('.flow-node').forEach(b=>b.onclick=()=>jumpTo(b.dataset.step));
const vecMap={},docMap={};VEC.points.forEach(p=>{vecMap[p.chunk_id]=p;(docMap[p.doc]=docMap[p.doc]||[]).push(p);});
function closeDrawer(){document.getElementById('drawer').classList.remove('open');}
function showDrawer(title,body){document.getElementById('drawerTitle').textContent=title;document.getElementById('drawerBody').innerHTML=body;document.getElementById('drawer').classList.add('open');}
function openChunk(id){
  const p=vecMap[id];if(!p){showDrawer(id,'<p class="drawer-meta">该 chunk 不在向量数据里（可能来自旧版本知识库）。</p>');return;}
  const body=`<div class="drawer-meta"><span>文档 <b>${esc(p.title||p.doc)}</b></span><span>小节 <b>${esc(p.section||'-')}</b></span><span>类目 <b>${esc(p.category||'-')}</b></span><span>字数 <b>${(p.content||'').length}</b></span></div><div class="chunk-content">${esc(p.content||'（无正文）')}</div>`;
  showDrawer('Chunk 原文 · '+id,body);
}
function openDoc(doc){
  const list=docMap[doc]||[];list.sort((a,b)=>a.idx-b.idx);
  const title=list[0]?.title||doc;
  const meta=`<div class="drawer-meta"><span>文档 <b>${esc(doc)}</b></span><span>类目 <b>${esc(list[0]?.category||'-')}</b></span><span>chunk <b>${list.length}</b></span></div>`;
  const cards=list.map(p=>`<details class="chunk-card"><summary><span class="ci">#${p.idx}</span><span class="cs">${esc(p.section||'（无小节）')}</span><span class="ci">${(p.content||'').length}字</span></summary><pre>${esc(p.content||'（无正文）')}</pre></details>`).join('');
  showDrawer(title,meta+(cards||'<p class="drawer-meta">该文档没有 chunk。</p>'));
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDrawer();});
function tableRows(g){return (g.rows||[]).map(r=>({id:String(r[0]??''),score:String(r[g.columns?.indexOf('分数')>=0?g.columns.indexOf('分数'):3]??'')}));}
function findGroup(groups,prefix){return (groups||[]).find(g=>(g.title||'').startsWith(prefix));}
function groupIds(g,colIdx){return (g?.rows||[]).map(r=>String(r[colIdx]??'')).filter(Boolean);}
function drawViz(canvas,series){
  const dpr=window.devicePixelRatio||1,w=canvas.clientWidth,h=canvas.clientHeight;
  canvas.width=w*dpr;canvas.height=h*dpr;const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);
  const all=VEC.points;const xs=all.map(p=>p.x),ys=all.map(p=>p.y);
  const xmin=Math.min(...xs),xmax=Math.max(...xs),ymin=Math.min(...ys),ymax=Math.max(...ys),pad=22;
  const sx=x=>pad+(x-xmin)/(xmax-xmin||1)*(w-2*pad),sy=y=>h-pad-(y-ymin)/(ymax-ymin||1)*(h-2*pad);
  ctx.strokeStyle='#2a313c';ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(pad,h/2);ctx.lineTo(w-pad,h/2);ctx.moveTo(w/2,pad);ctx.lineTo(w/2,h-pad);ctx.stroke();
  ctx.fillStyle=COLOR.base;ctx.globalAlpha=.5;
  for(const p of all){ctx.beginPath();ctx.arc(sx(p.x),sy(p.y),2,0,7);ctx.fill();}
  ctx.globalAlpha=1;
  const drawn=new Set();
  for(const grp of series){for(const id of grp.ids){const p=vecMap[id];if(!p||drawn.has(id))continue;drawn.add(id);
    ctx.fillStyle=grp.color;ctx.globalAlpha=.95;ctx.beginPath();ctx.arc(sx(p.x),sy(p.y),grp.r||5,0,7);ctx.fill();
    if(grp.ring){ctx.strokeStyle='#fff';ctx.lineWidth=1;ctx.stroke();}
  }}
  ctx.globalAlpha=1;
}
function vizBlock(title,series,extra){
  const id='cv'+Math.random().toString(36).slice(2,8);
  const leg=series.map(g=>`<span><i style="background:${g.color}"></i>${esc(g.label)} (${g.ids.length})</span>`).join('');
  return `<div class="viz"><div class="viz-head"><b>${esc(title)}</b><span>${extra||''}</span></div>`+
    `<canvas id="${id}" data-series='${esc(JSON.stringify(series))}'></canvas><div class="legend">${leg}</div></div>`;
}
function renderGroup(g){
  if(g.type==='text')return `<div class="group"><div class="group-title">${esc(g.title)}</div><div class="group-text">${esc(g.text||'-')}</div></div>`;
  if(g.type==='list')return `<div class="group"><div class="group-title">${esc(g.title)}</div><ul class="group-list">${(g.items||[]).map(x=>`<li>${esc(x)}</li>`).join('')}</ul></div>`;
  if(g.type==='table'){
    const cols=g.columns||[];
    const chunkIdx=cols.indexOf('Chunk'),docIdx=cols.indexOf('文档');
    return `<div class="group"><div class="group-title">${esc(g.title)}</div><div class="tbl-wrap"><table><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${(g.rows||[]).map(r=>{
      const chunk=r[chunkIdx]?String(r[chunkIdx]):'',doc=r[docIdx]?String(r[docIdx]):'';
      return `<tr>${r.map((c,j)=>{
        if(j===chunkIdx&&chunk)return `<td class="clickable" title="点开看 chunk 原文：${esc(chunk)}" onclick="openChunk('${esc(chunk)}')">${esc(c)||'-'}</td>`;
        if(j===docIdx&&doc)return `<td class="clickable" title="点开看该文档所有 chunk：${esc(doc)}" onclick="openDoc('${esc(doc)}')">${esc(c)||'-'}</td>`;
        return `<td title="${esc(c)}">${esc(c)||'-'}</td>`;
      }).join('')}</tr>`;
    }).join('')}</tbody></table></div></div>`;
  }
  return '';
}
let retrievalRound=0;
document.getElementById('steps').innerHTML=steps.map((st,i)=>{
  const groups=st.payload?.groups||[];
  let body='';
  if(st.kind==='retrieval'&&groups.length){
    retrievalRound++;
    const bm25=findGroup(groups,'BM25 召回'),bge=findGroup(groups,'bge 向量召回'),rrf=findGroup(groups,'RRF 融合后');
    const series=[{label:'BM25 召回',ids:groupIds(bm25,0),color:COLOR.bm25,r:5},
      {label:'bge 向量召回',ids:groupIds(bge,0),color:COLOR.bge,r:6},
      {label:'RRF 融合',ids:groupIds(rrf,0),color:COLOR.rrf,r:4,ring:true}];
    body+=vizBlock(`第 ${retrievalRound} 轮 · 两路召回在向量空间的位置`,series,
      `BM25 ${bm25?.rows?.length||0} · bge ${bge?.rows?.length||0} · 融合 ${rrf?.rows?.length||0}`);
  }
  if(st.kind==='rerank'&&groups.length){
    const inp=findGroup(groups,'精排输入'),out=findGroup(groups,'精排输出');
    const series=[];
    if(inp)series.push({label:'精排输入',ids:groupIds(inp,1),color:'#6e7681',r:4});
    if(out)series.push({label:'最终选中',ids:groupIds(out,1),color:COLOR.pick,r:7,ring:true});
    if(series.length)body+=vizBlock('精排：哪些 chunk 被选中',series,`输入 ${inp?.rows?.length||0} → 选中 ${out?.rows?.length||0}`);
  }
  body+=groups.map(renderGroup).join('');
  // 没有 payload 的步骤也补一句说明，让每一步都能点开、视觉统一
  if(!body){
    const fallback={
      query:['问题原文',s.query&&s.query!=='-'?s.query:'（旧日志未记录问题）'],
      other:['结果',st.detail||'通过注入与范围检查'],
      plan:['任务规划',st.detail||'-'],
      tool:['工具执行',st.detail||'-'],
      confirm:['校验结果',st.detail||'-'],
      rerank:['精排模型',st.detail||'-'],
      done:['本次回答',`策略 ${s.strategy||'-'} · 意图 ${s.intent||'-'} · 总耗时 ${s.latency_ms||'-'} ms`],
      ledger:['用量记账',`LLM 调用 ${s.llm_calls||'-'} 次 · tokens ${s.tokens||'-'}`]
    };
    const d=fallback[st.kind]||['结果',st.detail||'-'];
    body=`<div class="group"><div class="group-title">${esc(d[0])}</div><div class="group-text">${esc(d[1])}</div></div>`;
  }
  const num=String(i+1).padStart(2,'0');
  const head=`<span class="num">${num}</span><span class="stage">${esc(st.stage)}</span>`+
    `<span class="detail">${esc(st.detail)}</span><span class="dur">${esc(st.duration||'')}</span>`;
  // 没有详情的步骤不渲染成可展开卡片，避免点开空白
  if(!body)return `<div class="step kind-${esc(st.kind||'')}" data-i="${i}"><div class="step-static">${head}</div></div>`;
  return `<details class="step kind-${esc(st.kind||'')}" data-i="${i}"><summary><span class="chev">▶</span>${head}</summary>`+
    `<div class="step-body">${body}</div></details>`;
}).join('');
function paint(canvas){if(canvas.dataset.painted)return;try{drawViz(canvas,JSON.parse(canvas.dataset.series||'[]'));canvas.dataset.painted='1';}catch(e){}}
document.querySelectorAll('.step').forEach(d=>d.addEventListener('toggle',()=>{if(d.open)d.querySelectorAll('canvas').forEach(paint);}));
document.getElementById('foot').innerHTML=
  `向量图说明：灰点是全库 ${VEC.count||0} 个 chunk 的 PCA 投影（前两主成分解释方差 ${(VEC.pca?.[0]||0).toFixed(1)}% + ${(VEC.pca?.[1]||0).toFixed(1)}%），彩色圈标出本次召回/选中的 chunk；距离仅作粗略参考。`+
  (retrievalRound>1?` 本次为多跳检索，共 ${retrievalRound} 轮，每轮单独成图。`:'')+
  `<br>trace_id：${esc(DATA.trace_id||'')} · 本页由本地服务生成，数据来自该次请求的结构化日志。`;
</script></body></html>"""


def build_report_html(replay: dict, answer: str = "") -> str:
    payload = json.dumps(replay, ensure_ascii=False).replace("</", "<\\/")
    vectors = json.dumps(load_vector_points(), ensure_ascii=False).replace("</", "<\\/")
    answer_json = json.dumps(answer or "", ensure_ascii=False).replace("</", "<\\/")
    return (
        _REPORT_TEMPLATE.replace("__REPLAY__", payload)
        .replace("__VECTORS__", vectors)
        .replace("__ANSWER__", answer_json)
    )
