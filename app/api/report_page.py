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
<title>回答全貌 · Adaptive RAG</title>
<style>
:root{--bg:#f8f8f9;--surface:#ffffff;--subtle:#f4f4f5;--border:rgba(24,24,27,.09);--soft:rgba(24,24,27,.06);--text:#18181b;--muted:#6b7280;--accent:#0f766e;--accent-soft:#f0fdfa;--primary:#18181b;--primary-text:#ffffff;--shadow:0 1px 2px rgba(0,0,0,.03);--canvas-bg:#fcfcfd;--axis:rgba(24,24,27,.08);--base-dot:rgba(24,24,27,.14);
--bm25:#2563eb;--bge:#7c3aed;--rrf:#d97706;--pick:#059669;--warn:#d97706}
:root[data-theme="dark"]{color-scheme:dark;--bg:#111113;--surface:#18181b;--subtle:#232327;--border:rgba(255,255,255,.1);--soft:rgba(255,255,255,.06);--text:#f4f4f5;--muted:#9ca3af;--accent:#5eead4;--accent-soft:rgba(45,212,191,.12);--primary:#f4f4f5;--primary-text:#18181b;--shadow:0 1px 2px rgba(0,0,0,.25);--canvas-bg:#141417;--axis:rgba(255,255,255,.08);--base-dot:rgba(255,255,255,.15);
--bm25:#60a5fa;--bge:#c084fc;--rrf:#fbbf24;--pick:#34d399;--warn:#fbbf24}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.65 Inter,ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
button{font:inherit}
.topbar{height:54px;background:var(--surface);border-bottom:1px solid var(--soft);position:sticky;top:0;z-index:10}
.topbar-in{max-width:940px;height:100%;margin:0 auto;padding:0 24px;display:flex;align-items:center;gap:10px}
.brand-dot{width:22px;height:22px;border-radius:6px;background:var(--primary);color:var(--primary-text);display:inline-flex;align-items:center;justify-content:center;font-size:11px;font-weight:700}
.topbar b{font-size:13.5px;font-weight:600;letter-spacing:-.01em}
.topbar .sep{color:var(--muted);opacity:.45}
.topbar .sub{color:var(--muted);font-size:13px}
.tid-pill{max-width:210px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:2px 8px;border-radius:999px;background:var(--subtle);color:var(--muted);font:10.5px ui-monospace,SFMono-Regular,Menlo,monospace}
.topbar-right{margin-left:auto;display:flex;align-items:center;gap:7px}
.btn{height:29px;padding:0 11px;border-radius:7px;border:1px solid var(--border);background:var(--surface);color:var(--text);font-size:12px;font-weight:500;cursor:pointer;display:inline-flex;align-items:center;gap:5px;transition:background .12s}
.btn:hover{background:var(--subtle)}
.wrap{max-width:940px;margin:0 auto;padding:26px 24px 60px}
.query{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:16px 20px;font-size:16px;font-weight:550;line-height:1.5;margin-bottom:14px;box-shadow:var(--shadow)}
.query .lbl{display:block;color:var(--muted);font-size:11px;font-weight:500;margin-bottom:4px}
.metrics{display:grid;grid-template-columns:repeat(5,1fr);background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow:hidden;margin-bottom:12px;box-shadow:var(--shadow)}
.metric{padding:12px 16px;border-right:1px solid var(--soft)}
.metric:last-child{border-right:0}
.metric span{display:block;font-size:11px;color:var(--muted);margin-bottom:2px}
.metric b{display:block;font-size:15px;font-weight:600;color:var(--text);line-height:1.35;word-break:break-word;font-variant-numeric:tabular-nums}
.ctx{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:22px}
.ctx span{padding:2px 9px;border-radius:999px;background:var(--surface);border:1px solid var(--soft);font-size:11px;color:var(--muted)}
.ctx span b{color:var(--text);font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-weight:500}
.section-title{font-size:11.5px;font-weight:600;color:var(--muted);margin:24px 0 9px}
.flow{display:flex;flex-wrap:wrap;gap:5px;align-items:center}
.flow-node{padding:4px 9px;border-radius:7px;background:var(--surface);border:1px solid var(--border);font-size:12px;color:var(--text);white-space:nowrap;cursor:pointer;transition:border-color .12s,background .12s,color .12s}
.flow-node:hover{border-color:var(--accent);background:var(--accent-soft);color:var(--accent)}
.flow-arrow{color:var(--muted);opacity:.4;font-size:11px}
.answer,.step{background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow:hidden;box-shadow:var(--shadow)}
.answer summary,.step summary{cursor:pointer;list-style:none;padding:12px 16px;display:flex;align-items:center;gap:10px;user-select:none;transition:background .12s}
.answer summary::-webkit-details-marker,.step summary::-webkit-details-marker{display:none}
.answer summary:hover,.step summary:hover{background:var(--subtle)}
.chev{color:var(--muted);font-size:10px;transition:transform .15s;display:inline-block;width:12px;text-align:center}
details[open]>summary .chev{transform:rotate(90deg)}
.answer summary b{font-size:13px;font-weight:600;color:var(--text)}
.answer summary span#answerHint{color:var(--muted);font-size:12px}
.answer-body{padding:14px 18px 18px;white-space:pre-wrap;word-break:break-word;font-size:13.5px;line-height:1.75;border-top:1px solid var(--soft)}
.steps{display:grid;gap:7px}
.stage-dot{width:7px;height:7px;border-radius:50%;background:var(--muted);opacity:.5;flex:0 0 auto}
.kind-rerank .stage-dot{background:var(--pick);opacity:1}
.kind-retrieval .stage-dot{background:var(--bge);opacity:1}
.kind-llm .stage-dot{background:var(--bm25);opacity:1}
.kind-confirm .stage-dot{background:var(--warn);opacity:1}
.kind-done .stage-dot,.kind-query .stage-dot{background:var(--accent);opacity:1}
.num{color:var(--muted);font:11px ui-monospace,SFMono-Regular,Menlo,monospace;min-width:20px}
.stage{font-weight:600;font-size:13px;min-width:90px}
.detail{flex:1;color:var(--muted);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dur{color:var(--muted);font:11px ui-monospace,SFMono-Regular,Menlo,monospace}
.step.flash{outline:2px solid var(--accent);outline-offset:1px}
.step-body{padding:4px 16px 16px;border-top:1px solid var(--soft)}
.group{margin-top:14px}
.group-title{font-size:11.5px;font-weight:600;color:var(--text);margin-bottom:6px}
.group-text{background:var(--subtle);border-radius:8px;padding:10px 12px;font-size:12.5px;line-height:1.65;white-space:pre-wrap;word-break:break-word}
.group-list{margin:0;padding-left:20px;font-size:12.5px;line-height:1.7}
.group-list li{margin:2px 0}
.tbl-wrap{overflow:auto;max-height:280px;border:1px solid var(--border);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:12px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--soft);white-space:nowrap}
th{color:var(--muted);font-weight:600;position:sticky;top:0;background:var(--subtle);z-index:1;border-bottom:1px solid var(--border)}
td{max-width:400px;overflow:hidden;text-overflow:ellipsis}
tbody tr:last-child td{border-bottom:0}
td.clickable{color:var(--accent);cursor:pointer;text-decoration:underline;text-decoration-color:rgba(15,118,110,.3);text-underline-offset:2px}
td.clickable:hover{text-decoration-color:var(--accent)}
.viz{position:relative;margin:12px 0 4px;border:1px solid var(--border);border-radius:11px;background:var(--canvas-bg);padding:14px 16px 12px}
.viz-head{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:10px;gap:8px}
.viz-head b{font-size:12.5px;font-weight:600;letter-spacing:-.01em}
.viz-head span{font-size:11px;color:var(--muted)}
.viz canvas{width:100%;height:300px;display:block;border-radius:7px;cursor:default}
.viz canvas.pointer{cursor:pointer}
.legend{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;padding-top:10px;border-top:1px solid var(--soft)}
.legend-btn{display:inline-flex;align-items:center;gap:6px;padding:3px 9px;border-radius:999px;border:1px solid var(--border);background:var(--surface);color:var(--text);font-size:11px;cursor:pointer;transition:opacity .12s,border-color .12s}
.legend-btn:hover{border-color:var(--muted)}
.legend-btn.off{opacity:.4}
.legend-btn i{width:8px;height:8px;border-radius:50%;display:inline-block}
.legend-btn i.ring{background:transparent!important;border:2px solid var(--rrf);width:9px;height:9px}
.legend-btn i.pick-ring{background:var(--pick);box-shadow:0 0 0 2px var(--surface),0 0 0 3.5px var(--pick);width:7px;height:7px;margin:0 1px}
.viz-tip{position:fixed;z-index:50;pointer-events:none;max-width:280px;padding:8px 11px;border-radius:9px;border:1px solid var(--border);background:var(--surface);box-shadow:0 8px 24px rgba(0,0,0,.12);font-size:11.5px;line-height:1.45;color:var(--text)}
.viz-tip b{display:block;font-weight:600;margin-bottom:2px}
.viz-tip span{display:block;color:var(--muted);font-size:11px}
.empty-trace{padding:22px;text-align:center;color:var(--muted);background:var(--surface);border:1px dashed var(--border);border-radius:12px;font-size:13px}
.foot{color:var(--muted);font-size:11px;margin-top:24px;line-height:1.7}
#drawer{position:fixed;right:0;top:0;bottom:0;width:min(520px,94vw);background:var(--surface);border-left:1px solid var(--border);box-shadow:-12px 0 32px rgba(0,0,0,.12);transform:translateX(100%);transition:transform .18s ease;z-index:30;display:flex;flex-direction:column}
#drawer.open{transform:none}
.drawer-head{height:54px;min-height:54px;display:flex;align-items:center;gap:10px;padding:0 18px;border-bottom:1px solid var(--border)}
.drawer-head b{font-size:13px;font-weight:600;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.drawer-close{width:28px;height:28px;border-radius:7px;background:none;border:0;color:var(--muted);font-size:19px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center}
.drawer-close:hover{background:var(--subtle);color:var(--text)}
.drawer-body{padding:16px 18px;overflow:auto}
.drawer-meta{color:var(--muted);font-size:11px;margin-bottom:12px;display:flex;flex-wrap:wrap;gap:6px 12px}
.drawer-meta span b{color:var(--text);font-weight:600}
.chunk-card{border:1px solid var(--border);border-radius:9px;margin-bottom:8px;overflow:hidden}
.chunk-card summary{cursor:pointer;list-style:none;padding:9px 12px;background:var(--subtle);font-size:12px;display:flex;gap:8px;align-items:center}
.chunk-card summary::-webkit-details-marker{display:none}
.chunk-card summary .cs{flex:1;font-weight:500}.chunk-card summary .ci{color:var(--accent);font:11px ui-monospace,SFMono-Regular,Menlo,monospace}
.chunk-card pre{margin:0;padding:12px;white-space:pre-wrap;word-break:break-word;font-size:12px;line-height:1.7;border-top:1px solid var(--soft);background:var(--surface)}
.chunk-content{white-space:pre-wrap;word-break:break-word;background:var(--subtle);border-radius:8px;padding:14px;font-size:12.5px;line-height:1.75}
@media(max-width:760px){.metrics{grid-template-columns:repeat(2,1fr)}.metric{border-bottom:1px solid var(--soft)}.detail{display:none}.wrap{padding:18px 14px 48px}.tid-pill{display:none}}
</style></head><body>
<header class="topbar"><div class="topbar-in">
  <span class="brand-dot">A</span><b>Adaptive RAG</b><span class="sep">/</span><span class="sub">回答全貌</span>
  <span class="tid-pill" id="tid"></span>
  <div class="topbar-right">
    <button class="btn" id="fsBtn" onclick="toggleFs()">全屏</button>
    <button class="btn" id="themeBtn" onclick="toggleTheme()">深色</button>
    <a class="btn" href="/api/v1/admin/panel" style="text-decoration:none">知识库</a>
  </div>
</div></header>
<main class="wrap">
  <div class="query"><span class="lbl">用户问题</span><span id="q"></span></div>
  <div class="metrics" id="metrics"></div>
  <div class="ctx" id="ctx"></div>
  <div id="flowWrap"><div class="section-title">执行链路</div><div class="flow" id="flow"></div></div>
  <div class="section-title">最终回答</div>
  <details class="answer" open><summary><span class="chev">▸</span><b>回答正文</b><span id="answerHint"></span></summary><div class="answer-body" id="answer">（此回答未随回放保存正文）</div></details>
  <div class="section-title">逐步详情</div>
  <div class="steps" id="steps"></div>
  <div class="foot" id="foot"></div>
</main>
<div id="vizTip" class="viz-tip" hidden></div>
<div id="drawer"><div class="drawer-head"><b id="drawerTitle"></b><button class="drawer-close" onclick="closeDrawer()" aria-label="关闭">×</button></div><div class="drawer-body" id="drawerBody"></div></div>
<script>
const DATA = __REPLAY__;
const VEC = __VECTORS__;
let ANSWER = __ANSWER__;
try{ANSWER = sessionStorage.getItem('report_answer_'+(DATA.trace_id||'')) || ANSWER;}catch(e){}
function cssVar(name,fallback){return getComputedStyle(document.documentElement).getPropertyValue(name).trim()||fallback;}
function paintAllOpen(){document.querySelectorAll('.step[open] canvas').forEach(c=>drawViz(c));}
function applyTheme(t){document.documentElement.dataset.theme=t;try{localStorage.setItem('adaptive-rag-theme',t);}catch(e){}document.getElementById('themeBtn').textContent=t==='dark'?'浅色':'深色';paintAllOpen();}
function toggleTheme(){applyTheme(document.documentElement.dataset.theme==='dark'?'light':'dark');}
function toggleFs(){if(document.fullscreenElement){document.exitFullscreen?.().catch(()=>{});}else{document.documentElement.requestFullscreen?.().catch(()=>{});}}
document.addEventListener('fullscreenchange',()=>{const b=document.getElementById('fsBtn');if(b)b.textContent=document.fullscreenElement?'退出全屏':'全屏';});
applyTheme((()=>{try{return localStorage.getItem('adaptive-rag-theme')==='dark'?'dark':'light';}catch(e){return 'light';}})());
if(window.self!==window.top){const tb=document.querySelector('.topbar');if(tb)tb.hidden=true;}
const esc=t=>String(t??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const s=DATA.summary||{};
document.getElementById('tid').textContent=DATA.trace_id||'';
document.getElementById('tid').title=DATA.trace_id||'';
document.getElementById('q').textContent=s.query&&s.query!=='-'?s.query:'（未记录该次请求的问题原文）';
const metrics=[['策略',s.strategy],['意图',s.intent],['总耗时',s.latency_ms&&s.latency_ms!=='-'?s.latency_ms+' ms':'—'],['LLM 调用',s.llm_calls],['tokens',s.tokens]];
document.getElementById('metrics').innerHTML=metrics.map(([k,v])=>`<div class="metric"><span>${k}</span><b>${esc(v&&v!=='-'?v:'—')}</b></div>`).join('');
const ctxBits=[['用户',s.user_id],['会话',s.session_id],['请求',s.request_id],['历史轮次',s.history_turns&&s.history_turns!=='-'?s.history_turns+' 轮':null]];
document.getElementById('ctx').innerHTML=ctxBits.filter(([,v])=>v&&v!=='-').map(([k,v])=>`<span>${k} <b>${esc(v)}</b></span>`).join('');
if(ANSWER){document.getElementById('answer').textContent=ANSWER;document.getElementById('answerHint').textContent=' · '+ANSWER.length+' 字';}
const steps=DATA.steps||[];
if(!steps.length){
  document.getElementById('flowWrap').hidden=true;
  document.getElementById('steps').innerHTML='<div class="empty-trace">未找到该次请求的 Trace 日志事件。若服务刚重启或日志被清理，请重新发起提问后再查看。</div>';
}else{
  document.getElementById('flow').innerHTML=steps.map((st,i)=>
    `<button type="button" class="flow-node" data-step="${i}">${i+1} · ${esc(st.stage)}</button>${i<steps.length-1?'<span class="flow-arrow">›</span>':''}`).join('');
  document.querySelectorAll('.flow-node').forEach(b=>b.onclick=()=>jumpTo(b.dataset.step));
}
function jumpTo(i){
  const d=document.querySelector('.step[data-i="'+i+'"]');if(!d)return;
  if(d.tagName==='DETAILS')d.open=true;
  d.scrollIntoView({behavior:'smooth',block:'center'});
  d.classList.add('flash');setTimeout(()=>d.classList.remove('flash'),1200);
}
const vecMap={},docMap={};(VEC.points||[]).forEach(p=>{vecMap[p.chunk_id]=p;(docMap[p.doc]=docMap[p.doc]||[]).push(p);});
function closeDrawer(){document.getElementById('drawer').classList.remove('open');}
function showDrawer(title,body){document.getElementById('drawerTitle').textContent=title;document.getElementById('drawerBody').innerHTML=body;document.getElementById('drawer').classList.add('open');}
function openChunk(id){
  const p=vecMap[id];if(!p){showDrawer(id,'<p class="drawer-meta">该 chunk 不在当前向量投影数据中。</p>');return;}
  const body=`<div class="drawer-meta"><span>文档 <b>${esc(p.title||p.doc)}</b></span><span>小节 <b>${esc(p.section||'-')}</b></span><span>类目 <b>${esc(p.category||'-')}</b></span></div><div class="chunk-content">${esc(p.content||'（无正文）')}</div>`;
  showDrawer('Chunk 原文 · '+id,body);
}
function openDoc(doc){
  const list=(docMap[doc]||[]).slice().sort((a,b)=>a.idx-b.idx);
  const meta=`<div class="drawer-meta"><span>文档 <b>${esc(doc)}</b></span><span>类目 <b>${esc(list[0]?.category||'-')}</b></span></div>`;
  const cards=list.map(p=>`<details class="chunk-card"><summary><span class="ci">#${p.idx}</span><span class="cs">${esc(p.section||'（无小节）')}</span></summary><pre>${esc(p.content||'（无正文）')}</pre></details>`).join('');
  showDrawer(list[0]?.title||doc,meta+(cards||'<p class="drawer-meta">该文档暂无切块。</p>'));
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDrawer();});
function findGroup(groups,prefix){return (groups||[]).find(g=>(g.title||'').startsWith(prefix));}
function groupIds(g,colIdx){return (g?.rows||[]).map(r=>String(r[colIdx]??'')).filter(Boolean);}
const vizState=new WeakMap();
const tipEl=document.getElementById('vizTip');
function drawViz(canvas){
  const dpr=window.devicePixelRatio||1,w=canvas.clientWidth,h=canvas.clientHeight;
  if(!w||!h)return;
  const series=JSON.parse(canvas.dataset.series||'[]');
  const hidden=vizState.get(canvas)?.hidden||new Set();
  canvas.width=w*dpr;canvas.height=h*dpr;const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);
  const all=VEC.points||[];if(!all.length)return;
  const xs=all.map(p=>p.x),ys=all.map(p=>p.y);
  const xmin=Math.min(...xs),xmax=Math.max(...xs),ymin=Math.min(...ys),ymax=Math.max(...ys),pad=24;
  const sx=x=>pad+(x-xmin)/(xmax-xmin||1)*(w-2*pad),sy=y=>h-pad-(y-ymin)/(ymax-ymin||1)*(h-2*pad);

  // Subtle dashed axes
  ctx.save();
  ctx.strokeStyle=cssVar('--axis','rgba(24,24,27,.08)');
  ctx.lineWidth=1;
  ctx.setLineDash([3,4]);
  ctx.beginPath();
  ctx.moveTo(pad,h/2);ctx.lineTo(w-pad,h/2);
  ctx.moveTo(w/2,pad);ctx.lineTo(w/2,h-pad);
  ctx.stroke();
  ctx.restore();

  // Base corpus cloud
  ctx.fillStyle=cssVar('--base-dot','rgba(24,24,27,.14)');
  for(const p of all){ctx.beginPath();ctx.arc(sx(p.x),sy(p.y),1.9,0,Math.PI*2);ctx.fill();}

  const colorMap={bm25:cssVar('--bm25','#2563eb'),bge:cssVar('--bge','#7c3aed'),rrf:cssVar('--rrf','#d97706'),pick:cssVar('--pick','#059669'),muted:cssVar('--muted','#6b7280')};
  const surfaceColor=cssVar('--surface','#ffffff');
  const labelsById=new Map();
  const hitTargets=[];

  // Pass 1: filled dots (non-ring layers) so both BM25 & BGE stay visible
  for(const grp of series){
    if(hidden.has(grp.key)||grp.ringOnly)continue;
    const c=colorMap[grp.key]||'#6b7280';
    for(const id of grp.ids){
      const p=vecMap[id];if(!p)continue;
      const x=sx(p.x),y=sy(p.y),r=grp.r||5;
      const existing=labelsById.get(id)||[];
      existing.push(grp.label);labelsById.set(id,existing);
      ctx.beginPath();ctx.arc(x,y,r+1.5,0,Math.PI*2);ctx.fillStyle=surfaceColor;ctx.globalAlpha=.92;ctx.fill();
      ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fillStyle=c;ctx.globalAlpha=.9;ctx.fill();
      if(grp.pickHalo){
        ctx.beginPath();ctx.arc(x,y,r+3.5,0,Math.PI*2);ctx.strokeStyle=c;ctx.lineWidth=1.5;ctx.globalAlpha=.6;ctx.stroke();
      }
      hitTargets.push({id,x,y,r:r+5,p});
    }
  }

  // Pass 2: concentric outer rings (e.g. RRF fusion) drawn on top so they are ALWAYS visible
  for(const grp of series){
    if(hidden.has(grp.key)||!grp.ringOnly)continue;
    const c=colorMap[grp.key]||'#d97706';
    for(const id of grp.ids){
      const p=vecMap[id];if(!p)continue;
      const x=sx(p.x),y=sy(p.y),r=grp.r||9;
      const existing=labelsById.get(id)||[];
      existing.push(grp.label);labelsById.set(id,existing);
      ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);
      ctx.strokeStyle=c;ctx.lineWidth=2;ctx.globalAlpha=.95;ctx.stroke();
      hitTargets.push({id,x,y,r:r+3,p});
    }
  }
  ctx.globalAlpha=1;
  vizState.set(canvas,{hidden,hitTargets,labelsById});
}
function bindVizEvents(canvas){
  if(canvas.dataset.bound)return;
  canvas.dataset.bound='1';
  let hovered=null;
  canvas.addEventListener('mousemove',e=>{
    const st=vizState.get(canvas);if(!st)return;
    const rect=canvas.getBoundingClientRect();
    const mx=e.clientX-rect.left,my=e.clientY-rect.top;
    let best=null,bestDist=Infinity;
    for(const t of st.hitTargets){
      const d=Math.hypot(mx-t.x,my-t.y);
      if(d<=t.r&&d<bestDist){best=t;bestDist=d;}
    }
    hovered=best;
    if(best){
      canvas.classList.add('pointer');
      const tags=(st.labelsById.get(best.id)||[]).join(' · ');
      tipEl.innerHTML=`<b>${esc(best.p.title||best.p.doc)}</b><span>${esc(best.p.section||'无小节')}</span><span>${esc(tags)}</span>`;
      tipEl.hidden=false;
      const left=Math.min(e.clientX+14,window.innerWidth-300);
      const top=Math.min(e.clientY+14,window.innerHeight-90);
      tipEl.style.left=left+'px';tipEl.style.top=top+'px';
    }else{
      canvas.classList.remove('pointer');
      tipEl.hidden=true;
    }
  });
  canvas.addEventListener('mouseleave',()=>{hovered=null;tipEl.hidden=true;canvas.classList.remove('pointer');});
  canvas.addEventListener('click',()=>{if(hovered)openChunk(hovered.id);});
}
function toggleLayer(btn,canvasId,key){
  const canvas=document.getElementById(canvasId);if(!canvas)return;
  const st=vizState.get(canvas)||{hidden:new Set()};
  if(st.hidden.has(key)){st.hidden.delete(key);btn.classList.remove('off');}
  else{st.hidden.add(key);btn.classList.add('off');}
  vizState.set(canvas,st);
  drawViz(canvas);
}
function vizBlock(title,series,extra){
  const id='cv'+Math.random().toString(36).slice(2,8);
  const leg=series.map(g=>{
    const cls=g.ringOnly?'ring':g.pickHalo?'pick-ring':'';
    const bg=g.ringOnly?'':`style="background:var(--${g.key||'muted'})"`;
    return `<button type="button" class="legend-btn" onclick="toggleLayer(this,'${id}','${esc(g.key)}')"><i class="${cls}" ${bg}></i>${esc(g.label)} (${g.ids.length})</button>`;
  }).join('');
  return `<div class="viz"><div class="viz-head"><b>${esc(title)}</b><span>${esc(extra||'')}</span></div>`+
    `<canvas id="${id}" data-series='${esc(JSON.stringify(series))}'></canvas><div class="legend">${leg}</div></div>`;
}
function renderGroup(g){
  if(g.type==='text')return `<div class="group"><div class="group-title">${esc(g.title)}</div><div class="group-text">${esc(g.text||'-')}</div></div>`;
  if(g.type==='list')return `<div class="group"><div class="group-title">${esc(g.title)}</div><ul class="group-list">${(g.items||[]).map(x=>`<li>${esc(x)}</li>`).join('')}</ul></div>`;
  if(g.type==='table'){
    const cols=g.columns||[],chunkIdx=cols.indexOf('Chunk'),docIdx=cols.indexOf('文档');
    return `<div class="group"><div class="group-title">${esc(g.title)}</div><div class="tbl-wrap"><table><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${(g.rows||[]).map(r=>{
      const chunk=r[chunkIdx]?String(r[chunkIdx]):'',doc=r[docIdx]?String(r[docIdx]):'';
      return `<tr>${r.map((c,j)=>{
        if(j===chunkIdx&&chunk)return `<td class="clickable" onclick="openChunk('${esc(chunk)}')">${esc(c)||'-'}</td>`;
        if(j===docIdx&&doc)return `<td class="clickable" onclick="openDoc('${esc(doc)}')">${esc(c)||'-'}</td>`;
        return `<td title="${esc(c)}">${esc(c)||'-'}</td>`;
      }).join('')}</tr>`;
    }).join('')}</tbody></table></div></div>`;
  }
  return '';
}
let retrievalRound=0;
if(steps.length){
  document.getElementById('steps').innerHTML=steps.map((st,i)=>{
    const groups=st.payload?.groups||[];
    let body='';
    if(st.kind==='retrieval'&&groups.length){
      retrievalRound++;
      const bm25=findGroup(groups,'BM25 召回'),bge=findGroup(groups,'bge 向量召回'),rrf=findGroup(groups,'RRF 融合后');
      const series=[
        {key:'bm25',label:'BM25 召回',ids:groupIds(bm25,0),r:4.5},
        {key:'bge',label:'向量召回',ids:groupIds(bge,0),r:5.5},
        {key:'rrf',label:'RRF 融合',ids:groupIds(rrf,0),r:9.5,ringOnly:true}
      ];
      body+=vizBlock(`第 ${retrievalRound} 轮 · 向量空间召回分布`,series,`点击图例切换图层 · 悬停查看标题`);
    }
    if(st.kind==='rerank'&&groups.length){
      const inp=findGroup(groups,'精排输入'),out=findGroup(groups,'精排输出');
      const series=[];
      if(inp)series.push({key:'muted',label:'精排输入',ids:groupIds(inp,1),r:4});
      if(out)series.push({key:'pick',label:'最终选中',ids:groupIds(out,1),r:6,pickHalo:true});
      if(series.length)body+=vizBlock('精排分布',series,`点击图例切换图层 · 点击圆点查看原文`);
    }
    body+=groups.map(renderGroup).join('');
    if(!body){
      const fallback={
        query:['问题原文',s.query&&s.query!=='-'?s.query:'—'],
        other:['结果',st.detail||'通过检查'],
        plan:['任务规划',st.detail||'—'],
        tool:['工具执行',st.detail||'—'],
        confirm:['校验结果',st.detail||'—'],
        rerank:['精排模型',st.detail||'—'],
        done:['本次回答',`策略 ${s.strategy||'—'} · 意图 ${s.intent||'—'}`],
        ledger:['用量记账',`LLM 调用 ${s.llm_calls||'—'} · tokens ${s.tokens||'—'}`]
      };
      const d=fallback[st.kind]||['结果',st.detail||'—'];
      body=`<div class="group"><div class="group-title">${esc(d[0])}</div><div class="group-text">${esc(d[1])}</div></div>`;
    }
    const num=String(i+1).padStart(2,'0');
    return `<details class="step kind-${esc(st.kind||'')}" data-i="${i}"><summary><span class="chev">▸</span><span class="stage-dot"></span><span class="num">${num}</span><span class="stage">${esc(st.stage)}</span><span class="detail">${esc(st.detail)}</span><span class="dur">${esc(st.duration||'')}</span></summary><div class="step-body">${body}</div></details>`;
  }).join('');
}
document.querySelectorAll('.step').forEach(d=>d.addEventListener('toggle',()=>{if(d.open)d.querySelectorAll('canvas').forEach(c=>{drawViz(c);bindVizEvents(c);});}));
window.addEventListener('resize',paintAllOpen);
document.getElementById('foot').textContent=`trace_id: ${DATA.trace_id||''} · 数据来自本地结构化请求日志`;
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
